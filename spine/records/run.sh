#!/bin/bash
# run.sh — start LEAD-RECORDS bridge on 127.0.0.1:18915 (the-runtime-host lane).
# Sources shared bindings; never prints secret values.
set -euo pipefail
cd "$(dirname "$0")"
if [ -f ~/balm-suite/SPINE-CREDS.env ]; then
  set -a; . ~/balm-suite/SPINE-CREDS.env; set +a
fi
export RECORDS_PORT="${RECORDS_PORT:-18915}"
exec ./.venv/bin/python app.py
