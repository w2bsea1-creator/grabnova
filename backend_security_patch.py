# Remove backend service-role key fallback and add shared API rate limits + timing logs.
from pathlib import Path
import re
p = Path('app_real.py')
s = p.read_text()
marker = '# GN_BACKEND_SECURITY_V1'
if marker not in s:
    pattern = r'SUPABASE_SERVICE_KEY\s*=\s*os\.environ\.get\(\s*[\'\"]SUPABASE_SERVICE_KEY[\'\"]\s*,\s*[\'\"][^\'\"]*[\'\"]\s*,?\s*\)'
    s, n = re.subn(pattern, 'SUPABASE_SERVICE_KEY = os.environ.get("SUPABASE_SERVICE_KEY", "")', s, count=1, flags=re.S)
    assert n == 1, 'service-key fallback patch anchor not found'
    anchor = '\n@app.middleware("http")'
    assert s.count(anchor) >= 1, 'middleware patch anchor not found'
    patch = r'''

# GN_BACKEND_SECURITY_V1: shared per-IP limits and privacy-safe timing logs.
import time as _gsec_time
import threading as _gsec_threading
import hashlib as _gsec_hashlib
import urllib.request as _gsec_urllib
from collections import defaultdict as _gsec_defaultdict, deque as _gsec_deque
_GN_RATE_LOCK = _gsec_threading.Lock()
_GN_RATE = _gsec_defaultdict(_gsec_deque)
_GN_RATE_MAX_KEYS = 5000

def _gn_remote_rate_check(key, window, limit):
    try:
        token = _gsec_hashlib.sha256(key.encode('utf-8')).hexdigest()
        url = SUPABASE_URL.rstrip('/') + '/rest/v1/rpc/grabnova_consume_rate_limit'
        payload = json.dumps({'p_key': token, 'p_window_seconds': window, 'p_max_requests': limit}).encode('utf-8')
        req = _gsec_urllib.Request(url, data=payload, headers={
            'apikey': SUPABASE_SERVICE_KEY,
            'Authorization': 'Bearer ' + SUPABASE_SERVICE_KEY,
            'Content-Type': 'application/json'
        }, method='POST')
        with _gsec_urllib.urlopen(req, timeout=1.0) as response:
            return json.loads(response.read(64).decode('utf-8')) is True
    except Exception:
        return None  # use the process-local safety limit if Supabase is unavailable

@app.middleware("http")
async def gn_backend_rate_and_timing(request, call_next):
    path = request.url.path
    started = _gsec_time.monotonic()
    limits = {
        "/api/extract": (12, 60),
        "/grabnova.php": (12, 60),
        "/api/download": (5, 600),
    }
    try:
        if path in limits:
            limit, window = limits[path]
            ip = request.headers.get("x-real-ip") or (request.client.host if request.client else "unknown")
            key = path + ":" + ip[:80]
            remote_ok = await asyncio.to_thread(_gn_remote_rate_check, key, window, limit)
            if remote_ok is False:
                if path == "/api/download":
                    return JSONResponse({"detail": "Request limit reached. Please wait and try again."}, status_code=429, headers={"Retry-After": str(window)})
                return JSONResponse({"success": False, "error": "Too many requests. Please wait a moment and try again."}, status_code=429, headers={"Retry-After": str(window)})
            if remote_ok is None:
                now = _gsec_time.monotonic()
                with _GN_RATE_LOCK:
                    bucket = _GN_RATE[key]
                    while bucket and now - bucket[0] >= window:
                        bucket.popleft()
                    if len(bucket) >= limit:
                        return JSONResponse({"success": False, "error": "Too many requests. Please wait a moment and try again."}, status_code=429, headers={"Retry-After": str(window)})
                    bucket.append(now)
                    if len(_GN_RATE) > _GN_RATE_MAX_KEYS:
                        for stale in list(_GN_RATE)[:len(_GN_RATE)-_GN_RATE_MAX_KEYS]:
                            _GN_RATE.pop(stale, None)
        response = await call_next(request)
        if path.startswith("/api/") or path == "/grabnova.php":
            print("gn_api", path, response.status_code, int((_gsec_time.monotonic()-started)*1000), "ms")
        return response
    except Exception:
        if path.startswith("/api/") or path == "/grabnova.php":
            print("gn_api_error", path, int((_gsec_time.monotonic()-started)*1000), "ms")
        raise
'''
    s = s.replace(anchor, patch + anchor, 1)
    compile(s, str(p), 'exec')
    p.write_text(s)
print('GrabNova source-key fallback removed; shared API limits and timing logs enabled')
