#!/usr/bin/env bash
# 闭环统一入口（契约 closedloop-v1.4 §7.4）：环境预检→Mock 造数→TradeAgent 交易→Check 校验→汇总报告。
# 参数原样传给 closedloop.py。默认 all（S1–S4 共 9 子链）；--scenario S1|S2|S3|S4 单场景重放。
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="${PYTHON:-$ROOT/.venv/bin/python}"
[ -x "$PY" ] || PY=python3
exec "$PY" "$ROOT/scripts/closedloop.py" "$@"