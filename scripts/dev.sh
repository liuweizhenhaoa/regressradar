#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
if [ ! -x .venv/bin/python ]; then python3 -m venv .venv; fi
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m playwright install chromium
npm ci
npm --prefix web ci
npm --prefix web run build
export RADAR_MODE=local RADAR_WORKER=1 RADAR_HOST=127.0.0.1
exec .venv/bin/python -m uvicorn backend.app:app --host 127.0.0.1 --port "${RADAR_PORT:-8765}"
