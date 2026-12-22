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
| `GN_POT_PROVIDER_URL` | recommended | Base URL of a PO-token provider (see below) — the durable fix for "Sign in to confirm you're not a bot" |
| `GN_PROXY_URL` | optional | Egress proxy (`http://user:pass@host:port`) passed straight to yt-dlp |
| `PORT`, `HOST` | optional | Server bind settings (default `8000` / `0.0.0.0`) |

`GET /api/health` reports which of these are active (`pot_provider`, `proxy`, `cookies.lines`).

## Fixing the YouTube bot-check

YouTube blocks datacenter IPs (Vercel, AWS, …) with *"Sign in to confirm you're not a bot"*.
Cookies alone are not durable — YouTube rotates `__Secure-*PSIDTS` within hours, so an
uploaded `cookies.txt` dies after a day or two. The stable fix is a **PO-token provider**:

1. Deploy the provider image somewhere free such as Render/Koyeb/Fly:
   `brainicism/bgutil-ytdlp-pot-provider` (listens on `4416`, health path `/ping`).
   Docker hints: `EXPOSE 4416` and `--host 0.0.0.0` are already baked into the image,
   so the platform detects the port automatically — no port setting needed.
   On free tiers the instance sleeps when idle: ping it every ~10 min (e.g. a free
   uptime monitor) if you want the first extraction of the day to be fast.
2. Set `GN_POT_PROVIDER_URL` in Vercel to that URL (e.g. `https://grabnova-pot.onrender.com`)
   and redeploy.
3. Sign in and call `GET /api/pot-test` — it proxies `/ping` so you can confirm the
   function can reach the provider before blaming the extractor.

### Two ways to run the provider

1. **Script mode (default, no extra host).** `fetch_bins.sh` clones and builds the
   provider server into `bin/bgutil-pot-server` (71 MB; `canvas` skipped via
   `--ignore-scripts` because the server never imports it). `app.py` then uses
   `youtubepot-bgutilscript` with `server_home=bin/bgutil-pot-server`.
   The Vercel Python runtime has **no node/deno** (`/api/health` reports
   `js_runtime: null`), so `fetch_bins.sh` also ships the node 22 binary itself,
   xz-packed to 31 MB (`bin/node.xz`) — 118 MB raw would not fit the bundle.
   `app.py` unpacks it to `/tmp/gn_node` on first use and puts it on `PATH`; the
   unpack takes ~2s and happens once per instance. The token cache also needs a
   writable dir, so `app.py` sets `XDG_CACHE_HOME=/tmp/gn_cache`.
   Set `GN_POT_SCRIPT=off` to skip the bundle during build.
2. **HTTP mode.** Set `GN_POT_PROVIDER_URL` to an externally hosted provider; it
   takes priority over script mode.

Either way `GET /api/health` shows `pot_mode` (`script` / `http` / `null`),
`pot_script_ready` and the detected `js_runtime` version.

### 1440p / 2160p need a clean address, not cookies

YouTube gates datacenter ranges (Vercel **and** Cloudflare) for everything above
1080p, and often for 1080p too, whatever client or PO token is used. The only
cookie-free fix is a relay on an address that looks like a normal visitor:
`relay-node/` runs the identical ladder over `node:http`, so it can live on a
free Oracle/Koyeb instance or a home machine, and `GN_RELAY_URL_2` lets the app
fall back between two relays. Steps: `relay-node/README.md`.

### The relay plays anonymously on purpose

A PO token is minted for **one** client and carries that client's `visitorData`,
so handing it to the relay's whole client ladder poisons every other client.
Measured against the live Worker:

| request | result |
|---------|--------|
| `/grab itag=315 (2160p60) c=IOS`, no token | **206, 2160p, 0.14 s** |
| same rung with a WEB token | every client: `LOGIN_REQUIRED — Sign in to confirm you're not a bot` |

So `/grab` is called **without** `pot` first and the token is only the second
attempt (`_relay_open`), which is what keeps 1440p/2160p working with no cookies
and no PO-token provider at all. `GET /api/yt-test?src=clients&url=…` prints the
per-client table (playability + tallest height) for any video.

## Function size budget

The Python function bundle is capped at **225 MB**, and `imageio-ffmpeg` alone ships a
**172 MB** ffmpeg 9 binary, which leaves no room for anything else. `fetch_bins.sh`
therefore installs a **66 MB** static ffmpeg into `bin/ffmpeg` (libx264 / aac / mp3lame /
opus — enough for merging and remuxing) and only after verifying it runs does it delete
the oversized bundled binary (~164 MB freed). The provider bundle is trimmed the same
way: source maps deleted and dev dependencies pruned, 71 MB → 52 MB. If the lean ffmpeg
cannot be fetched or does not run, nothing is pruned and the bundled binary stays.

## Project structure
```
grabnova/
├── app.py                 # FastAPI backend (yt-dlp + aria2c)
├── requirements.txt
├── setup.sh               # Installs Python deps + aria2c + ffmpeg if missing
├── run.sh                 # Starts the server
├── vercel.json            # Vercel function config (300s, includes templates/static/bin)
├── fetch_bins.sh          # Vercel build step: installs deps, fetches bin/
├── OAUTH_SETUP.md         # How to switch on Google sign-in (+ how to add more)
├── YOUTUBE_FIX_GUIDE.txt  # Notes on the YouTube bot-check / cookie workaround
├── templates/             # index, login, profile
└── static/
    ├── css/style.css
    ├── js/main.js, auth.js
    └── img/               # Logo / icons
```

## Deploy (Vercel)
1. Import the repo in Vercel (framework preset: **FastAPI** / **Other**).
2. The build command is already committed in `vercel.json`
   (`bash fetch_bins.sh`) — it installs dependencies and downloads the
   `aria2c` / `quickjs` binaries into `bin/`. A project-level
   build command in the Vercel dashboard, if set, overrides `vercel.json`.
3. Add `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_KEY` (and optionally
   `GN_YT_COOKIES`) as environment variables, then redeploy.

After a successful build `GET /api/health` should report
`"aria2c_available": true` and `"mode": "yt-dlp + aria2c"`.

## Sign-in
GrabNova has **no email/password login**: visitors sign in with the Google
account they already own, and the local profile is created silently on the first
sign-in. The keys live in `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` — see
`OAUTH_SETUP.md` for the redirect URI and `GET /api/health → auth.providers` to
check that it is live. Set `GN_ALLOW_GUESTS=1` to keep downloads open without
signing in.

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

\`GET /api/yt-test?url=<youtube-url>\` — public smoke test: extracts metadata only and reports
\`bot_check: true/false\` alongside \`pot_mode\` and \`js_runtime\`, so the bot-check fix can be
verified without the UI.

## API (full)
- `POST /api/extract` — body: `{ "url": "<video-url>" }` → returns title/thumbnail/duration/options
- `GET /api/download?url=...&format_id=...&is_audio=...&title=...` → streams the file
- `GET /api/health` — engine status (yt-dlp/aria2c versions, supported sites count)

## Notes
- For personal/educational use. Respect the terms of service and copyright rules of the sites you download from.
- Some sites may require cookies/login or may be geo-restricted; yt-dlp's support depends on the upstream extractor.

## YouTube bot check: the free relay (2 minutes, no card)

Vercel's datacenter IPs are refused by YouTube ("Sign in to confirm you're not a
bot"). PO tokens are generated correctly and still refused, WARP cannot carry
traffic (UDP is blocked), and every public Piped/Invidious instance answers
`403`/`410` from those IPs. The one free way to get a different address is a
Cloudflare Worker - free plan, no card, 100k requests/day.

1. Open <https://dash.cloudflare.com> -> **Workers & Pages** -> **Create** ->
   **Start with Hello World!** (free, no billing).
2. Replace `worker.js` with the contents of [`cloudflare-worker/worker.js`](cloudflare-worker/worker.js)
├── relay-node/            # Same relay logic on node:http - a clean IP needs no cookies
   and click **Deploy**.
3. Copy the URL it gives you (`https://grabnova-relay.<you>.workers.dev`).
4. In Vercel -> project **grabnova** -> **Settings** -> **Environment Variables**,
   add `GN_RELAY_URL` = that URL (Production), then **Redeploy**.

`/api/health` will then show `"relay": "https://…workers.dev"`. Pasting a YouTube
link asks the Worker for formats, and `/api/download` streams the bytes back
through the same Worker (googlevideo URLs only work from the address that minted
them). Nothing else changes; the other 1700+ sites still download directly.
