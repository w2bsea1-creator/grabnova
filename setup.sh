#!/usr/bin/env bash
set -euo pipefail

echo "==> Installing Python dependencies..."
python3 -m pip install -r requirements.txt uvicorn

mkdir -p "$HOME/.local/bin"

if ! command -v aria2c >/dev/null 2>&1; then
  echo "==> Installing aria2c (static build)..."
  TMP=$(mktemp -d)
  curl -L -o "$TMP/aria2.zip" "https://github.com/abcfy2/aria2-static-build/releases/download/1.37.0/aria2-x86_64-linux-musl_static.zip"
  unzip -o "$TMP/aria2.zip" -d "$TMP/aria2"
  cp "$TMP/aria2/aria2c" "$HOME/.local/bin/aria2c"
  chmod +x "$HOME/.local/bin/aria2c"
  rm -rf "$TMP"
else
  echo "==> aria2c already installed: $(command -v aria2c)"
fi

if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "==> Installing ffmpeg (static build)..."
  TMP=$(mktemp -d)
  curl -L -o "$TMP/ffmpeg.tar.xz" "https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-amd64-static.tar.xz"
  tar -xf "$TMP/ffmpeg.tar.xz" -C "$TMP"
  FDIR=$(find "$TMP" -maxdepth 2 -type f -name ffmpeg | head -1 | xargs dirname)
  cp "$FDIR/ffmpeg" "$HOME/.local/bin/ffmpeg"
  cp "$FDIR/ffprobe" "$HOME/.local/bin/ffprobe"
  chmod +x "$HOME/.local/bin/ffmpeg" "$HOME/.local/bin/ffprobe"
  rm -rf "$TMP"
else
  echo "==> ffmpeg already installed: $(command -v ffmpeg)"
fi

echo "==> Done."
echo "    aria2c: $(aria2c --version | head -1)"
echo "    ffmpeg: $(ffmpeg -version | head -1)"
echo "    yt-dlp: $(python3 -m yt_dlp --version)"
