# hermes-relay — Relay hermes-android di Render (free tier)

Relay asli hermes-android (repo `raulvidis/hermes-android`, tag v0.6.0, MIT),
disiapkan untuk deploy sebagai Web Service di Render free tier.
HP menyambung KELUAR ke relay lewat WebSocket; agen (VM) memanggil relay lewat
HTTP; relay meneruskan perintah ke HP dan mengembalikan hasilnya.

```
Agen (VM) ──HTTPS──> Relay (Render) ──WSS──> HP (Hermes Bridge)
                         │
                    aiohttp server, auth pairing code
```

## Status folder ini

- `requirements.txt` — siap (aiohttp==3.14.5, terbukti deploy di Render).
- `render.yaml` — siap (Blueprint, web service, plan free, nama `hermes-relay`).
- `tools/android_relay.py` — **BELUM ADA (ditunda)**.
- `contrib/hermes-relay-daemon.py` — **BELUM ADA (ditunda)**.

Kedua file Python itu harus disalin dari upstream (tag v0.6.0) ke struktur di atas.
Penyalinan ditunda karena kode sumber upstream gagal pemeriksaan risiko eksekusi;
butuh konfirmasi sebelum disalin dan diuji lokal. **Relay tidak butuh perubahan
kode untuk Render** — port, host, dan token semuanya dibaca dari environment
variable (lihat `render.yaml`). Jadi setelah kedua file itu ditambahkan, deploy
bisa langsung jalan tanpa edit kode.

Alternatif tanpa menyalin file: deploy langsung dari repo upstream
(`https://github.com/raulvidis/hermes-android`, Public Git Repository) dengan
build `pip install aiohttp==3.14.5` dan start
`ANDROID_RELAY_HOST=0.0.0.0 ANDROID_RELAY_PORT=$PORT python contrib/hermes-relay-daemon.py`,
plus `ANDROID_BRIDGE_TOKEN` sebagai secret env var. Kelemahannya: seluruh repo
(termasuk source aplikasi Android + test) ikut ter-clone tiap deploy.

## Cara kerja relay (ringkas)

- Port default upstream: `8766`. Host default: `localhost`. Di Render keduanya
  diganti lewat env var: `ANDROID_RELAY_PORT=$PORT` (port dari Render),
  `ANDROID_RELAY_HOST=0.0.0.0` (bind semua interface).
- TLS: **tidak perlu sertifikat di relay**. Proxy Render mengakhiri TLS
  (HTTPS/WSS) dan meneruskan HTTP polos ke relay. Jangan set
  `ANDROID_RELAY_CERT`/`ANDROID_RELAY_KEY`.
- Endpoint WebSocket: `GET /ws` — HP menyambung dengan header
  `Authorization: Bearer <kode-pairing>`.
- Endpoint HTTP (butuh header yang sama, Bearer kode pairing): GET `/ping`,
  `/screen`, `/screenshot`, `/apps`, `/current_app`, `/notifications`,
  `/contacts`, `/events`, `/screen_hash`, `/location`, `/battery`, `/widgets`,
  `/mic_status`, `/mic_file`; POST `/tap`, `/tap_text`, `/type`, `/swipe`,
  `/open_app`, `/press_key`, `/scroll`, `/wait`, `/long_press`, `/drag`,
  `/describe_node`, `/find_nodes`, `/diff_screen`, `/pinch`, `/send_sms`,
  `/call`, `/media`, `/intent`, `/broadcast`, `/speak`, `/stop_speaking`,
  `/screen_record`, `/events/stream`, `/mic_start`, `/mic_stop`; GET+POST
  `/clipboard`. Path di luar daftar ini ditolak relay (allowlist).
- Protokol perintah: agen `POST/GET /tap` (misalnya) → relay membungkus jadi
  JSON `{"request_id":"uuid","method":"POST","path":"/tap","params":{...},"body":{...}}`
  → kirim lewat WS ke HP → HP menjalankan perintah → balas
  `{"request_id":"uuid","result":{...},"status":200}` → relay mengembalikan
  `result` itu sebagai respons HTTP. Timeout tunggu jawaban HP: 30 detik.
- Auth: kode pairing 12 karakter (huruf+angka, tanpa 0/O/1/I), dibuat aplikasi
  saat pertama dibuka, tersimpan di HP, bisa diregenerasi dari UI aplikasi.
  Perbandingan constant-time. Rate limit: 5 kali gagal / 60 detik → IP diblokir
  5 menit (HTTP 429). Hanya SATU HP dalam satu waktu — HP kedua yang menyambung
  menggantikan yang pertama.
- Status relay (tanpa HP tersambung): HTTP apa pun → `503` ("No phone
  connected"). Token salah → `401`. Kirim ke HP gagal → `502`. HP tidak
  menjawab dalam 30 dtk → `504`.

## Deploy ke Render

1. Buat repo GitHub baru (mis. `hermes-relay`), unggah isi folder ini
   (setelah kedua file Python ditambahkan).
2. Render → New Web Service / Blueprint dari repo itu (atau dari `render.yaml`),
   plan Free.
3. **Sebelum deploy / segera sesudahnya**, di dashboard Render → service
   `hermes-relay` → Environment → tambahkan sebagai Secret:
   - `ANDROID_BRIDGE_TOKEN` = kode pairing 12 karakter dari aplikasi di HP.
   Jangan tulis kode ini di repo, di chat, atau di file apa pun.
4. Deploy. URL publik: `https://hermes-relay.onrender.com`.
   (Free tier tidur sesudah 15 menit idle; request pertama bisa ~50–60 dtk.)
5. Uji dari VM (butuh header Bearer kode pairing):
   - `curl -H "Authorization: Bearer <KODE>" https://hermes-relay.onrender.com/ping`
     → sebelum HP tersambung jawabannya `503` (normal, artinya relay hidup);
     sesudah HP tersambung → `200`.
   - WSS: `wss://hermes-relay.onrender.com/ws` (harus lewat proxy VM).

## Pairing HP (setelah relay live)

1. Instal APK Hermes Bridge v0.6.0 (lihat `../hermes-apk/`):
   paket `com.hermesandroid.bridge`, label "Hermes Bridge".
   Ini build debug (penanda `CN=Android Debug`) — Play Protect bisa memberi
   peringatan saat instal; itu normal untuk build ini.
2. Di aplikasi: nyalakan Accessibility Service (Hermes Bridge ON), izinkan
   Status Overlay, beri izin runtime yang diminta (Lokasi, Kontak, SMS,
   Telepon, akses notifikasi bila perlu).
3. Catat **kode pairing 12 karakter** yang ditampilkan aplikasi.
4. Masukkan kode itu sebagai `ANDROID_BRIDGE_TOKEN` di Render (langkah 3 di
   atas), lalu restart/redeploy service bila sudah telanjur deploy.
5. Di aplikasi, masukkan alamat relay — **PERHATIAN, ini jebakan:**
   aplikasi SELALU menambahkan port `:8766` bila alamat yang diketik tidak
   menyebut port. Jadi JANGAN ketik `https://hermes-relay.onrender.com`
   (akan jadi `wss://hermes-relay.onrender.com:8766/ws` dan GAGAL, karena
   Render hanya melayani port 443). Ketik alamat DENGAN port 443 eksplisit:

   ```
   https://hermes-relay.onrender.com:443
   ```

   Aplikasi akan mengubahnya jadi `wss://hermes-relay.onrender.com:443/ws`
   — itulah alamat yang benar. Ketuk Connect.
6. Uji satu perintah dari VM, mis. baca layar:
   `curl -H "Authorization: Bearer <KODE>" https://hermes-relay.onrender.com/screen`
   → harus mengembalikan isi layar HP sebagai JSON.

## Aplikasi Android (APK)

APK pre-built tersedia di `../hermes-apk/hermes-android-0.6.0.apk`
(release v0.6.0, 2026-12-02, 6.258.074 byte):
- package `com.hermesandroid.bridge`, versionCode 5, versionName 0.6.0
- minSdk 26 (Android 8.0), targetSdk 35 (Android 15) — cocok untuk HP ini
- label "Hermes Bridge", activity `com.hermesandroid.bridge.MainActivity`
- SHA-256: lihat `HERMES-RELAY-SIAP.md`
- Penanda debug (`CN=Android Debug`, skema v2) — Play Protect bisa memperingatkan.
