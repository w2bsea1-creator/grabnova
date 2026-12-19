#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:$(pwd)/bin:$PATH"
PORT="${PORT:-8000}"
HOST="${HOST:-0.0.0.0}"
echo "Starting GrabNova on http://${HOST}:${PORT}"
exec python3 app.py
