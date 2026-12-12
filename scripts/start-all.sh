#!/usr/bin/env bash
# 按依赖顺序启动四系统：mock -> check -> TradeAgent -> Radar。
# 只启动当前未通过健康检查的服务；不 kill、不重启已在运行的服务。
# 目录可用环境变量覆盖：MOCK_DIR / CHECK_DIR / TRADEAGENT_DIR / RADAR_DIR。
set -euo pipefail

ROOT="${RADAR_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
MOCK_DIR="${MOCK_DIR:-$HOME/code/ai/mock-platform}"
CHECK_DIR="${CHECK_DIR:-$HOME/code/ai/check-platform}"
TRADEAGENT_DIR="${TRADEAGENT_DIR:-$HOME/code/person/TradeAgent}"
LOG_DIR="${START_ALL_LOG_DIR:-$ROOT/logs}"
PID_DIR="$LOG_DIR/start-all"
MOCK_PORT="${MOCK_PORT:-8081}"
CHECK_PORT="${CHECK_PORT:-8000}"
TRADE_PORT="${TRADE_PORT:-18080}"
RADAR_PORT="${RADAR_PORT:-8767}"
mkdir -p "$LOG_DIR" "$PID_DIR"

info() { printf '[start-all] %s\n' "$*"; }
fail() { printf '[start-all] ERROR: %s\n' "$*" >&2; exit 1; }

healthy() {
  local url="$1" pattern="${2:-}"
  curl -sf -m 3 -o /tmp/start-all-health.$$ "$url" 2>/dev/null || return 1
  [ -z "$pattern" ] || grep -q "$pattern" /tmp/start-all-health.$$
}

wait_healthy() {
  local name="$1" url="$2" pattern="${3:-}" limit="${4:-120}" log="${5:-}"
  local i started=$SECONDS elapsed
  for ((i = 1; i <= limit; i++)); do
    if healthy "$url" "$pattern"; then
      elapsed=$((SECONDS - started))
      info "$name is healthy: $url（等待 ${elapsed}s）"
      return 0
    fi
    sleep 1
  done
  elapsed=$((SECONDS - started))
  printf '[start-all] ERROR: %s did not become healthy after %ss: %s\n' "$name" "$elapsed" "$url" >&2
  if [ -n "$log" ] && [ -f "$log" ]; then
    printf '[start-all] last log lines (%s):\n' "$log" >&2
    tail -30 "$log" >&2 || true
  fi
  exit 1
}

start_mock() {
  if healthy "http://127.0.0.1:$MOCK_PORT/api/ready" '"status":"READY"'; then
    info "mock already healthy on $MOCK_PORT"
    return
  fi
  [ -x "$MOCK_DIR/start.sh" ] || fail "mock start.sh not found: $MOCK_DIR/start.sh"
  info "starting mock backend on $MOCK_PORT"
  (
    cd "$MOCK_DIR"
    START_FRONTEND=0 BACKEND_PORT="$MOCK_PORT" \
      nohup ./start.sh >"$LOG_DIR/mock-start-all.log" 2>&1 &
    echo $! >"$PID_DIR/mock.pid"
  )
  wait_healthy mock "http://127.0.0.1:$MOCK_PORT/api/ready" '"status":"READY"' 180 "$LOG_DIR/mock-start-all.log"
}

start_check() {
  if healthy "http://127.0.0.1:$CHECK_PORT/healthz"; then
    info "check-platform already healthy on $CHECK_PORT"
    return
  fi
  [ -d "$CHECK_DIR" ] || fail "check-platform directory not found: $CHECK_DIR"
  local py="$CHECK_DIR/.venv/bin/python"
  [ -x "$py" ] || py=python3
  info "starting check-platform on $CHECK_PORT"
  (
    cd "$CHECK_DIR"
    nohup "$py" -m app.serve >"$LOG_DIR/check-start-all.log" 2>&1 &
    echo $! >"$PID_DIR/check.pid"
  )
  wait_healthy check-platform "http://127.0.0.1:$CHECK_PORT/healthz" '' 120 "$LOG_DIR/check-start-all.log"
}

start_tradeagent() {
  if healthy "http://127.0.0.1:$TRADE_PORT/actuator/health" '"status":"UP"'; then
    info "TradeAgent already healthy on $TRADE_PORT"
    return
  fi
  local jar="${TRADE_JAR:-$TRADEAGENT_DIR/target/trade-0.1.0.jar}"
  if [ ! -f "$jar" ]; then
    jar="$(ls -1t "$TRADEAGENT_DIR"/target/trade-*.jar 2>/dev/null | head -1 || true)"
  fi
  [ -n "$jar" ] && [ -f "$jar" ] || fail "TradeAgent jar not found; build it first: (cd $TRADEAGENT_DIR && ./mvnw -B -ntp package -DskipTests)"
  info "starting TradeAgent from $jar on $TRADE_PORT"
  (
    cd "$TRADEAGENT_DIR"
    nohup java -jar "$jar" --management.health.rabbit.enabled=false \
      --server.port="$TRADE_PORT" >"$LOG_DIR/tradeagent-start-all.log" 2>&1 &
    echo $! >"$PID_DIR/tradeagent.pid"
  )
  wait_healthy TradeAgent "http://127.0.0.1:$TRADE_PORT/actuator/health" '"status":"UP"' 180 "$LOG_DIR/tradeagent-start-all.log"
}

start_radar() {
  if healthy "http://127.0.0.1:$RADAR_PORT/api/health" '"status":"ok"'; then
    info "Radar already healthy on $RADAR_PORT"
    return
  fi
  command -v docker >/dev/null 2>&1 || fail "docker is required to start Radar"
  info "starting Radar via docker compose on $RADAR_PORT"
  (
    cd "$ROOT"
    docker compose up -d >"$LOG_DIR/radar-start-all.log" 2>&1
  )
  wait_healthy Radar "http://127.0.0.1:$RADAR_PORT/api/health" '"status":"ok"' 180 "$LOG_DIR/radar-start-all.log"
}

info "mock dir      : $MOCK_DIR"
info "check dir     : $CHECK_DIR"
info "TradeAgent dir: $TRADEAGENT_DIR"
info "Radar dir     : $ROOT"
start_mock
start_check
start_tradeagent
start_radar
info "all services healthy"
