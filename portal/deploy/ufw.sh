#!/usr/bin/env bash
# Dedicated BALM host ONLY: guarded reset removes stale public SSH/app rules.
set -euo pipefail
KIT_DIR="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib/common.sh
. "$KIT_DIR/lib/common.sh"
CONSOLE=0
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=1 ;;
    --console) CONSOLE=1 ;;
    *) die "usage: ufw.sh [--dry-run] [--console]" ;;
  esac
done
load_env
PY="${BALM_PYTHON:-python3}"
if [ "$CONSOLE" = 1 ]; then
  "$PY" "$KIT_DIR/firewall_guard.py" --console
else
  "$PY" "$KIT_DIR/firewall_guard.py"
fi
# Guard precedes EVERY mutation, not merely ufw enable on an already-live UFW.
host_run ufw --force reset
host_run ufw default deny incoming
host_run ufw default allow outgoing
host_run ufw allow 80/tcp
host_run ufw allow 443/tcp
host_run ufw allow from "$LAN_CIDR" to any port 22 proto tcp
host_run ufw allow from "$TAILNET_CIDR" to any port 22 proto tcp
host_run ufw --force enable
host_run ufw status verbose