"""An edited visit takes its timeline entry with it (name and day)."""
from __future__ import annotations

from balm.core import timeline as timeline_mod


def _patch(u, path, json):
    return u._c.patch(path, json=json, headers=u._headers())


def _entries(uid, kind=None):
    return [e for e in timeline_mod.list(uid, cards=["visit"]) if kind in (None, e["kind"])]


def test_an_edited_visit_takes_its_timeline_entry_with_it(harness, member):
    uid = member.user["id"]
    r = member.post("/api/visit/visits", json={
        "visit_date": "2026-06-15", "facility": "Synthetic General Hospital",
        "provider": "Dr. Ada Fake", "reason": "Annual synthetic check-up"})
    assert r.status_code == 200, r.text
    vid = r.json()["data"]["visit"]["id"]
    r = member.post(f"/api/visit/visits/{vid}/followups",
                    json={"text": "Book the synthetic scan", "due": "2026-09-01"})
    assert r.status_code == 200, r.text
    [first] = _entries(uid, "visit")
    assert (first["title"], first["occurred_at"]) == (
        "Synthetic General Hospital: Annual synthetic check-up", "2026-06-15")
    [followup] = _entries(uid, "followup")

    r = _patch(member, f"/api/visit/visits/{vid}",
               {"facility": "Renamed Synthetic Clinic", "visit_date": "2026-07-02"})
    assert r.status_code == 200, r.text
    [entry] = _entries(uid, "visit")
    assert entry["title"] == "Renamed Synthetic Clinic: Annual synthetic check-up"
    assert entry["occurred_at"] == "2026-07-02"
    assert entry["ref_type"] == "visit" and entry["ref_id"] == vid
    assert _entries(uid, "followup") == [followup], "the follow-up keeps its own entry"

    # an edit that changes neither the name nor the day leaves the entry alone
    assert _patch(member, f"/api/visit/visits/{vid}", {"summary": "Synthetic note."}).status_code == 200
    assert _entries(uid, "visit") == [entry]

    # only the reason: the title follows, the day stays
    assert _patch(member, f"/api/visit/visits/{vid}", {"reason": "Synthetic review"}).status_code == 200
    [entry] = _entries(uid, "visit")
    assert (entry["title"], entry["occurred_at"]) == (
        "Renamed Synthetic Clinic: Synthetic review", "2026-07-02")

    # and the visit still takes every entry with it when it is deleted
    assert member.delete(f"/api/visit/visits/{vid}").status_code == 200
    assert _entries(uid) == []


def test_another_persons_edit_never_touches_my_entry(harness, member, other):
    uid = member.user["id"]
    r = member.post("/api/visit/visits", json={
        "visit_date": "2026-06-15", "facility": "Synthetic General Hospital"})
    vid = r.json()["data"]["visit"]["id"]
    before = _entries(uid)
    assert _patch(other, f"/api/visit/visits/{vid}", {"facility": "Not mine"}).status_code == 404
    assert _entries(uid) == before
    assert _entries(other.user["id"]) == []
