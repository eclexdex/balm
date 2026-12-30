"""An edited medicine takes its timeline entries with it (name, dose, days)."""
from __future__ import annotations

from datetime import date, timedelta

from balm.core import timeline as timeline_mod
from balm.lanes.meds import engine

MED = {"name": "Zytoquixinamine", "code": "111111", "dose": "10 mg", "route": "oral",
       "schedule": "1 tab mornings", "start_day": "2026-01-05"}
LATER = (date.today() + timedelta(days=45)).isoformat()


def _patch(u, path, json):
    return u._c.patch(path, json=json, headers=u._headers())


def _said(uid, med_id):
    """[(kind, title, day)] of the medicine's entries, oldest day first."""
    mine = [e for e in timeline_mod.list(uid, cards=["meds"]) if e["ref_id"] == med_id]
    return sorted((e["kind"], e["title"], e["occurred_at"][:10]) for e in mine)


def test_an_edited_medicine_takes_its_timeline_entries_with_it(harness, member):
    uid = member.user["id"]
    r = member.post("/api/meds/meds", json=MED)
    assert r.status_code == 200, r.text
    mid = r.json()["data"]["med"]["id"]
    url = f"/api/meds/meds/{mid}"
    assert _said(uid, mid) == [("start", "Started Zytoquixinamine 10 mg", "2026-01-05")]

    # a new name, dose and first day
    r = _patch(member, url, {"name": "Renamedol", "dose": "20 mg", "start_day": "2026-01-02"})
    assert r.status_code == 200, r.text
    assert _said(uid, mid) == [("start", "Started Renamedol 20 mg", "2026-01-02")]

    # an edit of something the entry does not say changes nothing
    before = timeline_mod.list(uid, cards=["meds"])
    assert _patch(member, url, {"notes": "synthetic note"}).status_code == 200
    assert timeline_mod.list(uid, cards=["meds"]) == before

    # stopped; then the last day is corrected, and the name once more
    assert _patch(member, url, {"active": False, "end_day": "2026-03-01"}).status_code == 200
    assert _said(uid, mid) == [("start", "Started Renamedol 20 mg", "2026-01-02"),
                               ("stop", "Stopped Renamedol 20 mg", "2026-03-01")]
    assert _patch(member, url, {"end_day": "2026-03-05", "name": "Thirdname"}).status_code == 200
    assert _said(uid, mid) == [("start", "Started Thirdname 20 mg", "2026-01-02"),
                               ("stop", "Stopped Thirdname 20 mg", "2026-03-05")]

    # restarted and renamed in one go: every entry carries the new name,
    # and the earlier stop keeps the day it happened
    r = _patch(member, url, {"active": True, "name": "Fourthname"})
    assert r.json()["data"]["transition"] == "restart"
    restarted = engine.today_utc()      # the day the card dates a restart by
    assert _said(uid, mid) == [("start", "Restarted Fourthname 20 mg", restarted),
                               ("start", "Started Fourthname 20 mg", "2026-01-02"),
                               ("stop", "Stopped Fourthname 20 mg", "2026-03-05")]

    # a planned last day on a medicine being taken is not a stop
    assert _patch(member, url, {"end_day": LATER}).status_code == 200
    assert ("stop", "Stopped Fourthname 20 mg", "2026-03-05") in _said(uid, mid)

    assert member.delete(url).status_code == 200
    assert _said(uid, mid) == []


def test_one_medicines_edit_leaves_another_medicines_entries(harness, member):
    uid = member.user["id"]
    a = member.post("/api/meds/meds", json=MED).json()["data"]["med"]["id"]
    b = member.post("/api/meds/meds", json={**MED, "name": "Secobine"}).json()["data"]["med"]["id"]
    kept = _said(uid, b)
    assert _patch(member, f"/api/meds/meds/{a}", {"name": "Renamedol"}).status_code == 200
    assert _said(uid, b) == kept
    assert _said(uid, a) == [("start", "Started Renamedol 10 mg", "2026-01-05")]
