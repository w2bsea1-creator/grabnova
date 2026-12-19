from pathlib import Path
import os
p = Path('app_real.py')
s = p.read_text()
anchor = '    opts.update(_cookie_opts())\n    return opts'
assert s.count(anchor) == 1
s = s.replace(anchor, '    opts.update(_cookie_opts())\n    opts["cachedir"] = "/tmp/grabnova-yt-cache"\n    opts["concurrent_fragment_downloads"] = 8\n    return opts', 1)
anchor = '\ndef get_video_info(url: str) -> dict:'
assert s.count(anchor) == 1
patch = '''
# Short-lived in-process extraction cache: a miss always falls back to a fresh extraction.
import time as _speed_time
import threading as _speed_threading
import copy as _speed_copy
_speed_lock = _speed_threading.Lock()
_speed_info = {}
_speed_original_extract = _extract_info_with_fallback
_speed_original_download = _download_with_fallback

def _extract_info_with_fallback(url: str):
    info = _speed_original_extract(url)
    if _is_youtube_url(url) and isinstance(info, dict) and info.get('formats') and info.get('_type', 'video') == 'video':
        key = _normalize_media_url(url)
        with _speed_lock:
            now = _speed_time.monotonic()
            for old in list(_speed_info):
                if _speed_info[old][0] < now:
                    _speed_info.pop(old, None)
            if len(_speed_info) >= 16:
                _speed_info.pop(next(iter(_speed_info)))
            _speed_info[key] = (now + 90, _speed_copy.deepcopy(info))
    return info

def _download_with_fallback(url: str, ydl_opts: dict) -> None:
    key = _normalize_media_url(url)
    cached = None
    if _is_youtube_url(key):
        with _speed_lock:
            row = _speed_info.get(key)
            if row and row[0] >= _speed_time.monotonic():
                cached = _speed_copy.deepcopy(row[1])
            elif row:
                _speed_info.pop(key, None)
    if cached:
        try:
            with yt_dlp.YoutubeDL(dict(ydl_opts)) as ydl:
                ydl.process_ie_result(cached, download=True)
            return
        except Exception:
            with _speed_lock:
                _speed_info.pop(key, None)
    return _speed_original_download(url, ydl_opts)
'''
s = s.replace(anchor, '\n' + patch + anchor, 1)
compile(s, str(p), 'exec')
p.write_text(s)
if Path('bin/aria2c').exists():
    os.chmod('bin/aria2c', 0o755)
print('GrabNova fast cache, parallel fragments, and aria2c permissions enabled')
