#!/usr/bin/env bash
# Verified side-restore (--to NEW_DIR) or production restore (--confirm).
# Verification precedes service stop; preserve WHOLE old data directory + WAL.
# A stored file that does not verify is never installed. If the snapshot did
# not record it as damaged the restore is refused, unless --without-damaged-files
# is given: then everything else is restored and the loss is said and listed.
set -euo pipefail
KIT_DIR="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib/common.sh
. "$KIT_DIR/lib/common.sh"
for arg in "$@"; do
  if [ "$arg" = --dry-run ]; then
    printf 'DRY-RUN: authenticate bundle; verify DB/mirror/checksums with independent + real app verifiers; side-restore only\n'
    exit 0
  fi
done
load_env
DEFAULT_PY="$(p "$BALM_VENV_DIR")/bin/python"
PY="${BALM_PYTHON:-$DEFAULT_PY}"
# The restore removes its staging on every exit it can see. Killed outright it
# cannot, and a decrypted snapshot would wait for the next run: so staging is
# swept here when the restore did not end well.
rc=0
"$PY" "$KIT_DIR/ops.py" restore "$@" || rc=$?
if [ "$rc" -ne 0 ]; then
  "$PY" "$KIT_DIR/ops.py" sweep || warn "staging could not be swept after a failed restore; run: ops.py sweep"
fi
exit "$rc"
