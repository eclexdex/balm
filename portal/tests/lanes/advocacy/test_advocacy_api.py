"""Advocacy API through the harness (CONTRACT §11): auth, CSRF, ownership
isolation (404 never 403), consent, the gap report over the other cards' real
stores, the request lifecycle with its audit rows and Timeline entries (made,
rewritten and removed), letters, the home tile, the export hook and account
deletion. Synthetic data only."""
from __future__ import annotations

import json
import re
import runpy
from pathlib import Path
from types import SimpleNamespace

from balm.core import crypto, db
from balm.core import timeline as tl
from balm.core.audit import for_subject

from conftest import add_visit, data, gap_of, new_request, overview

META_OK = re.compile(r"^[A-Za-z0-9_.:\-]{1,64}$")
ADDRESS = "1 Sample Road\nExampletown, ST 00000"
SENDER = {"full_name": "Sam Q. Example", "date_of_birth": "1970-01-02",
          "address": "9 Test Lane\nExampletown, ST 00000", "phone": "555-0100",
          "email": "sam@example.test", "record_number": ""}


def audit(ac, action=None):
    rows = for_subject(ac.user["id"], limit=400)
    return [r for r in rows if action is None or r["action"] == action]


def entries(ac, rid=None):
    out = [e for e in tl.list(ac.user["id"], limit=500) if e["card"] == "advocacy"]
    if rid:
        out = [e for e in out if e["ref_id"] == rid]
    return sorted((e["kind"], e["occurred_at"], e["title"]) for e in out)


def started(ac, **kw):
    """A visit, and a request for its note that has not been sent."""
    v = add_visit(ac, **kw)
    ov = overview(ac)
    return new_request(ac, [gap_of(ov, "visit_note")["key"]], address=ADDRESS), v


def sent(ac, on=None, **kw):
    req, _ = started(ac, **kw)
    on = on or overview(ac)["today"]
    return data(ac.post(f"/api/advocacy/requests/{req['id']}/sent",
                        json={"sent_on": on, "sent_how": "certified_mail"}))["request"]


# ------------------------------------------------------------------ access
def test_every_route_needs_a_session_and_writes_need_csrf(harness, member):
    for path in ("/api/advocacy/overview", "/api/advocacy/requests", "/api/advocacy/history",
                 "/api/advocacy/profile", "/api/advocacy/linkable"):
        r = harness.client.get(path)
        assert r.status_code == 401 and r.json()["error"]["code"] == "auth_required", path
    r = member.raw_post("/api/advocacy/gaps", headers={
        "Cookie": f"__Host-balm_s={member.sid}", "Origin": member.settings.public_origin},
        json={"what": "Synthetic record"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf"


def test_another_members_rows_are_a_404_never_a_403(member, other, admin):
    req = sent(member)
    lt = data(member.post(f"/api/advocacy/requests/{req['id']}/letters",
                          json={"kind": "second", "sender": SENDER}))["letter"]
    item = req["items"][0]["id"]
    rid = req["id"]
    for ac in (other, admin):
        calls = [
            ac.get(f"/api/advocacy/requests/{rid}"),
            ac._c.patch(f"/api/advocacy/requests/{rid}", json={"delivery": "paper"}, headers=ac._headers()),
            ac.delete(f"/api/advocacy/requests/{rid}"),
            ac.post(f"/api/advocacy/requests/{rid}/sent", json={}),
            ac.post(f"/api/advocacy/requests/{rid}/extension", json={}),
            ac.post(f"/api/advocacy/requests/{rid}/status", json={"status": "received"}),
            ac.post(f"/api/advocacy/requests/{rid}/items/{item}/received", json={}),
            ac.post(f"/api/advocacy/requests/{rid}/notes", json={"text": "x"}),
            ac.post(f"/api/advocacy/requests/{rid}/letters", json={"kind": "second"}),
            ac._c.patch(f"/api/advocacy/letters/{lt['id']}", json={"text": "x"}, headers=ac._headers()),
            ac.get(f"/api/advocacy/letters/{lt['id']}/file"),
            ac.post("/api/advocacy/requests", json={"kind": "access", "holder": {"name": "X"},
                                                    "item_ids": [item]}),
        ]
        for r in calls:
            assert r.status_code == 404, (r.request.method, r.request.url.path, r.text)
            assert r.json()["error"]["code"] == "not_found"
        assert overview(ac)["requests"] == [] and data(ac.get("/api/advocacy/history"))["entries"] == []
    still = data(member.get(f"/api/advocacy/requests/{rid}"))["request"]
    assert still["status"] == "requested" and len(still["letters"]) == 1
    assert still["letters"][0]["text"] == lt["text"]


def test_writes_need_the_store_consent_and_reads_do_not(harness):
    from balm.core import consent as consent_mod
    ac = harness.login()
    consent_mod.set_consent(ac.user["id"], "store", False, actor_id=ac.user["id"])
    assert overview(ac)["gaps"] == []
    for method, path, body in (
            ("post", "/api/advocacy/gaps", {"what": "Synthetic record"}),
            ("post", "/api/advocacy/gaps/dismiss", {"key": "visit_note:" + "0" * 24}),
            ("put", "/api/advocacy/profile", {"full_name": "Sam Example"}),
            ("post", "/api/advocacy/requests", {"kind": "amendment", "holder": {"name": "X"},
                                               "amendment": {"record": "r", "proposed": "p"}}),
            ("post", "/api/advocacy/requests/none/sent", {}),
            ("post", "/api/advocacy/requests/none/letters", {"kind": "request"})):
        r = getattr(ac, method)(path, json=body)
        assert r.status_code == 409 and r.json()["error"]["code"] == "consent_required", path
    assert db.get_db().execute("SELECT COUNT(*) FROM advocacy_items").fetchone()[0] == 0


def test_no_model_is_called_anywhere(harness, member):
    req = sent(member, summary="Blood draw. Referred to a specialist. Ultrasound done.")
    for kind in ("request", "second", "complaint"):
        data(member.post(f"/api/advocacy/requests/{req['id']}/letters", json={"kind": kind}))
    overview(member)
    assert harness.fake_ai.calls == [] and harness.fake_lit.calls == []
    assert audit(member, "ai.call") == []


# ------------------------------------------------- the gap report, for real
def test_gaps_come_from_the_other_cards_real_stores(harness, member):
    uid = member.user["id"]
    key = crypto.keyring.for_user(uid)
    person = data(member.post("/api/careteam/people", json={
        "name": "Dr. Ada Example", "role": "physician", "org": "Northside Example Group"}))["person"]
    add_visit(member, facility="", provider="", provider_contact_id=person["id"],
              visit_date="2026-02-02", summary="Labs drawn. Biopsy of the left arm.")
    add_visit(member, visit_date="2026-03-01", summary="CT scan today.")
    # imaging: one study on the day of the second visit, no report checked yet
    from balm.lanes.imaging.engine import store as imaging
    synthetic = runpy.run_path(str(Path(__file__).parents[1] / "imaging/imaging_synthetic.py"))
    indexed = imaging.index_file(uid, key, harness.app.state.blobs,
                                 synthetic["make_ct"](slices=1, study_date="20260301")[0], "synthetic.dcm")
    assert indexed["status"] == "ok"
    # records: a procedure with no document behind it
    from balm.lanes.records import engine as records
    rstore = records.Store(uid, db.get_db(), key)
    rstore.create_item({"kind": "procedure", "display": "Synthetic knee arthroscopy",
                        "status": "completed", "effective_dt": "2026-01-15"})
    # medicines: prescribed by someone with no visit on file
    pharm = data(member.post("/api/careteam/people", json={
        "name": "Dr. Bo Sample", "role": "specialist", "org": ""}))["person"]
    from balm.lanes.meds import engine as meds
    meds.Store(uid, db.get_db(), key).create({"name": "Examplitol", "route": "oral",
                                              "start_day": "2026-01-10", "prescriber_id": pharm["id"]})

    ov = overview(member)
    assert ov["sources"] == {c: "ok" for c in ("visit", "imaging", "labs", "records", "meds", "careteam")}
    got = sorted((g["kind"], g["holder"], g["date"]) for g in ov["gaps"])
    assert got == sorted([
        ("visit_note", "Northside Example Group", "2026-02-02"),
        ("lab_results", "Northside Example Group", "2026-02-02"),
        ("procedure", "Northside Example Group", "2026-02-02"),
        ("visit_note", "Example Valley Clinic", "2026-03-01"),
        ("imaging_report", "Example Valley Clinic", "2026-03-01"),
        ("record_document", "", "2026-01-15"),
        ("prescriber_notes", "Dr. Bo Sample", "2026-01-10"),
    ]), got  # the CT mentioned on 03-01 is answered by the study of that day
    assert all(g["status"] == "missing" and g["item_id"] is None for g in ov["gaps"])
    assert [(g["holder"], len(g["keys"])) for g in ov["groups"]][0] == ("Northside Example Group", 3)
    assert ov["groups"][-1]["holder"] == ""
    names = {h["name"] for h in ov["holders"]}
    assert {"Example Valley Clinic", "Northside Example Group", "Dr. Bo Sample"} <= names
    assert ov["note"].startswith("\"Missing\" means BALM could not find it here")
    assert ov["law"] == "This uses United States federal rules; your state may give you more."
    assert ov["not_advice"] == "This is not legal advice."
    assert ov["limits"] == {"access_days": 30, "amendment_days": 60, "extension_days": 30,
                            "complaint_days": 180}

    # each card answers its own gap: results in Labs, a report check in Imaging
    r = member.post("/api/labs/manual", json={"collected_at": "2026-02-05",
                                              "rows": [{"name": "Glucose", "value": "95", "unit": "mg/dL"}]})
    assert r.status_code == 201, r.text
    imaging.save_concordance(uid, key, indexed["study_id"], {"agreements": []}, "synthetic")
    kinds = sorted(g["kind"] for g in overview(member)["gaps"])
    assert "lab_results" not in kinds and "imaging_report" not in kinds and len(kinds) == 5

    # a report stored in Records and linked to its study answers the gap too
    second = imaging.index_file(uid, key, harness.app.state.blobs,
                                synthetic["make_ct"](slices=1, study_date="20260410")[0], "second.dcm")
    assert second["status"] == "ok" and second["study_id"] != indexed["study_id"]
    assert [g["source"]["id"] for g in overview(member)["gaps"] if g["kind"] == "imaging_report"] \
        == [second["study_id"]]
    doc = rstore.add_document(blob_id="b" * 26, doc_kind="text", mime="text/plain", size=10,
                              filename="synthetic-report.txt", sha256="0" * 64)
    rstore.update_document_meta(doc["id"], links=[
        {"card": "imaging", "id": second["study_id"], "kind": "imaging_report"}])
    after = overview(member)
    assert "imaging_report" not in {g["kind"] for g in after["gaps"]}
    assert after["sources"]["records"] == "ok"
    rstore.update_document_meta(doc["id"], links=[])
    assert [g["source"]["id"] for g in overview(member)["gaps"] if g["kind"] == "imaging_report"] \
        == [second["study_id"]]
    rstore.delete_document(doc["id"])

    link = data(member.get("/api/advocacy/linkable"))["items"]
    assert {x["card"] for x in link} == {"imaging", "labs", "visit"}
    assert any(x["card"] == "visit" and x["label"] == "Visit: Example Valley Clinic" for x in link)


def test_a_card_that_is_off_or_cannot_be_read_never_breaks_the_report(solo, harness, member, monkeypatch):
    alone = solo.login()
    ov = overview(alone)
    assert set(ov["sources"].values()) == {"off"} and ov["gaps"] == [] and ov["groups"] == []
    mine = data(alone.post("/api/advocacy/gaps", json={
        "what": "Ultrasound from the emergency room", "holder": "Example General Hospital",
        "date": "2026-02-02", "note": "They told me they did one"}))["gap"]
    ov = overview(alone)
    assert [(g["what"], g["origin"], g["status"], g["item_id"]) for g in ov["gaps"]] == [
        ("Ultrasound from the emergency room", "manual", "missing", mine["id"])]
    assert ov["groups"] == [{"holder": "Example General Hospital",
                             "holder_key": "example general hospital", "keys": [mine["key"]]}]

    add_visit(member)
    from balm.lanes.advocacy import sources

    def boom(rc):
        raise RuntimeError("synthetic failure in another card")
    monkeypatch.setitem(sources._READERS, "imaging", boom)
    ov = overview(member)
    assert ov["sources"]["imaging"] == "unavailable" and ov["sources"]["visit"] == "ok"
    assert [g["kind"] for g in ov["gaps"]] == ["visit_note"]


def test_dismiss_restore_and_delete_a_gap(member):
    add_visit(member)
    g = gap_of(overview(member), "visit_note")
    item = data(member.post("/api/advocacy/gaps/dismiss", json={"key": g["key"]}))["gap"]
    ov = overview(member)
    assert ov["gaps"] == [] and [d["key"] for d in ov["dismissed"]] == [g["key"]]
    assert ov["dismissed"][0]["status"] == "dismissed" and ov["dismissed"][0]["item_id"] == item["id"]
    data(member.post("/api/advocacy/gaps/restore", json={"key": g["key"]}))
    assert [x["key"] for x in overview(member)["gaps"]] == [g["key"]]
    assert member.post("/api/advocacy/gaps/dismiss", json={"key": "visit_note:" + "a" * 24}).status_code == 404
    assert member.post("/api/advocacy/gaps/dismiss", json={"key": "../etc"}).status_code == 400
    assert member.delete(f"/api/advocacy/gaps/{item['id']}").status_code == 404, "restored: no row left"
    mine = data(member.post("/api/advocacy/gaps", json={"what": "Synthetic discharge summary"}))["gap"]
    assert data(member.delete(f"/api/advocacy/gaps/{mine['id']}")) == {"deleted": mine["id"]}
    acts = {r["action"] for r in audit(member)}
    assert {"advocacy.gap_dismiss", "advocacy.gap_restore", "advocacy.gap_add", "advocacy.gap_delete"} <= acts
    lines = [e["text"] for e in data(member.get("/api/advocacy/history"))["entries"]]
    assert lines[:2] == ["Removed from the list: Synthetic discharge summary",
                         "Added to the list: Synthetic discharge summary"]
    assert "Marked as already held: Visit note and after-visit summary" in lines


# ---------------------------------------------------------- the lifecycle
def test_a_request_is_made_from_a_fresh_report_never_from_the_request_body(member):
    add_visit(member)
    g = gap_of(overview(member), "visit_note")
    body = {"kind": "access", "holder": {"name": "Example Valley Clinic"}, "gap_keys": [g["key"]],
            "what": "INJECTED", "line": "INJECTED", "items": [{"what": "INJECTED"}]}
    req = data(member.post("/api/advocacy/requests", json=body))["request"]
    assert [i["what"] for i in req["items"]] == ["Visit note and after-visit summary"]
    assert "INJECTED" not in json.dumps(req)
    stale = member.post("/api/advocacy/requests", json={
        "kind": "access", "holder": {"name": "X"}, "gap_keys": ["visit_note:" + "b" * 24]})
    assert stale.status_code == 400 and "no longer on the list" in stale.json()["error"]["message"]
    twice = member.post("/api/advocacy/requests", json={
        "kind": "access", "holder": {"name": "X"}, "gap_keys": [g["key"]]})
    assert twice.status_code == 400 and "already part of another request" in twice.json()["error"]["message"]
    for bad in ({"kind": "access", "holder": {"name": "X"}},
                {"kind": "access", "holder": {"name": ""}, "gap_keys": [g["key"]]},
                {"kind": "subpoena", "holder": {"name": "X"}},
                {"kind": "access", "holder": {"name": "X"}, "gap_keys": "all"}):
        assert member.post("/api/advocacy/requests", json=bad).status_code == 400, bad
    ov = overview(member)
    assert len(ov["requests"]) == 1
    mine = gap_of(ov, "visit_note")
    assert (mine["status"], mine["drafted"], mine["request_id"]) == ("missing", True, req["id"])


def test_missing_requested_received_with_timeline_and_audit(member):
    req, _ = started(member)
    rid = req["id"]
    assert req["status"] == "draft" and entries(member) == [], "a letter not sent is not on the Timeline"

    req = data(member.post(f"/api/advocacy/requests/{rid}/sent", json={
        "sent_on": "2026-03-10", "sent_how": "certified_mail"}))["request"]
    assert (req["status"], req["due_on"], req["response_days"]) == ("requested", "2026-04-09", 30)
    assert entries(member, rid) == [
        ("followup", "2026-04-09", "Records due from Example Valley Clinic (30-day limit)"),
        ("requested", "2026-03-10", "Records request sent to Example Valley Clinic")]
    assert gap_of(overview(member), "visit_note")["status"] == "requested"

    # the holder invokes its one extension: the due entry moves, nothing is left behind
    req = data(member.post(f"/api/advocacy/requests/{rid}/extension", json={
        "noted_on": "2026-04-01", "note": "Records are stored off site"}))["request"]
    assert req["extended"] and req["due_on"] == "2026-05-09"
    assert entries(member, rid) == [
        ("followup", "2026-05-09", "Records due from Example Valley Clinic (60-day limit)"),
        ("requested", "2026-03-10", "Records request sent to Example Valley Clinic")]
    again = member.post(f"/api/advocacy/requests/{rid}/extension", json={})
    assert again.status_code == 400 and "only one extension" in again.json()["error"]["message"]

    # a call is written down
    req = data(member.post(f"/api/advocacy/requests/{rid}/notes", json={
        "text": "Spoke to records office, said two weeks", "on": "2026-04-20"}))["request"]
    assert req["history"][0]["text"] == "Spoke to records office, said two weeks"

    # the record arrives and is linked to the uploaded document
    item = req["items"][0]["id"]
    req = data(member.post(f"/api/advocacy/requests/{rid}/items/{item}/received", json={
        "received_on": "2026-04-28", "link": {"card": "records", "id": "doc-0001", "label": "Visit note scan"}}))["request"]
    assert req["status"] == "received" and req["closed_on"] == "2026-04-28" and not req["overdue"]
    assert req["items"][0]["link"] == {"card": "records", "id": "doc-0001", "label": "Visit note scan"}
    assert entries(member, rid) == [
        ("received", "2026-04-28", "Records received from Example Valley Clinic"),
        ("requested", "2026-03-10", "Records request sent to Example Valley Clinic")], "the due entry is gone"
    ov = overview(member)
    assert ov["gaps"] == [] and [g["status"] for g in ov["received"]] == ["received"]
    assert ov["received"][0]["link"]["id"] == "doc-0001"

    rows = {r["action"]: r for r in audit(member)}
    for action in ("advocacy.request_create", "advocacy.request_sent", "advocacy.extension",
                   "advocacy.note_add", "advocacy.item_received", "advocacy.status"):
        assert action in rows, action
    # codes only: the day it was sent and the day the answer is due stay out of
    # the audit trail (security review H6)
    assert rows["advocacy.request_sent"]["meta"] == {"kind": "access", "how": "certified_mail"}
    assert rows["advocacy.extension"]["meta"] == {"extended": True}
    trail = json.dumps(list(rows.values()))
    for day in ("2026-03-10", "2026-04-09", "2026-04-20", "2026-04-28", "2026-05-09"):
        assert day not in trail, day
    assert rows["advocacy.status"]["meta"] == {
        "from": "requested", "to": "received", "kind": "access"}
    assert rows["advocacy.item_received"]["meta"] == {
        "received": True, "status": "received", "linked": "records"}
    for r in audit(member):
        if not r["action"].startswith("advocacy."):
            continue
        assert r["target_id"] is None or META_OK.match(r["target_id"])
        for k, v in (r["meta"] or {}).items():
            assert isinstance(v, (int, float, bool)) or META_OK.match(v), (r["action"], k, v)
        assert "Example" not in json.dumps(r["meta"]), "no names in the audit log"

    kinds = [e["kind"] for e in reversed(data(member.get("/api/advocacy/history"))["entries"])]
    assert kinds == ["request_created", "sent", "extension", "note", "received", "status"]


def test_refused_reopened_and_deleted_leave_no_timeline_entry_behind(member, other):
    req = sent(member, on="2026-03-10")
    rid = req["id"]
    keep = sent(other, on="2026-03-10")
    req = data(member.post(f"/api/advocacy/requests/{rid}/status", json={
        "status": "refused", "on": "2026-03-20", "note": "No reason given"}))["request"]
    assert req["status"] == "refused" and gap_of(overview(member), "visit_note")["status"] == "refused"
    assert [e[0] for e in entries(member, rid)] == ["refused", "requested"]
    req = data(member.post(f"/api/advocacy/requests/{rid}/status", json={"status": "requested"}))["request"]
    assert [e[0] for e in entries(member, rid)] == ["followup", "requested"], "waiting again"
    for bad in ({"status": "requested"}, {"status": "draft"}, {"status": "received", "on": "tomorrow"}):
        assert member.post(f"/api/advocacy/requests/{rid}/status", json=bad).status_code == 400, bad

    # a renamed holder renames its entries
    r = member._c.patch(f"/api/advocacy/requests/{rid}", headers=member._headers(),
                        json={"holder": {"name": "Example Valley Medical Group", "address": ADDRESS}})
    assert data(r)["request"]["holder"]["name"] == "Example Valley Medical Group"
    assert {e[2] for e in entries(member, rid)} == {
        "Records due from Example Valley Medical Group (30-day limit)",
        "Records request sent to Example Valley Medical Group"}

    data(member.post(f"/api/advocacy/requests/{rid}/letters", json={"kind": "second"}))
    gone = data(member.delete(f"/api/advocacy/requests/{rid}"))
    assert gone == {"deleted": rid, "letters_deleted": 1, "timeline_removed": 2}
    assert entries(member) == [] and member.get(f"/api/advocacy/requests/{rid}").status_code == 404
    assert len(entries(other, keep["id"])) == 2, "another member's entries are untouched"
    ov = overview(member)
    assert ov["requests"] == [] and gap_of(ov, "visit_note")["status"] == "missing"
    assert gap_of(ov, "visit_note")["request_id"] is None
    con = db.get_db()
    uid = member.user["id"]
    for table in ("advocacy_requests", "advocacy_letters", "advocacy_items"):
        assert con.execute(f"SELECT COUNT(*) FROM {table} WHERE user_id=?", (uid,)).fetchone()[0] == 0, table
    assert audit(member, "advocacy.request_delete")[0]["meta"] == {
        "kind": "access", "letters": 1, "records": 1}
    assert data(member.get("/api/advocacy/history"))["entries"][0]["text"] == \
        "Records request deleted (Example Valley Medical Group)"


def test_an_overdue_request_shows_on_the_card_and_on_the_home_tile(harness, member):
    def tile():
        cards = data(member.get("/api/home/cards"))["cards"]
        return next(c for c in cards if c["kind"] == "advocacy")

    quiet = tile()
    assert quiet["title"] == "Advocacy" and quiet["href"] == "/app/advocacy" and quiet["error"] is None
    assert [r["value"] for r in quiet["rows"]] == ["0", "—", "0", "0", "0"] and "badge" not in quiet
    assert len(quiet["rows"]) <= 6 and quiet["source"] and quiet["as_of"]

    req, _ = started(member)
    assert [r["value"] for r in tile()["rows"]][3] == "1", "a letter not sent yet"
    today = overview(member)["today"]
    from balm.lanes.advocacy import engine
    soon = engine.add_days(today, -25)   # due in 5 days
    req = data(member.post(f"/api/advocacy/requests/{req['id']}/sent",
                           json={"sent_on": soon, "sent_how": "mail"}))["request"]
    assert req["days_left"] == 5 and not req["overdue"]
    t = tile()
    assert t["badge"] == {"text": "Answer due within a week", "tone": "hold"}
    assert t["rows"][1] == {"label": "Next answer due", "value": req["due_on"], "hint": "Example Valley Clinic"}

    late = engine.add_days(today, -45)
    req = data(member.post(f"/api/advocacy/requests/{req['id']}/sent",
                           json={"sent_on": late, "sent_how": "mail"}))["request"]
    assert req["overdue"] and req["days_left"] == -15
    t = tile()
    assert t["badge"] == {"text": "1 overdue", "tone": "fail"}
    assert t["rows"][0] == {"label": "Overdue", "value": "1", "hint": "Example Valley Clinic"}
    ov = overview(member)
    assert ov["summary"]["overdue"] == 1 and ov["requests"][0]["overdue"]
    assert data(member.get("/api/home/catalog"))["titles"]["advocacy"] == "Advocacy"


# ---------------------------------------------------------------- letters
def test_letters_are_written_from_the_template_edited_and_downloaded(member):
    req, _ = started(member)
    rid = req["id"]
    r = data(member.post(f"/api/advocacy/requests/{rid}/letters", json={
        "kind": "request", "sender": SENDER, "remember": False}))
    lt = r["letter"]
    assert lt["kind"] == "request" and lt["title"] == "Records request" and lt["to_fill"] == []
    assert "45 CFR 164.524" in lt["text"] and "Sam Q. Example" in lt["text"]
    assert "1 Sample Road" in lt["text"], "the address the person typed"
    assert "The visit note and after-visit summary for my visit on March 3, 2026" in lt["text"]
    assert len(r["request"]["letters"]) == 1
    assert data(member.get("/api/advocacy/profile"))["profile"]["saved"] is False, "not kept unless asked"

    for early in ("second", "complaint"):
        no = member.post(f"/api/advocacy/requests/{rid}/letters", json={"kind": early})
        assert no.status_code == 400 and "sent" in no.json()["error"]["message"]
    assert member.post(f"/api/advocacy/requests/{rid}/letters", json={"kind": "amendment"}).status_code == 400

    edited = lt["text"].replace("Thank you.", "Thank you for your help.")
    r = member._c.patch(f"/api/advocacy/letters/{lt['id']}", json={"text": edited}, headers=member._headers())
    assert data(r)["letter"]["text"].strip() == edited.strip()
    bad = member._c.patch(f"/api/advocacy/letters/{lt['id']}", json={"text": ""}, headers=member._headers())
    assert bad.status_code == 400

    txt = member.get(f"/api/advocacy/letters/{lt['id']}/file")
    assert txt.status_code == 200 and txt.headers["content-type"].startswith("text/plain")
    assert txt.headers["content-disposition"].startswith('attachment; filename="records-request-')
    assert txt.headers["content-disposition"].endswith('.txt"')
    assert "Thank you for your help." in txt.text
    page = member.get(f"/api/advocacy/letters/{lt['id']}/file?format=html")
    assert page.headers["content-type"].startswith("text/html") and ".html" in page.headers["content-disposition"]
    assert "<pre>Sam Q. Example" in page.text and "not legal advice" in page.text
    assert member.get(f"/api/advocacy/letters/{lt['id']}/file?format=pdf").status_code == 400

    # after it is sent: a second request that cites the first, then a complaint
    data(member.post(f"/api/advocacy/requests/{rid}/sent", json={"sent_on": "2026-03-10", "sent_how": "mail"}))
    second = data(member.post(f"/api/advocacy/requests/{rid}/letters",
                              json={"kind": "second", "sender": SENDER}))["letter"]
    assert "This is my second request. On March 10, 2026 I sent you a written request by mail" in \
        " ".join(second["text"].split())
    comp = data(member.post(f"/api/advocacy/requests/{rid}/letters",
                            json={"kind": "complaint", "sender": SENDER}))["letter"]
    assert comp["text"].startswith("Complaint to the Office for Civil Rights")
    assert comp["to_fill"] == ["[Check this date, or delete this sentence if you did not send a second request]"]

    acts = [r["action"] for r in audit(member)]
    assert acts.count("advocacy.letter") == 3 and acts.count("advocacy.letter_edit") == 1
    assert acts.count("advocacy.letter_download") == 2
    assert audit(member, "advocacy.letter")[0]["meta"]["kind"] == "complaint"
    kinds = [e["kind"] for e in reversed(data(member.get("/api/advocacy/history"))["entries"])]
    assert kinds == ["request_created", "letter", "letter_edited", "sent", "letter", "letter"]


def test_sender_details_are_kept_only_when_asked_and_can_be_forgotten(member):
    req, _ = started(member)
    rid = req["id"]
    lt = data(member.post(f"/api/advocacy/requests/{rid}/letters", json={"kind": "request"}))["letter"]
    assert "[Your full name]" in lt["to_fill"] and "[Your date of birth]" in lt["to_fill"]
    data(member.post(f"/api/advocacy/requests/{rid}/letters",
                     json={"kind": "request", "sender": SENDER, "remember": True}))
    prof = data(member.get("/api/advocacy/profile"))["profile"]
    assert prof["saved"] and prof["full_name"] == "Sam Q. Example" and prof["email"] == "sam@example.test"
    assert overview(member)["profile"]["full_name"] == "Sam Q. Example"
    lt = data(member.post(f"/api/advocacy/requests/{rid}/letters", json={"kind": "request"}))["letter"]
    assert lt["to_fill"] == [] and "Sam Q. Example" in lt["text"], "saved details fill the next letter"
    put = data(member.put("/api/advocacy/profile", json={**SENDER, "phone": "555-0199"}))["profile"]
    assert put["phone"] == "555-0199"
    assert member.put("/api/advocacy/profile", json={"full_name": "x" * 500}).status_code == 400
    gone = data(member.delete("/api/advocacy/profile"))
    assert gone["cleared"] is True and gone["profile"]["saved"] is False
    acts = [r["action"] for r in audit(member)]
    assert acts.count("advocacy.profile_save") == 2 and acts.count("advocacy.profile_clear") == 1


def test_put_it_on_the_record_request_denial_and_statement_of_disagreement(member):
    body = {"kind": "amendment", "holder": {"name": "Example Valley Clinic", "address": ADDRESS},
            "amendment": {"mode": "correction", "record": "Problem list", "record_date": "2026-03-03",
                          "current": "Allergy to examplicillin", "proposed": "No known drug allergies",
                          "reason": "I have taken it without a reaction."}}
    req = data(member.post("/api/advocacy/requests", json=body))["request"]
    rid = req["id"]
    assert req["kind"] == "amendment" and req["title"] == "Correction request" and req["response_days"] == 60
    lt = data(member.post(f"/api/advocacy/requests/{rid}/letters",
                          json={"kind": "amendment", "sender": SENDER}))["letter"]
    assert "45 CFR 164.526" in lt["text"] and "What it should say: No known drug allergies" in lt["text"]
    assert lt["to_fill"] == []
    assert member.post(f"/api/advocacy/requests/{rid}/letters", json={"kind": "request"}).status_code == 400
    req = data(member.post(f"/api/advocacy/requests/{rid}/sent",
                           json={"sent_on": "2026-03-10", "sent_how": "portal"}))["request"]
    assert req["due_on"] == "2026-05-09"
    assert entries(member, rid) == [
        ("followup", "2026-05-09", "Answer due from Example Valley Clinic on your correction request (60-day limit)"),
        ("requested", "2026-03-10", "Correction request sent to Example Valley Clinic")]
    req = data(member.post(f"/api/advocacy/requests/{rid}/status",
                           json={"status": "refused", "on": "2026-04-15"}))["request"]
    assert [e[2] for e in entries(member, rid) if e[0] == "refused"] == ["Correction denied by Example Valley Clinic"]
    dis = data(member.post(f"/api/advocacy/requests/{rid}/letters", json={
        "kind": "disagreement", "sender": SENDER, "disagree": "The entry belongs to another patient."}))["letter"]
    flat = " ".join(dis["text"].split())
    assert "statement of disagreement under the HIPAA Privacy Rule, 45 CFR 164.526(d)(2)" in flat
    assert "Your decision: you denied it on April 15, 2026." in flat
    assert "Why I disagree: The entry belongs to another patient." in flat
    patch = member._c.patch(f"/api/advocacy/requests/{rid}", headers=member._headers(),
                            json={"amendment": {**body["amendment"], "proposed": "No drug allergies on record"}})
    assert data(patch)["request"]["amendment"]["proposed"] == "No drug allergies on record"
    assert overview(member)["gaps"] == [], "a correction is not a missing record"


# ------------------------------------------------- export and account deletion
def test_the_export_hook_carries_requests_letters_history_and_saved_details(harness, member):
    req = sent(member, on="2026-03-10")
    data(member.post(f"/api/advocacy/requests/{req['id']}/letters",
                     json={"kind": "second", "sender": SENDER, "remember": True}))
    data(member.post("/api/advocacy/gaps", json={"what": "Synthetic discharge summary",
                                                 "holder": "Example General Hospital"}))
    from balm.lanes.advocacy.routes import LANE, account_export
    uid = member.user["id"]
    rc = SimpleNamespace(user=SimpleNamespace(id=uid), db=db.get_db(),
                         ukey=crypto.keyring.for_user(uid), app=harness.app)
    out = account_export(rc)
    assert LANE.export is account_export
    assert set(out) == {"requests.json", "tracked-records.json", "history.txt", "sender-details.json",
                        f"letters/{req['id']}-01-second.txt"}
    assert all(isinstance(v, bytes) for v in out.values())
    requests = json.loads(out["requests.json"])
    assert len(requests) == 1 and requests[0]["holder"]["name"] == "Example Valley Clinic"
    assert requests[0]["status"] == "requested" and requests[0]["due_on"] == "2026-04-09"
    assert requests[0]["records"][0]["what"] == "Visit note and after-visit summary"
    assert [h["kind"] for h in requests[0]["history"]] == ["request_created", "sent", "letter"]
    tracked = json.loads(out["tracked-records.json"])
    assert {t["what"] for t in tracked} == {"Visit note and after-visit summary", "Synthetic discharge summary"}
    assert b"Marked as sent: March 10, 2026" in out["history.txt"]
    assert json.loads(out["sender-details.json"])["full_name"] == "Sam Q. Example"
    assert out[f"letters/{req['id']}-01-second.txt"].startswith(b"Sam Q. Example")

    # and the account's own export zip carries them under advocacy/
    import io
    import zipfile
    from balm.core.auth import build_export_zip
    names = zipfile.ZipFile(io.BytesIO(build_export_zip(harness.app, uid))).namelist()
    assert {"advocacy/requests.json", "advocacy/tracked-records.json", "advocacy/history.txt",
            "advocacy/sender-details.json", f"advocacy/letters/{req['id']}-01-second.txt"} <= set(names)
    assert "advocacy/ERROR.txt" not in names


def test_account_deletion_removes_every_row_of_that_person_only(member, other):
    for ac in (member, other):
        req = sent(ac, on="2026-03-10")
        data(ac.post(f"/api/advocacy/requests/{req['id']}/letters",
                     json={"kind": "second", "sender": SENDER, "remember": True}))
    from balm.lanes.advocacy import LANE
    con = db.get_db()
    # advocacy_secrets: the person's sealed key for the tag a tracked gap is found by
    tables = ("advocacy_log", "advocacy_letters", "advocacy_items", "advocacy_requests", "advocacy_profile",
              "advocacy_secrets")

    def count(uid):
        return {t: con.execute(f"SELECT COUNT(*) FROM {t} WHERE user_id=?", (uid,)).fetchone()[0]
                for t in tables}
    before = count(other.user["id"])
    assert all(n >= 1 for n in count(member.user["id"]).values())
    owned = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'"
                                       " AND name LIKE 'advocacy_%'")}
    assert owned == set(tables), "a new table needs a line in the delete hook"
    LANE.on_user_delete(member.user["id"])
    assert count(member.user["id"]) == dict.fromkeys(tables, 0)
    assert count(other.user["id"]) == before
    assert con.execute("PRAGMA foreign_key_check").fetchall() == []


def test_deleting_the_account_through_the_real_route_erases_requests_letters_and_timeline():
    import time

    from balm.core import auth, totp
    from balm.lanes.account import LANE as ACCOUNT
    from balm.lanes.advocacy import LANE
    from balm.lanes.visit import LANE as VISIT
    from balm.testing import make_harness

    h = make_harness(lanes=[ACCOUNT, VISIT, LANE])
    try:
        owner, keep = h.login(), h.login()
        for ac in (owner, keep):
            req = sent(ac, on="2026-03-10")
            data(ac.post(f"/api/advocacy/requests/{req['id']}/letters",
                         json={"kind": "second", "sender": SENDER, "remember": True}))
        uid, kid = owner.user["id"], keep.user["id"]
        con = db.get_db()
        tables = ("advocacy_log", "advocacy_letters", "advocacy_items", "advocacy_requests",
                  "advocacy_profile")

        def rows(user):
            out = {t: con.execute(f"SELECT COUNT(*) FROM {t} WHERE user_id=?", (user,)).fetchone()[0]
                   for t in tables}
            out["timeline"] = con.execute(
                "SELECT COUNT(*) FROM timeline_events WHERE user_id=? AND card='advocacy'",
                (user,)).fetchone()[0]
            return out
        before = rows(kid)
        assert all(n >= 1 for n in rows(uid).values()) and before["timeline"] == 2
        factor = totp.generate_secret()  # disposable synthetic factor
        auth.set_totp_secret(uid, factor)
        gone = owner.post("/api/account/delete", json={
            "password": "correct-horse-battery-9", "code": totp.totp_at(factor, int(time.time()))})
        assert gone.status_code == 200 and gone.json()["data"]["deleted"] is True, gone.text
        assert rows(uid) == dict.fromkeys((*tables, "timeline"), 0)
        assert rows(kid) == before, "the other member keeps everything"
        assert not crypto.keyring.has_key(uid)
        assert overview(keep)["requests"][0]["status"] == "requested"
    finally:
        h.close()


# ---------------------------------------- SECFIX-B2: security review M4

def _withdraw_every_consent(ac):
    from balm.core import consent as consent_mod
    for scope in consent_mod.SCOPES:
        consent_mod.set_consent(ac.user["id"], scope, False, actor_id=ac.user["id"])


def test_deleting_a_gap_the_saved_details_and_a_request_needs_no_consent(member):
    """Review M4: withdrawing consent must never block cleanup."""
    add_visit(member)
    req = new_request(member, [gap_of(overview(member), "visit_note")["key"]])
    data(member.put("/api/advocacy/profile", json=SENDER))
    spare = data(member.post("/api/advocacy/gaps", json={"what": "Synthetic referral letter"}))["gap"]
    _withdraw_every_consent(member)
    r = member.post("/api/advocacy/gaps", json={"what": "another"})      # adding still needs it
    assert r.status_code == 409 and r.json()["error"]["code"] == "consent_required"
    assert member.delete(f"/api/advocacy/requests/{req['id']}").status_code == 200
    assert member.delete(f"/api/advocacy/gaps/{spare['id']}").status_code == 200
    assert data(member.delete("/api/advocacy/profile"))["cleared"] is True
    assert data(member.get("/api/advocacy/requests"))["count"] == 0
