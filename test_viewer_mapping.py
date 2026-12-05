"""Validasi alur viewer end-to-end (logika, bukan tampilan):
  frame -> ukur layar -> klik di gambar (tampilan diperkecil) -> petakan ke
  koordinat piksel HP -> POST /live/tap -> HP tiruan menerima tap yang benar.

Memakai relay + HP tiruan yang sama seperti test_live_viewer.py
(JPEG uji 540x1200). Ini membuktikan rumus pemetaan klik->tap yang dipakai
halaman "Live HP" sudah benar, sebelum relay di-deploy ke Render.

Jalankan: /tmp/relay-test-venv/bin/python test_viewer_mapping.py
"""
import asyncio
import base64
import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import aiohttp
from PIL import Image, ImageDraw

import android_relay

PAIRING = "TESTPAIR0002"
VIEWER_KEY = "TESTVIEWERKEY-map456"
PORT = 18779
BASE = f"http://127.0.0.1:{PORT}"

def make_test_jpeg() -> bytes:
    img = Image.new("RGB", (540, 1200), (10, 20, 30))
    d = ImageDraw.Draw(img)
    d.text((40, 500), "LIVE TEST", fill=(255, 255, 0))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=80)
    return buf.getvalue()

TEST_JPEG = make_test_jpeg()
TEST_JPEG_B64 = base64.b64encode(TEST_JPEG).decode()
received = []

async def mock_phone():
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
            body = cmd.get("body") or {}
            received.append((cmd.get("method"), path, body))
            if path == "/screenshot":
                result = {"success": True, "message": "ok",
                          "data": {"image": TEST_JPEG_B64, "width": 540,
                                   "height": 1200, "format": "jpeg",
                                   "encoding": "base64"}}
                status = 200
            else:
                result = {"success": True, "message": f"mock ok {path}"}
                status = 200
            await ws.send_json({"request_id": rid, "result": result, "status": status})
    finally:
        await ws.close()
        await session.close()

def map_click_to_phone(click_x, click_y, rect_left, rect_top, rect_w, rect_h,
                       natural_w, natural_h):
    """Rumus yang dipakai halaman Live HP (JS):
    phoneX = round((clientX - rect.left)/rect.width * naturalWidth)
    phoneY = round((clientY - rect.top)/rect.height * naturalHeight)"""
    px = round((click_x - rect_left) / rect_w * natural_w)
    py = round((click_y - rect_top) / rect_h * natural_h)
    return px, py

async def main():
    os.environ["LIVE_VIEWER_KEY"] = VIEWER_KEY
    android_relay.start_relay(PAIRING, PORT)
    phone_task = asyncio.ensure_future(mock_phone())
    await asyncio.sleep(1.0)
    passed, failed = [], []
    def check(name, ok, detail=""):
        (passed if ok else failed).append(name)
        print(("LOLOS  " if ok else "GAGAL  ") + name + (f" — {detail}" if detail else ""))

    async with aiohttp.ClientSession() as s:
        vk = {"X-Viewer-Key": VIEWER_KEY}
        # 1) ambil frame, baca ukuran layar HP dari header + JPEG
        r = await s.get(f"{BASE}/live/frame", headers=vk)
        data = await r.read()
        w = int(r.headers.get("X-Live-Width", "0"))
        h = int(r.headers.get("X-Live-Height", "0"))
        check("frame 540x1200 (header)", w == 540 and h == 1200, f"{w}x{h}")
        img = Image.open(io.BytesIO(data))
        check("JPEG frame bisa dibuka + ukuran cocok", img.size == (540, 1200), str(img.size))

        # 2) simulasikan tampilan diperkecil 0.5x (270x600 di halaman),
        #    klik di tengah gambar -> harus jadi tap (270,600) di HP.
        nat_w, nat_h = 540, 1200
        rect = {"left": 100, "top": 50, "w": 270, "h": 600}
        click_x, click_y = 100 + 135, 50 + 300  # tengah gambar tampilan
        px, py = map_click_to_phone(click_x, click_y, rect["left"], rect["top"],
                                    rect["w"], rect["h"], nat_w, nat_h)
        check("pemetaan klik tengah -> (270,600)", (px, py) == (270, 600), f"({px},{py})")
        # klik di pojok kiri-atas gambar -> (0,0); pojok kanan-bawah -> (540,1200)
        px2, py2 = map_click_to_phone(100, 50, 100, 50, 270, 600, 540, 1200)
        check("pemetaan pojok kiri-atas -> (0,0)", (px2, py2) == (0, 0), f"({px2},{py2})")
        px3, py3 = map_click_to_phone(100 + 270, 50 + 600, 100, 50, 270, 600, 540, 1200)
        check("pemetaan pojok kanan-bawah -> (540,1200)", (px3, py3) == (540, 1200), f"({px3},{py3})")

        # 3) kirim tap hasil pemetaan, pastikan HP menerima koordinat itu
        received.clear()
        r = await s.post(f"{BASE}/live/tap", headers=vk, json={"x": px, "y": py})
        b = await r.json()
        check("tap (270,600) diteruskan ke HP", r.status == 200 and ("POST", "/tap", {"x": 270, "y": 600}) in received, str(b))

        # 4) status: connected
        r = await s.get(f"{BASE}/live/status", headers=vk)
        b = await r.json()
        check("status connected + ukuran", b.get("connected") is True and b.get("width") == 540 and b.get("height") == 1200, str(b))

    android_relay.stop_relay()
    phone_task.cancel()
    try:
        await phone_task
    except asyncio.CancelledError:
        pass
    print(f"\n== RINGKASAN: {len(passed)} LOLOS, {len(failed)} GAGAL ==")
    if failed:
        print("GAGAL:", failed)
        return 1
    return 0

if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
