"""Insights lane test fixtures (CONTRACT §11).

Harness enables insights + the three source lanes (labs, meds, records) so
the adapters run against real sibling-lane stores; every value is
synthetic. A second harness WITHOUT the source lanes exercises the
degraded-adapter path.
"""
from __future__ import annotations

import pytest


from balm.lanes.insights import LANE as INSIGHTS
from balm.lanes.labs import LANE as LABS
from balm.lanes.meds import LANE as MEDS
from balm.lanes.records import LANE as RECORDS
from balm.testing import make_harness


@pytest.fixture()
def harness():
    h = make_harness(lanes=[INSIGHTS, LABS, MEDS, RECORDS])
    yield h
    h.close()


@pytest.fixture()
def solo():
    """Insights lane alone — all source lanes absent (degraded path)."""
    h = make_harness(lanes=[INSIGHTS])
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


def seed_labs_series(u, points, *, name="Hemoglobin", unit="g/dL",
                     rng="13.0-17.0", group_expect="hgb"):
    """POST one manual labs report per (day, value) tuple. All synthetic."""
    for day, value in points:
        r = u.post("/api/labs/manual", json={
            "collected_at": day,
            "rows": [{"name": name, "value": str(value), "unit": unit,
                      "range": rng}],
        })
        assert r.status_code == 201, r.text


def seed_med(u, name="Syntheticamine", code="123456",
             start_day="2026-06-15", end_day=None):
    r = u.post("/api/meds/meds", json={"name": name, "code": code,
                                       "start_day": start_day,
                                       **({"end_day": end_day}
                                          if end_day else {})})
    assert r.status_code in (200, 201), r.text
    return r.json()["data"]["med"]


def seed_problem(u, code, display, effective_dt, status="active"):
    r = u.post("/api/records/items", json={
        "kind": "problem", "code": code, "code_system": "snomed",
        "display": display, "status": status,
        "effective_dt": effective_dt})
    assert r.status_code in (200, 201), r.text
    return r.json()["data"]["item"]


def run_insights(u):
    r = u.post("/api/insights/run", json={})
    assert r.status_code == 200, r.text
    return r.json()["data"]


# stable-then-jump hemoglobin series: 13.5,13.6,13.4,13.5 then 17.9 (z >> 2)
HGB_STABLE = [("2026-05-01", 13.5), ("2026-06-01", 13.6),
              ("2026-07-01", 13.4), ("2026-08-01", 13.5)]
HGB_JUMP = HGB_STABLE + [("2026-09-01", 17.9)]
