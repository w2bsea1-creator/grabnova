"""Free YouTube backends that do not need cookies, an account, or our own relay.

The relay (a Cloudflare Worker, or relay-node on a home connection) is the fast
path, but it depends on an address YouTube tolerates. This module adds the other
free trick - the one "save from" style sites lean on: let a public
Piped/Invidious instance do the extraction for us and stream the bytes through
that instance's own proxy.

Everything here is best-effort and self-checking:
  * a dead instance is skipped, not raised
  * the first instance that answers wins, and its proxy URL is what we stream
  * nothing is cached across videos, so a broken instance never sticks around

A format coming from here carries the format id prefix "ext:" so the rest of the
app can tell it apart from a relay format (which is "relay:<client|url>").
"""

from __future__ import annotations

import base64
import json
import time
import urllib.error
import urllib.parse
import urllib.request

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
EXT_PREFIX = "ext:"

PIPED_INSTANCES = [
    "https://pipedapi.kavin.rocks",
    "https://pipedapi.adminforge.de",
    "https://pipedapi.leptons.xyz",
    "https://api.piped.private.coffee",
    "https://pipedapi.drgns.space",
]

INVIDIOUS_INSTANCES = [
    "https://inv.nadeko.net",
    "https://invidious.nerdvpn.de",
    "https://yewtu.be",
    "https://iv.melmac.space",
    "https://invidious.f5.si",
]


# The lists below are the 2025 documentation lists and most of those hosts are
# gone. Two community datasets are re-generated every hour from live probes, so
# the instances that answer *today* are read at runtime instead of trusted from
# a hardcoded list. The bundled lists stay as the last resort.
LIVE_SOURCES = {
    "piped": "https://raw.githubusercontent.com/jayxdcode/piped-instances/main/public/minimal.json",
    "invidious": "https://raw.githubusercontent.com/train233kei/invidious-watch/main/instances.json",
}
LIVE_TTL = 900.0
_live_state: dict = {"at": 0.0, "piped": [], "invidious": []}


def live_lists(timeout: float = 8.0) -> tuple:
    """(piped, invidious) hosts that a live prober saw working, newest first."""
    now = time.time()
    if now - _live_state["at"] < LIVE_TTL and (_live_state["piped"] or _live_state["invidious"]):
        return list(_live_state["piped"]), list(_live_state["invidious"])

    piped: list = []
    invidious: list = []
    try:
        data = _get(LIVE_SOURCES["piped"], timeout)
        for row in (data.get("instances") or []):
            api = str((row or {}).get("api_url") or "").strip().rstrip("/")
            if api.startswith("http") and row.get("isLatest") is not False:
                piped.append(api)
    except Exception:  # noqa: BLE001
        pass
    try:
        data = _get(LIVE_SOURCES["invidious"], timeout)
        video = ((data.get("endpoints") or {}).get("video") or {})
        for url in (video.get("working_instances") or []):
            if isinstance(url, str) and url.startswith("http"):
                invidious.append(url.rstrip("/"))
    except Exception:  # noqa: BLE001
        pass

    _live_state.update({"at": now, "piped": piped, "invidious": invidious})
    return list(piped), list(invidious)


def lists() -> tuple:
    """Live instances first, then the bundled fallbacks, without duplicates."""
    live_piped, live_invidious = live_lists()
    piped = list(dict.fromkeys(live_piped + PIPED_INSTANCES))
    invidious = list(dict.fromkeys(live_invidious + INVIDIOUS_INSTANCES))
    return piped, invidious


def encode_ext(url: str) -> str:
    raw = base64.urlsafe_b64encode(url.encode("utf-8")).decode("ascii").rstrip("=")
    return EXT_PREFIX + raw


def decode_ext(format_id: str):
    if not str(format_id).startswith(EXT_PREFIX):
        return None
    raw = str(format_id)[len(EXT_PREFIX):]
    pad = "=" * (-len(raw) % 4)
    try:
        return base64.urlsafe_b64decode(raw + pad).decode("utf-8")
    except Exception:  # noqa: BLE001
        return None


def is_ext(format_id) -> bool:
    return str(format_id or "").startswith(EXT_PREFIX)


def _get(url: str, timeout: float = 10.0) -> dict:
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "application/json",
        "Accept-Language": "en-US,en;q=0.9",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", "replace")
    return json.loads(raw or "{}")


def _mb(size) -> float:
    try:
        return round(int(size) / 1048576, 2)
    except Exception:  # noqa: BLE001
        return 0.0


def _piped(base: str, vid: str) -> dict:
    data = _get(f"{base}/streams/{vid}")
    rows = []
    for s in (data.get("videoStreams") or []):
        if not s.get("url"):
            continue
        mime = str(s.get("mimeType") or "")
        rows.append({
            "url": s["url"],
            "itag": str(s.get("itag") or ""),
            "quality": s.get("quality") or "",
            "height": int(str(s.get("height") or 0).replace("p", "") or 0),
            "ext": "webm" if "webm" in mime else "mp4",
            "has_audio": bool(s.get("videoOnly") is False),
            "filesize": s.get("contentLength") or 0,
            "codec": s.get("codec") or "",
        })
    for s in (data.get("audioStreams") or []):
        if not s.get("url"):
            continue
        rows.append({
            "url": s["url"],
            "itag": str(s.get("itag") or ""),
            "quality": f"audio · {s.get('bitrate') or ''}".strip(" ·"),
            "height": 0,
            "ext": "mp4" if "mp4" in str(s.get("mimeType") or "") else "webm",
            "has_audio": True,
            "filesize": s.get("contentLength") or 0,
            "codec": s.get("codec") or "",
        })
    if not rows:
        raise RuntimeError("piped: no streams")
    return {
        "backend": "piped",
        "base": base,
        "title": data.get("title") or "video",
        "duration": int(data.get("duration") or 0),
        "thumbnail": data.get("thumbnailUrl") or "",
        "rows": rows,
    }


def _invidious(base: str, vid: str) -> dict:
    data = _get(f"{base}/api/v1/videos/{vid}")
    rows = []
    for s in (data.get("formatStreams") or []):
        rows.append({
            "url": s.get("url") or "",
            "itag": str(s.get("itag") or ""),
            "quality": s.get("qualityLabel") or s.get("quality") or "",
            "height": int(s.get("height") or 0),
            "ext": "webm" if "webm" in str(s.get("type") or "") else "mp4",
            "has_audio": True,
            "filesize": s.get("size") or 0,
            "codec": "",
        })
    for s in (data.get("adaptiveFormats") or []):
        is_audio = str(s.get("type") or "").startswith("audio/")
        rows.append({
            "url": s.get("url") or "",
            "itag": str(s.get("itag") or ""),
            "quality": s.get("qualityLabel") or ("audio · " + str(s.get("bitrate") or "")).strip(" ·"),
            "height": 0 if is_audio else int(s.get("height") or 0),
            "ext": "webm" if "webm" in str(s.get("type") or "") else "mp4",
            "has_audio": is_audio,
            "filesize": s.get("clen") or s.get("size") or 0,
            "codec": s.get("encoding") or "",
        })
    rows = [r for r in rows if r["url"]]
    if not rows:
        raise RuntimeError("invidious: no streams")
    return {
        "backend": "invidious",
        "base": base,
        "title": data.get("title") or "video",
        "duration": int(data.get("lengthSeconds") or 0),
        "thumbnail": data.get("videoThumbnails", [{}])[-1].get("url") if data.get("videoThumbnails") else "",
        "rows": rows,
    }


def _proxied(backend: str, base: str, row: dict, vid: str) -> str:
    """A URL we can Range-fetch from our own server, through the instance."""
    if backend == "invidious":
        # Invidious' own proxy endpoint: it fetches from googlevideo for us and
        # honours Range, which is the whole point.
        itag = row.get("itag") or ""
        return f"{base}/latest_version?id={vid}&itag={itag}&local=true"
    return row.get("url") or ""


def _payload(found: dict, vid: str) -> dict:
    options = []
    seen = set()
    for row in found["rows"]:
        stream = _proxied(found["backend"], found["base"], row, vid)
        if not stream or stream in seen:
            continue
        seen.add(stream)
        label = row.get("quality") or f"{row.get('height') or 0}p"
        if row.get("height"):
            label = f"{row['height']}p"
            if row.get("ext"):
                label += f" · {row['ext']}"
            if row.get("filesize"):
                label += f" · {_mb(row['filesize'])} MB"
        options.append({
            "format_id": encode_ext(stream),
            "height": row.get("height") or 0,
            "quality": label,
            "ext": row.get("ext") or "mp4",
            "has_audio": bool(row.get("has_audio")),
            "filesize": int(row.get("filesize") or 0) or None,
        })
    options.sort(key=lambda f: (0 if f["has_audio"] and f["height"] else
                                1 if f["height"] else 2, -(f["height"] or 0)))
    return {
        "title": found["title"],
        "duration": found["duration"],
        "thumbnail": found["thumbnail"],
        "options": options,
        "backend": found["backend"],
        "base": found["base"],
    }


def resolve(vid: str, timeout: float = 10.0):
    """Try every public instance once. Returns (payload, errors).

    Invidious goes first: its proxy endpoint is the one that answers with a real
    206 and a video/mp4 body, which is what a download needs. Piped hands back
    googlevideo URLs bound to the instance's own address, so they only work when
    the instance also proxies them.
    """
    errors = []
    piped, invidious = lists()
    order = ([("invidious", b) for b in invidious] + [("piped", b) for b in piped])
    for kind, base in order:
        host = urllib.parse.urlsplit(base).hostname or base
        try:
            found = _invidious(base, vid) if kind == "invidious" else _piped(base, vid)
            return _payload(found, vid), errors
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{kind} {host}: {type(exc).__name__}")
    return None, errors
