#!/usr/bin/env bash
# 串联 mock -> TradeAgent -> check -> Radar 的四系统 E2E；参数原样传给 e2e_pipeline.py。
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="${PYTHON:-$ROOT/.venv/bin/python}"
[ -x "$PY" ] || PY=python3
exec "$PY" "$ROOT/scripts/e2e_pipeline.py" "$@"
