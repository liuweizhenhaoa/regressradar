#!/usr/bin/env bash
# DEPRECATED (2026-12-10): 8765 本地开发入口不再维护。唯一入口是 8767 容器。
# 保留此脚本仅用于复现历史本地 SQLite 环境；默认拒绝启动，避免误用。
set -euo pipefail
if [ "${RADAR_ALLOW_LEGACY_8765:-0}" != "1" ]; then
  echo "scripts/dev.sh 已弃用：8765 不再维护，也不再作为推荐入口。" >&2
  echo "日常请使用：docker compose up -d，然后访问 http://127.0.0.1:8767" >&2
  echo "仅在必须复现历史本地环境时，设置 RADAR_ALLOW_LEGACY_8765=1 再运行。" >&2
  exit 1
fi
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
if [ ! -x .venv/bin/python ]; then python3 -m venv .venv; fi
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m playwright install chromium
npm ci
npm --prefix web ci
npm --prefix web run build
export RADAR_MODE=local RADAR_WORKER=1 RADAR_HOST=127.0.0.1
# Historical port only; not an entry point.
exec .venv/bin/python -m uvicorn backend.app:app --host 127.0.0.1 --port "${RADAR_PORT:-8765}"
