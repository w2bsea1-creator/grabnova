#!/bin/sh
# Vercel build helper: install Python deps, prune bloat, fetch aria2c binary.
set -e
# Source fixes are committed directly now: no build-time patching. (The old
# patch step also rewrote the email/password login, which no longer exists.)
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
# --- lean ffmpeg -----------------------------------------------------------
# imageio-ffmpeg ships one 172MB ffmpeg 9 binary, and the Python function bundle
# is capped at 225MB total. Swap in a 66MB static build (libx264/aac/mp3lame/
# opus - enough for merging and remuxing) and drop the oversized one, otherwise
# there is no room left for the PO-token provider.
mkdir -p bin
if [ ! -x bin/ffmpeg ] && command -v npm >/dev/null 2>&1; then
  TMPFF="/tmp/gn-ffmpeg"
  rm -rf "$TMPFF" && mkdir -p "$TMPFF"
  if ( cd "$TMPFF" && npm pack @ffmpeg-installer/linux-x64 >/tmp/ffmpeg_npm.log 2>&1 && tar xzf ./*.tgz >>/tmp/ffmpeg_npm.log 2>&1 ); then
    if [ -f "$TMPFF/package/ffmpeg" ]; then
      cp "$TMPFF/package/ffmpeg" bin/ffmpeg && chmod +x bin/ffmpeg
      if bin/ffmpeg -version >/dev/null 2>&1; then
        echo "ffmpeg: lean static build installed ($(du -m bin/ffmpeg | cut -f1)MB)"
      else
        echo "ffmpeg: downloaded binary is not runnable - keeping bundled one"
        rm -f bin/ffmpeg
      fi
    else
      echo "ffmpeg: package layout unexpected - keeping bundled one"
    fi
  else
    echo "ffmpeg: download failed - keeping bundled one"
    tail -3 /tmp/ffmpeg_npm.log 2>/dev/null || true
  fi
  rm -rf "$TMPFF"
fi
# Only shrink imageio-ffmpeg once a working replacement is in place.
if [ -x bin/ffmpeg ]; then
  python3 - <<'PYEOF' || true
import os
dirs = []
try:
    import imageio_ffmpeg
    dirs.append(os.path.join(os.path.dirname(imageio_ffmpeg.__file__), "binaries"))
except Exception:
    pass
try:
    import site
    dirs += [os.path.join(sp, "imageio_ffmpeg", "binaries") for sp in site.getsitepackages()]
except Exception:
    pass
freed = 0
for d in dirs:
    if not os.path.isdir(d):
        continue
    for name in os.listdir(d):
        p = os.path.join(d, name)
        try:
            if os.path.isfile(p) and os.path.getsize(p) > 20 * 1024 * 1024:
                freed += os.path.getsize(p)
                os.remove(p)
        except OSError:
            pass
print(f"ffmpeg: pruned {freed // (1024 * 1024)}MB of oversized imageio-ffmpeg binaries")
PYEOF
fi

# --- JS runtime for script mode --------------------------------------------
# The Python runtime image has no node/deno (/api/health reported
# js_runtime: null), so ship the node binary itself: 118MB raw is impossible in
# a 225MB bundle, so it is stored xz-packed (~27MB) and unpacked into /tmp on
# first use by app.py.
mkdir -p bin
if [ ! -f bin/node.xz ] && command -v npm >/dev/null 2>&1; then
  TMPNODE="/tmp/gn-node"
  rm -rf "$TMPNODE" && mkdir -p "$TMPNODE"
  if ( cd "$TMPNODE" && npm pack node-linux-x64@22.20.0 >/tmp/node_npm.log 2>&1 && tar xzf ./*.tgz package/bin/node >>/tmp/node_npm.log 2>&1 ); then
    if [ -x "$TMPNODE/package/bin/node" ] && "$TMPNODE/package/bin/node" --version >/dev/null 2>&1; then
      python3 - "$TMPNODE/package/bin/node" "$PWD/bin/node.xz" <<'PYEOF' || true
import lzma, shutil, sys
src, dst = sys.argv[1], sys.argv[2]
with open(src, "rb") as fh, lzma.open(dst, "wb", preset=3) as out:
    shutil.copyfileobj(fh, out, 4 * 1024 * 1024)
PYEOF
      if [ -f bin/node.xz ]; then
        echo "node: bundled $(du -m bin/node.xz | cut -f1)MB xz ($("$TMPNODE/package/bin/node" --version))"
      else
        echo "node: xz packing failed - script mode will stay off"
      fi
    else
      echo "node: downloaded binary did not run - script mode will stay off"
    fi
  else
    echo "node: package download failed - script mode will stay off"
    tail -3 /tmp/node_npm.log 2>/dev/null || true
  fi
  rm -rf "$TMPNODE"
fi

# --- WARP egress (free) -----------------------------------------------------
# A valid PO token is not enough on Vercel: YouTube flags the datacenter IP and
# returns LOGIN_REQUIRED even when a token was generated (verified live). WARP
# gives a userspace WireGuard tunnel with a local SOCKS5 proxy - no root, no TUN,
# no account and no card.
WARP_VER="v1.2.6"
if [ "${GN_WARP_BUNDLE:-on}" != "off" ] && [ ! -f bin/warp-plus.zip ]; then
  mkdir -p bin
  if curl -fsSL --retry 2 -o /tmp/warp-plus.zip \
      "https://github.com/bepass-org/warp-plus/releases/download/$WARP_VER/warp-plus_linux-amd64.zip"; then
    if python3 - <<'PYEOF'
import zipfile, sys
try:
    with zipfile.ZipFile('/tmp/warp-plus.zip') as z:
        big = [i for i in z.infolist() if not i.is_dir() and i.file_size > 1_000_000]
        if not big:
            sys.exit(1)
except Exception:
    sys.exit(1)
PYEOF
    then
      cp /tmp/warp-plus.zip bin/warp-plus.zip
      echo "warp: bundled $(du -m bin/warp-plus.zip | cut -f1)MB ($WARP_VER)"
    else
      echo "warp: archive layout unexpected - skipping"
    fi
  else
    echo "warp: download failed - skipping"
  fi
  rm -f /tmp/warp-plus.zip
fi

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
        # source maps are ~15MB and never loaded at runtime
        find "$POT_SRC/server" -name '*.map' -type f -delete 2>/dev/null || true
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
