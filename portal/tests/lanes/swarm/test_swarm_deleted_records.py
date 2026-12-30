"""A record that no longer exists is not offered to the swarm.

Observed 2026-11-09: a deleted visit's timeline entry ("Hospital radiology: …")
was still in the swarm's record picker and could be ticked; the run then got a
title with nothing behind it. The picker lists timeline events, and no lane took
its events off the timeline when it deleted the record they point at.

Each lane now removes them (balm.core.timeline.remove). These tests drive the
real lanes' delete routes beside the swarm lane and read the swarm's picker
(GET /api/swarm/records). Imaging, genomics, library and trials have the same
check in their own test files. Synthetic data only.
"""
from __future__ import annotations

import time

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from swarmhelpers import create_run  # noqa: E402

from balm.core import audit as audit_mod  # noqa: E402
from balm.lanes.careteam import LANE as CARETEAM  # noqa: E402
from balm.lanes.labs import LANE as LABS  # noqa: E402
from balm.lanes.meds import LANE as MEDS  # noqa: E402
from balm.lanes.records import LANE as RECORDS  # noqa: E402
from balm.lanes.swarm import LANE as SWARM  # noqa: E402
from balm.lanes.visit import LANE as VISIT  # noqa: E402
from balm.lanes.watch import LANE as WATCH  # noqa: E402
from balm.testing import make_harness  # noqa: E402

QUESTION = "What changed between my last two synthetic visits?"


@pytest.fixture
def estate():
    h = make_harness(lanes=[SWARM, VISIT, MEDS, RECORDS, WATCH, LABS, CARETEAM])
    yield h
    h.close()


def ok(r):
    assert r.status_code in (200, 201), r.text
    return r.json()["data"]


def picker(ac, card=None):
    """What the swarm's record picker offers: [(id, kind, title)] (one card, or all)."""
    events = ok(ac.get("/api/swarm/records"))["events"]
    return [(str(e["id"]), e["kind"], e["title"]) for e in events if card is None or e["card"] == card]


def audit_actions(ac):
    return [row["action"] for row in audit_mod.for_subject(ac.user["id"], limit=200)]


def new_visit(ac, **over):
    body = {"visit_date": "2026-06-15", "facility": "Hospital radiology", "provider": "Dr. Ada Fake",
            "reason": "synthetic knee MRI", "summary": "Fabricated summary."}
    body.update(over)
    return ok(ac.post("/api/visit/visits", json=body))["visit"]


# ------------------------------------------------------------------- visits
def test_a_deleted_visit_is_not_offered_and_cannot_be_run(estate):
    ac = estate.login()
    gone = new_visit(ac)
    kept = new_visit(ac, facility="Synthetic clinic", reason="annual check-up")
    ok(ac.post(f"/api/visit/visits/{gone['id']}/followups", json={"text": "book the scan", "due": "2026-07-01"}))
    ok(ac.upload(f"/api/visit/visits/{gone['id']}/attachments",
                 files=[("file", ("referral.txt", b"synthetic referral", "text/plain"))]))
    offered = picker(ac, "visit")
    assert sorted(t for _id, _k, t in offered) == [
        "Follow-up: book the scan", "Hospital radiology: synthetic knee MRI",
        "Synthetic clinic: annual check-up", "Visit attachment: referral.txt"]
    stale = [i for i, _k, t in offered if t == "Hospital radiology: synthetic knee MRI"][0]

    ok(ac.delete(f"/api/visit/visits/{gone['id']}"))
    assert [t for _id, _k, t in picker(ac, "visit")] == ["Synthetic clinic: annual check-up"], \
        "the visit, its follow-up and its attachment are no longer offered"
    r = create_run(ac, QUESTION, [stale])
    assert r.status_code == 400 and stale in r.json()["error"]["message"], "a stale tick cannot start a run"
    # the activity log keeps its history: created, attached, deleted are all still there
    actions = audit_actions(ac)
    for action in ("visit.create", "visit.followup_add", "visit.attach", "visit.delete"):
        assert action in actions, action
    assert ok(ac.get(f"/api/visit/visits/{kept['id']}"))["visit"]["id"] == kept["id"]


def test_a_deleted_follow_up_or_attachment_takes_only_its_own_entry(estate):
    ac = estate.login()
    v = new_visit(ac)
    keep = ok(ac.post(f"/api/visit/visits/{v['id']}/followups", json={"text": "call the clinic", "due": "2026-07-01"}))
    drop = ok(ac.post(f"/api/visit/visits/{v['id']}/followups", json={"text": "book the scan", "due": "2026-07-01"}))
    atts = ok(ac.upload(f"/api/visit/visits/{v['id']}/attachments",
                        files=[("file", ("referral.txt", b"synthetic referral", "text/plain")),
                               ("file", ("consent.txt", b"synthetic consent", "text/plain"))]))["attachments"]
    assert len(picker(ac, "visit")) == 5

    ok(ac.delete(f"/api/visit/followups/{drop['followup']['id']}"))
    titles = sorted(t for _id, _k, t in picker(ac, "visit"))
    assert "Follow-up: book the scan" not in titles and "Follow-up: call the clinic" in titles

    names = {a["id"]: a for a in ok(ac.get(f"/api/visit/visits/{v['id']}/attachments"))["attachments"]}
    referral = next(a for a in atts if names[a["id"]]["name"] == "referral.txt")
    ok(ac.delete(f"/api/visit/visits/{v['id']}/attachments/{referral['id']}"))
    assert sorted(t for _id, _k, t in picker(ac, "visit")) == [
        "Follow-up: call the clinic", "Hospital radiology: synthetic knee MRI", "Visit attachment: consent.txt"]
    assert keep["followup"]["id"] in [f["id"] for f in ok(ac.get(f"/api/visit/visits/{v['id']}/followups"))["followups"]]


# -------------------------------------------------------------- medications
def test_a_deleted_medication_is_not_offered(estate):
    ac = estate.login()
    med = {"name": "Zytoquixinamine", "dose": "10 mg", "route": "oral", "schedule": "1 tab mornings",
           "start_day": "2026-01-05"}
    gone = ok(ac.post("/api/meds/meds", json=med))["med"]
    kept = ok(ac.post("/api/meds/meds", json={**med, "name": "Fabricatol"}))["med"]
    assert len(picker(ac, "meds")) == 2
    ok(ac.delete(f"/api/meds/meds/{gone['id']}"))
    left = picker(ac, "meds")
    assert len(left) == 1 and "Fabricatol" in left[0][2] and kept["id"]
    assert "meds.delete" in audit_actions(ac) and "meds.add" in audit_actions(ac)


# ----------------------------------------------------- records and documents
def test_a_deleted_record_item_or_document_is_not_offered(estate):
    ac = estate.login()
    spec = {"kind": "problem", "code": "195967001", "code_system": "snomed", "display": "Asthma (synthetic)",
            "status": "active", "effective_dt": "2024-03-01", "source": "manual"}
    gone = ok(ac.post("/api/records/items", json=spec))["item"]
    ok(ac.post("/api/records/items", json={**spec, "display": "Eczema (synthetic)", "code": "43116000"}))
    # a status change adds a second entry for the same item: both go with it
    r = ac._c.patch(f"/api/records/items/{gone['id']}", json={"status": "inactive"}, headers=ac._headers())
    assert r.status_code == 200, r.text
    doc = ok(ac.upload("/api/records/documents",
                       files=[("file", ("discharge.pdf", b"%PDF-1.4 synthetic", "application/pdf"))]))
    doc_id = doc[0]["document"]["id"]
    # The stored file holds nothing a reviewer can read (Records reads it in the background and finds no
    # text in these bytes). It is never passed off as a record with content: while it can still be read it is
    # listed as not offered, with why; once that is settled it is offered with the note that it was not read.
    def where_is_the_document():
        got = ok(ac.get("/api/swarm/records"))
        listed = [e["reason"] for e in got["unread"] if e["title"] == "Document added: discharge.pdf"]
        noted = [e.get("note") for e in got["events"] if e["title"] == "Document added: discharge.pdf"]
        return listed, noted

    for _ in range(200):
        listed, noted = where_is_the_document()
        if listed != ["being_read"]:
            break
        time.sleep(0.05)
    assert (listed, noted) in ((["not_read"], []), ([], ["no_text"]), ([], ["could_not_read"])), (listed, noted)
    conditions = [t for _id, _k, t in picker(ac, "records") if t.startswith("Condition")]
    assert len(conditions) == 3

    ok(ac.delete(f"/api/records/items/{gone['id']}"))
    assert sorted(t for _id, _k, t in picker(ac, "records") if t.startswith("Condition")) == [
        "Condition added: Eczema (synthetic)"]
    assert where_is_the_document() == (listed, noted)
    ok(ac.delete(f"/api/records/documents/{doc_id}"))
    assert [t for _id, _k, t in picker(ac, "records")] == ["Condition added: Eczema (synthetic)"]
    assert where_is_the_document() == ([], []), "a deleted document is not listed at all"
    actions = audit_actions(ac)
    for action in ("records.item_add", "records.item_delete", "records.document_add", "records.document_delete"):
        assert action in actions, action


# -------------------------------------------------------------- lab reports
def test_a_deleted_lab_report_takes_its_confirmed_values_with_it(estate):
    ac = estate.login()

    def manual(value):
        return ok(ac.post("/api/labs/manual", json={
            "collected_at": "2026-03-14", "panel": "Metabolic Panel",
            "rows": [{"name": "Glucose", "value": value, "unit": "mg/dL", "range": "70-99"},
                     {"name": "Zzrombulin", "value": "42", "unit": "mg/dL"}]}))["report_id"]
    gone, kept = manual("102"), manual("95")
    fact = next(f for f in ok(ac.get(f"/api/labs/reports/{gone}"))["facts"] if f["needs_confirm"])
    ok(ac.post(f"/api/labs/facts/{fact['fact_id']}/confirm", json={"action": "confirm"}))
    kinds = sorted(k for _id, k, _t in picker(ac, "labs"))
    assert kinds == ["manual_entry", "manual_entry", "value_confirmed"]

    ok(ac.delete(f"/api/labs/reports/{gone}"))
    assert [k for _id, k, _t in picker(ac, "labs")] == ["manual_entry"], \
        "the report's entry and the value confirmed from it are gone; the other report stays"
    assert ok(ac.get(f"/api/labs/reports/{kept}"))["facts"]
    assert "labs.report_delete" in audit_actions(ac)


# -------------------------------------------------------------- watch items
def test_a_deleted_watch_item_or_done_entry_is_not_offered(estate):
    ac = estate.login()
    item = {"title": "Synthetic quarterly lab panel", "category": "lab", "cadence_n": 3, "cadence_unit": "m",
            "anchor_date": "2026-08-10", "artifact_ref": None, "note": ""}
    gone = ok(ac.post("/api/watch/items", json=item))["item"]
    kept = ok(ac.post("/api/watch/items", json={**item, "title": "Synthetic eye check"}))["item"]
    ok(ac.post(f"/api/watch/items/{gone['id']}/done", json={"done_date": "2026-08-11"}))
    first = ok(ac.post(f"/api/watch/items/{kept['id']}/done", json={"done_date": "2026-08-12"}))["event"]
    ok(ac.post(f"/api/watch/items/{kept['id']}/done", json={"done_date": "2026-09-12"}))
    assert len(picker(ac, "watch")) == 3

    ok(ac.delete(f"/api/watch/items/{gone['id']}"))
    assert len(picker(ac, "watch")) == 2 and all("eye check" in t for _id, _k, t in picker(ac, "watch"))
    # undoing one done entry takes that day's entry only
    ok(ac.delete(f"/api/watch/items/{kept['id']}/events/{first['id']}"))
    events = ok(ac.get("/api/swarm/records"))["events"]
    assert [e["occurred_at"] for e in events if e["card"] == "watch"] == ["2026-09-12"]


# ---------------------------------------------------------------- care team
def test_a_deleted_care_team_person_is_not_offered(estate):
    ac = estate.login()
    body = {"name": "Dr. Ada Fake", "role": "physician", "org": "Alpha Clinic", "notes": "desk phone only"}
    gone = ok(ac.post("/api/careteam/people", json=body))["person"]
    ok(ac.post("/api/careteam/people", json={**body, "name": "Nurse Bo Fake"}))
    assert len(picker(ac, "careteam")) == 2
    ok(ac.delete(f"/api/careteam/people/{gone['id']}"))
    left = picker(ac, "careteam")
    assert len(left) == 1 and "Nurse Bo Fake" in left[0][2]
    assert "careteam.person_delete" in audit_actions(ac)


# ------------------------------------------------ the whole picker at once
def test_deleting_everything_leaves_the_picker_empty_and_the_audit_log_whole(estate):
    ac = estate.login()
    v = new_visit(ac)
    med = ok(ac.post("/api/meds/meds", json={"name": "Zytoquixinamine", "dose": "10 mg", "route": "oral",
                                             "schedule": "1 tab mornings", "start_day": "2026-01-05"}))["med"]
    assert len(picker(ac)) == 2
    before = len(audit_mod.for_subject(ac.user["id"], limit=200))
    ok(ac.delete(f"/api/visit/visits/{v['id']}"))
    ok(ac.delete(f"/api/meds/meds/{med['id']}"))
    assert picker(ac) == []
    after = audit_mod.for_subject(ac.user["id"], limit=200)
    assert len(after) == before + 2, "two delete entries were added and none was taken away"
