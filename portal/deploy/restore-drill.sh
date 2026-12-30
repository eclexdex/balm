#!/usr/bin/env bash
# Real app/schema/blob drill and actual audit tamper mutant. No CLI shims.
# Restores like restore.sh (same refusal, same --without-damaged-files). A
# snapshot that restores with stored files missing is not a pass: exit 1.
set -euo pipefail
KIT_DIR="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib/common.sh
. "$KIT_DIR/lib/common.sh"
SELFTEST=0
for arg in "$@"; do
  case "$arg" in
    --selftest) SELFTEST=1 ;;
    --dry-run)
      printf 'DRY-RUN: authenticated side-restore, independent+app audit, blob decrypts, real ASGI, audit mutant\n'
      exit 0 ;;
  esac
done
if [ "$SELFTEST" = 1 ]; then BALM_ALLOW_TEMPLATE=1; fi
load_env
DEFAULT_PY="$(p "$BALM_VENV_DIR")/bin/python"
PY="${BALM_PYTHON:-$DEFAULT_PY}"
# The drill removes its folder on every exit it can see. Killed outright it
# cannot, and a decrypted snapshot would wait for the next run: so staging is
# swept here when the drill did not end well. (A selftest works in its own
# temporary folder and never touches the host's staging.)
rc=0
"$PY" "$KIT_DIR/ops.py" drill "$@" || rc=$?
if [ "$rc" -ne 0 ] && [ "$SELFTEST" != 1 ]; then
  "$PY" "$KIT_DIR/ops.py" sweep || warn "staging could not be swept after a failed drill; run: ops.py sweep"
fi
exit "$rc"
