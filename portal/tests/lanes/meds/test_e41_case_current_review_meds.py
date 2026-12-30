"""ERRATA E41, group case-current, after the review of the branch: what a
Swarm reviewer reads of a medicine that was restarted after a stop, and a
restart that names its own start day. Synthetic names and days relative to
today only.
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from balm.core import crypto, db as db_mod
from balm.lanes.meds import LANE
from balm.testing import make_harness

TODAY = date.today()


def d(n: int) -> str:
    return (TODAY + timedelta(days=n)).isoformat()


@pytest.fixture()
def h():
    harness = make_harness(lanes=[LANE])
    yield harness
    harness.close()


def _patch(u, path, body):
    return u._c.patch(path, json=body, headers=u._headers())


def _add(u, body):
    r = u.post("/api/meds/meds", json=body)
    assert r.status_code == 200, r.text
    return r.json()["data"]["med"]


def _exported(ac) -> list[dict]:
    uid = ac.user["id"]
    rc = SimpleNamespace(user=SimpleNamespace(id=uid), db=db_mod.get_db(), ukey=crypto.keyring.for_user(uid))
    return json.loads(LANE.export(rc)["medications.json"])


def test_the_swarm_reviewer_reads_the_earlier_period_of_a_restarted_medicine(h):
    from balm.lanes.swarm.engine import sources as swarm_sources

    ac = h.login("member", email="member1@synthetic.test")
    med = _add(ac, {"name": "Synthalol", "dose": "25 mg", "start_day": d(-2000)})
    url = f"/api/meds/meds/{med['id']}"
    assert _patch(ac, url, {"active": False, "end_day": d(-100)}).status_code == 200
    back = _patch(ac, url, {"active": True}).json()["data"]["med"]
    (row,) = _exported(ac)
    assert row["taken_earlier"] == f"{d(-2000)} to {d(-100)}"
    assert row["earlier_periods"] == [{"start_day": d(-2000), "end_day": d(-100)}]   # as before, for Ask and Imaging
    seen = swarm_sources.render_item(row, "meds")
    assert f"taken_earlier: {d(-2000)} to {d(-100)}" in seen
    assert f"start_day: {back['start_day']}" in seen


def test_a_medicine_never_restarted_has_no_earlier_field(h):
    ac = h.login("member", email="member1@synthetic.test")
    _add(ac, {"name": "Synthalol", "dose": "25 mg", "start_day": d(-20)})
    (row,) = _exported(ac)
    assert "taken_earlier" not in row and "earlier_periods" not in row


def test_a_restart_that_names_a_start_day_after_the_stop_starts_a_new_period(h):
    ac = h.login("member", email="member1@synthetic.test")
    med = _add(ac, {"name": "Synthamine", "start_day": d(-300)})
    url = f"/api/meds/meds/{med['id']}"
    assert _patch(ac, url, {"active": False, "end_day": d(-200)}).status_code == 200
    r = _patch(ac, url, {"active": True, "start_day": d(-50)})
    assert r.status_code == 200, r.text
    back = r.json()["data"]["med"]
    assert (back["active"], back["start_day"], back["end_day"]) == (True, d(-50), None)
    assert back["earlier"] == [{"start_day": d(-300), "end_day": d(-200)}]
    # stopped and restarted once more: both earlier periods reach a reader, oldest first
    assert _patch(ac, url, {"active": False, "end_day": d(-10)}).status_code == 200
    assert _patch(ac, url, {"active": True}).status_code == 200
    (row,) = _exported(ac)
    assert row["taken_earlier"] == f"{d(-300)} to {d(-200)}; {d(-50)} to {d(-10)}"
    # a last day before the new start is still refused, restart or not
    stopped = _add(ac, {"name": "Synthazide", "start_day": d(-300)})
    url2 = f"/api/meds/meds/{stopped['id']}"
    assert _patch(ac, url2, {"active": False, "end_day": d(-200)}).status_code == 200
    assert _patch(ac, url2, {"active": True, "start_day": d(-50), "end_day": d(-60)}).status_code == 400
    assert _patch(ac, url2, {"start_day": d(-50)}).status_code == 400          # no restart: the stop day stands
