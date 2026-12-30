#!/usr/bin/env bash
# spine-runtime service control on the-runtime-host (LEAD-RUNTIME lane). 127.0.0.1:18911 ONLY.
# Usage: ./run.sh start|stop|restart|status
# Secrets: exports ONLY RUNTIME_TOKEN + GATE_API_KEY from SPINE-CREDS.env; values are never echoed.
# Kills only the PID recorded in run/runtime.pid AND only if its cmdline is our uvicorn app.
set -euo pipefail
LANE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$LANE"
KEYS=~/balm-suite/SPINE-CREDS.env
PIDF="$LANE/run/runtime.pid"
PORT=18911
mkdir -p "$LANE/run" "$LANE/logs"

load_keys() {
  eval "$(set -a; . "$KEYS"; set +a; printf 'export RUNTIME_TOKEN=%q GATE_API_KEY=%q\n' "$RUNTIME_TOKEN" "$GATE_API_KEY")"
}
is_ours() {
  local pid="${1:-}"
  [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null && tr '\0' ' ' < "/proc/$pid/cmdline" | grep -q "runtime.api:app"
}

case "${1:-status}" in
  start)
    if [[ -f "$PIDF" ]] && is_ours "$(cat "$PIDF")"; then echo "already running pid $(cat "$PIDF")"; exit 0; fi
    load_keys
    nohup "$LANE/.venv/bin/python" -m uvicorn runtime.api:app --host 127.0.0.1 --port "$PORT" \
      --log-level warning --no-access-log >> "$LANE/logs/server.log" 2>&1 < /dev/null &
    echo $! > "$PIDF"
    for _ in $(seq 1 60); do curl -sf "http://127.0.0.1:$PORT/healthz" >/dev/null && break; sleep 0.25; done
    if curl -sf "http://127.0.0.1:$PORT/healthz" >/dev/null; then
      echo "started pid $(cat "$PIDF") on 127.0.0.1:$PORT"
    else
      echo "FAILED to start; tail logs/server.log"; exit 1
    fi
    ;;
  stop)
    if [[ -f "$PIDF" ]] && is_ours "$(cat "$PIDF")"; then
      pid="$(cat "$PIDF")"; kill "$pid"
      for _ in $(seq 1 60); do kill -0 "$pid" 2>/dev/null || break; sleep 0.25; done
      echo "stopped pid $pid"; rm -f "$PIDF"
    else
      echo "not running (no live pid of ours)"; rm -f "$PIDF"
    fi
    ;;
  restart) bash "$LANE/run.sh" stop; bash "$LANE/run.sh" start ;;
  status) curl -sf "http://127.0.0.1:$PORT/status" || { echo "down"; exit 1; } ;;
  *) echo "usage: $0 start|stop|restart|status"; exit 2 ;;
esac
