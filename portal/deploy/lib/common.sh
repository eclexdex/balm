#!/usr/bin/env bash
# common.sh — shared helpers for the BALM deploy kit. Sourced, never executed.
#
# Conventions (every kit script):
#   - `set -euo pipefail` is set by the CALLER before sourcing this file.
#   - `--dry-run` sets DRY_RUN=1: every action is printed, nothing is executed.
#   - DESTDIR (env var, optional): "fake-root" prefix for filesystem paths.
#     Host-level operations (apt-get, useradd, systemctl, ufw, fail2ban-client,
#     rsync to remote hosts) are SKIPPED with a "[fake-root]" line; everything
#     else (mkdir/chmod/ln/cp/sed …) runs for real under the prefix. This is
#     what the layout self-test uses.
#   - Bash 3.2 compatible (macOS sandbox) AND bash 5 (Ubuntu 24.04): no assoc
#     arrays, no ${var,,}, no mapfile, no |& .

# Resolve kit directory (…/deploy) from this file's location.
BALM_KIT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

DRY_RUN="${DRY_RUN:-0}"
ROOT_PREFIX="${DESTDIR:-}"

# _host <label> — true when we are on the real target host (not fake-root).
in_fake_root() { [ -n "$ROOT_PREFIX" ]; }
in_dry_run()   { [ "$DRY_RUN" = "1" ]; }

log()  { printf '[%s] %s\n' "$(date -u +%H:%M:%S)" "$*"; }
note() { printf 'NOTE: %s\n' "$*"; }
warn() { printf 'WARN: %s\n' "$*" >&2; }
die()  { printf 'FATAL: %s\n' "$*" >&2; exit 1; }

# p <abs-path> — absolute path under the (optional) fake-root prefix.
p() { printf '%s%s\n' "$ROOT_PREFIX" "$1"; }

# run <cmd…> — dry-run prints, fake-root/real executes.
run() {
  if in_dry_run; then printf 'DRY-RUN: %s\n' "$*"; else "$@"; fi
}
# run_eval <shell-string> — for compound commands (pipes, redirects, &&).
run_eval() {
  if in_dry_run; then printf 'DRY-RUN: eval %s\n' "$1"; else eval "$1"; fi
}
# host_run <cmd…> — host-level op: dry-run prints, fake-root skips, real runs.
host_run() {
  if in_dry_run; then
    printf 'DRY-RUN: %s\n' "$*"
  elif in_fake_root; then
    printf '[fake-root] skip: %s\n' "$*"
  else
    "$@"
  fi
}
# host_eval <shell-string> — host-level compound op.
host_eval() {
  if in_dry_run; then
    printf 'DRY-RUN: eval %s\n' "$1"
  elif in_fake_root; then
    printf '[fake-root] skip: eval %s\n' "$1"
  else
    eval "$1"
  fi
}

# load_env — kit-only knob defaults, then the app-surface template, then the
# installed env file overrides, then an explicit override file (highest).
# In dry-run a missing env file is fine (placeholders keep template values).
load_env() {
  # Child app/verifier processes must receive the same settings as systemd.
  set -a
  # kit-only knobs first so the env example can carry them as comments
  # shellcheck source=kit-defaults.sh
  [ -f "$BALM_KIT_DIR/lib/kit-defaults.sh" ] && . "$BALM_KIT_DIR/lib/kit-defaults.sh"
  # shellcheck disable=SC1090
  [ -f "$BALM_KIT_DIR/balm.env.example" ] && . "$BALM_KIT_DIR/balm.env.example"
  local installed; installed="$(p /etc/balm/balm.env)"
  if [ -f "$installed" ]; then
    # shellcheck disable=SC1090
    . "$installed"
  elif in_dry_run || in_fake_root || [ "${BALM_ALLOW_TEMPLATE:-0}" = 1 ]; then
    # dry-run obviously has none; fake-root has none YET either — install.sh
    # itself writes /etc/balm/balm.env, so fall back to the kit template.
    warn "env file $installed not found; using kit template values (dry-run/fake-root)"
  elif [ -n "${BALM_ENV_OVERRIDE_FILE:-}" ]; then
    # sandbox/self-test runs carry all real values in the override file
    warn "env file $installed not found; using kit template + $BALM_ENV_OVERRIDE_FILE"
  else
    die "env file $installed missing — copy deploy/balm.env.example to /etc/balm/balm.env first (see README-DEPLOY.md step 1)"
  fi
  # explicit override file wins over both (sandbox self-tests, drills, operators)
  local ov; ov="${BALM_ENV_OVERRIDE_FILE:-}"
  if [ -n "$ov" ] && [ -f "$ov" ]; then
    # shellcheck disable=SC1090
    . "$ov"
  elif [ -n "$ov" ]; then
    die "BALM_ENV_OVERRIDE_FILE=$ov does not exist"
  fi
  set +a
}

# require_env VAR [VAR…] — every var must be set and non-empty.
require_env() {
  local v
  for v in "$@"; do
    eval "val=\"\${$v:-}\""
    if [ -z "$val" ]; then
      if in_dry_run; then warn "env var $v unresolved — continuing with placeholder (dry-run)"; else die "env var $v is not set (edit $(p /etc/balm/balm.env))"; fi
    fi
  done
}

# confirm <prompt> — interactive yes/no (never called in dry-run).
confirm() {
  local answer
  printf '%s [type YES to continue]: ' "$1"
  read -r answer
  [ "$answer" = "YES" ] || die "aborted by operator"
}

# Stamp used for releases/backups (UTC, lexical sort == chronological).
stamp_now() { date -u +%Y%m%dT%H%M%SZ; }
