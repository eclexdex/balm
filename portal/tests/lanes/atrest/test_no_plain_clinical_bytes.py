"""Security review H5: no clinical fact is readable in the database file.

One synthetic account gets a distinctive marker in every clinical field of
every lane H5 covers (atrest_fixtures.populate, through the lanes' own routes). The
raw database file and its write-ahead log are then read as bytes: a marker
found there is a clinical fact in plain text. The same account is read back
through the routes, so a marker that is merely missing cannot pass.

Short values (a flag like "H", a kind of scan like "CT", a status like
"active") cannot be looked for as bytes: for those the old plain columns are
checked to be empty, row by row, against the list in atrest_classes.RETIRED.
"""
from __future__ import annotations

import io
import json
import time
import zipfile

import pytest

import atrest_classes as classes
from atrest_fixtures import (CASE_REF, DATES, HGB_DAYS, LAB_GROUP, NUMBERS, PAPER_ID, TRIAL, WORDS,
                             all_markers, populate, raw_database)

from balm.core import auth, crypto, db, jobs, totp


# ----------------------------------------------------------- the raw file
def test_no_marker_is_readable_in_the_database_file_or_its_log(estate):
    harness, ac, _ = estate
    files = raw_database(harness)
    assert "balm.db" in files and files["balm.db"], "there must be a database file to read"
    leaked = sorted(f"{name} in {fname}" for fname, data in files.items()
                    for name, marker in all_markers().items() if marker in data)
    assert leaked == [], "clinical values readable as plain bytes: " + ", ".join(leaked)


def test_digests_and_keys_made_from_the_record_are_not_readable_either(estate):
    """Two values BALM derives from what a person stored used to be plain: the
    hash of everything an Insights run read (unkeyed: a small record could be
    guessed and checked against it) and the key of a missing record (kind plus
    an unkeyed digest of what is missing)."""
    harness, ac, ids = estate
    assert len(ids["input_hash"]) == 64 and ":" in ids["gap_key"]
    for fname, data in raw_database(harness).items():
        assert ids["input_hash"].encode() not in data, f"the run's input hash is in {fname}"
        assert ids["gap_key"].encode() not in data, f"the gap key is in {fname}"
        assert ids["gap_key"].split(":", 1)[1].encode() not in data, f"the gap digest is in {fname}"


def test_the_file_is_still_clean_after_a_checkpoint(estate):
    """What sat in the write-ahead log is now in the main file: same answer."""
    harness, ac, _ = estate
    assert db.get_db().execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0
    files = raw_database(harness)
    leaked = sorted(f"{name} in {fname}" for fname, data in files.items()
                    for name, marker in all_markers().items() if marker in data)
    assert leaked == []


def test_old_plain_columns_hold_nothing(estate):
    """Every retired column of every row holds its blank (or the row's own id)."""
    harness, ac, _ = estate
    con = db.get_db()
    uid = ac.user["id"]
    seen = 0
    for (table, column), blank in classes.RETIRED.items():
        for row in con.execute(f"SELECT rowid AS _r, * FROM {table} WHERE user_id=?", (uid,)):
            seen += 1
            want = row["id"] if blank is classes.ROW_ID else blank
            assert row[column] == want, f"{table}.{column} holds a value (row {row['_r']})"
    assert seen >= 20, "the account must have rows in the covered tables"


def test_every_covered_table_has_a_row_to_look_at(estate):
    """The scan above means nothing for a table the account never wrote to."""
    harness, ac, _ = estate
    con = db.get_db()
    uid = ac.user["id"]
    for table in ("visit_visits", "visit_followups", "visit_attachments", "meds_list",
                  "meds_adherence", "records_items", "records_documents", "labs_reports",
                  "labs_facts", "imaging_studies", "imaging_series", "imaging_instances",
                  "imaging_notes", "genomics_files", "genomics_variants", "genomics_rna_sets",
                  "genomics_comparisons", "trials_saved", "timeline_events",
                  "insights_runs", "insights_flags", "insights_explains", "watch_items",
                  "watch_events", "advocacy_requests", "advocacy_items", "advocacy_letters",
                  "advocacy_log", "library_items", "case_links"):
        n = con.execute(f"SELECT COUNT(*) FROM {table} WHERE user_id=?", (uid,)).fetchone()[0]
        assert n >= 1, f"{table} has no row for the synthetic account"


def test_what_a_timeline_entry_points_at_is_plain_only_for_an_id_balm_minted(estate):
    """Which trial or paper a person saved is in their timeline entries: a
    trial number and a paper's id are sealed there; a row id stays a column."""
    from balm.core import timeline

    harness, ac, ids = estate
    con = db.get_db()
    uid = ac.user["id"]
    rows = con.execute("SELECT card, ref_type, ref_id, ref_enc FROM timeline_events WHERE user_id=?",
                       (uid,)).fetchall()
    assert rows and all(r["ref_id"] == "" or timeline.is_minted(r["ref_id"]) for r in rows)
    sealed = {(r["card"], r["ref_type"]) for r in rows if r["ref_enc"] is not None}
    assert {("trials", "trial"), ("library", "doc")} <= sealed
    assert all(r["ref_id"] == "" for r in rows if r["ref_enc"] is not None)
    for r in rows:
        if r["ref_enc"] is not None:
            assert PAPER_ID.encode() not in bytes(r["ref_enc"])
            assert TRIAL["nct_id"].encode() not in bytes(r["ref_enc"])
    # the person still gets the reference, and the card still finds its entries by it
    mine = {(e["card"], e["ref_id"]) for e in timeline.list(uid, limit=1000)}
    assert {("trials", TRIAL["nct_id"]), ("library", PAPER_ID), ("visit", ids["visit"])} <= mine
    probe = harness.login("member")
    populate(harness, probe)
    assert timeline.remove(probe.user["id"], card="library", ref_type="doc", ref_id=PAPER_ID) >= 1
    assert timeline.remove(probe.user["id"], card="trials", ref_type="trial", ref_id="NCT00000000") == 0
    left = {(e["card"], e["ref_id"]) for e in timeline.list(probe.user["id"], limit=1000)}
    assert ("library", PAPER_ID) not in left and ("trials", TRIAL["nct_id"]) in left
    assert timeline.remove(probe.user["id"], card="trials", ref_type="trial", ref_id=TRIAL["nct_id"]) == 1
    with pytest.raises(Exception, match="timeline_sealed_required"):
        con.execute("INSERT INTO timeline_events(user_id, card, kind, occurred_at, title_enc, ref_type,"
                    " ref_id, created) VALUES(?, 'trials', 'saved', '', x'00', 'trial', 'NCT01234567', '')",
                    (uid,))


def test_a_stored_files_type_comes_from_its_bytes_never_from_the_browser(estate):
    """blobs.mime is a plain column: it holds one of a fixed set of types
    worked out from the file's bytes, not the text a client sent."""
    from balm.core import docread

    harness, ac, ids = estate
    con = db.get_db()
    fixed = {mime for _family, mime, _name in docread.KINDS.values()} | {
        "application/dicom", "image/png", "application/json", "application/zip", "audio/wav"}
    stored = {r["kind"]: r["mime"] for r in con.execute(
        "SELECT kind, mime FROM blobs WHERE user_id=?", (ac.user["id"],))}
    assert {"labs_report", "genomics", "visit", "records_doc", "dicom"} <= set(stored)
    assert set(stored.values()) <= fixed, f"types outside the fixed set: {set(stored.values()) - fixed}"
    assert con.execute("SELECT mime FROM blobs WHERE id=?", (ids["labs_blob"],)).fetchone()[0] == "text/csv"
    assert WORDS["upload.declared_type"] not in set(stored.values())


# ------------------------------------------------ and it all reads back
def _data(r):
    assert r.status_code == 200, r.text
    return r.json()["data"]


def test_the_person_still_reads_everything_back(estate):
    harness, ac, ids = estate
    visit = _data(ac.get(f"/api/visit/visits/{ids['visit']}"))
    assert json.dumps(visit).count(DATES["visit.visit_date"]) >= 1
    for k in ("visit.facility", "visit.provider", "visit.reason", "visit.summary",
              "visit.followup"):
        assert WORDS[k] in json.dumps(visit), k
    assert DATES["visit.due"] in json.dumps(visit)

    med = _data(ac.get(f"/api/meds/meds/{ids['med']}"))["med"]
    assert (med["name"], med["code"], med["start_day"], med["end_day"]) == (
        WORDS["meds.name"], NUMBERS["meds.code"], DATES["meds.start_day"], DATES["meds.end_day"])
    marks = _data(ac.get("/api/meds/adherence?from=1965-08-01&to=1965-08-31"))
    assert DATES["meds.checkin"] in json.dumps(marks)

    item = _data(ac.get(f"/api/records/items/{ids['item']}"))["item"]
    assert (item["code"], item["code_system"], item["status"], item["effective_dt"]) == (
        NUMBERS["records.code"], "snomed", "remission", DATES["records.effective_dt"])
    assert item["display"] == WORDS["records.display"]

    report = _data(ac.get(f"/api/labs/reports/{ids['report']}"))
    by_group = {f["group"]: f for f in report["facts"]}
    assert by_group[LAB_GROUP]["flag"] == "H"
    assert by_group[LAB_GROUP]["collected"] == DATES["labs.collected"]
    series = _data(ac.get(f"/api/labs/analytes/{LAB_GROUP}"))   # found by the keyed tag
    assert DATES["labs.collected"] in json.dumps(series)
    results = _data(ac.get("/api/labs/results"))
    assert LAB_GROUP in json.dumps(results)

    study = _data(ac.get(f"/api/imaging/studies/{ids['study']}"))
    assert study["study_uid"] == NUMBERS["imaging.study_uid"]
    assert study["study_date"] == DATES["imaging.study_date"]
    assert study["body_part"] == WORDS["imaging.body_part"] and study["modalities"] == ["CT"]
    assert study["series"][0]["series_uid"] == NUMBERS["imaging.series_uid"]
    assert study["series"][0]["modality"] == "CT"
    assert study["notes"][0]["text"] == WORDS["imaging.note"]

    saved = _data(ac.get("/api/trials/saved"))
    assert WORDS["trials.note"] in json.dumps(saved) and TRIAL["nct_id"] in json.dumps(saved)

    events = _data(ac.get("/api/timeline/events?limit=200"))
    when = {e["occurred_at"][:10] for e in events["events"]}
    for k in ("visit.visit_date", "visit.due", "meds.start_day", "records.effective_dt",
              "labs.collected", "imaging.study_date", "watch.done_date", "advocacy.sent_on"):
        assert DATES[k] in when, f"the timeline lost the date of {k}"

    item = _data(ac.get(f"/api/watch/items/{ids['watch_item']}"))["item"]
    assert (item["category"], item["anchor_date"], item["last_done"]) == (
        "lab", DATES["watch.anchor_date"], DATES["watch.done_date"])
    assert item["snoozed_until"] and item["title"] == WORDS["watch.title"]
    listed = _data(ac.get("/api/watch/items?category=lab"))["items"]
    assert [i["id"] for i in listed] == [ids["watch_item"]]
    assert _data(ac.get("/api/watch/items?category=imaging"))["items"] == []

    req = _data(ac.get(f"/api/advocacy/requests/{ids['request']}"))["request"]
    assert (req["sent_on"], req["delivered_on"], req["due_on"], req["closed_on"], req["status"]) == (
        DATES["advocacy.sent_on"], DATES["advocacy.delivered_on"], DATES["advocacy.due_on"],
        DATES["advocacy.received_on"], "received")
    record = req["items"][0]
    assert (record["key"], record["kind"], record["date"], record["received_on"]) == (
        ids["gap_key"], "manual", DATES["advocacy.record_date"], DATES["advocacy.received_on"])
    assert DATES["advocacy.note_on"] in {h["day"] for h in req["history"]}
    assert req["letters"] and req["letters"][0]["letter_date"] == ids["today"]

    flags = _data(ac.get("/api/insights/flags"))["flags"]
    assert flags and {f["kind"] for f in flags} <= {"sigma", "range_persist"} and flags[0]["group"] == "hgb"
    notes = _data(ac.get("/api/insights/explains/hgb"))["explains"]
    assert notes and notes[0]["group"] == "hgb" and notes[0]["text"] == WORDS["insights.note"]
    assert _data(ac.get("/api/insights/explains/glu_serum"))["explains"] == []
    assert _data(ac.get("/api/insights/overview"))["latest_run"]["input_hash"] == ids["input_hash"]

    papers = _data(ac.get("/api/library/items"))["items"]
    assert [p["doc_id"] for p in papers] == [PAPER_ID]
    again = ac.post("/api/library/items", json={
        "doc_id": PAPER_ID, "title": "Synthetic study", "journal": "Journal of Tests", "year": 2026,
        "authors": "Ada Synthetic", "tags": [], "snippet": "synthetic", "score": 0.9})
    assert again.status_code == 400 and "already saved" in again.text, \
        "the keyed tag still refuses a second copy of the same paper"
    assert len(_data(ac.get("/api/library/items"))["items"]) == 1

    links = _data(ac.get(f"/api/case/cases/{ids['case']}/links"))["links"]
    assert [(link["kind"], link["ref_id"], link["label"]) for link in links] == [
        ("library", CASE_REF, WORDS["case.link_label"])]


def test_a_second_copy_of_a_picture_is_still_recognised(estate):
    """The UIDs are sealed; the keyed tag is what refuses a duplicate now."""
    from atrest_fixtures import marker_dicom, _ok, _wait

    harness, ac, ids = estate
    up = _ok(ac.upload("/api/imaging/upload", [("file", ("again.dcm", marker_dicom(),
                                                          "application/dicom"))]))
    if up.get("job_id"):
        _wait(ac, f"/api/imaging/jobs/{up['job_id']}")
    studies = _data(ac.get("/api/imaging/studies"))["studies"]
    assert len(studies) == 1 and studies[0]["instance_count"] == 1
    con = db.get_db()
    assert con.execute("SELECT COUNT(*) FROM imaging_instances WHERE user_id=?",
                       (ac.user["id"],)).fetchone()[0] == 1


def test_a_second_mark_for_the_same_day_is_still_one_mark(estate):
    harness, ac, ids = estate
    r = ac.post(f"/api/meds/meds/{ids['med']}/checkin", json={"day": DATES["meds.checkin"]})
    assert r.status_code == 200, r.text
    assert db.get_db().execute("SELECT COUNT(*) FROM meds_adherence WHERE user_id=?",
                               (ac.user["id"],)).fetchone()[0] == 2   # the old day and today


# ------------------------------------------------------------- the export
def _export_zip(harness, ac) -> zipfile.ZipFile:
    job_id = _data_any(ac.post("/api/account/export", json={}))["job_id"]
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        job = jobs.get(job_id, ac.user["id"])
        if job.status == "done":
            break
        assert job.status != "failed", job.error
        time.sleep(0.05)
    r = ac.get(f"/api/account/export/{job_id}")
    assert r.status_code == 200, r.text
    return zipfile.ZipFile(io.BytesIO(r.content))


def _data_any(r):
    assert r.status_code in (200, 201, 202), r.text
    return r.json()["data"]


def test_the_account_export_still_carries_every_value(estate):
    """What is sealed at rest is all there, readable, in the person's export."""
    harness, ac, ids = estate
    zf = _export_zip(harness, ac)
    names = zf.namelist()
    assert not [n for n in names if n.endswith("ERROR.txt")], names
    text = {n: zf.read(n).decode("utf-8", "replace") for n in names
            if n.endswith((".json", ".txt", ".csv"))}
    whole = "\n".join(text.values())
    missing = [k for k, v in {**WORDS, **DATES, **NUMBERS}.items()
               if v not in whole
               # never part of a lane's export files (the files themselves are
               # under blobs/; a series' description and a picture's own UID are
               # not listed by the imaging export): unchanged by H5
               and k not in ("visit.attachment_body", "records.text", "genomics.rsid",
                             "genomics.rna_sample", "imaging.series_desc",
                             "imaging.sop_uid", "upload.declared_type")]
    assert missing == [], f"the export lost: {missing}"
    # every "taken" mark, however old (the export used to carry 30 days)
    assert ids["today"] in text["meds/adherence.csv"]
    assert DATES["meds.checkin"] in text["meds/adherence.csv"]
    lane = lambda prefix: "\n".join(v for n, v in text.items() if n.startswith(prefix))
    assert DATES["visit.visit_date"] in lane("visit/") and DATES["visit.due"] in lane("visit/")
    for k in ("meds.start_day", "meds.end_day", "meds.checkin"):
        assert DATES[k] in lane("meds/"), k
    for v in (NUMBERS["records.code"], "remission", DATES["records.effective_dt"]):
        assert v in lane("records/"), v
    assert DATES["labs.collected"] in lane("labs/") and LAB_GROUP in lane("labs/")
    for v in (NUMBERS["imaging.study_uid"], NUMBERS["imaging.series_uid"],
              DATES["imaging.study_date"]):
        assert v in lane("imaging/"), v
    timeline = json.loads(text["timeline.json"])
    assert {DATES["visit.visit_date"], DATES["labs.collected"]} <= {
        e["occurred_at"][:10] for e in timeline}


# ------------------------------------------------------------- deletion
def test_deleting_the_account_removes_every_row_and_the_keys(harness):
    """Own account (the shared one is still needed by the other tests)."""
    ac = harness.login("member")
    uid = ac.user["id"]
    populate(harness, ac)
    con = db.get_db()
    covered = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")
               if r[0].startswith(classes.COVERED_PREFIXES) or r[0] in classes.COVERED_TABLES]
    owned = [t for t in covered
             if "user_id" in {c[1] for c in con.execute(f"PRAGMA table_info({t})")}]
    assert {"labs_secrets", "meds_secrets", "imaging_secrets", "genomics_secrets",
            "timeline_events"} <= set(owned)
    assert sum(con.execute(f"SELECT COUNT(*) FROM {t} WHERE user_id=?", (uid,)).fetchone()[0]
               for t in owned) >= 20
    factor = totp.generate_secret()  # a disposable synthetic factor
    auth.set_totp_secret(uid, factor)
    r = ac.post("/api/account/delete", json={
        "password": "correct-horse-battery-9", "code": totp.totp_at(factor, int(time.time()))})
    assert r.status_code == 200 and r.json()["data"]["deleted"] is True, r.text
    left = {t: con.execute(f"SELECT COUNT(*) FROM {t} WHERE user_id=?", (uid,)).fetchone()[0]
            for t in owned}
    assert {t: n for t, n in left.items() if n} == {}, "rows survived the deletion"
    assert con.execute("SELECT COUNT(*) FROM blobs WHERE user_id=?", (uid,)).fetchone()[0] == 0
    assert not crypto.keyring.has_key(uid)
    with pytest.raises(crypto.KeyShredded):
        crypto.keyring.existing(uid)
