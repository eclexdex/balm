"""An edited Records item, and a document the person renames, take their
timeline entries with them."""
from __future__ import annotations

from balm.core import timeline as timeline_mod

SPEC = {"kind": "problem", "code": "195967001", "code_system": "snomed",
        "display": "Asthma (synthetic)", "status": "active", "effective_dt": "2024-03-01",
        "value": {"severity": "mild"}, "source": "manual"}


def _patch(u, path, json):
    return u._c.patch(path, json=json, headers=u._headers())


def _said(uid, ref_id):
    mine = [e for e in timeline_mod.list(uid, cards=["records"]) if e["ref_id"] == ref_id]
    return sorted((e["kind"], e["title"], e["occurred_at"]) for e in mine)


def _item(member, **over):
    r = member.post("/api/records/items", json={**SPEC, **over})
    assert r.status_code == 200, r.text
    return r.json()["data"]["item"]


def test_an_edited_item_takes_its_timeline_entries_with_it(harness, member):
    uid = member.user["id"]
    item = _item(member)
    bystander = _item(member, display="Hay fever (synthetic)", code="", code_system="none")
    url = f"/api/records/items/{item['id']}"
    assert _said(uid, item["id"]) == [("problem", "Condition added: Asthma (synthetic)", "2024-03-01")]

    # renamed and re-dated
    r = _patch(member, url, {"display": "Allergic asthma (synthetic)", "effective_dt": "2023-11-20"})
    assert r.status_code == 200, r.text
    assert _said(uid, item["id"]) == [
        ("problem", "Condition added: Allergic asthma (synthetic)", "2023-11-20")]
    assert _said(uid, bystander["id"]) == [
        ("problem", "Condition added: Hay fever (synthetic)", "2024-03-01")]

    # an edit of something the entry does not say changes nothing
    before = timeline_mod.list(uid, cards=["records"])
    assert _patch(member, url, {"value": {"severity": "moderate"}}).status_code == 200
    assert timeline_mod.list(uid, cards=["records"]) == before

    # a status change is its own entry, on the item's day; both move with the day
    assert _patch(member, url, {"status": "resolved"}).status_code == 200
    assert _said(uid, item["id"]) == [
        ("problem", "Condition added: Allergic asthma (synthetic)", "2023-11-20"),
        ("status", "Condition status: active → resolved", "2023-11-20")]
    assert _patch(member, url, {"effective_dt": "2023-12-01", "display": "Asthma, renamed"}).status_code == 200
    assert _said(uid, item["id"]) == [
        ("problem", "Condition added: Asthma, renamed", "2023-12-01"),
        ("status", "Condition status: active → resolved", "2023-12-01")]

    assert member.delete(url).status_code == 200
    assert _said(uid, item["id"]) == []


def test_an_item_with_no_day_keeps_the_days_things_happened(harness, member):
    uid = member.user["id"]
    item = _item(member, effective_dt=None)
    url = f"/api/records/items/{item['id']}"
    [(kind, title, added_at)] = _said(uid, item["id"])
    assert (kind, title) == ("problem", "Condition added: Asthma (synthetic)") and added_at[:4] >= "2026"
    assert _patch(member, url, {"status": "resolved"}).status_code == 200
    changed_at = [e for e in _said(uid, item["id"]) if e[0] == "status"][0][2]

    # it gets a day: "added" moves there; the status entry stays on the day it changed
    assert _patch(member, url, {"effective_dt": "2024-05-05"}).status_code == 200
    assert _said(uid, item["id"]) == [
        ("problem", "Condition added: Asthma (synthetic)", "2024-05-05"),
        ("status", "Condition status: active → resolved", changed_at)]

    # the day is taken away again: "added" goes back to the day it was added
    r = _patch(member, url, {"effective_dt": None})
    assert r.status_code == 200, r.text
    created = r.json()["data"]["item"]["provenance"]["received_at"]
    assert _said(uid, item["id"]) == [
        ("problem", "Condition added: Asthma (synthetic)", created),
        ("status", "Condition status: active → resolved", changed_at)]


def test_a_document_the_person_renames_takes_its_entry_with_it(harness, member):
    uid = member.user["id"]
    r = member.upload("/api/records/documents",
                      [("file", ("clinic.pdf", b"%PDF-1.4 synthetic clinic letter", "application/pdf"))])
    assert r.status_code == 200, r.text
    doc = r.json()["data"][0]["document"]
    url = f"/api/records/documents/{doc['id']}"
    [(kind, title, when)] = _said(uid, doc["id"])
    assert (kind, title) == ("document", "Document added: clinic.pdf")

    r = _patch(member, url, {"label": "Letter from the synthetic clinic"})
    assert r.status_code == 200, r.text
    assert _said(uid, doc["id"]) == [
        ("document", "Document added: Letter from the synthetic clinic", when)], "same moment, new name"

    # the same name again: nothing is rewritten
    before = timeline_mod.list(uid, cards=["records"])
    assert _patch(member, url, {"label": "Letter from the synthetic clinic"}).status_code == 200
    assert timeline_mod.list(uid, cards=["records"]) == before

    # their name taken away: the file's name again
    assert _patch(member, url, {"label": ""}).status_code == 200
    assert _said(uid, doc["id"]) == [("document", "Document added: clinic.pdf", when)]

    assert member.delete(url).status_code == 200
    assert _said(uid, doc["id"]) == []
