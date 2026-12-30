#!/usr/bin/env bash
# spine-interview service control (the-runtime-host lane ~/balm-suite/spine/interview).
# usage: run.sh setup|start|stop|restart|status|kill9|pid
#   start  : nohup python -m interview.server on 127.0.0.1:18914, pid -> run/interview.pid
#   stop   : SIGTERM the recorded PID (only if its cmdline is OUR server), then SIGKILL after 10s
#   kill9  : SIGKILL the recorded PID (crash simulation for resumability tests)
# Env passthrough (optional): INTERVIEW_TEST_MODE, INTERVIEW_STATE_DIR, INTERVIEW_CHAIN,
#   INTERVIEW_LOGS_DIR, INTERVIEW_MAX_MINUTES, INTERVIEW_RUNTIME_HOOK, RUNTIME_BASE, RUNTIME_STATUS_PATH
# Secrets: sourced from SPINE-CREDS.env (var names only; values never echoed).
set -euo pipefail
LANE="$(cd "$(dirname "$0")" && pwd)"
cd "$LANE"
KEYS="${SPINE_KEYS:-~/balm-suite/SPINE-CREDS.env}"
PIDFILE="$LANE/run/interview.pid"
LOGDIR="${INTERVIEW_LOGS_DIR:-$LANE/logs}"
PY="$LANE/.venv/bin/python"
mkdir -p "$LANE/run" "$LOGDIR"

ours() {  # is PID $1 alive AND our server process?
  local pid="$1"
  [ -n "$pid" ] && [ -r "/proc/$pid/cmdline" ] || return 1
  tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null | grep -q "interview.server" || return 1
  [ "$(readlink -f /proc/$pid/cwd 2>/dev/null)" = "$LANE" ]
}
curpid() { [ -f "$PIDFILE" ] && cat "$PIDFILE" || true; }

health() { curl -s -m 3 "http://127.0.0.1:18914/health" 2>/dev/null; }

case "${1:-status}" in
  setup)
    [ -x "$PY" ] || python3 -m venv "$LANE/.venv"
    "$LANE/.venv/bin/pip" install -q --disable-pip-version-check -r "$LANE/requirements.txt"
    "$PY" -c "import jsonschema,sys; print('venv ok', sys.version.split()[0], 'jsonschema', jsonschema.__version__)" 2>/dev/null \
      || "$PY" -c "import jsonschema,sys; from importlib.metadata import version; print('venv ok', sys.version.split()[0], 'jsonschema', version('jsonschema'))"
    ;;
  start)
    pid="$(curpid)"
    if ours "$pid"; then echo "already running pid=$pid"; exit 0; fi
    if ss -ltn 2>/dev/null | grep -q "127.0.0.1:18914 "; then echo "port 18914 busy (not our pidfile)"; exit 3; fi
    [ -x "$PY" ] || bash "$LANE/run.sh" setup
    set -a; . "$KEYS"; set +a
    nohup "$PY" -m interview.server >> "$LOGDIR/server.log" 2>&1 < /dev/null &
    echo $! > "$PIDFILE"
    for _ in $(seq 1 50); do
      if health | grep -q '"ok": true'; then echo "started pid=$(curpid) $(health)"; exit 0; fi
      ours "$(curpid)" || { echo "server exited; tail:"; tail -5 "$LOGDIR/server.log"; exit 4; }
      sleep 0.2
    done
    echo "start timeout"; exit 5
    ;;
  stop)
    pid="$(curpid)"
    if ! ours "$pid"; then echo "not running"; rm -f "$PIDFILE"; exit 0; fi
    kill "$pid"
    for _ in $(seq 1 50); do ours "$pid" || { echo "stopped pid=$pid"; rm -f "$PIDFILE"; exit 0; }; sleep 0.2; done
    kill -9 "$pid"; sleep 0.3; rm -f "$PIDFILE"; echo "killed -9 pid=$pid (did not stop in 10s)"
    ;;
  kill9)
    pid="$(curpid)"
    ours "$pid" || { echo "not running"; exit 1; }
    kill -9 "$pid"
    for _ in $(seq 1 25); do ours "$pid" || { echo "SIGKILLed pid=$pid"; exit 0; }; sleep 0.2; done
    echo "still alive?"; exit 1
    ;;
  restart) bash "$LANE/run.sh" stop; bash "$LANE/run.sh" start ;;
  pid) curpid ;;
  status)
    pid="$(curpid)"
    if ours "$pid"; then echo "running pid=$pid $(health)"; else echo "not running"; exit 1; fi
    ;;
  *) echo "usage: run.sh setup|start|stop|restart|status|kill9|pid"; exit 2 ;;
esac
