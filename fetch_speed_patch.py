from pathlib import Path
p = Path('app_real.py')
s = p.read_text()
a = '\ndef _is_bot_error(err: Exception) -> bool:'
assert s.count(a) == 1
s = s.replace(a, '\n_CLIENT_FALLBACKS = [["tv_downgraded"], None] + [c for c in _CLIENT_FALLBACKS if c not in (None, ["tv_downgraded"])]\n' + a, 1)
a = 'def _extract_info_with_fallback(url: str):\n    info = _speed_original_extract(url)'
b = '''def _extract_info_with_fallback(url: str):
    if _is_youtube_url(url):
        with _speed_lock:
            row = _speed_info.get(_normalize_media_url(url))
            if row and row[0] >= _speed_time.monotonic():
                return _speed_copy.deepcopy(row[1])
    info = _speed_original_extract(url)'''
assert s.count(a) == 1
s = s.replace(a, b, 1)
anchor = '\nimport time as _speed_time'
assert s.count(anchor) == 1
s = s.replace(anchor, '''
# Reuse a bounded set of processed YouTube player scripts on warm instances.
try:
    from yt_dlp.extractor.youtube.jsc._builtin.ejs import EJSBaseJCP as _EJSBaseJCP
    _EJSBaseJCP._ENABLE_PREPROCESSED_PLAYER_CACHE = True
except (ImportError, AttributeError):
    pass

def _prune_player_cache():
    try:
        from pathlib import Path
        files = sorted(Path('/tmp/grabnova-yt-cache/challenge-solver').glob('player*.json'),
                       key=lambda p: p.stat().st_mtime, reverse=True)
        for item in files[3:]:
            item.unlink(missing_ok=True)
    except OSError:
        pass
''' + anchor, 1)
s = s.replace('    info = _speed_original_extract(url)', '    _prune_player_cache()\n    info = _speed_original_extract(url)', 1)
compile(s, str(p), 'exec')
p.write_text(s)
print('GrabNova fetch optimization enabled')
