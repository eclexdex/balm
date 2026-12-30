"""Advocacy lane test fixtures (CONTRACT §11). Synthetic data only.

The harness runs the cards the gap rules read (visits, imaging, labs, records,
medications, care team) next to the advocacy lane, so the rules are exercised
through the other cards' real stores. `solo` runs the lane by itself: every
other card is then "off".
"""
from __future__ import annotations

import pytest

from balm.lanes.advocacy import LANE
from balm.lanes.careteam import LANE as CARETEAM
from balm.lanes.imaging import LANE as IMAGING
from balm.lanes.labs import LANE as LABS
from balm.lanes.meds import LANE as MEDS
from balm.lanes.records import LANE as RECORDS
from balm.lanes.timeline import LANE as TIMELINE
from balm.lanes.visit import LANE as VISIT
from balm.testing import make_harness

TZ = {"X-BALM-TZ": "UTC"}


@pytest.fixture()
def harness():
    h = make_harness(lanes=[VISIT, IMAGING, LABS, RECORDS, MEDS, CARETEAM, TIMELINE, LANE])
    yield h
    h.close()


@pytest.fixture()
def solo():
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


def data(response, status=200):
    assert response.status_code == status, response.text
    return response.json()["data"]


def add_visit(ac, **kw):
    body = {"visit_date": "2026-03-03", "facility": "Example Valley Clinic",
            "provider": "Dr. Sample Rivera", "reason": "check-up", "summary": ""}
    body.update(kw)
    return data(ac.post("/api/visit/visits", json=body))["visit"]


def overview(ac):
    return data(ac.get("/api/advocacy/overview"))


def gap_of(ov, kind, **match):
    for g in ov["gaps"]:
        if g["kind"] == kind and all(g.get(k) == v for k, v in match.items()):
            return g
    raise AssertionError(f"no {kind} gap in {[g['kind'] for g in ov['gaps']]}")


def new_request(ac, keys, holder="Example Valley Clinic", address="", **kw):
    body = {"kind": "access", "holder": {"name": holder, "address": address},
            "gap_keys": list(keys)}
    body.update(kw)
    return data(ac.post("/api/advocacy/requests", json=body))["request"]
