#!/usr/bin/env bash
# Local release checks. Live acceptance requires separate operator authorization.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
export PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH="$PWD:$PWD/tests"
PY="${BALM_TEST_PYTHON:-.venv/bin/python}"
if [[ ! -x "$PY" ]]; then
  printf '%s\n' 'Create a test environment from requirements.txt and install pytest-socket.' >&2
  exit 2
fi
"$PY" -B -m pytest -q --tb=short -p no:cacheprovider --disable-socket --allow-unix-socket tests/test_unit.py
