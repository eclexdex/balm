"""Records lane test fixtures (CONTRACT §11)."""
from __future__ import annotations

import pytest

from balm.lanes.records import LANE
from balm.testing import make_harness


@pytest.fixture()
def harness():
    h = make_harness(lanes=[LANE])
    yield h
    h.close()


@pytest.fixture()
def member(harness):
    return harness.login("member")


@pytest.fixture()
def other(harness):
    return harness.login("member")


@pytest.fixture()
def admin(harness):
    return harness.login("admin")
