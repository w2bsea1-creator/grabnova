"""Public cobalt instances: the YouTube backend that needs nothing from us.

The relay needs an address YouTube tolerates, and owning one costs a card. This
module takes the other road - the one the "save from" sites take - a public
cobalt instance does the extraction on *its* clean address, then hands back a
URL that streams the finished file. Nothing to host, nothing to pay, no cookies.

Two sources of instances:
  * the community tracker (both its current and its legacy endpoint), filtered
    to instances that report YouTube working, are online, and want no API key
  * a seed list of hosts known to answer without authentication, used when the
    tracker itself is down (it is, often) and appended otherwise

Everything is best-effort. A dead, keyed or turnstile-gated instance is skipped,
never raised; the first instance that answers wins.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

UA = "GrabNova/1.0 (+https://grabnova.vercel.app)"

DIRECTORIES = [
    "https://instances.cobalt.best/instances.json",
    "https://instances.cobalt.best/api/instances.json",
]

# Hosts seen answering YouTube without an API key or a session token. Order is
# deliberate: the ones that have answered most often sit first.
SEEDS = [
    "https://cobalt-api.meowing.de",
    "https://cobalt-backend.canine.tools",
    "https://capi.3kh0.net",
    "https://cobalt-api.kwiatekmiki.com",
]

# Instances that can never answer us without a browser: excluded even when the
# tracker claims they are online, so a request is not wasted on them.
BLOCKED_HOSTS = ("api.cobalt.tools", ".imput.net")

_dir_state: dict = {"at": 0.0, "apis": []}


def _usable(api: str) -> bool:
    host = api.split("//", 1)[-1].split("/", 1)[0].lower()
    return not any(bad in host for bad in BLOCKED_HOSTS)


def directory(timeout: float = 6.0) -> list:
    """YouTube-capable, key-free cobalt APIs, best score first, seeds last."""
    now = time.time()
    if _dir_state["apis"] and now - _dir_state["at"] < 3600:
        return list(_dir_state["apis"])
    rows: list = []
    for url in DIRECTORIES:
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                parsed = json.loads(resp.read().decode("utf-8", "replace") or "[]")
            if isinstance(parsed, list) and parsed:
                rows = parsed
                break
        except Exception:  # noqa: BLE001
            continue
    scored = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        api = str(row.get("api") or "").strip()
        if not api or row.get("online") is False or not _usable(api):
            continue
        if str(row.get("protocol") or "https").lower() != "https":
            continue
        services = row.get("services") or {}
        if services.get("youtube") is not True:
            continue
        if (row.get("info") or {}).get("auth"):
            continue
        scored.append((float(row.get("score") or 0), "https://" + api))
    scored.sort(key=lambda pair: -pair[0])
    apis = [api for _score, api in scored]
    for seed in SEEDS:
        if seed not in apis:
            apis.append(seed)
    _dir_state.update({"at": now, "apis": apis})
    return list(apis)


def _post(api: str, body: dict, timeout: float = 10.0) -> dict:
    """POST the cobalt payload; tolerate both the current and the legacy path."""
    data = json.dumps(body).encode("utf-8")
    headers = {"User-Agent": UA, "Accept": "application/json",
               "Content-Type": "application/json"}
    last = ""
    for path in ("/", "/api/json"):
        req = urllib.request.Request(api.rstrip("/") + path, data=data,
                                     headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8", "replace") or "{}")
        except urllib.error.HTTPError as exc:
            text = ""
            try:
                text = (exc.read() or b"")[:400].decode("utf-8", "replace")
            except Exception:  # noqa: BLE001
                text = ""
            try:
                parsed = json.loads(text or "{}")
            except Exception:  # noqa: BLE001
                parsed = {}
            if isinstance(parsed, dict) and parsed.get("status"):
                return parsed
            last = f"HTTP {exc.code} {text[:120]}"
        except Exception as exc:  # noqa: BLE001
            last = f"{type(exc).__name__}: {str(exc)[:120]}"
    raise RuntimeError(last or "no answer")


def _height(label) -> int:
    digits = "".join(ch for ch in str(label or "") if ch.isdigit())
    return int(digits) if digits else 0


def _read(data, api: str, quality: str) -> dict | None:
    """Normalise a cobalt answer - current, picker and legacy shapes alike."""
    if not isinstance(data, dict):
        return None
    status = str(data.get("status") or "")
    if status in ("tunnel", "redirect", "stream", "success") and data.get("url"):
        return {"backend": api, "url": str(data["url"]),
                "filename": str(data.get("filename") or ""),
                "height": _height(quality) or 0, "status": status}
    if status == "picker":
        items = [i for i in (data.get("picker") or [])
                 if isinstance(i, dict) and i.get("url")]
        if items:
            best = max(items, key=lambda i: _height(i.get("quality")))
            return {"backend": api, "url": str(best["url"]), "filename": "",
                    "height": _height(best.get("quality")), "status": status}
    return None


def attempt(api: str, video_url: str, quality: str = "1440") -> dict | None:
    """Ask exactly one instance. None when it refuses or cannot be reached."""
    body = {
        "url": video_url,
        "videoQuality": str(quality),
        "downloadMode": "auto",
        "filenameStyle": "basic",
        "youtubeVideoCodec": "h264",
    }
    try:
        data = _post(api, body)
    except Exception:  # noqa: BLE001
        return None
    return _read(data, api, quality)


def resolve(video_url: str, quality: str = "1440", errors=None) -> dict | None:
    """First instance that answers with a streamable URL wins."""
    deadline = time.time() + 25
    for api in directory():
        if time.time() > deadline:
            if errors is not None:
                errors.append("time budget spent")
            break
        got = attempt(api, video_url, quality)
        if got:
            return got
        if errors is not None:
            errors.append(f"{api}: no usable answer")
    return None
