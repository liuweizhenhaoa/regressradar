#!/usr/bin/env bash
# 运行 RegressRadar full 全量自动用例。参数原样传给 run_regression.py。
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="${PYTHON:-$ROOT/.venv/bin/python}"
[ -x "$PY" ] || PY=python3
exec "$PY" "$ROOT/scripts/run_regression.py" --suite full "$@"
