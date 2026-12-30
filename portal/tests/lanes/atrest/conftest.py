"""Fixtures for the at-rest tests (security review H5): one fully populated
synthetic account per test module. The helpers are in atrest_fixtures.py."""
from __future__ import annotations

import pytest

from atrest_fixtures import populate


@pytest.fixture(scope="module")
def harness():
    from balm import lanes as lanes_pkg
    from balm.testing import make_harness

    h = make_harness(lanes=lanes_pkg.load_lanes())
    yield h
    h.close()


@pytest.fixture(scope="module")
def estate(harness):
    """(harness, account, ids): one fully populated synthetic account."""
    ac = harness.login("member")
    return harness, ac, populate(harness, ac)
