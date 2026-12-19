#!/usr/bin/env bash
# GrabNova - install Python dependencies and the optional download helpers.
set -euo pipefail
cd "$(dirname "$0")"

echo "==> Installing Python dependencies"
python3 -m pip install --upgrade pip
python3 -m pip install -r requirements.txt

# aria2c speeds up downloads; ffmpeg is needed for MP3 extraction and merging.
if ! command -v aria2c >/dev/null 2>&1; then
  echo "==> aria2c not found (optional). Install it for 16-connection downloads:"
  echo "    sudo apt-get install -y aria2   # Debian/Ubuntu"
  echo "    brew install aria2              # macOS"
fi

if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "==> No system ffmpeg found - the bundled imageio-ffmpeg binary will be used."
fi

echo "==> Done. Start the server with: bash run.sh"
