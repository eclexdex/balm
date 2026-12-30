#!/usr/bin/env bash
# Canonical snapshot: SQLite backup + matching JSONL + referenced ciphertext,
# encrypted together under the separate backup key. Local/mounted store only.
# Exit 0 only when the snapshot is written AND every stored file in it verified;
# a snapshot with missing or damaged files is still written, and this exits 1.
set -euo pipefail
KIT_DIR="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib/common.sh
. "$KIT_DIR/lib/common.sh"
if [ "${1:-}" = --dry-run ]; then
  printf 'DRY-RUN: quiesce app/anchor; snapshot DB, mirror and blobs; verify every stored file; encrypt; publish immutable bundle\n'
  exit 0
fi
[ $# = 0 ] || die "usage: backup.sh [--dry-run]"
load_env
DEFAULT_PY="$(p "$BALM_VENV_DIR")/bin/python"
PY="${BALM_PYTHON:-$DEFAULT_PY}"
# The worker removes its own staging on every exit it can see (failure, stop,
# hang-up). Killed outright (out of memory, kill -9) it cannot, and its
# unencrypted copy of the database would wait for the next run. So when it
# did not end well, staging is swept here, before this script returns.
rc=0
"$PY" "$KIT_DIR/ops.py" backup || rc=$?
if [ "$rc" -ne 0 ]; then
  "$PY" "$KIT_DIR/ops.py" sweep || warn "staging could not be swept after a failed backup; run: ops.py sweep"
fi
exit "$rc"
