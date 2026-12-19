#!/usr/bin/env bash
# GrabNova - start the FastAPI server (yt-dlp + optional aria2c).
set -euo pipefail
cd "$(dirname "$0")"

export PATH="$HOME/.local/bin:$(pwd)/bin:$PATH"
export PORT="${PORT:-8000}"
export HOST="${HOST:-0.0.0.0}"

exec python3 app.py
