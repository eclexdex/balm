#!/usr/bin/env bash
# Offline unit checks only. This runner never starts services or copies files to a host.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
export PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH="$PWD:$PWD/tests"
PY="${BALM_TEST_PYTHON:-.venv/bin/python}"
if [[ ! -x "$PY" ]]; then
  printf '%s\n' 'Set BALM_TEST_PYTHON to the absolute path of your test interpreter.' >&2
  exit 2
fi
"$PY" -B -m pytest -q --tb=short -p no:cacheprovider --disable-socket --allow-unix-socket tests/test_units.py
