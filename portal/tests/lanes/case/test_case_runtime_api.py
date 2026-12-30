"""The case runtime through the API, on the full application (every lane):
the case reads the other cards, moves its steps, notices new data, offers
the re-run of the affected steps, and writes its own sheet. Synthetic data
only; the one model call (the optional wording pass) is scripted."""
from __future__ import annotations

import json
import time

import pytest

from balm.core import audit as audit_mod
from balm.core import consent as consent_mod
from balm.core import db as db_mod
from balm.core.crypto import keyring
from balm.lanes import load_lanes
from balm.lanes.case import engine, wording
from balm.testing import make_harness

LONG_AGO = "2026-01-01T00:00:00+00:00"


@pytest.fixture()
def full():
    h = make_harness(lanes=load_lanes())
    yield h
    h.close()


@pytest.fixture()
def member(full):
    return full.login("member")


def d(r, status=200):
    assert r.status_code == status, (r.status_code, r.text[:600])
    return r.json()["data"]


def patch(ac, path, body):
    return ac._c.patch(path, json=body, headers=ac._headers())


def store_for(ac) -> engine.Store:
    uid = ac.user["id"]
    return engine.Store(uid, db_mod.get_db(), keyring.for_user(uid))


# ----------------------------------------------------- synthetic records
def add_lab(ac, day="2026-09-08", glucose="112") -> str:
    out = d(ac.post("/api/labs/manual", json={
        "collected_at": day, "panel": "Metabolic Panel",
        "rows": [{"name": "Glucose", "value": glucose, "unit": "mg/dL", "range": "70-99"},
                 {"name": "Sodium", "value": "140", "unit": "mmol/L", "range": "135-145"}]}), 201)
    return out["report_id"]


def add_visit(ac, day="2026-09-14") -> str:
    return d(ac.post("/api/visit/visits", json={
        "visit_date": day, "facility": "Synthetic Clinic", "provider": "Synthetic Clinician",
        "reason": "Cough for three weeks", "summary": "Diet advice given."}))["visit"]["id"]


def add_med(ac) -> str:
    return d(ac.post("/api/meds/meds", json={
        "name": "Metformin", "dose": "500 mg", "route": "oral",
        "schedule": "1 tablet with the evening meal", "start_day": "2026-09-15"}))["med"]["id"]


def needs_check(ac, report_id: str) -> str:
    """Put one value of a report in the person's confirm queue (as a reading
    disagreement would)."""
    from balm.lanes.labs.engine import store as labs
    uid = ac.user["id"]
    con, key = db_mod.get_db(), keyring.for_user(uid)
    sf = next(f for f in labs.facts_for_report(con, key, uid, report_id) if f.fact.name == "Glucose")
    sf.fact.needs_confirm = True
    labs.update_fact(con, key, uid, sf.id, sf.fact, "auto")
    with db_mod.tx(con):
        con.execute("UPDATE labs_facts SET needs_confirm=1 WHERE id=?", (sf.id,))
    return sf.id


def synthetic_dicom() -> bytes:
    """One invented 64 x 64 radiograph (a bright square on a dark field)."""
    import io
    import numpy as np
    from pydicom.dataset import Dataset, FileMetaDataset
    from pydicom.uid import ExplicitVRLittleEndian, generate_uid

    img = np.full((64, 64), 200, dtype=np.uint16)
    img[20:44, 20:44] = 2400
    sop_class, sop_uid = "1.2.840.10008.5.1.4.1.1.1", generate_uid(prefix="2.25.9100.")
    ds = Dataset()
    ds.file_meta = FileMetaDataset()
    ds.file_meta.MediaStorageSOPClassUID = sop_class
    ds.file_meta.MediaStorageSOPInstanceUID = sop_uid
    ds.file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds.SOPClassUID, ds.SOPInstanceUID = sop_class, sop_uid
    ds.StudyInstanceUID = generate_uid(prefix="2.25.9200.")
    ds.SeriesInstanceUID = generate_uid(prefix="2.25.9300.")
    ds.Modality, ds.StudyDate, ds.SeriesDate = "CR", "20260910", "20260910"
    ds.BodyPartExamined, ds.ViewPosition = "CHEST", "PA"
    ds.StudyDescription = "Synthetic chest radiograph"
    ds.PatientName, ds.PatientID, ds.PatientBirthDate = "SYNTHETIC^CASE", "SYN-CASE", ""
    ds.SeriesNumber, ds.InstanceNumber = 1, 1
    ds.Rows, ds.Columns = 64, 64
    ds.PhotometricInterpretation, ds.SamplesPerPixel = "MONOCHROME2", 1
    ds.BitsAllocated, ds.BitsStored, ds.HighBit, ds.PixelRepresentation = 16, 16, 15, 0
    ds.PixelData = img.tobytes()
    buf = io.BytesIO()
    ds.save_as(buf, enforce_file_format=True)
    return buf.getvalue()


def add_study(full, ac, *, reviewed: bool | None = None) -> str:
    """One synthetic picture, indexed by the imaging lane's own store; an AI
    read is stored with it when `reviewed` is True or False."""
    from balm.lanes.imaging.engine import store as imaging
    uid = ac.user["id"]
    key = keyring.for_user(uid)
    out = imaging.index_file(uid, key, full.app.state.blobs, synthetic_dicom(), "synthetic.dcm")
    assert out["status"] == "ok", out
    if reviewed is not None:
        draft = imaging.save_draft(uid, key, out["study_id"], {"findings": [
            {"region": "lower zone", "finding": "a rounded opacity about 3 cm across", "basis": "both"}]},
            "synthetic-vision")
        if reviewed:
            imaging.mark_draft_reviewed(uid, draft["id"])
    return out["study_id"]


def add_run(ac, records: list[dict], *, status="released", papers=0) -> str:
    """A Swarm review row made with the Swarm lane's own store (no model)."""
    from balm.lanes.swarm.engine import store as swarm
    uid = ac.user["id"]
    rid = swarm.new_run(uid, question="Is my sugar going up?", records=records, job_id=None)
    payload = swarm.get(uid, rid)
    body = {k: payload[k] for k in ("question", "records", "roster", "claims", "groups", "dropped")}
    body["lit_hits"] = [{"pmid": f"9{i}", "title": "Synthetic paper", "year": 2024} for i in range(papers)]
    body["synthesis"] = {"text": "Not resolved — AI draft. The glucose value rose between the two results.",
                         "points": ["Glucose was above its range on both tests."],
                         "questions": ["Should the test be repeated?"]}
    swarm.update_payload(uid, rid, body)
    if status in ("held", "released"):
        swarm.set_status(uid, rid, "held")
    if status == "released":
        swarm.set_status(uid, rid, "released", released=True)
    if status == "failed":
        swarm.set_status(uid, rid, "failed", error="synthetic")
    return rid


def events_for(ac, refs: list[str]) -> list[dict]:
    """The timeline events of the given record refs, as a Swarm run lists them."""
    events = d(ac.get("/api/swarm/records"))["events"]
    out = []
    for ref in refs:
        card, ref_id = ref.split(":", 1)
        e = next(e for e in events if e["card"] == card and e["ref_id"] == ref_id)
        out.append({"id": str(e["id"]), "card": card, "kind": e["kind"], "title": e["title"],
                    "occurred_at": e["occurred_at"], "ref_type": e["ref_type"], "ref_id": ref_id})
    return out


def new_case(ac, title="Is my sugar going up?") -> str:
    return d(ac.post("/api/case/cases", json={"title": title, "condition": "prediabetes"}))["case"]["id"]


def case_of(ac, cid) -> dict:
    return d(ac.get(f"/api/case/cases/{cid}"))


def step(det, n) -> dict:
    return next(s for s in det["runtime"]["steps"] if s["n"] == n)


def words(items) -> str:
    return " | ".join(i["text"] for i in items)


def backdate(ac, cid, *, released: bool = False) -> None:
    """Make the case, and what was done in it, older than what arrives next
    (timestamps have one-second resolution; a test cannot wait)."""
    con = db_mod.get_db()
    store = store_for(ac)
    state = store.state(cid)
    changes = {"reviewed_at": LONG_AGO if state["reviewed_at"] else ""}
    if state["plan"]:
        changes["plan"] = dict(state["plan"], approved_at=LONG_AGO)
    store.save_state(cid, changes)
    with db_mod.tx(con):
        con.execute("UPDATE case_cases SET created=? WHERE id=?", (LONG_AGO, cid))
        con.execute("UPDATE case_links SET created=? WHERE case_id=?", (LONG_AGO, cid))
        if released:
            con.execute("UPDATE case_sheets SET released_at=? WHERE case_id=?"
                        " AND released_at IS NOT NULL", ("2026-01-02T00:00:00+00:00", cid))


def with_records(ac):
    """A case that links two lab reports and a visit. Returns (case id, refs)."""
    r1, r2, v = add_lab(ac, "2026-06-02", "104"), add_lab(ac, "2026-09-08", "112"), add_visit(ac)
    add_med(ac)
    cid = new_case(ac)
    refs = [f"labs:{r1}", f"labs:{r2}", f"visit:{v}"]
    assert d(ac.post(f"/api/case/cases/{cid}/records", json={"add": refs}))["added"] == 3
    return cid, refs


# ------------------------------------------------------------ reading a case
def test_opening_a_case_evaluates_it_and_writes_nothing(full, member):
    add_lab(member)
    cid = new_case(member)
    con = db_mod.get_db()

    def footprint():
        rows = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                for t in ("case_cases", "case_steps", "case_links", "case_notes",
                          "case_sheets", "timeline_events", "audit_log", "swarm_runs", "jobs")}
        rows["case"] = tuple(con.execute("SELECT * FROM case_cases WHERE id=?", (cid,)).fetchone())
        return rows

    before = footprint()
    first, second = case_of(member, cid), case_of(member, cid)
    assert footprint() == before, "reading a case leaves no trace: no row, no audit entry, no job"
    assert first == second, "the same state reads the same twice"
    rt = first["runtime"]
    assert [s["status"] for s in rt["steps"]] == ["not_started"] * 9
    assert rt["cards"] == {c: "ok" for c in ("labs", "imaging", "records", "visit", "meds", "advocacy", "insights")}
    assert [o["label"] for o in rt["records"]["others"]] == ["Metabolic Panel"]
    assert first["current_step"] == 1 and first["history"] == []
    assert full.fake_ai.calls == []


# ------------------------------------------- where a case stands, on the list and the tile
def listed(ac) -> dict:
    return {c["id"]: c for c in d(ac.get("/api/case/cases"))["cases"]}


def tile(ac) -> dict:
    return next(c for c in d(ac.get("/api/home/cards"))["cards"] if c["kind"] == "case")


def test_the_list_says_where_each_case_stands_by_the_runtimes_own_reading(full, member):
    empty = new_case(member, "A case with nothing in it yet")
    cid, refs = with_records(member)
    d(member.post(f"/api/case/cases/{cid}/plan", json={"refs": sorted(refs)}))
    got = listed(member)
    for case_id in (empty, cid):
        rt = case_of(member, case_id)["runtime"]
        st = got[case_id]["standing"]
        assert st["headline"] == rt["standing"]["headline"] and st["detail"] == rt["standing"]["detail"]
        assert st["done"] == rt["standing"]["done"] and st["step"] == rt["current_step"]
        assert st["step_title"] == engine.STEPS[rt["current_step"] - 1]["title"]
        assert st["next"] == rt["next"]["text"], "the one next thing, in the runtime's words"
        assert set(st) == {"headline", "detail", "done", "step", "step_title", "next"}
    assert got[empty]["standing"]["step"] == 1 and got[empty]["standing"]["headline"] == "Step 1 of 9: Add records."
    assert got[empty]["standing"]["next"] and got[cid]["standing"]["next"]
    assert got[cid]["standing"]["next"] != got[empty]["standing"]["next"], "each case has its own next thing"
    # the list follows the case: a step the person marks done moves the standing on
    d(member.post(f"/api/case/cases/{empty}/steps/1", json={"state": "done"}))
    moved = listed(member)[empty]["standing"]
    assert moved["step"] == 2 and moved["step_title"] == "Approve the reading plan" and moved["done"] == 1
    assert moved["headline"] == "Step 2 of 9: Approve the plan."
    # every other field of a listed case is as it was
    assert {k for k in got[cid] if k != "standing"} == set(d(member.post(
        "/api/case/cases", json={"title": "Synthetic shape check"}))["case"])


def test_a_case_that_cannot_move_carries_fixed_words_and_no_other_card_is_read_for_it(full, member, monkeypatch):
    from balm.lanes.case import sources as sources_mod
    halted, closed = new_case(member, "Halted synthetic case"), new_case(member, "Closed synthetic case")
    d(member.post(f"/api/case/cases/{halted}/status", json={"status": "halted", "reason": "waiting"}))
    d(member.post(f"/api/case/cases/{closed}/status", json={"status": "closed"}))
    reads = []
    real = sources_mod.shared_world
    monkeypatch.setattr(sources_mod, "shared_world", lambda rc, today: reads.append(today) or real(rc, today))
    got = listed(member)
    assert reads == [], "nothing is read from the other cards for a case that cannot move"
    assert got[halted]["standing"] == {
        "headline": "This case is halted.", "done": None, "step": None, "step_title": "", "next": "",
        "detail": "Nothing can be added, changed or shared until you resume it."}
    assert got[closed]["standing"]["headline"] == "This case is closed." and got[closed]["standing"]["next"] == ""
    # with cases that can move, the other cards are read once for the whole list
    moving = [new_case(member, f"Synthetic case {n}") for n in range(3)]
    got = listed(member)
    assert len(reads) == 1
    assert all(got[c]["standing"]["step"] == 1 for c in moving)
    # the tile names no case when none can move
    for c in moving:
        d(member.post(f"/api/case/cases/{c}/status", json={"status": "closed"}))
    labels = [r["label"] for r in tile(member)["rows"]]
    assert labels == ["Cases", "Halted", "Waiting on you", "Sheets shared", "Last activity"]


def test_the_home_tile_says_where_the_case_stands_and_what_is_next(full, member):
    old = new_case(member, "An older synthetic case")
    with db_mod.tx() as con:
        con.execute("UPDATE case_cases SET updated=? WHERE id=?", (LONG_AGO, old))
    cid, _refs = with_records(member)
    rt = case_of(member, cid)["runtime"]
    card = tile(member)
    rows = {r["label"]: r for r in card["rows"]}
    assert [r["label"] for r in card["rows"]] == ["Cases", "Where it stands", "Next", "Halted", "Waiting on you",
                                                  "Last activity"], "six rows: the home shows no more"
    assert rows["Where it stands"] == {
        "label": "Where it stands", "hint": "“Is my sugar going up?”",
        "value": f"Step {rt['current_step']} of 9: {engine.STEPS[rt['current_step'] - 1]['title']}"}
    from balm.lanes.case import routes as routes_mod
    assert rows["Next"] == {"label": "Next", "value": routes_mod._cut(rt["next"]["text"], 120)}
    assert rows["Next"]["value"][:40] == rt["next"]["text"][:40]
    assert rows["Cases"] == {"label": "Cases", "value": "2", "hint": "2 active"}
    assert card["error"] is None
    for row in card["rows"]:
        assert set(row) <= {"label", "value", "hint"}
    # a long next thing is cut visibly, and a long title too
    assert (routes_mod.NEXT_CHARS, routes_mod.TILE_NEXT_CHARS, routes_mod.STANDING_CAP) == (220, 120, 12)
    assert routes_mod._cut("  two   words ", 20) == "two words"
    long = "Read the 14 lab reports linked to this case, one after another. " * 5
    assert routes_mod._cut(long, 120) == long[:120].rstrip(" .,;:") + "…" and len(routes_mod._cut(long, 120)) <= 121
    wordy = new_case(member, "A synthetic case with a title that runs on well past sixty characters in all")
    with db_mod.tx() as con:      # timestamps have one-second resolution: make the new case plainly the newest
        con.execute("UPDATE case_cases SET updated=? WHERE id<>?", (LONG_AGO, wordy))
    hint = {r["label"]: r for r in tile(member)["rows"]}["Where it stands"]["hint"]
    assert hint == "“A synthetic case with a title that runs on well past sixty c…”", wordy


def test_reading_the_list_and_the_tile_writes_nothing(full, member):
    cid, refs = with_records(member)
    d(member.post(f"/api/case/cases/{cid}/plan", json={"refs": sorted(refs)}))
    new_case(member, "A second synthetic case")
    con = db_mod.get_db()

    def footprint():
        tables = sorted(r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            " AND name NOT IN ('sessions', 'login_fails')"))
        return {t: [tuple(r) for r in con.execute(f"SELECT * FROM {t} ORDER BY rowid")] for t in tables}

    tile(member)   # the home page asks every card: what another card sets up on its first read is not the case's
    before = footprint()
    first, card = listed(member), tile(member)
    assert listed(member) == first and tile(member)["rows"] == card["rows"], "the same state reads the same twice"
    after = footprint()
    assert sorted(after) == sorted(before)
    changed = [t for t in before if after[t] != before[t]]
    assert changed == [], "no row, no audit entry, no timeline event, no job"
    assert full.fake_ai.calls == []


def test_a_standing_that_cannot_be_worked_out_leaves_the_list_and_the_tile_standing(full, member, monkeypatch):
    cid, _ = with_records(member)
    from balm.lanes.case import runtime as runtime_mod

    def boom(*a, **k):
        raise RuntimeError("synthetic failure")
    monkeypatch.setattr(runtime_mod, "evaluate", boom)
    got = listed(member)
    assert got[cid]["standing"] is None and got[cid]["title"] == "Is my sugar going up?"
    card = tile(member)
    assert card["error"] is None
    assert [r["label"] for r in card["rows"]] == ["Cases", "Halted", "Waiting on you", "Sheets shared",
                                                  "Last activity"]


def test_a_long_list_works_out_the_newest_cases_only(full, member, monkeypatch):
    from balm.lanes.case import routes as routes_mod
    monkeypatch.setattr(routes_mod, "STANDING_CAP", 2)
    ids = [new_case(member, f"Synthetic case {n}") for n in range(4)]
    with db_mod.tx() as con:
        for age, cid in enumerate(reversed(ids)):          # ids[3] newest ... ids[0] oldest
            con.execute("UPDATE case_cases SET updated=? WHERE id=?",
                        (f"2026-11-0{9 - age}T00:00:00+00:00", cid))
    d(member.post(f"/api/case/cases/{ids[3]}/status", json={"status": "halted", "reason": "waiting"}))
    with db_mod.tx() as con:
        con.execute("UPDATE case_cases SET updated=? WHERE id=?", ("2026-11-09T12:00:00+00:00", ids[3]))
    got = listed(member)
    assert [c for c in got] == [ids[3], ids[2], ids[1], ids[0]], "newest first"
    assert got[ids[3]]["standing"]["headline"] == "This case is halted.", "a halted case costs nothing and is always said"
    assert got[ids[2]]["standing"]["step"] == 1 and got[ids[1]]["standing"]["step"] == 1
    assert got[ids[0]]["standing"] is None, "past the cap: the case says where it stands when it is opened"
    assert case_of(member, ids[0])["runtime"]["standing"]["headline"] == "Step 1 of 9: Add records."


def test_the_steps_move_as_the_other_cards_change(full, member):
    cid, refs = with_records(member)
    det = case_of(member, cid)
    assert step(det, 1)["status"] == "in_progress"       # Advocacy: the visit has no note on file
    assert "Looks missing: Visit note and after-visit summary" in words(step(det, 1)["needs"])
    assert step(det, 3)["status"] == "done" and step(det, 4)["status"] == "done"
    assert step(det, 5)["status"] == "in_progress"       # Insights has not run on these values
    assert "Run the trend analysis in Insights" in words(step(det, 5)["needs"])

    # the person runs the trend analysis in Insights: step 5 moves by itself
    d(member.post("/api/insights/run", json={}))
    assert step(case_of(member, cid), 5)["status"] == "done"

    # a value lands in the confirm queue: step 4 opens; confirming it in Labs closes it
    fact_id = needs_check(member, refs[1].split(":")[1])
    det = case_of(member, cid)
    assert step(det, 4)["status"] == "in_progress"
    assert "1 lab value needs your check: Glucose 112 mg/dL" in words(step(det, 4)["needs"])
    d(member.post(f"/api/labs/facts/{fact_id}/confirm", json={"action": "confirm"}))
    det = case_of(member, cid)
    assert step(det, 4)["status"] == "done"
    assert "1 lab value confirmed or corrected by you" in words(step(det, 4)["evidence"])

    # the person sets the missing visit note aside in Advocacy: step 1 closes
    gap = d(member.get("/api/advocacy/overview"))["gaps"][0]
    d(member.post("/api/advocacy/gaps/dismiss", json={"key": gap["key"]}))
    det = case_of(member, cid)
    assert step(det, 1)["status"] == "done"
    assert "1 missing record set aside by you in Advocacy" in words(step(det, 1)["evidence"])


def test_an_image_counts_as_read_only_once_the_person_looked_at_its_read(full, member):
    study = add_study(full, member, reviewed=False)
    cid = new_case(member)
    d(member.post(f"/api/case/cases/{cid}/records", json={"add": [f"imaging:{study}"]}))
    det = case_of(member, cid)
    assert step(det, 3)["status"] == "in_progress"
    assert "has an AI read you have not marked as looked at" in words(step(det, 3)["needs"])
    from balm.lanes.imaging.engine import store as imaging
    draft = imaging.study_detail(member.user["id"], keyring.for_user(member.user["id"]), study)["ai_drafts"][0]
    d(member.post(f"/api/imaging/drafts/{draft['id']}/reviewed", json={}))
    det = case_of(member, cid)
    assert step(det, 3)["status"] == "done"
    sheet = d(member.post(f"/api/case/cases/{cid}/sheet", json={}))["sheet"]["payload"]
    read = next(l for l in sheet["lines"] if l["text"].startswith("AI read of"))
    assert read["origin"] == "ai" and "a rounded opacity about 3 cm across" in read["text"]
    assert read["status"] == "AI draft you marked as looked at; not a radiologist's report"


def test_a_record_link_opens_that_record_in_its_own_card():
    """The link beside a record names the record ("#open=<type>:<id>", the
    same words the Ask card uses), so its card opens or scrolls to it."""
    from balm.lanes.case import sources

    assert sources.open_href("labs", "lp_1") == "/app/labs#open=report:lp_1"
    assert sources.open_href("imaging", "st_1") == "/app/imaging#open=study:st_1"
    assert sources.open_href("visit", "v1") == "/app/visit#open=visit:v1"
    assert sources.open_href("records", "d1", "document") == "/app/records#open=document:d1"
    assert sources.open_href("records", "i1", "item") == "/app/records#open=item:i1"
    # no record to name, a kind with no page of its own for one record, or an id a page would not accept
    assert sources.open_href("records", "d1") == "/app/records"
    assert sources.open_href("swarm", "run1") == "/app/swarm"
    assert sources.open_href("library", "x") == "/app/library"
    assert sources.open_href("labs", "") == "/app/labs"
    assert sources.open_href("labs", "../x") == "/app/labs"
    assert sources.open_href("labs", "a b") == "/app/labs"
    assert sources.open_href("nothing", "x") == ""
    assert sources._lab_light({"id": "lp_2", "created": "2026-09-08T10:00:00+00:00"})["href"] \
        == "/app/labs#open=report:lp_2"
    assert sources._study_light({"id": "st_2"})["href"] == "/app/imaging#open=study:st_2"
    assert sources._visit_light({"id": "v2"})["href"] == "/app/visit#open=visit:v2"
    assert sources._doc_light({"id": "d2"})["href"] == "/app/records#open=document:d2"


def test_a_records_entry_linked_to_the_case_is_read_and_listed_on_the_sheet(full, member):
    item = d(member.post("/api/records/items", json={
        "kind": "problem", "display": "Prediabetes", "status": "active",
        "effective_dt": "2026-09-14", "source": "manual"}))["item"]["id"]
    cid = new_case(member)
    d(member.post(f"/api/case/cases/{cid}/links", json={"step_n": 1, "kind": "records", "ref_id": item}))
    det = case_of(member, cid)
    assert det["runtime"]["records"]["linked"] == [{
        "ref": f"records:{item}", "kind": "records", "ref_id": item, "label": "Prediabetes",
        "date": "2026-09-14", "added": det["runtime"]["records"]["linked"][0]["added"],
        "href": f"/app/records#open=item:{item}", "kind_words": "Record entry", "found": True}]
    assert step(det, 3)["status"] == "done" and step(det, 5)["status"] == "done"
    sheet = d(member.post(f"/api/case/cases/{cid}/sheet", json={}))["sheet"]["payload"]
    line = next(l for l in sheet["lines"] if l["section"] == "happened")
    assert (line["text"], line["date"], line["origin"], line["status"]) == (
        "Problem: Prediabetes (active).", "2026-09-14", "record", "typed in by you")
    assert line["sources"][0]["ref"] == f"records:{item}"


def test_an_image_with_no_read_is_named_and_nothing_is_started(full, member):
    study = add_study(full, member)
    cid = new_case(member)
    d(member.post(f"/api/case/cases/{cid}/records", json={"add": [f"imaging:{study}"]}))
    det = case_of(member, cid)
    assert "has no AI read yet" in words(step(det, 3)["needs"])
    assert full.fake_ai.calls == [], "the runtime never starts a read"
    jobs = db_mod.get_db().execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    assert jobs == 0


# ------------------------------------------------------------- the offers
def test_adding_records_checks_they_are_the_persons_own(full, member):
    other = full.login("member")
    theirs = add_lab(other)
    mine = add_lab(member)
    cid = new_case(member)
    r = member.post(f"/api/case/cases/{cid}/records", json={"add": [f"labs:{mine}", f"labs:{theirs}"]})
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"
    assert d(member.get(f"/api/case/cases/{cid}/links"))["links"] == [], "nothing was linked"
    assert member.post(f"/api/case/cases/{cid}/records", json={"add": ["labs:nosuchreport"]}).status_code == 404
    for bad in ({}, {"add": []}, {"add": "labs:x"}, {"add": ["nokind"]}, {"add": ["wallet:x"]},
                {"add": [f"labs:{mine}"] * 1 + ["labs:has space"]}):
        assert member.post(f"/api/case/cases/{cid}/records", json=bad).status_code == 400, bad
    out = d(member.post(f"/api/case/cases/{cid}/records", json={"add": [f"labs:{mine}", f"labs:{mine}"]}))
    assert out["added"] == 1
    links = d(member.get(f"/api/case/cases/{cid}/links"))["links"]
    assert [(l["kind"], l["ref_id"], l["step_n"], l["label"]) for l in links] == [("labs", mine, 1, "Metabolic Panel")]
    # adding it again changes nothing
    assert d(member.post(f"/api/case/cases/{cid}/records", json={"add": [f"labs:{mine}"]}))["added"] == 0


def test_a_record_set_aside_is_not_offered_again_and_can_be_restored(full, member):
    cid, _refs = with_records(member)
    backdate(member, cid)
    late = add_lab(member, "2026-09-29", "118")
    det = case_of(member, cid)
    assert [r["ref"] for r in det["runtime"]["records"]["new"]] == [f"labs:{late}"]
    offer = next(o for o in det["runtime"]["offers"] if o["kind"] == "add_records")
    assert offer["title"] == "1 new lab report since this case was last reviewed: add it to the case?"
    assert offer["action"]["refs"] == [f"labs:{late}"]
    d(member.post(f"/api/case/cases/{cid}/records", json={"set_aside": [f"labs:{late}"]}))
    det = case_of(member, cid)
    assert det["runtime"]["records"]["new"] == [] and det["state"]["ignored"] == 1
    assert f"labs:{late}" not in [r["ref"] for r in det["runtime"]["records"]["others"]]
    assert not [o for o in det["runtime"]["offers"] if o["kind"] == "add_records"]
    assert det["history"][0]["text"] == "You set 1 record aside as not part of this case."
    d(member.post(f"/api/case/cases/{cid}/records", json={"restore": [f"labs:{late}"]}))
    assert f"labs:{late}" in [r["ref"] for r in case_of(member, cid)["runtime"]["records"]["others"]]


def test_the_plan_is_approved_as_shown_or_not_at_all(full, member):
    cid, refs = with_records(member)
    det = case_of(member, cid)
    offer = next(o for o in det["runtime"]["offers"] if o["kind"] == "approve_plan")
    assert offer["action"]["refs"] == sorted(refs)
    r = member.post(f"/api/case/cases/{cid}/plan", json={"refs": sorted(refs)[:2]})
    assert r.status_code == 409 and "look at the plan again" in r.json()["error"]["message"]
    assert step(case_of(member, cid), 2)["status"] == "in_progress"
    assert member.post(f"/api/case/cases/{cid}/plan", json={}).status_code == 400
    assert d(member.post(f"/api/case/cases/{cid}/plan", json={"refs": offer["action"]["refs"]}))["plan"] == {"records": 3}
    det = case_of(member, cid)
    assert step(det, 2)["status"] == "done"
    assert det["history"][0]["text"] == "You approved the reading plan: 3 records for “Is my sugar going up?”."
    assert not [o for o in det["runtime"]["offers"] if o["kind"] == "approve_plan"]
    # a new question makes the approved plan stale, and says why
    d(patch(member, f"/api/case/cases/{cid}", {"question": "Is my sugar still going up?"}))
    two = step(case_of(member, cid), 2)
    assert two["status"] == "in_progress" and two["stale"] == ["The question changed after you approved the plan."]
    empty = new_case(member, "An empty case")
    assert member.post(f"/api/case/cases/{empty}/plan", json={"refs": []}).status_code == 409


def test_a_review_is_recorded_only_when_it_is_the_persons_own_run(full, member):
    cid, refs = with_records(member)
    other = full.login("member")
    theirs = add_run(other, [])
    assert member.post(f"/api/case/cases/{cid}/reviews", json={"run_id": theirs}).status_code == 404
    assert member.post(f"/api/case/cases/{cid}/reviews", json={"run_id": "sr_nosuchrun"}).status_code == 404
    assert member.post(f"/api/case/cases/{cid}/reviews", json={}).status_code == 400
    mine = add_run(member, events_for(member, refs), status="running")
    assert d(member.post(f"/api/case/cases/{cid}/reviews", json={"run_id": mine})) == {"run_id": mine, "status": "running"}
    d(member.post(f"/api/case/cases/{cid}/reviews", json={"run_id": mine}))   # told twice: linked once
    links = [l for l in d(member.get(f"/api/case/cases/{cid}/links"))["links"] if l["kind"] == "swarm"]
    assert [(l["ref_id"], l["step_n"]) for l in links] == [(mine, 7)]
    det = case_of(member, cid)
    assert step(det, 7)["status"] == "in_progress" and "is still running" in words(step(det, 7)["needs"])
    assert det["history"][0]["kind"] == "review_started"
    assert full.fake_ai.calls == [], "recording a review starts nothing"


def test_the_review_step_follows_the_swarm_card(full, member):
    cid, refs = with_records(member)
    from balm.lanes.swarm.engine import store as swarm
    run = add_run(member, events_for(member, refs), status="held", papers=2)
    d(member.post(f"/api/case/cases/{cid}/reviews", json={"run_id": run}))
    det = case_of(member, cid)
    assert "is finished and held for you" in words(step(det, 7)["needs"])
    assert step(det, 6)["status"] == "in_progress"
    d(member.post(f"/api/swarm/runs/{run}/release", json={}))     # the Swarm card's own human gate
    det = case_of(member, cid)
    assert step(det, 7)["status"] == "done" and step(det, 6)["status"] == "done"
    assert "It read 3 records." in words(step(det, 7)["evidence"])
    assert swarm.get(member.user["id"], run)["status"] == "released"


def test_a_released_review_started_from_the_swarm_card_can_be_picked_for_the_case(full, member):
    """A review started from the Swarm card was not seen by a case until its id
    was pasted. The case page lists the person's own released reviews by
    question and date; reading that list writes nothing."""
    cid, refs = with_records(member)
    other = full.login("member")
    theirs = add_run(other, [], status="held")
    d(other.post(f"/api/swarm/runs/{theirs}/release", json={}))
    held = add_run(member, events_for(member, refs), status="held")
    released = add_run(member, events_for(member, refs), status="held")
    d(member.post(f"/api/swarm/runs/{released}/release", json={}))
    before = audit_mod.for_subject(member.user["id"], limit=500)
    det = case_of(member, cid)
    offered = det["runtime"]["reviews"]
    assert [r["run_id"] for r in offered] == [released], "released and their own: not the held one, not another member's"
    assert set(offered[0]) == {"run_id", "question", "released", "asked", "records"}
    assert offered[0]["question"] and len(offered[0]["released"]) == 10 and offered[0]["records"] == 3
    assert len(audit_mod.for_subject(member.user["id"], limit=500)) == len(before), "reading the list writes nothing"
    assert d(member.post(f"/api/case/cases/{cid}/reviews", json={"run_id": released})) == {"run_id": released,
                                                                                         "status": "released"}
    det = case_of(member, cid)
    assert det["runtime"]["reviews"] == [], "once it is in the case it is not offered again"
    assert step(det, 7)["status"] == "done"
    assert det["history"][0]["text"] == "A released Swarm review of 3 records was added to this case."
    assert held not in str(det["runtime"]["reviews"]) and full.fake_ai.calls == []


def test_the_review_offer_names_the_timeline_events_the_swarm_card_wants(full, member):
    cid, refs = with_records(member)
    offer = next(o for o in case_of(member, cid)["runtime"]["offers"] if o["kind"] == "start_review")
    wanted = sorted(e["id"] for e in events_for(member, refs))
    assert sorted(offer["action"]["records"]) == wanted
    assert offer["ready"] is True
    consent_mod.set_consent(member.user["id"], "swarm", False, actor_id=member.user["id"])
    offer = next(o for o in case_of(member, cid)["runtime"]["offers"] if o["kind"] == "start_review")
    assert offer["ready"] is False
    assert [c["scope"] for c in offer["consents"] if not c["allowed"]] == ["swarm"]
    # the Swarm card itself refuses without the consent: the offer is honest about it
    r = member.post("/api/swarm/runs", json={"question": offer["action"]["question"],
                                             "records": offer["action"]["records"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "consent_required"


def test_an_offer_can_be_put_aside_and_asked_for_again(full, member):
    cid, _ = with_records(member)
    offer = case_of(member, cid)["runtime"]["offers"][0]
    d(member.post(f"/api/case/cases/{cid}/offers", json={"id": offer["id"], "decision": "not_now"}))
    assert case_of(member, cid)["runtime"]["offers"][0]["set_aside"] is True
    d(member.post(f"/api/case/cases/{cid}/offers", json={"id": offer["id"], "decision": "ask_again"}))
    assert case_of(member, cid)["runtime"]["offers"][0]["set_aside"] is False
    assert member.post(f"/api/case/cases/{cid}/offers", json={"id": offer["id"], "decision": "yes"}).status_code == 400


# ---------------------------------------------------------- the sheet
def test_the_sheet_writes_itself_from_the_case_without_a_model(full, member):
    cid, refs = with_records(member)
    sheet = d(member.post(f"/api/case/cases/{cid}/sheet", json={"questions": ["Is it rising?"]}))["sheet"]
    p = sheet["payload"]
    assert p["schema"] == 2 and sheet["version"] == 1 and sheet["released_at"] is None
    by_section = {}
    for l in p["lines"]:
        by_section.setdefault(l["section"], []).append(l["text"])
    assert by_section["question"] == ["Is my sugar going up?", "Condition being followed: prediabetes."]
    assert by_section["happened"] == [
        "Lab results: Metabolic Panel. 2 results, 1 marked outside its range.",
        "Lab results: Metabolic Panel. 2 results, 1 marked outside its range.",
        "Visit at Synthetic Clinic with Synthetic Clinician. Reason: Cough for three weeks. Diet advice given."]
    assert by_section["medicines"] == [
        "Metformin: 500 mg, oral, 1 tablet with the evening meal (since September 15, 2026)."]
    assert by_section["results"] == ["Glucose 104 mg/dL (high; usual range 70-99).",
                                     "Glucose 112 mg/dL (high; usual range 70-99)."]
    assert by_section["missing"] == ["Visit note and after-visit summary (Synthetic Clinic): not asked for yet."]
    assert all(l["sources"] for l in p["lines"])
    assert {s["ref"] for l in p["lines"] for s in l["sources"]} >= set(refs)
    assert p["reading_grade"] is not None and p["reading_grade"] <= 8.0
    assert full.fake_ai.calls == []
    assert db_mod.get_db().execute("SELECT COUNT(*) FROM audit_log WHERE action='ai.call'").fetchone()[0] == 0
    # the person's sheet as text
    txt = member.get(f"/api/case/sheets/{sheet['id']}/print").text
    assert "WHAT HAPPENED" in txt and "[ ] Is it rising?" in txt and "DRAFT: not released by its owner." in txt
    assert "source: Metabolic Panel (September 8, 2026)" in txt
    det = case_of(member, cid)
    assert step(det, 8)["status"] == "in_progress"
    assert words(step(det, 8)["needs"]) == "Release the sheet when you are ready to share it."
    assert det["history"][0]["text"] == "Sheet version 1 was written from the case."


def test_a_released_review_is_on_the_sheet_labelled_as_an_ai_draft_the_person_released(full, member):
    cid, refs = with_records(member)
    held = add_run(member, events_for(member, refs), status="held")
    d(member.post(f"/api/case/cases/{cid}/reviews", json={"run_id": held}))
    p = d(member.post(f"/api/case/cases/{cid}/sheet", json={}))["sheet"]["payload"]
    assert not [l for l in p["lines"] if l["section"] == "review"]
    assert "you have not released it" in p["section_notes"]["review"]
    d(member.post(f"/api/swarm/runs/{held}/release", json={}))
    det = case_of(member, cid)
    assert step(det, 8)["stale"] == ["A Swarm review of this case was released."]
    p = d(member.post(f"/api/case/cases/{cid}/sheet", json={}))["sheet"]["payload"]
    review = [l for l in p["lines"] if l["section"] == "review"]
    assert [l["text"] for l in review] == [
        "Not resolved — AI draft. The glucose value rose between the two results.",
        "Glucose was above its range on both tests."]
    assert all(l["origin"] == "ai" and l["status"].startswith("AI draft that you released on ") for l in review)
    assert review[0]["sources"][0]["ref"] == f"swarm:{held}"
    assert p["suggested_questions"][0]["text"] == "Should the test be repeated?"


def test_new_data_after_a_released_sheet_marks_the_affected_steps_and_the_rerun_clears_them(full, member):
    cid, refs = with_records(member)
    gap = d(member.get("/api/advocacy/overview"))["gaps"][0]
    d(member.post("/api/advocacy/gaps/dismiss", json={"key": gap["key"]}))
    d(member.post("/api/insights/run", json={}))
    d(member.post(f"/api/case/cases/{cid}/plan", json={"refs": sorted(refs)}))
    run = add_run(member, events_for(member, refs), papers=1)
    d(member.post(f"/api/case/cases/{cid}/reviews", json={"run_id": run}))
    sheet = d(member.post(f"/api/case/cases/{cid}/sheet", json={"questions": ["Is it rising?"]}))["sheet"]
    d(member.post(f"/api/case/sheets/{sheet['id']}/release", json={"confirm": True}))
    det = case_of(member, cid)
    assert [s["status"] for s in det["runtime"]["steps"]] == ["done"] * 9
    assert det["runtime"]["standing"]["headline"] == "This case is up to date."
    assert det["runtime"]["offers"] == [] and det["runtime"]["changes"] == []

    # a new lab report arrives in the Labs card
    backdate(member, cid, released=True)
    late = add_lab(member, "2026-09-29", "121")
    det = case_of(member, cid)
    rt = det["runtime"]
    assert rt["standing"]["headline"] == "Something changed in this case."
    assert {s["n"] for s in rt["steps"] if s["stale"]} == {1, 5, 9}
    assert step(det, 5)["stale"] == ["Your lab values changed after the last trend analysis."]
    assert [o["kind"] for o in rt["offers"]] == ["add_records"]
    assert rt["next"]["offer"] == rt["offers"][0]["id"]
    assert any("New in BALM, not in this case yet: Metabolic Panel (September 29, 2026)." == c["text"]
               for c in rt["changes"])
    # nothing has been re-run: the released sheet and the review are as they were
    assert case_of(member, cid)["sheet"]["id"] == sheet["id"]

    # the person approves: the record joins the case; exactly the steps it touches are stale
    d(member.post(f"/api/case/cases/{cid}/records", json={"add": rt["offers"][0]["action"]["refs"]}))
    det = case_of(member, cid)
    assert {s["n"] for s in det["runtime"]["steps"] if s["stale"]} == {2, 5, 7, 8, 9}
    assert [s["status"] for s in det["runtime"]["steps"]][:4] == ["done", "in_progress", "done", "done"]
    assert step(det, 7)["stale"] == ["1 record in this case was not part of the review: "
                                     "Metabolic Panel (September 29, 2026)."]
    assert step(det, 8)["stale"] == ["1 record was added to the case: Metabolic Panel (September 29, 2026).",
                                     "The Swarm review on the sheet is no longer the current one."]
    assert [o["kind"] for o in det["runtime"]["offers"]] == ["approve_plan", "start_review", "refresh_sheet"]
    assert det["history"][0]["text"] == ("You added 1 record to this case. The plan, the reading, the review "
                                         "and the sheet need another look.")
    assert det["history"][0]["steps"] == [1, 2, 3, 4, 5, 7, 8]

    # the re-runs, each the person's own act
    all_refs = sorted(refs + [f"labs:{late}"])
    d(member.post(f"/api/case/cases/{cid}/plan", json={"refs": all_refs}))
    d(member.post("/api/insights/run", json={}))
    rerun = add_run(member, events_for(member, all_refs), papers=1)
    d(member.post(f"/api/case/cases/{cid}/reviews", json={"run_id": rerun}))
    v2 = d(member.post(f"/api/case/cases/{cid}/sheet", json={}))["sheet"]
    assert v2["version"] == 2 and v2["payload"]["questions"] == ["Is it rising?"], "the questions are kept"
    assert "Glucose 121 mg/dL (high; usual range 70-99)." in [l["text"] for l in v2["payload"]["lines"]]
    det = case_of(member, cid)
    assert det["history"][0]["text"] == "Sheet version 2 was written from the case."
    assert det["history"][0]["detail"] == [
        "1 record was added to the case: Metabolic Panel (September 29, 2026).",
        "The Swarm review on the sheet is no longer the current one."]
    assert {s["n"]: s["stale"] for s in det["runtime"]["steps"] if s["stale"]} == {}
    assert words(step(det, 8)["needs"]) == "Release the sheet when you are ready to share it."
    d(member.post(f"/api/case/sheets/{v2['id']}/release", json={"confirm": True}))
    assert [s["status"] for s in case_of(member, cid)["runtime"]["steps"]] == ["done"] * 9
    # the first released version is still there, as it was
    first = d(member.get(f"/api/case/sheets/{sheet['id']}"))["sheet"]
    assert first["released_at"] and "Glucose 121" not in json.dumps(first["payload"])


def test_a_value_confirmed_after_the_review_marks_the_review_and_the_sheet_stale(full, member):
    cid, refs = with_records(member)
    run = add_run(member, events_for(member, refs))
    d(member.post(f"/api/case/cases/{cid}/reviews", json={"run_id": run}))
    d(member.post(f"/api/case/cases/{cid}/sheet", json={"questions": ["Is it rising?"]}))
    assert step(case_of(member, cid), 7)["stale"] == []
    time.sleep(1.1)   # timestamps have one-second resolution: the correction comes after the review
    fact_id = needs_check(member, refs[1].split(":")[1])
    d(member.post(f"/api/labs/facts/{fact_id}/confirm", json={"action": "correct", "value": "118"}))
    det = case_of(member, cid)
    assert step(det, 7)["stale"] == ["A lab value in Metabolic Panel (September 8, 2026) was confirmed or "
                                     "corrected after the review."]
    assert step(det, 8)["stale"][0].startswith("1 record changed (a value checked")


# --------------------------------------------------- editing the sheet
def _sheet(member, cid, **body):
    return d(member.post(f"/api/case/cases/{cid}/sheet", json=body))["sheet"]


def _line(sheet, text):
    return next(l for l in sheet["payload"]["lines"] if l["text"] == text)


def test_the_person_can_rewrite_take_off_and_restore_any_line_of_a_draft(full, member):
    cid, _ = with_records(member)
    sheet = _sheet(member, cid, questions=["Is it rising?"])
    sid = sheet["id"]
    target = _line(sheet, "Glucose 112 mg/dL (high; usual range 70-99).")
    out = d(patch(member, f"/api/case/sheets/{sid}/lines/{target['id']}",
                  {"text": "My sugar was a bit high in September."}))["sheet"]
    line = next(l for l in out["payload"]["lines"] if l["id"] == target["id"])
    assert line["text"] == "My sugar was a bit high in September." and line["edited"] is True
    assert line["original"] == "Glucose 112 mg/dL (high; usual range 70-99)."
    assert line["sources"] == target["sources"]
    assert out["version"] == sheet["version"], "an edit changes the draft, it does not make a new version"
    other = _line(sheet, "Glucose 104 mg/dL (high; usual range 70-99).")
    out = d(patch(member, f"/api/case/sheets/{sid}/lines/{other['id']}", {"removed": True}))["sheet"]
    assert out["payload"]["counts"]["removed"] == 1
    txt = member.get(f"/api/case/sheets/{sid}/print").text
    assert "My sugar was a bit high in September.  [edited by you; from your records;" in txt
    assert "Glucose 104" not in txt
    # the next version keeps both
    v2 = _sheet(member, cid)
    assert next(l for l in v2["payload"]["lines"] if l["id"] == target["id"])["edited"] is True
    assert next(l for l in v2["payload"]["lines"] if l["id"] == other["id"])["removed"] is True
    out = d(patch(member, f"/api/case/sheets/{v2['id']}/lines/{target['id']}", {"restore": True}))["sheet"]
    assert next(l for l in out["payload"]["lines"] if l["id"] == target["id"])["text"] == \
        "Glucose 112 mg/dL (high; usual range 70-99)."
    out = d(patch(member, f"/api/case/sheets/{v2['id']}/lines/{other['id']}", {"removed": False}))["sheet"]
    assert out["payload"]["counts"]["removed"] == 0
    kinds = [e["kind"] for e in case_of(member, cid)["history"]]
    assert kinds.count("sheet_edited") == 4


def test_line_edits_are_refused_where_they_do_not_belong(full, member):
    cid, _ = with_records(member)
    sheet = _sheet(member, cid, questions=["Is it rising?"])
    path = f"/api/case/sheets/{sheet['id']}/lines/{sheet['payload']['lines'][2]['id']}"
    assert patch(member, f"/api/case/sheets/{sheet['id']}/lines/nosuchline00", {"text": "x"}).status_code == 404
    for bad in ({}, {"text": ""}, {"text": "x" * 801}, {"removed": "yes"}, {"restore": False}):
        assert patch(member, path, bad).status_code == 400, bad
    other = full.login("member")
    assert patch(other, path, {"text": "not mine"}).status_code == 404
    consent_mod.set_consent(member.user["id"], "store", False, actor_id=member.user["id"])
    assert patch(member, path, {"text": "no consent"}).status_code == 409
    consent_mod.set_consent(member.user["id"], "store", True, actor_id=member.user["id"])
    d(member.post(f"/api/case/sheets/{sheet['id']}/release", json={"confirm": True}))
    r = patch(member, path, {"text": "after release"})
    assert r.status_code == 409 and "released and cannot change" in r.json()["error"]["message"]
    stored = d(member.get(f"/api/case/sheets/{sheet['id']}"))["sheet"]
    assert "after release" not in json.dumps(stored) and "no consent" not in json.dumps(stored)
    # a sheet typed by hand before the runtime has no lines to edit
    old = store_for(member).save_sheet(cid, engine.build_sheet(
        store_for(member).get(cid), [], [], [], ["Old question?"], [], generated_at=LONG_AGO))
    r = patch(member, f"/api/case/sheets/{old['id']}/lines/anything0000", {"text": "x"})
    assert r.status_code == 409 and "typed by hand" in r.json()["error"]["message"]


# ------------------------------------------------------ the wording pass
def _reply_for(sheet, rewrites: dict) -> str:
    """What a model would answer: tagged lines, in the order the pass sends them."""
    lines = wording.pick(sheet["payload"])
    return "\n".join(f"L{i}: {rewrites.get(l['text'], l['text'])}" for i, l in enumerate(lines, 1))


def test_the_wording_pass_needs_both_consents_and_touches_nothing_without_them(full, member):
    cid, _ = with_records(member)
    sheet = _sheet(member, cid)
    uid = member.user["id"]
    for scope in ("ai_processing", "swarm"):
        consent_mod.set_consent(uid, scope, False, actor_id=uid)
        r = member.post(f"/api/case/sheets/{sheet['id']}/tighten", json={})
        assert r.status_code == 409 and r.json()["error"] == {"code": "consent_required", "message": scope}
        consent_mod.set_consent(uid, scope, True, actor_id=uid)
    assert full.fake_ai.calls == []
    assert d(member.get(f"/api/case/sheets/{sheet['id']}"))["sheet"] == sheet


def test_the_wording_pass_keeps_only_what_traces_to_the_record(full, member):
    cid, _ = with_records(member)
    note = d(member.post(f"/api/case/cases/{cid}/notes", json={"body": "I get tired in the afternoon.",
                                                               "on_sheet": True}))["note"]
    sheet = _sheet(member, cid, questions=["Is it rising?"])
    full.fake_ai.add_script(_reply_for(sheet, {
        "Glucose 112 mg/dL (high; usual range 70-99).": "Glucose 112 mg/dL, high (usual range 70-99).",
        "Glucose 104 mg/dL (high; usual range 70-99).": "Glucose 104 mg/dL is high and means prediabetes (usual range 70-99).",
        "Metformin: 500 mg, oral, 1 tablet with the evening meal (since September 15, 2026).":
            "Metformin 500 mg, oral, 1 tablet with the evening meal. Stop taking it if you feel unwell.",
    }))
    out = d(member.post(f"/api/case/sheets/{sheet['id']}/tighten", json={}))
    report = out["wording"]
    assert report["status"] == "tightened" and report["tightened"] == 1 and report["kept_original"] == 2
    texts = {l["text"]: l for l in out["sheet"]["payload"]["lines"]}
    kept = texts["Glucose 112 mg/dL, high (usual range 70-99)."]
    assert kept["tightened"] is True and kept["original"] == "Glucose 112 mg/dL (high; usual range 70-99)."
    assert kept["origin"] == "record" and kept["sources"][0]["ref"].startswith("labs:")
    assert "Glucose 104 mg/dL (high; usual range 70-99)." in texts, "a rewrite with a new word is refused"
    assert "Metformin: 500 mg, oral, 1 tablet with the evening meal (since September 15, 2026)." in texts, \
        "a rewrite that lost the date and added advice is refused"
    stored = json.dumps(d(member.get(f"/api/case/sheets/{sheet['id']}"))["sheet"])
    assert "prediabetes (usual" not in stored and "Stop taking" not in stored
    assert out["sheet"]["payload"]["wording"]["tightened"] == 1
    # exactly one call, to the chat model, carrying no word of the person's own
    assert len(full.fake_ai.calls) == 1
    call = full.fake_ai.calls[0]
    assert call["role"] == "chat" and call["purpose"] == "case_sheet_wording" and call["user_id"] == member.user["id"]
    sent = json.dumps(call["messages"])
    for private in (note["body"], "Is it rising?", "Is my sugar going up?", "Cough for three weeks"):
        assert private not in sent
    txt = member.get(f"/api/case/sheets/{sheet['id']}/print").text
    assert "Glucose 112 mg/dL, high (usual range 70-99).  [from your records, wording shortened by AI;" in txt
    det = case_of(member, cid)
    assert det["history"][0]["text"] == ("AI shortened the wording of 1 line on sheet version 1; 2 rewrites did not "
                                         "trace to the records and those lines kept their wording.")
    # the person puts the original back
    back = d(patch(member, f"/api/case/sheets/{sheet['id']}/lines/{kept['id']}", {"restore": True}))["sheet"]
    line = next(l for l in back["payload"]["lines"] if l["id"] == kept["id"])
    assert line["text"] == "Glucose 112 mg/dL (high; usual range 70-99)." and "tightened" not in line


def test_an_unreadable_or_failed_model_answer_leaves_the_sheet_exactly_as_it_was(full, member):
    cid, _ = with_records(member)
    sheet = _sheet(member, cid)
    before = d(member.get(f"/api/case/sheets/{sheet['id']}"))["sheet"]
    full.fake_ai.add_script("Synthetic plain-language explanation with no tagged line.")
    out = d(member.post(f"/api/case/sheets/{sheet['id']}/tighten", json={}))
    assert out["wording"]["status"] == "unreadable" and out["wording"]["tightened"] == 0
    assert d(member.get(f"/api/case/sheets/{sheet['id']}"))["sheet"] == before
    for kind, code in (("timeout", "ai_timeout"), ("truncated", "ai_truncated"), (True, "ai_unavailable")):
        full.fake_ai.add_script("", fail=kind)
        r = member.post(f"/api/case/sheets/{sheet['id']}/tighten", json={})
        assert r.status_code == 503 and r.json()["error"]["code"] == code
        assert d(member.get(f"/api/case/sheets/{sheet['id']}"))["sheet"] == before
    # an echo is read, and changes nothing
    full.fake_ai.add_script(_reply_for(sheet, {}))
    out = d(member.post(f"/api/case/sheets/{sheet['id']}/tighten", json={}))
    assert out["wording"]["status"] == "unchanged"
    assert d(member.get(f"/api/case/sheets/{sheet['id']}"))["sheet"]["payload"]["lines"] == before["payload"]["lines"]


def test_the_wording_pass_runs_on_drafts_only(full, member):
    cid, _ = with_records(member)
    sheet = _sheet(member, cid, questions=["Is it rising?"])
    d(member.post(f"/api/case/sheets/{sheet['id']}/release", json={"confirm": True}))
    r = member.post(f"/api/case/sheets/{sheet['id']}/tighten", json={})
    assert r.status_code == 409 and "released" in r.json()["error"]["message"]
    other = full.login("member")
    assert other.post(f"/api/case/sheets/{sheet['id']}/tighten", json={}).status_code == 404
    assert full.fake_ai.calls == []
    # a sheet with no line from a record makes no call at all
    empty = new_case(other, "An empty case")
    blank = _sheet(other, empty, questions=["One question?"])
    out = d(other.post(f"/api/case/sheets/{blank['id']}/tighten", json={}))
    assert out["wording"]["status"] == "nothing_to_do" and full.fake_ai.calls == []


# ---------------------------------------------------------- overrides
def test_a_hand_mark_is_the_persons_until_they_hand_the_step_back(full, member):
    cid, _ = with_records(member)
    assert step(case_of(member, cid), 6)["by"] == "balm"
    out = d(member.post(f"/api/case/cases/{cid}/steps/6", json={"state": "done", "manual": True}))
    assert out["step"]["manual"] is True
    six = step(case_of(member, cid), 6)
    assert (six["status"], six["by"], six["marked"], six["balm"]["status"]) == ("done", "you", "done", "not_started")
    # saving a note alone leaves the step with whoever is moving it
    d(member.post(f"/api/case/cases/{cid}/steps/3", json={"state": "todo", "note": "Read by the clinic too."}))
    three = step(case_of(member, cid), 3)
    assert three["by"] == "balm" and three["note"] == "Read by the clinic too."
    # an explicit "not started" is a mark too
    d(member.post(f"/api/case/cases/{cid}/steps/3", json={"state": "todo", "manual": True}))
    three = step(case_of(member, cid), 3)
    assert (three["status"], three["by"], three["balm"]["status"]) == ("not_started", "you", "done")
    d(member.post(f"/api/case/cases/{cid}/steps/3/auto", json={}))
    three = step(case_of(member, cid), 3)
    assert (three["status"], three["by"], three["note"]) == ("done", "balm", "Read by the clinic too.")
    texts = [e["text"] for e in case_of(member, cid)["history"]]
    assert "You handed step 3 (Agents read) back to BALM." in texts
    assert "You marked step 6 (What studies say) as done yourself." in texts
    assert member.post(f"/api/case/cases/{cid}/steps/6", json={"state": "done", "manual": "yes"}).status_code == 400
    assert member.post(f"/api/case/cases/{cid}/steps/12/auto", json={}).status_code == 400


def test_needs_a_person_still_puts_the_case_at_the_gate(full, member):
    cid, _ = with_records(member)
    out = d(member.post(f"/api/case/cases/{cid}/steps/3", json={"state": "needs", "manual": True}))
    assert out["case"]["status"] == "gate"
    three = step(case_of(member, cid), 3)
    assert three["waiting_on_you"] is True and three["by"] == "you"
    out = d(member.post(f"/api/case/cases/{cid}/steps/3/auto", json={}))
    assert out["case"]["status"] == "gate", "handing a step back is not a human resolving the gate"
    out = d(member.post(f"/api/case/cases/{cid}/steps/3", json={"state": "done"}))
    assert out["case"]["status"] == "active"


# ------------------------------------------------ question and period
def test_the_question_and_the_first_day_are_the_persons_to_set(full, member):
    cid, _ = with_records(member)
    det = case_of(member, cid)
    assert det["runtime"]["question"] == "Is my sugar going up?" and det["runtime"]["question_set"] is False
    assert det["runtime"]["period"] == {"from": "2026-06-02", "set_by": "balm"}
    d(patch(member, f"/api/case/cases/{cid}", {"question": "  Is my sugar   still going up? ",
                                               "period_from": "2026-09-01"}))
    det = case_of(member, cid)
    assert det["runtime"]["question"] == "Is my sugar still going up?"
    assert det["runtime"]["period"] == {"from": "2026-09-01", "set_by": "you"}
    assert det["state"] == {"question": "Is my sugar still going up?", "period_from": "2026-09-01", "ignored": 0}
    assert det["case"]["title"] == "Is my sugar going up?", "the title is left alone"
    assert det["history"][0]["text"] == "You changed the question and the first day this case covers."
    sheet = _sheet(member, cid)
    assert sheet["payload"]["lines"][0]["text"] == "Is my sugar still going up?"
    for bad in ({"question": 7}, {"question": "x" * 1001}, {"period_from": "yesterday"},
                {"period_from": "2026-02-31"}):
        assert patch(member, f"/api/case/cases/{cid}", bad).status_code == 400, bad
    d(patch(member, f"/api/case/cases/{cid}", {"question": "", "period_from": ""}))
    det = case_of(member, cid)
    assert det["runtime"]["question"] == "Is my sugar going up?" and det["runtime"]["period"]["set_by"] == "balm"


# ------------------------------------- halted, closed, isolation, consent
def test_a_halted_case_refuses_every_runtime_write_and_still_shows_where_it_stands(full, member):
    cid, refs = with_records(member)
    sheet = _sheet(member, cid)
    line = sheet["payload"]["lines"][2]["id"]
    run = add_run(member, [])
    late = add_lab(member, "2026-09-29")
    d(member.post(f"/api/case/cases/{cid}/status", json={"status": "halted", "reason": "waiting"}))
    con = db_mod.get_db()
    before = {t: [tuple(r) for r in con.execute(f"SELECT * FROM {t} ORDER BY id")]
              for t in ("case_cases", "case_steps", "case_links", "case_notes", "case_sheets")}
    calls = [
        ("post", f"/api/case/cases/{cid}/records", {"add": [f"labs:{late}"]}),
        ("post", f"/api/case/cases/{cid}/records", {"set_aside": [f"labs:{late}"]}),
        ("post", f"/api/case/cases/{cid}/plan", {"refs": sorted(refs)}),
        ("post", f"/api/case/cases/{cid}/reviews", {"run_id": run}),
        ("post", f"/api/case/cases/{cid}/offers", {"id": "offer-1", "decision": "not_now"}),
        ("post", f"/api/case/cases/{cid}/steps/3/auto", {}),
        ("post", f"/api/case/cases/{cid}/steps/3", {"state": "done", "manual": True}),
        ("post", f"/api/case/cases/{cid}/sheet", {}),
        ("post", f"/api/case/sheets/{sheet['id']}/tighten", {}),
        ("patch", f"/api/case/sheets/{sheet['id']}/lines/{line}", {"text": "late edit"}),
        ("patch", f"/api/case/cases/{cid}", {"question": "A late question?"}),
    ]
    for method, path, body in calls:
        r = member.post(path, json=body) if method == "post" else patch(member, path, body)
        assert r.status_code == 409, (path, r.status_code, r.text[:200])
        assert "halted" in r.json()["error"]["message"], path
    after = {t: [tuple(r) for r in con.execute(f"SELECT * FROM {t} ORDER BY id")] for t in before}
    assert after == before, "a halted case does not change"
    assert full.fake_ai.calls == []
    det = case_of(member, cid)
    assert det["runtime"]["standing"]["headline"] == "This case is halted."
    assert det["runtime"]["offers"] == [] and det["runtime"]["next"] is None
    assert len(det["runtime"]["steps"]) == 9


def test_another_members_case_is_a_miss_on_every_new_route(full, member):
    cid, refs = with_records(member)
    sheet = _sheet(member, cid)
    other, admin = full.login("member"), full.login("admin")
    for ac in (other, admin):
        for method, path, body in (
            ("post", f"/api/case/cases/{cid}/records", {"set_aside": refs}),
            ("post", f"/api/case/cases/{cid}/plan", {"refs": refs}),
            ("post", f"/api/case/cases/{cid}/reviews", {"run_id": "sr_x"}),
            ("post", f"/api/case/cases/{cid}/offers", {"id": "o", "decision": "not_now"}),
            ("post", f"/api/case/cases/{cid}/steps/2/auto", {}),
            ("get", f"/api/case/cases/{cid}/history", None),
            ("post", f"/api/case/sheets/{sheet['id']}/tighten", {}),
            ("patch", f"/api/case/sheets/{sheet['id']}/lines/{sheet['payload']['lines'][0]['id']}", {"removed": True}),
        ):
            r = (ac.get(path) if method == "get" else ac.post(path, json=body) if method == "post"
                 else patch(ac, path, body))
            assert r.status_code == 404 and r.json()["error"]["code"] == "not_found", (path, r.status_code)
    assert case_of(member, cid)["state"]["ignored"] == 0


def test_the_runtime_writes_need_the_store_consent(full, member):
    cid, refs = with_records(member)
    uid = member.user["id"]
    consent_mod.set_consent(uid, "store", False, actor_id=uid)
    for path, body in ((f"/api/case/cases/{cid}/records", {"set_aside": refs}),
                       (f"/api/case/cases/{cid}/plan", {"refs": sorted(refs)}),
                       (f"/api/case/cases/{cid}/reviews", {"run_id": "sr_x"}),
                       (f"/api/case/cases/{cid}/offers", {"id": "o", "decision": "not_now"}),
                       (f"/api/case/cases/{cid}/steps/2/auto", {}),
                       (f"/api/case/cases/{cid}/sheet", {})):
        r = member.post(path, json=body)
        assert r.status_code == 409 and r.json()["error"]["code"] == "consent_required", path
    # reading still works: the case shows where it stands
    assert len(case_of(member, cid)["runtime"]["steps"]) == 9


def test_one_card_that_cannot_be_read_does_not_take_the_case_down(full, member, monkeypatch):
    cid, _ = with_records(member)
    from balm.lanes.labs.engine import store as labs

    def broken(*a, **k):
        raise RuntimeError("synthetic failure with a secret in it")
    monkeypatch.setattr(labs, "list_reports", broken)
    monkeypatch.setattr(labs, "get_report", broken)
    det = case_of(member, cid)
    assert det["runtime"]["cards"]["labs"] == "unavailable"
    assert det["runtime"]["cards"]["visit"] == "ok"
    one = step(det, 1)
    assert "could not be opened" in words(one["needs"])
    assert "secret" not in json.dumps(det)
    sheet = _sheet(member, cid)
    assert "Lab results “Metabolic Panel”: this record could not be opened." in \
        [l["text"] for l in sheet["payload"]["lines"]]


def test_a_runtime_that_fails_whole_still_opens_the_case(full, member, monkeypatch):
    cid, _ = with_records(member)
    d(member.post(f"/api/case/cases/{cid}/steps/1", json={"state": "done"}))
    from balm.lanes.case import runtime as runtime_mod

    def boom(*a, **k):
        raise RuntimeError("synthetic failure")
    monkeypatch.setattr(runtime_mod, "evaluate", boom)
    det = case_of(member, cid)
    assert det["runtime"] is None and det["current_step"] == 2
    assert det["case"]["id"] == cid and len(det["links"]) == 3


# ------------------------------------------------- audit, export, delete
def test_the_new_actions_are_audited_without_content(full, member):
    cid, refs = with_records(member)
    d(member.post(f"/api/case/cases/{cid}/plan", json={"refs": sorted(refs)}))
    run = add_run(member, [])
    d(member.post(f"/api/case/cases/{cid}/reviews", json={"run_id": run}))
    d(member.post(f"/api/case/cases/{cid}/records", json={"set_aside": ["labs:something"]}))
    d(member.post(f"/api/case/cases/{cid}/steps/6/auto", json={}))
    sheet = _sheet(member, cid, questions=["A private question about my sugar?"])
    d(patch(member, f"/api/case/sheets/{sheet['id']}/lines/{sheet['payload']['lines'][2]['id']}",
            {"text": "A private rewrite."}))
    full.fake_ai.add_script(_reply_for(sheet, {}))
    d(member.post(f"/api/case/sheets/{sheet['id']}/tighten", json={}))
    events = [e for e in audit_mod.for_subject(member.user["id"], limit=300) if e["action"].startswith("case.")]
    actions = {e["action"] for e in events}
    assert {"case.records_add", "case.records_set_aside", "case.plan_approve", "case.review_link",
            "case.step_auto", "case.sheet_build", "case.sheet_edit", "case.sheet_tighten"} <= actions
    dump = json.dumps(events)
    for private in ("A private question", "A private rewrite", "Metabolic Panel", "Is my sugar"):
        assert private not in dump
    assert audit_mod.verify_chain().ok


def test_state_history_and_sheet_text_are_sealed_at_rest(full, member):
    cid, refs = with_records(member)
    marker = "SYNTHETIC_CASE_RUNTIME_PLAINTEXT_771"
    d(patch(member, f"/api/case/cases/{cid}", {"question": f"What about {marker}?"}))
    d(member.post(f"/api/case/cases/{cid}/plan", json={"refs": sorted(refs)}))
    sheet = _sheet(member, cid, questions=[f"{marker} question?"])
    d(patch(member, f"/api/case/sheets/{sheet['id']}/lines/{sheet['payload']['lines'][3]['id']}",
            {"text": f"{marker} line."}))
    # the state and the history are kept inside the case's own sealed meta
    store = store_for(member)
    assert marker in store.state(cid)["question"]
    assert {e["kind"] for e in store.events(cid)} == {"records_added", "case_details", "plan_approved",
                                                      "sheet_built", "sheet_edited"}
    con = db_mod.get_db()
    for table in ("case_cases", "case_steps", "case_links", "case_sheets"):
        for row in con.execute(f"SELECT * FROM {table}"):
            for value in tuple(row):
                blob = value if isinstance(value, bytes) else str(value).encode()
                assert marker.encode() not in blob, table
                assert b"Metabolic Panel" not in blob, table
                assert b"plan_approved" not in blob and b"approved the reading plan" not in blob, table
    # and no new table came with the runtime: a release with it needs no schema change
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'case_%'")}
    assert tables == {"case_cases", "case_steps", "case_links", "case_notes", "case_sheets"}


def test_the_account_export_carries_the_state_the_history_and_the_written_sheet(full, member):
    cid, refs = with_records(member)
    d(member.post(f"/api/case/cases/{cid}/plan", json={"refs": sorted(refs)}))
    d(member.post(f"/api/case/cases/{cid}/records", json={"set_aside": ["labs:another"]}))
    sheet = _sheet(member, cid, questions=["Is it rising?"])
    d(member.post(f"/api/case/sheets/{sheet['id']}/release", json={"confirm": True}))
    from types import SimpleNamespace
    from balm.lanes.case.routes import account_export
    uid = member.user["id"]
    rc = SimpleNamespace(user=SimpleNamespace(id=uid), db=db_mod.get_db(), ukey=keyring.for_user(uid))
    files = account_export(rc)
    payload = json.loads(files["cases.json"])
    assert payload["state"][cid]["plan"]["refs"] == sorted(refs)
    assert payload["state"][cid]["ignored"] == ["labs:another"]
    assert [e["kind"] for e in payload["history"][cid]][:2] == ["sheet_built", "records_set_aside"]
    assert payload["steps"][cid][0]["manual"] is False
    text = files[f"sheet-{cid}-v1.txt"].decode()
    assert "WHAT HAPPENED" in text and "[ ] Is it rising?" in text and "Released by its owner on " in text


def test_deleting_the_account_removes_the_state_and_the_history(full, member):
    cid, refs = with_records(member)
    d(member.post(f"/api/case/cases/{cid}/plan", json={"refs": sorted(refs)}))
    _sheet(member, cid)
    uid = member.user["id"]
    con = db_mod.get_db()
    store = store_for(member)
    assert store.state(cid)["plan"]["refs"] == sorted(refs) and len(store.events(cid)) >= 3
    from balm.lanes.case import LANE
    LANE.on_user_delete(uid)
    for table in ("case_sheets", "case_notes", "case_links", "case_steps", "case_cases"):
        assert con.execute(f"SELECT COUNT(*) FROM {table} WHERE user_id=?", (uid,)).fetchone()[0] == 0, table
    with pytest.raises(engine.NotFound):
        store.state(cid)
    with pytest.raises(engine.NotFound):
        store.events(cid)


# --------------------------------------------- the case lane on its own
def test_with_no_other_card_on_the_server_the_case_still_works(harness, member_alone=None):
    ac = harness.login("member")
    cid = d(ac.post("/api/case/cases", json={"title": "Knee pain after a fall"}))["case"]["id"]
    d(ac.post(f"/api/case/cases/{cid}/links", json={"step_n": 1, "kind": "imaging", "ref_id": "study-77",
                                                    "label": "Knee picture"}))
    det = d(ac.get(f"/api/case/cases/{cid}"))
    rt = det["runtime"]
    assert rt["cards"] == {"labs": "off", "imaging": "off", "records": "off", "visit": "off", "meds": "off",
                           "advocacy": "off", "insights": "off"}
    assert rt["records"] == {"linked": [{"ref": "imaging:study-77", "kind": "imaging", "ref_id": "study-77",
                                         "label": "Knee picture", "date": "", "found": False,
                                         "kind_words": "Imaging study", "href": "/app/imaging"}],
                             "new": [], "others": []}
    one = next(s for s in rt["steps"] if s["n"] == 1)
    assert one["status"] == "in_progress" and "could not be opened" in words(one["needs"])
    sheet = d(ac.post(f"/api/case/cases/{cid}/sheet", json={"questions": ["Do I need an X-ray?"]}))["sheet"]
    lines = [l["text"] for l in sheet["payload"]["lines"]]
    assert "Imaging study “Knee picture”: this record could not be opened." in lines
    assert sheet["payload"]["section_notes"] == {"medicines": "BALM could not read your medicine list here.",
                                                 "missing": "BALM could not check for missing records here."}
    assert ac.post(f"/api/case/cases/{cid}/reviews", json={"run_id": "sr_1"}).status_code == 404
    assert ac.post(f"/api/case/cases/{cid}/records", json={"add": ["labs:r1"]}).status_code == 404
