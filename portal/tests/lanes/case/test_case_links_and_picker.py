"""Two things a real review on the private mock showed (2026-11-10).

1. A case's linked records read as a title, a kind and a day: the server
   says them in plain words for every link, never the id of what it points at.
2. The offer to start (or re-run) a review counts and lists exactly what the
   Swarm's record picker decides at that moment, in the Swarm's own words. The
   Cases card holds no copy of that rule or of those words: it asks.

Synthetic data only."""
from __future__ import annotations

import re
import time
from pathlib import Path

import pytest

import case_worlds as W
from balm.core import db as db_mod
from balm.core import timeline as timeline_mod
from balm.lanes import load_lanes
from balm.lanes.case import routes as case_routes
from balm.lanes.case import runtime, sources
from balm.testing import make_harness

ID_SHAPED = re.compile(r"(?:\b[a-z]{1,4}_)?[0-9a-f]{16,}")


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


def settle(timeout: float = 60.0) -> None:
    """Wait until no background job is waiting or running (uploads are read in jobs)."""
    con = db_mod.get_db()
    t0 = time.time()
    while time.time() - t0 < timeout:
        if con.execute("SELECT COUNT(*) FROM jobs WHERE status IN ('queued','running')").fetchone()[0] == 0:
            return
        time.sleep(0.1)
    raise AssertionError("background jobs did not finish")


def add_lab(ac, day="2026-09-08", glucose="112") -> str:
    return d(ac.post("/api/labs/manual", json={
        "collected_at": day, "panel": "Metabolic Panel",
        "rows": [{"name": "Glucose", "value": glucose, "unit": "mg/dL", "range": "70-99"}]}), 201)["report_id"]


def add_study(ac) -> str:
    """One synthetic radiograph uploaded through the Imaging card (so it is on
    the timeline), with no report, note or AI read: nothing in it to read."""
    from test_case_runtime_api import synthetic_dicom

    r = ac.upload("/api/imaging/upload", [("file", ("synthetic.dcm", synthetic_dicom(), "application/dicom"))])
    job_id = d(r)["job_id"]
    for _ in range(300):
        job = d(ac.get(f"/api/imaging/jobs/{job_id}"))
        if job["status"] in ("done", "failed"):
            break
        time.sleep(0.1)
    assert job["status"] == "done" and job["result"]["ok"] == 1, job
    return job["result"]["studies"][0]["study_id"]


def add_document(ac) -> str:
    """A stored file nothing can be read from."""
    r = ac.upload("/api/records/documents",
                  [("file", ("clinic.pdf", b"%PDF-1.4 synthetic clinic letter", "application/pdf"))])
    return d(r)[0]["document"]["id"]


def newest_event_ids(uid) -> dict:
    """ref ("card:record id") -> the id of the newest timeline entry pointing at it."""
    out: dict = {}
    for e in timeline_mod.list(uid, limit=1000):
        out.setdefault(f"{e['card']}:{e['ref_id']}", str(e["id"]))
    return out


def swarm_words(code: str) -> str:
    """What the Swarm lane itself says for one of its reason codes."""
    from balm.lanes.swarm.engine import run as swarm_run
    from balm.lanes.swarm.engine import sources as swarm_sources
    return swarm_sources.EXISTS_WORDS.get(code) or swarm_run.TITLE_ONLY_WORDS.get(code) or ""


# ------------------------------------------------------------------ 1. links
def test_every_link_is_said_in_plain_words_and_never_by_the_id_it_points_at():
    recs = [W.lab("r_0123456789abcdef"), W.study("st_89abcdef01234567"), W.visit("v_1122334455667788")]
    run = W.run("sr_99aabbccddeeff00", created="2026-09-20T10:00:00+00:00")
    links = W.links_for(recs, [run], lost=["labs:r_deadbeefdeadbeef"])
    links.append(W.link("blob:00ff11ee22dd33cc44bb55aa66997788", created="2026-10-02T08:00:00+00:00"))
    links.append(W.link("library:pubmed:31415926", label="Sugar and diet, a synthetic paper"))
    links.append(W.link("genomics:gf_4455667788990011", label="gf_4455667788990011"))
    links.append(W.link(recs[0]["ref"], 4, label="My own name for it", lid="l-second"))
    world = W.world(recs, runs=[run], lost=["labs:r_deadbeefdeadbeef"])
    for ref, kind in (("blob:00ff11ee22dd33cc44bb55aa66997788", "blob"), ("library:pubmed:31415926", "library"),
                      ("genomics:gf_4455667788990011", "genomics")):
        world["linked"][ref] = {"kind": kind, "ref_id": ref.split(":", 1)[1], "ref": ref,
                                "label": sources.KIND_WORDS[kind], "date": "2026-10-02",
                                "href": sources.HREF[kind]}
    views = runtime.link_views(links, world)
    assert set(views) == {str(l["id"]) for l in links}, "one entry per link, by the link's own id"
    by = {l["ref_id"]: views[str(l["id"])] for l in links if l["id"] != "l-second"}
    assert by["r_0123456789abcdef"] == {
        "title": recs[0]["label"], "kind_words": "Lab results", "date": "2026-09-08",
        "linked_on": "2026-09-15", "found": True, "href": recs[0]["href"]}
    assert by["st_89abcdef01234567"]["kind_words"] == "Imaging study" and by["st_89abcdef01234567"]["date"] == "2026-09-10"
    assert by["v_1122334455667788"]["kind_words"] == "Visit"
    assert by["sr_99aabbccddeeff00"] == {
        "title": W.CASE["title"], "kind_words": "Swarm review", "date": "2026-09-20",
        "linked_on": "2026-09-15", "found": True, "href": "/app/swarm"}
    assert by["r_deadbeefdeadbeef"] == {
        "title": "Lab results", "kind_words": "Lab results", "date": "",
        "linked_on": "2026-09-15", "found": False, "href": "/app/labs"}
    assert by["00ff11ee22dd33cc44bb55aa66997788"]["title"] == "Stored file"
    assert by["00ff11ee22dd33cc44bb55aa66997788"]["date"] == "", "a stored file has a day it was linked, no day of its own"
    assert by["00ff11ee22dd33cc44bb55aa66997788"]["linked_on"] == "2026-10-02"
    assert by["pubmed:31415926"]["title"] == "Sugar and diet, a synthetic paper"
    assert by["gf_4455667788990011"]["title"] == "DNA/RNA file", "an id typed in as the name is not a name"
    assert views["l-second"]["title"] == "My own name for it", "the name the person gave the link comes first"
    for link in links:
        said = {k: v for k, v in views[str(link["id"])].items() if k != "href"}
        text = " ".join(str(v) for v in said.values())
        assert link["ref_id"] not in text and not ID_SHAPED.search(text), (link["ref_id"], said)
    assert W.evaluate(recs, w=world, links=links)["links"] == views, "the case's reading carries them"


def test_the_case_reply_says_each_link_in_plain_words(full, member):
    lab, study = add_lab(member), add_study(member)
    cid = d(member.post("/api/case/cases", json={"title": "Is my sugar going up?", "condition": ""}))["case"]["id"]
    assert d(member.post(f"/api/case/cases/{cid}/records", json={"add": [f"labs:{lab}", f"imaging:{study}"]}))["added"] == 2
    det = d(member.get(f"/api/case/cases/{cid}"))
    views = det["runtime"]["links"]
    assert set(views) == {l["id"] for l in det["links"]} and len(views) == 2
    by_kind = {l["kind"]: views[l["id"]] for l in det["links"]}
    assert by_kind["labs"]["title"] == "Metabolic Panel" and by_kind["labs"]["date"] == "2026-09-08"
    assert by_kind["labs"]["kind_words"] == "Lab results" and by_kind["labs"]["found"] is True
    assert by_kind["imaging"]["kind_words"] == "Imaging study" and by_kind["imaging"]["date"] == "2026-09-10"
    for link in det["links"]:
        said = " ".join(str(v) for k, v in views[link["id"]].items() if k != "href")
        assert link["ref_id"] not in said and link["id"] not in said and not ID_SHAPED.search(said)


# ------------------------------------------------------------- 2. the picker
def picker_says(ac, refs: list[str]) -> dict:
    """What GET /api/swarm/records says, right now, of the newest timeline
    entry of each record: ref -> {id, offered, read, code}."""
    ids = newest_event_ids(ac.user["id"])
    got = d(ac.get("/api/swarm/records?limit=1000"))
    offered = {str(e["id"]): str(e.get("note") or "") for e in got["events"]}
    unread = {str(e["id"]): str(e.get("reason") or "") for e in got["unread"]}
    out = {}
    for ref in refs:
        eid = ids[ref]
        out[ref] = {"id": eid, "offered": eid in offered, "read": eid in offered and not offered[eid],
                    "code": offered.get(eid) or unread.get(eid, "")}
    return out


def start_offer(ac, cid) -> dict:
    det = d(ac.get(f"/api/case/cases/{cid}"))
    return next(o for o in det["runtime"]["offers"] if o["kind"] == "start_review")


def test_the_review_offer_counts_and_lists_what_the_swarms_picker_decides(full, member):
    uid = member.user["id"]
    lab, study, doc = add_lab(member), add_study(member), add_document(member)
    settle()
    refs = [f"labs:{lab}", f"imaging:{study}", f"records:{doc}"]
    cid = d(member.post("/api/case/cases", json={"title": "Is my sugar going up?", "condition": ""}))["case"]["id"]
    assert d(member.post(f"/api/case/cases/{cid}/records", json={"add": refs}))["added"] == 3

    picker = picker_says(member, refs)
    assert picker[f"labs:{lab}"]["read"] is True, "the fixture has a record the Swarm would read"
    unreadable = [ref for ref in refs if not picker[ref]["read"]]
    assert unreadable, "and at least one it would not"

    con = db_mod.get_db()

    def footprint():
        return ({t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                 for t in ("timeline_events", "audit_log", "jobs", "swarm_runs", "case_cases", "case_links", "blobs")},
                [tuple(r) for r in con.execute("SELECT id, title_enc FROM timeline_events WHERE user_id=?", (uid,))])

    before = footprint()
    offer = start_offer(member, cid)
    assert footprint() == before, "asking the picker is a read: no row, no audit entry, no job"

    action = offer["action"]
    # the numbers are the picker's
    assert sorted(action["records"]) == sorted(p["id"] for p in picker.values() if p["offered"])
    assert action["read"] == sum(1 for p in picker.values() if p["read"])
    assert len(action["not_read"]) == len(unreadable)
    assert action["read"] + len(action["not_read"]) == len(refs) and action["left_out"] == []
    # and so are the words
    det = d(member.get(f"/api/case/cases/{cid}"))
    names = {r["ref"]: runtime.name_of({"label": r["label"], "date": r["date"], "kind": r["kind"]})
             for r in det["runtime"]["records"]["linked"]}
    assert sorted((x["name"], x["why"]) for x in action["not_read"]) == sorted(
        (names[ref], swarm_words(picker[ref]["code"])) for ref in unreadable)
    assert all(x["why"] for x in action["not_read"]), "each one says why, in the Swarm's words"
    body = offer["body"]
    assert f"A new Swarm review would read {action['read']} record" in body
    assert f"It would not read {len(unreadable)} record" in body
    for x in action["not_read"]:
        assert f"{x['name']}: {x['why']}" in body
    # the offer reads the same twice, and the list of cases does not ask the Swarm at all
    assert start_offer(member, cid) == offer


def test_what_the_offer_starts_is_what_the_swarm_accepts(full, member):
    """The records the offer names are entries the picker offers: starting a
    review with them is accepted by the Swarm card as it is."""
    lab, study = add_lab(member), add_study(member)
    settle()
    refs = [f"labs:{lab}", f"imaging:{study}"]
    cid = d(member.post("/api/case/cases", json={"title": "Is my sugar going up?", "condition": ""}))["case"]["id"]
    d(member.post(f"/api/case/cases/{cid}/records", json={"add": refs}))
    action = start_offer(member, cid)["action"]
    offered = {str(e["id"]) for e in d(member.get("/api/swarm/records?limit=1000"))["events"]}
    assert action["records"] and set(action["records"]) <= offered


def test_the_list_of_cases_and_the_tile_do_not_ask_the_swarm(full, member, monkeypatch):
    lab = add_lab(member)
    cid = d(member.post("/api/case/cases", json={"title": "Is my sugar going up?", "condition": ""}))["case"]["id"]
    d(member.post(f"/api/case/cases/{cid}/records", json={"add": [f"labs:{lab}"]}))
    asked = []
    from balm.lanes.swarm.engine import run as swarm_run
    real = swarm_run.readable_events

    def counted(user_id, events):
        asked.append(len(events))
        return real(user_id, events)

    monkeypatch.setattr(swarm_run, "readable_events", counted)
    d(member.get("/api/case/cases"))
    d(member.get("/api/home/cards"))
    assert asked == [], "a list shows no offer, so nothing there needs the Swarm's answer"
    d(member.get(f"/api/case/cases/{cid}"))
    assert len(asked) == 1, "the case page asks once"


# ----------------------------------------------- the runtime, on a hand-made world
def _picked(verdicts: dict):
    return lambda: verdicts


def test_the_offer_is_worded_from_the_pickers_answer():
    recs = [W.lab("r1", "2026-09-08"), W.study("s1", "2026-09-10"), W.doc("d1", "2026-09-02"), W.visit("v1", "2026-09-14")]
    w = W.world(recs)
    del w["event_ids"]["visit:v1"]                    # not on the timeline at all
    w["picker"] = _picked({
        "labs:r1": {"offered": True, "read": True, "why": ""},
        "imaging:s1": {"offered": True, "read": False, "why": "SWARM WORDS ONE"},     # offered, nothing in it read
        "records:d1": {"offered": False, "read": False, "why": "SWARM WORDS TWO"},   # not offered
    })
    offer = next(o for o in W.evaluate(recs, w=w)["offers"] if o["kind"] == "start_review")
    action = offer["action"]
    assert action["records"] == [w["event_ids"]["imaging:s1"], w["event_ids"]["labs:r1"]], \
        "what the picker offers, newest record first; the one it refuses is not started with"
    assert action["read"] == 1
    assert action["not_read"] == [
        {"name": runtime.name_of(recs[1]), "why": "SWARM WORDS ONE"},
        {"name": runtime.name_of(recs[2]), "why": "SWARM WORDS TWO"}]
    assert action["left_out"] == [runtime.name_of(recs[3])]
    assert "A new Swarm review would read 1 record for:" in offer["body"]
    assert (f"It would not read 2 records of this case: {runtime.name_of(recs[1])}: SWARM WORDS ONE; "
            f"{runtime.name_of(recs[2])}: SWARM WORDS TWO.") in offer["body"]
    assert "Not on your timeline, so left out: " + runtime.name_of(recs[3]) in offer["body"]


def test_when_the_picker_offers_nothing_there_is_no_offer_to_press():
    recs = [W.study("s1")]
    w = W.world(recs)
    w["picker"] = _picked({"imaging:s1": {"offered": False, "read": False, "why": "SWARM WORDS"}})
    assert not [o for o in W.evaluate(recs, w=w)["offers"] if o["kind"] == "start_review"]


def test_without_a_picker_to_ask_every_linked_record_on_the_timeline_counts_as_before():
    recs = [W.lab(), W.visit()]
    for w in (W.world(recs), dict(W.world(recs), picker=None), dict(W.world(recs), picker=_picked(None))):
        action = next(o for o in W.evaluate(recs, w=w)["offers"] if o["kind"] == "start_review")["action"]
        assert sorted(action["records"]) == ["40", "41"] and action["read"] == 2 and action["not_read"] == []


def test_a_picker_that_fails_does_not_take_the_case_down(full, member, monkeypatch):
    lab = add_lab(member)
    cid = d(member.post("/api/case/cases", json={"title": "Is my sugar going up?", "condition": ""}))["case"]["id"]
    d(member.post(f"/api/case/cases/{cid}/records", json={"add": [f"labs:{lab}"]}))
    from balm.lanes.swarm.engine import run as swarm_run

    def broken(user_id, events):
        raise OSError("synthetic: the Swarm cannot be asked")

    monkeypatch.setattr(swarm_run, "readable_events", broken)
    offer = start_offer(member, cid)
    assert offer["action"]["read"] == 1 and offer["action"]["not_read"] == []


# ------------------------------------------------------------------- structure
def test_the_cases_card_holds_no_copy_of_the_swarms_rule_or_words():
    """Cases asks the Swarm; it does not restate it. None of the Swarm lane's
    texts for why a record is not read appears in the Cases card's source, and
    the one place that asks is sources.Picker, through the Swarm's function."""
    from balm.lanes.swarm.engine import run as swarm_run
    from balm.lanes.swarm.engine import sources as swarm_sources

    texts = set(swarm_sources.EXISTS_WORDS.values()) | set(swarm_run.TITLE_ONLY_WORDS.values())
    assert len(texts) >= 8
    folder = Path(case_routes.__file__).parent
    for path in sorted(folder.glob("*.py")):
        source = path.read_text()
        for text in texts:
            assert text not in source, f"{path.name} repeats the Swarm's words: {text!r}"
    asks = [p.name for p in sorted(folder.glob("*.py")) if "readable_events" in p.read_text()]
    assert asks == ["sources.py"]
    page = sorted((folder.parents[2] / "static" / "lanes" / "case").glob("*.js"))
    assert [p.name for p in page] == ["model.js", "page.js"]
    for path in page:
        source = path.read_text()
        for text in texts:
            assert text not in source, f"{path.name} repeats the Swarm's words: {text!r}"
