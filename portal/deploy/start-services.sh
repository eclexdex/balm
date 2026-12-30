#!/usr/bin/env bash
# The ONLY kit entry that enables/starts services; validate first, no key prints.
set -euo pipefail
KIT_DIR="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib/common.sh
. "$KIT_DIR/lib/common.sh"
[ $# = 0 ] || die "usage: start-services.sh"
load_env
CUR="$(p "$BALM_CURRENT")"
DEFAULT_PY="$CUR/.venv/bin/python"
PY="${BALM_PYTHON:-$DEFAULT_PY}"
[ -d "$CUR" ] || die "verified current release missing"
export BALM_MASTER_KEY_FILE="$(p "$BALM_MASTER_KEY_FILE")"
export BALM_BACKUP_KEY_FILE="$(p "$BALM_BACKUP_KEY_FILE")"
export PYTHONDONTWRITEBYTECODE=1
cd "$CUR"
"$PY" -m deploy.validate --backup
if ! in_fake_root; then
  [ "$(id -u)" = 0 ] || die "root required"
  runuser -u balm -- "$PY" -m deploy.validate --portal
fi
host_run nginx -t
host_run systemctl enable balm-portal.service balm-anchor.timer balm-backup.timer balm-health.timer
host_run systemctl start balm-portal.service
host_run systemctl is-active --quiet balm-portal.service
host_run systemctl start balm-anchor.timer balm-backup.timer balm-health.timer
note "validated service start sequence complete"
