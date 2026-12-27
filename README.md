# N.O.R.A. // Neural Omniscient Robotic Assistant

**N.O.R.A.** (*Neural Omniscient Robotic Assistant*) adalah sistem *AI Interactive Live Host* otonom berbasis web yang dirancang untuk memandu siaran langsung (*live streaming*) pada platform seperti TikTok Live serta tampilan studio OBS (*OBS View*) secara otomatis tanpa host manusia.

---

## Fitur Utama

- **Integrasi TikTok Live Real-Time** (`backend/tiktok_live.py`): Mendengarkan komentar penonton (`CommentEvent`), penonton bergabung (`JoinEvent`), pemberian hadiah (`GiftEvent`), serta sinkronisasi jumlah penonton (`RoomUserSeqEvent`) secara langsung menggunakan `TikTokLive`.
- **Otak AI & Memori Percakapan Persisten** (`backend/jarvis_brain.py`): Mendukung LLM berbasis cloud (Gemini) maupun lokal (Ollama) dengan penyimpanan riwayat percakapan per penonton (`tiktok_viewer_memory.json`), memori jangka panjang (`nora_longterm_memory.json`), serta evaluasi pembelajaran mandiri (`nora_self_lessons.json`).
- **Fusi Data Terkini** (`backend/world_data.py`): Sinkronisasi pengetahuan faktual terbuka dari *REST Countries*, *World Bank*, *Open-Meteo*, *USGS*, *dictionaryapi.dev*, dan *Nager.Date*.
- **Sintesis Suara Neural (TTS)** (`backend/tts_engine.py`): Mendukung suara neural melalui `edge-tts` (serta opsi Gemini TTS / ElevenLabs) dilengkapi *in-memory* & *disk caching* serta normalisasi pelafalan kata.
- **Avatar 2D WebGL & Antarmuka 9:16** (`frontend/js/hud_core.js`, `frontend/css/hud.css`): Animasi wajah 60 fps berbasis *WebGL deformable triangle mesh*, sinkronisasi bibir *real-time* memakai Web Audio FFT + *viseme* teks, kedipan mata alami, gelembung ucapan interaktif, serta 15 gestur kepala berbasis fisika pegas dalam tata letak potret **9:16**.

---

## Struktur Proyek

```text
N.O.R.A/
├── backend/
│   ├── main.py                      # Server FastAPI, API endpoint & hot-reload watcher
│   ├── jarvis_brain.py              # Logika penalaran LLM & manajemen memori
│   ├── tiktok_live.py               # Jembatan koneksi & antrean event TikTok Live
│   ├── tts_engine.py                # Mesin sintesis suara neural & caching audio
│   ├── world_data.py                # Modul integrasi data terbuka global
│   ├── system_control.py            # Telemetri sistem & kontrol utilitas lokal
│   └── jarvis_config.example.json   # Contoh template konfigurasi (tanpa API key)
├── frontend/
│   ├── index.html                   # Halaman utama HUD 9:16
│   ├── css/hud.css                  # Gaya tampilan portrait 9:16 & speech bubble
│   ├── js/
│   │   ├── app.js                   # Pengendali UI, audio TTS & koneksi TikTok Live
│   │   ├── hud_core.js              # Mesin render avatar 2D WebGL & lip-sync
│   │   └── sfx.js                   # Efek suara HUD
│   └── assets/                      # Aset visual avatar & latar panggung
├── requirements.txt                 # Daftar dependensi Python
├── start_jarvis.bat                 # Skrip peluncur di Windows
└── start_nora.bat                   # Pintasan peluncur N.O.R.A.
```

---

## Cara Instalasi & Menjalankan

1. **Clone repositori** dan masuk ke direktori proyek:
   ```bash
   git clone https://github.com/USERNAME/N.O.R.A.git
   cd N.O.R.A
   ```

2. **Install dependensi Python** (disarankan menggunakan Python 3.10+ atau virtual environment):
   ```bash
   pip install -r requirements.txt
   ```

3. **Siapkan file konfigurasi** (opsional jika ingin mengatur kunci API sebelum menjalankan server):
   Salin `backend/jarvis_config.example.json` menjadi `backend/jarvis_config.json`, lalu isi `api_key` (Gemini), `elevenlabs_api_key`, `euler_api_key`, serta `tiktok_username` sesuai kebutuhan, atau atur langsung lewat menu **CONFIGURATION** di antarmuka web.

4. **Jalankan server N.O.R.A.**:
   - Di Windows, jalankan `start_nora.bat` (atau `start_jarvis.bat`), **atau** jalankan manual:
     ```bash
     python -m uvicorn backend.main:app --host 127.0.0.1 --port 8080
     ```
   - Buka browser dan akses: `http://127.0.0.1:8080`

---

## Catatan Keamanan

File `backend/jarvis_config.json`, memori runtime penonton, dan cache audio lokal (`backend/.tts_disk_cache/`) secara otomatis diabaikan melalui `.gitignore` agar kunci API privat tidak ikut terunggah ke repositori publik.
