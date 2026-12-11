#!/usr/bin/env bash
# 运行 RegressRadar smoke 核心链路（约 10 条）。参数原样传给 run_regression.py。
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="${PYTHON:-$ROOT/.venv/bin/python}"
[ -x "$PY" ] || PY=python3
exec "$PY" "$ROOT/scripts/run_regression.py" --suite smoke "$@"
