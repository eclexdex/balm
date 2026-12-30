#!/usr/bin/env bash
# make-release.sh — build the git-less release tarball install.sh consumes.
# Run by the ORCHESTRATOR on a machine with the source tree (not on the target).
#
#   make-release.sh [--out FILE] [--src DIR] [--allow-unpushed] [--dry-run]
#
# Without --source-commit, builds only from a clean tree whose HEAD is pushed
# to origin, and records origin URL + exact tag (if any) in the manifest.
#
# Contains exactly: balm/ static/ deploy/ requirements.lock (no git, no tmp,
# no .venv, no tests, no reference, no seats). Output default:
# balm-release-<UTC stamp>.tar.gz next to this script.
set -euo pipefail
KIT_DIR="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib/common.sh
. "$KIT_DIR/lib/common.sh"

OUT=""; SRC=""; PATHS=""; COMMIT=""; REPO=""; TAG=""; ALLOW_UNPUSHED=0
prev=""
for arg in "$@"; do
  if [ "$prev" = "--out" ]; then OUT="$arg"; prev=""; continue; fi
  if [ "$prev" = "--src" ]; then SRC="$arg"; prev=""; continue; fi
  if [ "$prev" = "--paths" ]; then PATHS="$arg"; prev=""; continue; fi
  if [ "$prev" = "--source-commit" ]; then COMMIT="$arg"; prev=""; continue; fi
  if [ "$prev" = "--source-repo" ]; then REPO="$arg"; prev=""; continue; fi
  if [ "$prev" = "--source-tag" ]; then TAG="$arg"; prev=""; continue; fi
  case "$arg" in
    --out|--src|--paths|--source-commit|--source-repo|--source-tag) prev="$arg" ;;
    --allow-unpushed) ALLOW_UNPUSHED=1 ;;
    --dry-run) # shellcheck disable=SC2034  # consumed by lib/common.sh
      DRY_RUN=1 ;;
    -h|--help) sed -n '2,7p' "$0"; exit 0 ;;
    *) die "unknown arg: $arg" ;;
  esac
done
SRC="${SRC:-$(cd "$KIT_DIR/.." && pwd)}"
OUT="${OUT:-$KIT_DIR/balm-release-$(stamp_now).tar.gz}"
PATHS="${PATHS:-$SRC/deploy/release-paths.txt}"
[ -z "$prev" ] || die "missing option value"
if [ -z "$COMMIT" ]; then
  COMMIT="$(git -C "$SRC" rev-parse HEAD)"
  [ -z "$(git -C "$SRC" status --porcelain --untracked-files=no)" ] \
    || die "uncommitted changes in $SRC: commit and push before building a release"
  if [ "$ALLOW_UNPUSHED" != 1 ]; then
    git -C "$SRC" fetch -q origin || die "cannot reach origin to confirm the commit is pushed"
    [ -n "$(git -C "$SRC" branch -r --contains "$COMMIT")" ] \
      || die "HEAD $COMMIT is not on origin: push before building (or --allow-unpushed)"
  fi
  [ -n "$REPO" ] || REPO="$(git -C "$SRC" remote get-url origin 2>/dev/null || true)"
  [ -n "$TAG" ] || TAG="$(git -C "$SRC" describe --exact-match --tags "$COMMIT" 2>/dev/null || true)"
fi

if in_dry_run; then
  printf 'DRY-RUN: reviewed paths %s -> %s; source_commit %s repo %s tag %s\n' "$PATHS" "$OUT" "$COMMIT" "${REPO:--}" "${TAG:--}"
  exit 0
fi
exec "${BALM_PYTHON:-python3}" "$KIT_DIR/release.py" build --src "$SRC" --out "$OUT" \
  --paths "$PATHS" --source-commit "$COMMIT" ${REPO:+--source-repo "$REPO"} ${TAG:+--source-tag "$TAG"}
