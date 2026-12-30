#!/usr/bin/env bash
# keygen.sh — create BALM master key (and/or the separate backup key).
#
#   keygen.sh [--master] [--backup] [--dry-run]
#
# - master key: 32 random bytes -> /etc/balm/master.key, mode 0400, owner balm:balm.
#   NEVER printed; only its sha256 fingerprint is shown.
# - backup key: separate 32-byte key -> /etc/balm/backup.key, mode 0400, owner root:root.
#   (Only the backup tooling reads it; it is NOT the master key.)
# - Refuses to overwrite an existing key. No --force on purpose.
set -euo pipefail
KIT_DIR="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib/common.sh
. "$KIT_DIR/lib/common.sh"

DO_MASTER=0; DO_BACKUP=0
for arg in "$@"; do
  case "$arg" in
    --master)  DO_MASTER=1 ;;
    --backup)  DO_BACKUP=1 ;;
    --dry-run)
      # shellcheck disable=SC2034  # consumed by lib/common.sh
      DRY_RUN=1 ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) die "unknown arg: $arg (see --help)" ;;
  esac
done
[ "$DO_MASTER" = 0 ] && [ "$DO_BACKUP" = 0 ] && DO_MASTER=1   # default: master

load_env
require_env BALM_MASTER_KEY_FILE

write_key() { # $1=path $2=owner[:group] $3=label
  local path owner label fp
  path="$(p "$1")"; owner="$2"; label="$3"
  if [ -e "$path" ]; then
    die "$label already exists at $path — refusing to overwrite (rotate manually if intended)"
  fi
  if in_dry_run; then
    printf 'DRY-RUN: head -c 32 /dev/urandom > %s && chmod 0400 %s && chown %s %s\n' \
      "$path" "$path" "$owner" "$path"
    printf 'DRY-RUN: openssl dgst -sha256 %s   # fingerprint printed, key never shown\n' "$path"
    return 0
  fi
  mkdir -p "$(dirname "$path")"
  head -c 32 /dev/urandom > "$path"
  chmod 0400 "$path"
  if in_fake_root; then
    printf '[fake-root] skip: chown %s %s (no balm user on test host)\n' "$owner" "$path"
  else
    chown "$owner" "$path"
  fi
  if [ "$(wc -c < "$path" | tr -d ' ')" != "32" ]; then
    rm -f "$path"
    die "$label written size != 32 bytes — removed, investigate entropy source"
  fi
  fp="$(openssl dgst -sha256 "$path" | awk '{print $NF}')"
  printf '%s written: %s (32 bytes, mode 0400, owner %s)\n' "$label" "$path" "$owner"
  printf '%s sha256 fingerprint: %s   # key material never printed\n' "$label" "$fp"
}

if [ "$DO_MASTER" = 1 ]; then
  require_env BALM_MASTER_KEY_FILE
  write_key "$BALM_MASTER_KEY_FILE" "balm:balm" "master key"
fi
if [ "$DO_BACKUP" = 1 ]; then
  require_env BALM_BACKUP_KEY_FILE
  write_key "$BALM_BACKUP_KEY_FILE" "root:root" "backup key"
fi
log "keygen complete"
