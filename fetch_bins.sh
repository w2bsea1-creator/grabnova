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
# --- PO token provider, *script mode* --------------------------------------
# Builds the bgutil provider server into bin/ so app.py can generate YouTube
# PO tokens inside this function (no extra host / no extra quota needed).
# Notes from testing: canvas has no references in the server source (it is only
# an optional jsdom dependency), so --ignore-scripts is safe and avoids a native
# build. `npm prune --omit=dev` takes the bundle from ~200MB down to ~71MB.
# Every step is guarded: a failure here must never break the deployment.
POT_VER="2.0.2"
POT_SRC="/tmp/bgutil-pot-src"
POT_DEST="$PWD/bin/bgutil-pot-server"
POT_MAX_MB=120
if [ "${GN_POT_SCRIPT:-on}" != "off" ]; then
  if [ -f "$POT_DEST/build/main.js" ]; then
    echo "pot: bundle already present"
  elif ! command -v git >/dev/null 2>&1 || ! command -v npm >/dev/null 2>&1; then
    echo "pot: git/npm missing in build image - skipping script mode"
  else
    rm -rf "$POT_SRC"
    if git clone --depth 1 --branch "$POT_VER" https://github.com/Brainicism/bgutil-ytdlp-pot-provider.git "$POT_SRC" >/tmp/pot_clone.log 2>&1; then
      echo "pot: cloned $POT_VER"
      if ( cd "$POT_SRC/server" && npm ci --no-audit --no-fund --ignore-scripts >/tmp/pot_npm.log 2>&1 \
           && npx tsc >/tmp/pot_tsc.log 2>&1 ); then
        ( cd "$POT_SRC/server" && npm prune --omit=dev >/dev/null 2>&1 ) || true
        if [ -f "$POT_SRC/server/build/main.js" ] && ( cd "$POT_SRC/server" && timeout 30 node build/main.js --help >/tmp/pot_run.log 2>&1 ); then
          SIZE_MB=$(du -sm "$POT_SRC/server" | cut -f1)
          if [ "${SIZE_MB:-999}" -le "$POT_MAX_MB" ]; then
            rm -rf "$POT_DEST"
            mkdir -p "$PWD/bin"
            cp -r "$POT_SRC/server" "$POT_DEST"
            echo "pot: script mode bundled (${SIZE_MB}MB)"
          else
            echo "pot: bundle too large (${SIZE_MB}MB > ${POT_MAX_MB}MB) - skipping"
          fi
        else
          echo "pot: provider server did not start - skipping script mode"
          tail -5 /tmp/pot_tsc.log /tmp/pot_run.log 2>/dev/null || true
        fi
      else
        echo "pot: npm/tsc failed - skipping script mode"
        tail -5 /tmp/pot_npm.log /tmp/pot_tsc.log 2>/dev/null || true
      fi
    else
      echo "pot: clone failed - skipping script mode"
      tail -5 /tmp/pot_clone.log 2>/dev/null || true
    fi
    rm -rf "$POT_SRC"
  fi
fi
if command -v node >/dev/null 2>&1; then echo "pot: node $(node --version 2>/dev/null)"; else echo "pot: node NOT available in build image"; fi

echo "fetch_bins done: $(ls -la bin/ 2>/dev/null || echo no-bin)"
