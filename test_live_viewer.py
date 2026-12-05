"""Uji /live/* (live viewer) melawan HP tiruan (mock) — tanpa HP asli.

Menjalankan relay (android_relay) di port uji, menyambungkan HP tiruan via
WebSocket, lalu menguji endpoint live viewer:
  - auth kunci viewer (tanpa kunci -> 401, kunci salah -> 401, benar -> 200)
  - /live/status, /live/frame (JPEG valid, cache, header X-Live-*)
  - /live/tap|tap_text|type|swipe|key|open_app|intent (teruskan ke HP + validasi)
  - regresi: /ping + /screen Hermes lama tetap jalan (token pairing)
  - LIVE_VIEWER_KEY tidak diset -> /live/* 503 (fail closed)

Token di sini HANYA dummy lokal untuk pengujian (bukan token asli).
Jalankan:  /tmp/relay-test-venv/bin/python test_live_viewer.py
"""
import asyncio
import base64
import io
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import aiohttp
from PIL import Image, ImageDraw

import android_relay

PAIRING = "TESTPAIR0001"
VIEWER_KEY = "TESTVIEWERKEY-abc123"
PORT = 18777
BASE = f"http://127.0.0.1:{PORT}"

# Gambar uji: JPEG asli 540x1200 (gradasi + teks), supaya /live/frame
# mengembalikan JPEG yang benar-benar bisa ditampilkan browser.
def make_test_jpeg() -> bytes:
    img = Image.new("RGB", (540, 1200), (10, 20, 30))
    d = ImageDraw.Draw(img)
    for y in range(0, 1200, 20):
        d.rectangle([0, y, 540, y + 10], fill=(y % 255, 100, 180))
    d.text((40, 500), "LIVE TEST", fill=(255, 255, 0))
    d.text((40, 560), "540x1200", fill=(255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=80)
    return buf.getvalue()

TEST_JPEG = make_test_jpeg()
TEST_JPEG_B64 = base64.b64encode(TEST_JPEG).decode()
assert TEST_JPEG[:2] == b"\xff\xd8", "JPEG test harus diawali SOI"

received_commands = []  # perintah yang diterima HP tiruan (untuk verifikasi tap)


async def mock_phone():
    """HP tiruan: sambung WS ke relay, jawab perintah seperti Hermes."""
    headers = {"Authorization": f"Bearer {PAIRING}"}
    session = aiohttp.ClientSession()
    ws = await session.ws_connect(f"{BASE}/ws", headers=headers)
    try:
        async for msg in ws:
            if msg.type != aiohttp.WSMsgType.TEXT:
                continue
            cmd = json.loads(msg.data)
            rid = cmd.get("request_id")
            path = cmd.get("path")
            method = cmd.get("method")
            body = cmd.get("body") or {}
            received_commands.append((method, path, body))
            if path == "/screenshot":
                result = {
                    "success": True,
                    "message": "Screenshot captured",
                    "data": {
                        "image": TEST_JPEG_B64,
                        "width": 540,
                        "height": 1200,
                        "format": "jpeg",
                        "encoding": "base64",
                    },
                }
                status = 200
            elif path == "/ping":
                result = {"status": "ok", "accessibilityService": True, "authenticated": True}
                status = 200
            elif path == "/screen":
                result = {"tree": [], "count": 0}
                status = 200
            elif path in ("/tap", "/tap_text", "/type", "/swipe", "/press_key",
                          "/open_app", "/intent", "/wait"):
                result = {"success": True, "message": f"mock ok {path}"}
                status = 200
            else:
                result = {"error": f"mock: unknown path {path}"}
                status = 404
            await ws.send_json({"request_id": rid, "result": result, "status": status})
    finally:
        await ws.close()
        await session.close()


async def main():
    os.environ["LIVE_VIEWER_KEY"] = VIEWER_KEY
    android_relay.start_relay(PAIRING, PORT)
    phone_task = asyncio.ensure_future(mock_phone())
    await asyncio.sleep(1.0)  # beri waktu relay + HP tiruan tersambung

    passed = []
    failed = []

    def check(name, ok, detail=""):
        (passed if ok else failed).append(name)
        print(("LOLOS  " if ok else "GAGAL  ") + name + (f" — {detail}" if detail else ""))

    async with aiohttp.ClientSession() as s:
        vk = {"X-Viewer-Key": VIEWER_KEY}
        # --- regresi Hermes lama ---
        r = await s.get(f"{BASE}/ping", headers={"Authorization": f"Bearer {PAIRING}"})
        check("ping Hermes (token pairing) 200", r.status == 200)
        r = await s.get(f"{BASE}/ping")
        check("ping tanpa token 401", r.status == 401)
        r = await s.get(f"{BASE}/screen", headers={"Authorization": f"Bearer {PAIRING}"})
        check("screen Hermes (token pairing) 200", r.status == 200)

        # --- /live/status auth ---
        r = await s.get(f"{BASE}/live/status")
        check("live/status tanpa kunci 401", r.status == 401)
        r = await s.get(f"{BASE}/live/status", headers={"X-Viewer-Key": "SALAH"})
        check("live/status kunci salah 401", r.status == 401)
        r = await s.get(f"{BASE}/live/status", headers=vk)
        body = await r.json()
        check("live/status kunci benar 200 + connected", r.status == 200 and body.get("connected") is True, str(body))

        # --- /live/frame ---
        r = await s.get(f"{BASE}/live/frame", headers=vk)
        data1 = await r.read()
        check("live/frame 200 image/jpeg", r.status == 200 and r.headers.get("Content-Type", "").startswith("image/jpeg"), r.headers.get("Content-Type", ""))
        check("live/frame JPEG valid + sama dgn gambar uji", data1 == TEST_JPEG, f"{len(data1)} byte")
        check("live/frame header X-Live-Cached=0 (baru)", r.headers.get("X-Live-Cached") == "0", r.headers.get("X-Live-Cached", "?"))
        check("live/frame header X-Live-Width/Height", r.headers.get("X-Live-Width") == "540" and r.headers.get("X-Live-Height") == "1200")
        check("live/frame header CORS", r.headers.get("Access-Control-Allow-Origin") == "*")
        n_before = len(received_commands)
        r = await s.get(f"{BASE}/live/frame", headers=vk)
        data2 = await r.read()
        check("live/frame ke-2 langsung (cache) sama", data2 == TEST_JPEG and r.headers.get("X-Live-Cached") == "1")
        check("live/frame cache TIDAK panggil HP lagi", len(received_commands) == n_before, f"perintah HP {n_before} -> {len(received_commands)}")
        # tunggu cache kedaluwarsa -> ambil baru dari HP
        await asyncio.sleep(1.7)
        r = await s.get(f"{BASE}/live/frame", headers=vk)
        await r.read()
        check("live/frame setelah 1.5 dtk ambil baru (X-Live-Cached=0)", r.headers.get("X-Live-Cached") == "0" and len(received_commands) > n_before)

        # --- /live/tap + validasi ---
        received_commands.clear()
        r = await s.post(f"{BASE}/live/tap", headers=vk, json={"x": 270, "y": 600})
        b = await r.json()
        check("live/tap 200 + diteruskan ke HP", r.status == 200 and b.get("success") is True and ("POST", "/tap", {"x": 270, "y": 600}) in received_commands, str(b))
        r = await s.post(f"{BASE}/live/tap", headers=vk, json={"x": -1, "y": 5})
        check("live/tap x negatif 400", r.status == 400)
        r = await s.post(f"{BASE}/live/tap", headers=vk, json={"x": "a", "y": 5})
        check("live/tap x bukan int 400", r.status == 400)
        r = await s.post(f"{BASE}/live/tap", json={"x": 1, "y": 1})
        check("live/tap tanpa kunci 401", r.status == 401)

        # --- /live/* lain ---
        r = await s.post(f"{BASE}/live/swipe", headers=vk, json={"direction": "up"})
        check("live/swipe up 200", r.status == 200)
        r = await s.post(f"{BASE}/live/swipe", headers=vk, json={"direction": "diagonal"})
        check("live/swipe arah salah 400", r.status == 400)
        r = await s.post(f"{BASE}/live/key", headers=vk, json={"key": "home"})
        check("live/key home 200", r.status == 200)
        r = await s.post(f"{BASE}/live/key", headers=vk, json={"key": "enter"})
        check("live/key enter (tidak ada) 400", r.status == 400)
        r = await s.post(f"{BASE}/live/type", headers=vk, json={"text": "halo"})
        check("live/type 200", r.status == 200)
        r = await s.post(f"{BASE}/live/tap_text", headers=vk, json={"text": "Chrome"})
        check("live/tap_text 200", r.status == 200)
        r = await s.post(f"{BASE}/live/open_app", headers=vk, json={"package": "com.android.chrome"})
        check("live/open_app 200", r.status == 200)
        r = await s.post(f"{BASE}/live/open_app", headers=vk, json={"package": "bukan-paket"})
        check("live/open_app paket salah 400", r.status == 400)
        r = await s.post(f"{BASE}/live/intent", headers=vk, json={"action": "android.intent.action.VIEW", "dataUri": "https://github.com", "packageOverride": "com.android.chrome"})
        check("live/intent https 200", r.status == 200)
        r = await s.post(f"{BASE}/live/intent", headers=vk, json={"action": "android.intent.action.VIEW", "dataUri": "tel:081234"})
        check("live/intent tel: ditolak 400", r.status == 400)
        r = await s.options(f"{BASE}/live/frame", headers={"Origin": "https://example.com", "Access-Control-Request-Method": "GET"})
        check("live OPTIONS preflight 204 + CORS", r.status == 204 and r.headers.get("Access-Control-Allow-Origin") == "*")

    # --- LIVE_VIEWER_KEY tidak diset -> 503 ---
    android_relay.stop_relay()
    phone_task.cancel()
    try:
        await phone_task
    except asyncio.CancelledError:
        pass
    await asyncio.sleep(0.5)
    del os.environ["LIVE_VIEWER_KEY"]
    # _env() membaca os.environ dulu; pastikan cache .env tidak menyumbang kunci
    android_relay._ENV_FILE_CACHE = {}
    android_relay.start_relay(PAIRING, PORT + 1)
    await asyncio.sleep(0.8)
    async with aiohttp.ClientSession() as s:
        r = await s.get(f"{BASE[:-1]}8/live/status", headers={"X-Viewer-Key": VIEWER_KEY})
        check("live/status tanpa LIVE_VIEWER_KEY -> 503 fail-closed", r.status == 503, f"status {r.status}")
    android_relay.stop_relay()

    print(f"\n== RINGKASAN: {len(passed)} LOLOS, {len(failed)} GAGAL ==")
    if failed:
        print("GAGAL:", failed)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
