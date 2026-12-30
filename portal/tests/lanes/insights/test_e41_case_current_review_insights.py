"""ERRATA E41, group case-current, after the review of the branch: Insights
and a medicine restarted after a stop. Its earlier period is a window of its
own, of the same medicine: still taken when the medicine is, and one
medicine, not two. Synthetic names and days relative to today only.
"""
from __future__ import annotations

from datetime import date, timedelta

from balm.core import crypto, db as db_mod
from balm.lanes.insights import engine

TODAY = date.today()


def d(n: int) -> str:
    return (TODAY + timedelta(days=n)).isoformat()


def data(r, status=200):
    assert r.status_code == status, (r.status_code, r.text[:400])
    return r.json()["data"]


def _patch(u, path, body):
    return u._c.patch(path, json=body, headers=u._headers())


def seed_problem(u, code, display, effective_dt):
    data(u.post("/api/records/items", json={"kind": "problem", "code": code, "code_system": "snomed",
                                            "display": display, "status": "active",
                                            "effective_dt": effective_dt}))


def _restarted(member) -> tuple[str, dict]:
    med = data(member.post("/api/meds/meds", json={"name": "Synthalol", "dose": "25 mg", "start_day": d(-2000)}))["med"]
    url = f"/api/meds/meds/{med['id']}"
    assert _patch(member, url, {"active": False, "end_day": d(-100)}).status_code == 200
    return url, data(_patch(member, url, {"active": True}))["med"]


def test_the_earlier_period_of_a_medicine_taken_now_is_not_shown_as_stopped(harness, member):
    url, back = _restarted(member)
    seed_problem(member, "12345678", "Synthetic rash", d(-500))        # in the first period
    seed_problem(member, "23456789", "Synthetic cough", d(-50))        # in the gap
    rows = data(member.get("/api/insights/cooccurrence"))["rows"]
    assert [(r["med"], r["active"], r["med_from"], r["med_to"], r["problem"]) for r in rows] == [
        ("Synthalol", True, d(-2000), d(-100), "Synthetic rash")]
    # stopped again: both periods are a stopped medicine's
    assert _patch(member, url, {"active": False, "end_day": back["start_day"]}).status_code == 200
    rows = data(member.get("/api/insights/cooccurrence"))["rows"]
    assert [(r["active"], r["med_from"]) for r in rows] == [(False, d(-2000))]


def test_a_restarted_medicine_is_counted_once(harness, member):
    _restarted(member)
    data(member.post("/api/meds/meds", json={"name": "Synthamine", "start_day": d(-30)}))
    data(member.post("/api/labs/manual", json={
        "collected_at": d(-20), "rows": [{"name": "Hemoglobin", "value": "14.1", "unit": "g/dL",
                                          "range": "13.0-17.0"}]}), 201)
    assert data(member.get("/api/insights/cooccurrence"))["meds"] == 2
    assert data(member.get("/api/insights/overview"))["sources"]["meds"]["meds"] == 2
    run = data(member.post("/api/insights/run", json={}))["run"]
    assert run["sources"]["meds"] == 2
    # the windows themselves: three, one of them an earlier period
    uid = member.user["id"]
    meds = engine.fetch_meds(db_mod.get_db(), crypto.keyring.for_user(uid), uid)
    assert len(meds) == 3 and engine.count_meds(meds) == 2
    assert sorted((m["name"], bool(m.get("earlier"))) for m in meds) == [
        ("Synthalol", False), ("Synthalol", True), ("Synthamine", False)]
