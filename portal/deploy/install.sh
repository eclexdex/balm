#!/usr/bin/env bash
# install.sh — lay out the BALM release on the Ubuntu 24.04 target.
#
#   install.sh [--tarball PATH] [--dry-run]
#
# Idempotent: safe to re-run. Host-level steps (apt, useradd, systemctl, nginx -t)
# print in --dry-run and are skipped under DESTDIR (fake-root layout test).
# First install can create the env template. Never enables/starts BALM units.
# Upgrades stop old portal/anchor before selecting a new immutable release;
# start-services.sh validates config/key metadata before enabling/starting.
set -euo pipefail
KIT_DIR="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib/common.sh
. "$KIT_DIR/lib/common.sh"

TARBALL_ARG=""; SHA=""
while [ $# -gt 0 ]; do
  case "$1" in
    --tarball) [ $# -ge 2 ] || die "missing tarball"; TARBALL_ARG="$2"; shift ;;
    --sha256) [ $# -ge 2 ] || die "missing checksum"; SHA="$2"; shift ;;
    --dry-run)
      # shellcheck disable=SC2034  # consumed by lib/common.sh
      DRY_RUN=1 ;;
    -h|--help)  sed -n '2,12p' "$0"; exit 0 ;;
    *) die "unknown option: $1" ;;
  esac
  shift
done
BALM_ALLOW_TEMPLATE=1
load_env
require_env BALM_DOMAIN LAN_CIDR TAILNET_CIDR
case "${BALM_PRESERVE_NGINX-0}" in
  0|1) ;;
  *) die "BALM_PRESERVE_NGINX must be 0 or 1" ;;
esac
case "${BALM_SKIP_HOST_PACKAGES-0}" in
  0|1) ;;
  *) die "BALM_SKIP_HOST_PACKAGES must be 0 or 1" ;;
esac
if [ "${BALM_PRESERVE_NGINX-0}" = 1 ]; then
  [ ! -L "$(p /usr/local/lib/balm-ops/nginx)" ] || die "nginx candidate directory symlink refused"
  [ ! -L "$(p /usr/local/lib/balm-ops/nginx/balm-site.conf.candidate)" ] || die "nginx candidate symlink refused"
fi
PY="${BALM_PYTHON:-python3}"
if ! in_fake_root && ! in_dry_run; then [ "$(id -u)" = 0 ] || die "root required"; fi
"$PY" "$KIT_DIR/render_config.py"

TARBALL="${TARBALL_ARG:-${BALM_RELEASE_TARBALL:-}}"
if [ -z "$TARBALL" ] && ! in_dry_run; then
  die "no release tarball: pass --tarball PATH or set BALM_RELEASE_TARBALL in $(p /etc/balm/balm.env)"
fi
if [ -n "$TARBALL" ] && [ ! -f "$TARBALL" ]; then
  die "tarball not found: $TARBALL"
fi
if ! in_dry_run; then [ -n "$SHA" ] || die "--sha256 reviewed archive checksum required"; fi

REL_ROOT="$(p "$BALM_RELEASES_DIR")"; CUR="$(p "$BALM_CURRENT")"
STAMP="$(stamp_now)"

echo "== 1/9 apt dependencies =="
if [ "${BALM_SKIP_HOST_PACKAGES-0}" = 1 ]; then
  for executable in python3.12 nginx openssl sqlite3 tesseract fail2ban-client ufw rsync curl \
                    getent groupadd useradd runuser systemctl; do
    command -v "$executable" >/dev/null 2>&1 || die "required host executable missing in skip-host-packages mode"
  done
  python3.12 -m venv --help >/dev/null 2>&1 || die "Python venv prerequisite unavailable"
  python3.12 -m ensurepip --version >/dev/null 2>&1 || die "Python ensurepip prerequisite unavailable"
  note "host package steps skipped after executable/Python prerequisite checks"
else
  host_run apt-get update -qq
  host_run apt-get install -y --no-install-recommends \
    python3.12-venv nginx openssl sqlite3 tesseract-ocr fail2ban ufw rsync curl
fi

echo "== 2/9 balm user + group (system user, nologin) =="
if in_fake_root || in_dry_run; then
  host_eval 'getent group balm >/dev/null || groupadd --system balm'
  host_eval 'getent passwd balm >/dev/null || useradd --system --gid balm --home-dir /var/lib/balm --no-create-home --shell /usr/sbin/nologin balm'
else
  getent group balm  >/dev/null || groupadd --system balm
  getent passwd balm >/dev/null || useradd --system --gid balm --home-dir /var/lib/balm --no-create-home --shell /usr/sbin/nologin balm
fi

echo "== 3/9 directories + modes =="
mk() { # mk <path> <mode> <owner>
  run mkdir -p "$(p "$1")"
  run chmod "$2" "$(p "$1")"
  if in_fake_root; then printf '[fake-root] skip: chown %s %s\n' "$3" "$(p "$1")";
  else run chown "$3" "$(p "$1")"; fi
}
mk "$BALM_RELEASES_DIR" 0755 root:root

mk "$BALM_DATA_DIR"     0700 balm:balm
mk "$BALM_ETC_DIR"      0750 root:balm
mk /var/backups/balm    0700 root:root
mk "$BACKUP_TARGET"    0700 root:root
mk "$BALM_LOG_DIR"      0750 balm:balm
# app sub-dirs the app also creates lazily; pre-create so modes are ours
for d in blobs audit; do
  run mkdir -p "$(p "$BALM_DATA_DIR/$d")"
  run chmod 0700 "$(p "$BALM_DATA_DIR/$d")"
  if in_fake_root; then printf '[fake-root] skip: chown balm:balm %s\n' "$(p "$BALM_DATA_DIR/$d")";
  else run chown balm:balm "$(p "$BALM_DATA_DIR/$d")"; fi
done

echo "== 4/9 release tarball -> $BALM_RELEASES_DIR/$STAMP =="
if in_dry_run; then
  printf 'DRY-RUN: tar -xzf %s -C %s/%s\n' "$TARBALL" "$REL_ROOT" "$STAMP"
  printf 'DRY-RUN: validate tarball lists balm/ and requirements.lock\n'
else
  STAMP="$("$PY" "$KIT_DIR/release.py" unpack "$TARBALL" --releases "$REL_ROOT" --sha256 "$SHA")"
fi

echo "== 5/9 current symlink switch (atomic rename) =="
if in_dry_run; then
  printf 'DRY-RUN: ln -sfn %s/%s -> %s (via temp symlink + mv)\n' "$BALM_RELEASES_DIR" "$STAMP" "$BALM_CURRENT"
else
  note "release verified; atomic current switch happens after layout validation"
fi

echo "== 6/9 venv from requirements.lock =="
if [ "${BALM_SKIP_VENV:-0}" = "1" ] && in_fake_root; then
  note "BALM_SKIP_VENV=1 — skipping venv build (fake-root tests use this)"
elif in_dry_run; then
  printf 'DRY-RUN: build and validate release-local .venv from reviewed requirements.lock\n'
else
  if [ ! -f "$REL_ROOT/$STAMP/.venv/RELEASE-READY" ]; then
    python3.12 -m venv "$REL_ROOT/$STAMP/.venv"
    "$REL_ROOT/$STAMP/.venv/bin/python" -m pip install --no-cache-dir -r "$REL_ROOT/$STAMP/requirements.lock"
    "$REL_ROOT/$STAMP/.venv/bin/python" -m pip check
    touch "$REL_ROOT/$STAMP/.venv/RELEASE-READY"
  fi
fi

echo "== 7/9 config /etc/balm/balm.env (0640 root:balm) =="
ENV_DST="$(p /etc/balm/balm.env)"
if in_dry_run; then
  printf 'DRY-RUN: install -m 0640 balm.env.example -> %s (only if absent; never clobber)\n' "$ENV_DST"
else
  if [ -f "$ENV_DST" ]; then
    note "keeping existing $ENV_DST"
  else
    cp "$KIT_DIR/balm.env.example" "$ENV_DST"
    chmod 0640 "$ENV_DST"
    if in_fake_root; then printf '[fake-root] skip: chown root:balm %s\n' "$ENV_DST";
    else chown root:balm "$ENV_DST"; fi
    warn "$ENV_DST still contains placeholders — edit it before starting services (step 3 of README-DEPLOY.md)"
  fi
fi

echo "== 8/9 ops scripts -> /usr/local/lib/balm-ops, units, nginx, fail2ban, logrotate =="
OPS_DST="$(p /usr/local/lib/balm-ops)"
if in_dry_run; then
  printf 'DRY-RUN: rsync -a %s/ -> %s/ (scripts 0750)\n' "$KIT_DIR" "$OPS_DST"
else
  mkdir -p "$OPS_DST"
  rsync -a "$KIT_DIR/" "$OPS_DST/"
  find "$OPS_DST" -name '*.sh' -exec chmod 0750 {} +
  find "$OPS_DST" -name '*.sh' -exec chown root:root {} + 2>/dev/null || \
    printf '[fake-root] skip: chown root:root ops scripts\n'
fi

render() { # render <template-in-kit> <dest-absolute> <mode>
  local src dst mode
  src="$1"; dst="$(p "$2")"; mode="$3"
  if in_dry_run; then
    printf 'DRY-RUN: sed s/@[A-Z_]*@/…/g %s -> %s (mode %s)\n' "$src" "$dst" "$mode"
    return 0
  fi
  mkdir -p "$(dirname "$dst")"
  "$PY" "$KIT_DIR/render_config.py" --render "$src" "$dst"
  chmod "$mode" "$dst"
}

# systemd units (static, no placeholders)
run mkdir -p "$(p /etc/systemd/system)"
for unit in balm-portal.service balm-anchor.service balm-anchor.timer \
            balm-backup.service balm-backup.timer balm-health.service balm-health.timer; do
  if in_dry_run; then
    printf 'DRY-RUN: cp systemd/%s -> /etc/systemd/system/ (0644)\n' "$unit"
  else
    cp "$KIT_DIR/systemd/$unit" "$(p /etc/systemd/system/$unit)"
    chmod 0644 "$(p /etc/systemd/system/$unit)"
  fi
done
host_run systemctl daemon-reload
# Do not enable/start: even reboot must not bypass key/config provisioning.

if [ "${BALM_PRESERVE_NGINX:-0}" = 1 ]; then
  # Existing target TLS is parent-merged, never overwritten or re-enabled here.
  render "$KIT_DIR/nginx/balm-site.conf.in" /usr/local/lib/balm-ops/nginx/balm-site.conf.candidate 0644
  note "nginx merge candidate only; existing sites and enable links untouched"
else
  render "$KIT_DIR/nginx/balm-site.conf.in" /etc/nginx/sites-available/balm.conf 0644
  run mkdir -p "$(p /etc/nginx/sites-enabled)"
  if in_dry_run; then
    printf 'DRY-RUN: ln -sfn /etc/nginx/sites-available/balm.conf /etc/nginx/sites-enabled/balm.conf\n'
  else
    ln -sfn "$(p /etc/nginx/sites-available/balm.conf)" "$(p /etc/nginx/sites-enabled/balm.conf)"
  fi
fi
host_run nginx -t
if ! in_dry_run; then
  # Drain old writers before changing code under their import paths. Leave
  # stopped until the operator executes the guarded start entry.
  host_run systemctl stop balm-anchor.timer balm-anchor.service balm-portal.service
  "$PY" "$KIT_DIR/release.py" switch "$REL_ROOT/$STAMP" "$CUR"
fi

render "$KIT_DIR/fail2ban/filter.d/balm-auth.conf" /etc/fail2ban/filter.d/balm-auth.conf 0644
render "$KIT_DIR/fail2ban/jail.d/balm-auth.conf.in" /etc/fail2ban/jail.d/balm-auth.conf 0644

if in_dry_run; then
  printf 'DRY-RUN: cp logrotate/balm -> /etc/logrotate.d/balm (0644)\n'
else
  mkdir -p "$(p /etc/logrotate.d)"
  cp "$KIT_DIR/logrotate/balm" "$(p /etc/logrotate.d/balm)"
  chmod 0644 "$(p /etc/logrotate.d/balm)"
fi

echo "== 9/9 done — next steps =="
cat <<EOF
Layout installed. Continue the runbook (README-DEPLOY.md):
  1. edit $ENV_DST (placeholders -> real values)
  2. $OPS_DST/keygen.sh --master --backup
  3. run start-services.sh (validates keys/config BEFORE enabling/starting)
  4. nginx -t && systemctl reload nginx
  5. $OPS_DST/ufw.sh
  6. $OPS_DST/preflight.sh https://$BALM_DOMAIN
EOF
