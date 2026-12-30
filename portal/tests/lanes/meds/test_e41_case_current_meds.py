"""ERRATA E41, group case-current: a medicine restarted after a stop is taken
in periods. The restart starts a new period on the person's day and the
period before is kept, so the gap is never read as taken: on the card, the
doctor sheet, Insights, the image read and Ask. Synthetic names and days
relative to today only.
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from balm.core import crypto, db as db_mod
from balm.core import timeline as timeline_mod
from balm.core import web
from balm.lanes.meds import LANE, engine
from balm.testing import make_harness

TODAY = date.today()
# the person's day when a request names no zone (the harness sends none): the UTC day
RESTART_DAY = web.local_today("UTC")


def d(n: int) -> str:
    return (TODAY + timedelta(days=n)).isoformat()


@pytest.fixture()
def h():
    harness = make_harness(lanes=[LANE])
    yield harness
    harness.close()


def _patch(u, path, body, **headers):
    return u._c.patch(path, json=body, headers=u._headers(headers or None))


def _add(u, body):
    r = u.post("/api/meds/meds", json=body)
    assert r.status_code == 200, r.text
    return r.json()["data"]["med"]


def _rc(ac):
    uid = ac.user["id"]
    return SimpleNamespace(user=SimpleNamespace(id=uid), db=db_mod.get_db(), ukey=crypto.keyring.for_user(uid))


def _restarted(h):
    ac = h.login("member", email="member1@synthetic.test")
    med = _add(ac, {"name": "Synthalol", "dose": "25 mg", "start_day": d(-700)})
    url = f"/api/meds/meds/{med['id']}"
    assert _patch(ac, url, {"active": False, "end_day": d(-600)}).status_code == 200
    back = _patch(ac, url, {"active": True}).json()["data"]["med"]
    return ac, med, url, back


def test_a_restart_after_a_stop_starts_a_new_period_and_keeps_the_one_before(h):
    ac, med, url, back = _restarted(h)
    assert back["active"] is True and back["start_day"] == RESTART_DAY and back["end_day"] is None
    assert back["earlier"] == [{"start_day": d(-700), "end_day": d(-600)}]
    exported = json.loads(LANE.export(_rc(ac))["medications.json"])[0]
    assert exported["start_day"] == RESTART_DAY and exported["earlier_periods"] == [{"start_day": d(-700), "end_day": d(-600)}]
    said = sorted((e["title"].split(" ")[0], e["occurred_at"][:10])
                  for e in timeline_mod.list(ac.user["id"], cards=["meds"], limit=-1) if e["ref_id"] == med["id"])
    assert said == [("Restarted", RESTART_DAY), ("Started", d(-700)), ("Stopped", d(-600))]
    # stopped again: two periods, and the gap is in neither
    again = _patch(ac, url, {"active": False, "end_day": RESTART_DAY}).json()["data"]["med"]
    assert (again["start_day"], again["end_day"]) == (RESTART_DAY, RESTART_DAY) and len(again["earlier"]) == 1


def test_a_restart_before_the_planned_stop_day_only_takes_the_stop_back(h):
    ac = h.login("member", email="member1@synthetic.test")
    med = _add(ac, {"name": "Synthalol", "dose": "25 mg", "start_day": d(-30)})
    url = f"/api/meds/meds/{med['id']}"
    assert _patch(ac, url, {"active": False, "end_day": d(10)}).status_code == 200     # a stop planned ahead
    back = _patch(ac, url, {"active": True}).json()["data"]["med"]
    assert (back["start_day"], back["end_day"]) == (d(-30), None) and "earlier" not in back


def test_the_restart_entry_is_on_the_persons_own_day(h):
    ac = h.login("member", email="member1@synthetic.test")
    days = set()
    for zone in ("Pacific/Kiritimati", "Pacific/Pago_Pago"):        # one is always another day than UTC
        med = _add(ac, {"name": f"Synthamine {zone[-4:]}", "start_day": d(-30)})
        url = f"/api/meds/meds/{med['id']}"
        assert _patch(ac, url, {"active": False, "end_day": d(-10)}, **{"X-BALM-TZ": zone}).status_code == 200
        back = _patch(ac, url, {"active": True}, **{"X-BALM-TZ": zone}).json()["data"]["med"]
        restarted = [e["occurred_at"][:10] for e in timeline_mod.list(ac.user["id"], cards=["meds"], limit=-1)
                     if e["ref_id"] == med["id"] and e["title"].startswith("Restarted")]
        assert restarted == [web.local_today(zone)] and back["start_day"] == web.local_today(zone)
        days.add(restarted[0])
    assert len(days) == 2


def test_the_gap_is_not_read_as_taken_by_insights_the_image_read_the_sheet_or_ask(h):
    from balm.lanes.ask import corpus
    from balm.lanes.case import sheet as case_sheet, sources as case_sources
    from balm.lanes.imaging.engine import context as img_ctx
    from balm.lanes.insights import engine as ins

    ac, med, url, back = _restarted(h)
    rc = _rc(ac)
    meds = ins.fetch_meds(rc.db, rc.ukey, ac.user["id"])
    problem = {"code": "", "display": "Synthetic rash", "status": "active"}
    in_gap = dict(problem, effective_dt=d(-300), created=d(-300) + "T00:00:00Z")
    in_first = dict(problem, effective_dt=d(-650), created=d(-650) + "T00:00:00Z")
    assert ins.cooccurrence(meds, [in_gap]) == []
    assert [r["med_from"] for r in ins.cooccurrence(meds, [in_first])] == [d(-700)]
    lines, _why = case_sheet._medicines({"meds": case_sources._meds(rc)})
    assert [l["date"] for l in lines] == [RESTART_DAY]              # "since" the restart, not the first start
    assert _patch(ac, url, {"active": False, "end_day": RESTART_DAY}).status_code == 200
    exported = json.loads(LANE.export(rc)["medications.json"])
    assert img_ctx._medicine_lines(exported, [], TODAY + timedelta(days=-300)) == []
    assert img_ctx._medicine_lines(exported, [], TODAY + timedelta(days=-650)) == ["Synthalol 25 mg (stopped since)"]
    (rec,) = corpus._meds({"meds/medications.json": exported})
    assert f"Taken earlier: from {d(-700)} to {d(-600)}" in rec.text and f"Started: {RESTART_DAY}" in rec.text


def test_a_medicine_never_restarted_reads_exactly_as_before(h):
    ac = h.login("member", email="member1@synthetic.test")
    med = _add(ac, {"name": "Synthalol", "dose": "25 mg", "start_day": d(-20)})
    assert "earlier" not in med
    exported = json.loads(LANE.export(_rc(ac))["medications.json"])[0]
    assert "earlier_periods" not in exported
    store = engine.Store(ac.user["id"], db_mod.get_db(), crypto.keyring.for_user(ac.user["id"]))
    assert "earlier" not in store.get(med["id"])
