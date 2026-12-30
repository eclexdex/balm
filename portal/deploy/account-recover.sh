#!/usr/bin/env bash
# Operator recovery of ONE account whose password, authenticator and recovery
# codes are all lost. On the host only, as root; nothing here is reachable
# over HTTP. Without --confirm it is a dry run. See deploy/account_tool.py.
#   account-recover.sh --email ADDRESS [--hours N] [--confirm]
set -euo pipefail
KIT_DIR="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib/common.sh
. "$KIT_DIR/lib/common.sh"
for arg in "$@"; do
  case "$arg" in
    --dry-run)
      printf 'DRY-RUN: wipe one account'"'"'s password, authenticator and recovery codes; end its sign-ins; print one link; audit under that account\n'
      exit 0 ;;
    -h|--help) sed -n '2,5p' "$0"; exit 0 ;;
  esac
done
load_env
DEFAULT_PY="$(p "$BALM_VENV_DIR")/bin/python"
exec "${BALM_PYTHON:-$DEFAULT_PY}" "$KIT_DIR/account_tool.py" recover "$@"
