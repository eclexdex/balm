"""Advocacy fixes from the 24 Nov 2026 bug hunt (ERRATA E41), through the real
routes where the case is a route. Synthetic people, places and dates only."""
from __future__ import annotations

import json
import runpy
from pathlib import Path
from types import SimpleNamespace

import pytest

from balm.core import crypto, db
from balm.lanes.advocacy import engine, gaps, letters

from conftest import add_visit, data, gap_of, new_request, overview

SENDER = {"full_name": "Sam Q. Example", "date_of_birth": "1970-01-02",
          "address": "9 Test Lane\nExampletown, ST 00000", "phone": "555-0100",
          "email": "sam@example.test", "record_number": ""}


def rows(ac) -> int:
    return db.get_db().execute("SELECT COUNT(*) FROM advocacy_items WHERE user_id=?",
                               (ac.user["id"],)).fetchone()[0]


def tracked_export(harness, ac) -> list:
    from balm.lanes.advocacy.routes import account_export
    uid = ac.user["id"]
    rc = SimpleNamespace(user=SimpleNamespace(id=uid), db=db.get_db(),
                         ukey=crypto.keyring.for_user(uid), app=harness.app)
    return json.loads(account_export(rc)["tracked-records.json"])


def flat(text: str) -> str:
    return " ".join(text.split())


def letter(ac, rid, kind, **body):
    return data(ac.post(f"/api/advocacy/requests/{rid}/letters",
                        json={"kind": kind, "sender": SENDER, **body}))["letter"]["text"]


def sent_request(ac, *, days_ago=0, **visit):
    """A visit, a request for its note, marked as sent `days_ago` days ago."""
    add_visit(ac, **visit)
    today = overview(ac)["today"]
    req = new_request(ac, [gap_of(overview(ac), "visit_note")["key"]])
    req = data(ac.post(f"/api/advocacy/requests/{req['id']}/sent",
                       json={"sent_on": engine.add_days(today, -days_ago), "sent_how": "mail"}))["request"]
    return req, today


def received_then_request_deleted(ac):
    """A visit-note gap asked for, marked received, then its request deleted."""
    v = add_visit(ac)
    g = gap_of(overview(ac), "visit_note")
    req = new_request(ac, [g["key"]])
    today = overview(ac)["today"]
    data(ac.post(f"/api/advocacy/requests/{req['id']}/sent", json={"sent_on": today, "sent_how": "mail"}))
    item = req["items"][0]
    data(ac.post(f"/api/advocacy/requests/{req['id']}/items/{item['id']}/received", json={}))
    data(ac.delete(f"/api/advocacy/requests/{req['id']}"))
    return v, g, item


# ----------------------------------------- dismissed-gap-hidden-undeletable
def test_a_record_marked_as_already_held_stays_listed_and_removable_after_its_visit_goes(harness, member):
    v = add_visit(member)
    g = gap_of(overview(member), "visit_note")
    item = data(member.post("/api/advocacy/gaps/dismiss", json={"key": g["key"]}))["gap"]
    [held] = overview(member)["dismissed"]
    assert held["gone"] is False, "BALM still finds it missing: it can be put back"
    data(member.delete(f"/api/visit/visits/{v['id']}"))
    ov = overview(member)
    assert ov["gaps"] == [] and ov["received"] == []
    [held] = ov["dismissed"]
    assert (held["key"], held["item_id"], held["gone"]) == (g["key"], item["id"], True)
    assert held["holder"] == "Example Valley Clinic" and held["date"] == "2026-03-03"
    # the page's Remove control: the row goes, from the page and from the export
    assert data(member.delete(f"/api/advocacy/gaps/{item['id']}")) == {"deleted": item["id"]}
    assert overview(member)["dismissed"] == [] and rows(member) == 0
    assert tracked_export(harness, member) == []
    lines = [e["text"] for e in data(member.get("/api/advocacy/history"))["entries"]]
    assert lines[0] == "Removed from the list: Visit note and after-visit summary"


def test_a_card_that_cannot_be_read_never_makes_a_held_record_look_gone(member, monkeypatch):
    add_visit(member)
    g = gap_of(overview(member), "visit_note")
    data(member.post("/api/advocacy/gaps/dismiss", json={"key": g["key"]}))
    from balm.lanes.advocacy import sources

    def boom(rc):
        raise RuntimeError("synthetic failure in the visits card")
    monkeypatch.setitem(sources._READERS, "visit", boom)
    ov = overview(member)
    assert ov["sources"]["visit"] == "unavailable"
    [held] = ov["dismissed"]
    assert held["key"] == g["key"] and held["gone"] is False, "unknown is not gone"


def test_merge_gaps_lists_a_held_record_whose_finding_is_gone():
    found = {"key": gaps.gap_key("visit_note", "v1"), "kind": "visit_note", "origin": "auto",
             "what": "Visit note", "line": "", "holder": "Example Clinic", "holder_key": "example clinic",
             "date": "2026-03-01", "why": "", "source": {"card": "visit", "id": "v1"}}
    held = {**found, "id": "i1", "state": "dismissed", "request_id": None, "received": False,
            "received_on": "", "note": "", "link": None}
    merged = engine.merge_gaps([], [held], {}, complete=True)
    assert [(x["key"], x["status"], x["gone"]) for x in merged["dismissed"]] == [(found["key"], "dismissed", True)]
    merged = engine.merge_gaps([], [held], {})
    assert [x["gone"] for x in merged["dismissed"]] == [False], "gone is said only after a full read"
    merged = engine.merge_gaps([found], [held], {}, complete=True)
    assert [x["gone"] for x in merged["dismissed"]] == [False]
    # an automatic gap on no request with nothing done about it is still not listed
    assert engine.merge_gaps([], [{**held, "state": "open"}], {}, complete=True) == {
        "gaps": [], "dismissed": [], "received": []}


# ------------------------------------- received-record-stuck-after-request-delete
def test_a_received_record_whose_request_was_deleted_can_be_put_back_and_asked_for_again(member):
    _v, g, item = received_then_request_deleted(member)
    [got] = overview(member)["received"]
    assert (got["item_id"], got["request_id"], got["gone"]) == (item["id"], None, False)
    # "I already have this" on a received record changed nothing; it is refused now
    r = member.post("/api/advocacy/gaps/dismiss", json={"key": g["key"]})
    assert r.status_code == 400 and "received" in r.json()["error"]["message"]
    # "Put back on the list": the received mark comes off, it is missing again
    back = data(member.post("/api/advocacy/gaps/restore", json={"key": g["key"]}))["gap"]
    assert back["received"] is False
    ov = overview(member)
    assert ov["received"] == [] and gap_of(ov, "visit_note")["status"] == "missing"
    again = new_request(member, [g["key"]])
    assert again["n_items"] == 1
    lines = [e["text"] for e in data(member.get("/api/advocacy/history"))["entries"]]
    assert "Back on the list: Visit note and after-visit summary" in lines


def test_a_received_record_whose_request_and_visit_were_deleted_can_be_removed(harness, member):
    v, _g, item = received_then_request_deleted(member)
    data(member.delete(f"/api/visit/visits/{v['id']}"))
    [got] = overview(member)["received"]
    assert got["item_id"] == item["id"] and got["gone"] is True
    assert data(member.delete(f"/api/advocacy/gaps/{item['id']}")) == {"deleted": item["id"]}
    assert overview(member)["received"] == [] and rows(member) == 0
    assert tracked_export(harness, member) == []


def test_a_record_still_on_a_request_is_changed_on_its_request_only(member):
    req, _today = sent_request(member)
    item = req["items"][0]
    r = member.delete(f"/api/advocacy/gaps/{item['id']}")
    assert r.status_code == 400 and "part of a request" in r.json()["error"]["message"]
    data(member.post(f"/api/advocacy/requests/{req['id']}/items/{item['id']}/received", json={}))
    key = overview(member)["received"][0]["key"]
    r = member.post("/api/advocacy/gaps/restore", json={"key": key})
    assert r.status_code == 400 and "part of a request" in r.json()["error"]["message"]
    assert overview(member)["received"][0]["request_id"] == req["id"]


def test_a_hand_added_record_received_and_then_unrequested_goes_back_on_the_list(member):
    mine = data(member.post("/api/advocacy/gaps", json={"what": "Synthetic discharge summary",
                                                        "holder": "Example General Hospital"}))["gap"]
    req = data(member.post("/api/advocacy/requests", json={
        "kind": "access", "holder": {"name": "Example General Hospital"}, "item_ids": [mine["id"]]}))["request"]
    today = overview(member)["today"]
    data(member.post(f"/api/advocacy/requests/{req['id']}/sent", json={"sent_on": today}))
    data(member.post(f"/api/advocacy/requests/{req['id']}/items/{mine['id']}/received", json={
        "link": {"card": "records", "id": "doc-0001", "label": "Discharge scan"}}))
    data(member.delete(f"/api/advocacy/requests/{req['id']}"))
    [got] = overview(member)["received"]
    assert (got["item_id"], got["origin"], got["gone"]) == (mine["id"], "manual", False)
    data(member.post("/api/advocacy/gaps/restore", json={"key": mine["key"]}))
    ov = overview(member)
    [again] = [g for g in ov["gaps"] if g["item_id"] == mine["id"]]
    assert (again["status"], again["received_on"], again["link"]) == ("missing", "", None)
    assert ov["received"] == []


# ------------------------------- second-request-after-refusal-denies-the-denial
def test_a_second_request_after_a_refusal_cites_the_refusal_and_never_denies_it(member):
    req, today = sent_request(member, days_ago=45)
    refused_on = engine.add_days(today, -5)
    data(member.post(f"/api/advocacy/requests/{req['id']}/status", json={
        "status": "refused", "on": refused_on, "note": "Written refusal received"}))
    t = flat(letter(member, req["id"], "second"))
    assert f"You refused it on {gaps.long_date(refused_on)}." in t
    assert "have not received" not in t and "written notice that you need more time" not in t
    assert ("If you still deny any part of my request, please send me everything else I asked for, "
            "and tell me in writing the reason for the denial, whether I can have the denial "
            "reviewed, and how to file a complaint (45 CFR 164.524(d)).") in t
    assert "I am still asking for:" in t and "Please answer within 10 days" in t
    assert "By my count that time" not in t

    am = data(member.post("/api/advocacy/requests", json={
        "kind": "amendment", "holder": {"name": "Example Valley Clinic"},
        "amendment": {"record": "Problem list", "proposed": "No known drug allergies"}}))["request"]
    data(member.post(f"/api/advocacy/requests/{am['id']}/sent", json={"sent_on": engine.add_days(today, -70)}))
    data(member.post(f"/api/advocacy/requests/{am['id']}/status", json={"status": "refused", "on": refused_on}))
    t = flat(letter(member, am["id"], "second"))
    assert f"You denied it on {gaps.long_date(refused_on)}." in t
    assert "have not received" not in t
    assert ("If you still deny any part of my request, please tell me in writing the reason, how I "
            "can file a statement of disagreement, and how I can file a complaint (45 CFR 164.526(d)(1)).") in t
    assert "I am still asking you to make the amendment described in my first request" in t


def test_no_second_request_is_written_for_a_request_that_was_answered(member):
    req, _today = sent_request(member, days_ago=45)
    data(member.post(f"/api/advocacy/requests/{req['id']}/status", json={"status": "received"}))
    r = member.post(f"/api/advocacy/requests/{req['id']}/letters", json={"kind": "second"})
    assert r.status_code == 400 and "answered" in r.json()["error"]["message"]


def test_the_second_request_letter_for_a_refusal_without_a_date():
    ctx = {"today": "2026-05-01", "sender": dict(SENDER), "lines": ["The visit note."],
           "holder": {"name": "Example Valley Clinic", "address": ""}, "delivery": "email",
           "amendment": {}, "disagree": "",
           "request": {"kind": "access", "status": "refused", "sent_on": "2026-03-10",
                       "sent_how": "mail", "extended": True, "due_on": "2026-05-09",
                       "closed_on": "", "second_on": "", "extension_noted_on": ""}}
    t = flat(letters.build("second", ctx)["text"])
    assert "You refused it." in t and "You told me you needed more time" not in t


# ------------------------------------------------------- patch-non-list-ids-500
def test_a_patch_with_record_ids_that_are_not_a_list_is_refused(member):
    mine = data(member.post("/api/advocacy/gaps", json={"what": "Synthetic discharge summary"}))["gap"]
    req = data(member.post("/api/advocacy/requests", json={
        "kind": "access", "holder": {"name": "Example General Hospital"}, "item_ids": [mine["id"]]}))["request"]
    for body in ({"remove_item_ids": 5}, {"item_ids": 7}, {"item_ids": True}, {"remove_item_ids": "x"}):
        r = member._c.patch(f"/api/advocacy/requests/{req['id']}", json=body, headers=member._headers())
        assert r.status_code == 400 and "must be a list" in r.json()["error"]["message"], (body, r.text)
    assert data(member.get(f"/api/advocacy/requests/{req['id']}"))["request"]["n_items"] == 1


# ------------------------------------------------------- tracking-dates-unbounded
def test_the_days_of_a_request_are_checked_against_today_and_the_day_it_was_sent(member):
    add_visit(member)
    today = overview(member)["today"]
    req = new_request(member, [gap_of(overview(member), "visit_note")["key"]])
    rid = req["id"]
    sent_on = engine.add_days(today, -10)
    nxt = engine.add_days(today, 365)
    for got in (nxt, "9999-12-20"):
        r = member.post(f"/api/advocacy/requests/{rid}/sent",
                        json={"sent_on": sent_on, "sent_how": "mail", "delivered_on": got})
        assert r.status_code == 400 and "future" in r.json()["error"]["message"], (got, r.text)
    req = data(member.post(f"/api/advocacy/requests/{rid}/sent", json={
        "sent_on": sent_on, "sent_how": "mail", "delivered_on": engine.add_days(today, 1)}))["request"]
    assert req["due_on"] == engine.add_days(today, 31), "tomorrow still counts (a day of time zones)"
    item = req["items"][0]["id"]
    for on, word in ((engine.add_days(sent_on, -1), "before"), ("2001-01-01", "before"),
                     (engine.add_days(today, 2), "future")):
        r = member.post(f"/api/advocacy/requests/{rid}/items/{item}/received", json={"received_on": on})
        assert r.status_code == 400 and word in r.json()["error"]["message"], (on, r.text)
        r = member.post(f"/api/advocacy/requests/{rid}/status", json={"status": "refused", "on": on})
        assert r.status_code == 400 and word in r.json()["error"]["message"], (on, r.text)
        r = member.post(f"/api/advocacy/requests/{rid}/extension", json={"noted_on": on})
        assert r.status_code == 400 and word in r.json()["error"]["message"], (on, r.text)
    got = data(member.get(f"/api/advocacy/requests/{rid}"))["request"]
    assert (got["status"], got["extended"], got["items"][0]["received"]) == ("requested", False, False)
    # the day it was sent itself is fine for all of them
    done = data(member.post(f"/api/advocacy/requests/{rid}/items/{item}/received",
                            json={"received_on": sent_on}))["request"]
    assert done["status"] == "received" and done["closed_on"] == sent_on


def test_a_date_past_the_end_of_the_calendar_is_a_bad_date_not_a_crash():
    with pytest.raises(engine.BadParam):
        engine.add_days("9999-12-20", 30)
    with pytest.raises(engine.BadParam):
        engine.due_date("access", "9999-12-20")
    assert engine.add_days("2026-03-10", 30) == "2026-04-09"


# --------------------------------------------------- premature-complaint-alleges-breach
def test_a_complaint_written_before_the_time_limit_alleges_no_breach(member):
    req, today = sent_request(member)
    assert req["days_left"] == 30 and not req["overdue"]
    text = letter(member, req["id"], "complaint")
    t = flat(text)
    assert "has not followed" not in t
    assert ("I am filing this complaint under 45 CFR 160.306 about my request to Example Valley "
            "Clinic under the HIPAA Privacy Rule's right of access, 45 CFR 164.524.") in t
    due = gaps.long_date(engine.add_days(today, 30))
    assert f"By my count the time limit for an answer ends on {due}, so it has not passed yet." in t
    assert "requires a covered entity to act on a request for access no later than 30 days" not in t
    assert letters.ASK["grounds"] in letters.open_prompts(text), "the person must say what they did wrong"


def test_a_complaint_follows_the_time_limit_for_a_correction_and_after_it_has_passed():
    base = {"today": "2026-04-20", "sender": dict(SENDER), "lines": ["The visit note."],
            "holder": {"name": "Example Valley Clinic", "address": ""}, "delivery": "email",
            "amendment": {}, "disagree": ""}
    req = {"kind": "amendment", "status": "requested", "sent_on": "2026-03-10", "sent_how": "mail",
           "extended": False, "due_on": "2026-05-09", "closed_on": "", "second_on": "",
           "extension_noted_on": ""}
    early = flat(letters.build("complaint", {**base, "request": req})["text"])
    assert "has not followed" not in early and "about my request to Example Valley Clinic to amend" in early
    assert "ends on May 9, 2026, so it has not passed yet" in early
    on_the_day = flat(letters.build("complaint", {**base, "today": "2026-05-09", "request": req})["text"])
    assert "has not followed" not in on_the_day, "the due day itself is still in time"
    late = flat(letters.build("complaint", {**base, "today": "2026-05-10", "request": req})["text"])
    assert "I believe Example Valley Clinic has not followed" in late and letters.ASK["grounds"] not in late
    assert "no later than 60 days after it receives the request" in late
    ext = {**req, "kind": "access", "extended": True, "due_on": "2026-05-09", "extension_noted_on": "2026-04-02"}
    running = flat(letters.build("complaint", {**base, "request": ext})["text"])
    assert "has not followed" not in running, "a counted extension that still runs is in time"


# ----------------------------------------------------- disagreement-without-denial
def test_a_statement_of_disagreement_needs_a_denial(member):
    today = overview(member)["today"]
    am = data(member.post("/api/advocacy/requests", json={
        "kind": "amendment", "holder": {"name": "Example Valley Clinic"},
        "amendment": {"record": "Problem list", "proposed": "No known drug allergies"}}))["request"]
    data(member.post(f"/api/advocacy/requests/{am['id']}/sent", json={"sent_on": today}))
    r = member.post(f"/api/advocacy/requests/{am['id']}/letters", json={"kind": "disagreement", "disagree": "x"})
    assert r.status_code == 400 and "denied" in r.json()["error"]["message"]
    data(member.post(f"/api/advocacy/requests/{am['id']}/status", json={"status": "received"}))
    r = member.post(f"/api/advocacy/requests/{am['id']}/letters", json={"kind": "disagreement"})
    assert r.status_code == 400, "an accepted correction is not a denial"
    data(member.post(f"/api/advocacy/requests/{am['id']}/status", json={"status": "refused"}))
    t = flat(letter(member, am["id"], "disagreement", disagree="The entry belongs to another patient."))
    assert f"Your decision: you denied it on {gaps.long_date(today)}." in t


# -------------------------------------------------- unreadable-card-false-missing-claims
def test_a_card_that_cannot_be_read_is_not_taken_as_proof_that_something_is_missing(harness, member, monkeypatch):
    uid = member.user["id"]
    key = crypto.keyring.for_user(uid)
    from balm.lanes.imaging.engine import store as imaging
    synthetic = runpy.run_path(str(Path(__file__).parents[1] / "imaging/imaging_synthetic.py"))
    indexed = imaging.index_file(uid, key, harness.app.state.blobs,
                                 synthetic["make_ct"](slices=1, study_date="20260301")[0], "synthetic.dcm")
    assert indexed["status"] == "ok"
    imaging.save_concordance(uid, key, indexed["study_id"], {"agreements": []}, "synthetic")
    add_visit(member, visit_date="2026-03-01", summary="CT scan of the chest today.")
    assert [g["kind"] for g in overview(member)["gaps"]] == ["visit_note"]
    from balm.lanes.advocacy import sources

    def boom(rc):
        raise RuntimeError("synthetic failure in the imaging card")
    monkeypatch.setitem(sources._READERS, "imaging", boom)
    ov = overview(member)
    assert ov["sources"]["imaging"] == "unavailable"
    assert [g["kind"] for g in ov["gaps"]] == ["visit_note"], "no claim that Imaging holds nothing"


SNAP_VISIT = {"id": "v1", "visit_date": "2026-03-01", "facility": "Example Valley Clinic",
              "provider": "Dr. Sample Rivera", "provider_contact_id": "p1", "reason": "",
              "summary": "Blood drawn. CT scan of the chest. Biopsy of the left arm.",
              "n_attachments": 0, "followups": []}


CT = "CT scan: the pictures and the report"
BIOPSY = "Biopsy: the pathology report"
MRI_REPORT = "Radiologist's report: MRI (chest)"
LABS = "Lab results from this visit"


def found_whats(snapshot):
    return {g["what"] for g in gaps.find_gaps(snapshot, "2026-04-01")}


def test_each_rule_that_reads_an_empty_card_as_evidence_skips_an_unreadable_one():
    # a visit naming a blood draw, a CT and a biopsy; an MRI with no report the same
    # day; a medicine from a prescriber never seen. Everything read: every claim.
    snap = {"visits": [SNAP_VISIT],
            "studies": [{"id": "s1", "study_date": "2026-03-01", "desc": "", "modalities": ["MR"],
                         "body_part": "chest", "has_report": False}],
            "lab_reports": [], "documents": [], "items": [],
            "meds": [{"id": "m1", "name": "Examplitol", "prescriber_id": "p2", "start_day": ""}],
            "people": [{"id": "p1", "name": "Dr. Sample Rivera", "role": "physician", "org": ""},
                       {"id": "p2", "name": "Dr. Bo Sample", "role": "specialist", "org": ""}]}
    every = found_whats(snap)
    prescriber = "Visit notes from Dr. Bo Sample"
    assert {CT, BIOPSY, MRI_REPORT, LABS, prescriber, "Visit note and after-visit summary"} <= every
    assert found_whats({**snap, "unreadable": []}) == every

    assert found_whats({**snap, "unreadable": ["labs"]}) == every - {LABS}, "results could be in Labs"
    # a pathology report, or a report linked to the MRI, could be in Records
    assert found_whats({**snap, "unreadable": ["records"]}) == every - {BIOPSY, MRI_REPORT}
    # an unreadable Imaging card reads as no studies: no claim that a CT is not there
    assert found_whats({**snap, "studies": [], "unreadable": ["imaging"]}) == every - {CT, MRI_REPORT}
    # a visit with the prescriber could be on file
    assert prescriber not in found_whats({**snap, "visits": [], "unreadable": ["visit"]})
    assert prescriber in found_whats({**snap, "visits": []}), "an empty, readable Visits card still counts"


# ---------------------------------------------------------- extension-note-never-shown
def test_what_they_said_about_more_time_is_in_the_request_history(member):
    req, today = sent_request(member, days_ago=20)
    got = data(member.post(f"/api/advocacy/requests/{req['id']}/extension", json={
        "noted_on": today, "note": "Synthetic reason: records are stored off site"}))["request"]
    line = next(e["text"] for e in got["history"] if e["kind"] == "extension")
    assert line.startswith("Extension counted (their notice: ")
    assert line.endswith("Synthetic reason: records are stored off site")
    got = data(member.post(f"/api/advocacy/requests/{req['id']}/extension", json={"extended": False}))["request"]
    assert got["history"][0]["text"].startswith("Extension removed. Answer now due by ")


# ------------------------------------------- review of 3 December 2026 (E41)
# complaint-for-an-answered-request
def _alleges_nothing(text, *, days):
    t = flat(text)
    assert "have not received" not in t and "written denial" not in t, "an answer came"
    assert "has not followed" not in t
    assert f"no later than {days} days" not in t and "has not passed yet" not in t
    assert "I ask the Office for Civil Rights to review this." in t
    assert letters.ASK["grounds"] in letters.open_prompts(text), "the person says what they did wrong"
    return t


@pytest.mark.parametrize("days_ago", [10, 45])   # answered in time, and after the time limit
def test_a_complaint_for_records_that_arrived_says_so_and_alleges_nothing(member, days_ago):
    req, today = sent_request(member, days_ago=days_ago)
    got = data(member.post(f"/api/advocacy/requests/{req['id']}/status",
                           json={"status": "received", "on": today}))["request"]
    assert (got["status"], got["n_received"], got["n_items"]) == ("received", 1, 1)
    t = _alleges_nothing(letter(member, req["id"], "complaint"), days=30)
    assert f"By {gaps.long_date(today)} I had received the records I asked for." in t
    assert ("I am filing this complaint under 45 CFR 160.306 about my request to Example Valley "
            "Clinic under the HIPAA Privacy Rule's right of access, 45 CFR 164.524.") in t
    assert "give me the records I asked for" not in t, "they came"


def test_a_complaint_for_a_correction_that_was_accepted_says_so_and_alleges_nothing(member):
    today = overview(member)["today"]
    am = data(member.post("/api/advocacy/requests", json={
        "kind": "amendment", "holder": {"name": "Example Valley Clinic"},
        "amendment": {"record": "Problem list", "proposed": "No known drug allergies"}}))["request"]
    accepted_on = engine.add_days(today, -55)
    data(member.post(f"/api/advocacy/requests/{am['id']}/sent", json={"sent_on": engine.add_days(today, -70)}))
    data(member.post(f"/api/advocacy/requests/{am['id']}/status",
                     json={"status": "received", "on": accepted_on}))
    t = _alleges_nothing(letter(member, am["id"], "complaint"), days=60)
    assert f"Example Valley Clinic accepted my request on {gaps.long_date(accepted_on)}." in t
    assert ("I am filing this complaint under 45 CFR 160.306 about my request to Example Valley "
            "Clinic to amend my health record under the HIPAA Privacy Rule, 45 CFR 164.526.") in t
    assert "act on my request to amend my record" not in t, "they did"


def test_the_complaint_letter_for_an_answered_request_without_a_date():
    base = {"today": "2026-05-20", "sender": dict(SENDER), "lines": ["The visit note."],
            "holder": {"name": "Example Valley Clinic", "address": ""}, "delivery": "email",
            "amendment": {}, "disagree": ""}
    req = {"kind": "access", "status": "received", "sent_on": "2026-03-10", "sent_how": "mail",
           "extended": True, "due_on": "2026-05-09", "closed_on": "", "second_on": "2026-04-15",
           "extension_noted_on": "2026-04-02"}
    t = _alleges_nothing(letters.build("complaint", {**base, "request": req})["text"], days=30)
    assert "I have received the records I asked for." in t
    # what else happened is still told as it was
    assert "Example Valley Clinic told me it needed more time on April 2, 2026." in t
    assert "On April 15, 2026 I sent a second written request." in t
    t = _alleges_nothing(letters.build(
        "complaint", {**base, "request": {**req, "kind": "amendment"}})["text"], days=60)
    assert "Example Valley Clinic accepted my request." in t
    # a refusal and a late answer still read as before
    refused = flat(letters.build("complaint", {**base, "request": {**req, "status": "refused"}})["text"])
    assert "Example Valley Clinic refused my request." in refused
    assert "I believe Example Valley Clinic has not followed" in refused
    late = flat(letters.build("complaint", {**base, "request": {**req, "status": "requested"}})["text"])
    assert "I have not received the records, and I have not received a written denial." in late
    assert "give me the records I asked for" in late


# put-back-deletes-and-says-back-on-the-list
def test_put_back_never_deletes_a_record_balm_does_not_find_missing_right_now(member, monkeypatch):
    v = add_visit(member)
    g = gap_of(overview(member), "visit_note")
    req = new_request(member, [g["key"]])
    today = overview(member)["today"]
    data(member.post(f"/api/advocacy/requests/{req['id']}/sent", json={"sent_on": today, "sent_how": "mail"}))
    item = req["items"][0]
    link = {"card": "records", "id": "doc-0001", "label": "Scan"}
    data(member.post(f"/api/advocacy/requests/{req['id']}/items/{item['id']}/received", json={"link": link}))
    data(member.delete(f"/api/advocacy/requests/{req['id']}"))
    data(member.delete(f"/api/visit/visits/{v['id']}"))
    from balm.lanes.advocacy import sources

    def boom(rc):
        raise RuntimeError("synthetic failure in the labs card")
    monkeypatch.setitem(sources._READERS, "labs", boom)
    # one card unread: BALM cannot say the gap is gone, so the page offers "Put back on the list"
    [got] = overview(member)["received"]
    assert got["gone"] is False and got["item_id"] == item["id"]
    r = member.post("/api/advocacy/gaps/restore", json={"key": g["key"]})
    assert r.status_code == 400
    assert "does not list this record as missing right now" in r.json()["error"]["message"]
    # nothing was lost: the record, the day it came and its link are where they were
    ov = overview(member)
    [still] = ov["received"]
    assert (still["item_id"], still["received_on"], still["link"]) == (item["id"], today, link)
    assert rows(member) == 1
    lines = [e["text"] for e in data(member.get("/api/advocacy/history"))["entries"]]
    assert not [x for x in lines if x.startswith("Back on the list")]
    # with every card read BALM says it no longer finds it, and it can be removed
    monkeypatch.undo()
    [got] = overview(member)["received"]
    assert got["gone"] is True
    assert member.post("/api/advocacy/gaps/restore", json={"key": g["key"]}).status_code == 400
    assert data(member.delete(f"/api/advocacy/gaps/{item['id']}")) == {"deleted": item["id"]}
