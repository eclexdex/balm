#!/usr/bin/env bash
set -euo pipefail
# Own-lane supervisor only: no system services, no killing unrelated PIDs.
cd "$(dirname "$0")"
LANE="$PWD"
umask 077
mkdir -p logs data tmp
export TMPDIR="$LANE/tmp"
export PYTHONDONTWRITEBYTECODE=1
set -a
source ~/balm-suite/SPINE-CREDS.env
set +a
: "${DOOR_TOKEN:?Missing DOOR_TOKEN}"
if [[ -f door.pid ]]; then
  pid=$(<door.pid)
  if [[ "$pid" =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null; then
    .venv/bin/python -c 'import httpx; r=httpx.get("http://127.0.0.1:18913/health",trust_env=False,timeout=3); r.raise_for_status(); assert r.json().get("service")=="spine-door"; print("spine-door already healthy")'
    exit 0
  fi
fi
# Refuse to displace a process already on our frozen port.
.venv/bin/python -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",18913)); s.close()'
nohup "$LANE/.venv/bin/python" -m uvicorn app:create_app --factory --host 127.0.0.1 --port 18913 --workers 1 --no-access-log > logs/server.log 2>&1 < /dev/null &
pid=$!
printf '%s\n' "$pid" > door.pid
.venv/bin/python -c 'import time,httpx,sys
for _ in range(50):
    try:
        r=httpx.get("http://127.0.0.1:18913/health",trust_env=False,timeout=1)
        if r.status_code==200 and r.json().get("service")=="spine-door":
            print("spine-door healthy at 127.0.0.1:18913");sys.exit(0)
    except (httpx.HTTPError,ValueError):pass
    time.sleep(.2)
print("Door failed health check; inspect lane logs/server.log",file=sys.stderr);sys.exit(1)'
