#!/bin/sh
# Vercel build helper: install Python deps, prune bloat, fetch aria2c binary.
set -e
# Apply GrabNova source fixes (idempotent; exits 1 loudly if anchors are missing).
python3 patch_fix.py
pip install -r requirements.txt
python3 - <<'PY' || true
import os, glob, shutil, site

def rm(p):
    if os.path.isdir(p):
        shutil.rmtree(p, ignore_errors=True)
    elif os.path.isfile(p):
        try:
            os.remove(p)
        except Exception:
            pass

roots = []
try:
    roots += list(site.getsitepackages())
except Exception:
    pass
try:
    roots.append(site.getusersitepackages())
except Exception:
    pass
roots.append('.')
for root in roots:
    if not root or not os.path.isdir(root):
        continue
    # packaging toolchain is not needed at runtime
    for pat in ('pip*', 'setuptools*', 'wheel*', '_distutils*', 'pkg_resources*'):
        for p in glob.glob(os.path.join(root, pat)):
            rm(p)
    for dirpath, dirnames, filenames in os.walk(root):
        if '__pycache__' in dirnames:
            rm(os.path.join(dirpath, '__pycache__'))
            dirnames.remove('__pycache__')
        for f in filenames:
            if f.endswith(('.pyi', '.pyc')):
                rm(os.path.join(dirpath, f))
PY
mkdir -p bin
if [ ! -x bin/aria2c ]; then
  curl -fsSL -o /tmp/aria2.zip "https://github.com/abcfy2/aria2-static-build/releases/download/1.37.0/aria2-x86_64-linux-musl_static.zip" || true
  python3 -c "import zipfile,shutil,os;zipfile.ZipFile('/tmp/aria2.zip').extractall('/tmp/aria2x');[shutil.copy2(os.path.join(r,f),'bin/aria2c') or os.chmod('bin/aria2c',0o755) for r,_,fs in os.walk('/tmp/aria2x') for f in fs if f=='aria2c']" || true
fi
rm -rf /tmp/aria2x /tmp/aria2.zip
if [ ! -x bin/quickjs ]; then
  curl -fsSL -o /tmp/qjs "https://github.com/quickjs-ng/quickjs/releases/download/v0.10.1/qjs-linux-x86_64" || true
  python3 -c "import shutil,os;shutil.copy2('/tmp/qjs','bin/quickjs');os.chmod('bin/quickjs',0o755);shutil.copy2('/tmp/qjs','bin/qjs');os.chmod('bin/qjs',0o755)" || true
fi
rm -f /tmp/qjs
echo "fetch_bins done: $(ls -la bin/ 2>/dev/null || echo no-bin)"
