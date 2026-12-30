"""A retitled saved reference takes its timeline entries with it."""
from __future__ import annotations

from balm.core import timeline as timeline_mod

DOC = "pubmed:00000001"


def _patch(u, path, json):
    return u._c.patch(path, json=json, headers=u._headers())


def _save(member, doc_id=DOC, title="Synthetic study of placeholder imaging"):
    r = member.post("/api/library/items", json={
        "doc_id": doc_id, "title": title, "journal": "Journal of Tests", "year": 2026,
        "authors": "Ada Synthetic", "tags": ["imaging"], "snippet": "synthetic snippet",
        "score": 0.97})
    assert r.status_code == 200, r.text
    return r.json()["data"]["item"]


def _said(uid, doc_id=DOC):
    mine = [e for e in timeline_mod.list(uid, cards=["library"]) if e["ref_id"] == doc_id]
    return sorted((e["kind"], e["title"]) for e in mine)


def test_a_retitled_reference_takes_its_timeline_entries_with_it(harness, member):
    uid = member.user["id"]
    item = _save(member)
    _save(member, doc_id="pubmed:00000002", title="Another synthetic paper")
    r = member.post(f"/api/library/items/{item['id']}/notes", json={"body": "synthetic note"})
    assert r.status_code == 200, r.text
    assert _said(uid) == [("note", "Library note on: Synthetic study of placeholder imaging"),
                          ("saved", "Saved to library: Synthetic study of placeholder imaging")]
    days = {e["kind"]: e["occurred_at"] for e in timeline_mod.list(uid, cards=["library"])
            if e["ref_id"] == DOC}

    r = _patch(member, f"/api/library/items/{item['id']}", {"title": "Retitled synthetic study"})
    assert r.status_code == 200, r.text
    assert _said(uid) == [("note", "Library note on: Retitled synthetic study"),
                          ("saved", "Saved to library: Retitled synthetic study")]
    assert {e["kind"]: e["occurred_at"] for e in timeline_mod.list(uid, cards=["library"])
            if e["ref_id"] == DOC} == days, "each entry keeps the moment it was written"
    assert _said(uid, "pubmed:00000002") == [("saved", "Saved to library: Another synthetic paper")]

    # an edit that leaves the title alone changes nothing
    before = timeline_mod.list(uid, cards=["library"])
    assert _patch(member, f"/api/library/items/{item['id']}", {"tags": ["synthetic"]}).status_code == 200
    assert timeline_mod.list(uid, cards=["library"]) == before

    assert member.delete(f"/api/library/items/{item['id']}").status_code == 200
    assert _said(uid) == []
