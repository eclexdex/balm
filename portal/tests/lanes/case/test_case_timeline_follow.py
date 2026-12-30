"""A renamed case takes its timeline entries with it. Only the rename writes:
reading a case still writes nothing; and what is linked to the case (a
released sheet, a review) is found afterwards exactly as before, because
nothing holds the id of a case's own timeline entry. Synthetic data only."""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from balm.core import db as db_mod
from balm.core import timeline as timeline_mod
from balm.lanes import load_lanes
from balm.lanes.case import routes as case_routes
from balm.testing import make_harness

OLD, NEW = "Is my sugar going up?", "Is my blood sugar rising?"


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


def add_lab(ac, day, glucose) -> str:
    return d(ac.post("/api/labs/manual", json={
        "collected_at": day, "panel": "Metabolic Panel",
        "rows": [{"name": "Glucose", "value": glucose, "unit": "mg/dL", "range": "70-99"}]}), 201)["report_id"]


def add_run(ac, records: list[dict]) -> str:
    """A released Swarm review made with the Swarm lane's own store (no model)."""
    from balm.lanes.swarm.engine import store as swarm
    uid = ac.user["id"]
    rid = swarm.new_run(uid, question=OLD, records=records, job_id=None)
    payload = swarm.get(uid, rid)
    body = {k: payload[k] for k in ("question", "records", "roster", "claims", "groups", "dropped")}
    body["lit_hits"] = []
    body["synthesis"] = {"text": "Not resolved — AI draft.", "points": ["Glucose was above its range."],
                         "questions": ["Should the test be repeated?"]}
    swarm.update_payload(uid, rid, body)
    swarm.set_status(uid, rid, "held")
    swarm.set_status(uid, rid, "released", released=True)
    return rid


def record_events(ac, refs: list[str]) -> list[dict]:
    events = d(ac.get("/api/swarm/records"))["events"]
    out = []
    for ref in refs:
        card, ref_id = ref.split(":", 1)
        e = next(e for e in events if e["card"] == card and e["ref_id"] == ref_id)
        out.append({"id": str(e["id"]), "card": card, "kind": e["kind"], "title": e["title"],
                    "occurred_at": e["occurred_at"], "ref_type": e["ref_type"], "ref_id": ref_id})
    return out


def case_entries(uid) -> list[dict]:
    return sorted(timeline_mod.list(uid, cards=["case"], limit=-1), key=lambda e: e["id"])


def timeline_rows(uid) -> list[tuple]:
    """The person's timeline as it is stored: ids and sealed bytes."""
    return [tuple(bytes(v) if isinstance(v, (bytes, memoryview)) else v for v in r)
            for r in db_mod.get_db().execute(
                "SELECT * FROM timeline_events WHERE user_id=? ORDER BY id", (uid,))]


def worked_case(ac, question: str = ""):
    """A case with every kind of timeline entry it can have while it can still
    be renamed, a linked review and a released sheet. `question`: what the
    case asks, when that is not its name.
    -> (case id, record refs, run id, sheet id)."""
    refs = [f"labs:{add_lab(ac, '2026-06-02', '104')}", f"labs:{add_lab(ac, '2026-09-08', '112')}"]
    cid = d(ac.post("/api/case/cases", json={"title": OLD, "condition": "prediabetes"}))["case"]["id"]
    if question:
        assert patch(ac, f"/api/case/cases/{cid}", {"question": question}).status_code == 200
    assert d(ac.post(f"/api/case/cases/{cid}/records", json={"add": refs}))["added"] == 2
    d(ac.post(f"/api/case/cases/{cid}/notes", json={"body": "A synthetic note."}))
    d(ac.post(f"/api/case/cases/{cid}/steps/2", json={"state": "needs"}))
    d(ac.post(f"/api/case/cases/{cid}/status", json={"status": "halted", "reason": "synthetic pause"}))
    d(ac.post(f"/api/case/cases/{cid}/status", json={"status": "active"}))
    run = add_run(ac, record_events(ac, refs))
    d(ac.post(f"/api/case/cases/{cid}/reviews", json={"run_id": run}))
    sheet = d(ac.post(f"/api/case/cases/{cid}/sheet", json={"questions": ["Is it rising?"]}))["sheet"]
    d(ac.post(f"/api/case/sheets/{sheet['id']}/release", json={"confirm": True}))
    return cid, refs, run, sheet["id"]


def linked(ac, cid) -> dict:
    """What hangs on the case, as the card reads it."""
    det = d(ac.get(f"/api/case/cases/{cid}"))
    steps = {s["n"]: (s["status"], [i["text"] for i in s["evidence"]], [i["text"] for i in s["needs"]],
                      s.get("stale")) for s in det["runtime"]["steps"]}
    links = sorted((l["kind"], l["ref_id"], l["step_n"])
                   for l in d(ac.get(f"/api/case/cases/{cid}/links"))["links"])
    sheets = [(s["id"], s["version"], s["released_at"])
              for s in d(ac.get(f"/api/case/cases/{cid}/sheets"))["sheets"]]
    return {"steps": steps, "links": links, "sheets": sheets, "current": det["current_step"]}


# --------------------------------------------------------------------- the rename
def test_a_renamed_case_takes_its_timeline_entries_with_it(full, member):
    uid = member.user["id"]
    cid, _refs, _run, sheet_id = worked_case(member)
    before = case_entries(uid)
    assert sorted((e["kind"], e["title"]) for e in before) == sorted([
        ("created", f"Case opened: {OLD}"),
        ("note", f"Case note added: {OLD}"),
        ("status", f"Case waiting on you at step 2 (Approve the plan): {OLD}"),
        ("status", f"Case halted: {OLD}"),
        ("status", f"Case resumed: {OLD}"),
        ("sheet", f"Doctor sheet drafted (v1): {OLD}"),
        ("released", f"Doctor sheet released to care team (v1): {OLD}")])
    others = [r for r in timeline_rows(uid) if r[0] not in {e["id"] for e in before}]

    r = patch(member, f"/api/case/cases/{cid}", {"title": NEW})
    assert r.status_code == 200, r.text
    after = case_entries(uid)
    assert len(after) == len(before)
    assert not [e["title"] for e in after if OLD in e["title"]], "no entry keeps the old name"
    was = sorted((e["kind"], e["title"].replace(OLD, NEW), e["occurred_at"], e["ref_type"], e["ref_id"])
                 for e in before)
    now = sorted((e["kind"], e["title"], e["occurred_at"], e["ref_type"], e["ref_id"]) for e in after)
    assert now == was, "each entry keeps its day and what it points at; only the name changed"
    assert [e["ref_id"] for e in after if e["kind"] == "released"] == [sheet_id]
    assert [r for r in timeline_rows(uid) if r[0] not in {e["id"] for e in after}] == others, \
        "the entries of the other cards are not touched"

    # saving the same name again rewrites nothing
    stored = timeline_rows(uid)
    assert patch(member, f"/api/case/cases/{cid}", {"title": NEW}).status_code == 200
    assert timeline_rows(uid) == stored
    # nor does a change of something an entry does not say
    assert patch(member, f"/api/case/cases/{cid}", {"condition": "prediabetes, watched"}).status_code == 200
    assert patch(member, f"/api/case/cases/{cid}", {"question": "Is it rising, and how fast?"}).status_code == 200
    assert timeline_rows(uid) == stored


def test_another_case_and_another_person_keep_their_entries(full, member):
    uid = member.user["id"]
    mine = d(member.post("/api/case/cases", json={"title": OLD, "condition": ""}))["case"]["id"]
    second = d(member.post("/api/case/cases", json={"title": "Knee pain after a fall", "condition": ""}))["case"]["id"]
    sheet = d(member.post(f"/api/case/cases/{second}/sheet", json={"questions": ["Do I need an X-ray?"]}))["sheet"]
    d(member.post(f"/api/case/sheets/{sheet['id']}/release", json={"confirm": True}))
    other = full.login("member")
    theirs = d(other.post("/api/case/cases", json={"title": OLD, "condition": ""}))["case"]["id"]
    kept = [e for e in case_entries(uid) if e["ref_id"] in (second, sheet["id"])]
    assert sorted(e["kind"] for e in kept) == ["created", "released", "sheet"]
    kept_theirs = timeline_rows(other.user["id"])

    assert patch(other, f"/api/case/cases/{mine}", {"title": "Not mine"}).status_code == 404
    assert patch(member, f"/api/case/cases/{mine}", {"title": NEW}).status_code == 200
    assert [e["title"] for e in case_entries(uid) if e["ref_id"] == mine] == [f"Case opened: {NEW}"]
    assert [e for e in case_entries(uid) if e["ref_id"] in (second, sheet["id"])] == kept, \
        "the other case, and its released sheet, keep their own name"
    assert timeline_rows(other.user["id"]) == kept_theirs
    assert [e["title"] for e in case_entries(other.user["id"]) if e["ref_id"] == theirs] == [f"Case opened: {OLD}"]


def test_a_case_that_cannot_be_renamed_keeps_its_entries(full, member):
    """A halted case refuses the rename (409); nothing is rewritten then."""
    uid = member.user["id"]
    cid = d(member.post("/api/case/cases", json={"title": OLD, "condition": ""}))["case"]["id"]
    d(member.post(f"/api/case/cases/{cid}/status", json={"status": "halted", "reason": "synthetic"}))
    stored = timeline_rows(uid)
    assert patch(member, f"/api/case/cases/{cid}", {"title": NEW}).status_code == 409
    assert timeline_rows(uid) == stored


# ------------------------------------------------------- reading still writes nothing
def test_reading_a_renamed_case_writes_nothing(full, member):
    uid = member.user["id"]
    cid, *_ = worked_case(member)
    assert patch(member, f"/api/case/cases/{cid}", {"title": NEW}).status_code == 200
    con = db_mod.get_db()

    def footprint():
        rows = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                for t in ("case_cases", "case_steps", "case_links", "case_notes", "case_sheets",
                          "timeline_events", "audit_log", "swarm_runs", "jobs")}
        rows["timeline"] = timeline_rows(uid)
        rows["case"] = tuple(con.execute("SELECT * FROM case_cases WHERE id=?", (cid,)).fetchone())
        return rows

    before = footprint()
    first = d(member.get(f"/api/case/cases/{cid}"))
    second = d(member.get(f"/api/case/cases/{cid}"))
    d(member.get("/api/case/cases"))
    d(member.get("/api/case/summary"))
    d(member.get(f"/api/case/cases/{cid}/links"))
    d(member.get(f"/api/case/cases/{cid}/sheets"))
    d(member.get(f"/api/case/cases/{cid}/history"))
    d(member.get("/api/home/cards"))
    assert footprint() == before, "reading leaves no trace: no timeline entry is rewritten, no row, no audit entry"
    assert first == second and first["case"]["title"] == NEW


def test_the_follow_runs_from_the_rename_and_from_nowhere_else():
    """Structure: _follow_case is called once, in update_case. A read handler
    that called it would write on a read."""
    tree = ast.parse(Path(case_routes.__file__).read_text())
    callers = []
    for fn in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
        for call in [n for n in ast.walk(fn) if isinstance(n, ast.Call)]:
            if getattr(call.func, "id", None) in ("_follow_case", "follow"):
                callers.append((fn.name, call.func.id))
    assert sorted(callers) == [("_follow_case", "follow"), ("_follow_case", "follow"),
                               ("update_case", "_follow_case")]
    for module in ("runtime", "sources", "sheet", "wording", "engine"):
        text = (Path(case_routes.__file__).parent / f"{module}.py").read_text()
        assert "timeline_follow" not in text and "timeline.emit" not in text and "timeline.remove" not in text


# ------------------------------------------------------------------ links survive
def test_a_released_sheet_and_a_linked_review_are_found_as_before(full, member):
    """The case asks its own question here, so the name is only a name: the
    rename changes the timeline entries and nothing the case works out."""
    uid = member.user["id"]
    cid, refs, run, sheet_id = worked_case(member, question="Is my sugar going up, and how fast?")
    before = linked(member, cid)
    assert ("swarm", run, 7) in before["links"] and before["steps"][7][0] == "done"
    assert [s[0] for s in before["sheets"]] == [sheet_id] and before["sheets"][0][2] is not None
    printed = member.get(f"/api/case/sheets/{sheet_id}/print").text
    old_ids = {e["id"] for e in case_entries(uid)}

    assert patch(member, f"/api/case/cases/{cid}", {"title": NEW}).status_code == 200
    assert old_ids.isdisjoint({e["id"] for e in case_entries(uid)}), "every entry was written again"

    assert linked(member, cid) == before, "steps, links and sheets read exactly as before the rename"
    sheet = d(member.get(f"/api/case/sheets/{sheet_id}"))["sheet"]
    assert sheet["released_at"] is not None and sheet["case_id"] == cid
    assert member.get(f"/api/case/sheets/{sheet_id}/print").text == printed, "the released sheet is frozen"
    from balm.lanes.swarm.engine import store as swarm
    got = swarm.get(uid, run)
    assert got["status"] == "released"
    assert [f"{r['card']}:{r['ref_id']}" for r in got["records"]] == refs
    # the record entries a review is started with are not the case's: their ids are as they were
    assert [e["id"] for e in record_events(member, refs)] == [r["id"] for r in got["records"]]
    # and the entries still lead to the case and to the sheet
    after = case_entries(uid)
    assert {(e["ref_type"], e["ref_id"]) for e in after} == {("case", cid), ("sheet", sheet_id)}


def test_nothing_can_hold_the_id_of_a_cases_own_entry(full, member):
    """Why re-emitting is safe. A review is started with timeline entry ids,
    and a case's own entries are never among them: the picker does not offer
    them, and starting a review with one is refused."""
    from balm.lanes.swarm.engine.sources import SWARM_NOT_RECORDS

    assert "case" in SWARM_NOT_RECORDS
    cid, *_ = worked_case(member)
    uid = member.user["id"]
    mine = {str(e["id"]) for e in case_entries(uid)}
    picker = d(member.get("/api/swarm/records"))
    assert mine.isdisjoint({str(e["id"]) for e in picker["events"]})
    assert mine.isdisjoint({str(e["id"]) for e in picker["unread"]})
    # no table of the Cases card keeps a timeline entry's id
    con = db_mod.get_db()
    for (table,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'case_%'"):
        cols = [c["name"] for c in con.execute(f"PRAGMA table_info({table})")]
        assert not [c for c in cols if "event" in c.lower() or "timeline" in c.lower()], (table, cols)


# ---------------------------------------------------------------------- structure
def test_every_entry_the_card_writes_begins_in_a_way_the_rename_knows():
    """A new kind of entry needs its beginning added to _ENTRY_HEAD, or a
    rename would leave it under the old name."""
    tree = ast.parse(Path(case_routes.__file__).read_text())
    starts = set()
    for call in [n for n in ast.walk(tree) if isinstance(n, ast.Call)]:
        name = getattr(call.func, "id", None) or getattr(call.func, "attr", None)
        title = None
        if name == "_emit" and len(call.args) >= 4:
            title = call.args[3]
        elif name == "emit":
            title = next((k.value for k in call.keywords if k.arg == "title"), None)
        if title is None:
            continue
        while isinstance(title, ast.Subscript):       # f"..."[:120]
            title = title.value
        if isinstance(title, ast.Name):               # _emit's own pass-through of `title`
            continue
        assert isinstance(title, ast.JoinedStr), ast.dump(title)[:200]
        first = title.values[0]
        assert isinstance(first, ast.Constant), "a title begins with fixed words"
        starts.add(first.value)
    assert starts == {"Case opened: ", "Case ", "Case review due: ", "Case waiting on you at step ",
                      "Case note added: ", "Doctor sheet drafted (v", "Doctor sheet released to care team (v"}
    name = "A name: with a colon (v2)"
    for title in (f"Case opened: {name}", f"Case halted: {name}", f"Case resumed: {name}",
                  f"Case closed: {name}", f"Case waiting: {name}", f"Case review due: {name}",
                  f"Case waiting on you at step 7 (How it fits): {name}", f"Case note added: {name}",
                  f"Doctor sheet drafted (v12): {name}", f"Doctor sheet released to care team (v3): {name}"):
        head = case_routes._ENTRY_HEAD.match(title)
        assert head and title[head.end():] == name, title
    for title in ("Lab report added: 2 results", f"Something else: {name}", name):
        assert case_routes._ENTRY_HEAD.match(title) is None


def test_when_the_name_is_the_question_the_case_says_so_and_still_finds_everything(full, member):
    """A case with no question of its own asks its name. Renaming it then
    changes the question, and the case says the released sheet was written for
    the earlier one: its own reading of itself, as before this change. The
    review and the sheet are still found."""
    cid, _refs, run, sheet_id = worked_case(member)
    before = linked(member, cid)
    assert patch(member, f"/api/case/cases/{cid}", {"title": NEW}).status_code == 200
    after = linked(member, cid)
    assert after["links"] == before["links"] and after["sheets"] == before["sheets"]
    assert ("swarm", run, 7) in after["links"]
    assert after["steps"][7] == before["steps"][7], "the linked review reads as it did"
    assert after["steps"][8][1] == before["steps"][8][1], "the released sheet is still the case's sheet"
    assert after["steps"][8][3] == ["The question or the condition changed."]
