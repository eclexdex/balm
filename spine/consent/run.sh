#!/usr/bin/env bash
# LEAD-CONSENT service control (the-runtime-host): ./run.sh start|stop|restart|status
# Binds 127.0.0.1:18910 ONLY. nohup + setsid (survives ssh hangup), pid file run/consent.pid,
# log logs/consent.log. Only ever signals the PID recorded in the pid file, and only after
# confirming /proc/<pid>/cmdline is this lane's uvicorn on this port. CONSENT_TOKEN is read from
# SPINE-CREDS.env inside a subshell and passed via the environment (never argv, never printed).
set -euo pipefail
LANE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$LANE"
HOST=127.0.0.1
PORT=18910
PIDF="$LANE/run/consent.pid"
LOG="$LANE/logs/consent.log"
KEYS="${SPINE_KEYS_FILE:-~/balm-suite/SPINE-CREDS.env}"
SIG="app.consent_app:app --host $HOST --port $PORT"
mkdir -p "$LANE/run" "$LANE/logs"

ours() {
  local pid="${1:-}"
  [[ -n "$pid" && -r "/proc/$pid/cmdline" ]] || return 1
  tr '\0' ' ' < "/proc/$pid/cmdline" | grep -qF -- "$SIG"
}

running_pid() {
  local p=""
  [[ -f "$PIDF" ]] && p="$(cat "$PIDF" 2>/dev/null || true)"
  if ours "$p"; then echo "$p"; return 0; fi
  return 1
}

health() { curl -fsS --max-time 3 "http://$HOST:$PORT/health" 2>/dev/null; }

start() {
  local p
  if p="$(running_pid)"; then echo "already running pid=$p"; return 0; fi
  if ss -ltnH "sport = :$PORT" | grep -q .; then
    echo "port $PORT is busy and not ours (pid file) - refusing" >&2; return 3
  fi
  local tok
  tok="$( set +u; . "$KEYS" >/dev/null 2>&1; printf '%s' "${CONSENT_TOKEN:-}" )"
  if [[ -z "$tok" ]]; then echo "CONSENT_TOKEN not found in $KEYS" >&2; return 2; fi
  CONSENT_TOKEN="$tok" CONSENT_LANE="$LANE" PYTHONDONTWRITEBYTECODE=1 \
    nohup setsid "$LANE/.venv/bin/python" -m uvicorn app.consent_app:app --host "$HOST" --port "$PORT" \
      --no-access-log --log-level info >>"$LOG" 2>&1 < /dev/null &
  local pid=$!
  tok=""
  echo "$pid" > "$PIDF"
  local i
  for i in $(seq 1 60); do
    if health >/dev/null; then
      if ours "$pid"; then echo "started pid=$pid http://$HOST:$PORT"; return 0; fi
      echo "health answered but pid $pid is not our uvicorn" >&2; return 1
    fi
    if ! kill -0 "$pid" 2>/dev/null; then
      echo "process exited during startup; log tail:" >&2; tail -n 20 "$LOG" >&2; rm -f "$PIDF"; return 1
    fi
    sleep 0.25
  done
  echo "timeout waiting for /health" >&2; return 1
}

stop() {
  local p i
  if ! p="$(running_pid)"; then echo "not running"; rm -f "$PIDF"; return 0; fi
  kill -TERM "$p"
  for i in $(seq 1 40); do
    if ! kill -0 "$p" 2>/dev/null; then rm -f "$PIDF"; echo "stopped pid=$p"; return 0; fi
    sleep 0.25
  done
  if ours "$p"; then kill -KILL "$p"; fi
  rm -f "$PIDF"; echo "killed pid=$p (TERM timeout)"
}

status() {
  local p
  if p="$(running_pid)"; then
    echo "running pid=$p"; ss -ltnH "sport = :$PORT"; health; echo; return 0
  fi
  echo "not running"; return 1
}

case "${1:-status}" in
  start) start ;;
  stop) stop ;;
  restart) stop; start ;;
  status) status ;;
  *) echo "usage: $0 start|stop|restart|status" >&2; exit 64 ;;
esac
