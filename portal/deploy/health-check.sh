#!/usr/bin/env bash
# health-check.sh — local probe run by balm-health.timer. Writes nothing (journal only).
# Exit 0 = healthy; any failure exits non-zero so `systemctl status` surfaces it.
#   health-check.sh [--dry-run]
set -euo pipefail
KIT_DIR="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib/common.sh
. "$KIT_DIR/lib/common.sh"
for arg in "$@"; do
  case "$arg" in
    --dry-run) # shellcheck disable=SC2034  # consumed by lib/common.sh
      DRY_RUN=1 ;;
    -h|--help) sed -n '2,5p' "$0"; exit 0 ;;
    *) die "unknown arg: $arg" ;;
  esac
done
load_env

fail=0
ok()   { printf 'OK   %s\n' "$*"; }
bad()  { printf 'FAIL %s\n' "$*"; fail=1; }

if in_dry_run; then
  printf 'DRY-RUN: curl http://127.0.0.1:%s/api/auth/session (expect 401)\n' "${BALM_BIND_PORT:-8700}"
  printf 'DRY-RUN: sqlite3 quick_check %s\n' "${BALM_DB_PATH:-/var/lib/balm/balm.db}"
  printf 'DRY-RUN: df usage check on %s and /var (<90%%)\n' "${BALM_DATA_DIR:-/var/lib/balm}"
  printf 'DRY-RUN: warn when the model, literature or web lookup address is plain http on another machine\n'
  printf 'DRY-RUN: ops.py backup-status (newest snapshot not older than 26 hours; the last backup run ended well)\n'
  exit 0
fi

# 1. portal answers on its loopback bind (401 from /api/auth/session = app up;
#    any HTTP status proves the listener; connection refused does not).
code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 \
  "http://127.0.0.1:${BALM_BIND_PORT}/api/auth/session" || echo 000)"
case "$code" in
  000) bad "portal not answering on 127.0.0.1:${BALM_BIND_PORT} (curl exit)" ;;
  401) ok  "portal answers 401 unauthenticated on :${BALM_BIND_PORT}" ;;
  *)   bad "portal returned unexpected $code (expected 401 unauthenticated)" ;;
esac

# 2. SQLite quick_check on the live DB (read-only URI, snapshot-free).
if [ -f "$BALM_DB_PATH" ]; then
  res="$(sqlite3 "file:$BALM_DB_PATH?mode=ro" 'PRAGMA quick_check;' 2>/dev/null || echo error)"
  [ "$res" = "ok" ] && ok "sqlite quick_check ok" || bad "sqlite_quick_check_failed"
else
  bad "database missing: $BALM_DB_PATH"
fi

# 3. Disk headroom: data dir and /var need >10% free.
for d in "$BALM_DATA_DIR" /var; do
  pct="$(df -h "$d" 2>/dev/null | awk 'NR==2{gsub("%","",$5); print $5}' || echo 100)"
  [ "${pct:-100}" -lt 90 ] && ok "disk ${pct}% used on $d" || bad "disk ${pct:-?}% used on $d (>=90%)"
done

# 4. Record text on the network (review finding H2). Not a failure while the
#    gateway has no TLS, but said in words on every run until it is fixed:
#    an http address that is not on this machine carries what BALM sends
#    there unencrypted. BALM_REQUIRE_HTTPS_EGRESS=1 makes the portal refuse it.
plain_http() { # plain_http <what> <env name> <address>
  case "$3" in
    ""|https://*|http://127.*|http://localhost|http://localhost:*|http://localhost/*|"http://[::1]"*) return 0 ;;
  esac
  printf 'WARN %s (%s) is reached over plain http on another machine: what BALM sends there is not encrypted on the network. Put TLS or a private tunnel in front of it, then set BALM_REQUIRE_HTTPS_EGRESS=1.\n' "$1" "$2"
  plain=1
}
plain=0
plain_http "the model gateway" BALM_AI_BASE "${BALM_AI_BASE:-}"
plain_http "the literature service" BALM_LIT_BASE "${BALM_LIT_BASE:-}"
plain_http "the web lookup gateway" BALM_WEBLOOKUP_BASE "${BALM_WEBLOOKUP_BASE:-}"
[ "$plain" = 0 ] && ok "nothing is sent to another machine over plain http"

# 5. Backups (bug scan 2026-11-22, S11). A backup that has stopped, or whose
#    last run failed, fails this probe in plain words: the newest snapshot in
#    the store is older than 26 hours (BALM_BACKUP_MAX_AGE_HOURS), or the
#    record the last run left in staging says it failed. ops.py only reads
#    here (two directory listings and one small file; no key, no database).
#    Only its own OK/FAIL lines are passed on; if it cannot say, that fails.
DEFAULT_PY="$(p "$BALM_VENV_DIR")/bin/python"
PY="${BALM_PYTHON:-$DEFAULT_PY}"
brc=0
bout="$(PYTHONDONTWRITEBYTECODE=1 "$PY" "$KIT_DIR/ops.py" backup-status 2>&1)" || brc=$?
blines="$(printf '%s\n' "$bout" | grep -E '^(OK  |FAIL) ' || true)"
[ -n "$blines" ] && printf '%s\n' "$blines"
if [ "$brc" -ne 0 ]; then
  fail=1
  case "$blines" in
    *FAIL\ *) ;;
    *) printf 'FAIL the state of the backups could not be read (ops.py backup-status did not run)\n' ;;
  esac
fi

[ "$fail" = 0 ] && exit 0 || exit 1
