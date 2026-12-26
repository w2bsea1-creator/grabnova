"""Public cobalt instances: the YouTube backend that needs nothing from us.

The relay needs an address YouTube tolerates, and owning one costs a card. This
module takes the other road - the one the "save from" sites take - a public
cobalt instance does the extraction on *its* clean address, then hands back a
URL that streams the finished file. Nothing to host, nothing to pay, no cookies.

The instance list is not hardcoded in the hope of staying alive: it is read from
the community tracker (instances.cobalt.best), filtered down to the instances
that report YouTube working and require no API key, and sorted by score. A small
seed list is appended in case the tracker itself is unreachable.

Everything is best-effort. A dead or keyed instance is skipped, never raised.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

UA = "GrabNova/1.0 (+https://grabnova.vercel.app)"
DIRECTORY = "https://instances.cobalt.best/instances.json"

SEEDS = [
    "https://cobalt-api.kwiatekmiki.com",
    "https://cobalt-backend.canine.tools",
]

_dir_state: dict = {"at": 0.0, "apis": []}


def directory(timeout: float = 8.0) -> list:
    """YouTube-capable, key-free cobalt APIs, best score first."""
    now = time.time()
    if _dir_state["apis"] and now - _dir_state["at"] < 3600:
        return list(_dir_state["apis"])
    rows = []
    try:
        req = urllib.request.Request(DIRECTORY, headers={
            "User-Agent": UA, "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            rows = json.loads(resp.read().decode("utf-8", "replace") or "[]")
    except Exception:  # noqa: BLE001
        rows = []
    scored = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        api = str(row.get("api") or "").strip()
        if not api or row.get("online") is False:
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


def _post(api: str, body: dict, timeout: float = 25.0) -> dict:
    """POST the cobalt payload; tolerate both the new and the old path."""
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


def resolve(video_url: str, quality: str = "1440", errors=None) -> dict | None:
    """First instance that answers with a streamable URL wins."""
    body = {
        "url": video_url,
        "videoQuality": str(quality),
        "downloadMode": "auto",
        "filenameStyle": "basic",
        "youtubeVideoCodec": "h264",
    }
    for api in directory()[:8]:
        try:
            data = _post(api, body)
        except Exception as exc:  # noqa: BLE001
            if errors is not None:
                errors.append(f"{api}: {str(exc)[:90]}")
            continue
        if not isinstance(data, dict):
            if errors is not None:
                errors.append(f"{api}: unreadable answer")
            continue
        status = str(data.get("status") or "")
        if status in ("tunnel", "redirect") and data.get("url"):
            return {"backend": api, "url": str(data["url"]),
                    "filename": str(data.get("filename") or ""),
                    "height": _height(quality) or 0, "status": status}
        if status == "picker":
            items = [i for i in (data.get("picker") or []) if isinstance(i, dict)
                     and i.get("url")]
            if items:
                best = max(items, key=lambda i: _height(i.get("quality")))
                return {"backend": api, "url": str(best["url"]),
                        "filename": "", "height": _height(best.get("quality")),
                        "status": status}
        code = ((data.get("error") or {}).get("code") if isinstance(data.get("error"), dict)
                else None) or status or "error"
        if errors is not None:
            errors.append(f"{api}: {code}")
    return None
