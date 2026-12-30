"""Case lane test fixtures (CONTRACT §11)."""
from __future__ import annotations

import pytest

from balm.lanes.case import LANE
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


def make_case(ac, title="Knee pain after a fall", condition="knee sprain"):
    r = ac.post("/api/case/cases", json={"title": title, "condition": condition})
    assert r.status_code == 200, r.text
    return r.json()["data"]
