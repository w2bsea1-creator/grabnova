# GrabNova relay — the cookie-free way to get 1440p / 2160p

YouTube decides what it will serve based on **the address the request comes
from**. Two kinds of address are refused:

| address | 1080p | 1440p / 2160p |
|---|---|---|
| Vercel function (AWS) | refused | refused |
| Cloudflare Worker | refused most of the time | refused |
| a normal machine / VPS / home line | works | **works** |

That is why cookies were ever needed. This folder runs the *same* relay logic as
`cloudflare-worker/worker.js`, but on an address you control — so no cookies, no
PO-token trickery, no expiring sessions, free.

## Run it (any of these, all free)

**1. Your own PC / laptop (simplest, works today)**

```bash
node relay-node/server.mjs                 # 0.0.0.0:8080
# expose it without a router config:
cloudflared tunnel --url http://localhost:8080
# -> https://something.trycloudflare.com
```

**2. Oracle Cloud Always Free** (never sleeps, never bills)

- Create the always-free Ampere A1 instance (Ubuntu 22.04, ARM).
- `sudo apt install -y nodejs npm git && git clone <this repo> && cd grabnova`
- `node relay-node/server.mjs` (or wrap it in a systemd unit, `PORT=8080`).
- Open port 8080 in the instance's security list, or put Caddy in front for https.

**3. Render free tier (no card)** — New → **Blueprint** → pick this repo: the
repo ships `render.yaml`, so the service (run command `node relay-node/server.mjs`,
health `/health`, free plan) is created for you. Free instances sleep after 15
minutes idle and take ~40 s to wake, so keep the home relay as the primary.

**4. Hugging Face Spaces / Fly / Northflank (Docker)** —
`relay-node/Dockerfile` builds the whole relay, no build step. On Spaces pick the
**Docker** SDK and set the app port to `8080`.

**5. Koyeb** — *Koyeb was absorbed into Mistral in Dec 2026 and its sign-up now
shows "Stay tuned", so treat it as unavailable.*

### Keep the URL stable (ngrok, free, no card)

`cloudflared tunnel --url` prints a random `trycloudflare.com` host that changes
on every restart. ngrok gives **one permanent static domain** on the free plan:

```
# once
ngrok config add-authtoken <token from dashboard.ngrok.com>
# every start - same URL forever
ngrok http --domain=your-name.ngrok-free.app 8080
```

Then `GN_RELAY_URL` never has to change again.

> **ngrok note:** the free plan shows a browser warning page to browser-looking
> requests. The worker ladder and the app both send
> `ngrok-skip-browser-warning: true` (see `RELAY_HEADERS` in `app.py`), so the
> relay answers JSON instead of HTML with no upgrade needed.

Anything that gives you a public https URL works.

## Point the app at it

Vercel → Settings → Environment Variables:

| Variable | Value |
|---|---|
| `GN_RELAY_URL` | your new relay URL, e.g. `https://relay.example.com` |
| `GN_RELAY_URL_2` | optional backup, e.g. the existing Worker |

Redeploy, then:

```
GET /api/health              -> relay, relay_bases
GET /api/yt-test?src=clients&url=<video>   -> per-client table
GET /api/yt-test?src=fmt&url=<video>       -> the rungs it can see
```

If the relay address is clean, `src=clients` reports `ok: true` for `IOS` /
`ANDROID_VR` / `TVHTML5` and `max_height` 1440 or 2160 — and the download button
serves those rungs with no cookies at all.

## Routes

`/health`, `/vd`, `/info?u=<video>[&client=NAME][&debug=1]`,
`/stream?u=<media>&c=CLIENT`, `/grab?u=<video>&itag=<n>[&c=CLIENT][&pot=&vd=]`

`/grab` mints the stream URL and streams the bytes in the same request — that is
what keeps googlevideo happy, because the URL only answers the address that
minted it.

## Notes

- No cookies, no PO token needed. `pot`/`vd` stay supported for the day a token
  provider helps again, but the app now calls `/grab` **without** them first: a
  token minted for one client poisons every other client in the ladder.
- Bandwidth: a 2160p rung is 100–900 MB per download. Keep an eye on the free
  tier's egress limit; Oracle's free tier allows 10 TB/month.
- Nothing secret lives here — the relay holds no credentials.
