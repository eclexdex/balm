#!/usr/bin/env bash
# Select an EXACT checksum-verified immutable code release + its own venv.
# No implicit "previous by timestamp" and no automatic DB downgrade.
set -euo pipefail
KIT_DIR="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib/common.sh
. "$KIT_DIR/lib/common.sh"
TO=""; CONFIRM=0
while [ $# -gt 0 ]; do
  case "$1" in
    --to) [ $# -ge 2 ] || die "missing release id"; TO="$2"; shift ;;
    --confirm) CONFIRM=1 ;;
    --dry-run) DRY_RUN=1 ;;
    *) die "usage: rollback.sh --to RELEASE_ID [--confirm] [--dry-run]" ;;
  esac
  shift
done
[[ "$TO" =~ ^[0-9a-f]{12}-[0-9a-f]{16}$ ]] || die "exact release id required"
load_env
REL="$(p "$BALM_RELEASES_DIR")/$TO"
PY="${BALM_PYTHON:-python3}"
"$PY" "$KIT_DIR/release.py" verify "$REL"
if in_dry_run; then
  printf 'DRY-RUN: validate target config/key; stop portal/anchor; select exact release %s; require guarded start\n' "$TO"
  exit 0
fi
[ "$CONFIRM" = 1 ] || die "--confirm required; review schema compatibility before rollback"
# Rollback validation runs TARGET code before changing current or services.
export BALM_MASTER_KEY_FILE="$(p "$BALM_MASTER_KEY_FILE")"
export PYTHONDONTWRITEBYTECODE=1
TARGET_PY="$REL/.venv/bin/python"
if in_fake_root; then TARGET_PY="$PY"; fi
(cd "$REL" && "$TARGET_PY" -m deploy.validate --portal)
host_run systemctl stop balm-anchor.timer balm-anchor.service balm-portal.service
"$PY" "$KIT_DIR/release.py" switch "$REL" "$(p "$BALM_CURRENT")"
note "exact code rollback selected; run start-services.sh after database compatibility review"