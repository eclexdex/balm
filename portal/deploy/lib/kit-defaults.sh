#!/usr/bin/env bash
# kit-defaults.sh — deploy-kit-only knob DEFAULTS. Sourced, never executed.
#
# lib/common.sh load_env() sources this FIRST, before balm.env.example and
# /etc/balm/balm.env, so that:
#   - the env example can keep the kit knobs as documentation comments only
#     (its uncommented block stays exactly the 16 app vars of E9 print-env),
#   - --dry-run and fake-root runs still have working values (set -u safe),
#   - operators override by uncommenting a knob in /etc/balm/balm.env (it is
#     sourced later, so it wins), BALM_ENV_OVERRIDE_FILE wins over everything.
# NOTHING in here is read by the app itself (balm.core.config.Settings
# reads exactly the 16 BALM_* vars listed at the top of balm.env.example).
#
# shellcheck disable=SC2034  # defaults file: every var is consumed by the
# kit script that sources this via lib/common.sh load_env(), not here.

# ---- The six brief-level placeholders --------------------------------------
BALM_DOMAIN="balm.example.com"            # public DNS name, TLS cert name
LAN_CIDR="198.18.0.0/24"                   # LAN allowed SSH + fail2ban ignore
TAILNET_CIDR="198.18.1.0/24"               # synthetic example; parent supplies real narrow range
BACKUP_TARGET="/var/backups/balm-store"    # dedicated local/mounted store, no implicit SSH
GATE="gate.example.test:4000"              # anchor broadcast gateway (host:port)
LIT="lit.example.test:8090"                # literature search (host:port)

# ---- Deploy layout ----------------------------------------------------------
BALM_RELEASES_DIR="/opt/balm/releases"
BALM_VENV_DIR="/opt/balm/current/.venv"
BALM_CURRENT="/opt/balm/current"           # symlink -> releases/<stamp>
BALM_RELEASE_TARBALL=""                    # git-less release tarball (install.sh)
BALM_ETC_DIR="/etc/balm"
BALM_BACKUP_KEY_FILE="/etc/balm/backup.key"
BALM_DB_PATH="/var/lib/balm/balm.db"       # snapshot source for backup.sh
BALM_BACKUP_ROOT="/var/backups/balm"       # local staging before rsync
BALM_LOG_DIR="/var/log/balm"

# ---- Backup retention (restore-drill proves these are honoured) ------------
BACKUP_KEEP_DAILY=7    # keep newest N nightly DB snapshots unconditionally
BACKUP_KEEP_WEEKLY=4   # additionally keep the last snapshot of N weeks
BACKUP_KEEP_MONTHLY=6  # additionally keep the last snapshot of N months

# ---- Staging (preflight.sh --e2e) -------------------------------------------
BALM_STAGING_HOST="127.0.0.1"
BALM_STAGING_PORT="8710"
BALM_E2E_UPLOAD_ROUTE="/api/labs/upload"   # upload happy-path lane route
