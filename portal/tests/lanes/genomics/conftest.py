"""V-GENOMICS test fixtures: tiny local reference DB + real harness."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from balm.lanes.genomics import LANE, build_reference  # noqa: E402
from balm.lanes.genomics.engine.reference import RefDB, default_ref_path  # noqa: E402
from balm.testing import make_harness  # noqa: E402

REFDATA = Path(__file__).parent / "refdata"


def build_ref(path: str) -> dict:
    return build_reference.build_from_source_dir(str(REFDATA), path)


@pytest.fixture(scope="session")
def ref_db_path(tmp_path_factory) -> str:
    p = tmp_path_factory.mktemp("genref") / "genomics_reference.sqlite"
    build_ref(str(p))
    return str(p)


@pytest.fixture(scope="session")
def refdb(ref_db_path) -> RefDB:
    return RefDB(ref_db_path)


@pytest.fixture(scope="session")
def no_refdb(tmp_path_factory) -> RefDB:
    """A RefDB whose file does not exist (graceful degradation paths)."""
    return RefDB(str(tmp_path_factory.mktemp("noref") / "missing.sqlite"))


@pytest.fixture(scope="module")
def harness():
    # One harness per module is fine now: core's register_migrations dedupes
    # per (prefix, version, sql), so several make_harness calls in one process
    # coexist (proven by test_e8_tables.py, which builds a second harness).
    # Tests stay independent by using a fresh user per test (harness.login()).
    h = make_harness(lanes=[LANE])
    # point the lane at the fixture-built reference DB inside this harness
    out = os.path.join(h.settings.data_dir, "genomics_reference.sqlite")
    build_ref(out)
    yield h
    h.close()
