# Backend-only hardening and shared metadata cache patch for GrabNova.
# Executed at build time after the existing auth/download/fetch patches.
from pathlib import Path as _GNPath
_gnp = _GNPath('app_real.py')
_gns = _gnp.read_text()
_gnmark = '# GN_BACKEND_HARDENING_V1'
if _gnmark not in _gns:
    _gnanchor = '\n@app.middleware("http")'
    assert _gns.count(_gnanchor) == 1, 'get_video_info patch anchor changed'
    _gninsert = r'''

# GN_BACKEND_HARDENING_V1
# Shared cache stores display metadata only; signed media URLs are never persisted.
import hashlib as _gn_hashlib
import ipaddress as _gn_ipaddress
import socket as _gn_socket
import threading as _gn_threading
import time as _gn_time
from urllib.parse import urlsplit as _gn_urlsplit, quote as _gn_quote
from urllib.request import Request as _gnRequest, urlopen as _gn_urlopen
from urllib.error import HTTPError as _gnHTTPError
from collections import OrderedDict as _gnOrderedDict

_GN_CACHE_TTL = 240
_GN_CACHE_TABLE = 'grabnova_video_metadata_cache'
_GN_LOCAL_META = _gnOrderedDict()
_GN_META_LOCK = _gn_threading.RLock()
_GN_WORK_LOCK = _gn_threading.BoundedSemaphore(6)
_GN_DOWNLOAD_LOCK = _gn_threading.BoundedSemaphore(3)
_GN_CACHE_URL = (SUPABASE_URL.rstrip('/') + '/rest/v1/' + _GN_CACHE_TABLE)

def _gn_validate_public_url(raw_url):
    raw_url = str(raw_url or '').strip()
    if not raw_url or len(raw_url) > 4096:
        raise ValueError('Please enter a valid video link.')
    try:
        u = _gn_urlsplit(raw_url)
        host = (u.hostname or '').rstrip('.').lower()
        if u.scheme.lower() not in ('http', 'https') or not host or u.username or u.password:
            raise ValueError('Only public HTTP or HTTPS video links are supported.')
        if host in ('localhost', 'localhost.localdomain') or host.endswith(('.localhost', '.local', '.internal', '.test')):
            raise ValueError('Private or local network links are not allowed.')
        try:
            ip = _gn_ipaddress.ip_address(host)
            if not ip.is_global:
                raise ValueError('Private or local network links are not allowed.')
        except ValueError as e:
            if 'not allowed' in str(e):
                raise
            # DNS check also blocks hostnames resolving to private/link-local addresses.
            try:
                for item in _gn_socket.getaddrinfo(host, u.port or (443 if u.scheme.lower() == 'https' else 80), type=_gn_socket.SOCK_STREAM):
                    addr = _gn_ipaddress.ip_address(item[4][0].split('%')[0])
                    if not addr.is_global:
                        raise ValueError('Private or local network links are not allowed.')
            except _gn_socket.gaierror:
                pass  # yt-dlp provides the normal unreachable-host error.
        return raw_url
    except ValueError:
        raise
    except Exception:
        raise ValueError('Please enter a valid video link.')

def _gn_cache_key(url):
    normalized = _normalize_media_url(url)
    return _gn_hashlib.sha256(normalized.encode('utf-8')).hexdigest()

def _gn_db_headers():
    key = SUPABASE_SERVICE_KEY
    return {'apikey': key, 'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'}

def _gn_shared_get(cache_key):
    try:
        key = SUPABASE_SERVICE_KEY
        if not key:
            return None
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')
        url = (_GN_CACHE_URL + '?select=payload&cache_key=eq.' + cache_key +
               '&expires_at=gt.' + _gn_quote(now, safe=''))
        req = _gnRequest(url, headers=_gn_db_headers(), method='GET')
        with _gn_urlopen(req, timeout=1.2) as resp:
            rows = json.loads(resp.read(65536).decode('utf-8'))
        return rows[0].get('payload') if rows else None
    except Exception:
        return None

def _gn_shared_put(cache_key, payload):
    try:
        key = SUPABASE_SERVICE_KEY
        if not key:
            return
        from datetime import datetime, timedelta, timezone
        now = datetime.now(timezone.utc)
        row = {'cache_key': cache_key, 'payload': payload,
               'expires_at': (now + timedelta(seconds=_GN_CACHE_TTL)).isoformat(),
               'updated_at': now.isoformat()}
        req = _gnRequest(_GN_CACHE_URL + '?on_conflict=cache_key',
            data=json.dumps(row, separators=(',', ':')).encode('utf-8'),
            headers={**_gn_db_headers(), 'Prefer': 'resolution=merge-duplicates,return=minimal'}, method='POST')
        with _gn_urlopen(req, timeout=1.2) as resp:
            resp.read(1024)
    except Exception:
        pass  # cache is an optimization, never a reason to fail a fetch

def _gn_metadata_get(cache_key):
    now = _gn_time.monotonic()
    with _GN_META_LOCK:
        row = _GN_LOCAL_META.get(cache_key)
        if row and row[0] > now:
            _GN_LOCAL_META.move_to_end(cache_key)
            return row[1]
        if row:
            _GN_LOCAL_META.pop(cache_key, None)
    data = _gn_shared_get(cache_key)
    if isinstance(data, dict) and data.get('success') and isinstance(data.get('options'), list):
        with _GN_META_LOCK:
            _GN_LOCAL_META[cache_key] = (now + _GN_CACHE_TTL, data)
            while len(_GN_LOCAL_META) > 128:
                _GN_LOCAL_META.popitem(last=False)
        return data
    return None

def _gn_metadata_put(cache_key, result):
    # The response contains only UI metadata and format identifiers, never media URLs/cookies.
    payload = {k: result.get(k) for k in ('success', 'title', 'thumbnail', 'duration', 'platform', 'options')}
    if not payload.get('success') or not isinstance(payload.get('options'), list):
        return
    with _GN_META_LOCK:
        _GN_LOCAL_META[cache_key] = (_gn_time.monotonic() + _GN_CACHE_TTL, payload)
        _GN_LOCAL_META.move_to_end(cache_key)
        while len(_GN_LOCAL_META) > 128:
            _GN_LOCAL_META.popitem(last=False)
    _gn_shared_put(cache_key, payload)

_GN_ORIG_GET_INFO = get_video_info
_GN_ORIG_DOWNLOAD_FALLBACK = _download_with_fallback

def get_video_info(url: str) -> dict:
    url = _gn_validate_public_url(url)
    normalized = _normalize_media_url(url)
    cache_key = _gn_cache_key(normalized)
    cached = _gn_metadata_get(cache_key)
    if cached:
        result = dict(cached)
        result['url'] = normalized
        return result
    if not _GN_WORK_LOCK.acquire(timeout=0.15):
        raise RuntimeError('The video service is busy. Please retry in a few seconds.')
    try:
        result = _GN_ORIG_GET_INFO(normalized)
        if isinstance(result, dict):
            result['url'] = normalized
            _gn_metadata_put(cache_key, result)
        return result
    finally:
        _GN_WORK_LOCK.release()

def _download_with_fallback(url: str, ydl_opts: dict) -> None:
    url = _gn_validate_public_url(url)
    if not _GN_DOWNLOAD_LOCK.acquire(timeout=0.2):
        raise RuntimeError('Too many downloads are running. Please retry shortly.')
    try:
        return _GN_ORIG_DOWNLOAD_FALLBACK(url, ydl_opts)
    finally:
        _GN_DOWNLOAD_LOCK.release()
'''
    _gns = _gns.replace(_gnanchor, _gninsert + _gnanchor, 1)
    compile(_gns, str(_gnp), 'exec')
    _gnp.write_text(_gns)
print('GrabNova backend cache, URL safety, and concurrency guards enabled')
