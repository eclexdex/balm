"""Load ONE private onboarding module, then execute real regression tests.

This process-local import overlay never alters shared source. All dependent
core APIs and the canonical SCRIPT loader remain real repository imports.
"""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import balm.core
import balm.core.onboard_voice
import pytest

private_file = Path(sys.argv[1]).resolve()
allowed = ROOT / 'tmp/PROD-ONB-SOL/mutants'
if os.environ.get('BALM_E2E_MUTANTS_DIR'):  # set by onboard_mutants.py, which checked it
    allowed = Path(os.environ['BALM_E2E_MUTANTS_DIR']).resolve()
if allowed not in private_file.parents:
    raise SystemExit('private mutation path outside owned zone')
name = 'balm.core.onboard_voice'
spec = importlib.util.spec_from_file_location(name, private_file)
assert spec and spec.loader
module = importlib.util.module_from_spec(spec)
sys.modules[name] = module
setattr(balm.core, 'onboard_voice', module)
spec.loader.exec_module(module)
raise SystemExit(pytest.main([
    str(ROOT / 'tests/core/test_onboard_voice.py'),
    str(ROOT / 'tests/core/test_onboard_profile.py'),
    '-k', sys.argv[2], '-q', '-p', 'no:cacheprovider',
]))
