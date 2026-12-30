"""A renamed watch item takes its "done" timeline entries with it."""
from __future__ import annotations

from balm.core import timeline as timeline_mod

ITEM = {"title": "Synthetic quarterly lab panel", "category": "lab", "cadence_n": 3,
        "cadence_unit": "m", "anchor_date": "2026-08-10", "artifact_ref": None, "note": ""}


def _patch(u, path, json):
    return u._c.patch(path, json=json, headers=u._headers())


def _said(uid, item_id):
    mine = [e for e in timeline_mod.list(uid, cards=["watch"]) if e["ref_id"] == item_id]
    return sorted((e["kind"], e["title"], e["occurred_at"][:10]) for e in mine)


def test_a_renamed_item_takes_its_done_entries_with_it(harness, member):
    uid = member.user["id"]
    item = member.post("/api/watch/items", json=ITEM).json()["data"]["item"]
    other_item = member.post("/api/watch/items", json={**ITEM, "title": "Synthetic eye check"}
                             ).json()["data"]["item"]
    url = f"/api/watch/items/{item['id']}"
    events = []
    for day in ("2026-08-12", "2026-11-09"):
        r = member.post(f"{url}/done", json={"done_date": day})
        assert r.status_code == 200, r.text
        events.append(r.json()["data"]["event"])
    assert member.post(f"/api/watch/items/{other_item['id']}/done",
                       json={"done_date": "2026-11-09"}).status_code == 200
    assert _said(uid, item["id"]) == [
        ("done", "Done: Synthetic quarterly lab panel", "2026-08-12"),
        ("done", "Done: Synthetic quarterly lab panel", "2026-11-09")]

    assert _patch(member, url, {"title": "Renamed synthetic panel"}).status_code == 200
    assert _said(uid, item["id"]) == [
        ("done", "Done: Renamed synthetic panel", "2026-08-12"),
        ("done", "Done: Renamed synthetic panel", "2026-11-09")], "each keeps the day it was done"
    assert _said(uid, other_item["id"]) == [("done", "Done: Synthetic eye check", "2026-11-09")]

    # an edit that leaves the name alone changes nothing
    before = timeline_mod.list(uid, cards=["watch"])
    assert _patch(member, url, {"note": "synthetic note"}).status_code == 200
    assert timeline_mod.list(uid, cards=["watch"]) == before

    # undoing one entry still removes exactly that day's
    r = member.delete(f"{url}/events/{events[0]['id']}")
    assert r.status_code == 200, r.text
    assert _said(uid, item["id"]) == [("done", "Done: Renamed synthetic panel", "2026-11-09")]
