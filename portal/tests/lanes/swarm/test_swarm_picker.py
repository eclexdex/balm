"""The record picker offers only what a review can read (ERRATA E26).

The first real use on production: a new account's picker offered "Account
created" (the only entry of its timeline), the person picked it, and the run
failed at once with "record contents could not be read". The picker now
decides by the same reading the run does, so the two cannot disagree; an
earlier Swarm run is not offered either (it is an AI draft, not a record).
Synthetic data only."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from swarmhelpers import content_lanes, create_run, script_rounds, wait_run  # noqa: E402

from balm.core import timeline as tl  # noqa: E402
from balm.core.lanes import Lane  # noqa: E402
from balm.lanes.swarm import LANE  # noqa: E402
from balm.lanes.swarm import routes as ROUTES  # noqa: E402
from balm.lanes.swarm.engine import run as R  # noqa: E402
from balm.lanes.swarm.engine import sources as S  # noqa: E402
from balm.testing import make_harness  # noqa: E402

VISIT = {"visit": {"visit.json": {"visits": [
    {"id": "v1", "reason": "tiredness", "summary": "Synthetic record. Tired for three months; pale; a blood test was taken."},
    {"id": "v_empty"}]}}}
QUESTION = "What did my last visit say about my tiredness?"


def emit(uid, card, kind, title, ref_type, ref_id, when="2026-10-06"):
    return str(tl.emit(uid, card=card, kind=kind, occurred_at=when, title=title, ref_type=ref_type, ref_id=ref_id))


def picker(ac):
    r = ac.get("/api/swarm/records?limit=200")
    assert r.status_code == 200, r.text
    return r.json()["data"]


def test_a_timeline_that_holds_only_the_accounts_creation_offers_nothing_and_says_so():
    harness = make_harness(lanes=[LANE, *content_lanes(VISIT)])
    try:
        ac = harness.login(consents=("store", "ai_processing", "swarm"))
        emit(ac.user["id"], "account", "account.created", "Account created", "user", ac.user["id"])
        got = picker(ac)
        created = tl.list(ac.user["id"], limit=5)[0]
        assert got == {"events": [], "not_offered": 1, "none_readable": True, "unread": [], "groups": [
            {"reason": "not_a_record", "count": 1, "entries": [
                {"id": created["id"], "title": "Account created", "card": "account", "kind": "account.created",
                 "occurred_at": created["occurred_at"]}]}]}
        # an account with nothing on its timeline at all is told the same
        other = harness.login(consents=("store", "ai_processing", "swarm"))
        assert picker(other) == {"events": [], "not_offered": 0, "none_readable": True, "unread": [], "groups": []}
        # once there is a record, it is offered and the account's creation still is not
        rid = emit(ac.user["id"], "visit", "visit", "Synthetic clinic: tiredness", "visit", "v1")
        got = picker(ac)
        assert [str(e["id"]) for e in got["events"]] == [rid] and got["not_offered"] == 1 and got["none_readable"] is False
        assert not harness.fake_ai.calls, "deciding what to offer asks no model"
    finally:
        harness.close()


def test_a_mixed_selection_runs_and_the_sheet_names_the_entry_that_was_not_read_and_why():
    harness = make_harness(lanes=[LANE, *content_lanes(VISIT)])
    try:
        ac = harness.login(consents=("store", "ai_processing", "swarm"))
        uid = ac.user["id"]
        rid = emit(uid, "visit", "visit", "Synthetic clinic: tiredness", "visit", "v1")
        acct = emit(uid, "account", "account.created", "Account created", "user", uid)
        script_rounds(harness.fake_ai, rid, readers=("historian", "visit"), lit=False)
        run_id = create_run(ac, QUESTION, [rid, acct]).json()["data"]["run_id"]   # the picker would not offer the second
        d = wait_run(ac, run_id)
        assert d["status"] == "held", d.get("error")
        assert (d["content"]["records"], d["content"]["with_content"]) == (2, 1)
        assert d["content"]["title_only"] == [{"id": acct, "reason": "not_a_record"}]
        referee = [c for c in harness.fake_ai.calls if c.get("purpose") == "swarm.referee"][0]["messages"][1]["content"]
        assert (f'record {acct} "Account created" (it is a filing or account entry, not a record: there is nothing '
                "in it to read)") in referee
        assert ac.post(f"/api/swarm/runs/{run_id}/release").status_code == 200
        text = ac.get(f"/api/swarm/runs/{run_id}/export?format=txt").text
        assert ('1 of the 2 entries chosen was not read by this review: "Account created" (6 October 2026): a filing '
                "or account entry, not a record. It is in the person's account; this answer does not rest on it.") in text
        # only the account event: the run fails as before (never an answer from a title), and the stored
        # reason says which entry and why, in a word the page turns into a sentence
        alone = wait_run(ac, create_run(ac, QUESTION, [acct]).json()["data"]["run_id"])
        assert (alone["status"], alone["error"]) == ("failed", "record contents could not be read")
        assert alone["content"]["title_only"] == [{"id": acct, "reason": "not_a_record"}]
        assert [r["title"] for r in alone["records"]] == ["Account created"]
    finally:
        harness.close()


def test_the_picker_and_the_run_agree_on_one_entry_of_each_kind():
    def broken(rc):
        raise RuntimeError("synthetic export failure SECRET-EXPORT-TEXT")

    lanes = [LANE, *content_lanes(VISIT), Lane(id="labs", title="Synthetic labs", card=None, routes=[], export=broken)]
    harness = make_harness(lanes=lanes)
    try:
        ac = harness.login(consents=("store", "ai_processing", "swarm"))
        uid = ac.user["id"]
        kinds = {
            "readable": emit(uid, "visit", "visit", "Synthetic clinic: tiredness", "visit", "v1"),
            "not_a_record": emit(uid, "account", "account.created", "Account created", "user", uid),
            "ai_output": emit(uid, "swarm", "run", "Swarm review: an earlier question", "swarm_run", "sr_earlier"),
            "no_export": emit(uid, "genomics", "variant", "Synthetic variant note", "variant", "g1"),   # no such lane here
            "no_match": emit(uid, "visit", "visit", "Synthetic clinic: a visit since deleted", "visit", "v_gone"),
            "empty": emit(uid, "visit", "visit", "Synthetic clinic: an entry with nothing in it", "visit", "v_empty"),
            "lane_error": emit(uid, "labs", "panel", "Synthetic lab report", "labs_panel", "lp1"),
        }
        got = picker(ac)
        assert [str(e["id"]) for e in got["events"]] == [kinds["readable"]]
        assert (got["not_offered"], got["none_readable"]) == (6, False)
        # the picker's reasons, entry by entry
        events = tl.list(uid, limit=50)
        offered, missing = R.readable_events(uid, events)
        assert missing == {rid: reason for reason, rid in kinds.items() if reason != "readable"}
        assert set(missing.values()) <= set(S.NO_CONTENT_REASONS) and set(missing.values()) <= set(R.TITLE_ONLY_WORDS)
        # a run over every entry reads exactly what the picker offers, and gives the same reason for each other one
        ids = list(kinds.values())
        script_rounds(harness.fake_ai, kinds["readable"], readers=("historian", "visit"), lit=False)
        d = wait_run(ac, create_run(ac, QUESTION, ids).json()["data"]["run_id"])
        assert d["status"] == "held", d.get("error")
        assert {row["id"]: row["reason"] for row in d["content"]["title_only"]} == missing
        assert d["content"]["with_content"] == len(got["events"]) == 1
        assert "SECRET" not in str(d) and "SECRET" not in str(got)
        # an earlier Swarm run is left out even when it is released and its lane exports it
        assert S.SWARM_NOT_RECORDS["swarm"] == S.AI_OUTPUT and S.SWARM_NOT_RECORDS["account"] == S.NOT_A_RECORD
        # every other caller of the content source reads the cards it asks for, as before
        plain = S.LaneContentSource(lanes, lambda card: None)
        assert plain.not_records == {}
    finally:
        harness.close()


# ------------------------------------------------------------------ what is not offered is listed, by why
# A signed-in check on the stage: 44 of an account's 59 entries were not offered and the page said nothing
# of them. `unread` held only the entries the person can act on, and none of the 44 was one: 22 pointed at
# an item no longer stored (every study, document and visit of that account had been deleted), 15 were
# account and case activity and 7 were earlier AI reviews. `groups` lists every one, under its reason.
def mixed_harness():
    def broken(rc):
        raise RuntimeError("synthetic export failure SECRET-EXPORT-TEXT")

    lanes = [LANE, *content_lanes({**STUDIES, **DOCS}),
             Lane(id="labs", title="Synthetic labs", card=None, routes=[], export=broken)]
    return make_harness(lanes=lanes)


def group_counts(got):
    return [(g["reason"], g["count"]) for g in got["groups"]]


def test_every_entry_that_is_not_offered_is_in_a_group_with_its_reason_and_the_counts_add_up():
    harness = mixed_harness()
    try:
        ac = harness.login(consents=("store", "ai_processing", "swarm"))
        uid = ac.user["id"]
        offered = {
            "visit": emit(uid, "visit", "visit", "Synthetic clinic: tiredness", "visit", "v1"),
            "letter": emit(uid, "records", "document", "Document added: clinic-letter.pdf", "records_item", "d_read"),
            # offered with a note: they exist, and nothing in them was read
            "locked": emit(uid, "records", "document", "Document added: locked.pdf", "records_item", "d_failed"),
            "mr": emit(uid, "imaging", "study", "MR study uploaded — 13 series, 412 frames", "study", "st_mr", "2026-09-20"),
            "xr": emit(uid, "imaging", "study", "CR study uploaded — 1 series, 1 frames", "study", "st_xr", "2026-08-02"),
        }
        left_out = {
            "not_read": [emit(uid, "records", "document", "Document added: mri-report.pdf", "records_item", "d_unread")],
            "being_read": [emit(uid, "records", "document", "Document added: scan-2.pdf", "records_item", "d_being")],
            "empty": [emit(uid, "visit", "visit", "Synthetic clinic: an entry with nothing in it", "visit", "v_empty")],
            "lane_error": [emit(uid, "labs", "panel", "Synthetic lab report", "labs_panel", "lp1")],
            "no_export": [emit(uid, "genomics", "variant", "Synthetic variant note", "variant", "g1")],
            "no_match": [emit(uid, "visit", "visit", "Synthetic clinic: a visit since deleted", "visit", "v_gone"),
                         emit(uid, "imaging", "study", "CT study uploaded — 2 series, 1 frames", "study", "st_gone"),
                         emit(uid, "records", "document", "Document added: deleted.pdf", "records_item", "d_gone")],
            "ai_output": [emit(uid, "swarm", "run", "Swarm review: an earlier question", "swarm_run", "sr_1"),
                          emit(uid, "swarm", "run", "Swarm review: another question", "swarm_run", "sr_2")],
            "not_a_record": [emit(uid, "account", "account.created", "Account created", "user", uid),
                             emit(uid, "case", "created", "Case opened: synthetic", "case", "c1"),
                             emit(uid, "case", "note", "Case note added", "case", "c1")],
        }
        got = picker(ac)
        assert {str(e["id"]): e.get("note") for e in got["events"]} == {
            offered["visit"]: None, offered["letter"]: None, offered["locked"]: "could_not_read",
            offered["mr"]: "not_reviewed", offered["xr"]: "no_report"}
        # the groups: one per reason, the ones the person can act on first, each with its count and its entries
        assert group_counts(got) == [("not_read", 1), ("being_read", 1), ("empty", 1), ("lane_error", 1), ("no_export", 1),
                                     ("no_match", 3), ("ai_output", 2), ("not_a_record", 3)]
        assert [g["reason"] for g in got["groups"]] == [r for r in ROUTES.GROUP_ORDER if r in left_out]
        assert {g["reason"]: sorted(str(e["id"]) for e in g["entries"]) for g in got["groups"]} == {
            reason: sorted(ids) for reason, ids in left_out.items()}
        assert sum(g["count"] for g in got["groups"]) == got["not_offered"] == 13
        assert len(got["events"]) + got["not_offered"] == 18, "every entry of the timeline is offered or in a group"
        assert set(ROUTES.GROUP_ORDER) == set(S.NO_CONTENT_REASONS), "a group for every reason the reading can give"
        # an entry of a group says what it is and when, and nothing of where it is stored
        entry = got["groups"][0]["entries"][0]
        assert set(entry) == {"id", "title", "card", "kind", "occurred_at"}
        assert entry["title"] == "Document added: mri-report.pdf" and entry["card"] == "records"
        # the flat list of what the person can act on is still there, for a page that reads it
        assert sorted((str(e["id"]), e["reason"]) for e in got["unread"]) == sorted(
            [(left_out["not_read"][0], "not_read"), (left_out["being_read"][0], "being_read")])
        # a count of one in a title another card built: "1 frame", offered or not
        titles = {str(e["id"]): e["title"] for e in got["events"]}
        assert titles[offered["xr"]] == "CR study uploaded — 1 series, 1 frame"
        assert titles[offered["mr"]] == "MR study uploaded — 13 series, 412 frames"
        gone = {e["title"] for g in got["groups"] if g["reason"] == "no_match" for e in g["entries"]}
        assert "CT study uploaded — 2 series, 1 frame" in gone
        assert "SECRET" not in str(got) and not harness.fake_ai.calls, "no model is asked and no export error leaks"
        # filtered to one card, the groups are that card's
        r = ac.get("/api/swarm/records?limit=200&cards=records")
        assert group_counts(r.json()["data"]) == [("not_read", 1), ("being_read", 1), ("no_match", 1)]
    finally:
        harness.close()


def test_an_account_like_the_stages_has_nothing_to_act_on_and_still_every_entry_is_named():
    harness = mixed_harness()
    try:
        ac = harness.login(consents=("store", "ai_processing", "swarm"))
        uid = ac.user["id"]
        kept = emit(uid, "visit", "visit", "Synthetic clinic: tiredness", "visit", "v1")
        for n in range(22):   # studies, documents and visits whose item was since deleted
            card, ref_type = (("imaging", "study"), ("records", "records_item"), ("visit", "visit"))[n % 3]
            emit(uid, card, "study" if card == "imaging" else "document" if card == "records" else "visit",
                 f"Synthetic entry {n + 1}", ref_type, f"gone_{n}")
        for n in range(14):
            emit(uid, "case", "note", f"Case note {n + 1}", "case", "c1")
        emit(uid, "account", "account.created", "Account created", "user", uid)
        for n in range(7):
            emit(uid, "swarm", "run", f"Swarm review: question {n + 1}", "swarm_run", f"sr_{n}")
        got = picker(ac)
        assert [str(e["id"]) for e in got["events"]] == [kept]
        assert got["unread"] == [], "nothing here is something the person can act on: the old list was empty"
        assert got["not_offered"] == 44
        assert group_counts(got) == [("no_match", 22), ("ai_output", 7), ("not_a_record", 15)]
        assert [len(g["entries"]) for g in got["groups"]] == [22, 7, 15]
        # a long group carries its count and the first entries only
        for n in range(45):
            emit(uid, "visit", "visit", f"Synthetic deleted visit {n + 1}", "visit", f"more_{n}")
        got = picker(ac)
        stored = got["groups"][0]
        assert (stored["reason"], stored["count"], len(stored["entries"])) == ("no_match", 67, ROUTES.GROUP_SHOWN)
        assert ROUTES.GROUP_SHOWN == 60 and got["not_offered"] == 89
    finally:
        harness.close()


def test_a_count_of_one_in_a_built_title_reads_as_one_and_typed_words_are_left_alone():
    assert S.one_count("MR study uploaded — 1 series, 1 frames") == "MR study uploaded — 1 series, 1 frame"
    assert S.one_count("Lab report added: 1 results") == "Lab report added: 1 result"
    assert S.one_count("Report concordance checked (1 agreements, 1 disagreements)") == \
        "Report concordance checked (1 agreement, 1 disagreement)"
    assert S.one_count("1 studies, 1 entries") == "1 study, 1 entry"
    for same in ("CT study uploaded — 2 series, 11 frames", "MR study uploaded — 21 series, 21 frames", "Week 1 results",
                 "Round 1 notes from clinic", "Visit 1 documents", "0.1 records", "2026-10-1 results", ""):
        assert S.one_count(same) == same
    assert S.one_count(None) == ""


# ------------------------------------------------------------------ filing details alone are never content
# The first real review: a stored document that had never been read was offered and counted "with
# content" (its export row carried the file name, label, dates and status), the reviewers read 2,668
# characters of filing details, and the answer told the person to ask the hospital for a report that
# was already in their Records.
def doc_row(doc_id, name, **more):
    return {"id": doc_id, "doc_kind": "pdf", "mime": "application/pdf", "size": 48213, "sha256": "ab" * 32,
            "received_at": "2026-10-06T09:00:00Z", "filename": name, "label": "from the hospital portal",
            "ocr_status": "none", "ocr_job_id": None, "entered_by_name": "Synthetic Person", **more}


def text_parts(doc_id, *texts):
    return [{"document_id": doc_id, "part": f"{n} of {len(texts)}", "text": t} for n, t in enumerate(texts, 1)]


REPORT = "Synthetic record. MRI report: a 9 mm lesion of the distal radius with a sharp margin; no fracture."
DOCS = {"records": {"documents.json": [
    doc_row("d_read", "clinic-letter.pdf", kind_of_document="a clinic letter", document_date="2026-10-01", read_by="text",
            read_state="read", text_parts=text_parts("d_read", "Synthetic record. Clinic letter: ankle lump for six months.")),
    doc_row("d_unread", "mri-report.pdf"),
    doc_row("d_being", "scan-2.pdf", read_state="being read"),
    doc_row("d_empty", "blank-page.pdf", read_state="no text found"),
    doc_row("d_failed", "locked.pdf", read_state="could not be read"),
    doc_row("d_stored_only", "old.doc", not_read_because="This kind of file cannot be read."),
    doc_row("d_read_empty", "photo.pdf", read_state="read", kind_of_document="a picture", text_parts=[]),
], "items.json": [{"id": "it1", "kind": "allergy", "display": "Penicillin", "status": "active", "document_id": "d_unread"}]}}


def docs_harness():
    return make_harness(lanes=[LANE, *content_lanes(DOCS)])


def test_a_stored_document_is_content_only_through_the_text_read_out_of_it():
    records = [S.RecordSummary(id=str(n), card="records", kind="document", title=f"Document added: {ref}",
                               occurred_at="2026-10-06", ref_type="records_item", ref_id=ref)
               for n, ref in enumerate(("d_read", "d_unread", "d_being", "d_empty", "d_failed", "d_stored_only",
                                        "d_read_empty"), 1)]
    lanes = content_lanes(DOCS)
    strict = S.LaneContentSource(lanes, lambda card: None, S.WHOLE, S.SWARM_NOT_RECORDS, strict=True)
    blocks, missing = strict.read(records)
    assert "ankle lump for six months" in blocks["1"] and missing == {}
    # every other document has a block that says it exists and nothing else, and is listed as not read
    assert strict.exists == {"2": "not_read", "3": "being_read", "4": "no_text", "5": "could_not_read",
                             "6": "could_not_read", "7": "no_text"}
    assert blocks["2"].split("\n")[1:] == [
        "  · EXISTS, NOT READ (filing facts only; not evidence of what it says): a stored document named "
        "“mri-report.pdf”, received 2026-10-06, is in the person's Records.",
        "  · It has not been read yet, so nothing can be said from it about what it says."]
    for rid in strict.exists:
        assert S.EXISTS_MARK in blocks[rid] and "from the hospital portal" not in blocks[rid], "no filing label, no status"
        assert "ocr_status" not in blocks[rid] and "doc_kind" not in blocks[rid]
    # a confirmed entry that came from the unread document does not make the document itself readable
    assert "Penicillin" not in blocks["1"] and "Penicillin" not in blocks["2"]
    assert set(strict.exists.values()) <= set(S.ACTIONABLE_REASONS) <= set(S.NO_CONTENT_REASONS)
    assert set(S.NO_CONTENT_REASONS) == set(R.TITLE_ONLY_WORDS) and set(S.DOCUMENT_UNREAD) <= set(S.EXISTS_WORDS)
    # every other caller of the source reads what it read before
    assert len(S.LaneContentSource(lanes, lambda card: None).read(records)[0]) == 7


def test_filing_details_never_count_for_any_card():
    def item(**kw):
        return S.has_substance(kw, kw.pop("_card", ""))

    # a stored file counts only through text; dates, states, counts and sources never count
    assert not item(id="r1", filename="panel.pdf", status="parsed", kind="upload", n_facts=0, collected_at="2026-10-03",
                    panel="Metabolic panel", created="2026-10-03T08:00:00Z")
    assert item(id="r1", filename="panel.pdf", notes="Fasting sample.")
    assert item(fact_id="f1", report_id="r1", name="Sodium", value="140", unit="mmol/L")
    assert not item(id="x", status="active", kind="problem", source="manual", effective_dt="2024-03-01", reviewed=True)
    assert item(id="x", status="active", display="Asthma (synthetic)")
    assert item(id="m1", name="Metformin", dose="500 mg") and item(id="v1", reason="tiredness")
    assert not item(id="a1", blob_id="b1", mime="image/png", size=120, name="photo-of-letter.png")
    # an imaging study counts through a report, a note or a reviewed AI read, never through its description
    study = dict(id="st1", modality="MR", body_part="ANKLE", desc="MRI ANKLE W WO CONTRAST", study_date="2026-10-01",
                 series_count=13)
    assert not S.has_substance(study, "imaging")
    assert S.has_substance(dict(study, report_text="Radiologist report: ganglion cyst."), "imaging")
    assert S.has_substance({"id": "no1", "text": "my note"}, "imaging")
    draft = {"id": "ad1", "draft": {"findings": [{"finding": "x"}]}, "reviewed": False}
    assert not S.has_substance(draft, "imaging") and S.has_substance(dict(draft, reviewed=True), "imaging")

    def study_export(**more):
        return {"imaging": {"imaging/st1/study.json": dict(study, **more)}}

    rec = S.RecordSummary(id="1", card="imaging", kind="study", title="MR study uploaded", occurred_at="2026-10-01",
                          ref_type="study", ref_id="st1")
    note = S.RecordSummary(id="2", card="imaging", kind="note", title="my note", occurred_at="2026-10-01",
                           ref_type="study", ref_id="st1")

    def read(export, records=(rec,)):
        source = S.LaneContentSource(content_lanes(export), lambda card: None, S.WHOLE, strict=True)
        blocks, missing = source.read(list(records))
        read.exists = source.exists
        return blocks, missing

    # a study with nothing readable still exists: its block says what was done and that it was not read
    blocks, missing = read(study_export())
    assert missing == {} and read.exists == {"1": "no_report"}
    assert blocks["1"].split("\n")[1:] == [
        "  · EXISTS, NOT READ (facts about the study only; not evidence of any finding): an imaging study that has "
        "been done: MRI of the ANKLE, dated 2026-10-01, 13 series, described as “MRI ANKLE with and without CONTRAST”.",
        "  · No reviewed reading or report of this study is in BALM, so nothing can be said from it about what it shows."]
    blocks, missing = read(study_export(ai_drafts=[draft]))
    assert missing == {} and read.exists == {"1": "not_reviewed"} and S.STUDY_UNREAD in blocks["1"]
    assert "finding" not in blocks["1"].replace("not evidence of any finding", ""), "nothing of the unreviewed read"
    blocks, missing = read(study_export(report_text="Radiologist report: ganglion cyst."))
    assert list(blocks) == ["1"] and read.exists == {} and S.EXISTS_MARK not in blocks["1"]
    # the series the export lists are counted, with their pictures
    listed = {"imaging": {"imaging/st1/study.json": {"id": "st1", "modality": "CT", "study_date": "2026-09-01"},
                          "imaging/index.json": [{"id": "st1", "study_date": "2026-09-01", "series": [
                              {"series_uid": "1.2", "modality": "CT", "instances": 120, "desc": "AXIAL W CONTRAST"},
                              {"series_uid": "1.3", "modality": "CT", "instances": 80}]}]}}
    assert "CT, dated 2026-09-01, 2 series, 200 pictures, series: AXIAL with CONTRAST" in read(listed)[0]["1"]
    # the entry of a note that has since been deleted has nothing behind it, whatever else the study holds
    with_report = study_export(report_text="Radiologist report: ganglion cyst.")
    assert read(with_report, (rec, note))[1] == {"2": "no_match"}
    kept = {"imaging": {**with_report["imaging"], "imaging/st1/notes.json": [{"id": "no1", "text": "my note: tender"}]}}
    blocks, missing = read(kept, (rec, note))
    assert missing == {} and "ganglion cyst" not in blocks["2"]
    # picked next to its study the note sits under the study, and its own entry points there (the same item)
    assert "my note: tender" in blocks["1"] and "1 item already listed under record 1" in blocks["2"]
    assert "my note: tender" in read(kept, (note,))[0]["2"]
    # a lab report whose values were never read out
    labs = {"labs": {"labs.json": {"reports": [{"id": "r1", "filename": "panel.pdf", "status": "needs_review", "panel": "CMP",
                                               "n_facts": 0}], "facts": []}}}
    lab = S.RecordSummary(id="3", card="labs", kind="report_ingested", title="Lab report added", occurred_at="2026-10-03",
                          ref_type="labs_report", ref_id="r1")
    assert read(labs, (lab,))[1] == {"3": "empty"}


def test_two_studies_each_with_an_unreviewed_ai_read_carry_their_own_line_and_no_cross_reference():
    def study(n):
        return {"id": f"st{n}", "desc": "MRI", "report_text": f"Radiologist report number {n}.",
                "ai_drafts": [{"id": f"ad{n}", "draft": {"findings": [{"finding": "x"}]}, "reviewed": False}]}

    lanes = content_lanes({"imaging": {"imaging/st1/study.json": study(1), "imaging/st2/study.json": study(2)}})
    records = [S.RecordSummary(id=str(n), card="imaging", kind="study", title=f"Study {n}", occurred_at="2026-10-01",
                               ref_type="study", ref_id=f"st{n}") for n in (1, 2)]
    for source in (S.LaneContentSource(lanes, lambda card: None), S.LaneContentSource(lanes, lambda card: None, S.WHOLE, strict=True)):
        blocks, missing = source.read(records)
        assert missing == {}
        for n in ("1", "2"):
            assert blocks[n].count(S.UNREVIEWED_DRAFT_LINE) == 1, "each study says so itself"
            assert "already listed under record" not in blocks[n], "nothing points at the other study"


def test_the_first_real_review_again_an_unread_document_is_not_offered_not_counted_and_named_near_the_top():
    harness = docs_harness()
    try:
        ac = harness.login(consents=("store", "ai_processing", "swarm"))
        uid = ac.user["id"]
        read_id = emit(uid, "records", "document", "Document added: clinic-letter.pdf", "records_item", "d_read")
        unread_id = emit(uid, "records", "document", "Document added: mri-report.pdf", "records_item", "d_unread")
        being_id = emit(uid, "records", "document", "Document added: scan-2.pdf", "records_item", "d_being")
        got = picker(ac)
        assert [str(e["id"]) for e in got["events"]] == [read_id]
        assert {str(e["id"]): e["reason"] for e in got["unread"]} == {unread_id: "not_read", being_id: "being_read"}
        assert [e["title"] for e in got["unread"]] == ["Document added: scan-2.pdf", "Document added: mri-report.pdf"]
        # the same selection as on production: the read letter and the report that was never read
        script_rounds(harness.fake_ai, read_id, readers=("historian",), lit=False)
        run_id = create_run(ac, "What is the lump in my ankle?", [read_id, unread_id]).json()["data"]["run_id"]
        d = wait_run(ac, run_id)
        assert d["status"] == "held", d.get("error")
        content = d["content"]
        assert (content["records"], content["with_content"]) == (2, 1), "the unread document is not counted"
        assert content["title_only"] == [] and content["exists_only"] == [{"id": unread_id, "reason": "not_read"}]
        prompts = [c["messages"][1]["content"] for c in harness.fake_ai.calls]
        assert not any("filename: mri-report.pdf" in p for p in prompts), "the unread file's filing details are not read"
        block_chars = len([p for p in prompts if "ankle lump for six months" in p][0].split("Record content")[1])
        assert content["chars"] < block_chars and content["chars"] < 500, "only the letter's block is counted"
        referee = [c for c in harness.fake_ai.calls if c.get("purpose") == "swarm.referee"][0]["messages"][1]["content"]
        assert (f'Entries marked EXISTS, NOT READ: record {unread_id} "Document added: mri-report.pdf" (stored, but not '
                "read yet).") in referee
        assert "never advise arranging the scan or requesting the document" in referee
        # every reviewer that reads it is shown that it exists, and nothing of its filing details
        seat = [p for p in prompts if "EXISTS, NOT READ (filing facts only" in p]
        assert seat and all("a stored document named “mri-report.pdf”, received 2026-10-06, is in the person's Records" in p
                            for p in seat)
        # the answer says so before anything else
        assert d["synthesis"]["text"].startswith(
            'Not resolved — AI draft. This review did not read 1 of the 2 entries you chose: "Document added: '
            'mri-report.pdf" (stored, but not read yet). It is in your account already; nothing in this answer rests on '
            "it. ")
        assert ac.post(f"/api/swarm/runs/{run_id}/release").status_code == 200
        text = ac.get(f"/api/swarm/runs/{run_id}/export?format=txt").text
        html = ac.get(f"/api/swarm/runs/{run_id}/export?format=html").text
        for sheet in (text, html):
            at = sheet.index("mri-report.pdf")
            assert at < len(sheet) * 0.35, "named near the top of the sheet"
            assert "stored, but not read yet" in sheet
    finally:
        harness.close()


# ------------------------------------------------------------------ a study that was done is a fact (second real review)
# Both imaging studies of the real case were refused (no report, AI read not reviewed), so the reviewers never
# learned they existed; the answer said the scan had not been completed and advised arranging it.
STUDIES = {
    **VISIT,
    "imaging": {
        "imaging/st_mr/study.json": {"id": "st_mr", "modality": "MR", "body_part": "ANKLE", "study_date": "2026-09-20",
                                     "desc": "MRI ANKLE W WO CONTRAST", "series_count": 13, "instance_count": 412,
                                     "ai_drafts": [{"id": "ad_1", "reviewed": False,
                                                    "draft": {"findings": [{"finding": "INVENTED-UNREVIEWED-FINDING"}]}}]},
        "imaging/st_xr/study.json": {"id": "st_xr", "modality": "CR", "body_part": "ANKLE", "study_date": "2026-08-02",
                                     "desc": "XR ANKLE 3 VIEWS", "series_count": 1, "instance_count": 3},
    },
}


def test_studies_with_no_reading_are_offered_with_a_note_and_the_review_knows_they_were_done():
    harness = make_harness(lanes=[LANE, *content_lanes(STUDIES)])
    try:
        ac = harness.login(consents=("store", "ai_processing", "swarm"))
        uid = ac.user["id"]
        visit = emit(uid, "visit", "visit", "Synthetic clinic: tiredness", "visit", "v1")
        mr = emit(uid, "imaging", "study", "MR study uploaded", "study", "st_mr", "2026-09-20")
        xr = emit(uid, "imaging", "study", "X-ray study uploaded", "study", "st_xr", "2026-08-02")
        got = picker(ac)
        assert {str(e["id"]): e.get("note") for e in got["events"]} == {visit: None, mr: "not_reviewed", xr: "no_report"}
        assert got["unread"] == [] and got["not_offered"] == 0, "a study is offered, with a note; it is not refused"
        script_rounds(harness.fake_ai, visit, readers=("historian", "visit", "radiology"), lit=False)
        run_id = create_run(ac, "What is wrong with my ankle?", [visit, mr, xr]).json()["data"]["run_id"]
        d = wait_run(ac, run_id)
        assert d["status"] == "held", d.get("error")
        content = d["content"]
        assert (content["records"], content["with_content"], content["title_only"]) == (3, 1, [])
        assert content["exists_only"] == [{"id": mr, "reason": "not_reviewed"}, {"id": xr, "reason": "no_report"}]
        prompts = {c["purpose"]: c["messages"][1]["content"] for c in harness.fake_ai.calls}
        for purpose in ("swarm.agent.historian", "swarm.agent.radiology", "swarm.integrate", "swarm.check"):
            p = prompts[purpose]
            assert ("EXISTS, NOT READ (facts about the study only; not evidence of any finding): an imaging study that "
                    "has been done: MRI of the ANKLE, dated 2026-09-20, 13 series, 412 pictures, described as “MRI ANKLE "
                    "with and without CONTRAST”.") in p, purpose
            assert "X-ray of the ANKLE, dated 2026-08-02, 1 series, 3 pictures" in p
            assert "No reviewed reading or report of this study is in BALM" in p
            assert "INVENTED-UNREVIEWED-FINDING" not in p, "nothing of the unreviewed AI read"
            assert "Never say that it was not performed, not done or missing, and never advise arranging the scan" in p
            assert "Do not infer any finding from its description" in p
        assert "EXISTS, NOT READ" not in prompts["swarm.agent.visit"].split("Selected records")[0]
        referee = prompts["swarm.referee"]
        assert (f'Entries marked EXISTS, NOT READ: record {mr} "MR study uploaded" (done, but no reading on file); '
                f'record {xr} "X-ray study uploaded" (done, but no reading on file).') in referee
        assert "never advise arranging the scan or requesting the document" in referee
        assert "a reading of it (the radiologist's report of the study, or reading the document in Records) would settle" in referee
        assert "name the reading of it under gaps" in referee
        assert d["synthesis"]["text"].startswith(
            'Not resolved — AI draft. This review did not read 2 of the 3 entries you chose: "MR study uploaded" (done, '
            'but no reading on file); "X-ray study uploaded" (done, but no reading on file). They are in your account '
            "already; nothing in this answer rests on them. ")
        assert ac.post(f"/api/swarm/runs/{run_id}/release").status_code == 200
        text = ac.get(f"/api/swarm/runs/{run_id}/export?format=txt").text
        assert '"MR study uploaded" (20 September 2026): done, but no reading on file' in text
        assert text.index("done, but no reading on file") < text.index("APPENDIX")
        # studies alone are not something to answer from: the review does not start on them
        alone = wait_run(ac, create_run(ac, "What does my scan show?", [mr, xr]).json()["data"]["run_id"])
        assert (alone["status"], alone["error"]) == ("failed", "record contents could not be read")
        assert alone["content"]["exists_only"] and alone["content"]["with_content"] == 0
    finally:
        harness.close()


def test_what_the_reviewers_are_told_of_an_entry_that_only_exists():
    records = [S.RecordSummary(id="7", card="imaging", kind="study", title="MR  study\nuploaded", occurred_at="2026-09-20",
                               ref_type="study", ref_id="st_mr")]
    note = R.exists_note(records, [{"id": "7", "reason": "no_report"}, {"id": "404", "reason": "no_report"}])
    assert note.startswith('Entries marked EXISTS, NOT READ: record 7 "MR study uploaded" (done, but no reading on file). ')
    for must in ("a study listed this way has been done", "Never say that it was not performed, not done or missing",
                 "never advise arranging the scan or requesting the document", "Do not infer any finding",
                 "Say that it has not been read", "A claim may cite it only for the fact that it exists and when"):
        assert must in note, must
    assert R.exists_note(records, []) == "" and R.exists_note(records, None) == ""
    assert R.not_read_sentence(records, [], [{"id": "7", "reason": "could_not_read"}]) == (
        'This review did not read 1 of the 1 entries you chose: "MR study uploaded" (stored, but it could not be read). '
        "It is in your account already; nothing in this answer rests on it.")
