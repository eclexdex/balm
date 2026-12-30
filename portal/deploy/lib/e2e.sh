#!/usr/bin/env bash
# Legacy preflight adapter. The old flow logged invite fragments/enrollment
# responses. It is retired, not represented as an authenticated happy-path PASS.
# This adapter exercises the canonical REAL synthetic recovery/ASGI drill only.
set -euo pipefail
PY="$1"; KIT_DIR="$4"
exec "$PY" "$KIT_DIR/ops.py" drill --selftest --strict