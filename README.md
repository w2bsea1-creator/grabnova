# GrabNova

GrabNova is a fast, modern online video downloader web app, powered by **yt-dlp** for extraction and **aria2c** for accelerated multi-connection downloads. It supports **1,800+ websites** (any site supported by yt-dlp).

## Features
- GrabNova UI (green theme, paste/clear URL bar, result card, quality picker, FAQ)
- **yt-dlp** extraction engine (1,800+ supported sites/extractors)
- **aria2c** accelerated downloads (16 connections, split download) with automatic fallback
- MP4 video downloads (multiple resolutions) + MP3 audio extraction (via ffmpeg)
- FastAPI backend with `/api/extract`, `/api/download`, `/api/health` endpoints
- Supabase auth (email OTP, password login, Google OAuth) with profile pages
- Branded GrabNova logo (hexagon S mark)

## Environment variables
Copy `.env.example` to `.env` (or set these in the Vercel dashboard):

| Variable | Required | Purpose |
| --- | --- | --- |
| `SUPABASE_URL` | yes | Supabase project URL |
| `SUPABASE_ANON_KEY` | yes | Public anon key (safe in the browser, guarded by RLS) |
| `SUPABASE_SERVICE_KEY` | for profiles | Server-side key for profile rows / username lookup / admin updates |
| `GN_YT_COOKIES` | optional | Netscape-format `cookies.txt` to pass YouTube bot checks |
| `PORT`, `HOST` | optional | Server bind settings (default `8000` / `0.0.0.0`) |

## Project structure
```
grabnova/
├── app.py                 # FastAPI backend (yt-dlp + aria2c)
├── requirements.txt
├── setup.sh               # Installs Python deps + aria2c + ffmpeg if missing
├── run.sh                 # Starts the server
├── templates/
│   └── index.html         # Main UI
└── static/
    ├── css/style.css
    ├── js/main.js
    └── img/               # Logo / icons
```

## Run locally
```bash
# 1) Install deps (first time)
bash setup.sh

# 2) Start the server
bash run.sh
# or:
export PATH="$HOME/.local/bin:$PATH"
python3 app.py
```

Then open http://localhost:8000

## API
- `POST /api/extract` — body: `{ "url": "<video-url>" }` → returns title/thumbnail/duration/options
- `GET /api/download?url=...&format_id=...&is_audio=...&title=...` → streams the file
- `GET /api/health` — engine status (yt-dlp/aria2c versions, supported sites count)

## Notes
- For personal/educational use. Respect the terms of service and copyright rules of the sites you download from.
- Some sites may require cookies/login or may be geo-restricted; yt-dlp's support depends on the upstream extractor.
