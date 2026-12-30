"""The operator's one-time timeline sweep (deploy/timeline_sweep.py).

Before release prod-20261110 a card that deleted a record left the record's
entries on the timeline. These tests build that state with the REAL cards: every
record is made through its card's own routes, and "deleted before the fix" is
the card's own delete route run with balm.core.timeline.remove switched off
(which is exactly what the old code did). The switched-off remove notes what
the card asked for, so the tests can hold the sweep to it: the sweep must find
what each card's delete route would have taken, and nothing else.

Synthetic data only.
"""
from __future__ import annotations

from contextlib import closing
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import time

import pytest

from balm import lanes
from balm.core import audit as audit_mod
from balm.core import crypto
from balm.core import db as db_mod
from balm.core import timeline as timeline_mod
from balm.lanes.insights import engine as insights_engine
from balm.testing import make_harness
from deploy import release
from deploy import timeline_sweep as sweep
from deploy import verify_audit_chain

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/lanes/imaging"))
import imaging_synthetic as synth  # noqa: E402

SCRIPT = ROOT / "deploy/timeline_sweep.py"
VCF = ("##fileformat=VCFv4.2\n##reference=GRCh38\n"
       "##FORMAT=<ID=GT,Number=1,Type=String,Description=\"genotype\">\n"
       "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tSYNPT1\n"
       "10\t94781859\trs4244285\tG\tA\t50\tPASS\t.\tGT\t0/1\n")


@pytest.fixture
def estate():
    h = make_harness(lanes=lanes.load_lanes())
    assert [lane.id for lane in h.app.state.lanes] == lanes.ENABLED
    yield h
    h.close()


def ok(r):
    assert r.status_code in (200, 201), r.text
    return r.json()["data"]


def patch(ac, path, body):
    return ok(ac._c.patch(path, json=body, headers=ac._headers()))


class BeforeTheFix:
    """Stands in for timeline.remove: takes nothing off the timeline (the old
    behaviour) and notes what the card asked to have removed."""

    def __init__(self):
        self.calls = []

    def __call__(self, user_id, **kw):
        self.calls.append((user_id, kw))
        return 0

    def whole_records(self):
        return [(u, kw) for u, kw in self.calls
                if not any(kw.get(k) is not None for k in ("kind", "occurred_at", "title", "limit"))]

    def parts(self):
        return [call for call in self.calls if call not in self.whole_records()]

    def ids(self):
        """The entries the cards' delete routes would have removed with their records.
        (Read through the person's own timeline: a reference from outside BALM,
        a trial number or a paper's id, is sealed in the entry and not a column.)"""
        found = set()
        for user_id, kw in self.whole_records():
            want = (kw["card"], kw["ref_type"], str(kw["ref_id"]))
            found.update(int(e["id"]) for e in timeline_mod.list(user_id, limit=100000)
                         if (e["card"], e["ref_type"], e["ref_id"]) == want)
        return found


@pytest.fixture
def old(monkeypatch):
    """Inside `with old.deleting():` the cards delete the way they did before the fix."""
    recorder = BeforeTheFix()
    real = timeline_mod.remove

    class Switch:
        calls = recorder

        @staticmethod
        def deleting():
            class _Ctx:
                def __enter__(self):
                    monkeypatch.setattr(timeline_mod, "remove", recorder)

                def __exit__(self, *exc):
                    monkeypatch.setattr(timeline_mod, "remove", real)
            return _Ctx()
    return Switch


# ------------------------------------------------------------- what is where
def rows():
    return [tuple(r) for r in db_mod.get_db().execute(
        "SELECT id, user_id, card, kind, occurred_at, title_enc, ref_type, ref_id, created"
        " FROM timeline_events ORDER BY id")]


def entry_ids():
    return {r[0] for r in rows()}


def audit_rows():
    return [tuple(r) for r in db_mod.get_db().execute("SELECT * FROM audit_log ORDER BY seq")]


def by_card_kind(ids):
    out = {}
    for r in rows():
        if r[0] in ids:
            out[(r[2], r[3])] = out.get((r[2], r[3]), 0) + 1
    return out


def secrets_of(*acs):
    """Every title, record id and account id an operator must never see."""
    words = set()
    for ac in acs:
        uid = ac.user["id"]
        words.add(uid)
        for e in timeline_mod.list(uid, limit=1000):
            words.update(w for w in (e["title"], e["ref_id"]) if w and len(w) > 5)
    return words


def data_dir(h) -> str:
    return h.settings.data_dir


# ------------------------------------------------------- the cards, for real
def visit(ac, **over):
    body = {"visit_date": "2026-06-15", "facility": "Quillfeather clinic", "provider": "Dr. Ada Fake",
            "reason": "synthetic knee review", "summary": "Fabricated summary."}
    body.update(over)
    v = ok(ac.post("/api/visit/visits", json=body))["visit"]
    fup = ok(ac.post(f"/api/visit/visits/{v['id']}/followups",
                     json={"text": "book the synthetic scan", "due": "2026-07-01"}))["followup"]
    att = ok(ac.upload(f"/api/visit/visits/{v['id']}/attachments",
                       files=[("file", ("referral-quillfeather.txt", b"synthetic referral", "text/plain"))]))
    return v, fup, att["attachments"][0]


def med(ac, name="Zytoquixinamine", stop=True):
    m = ok(ac.post("/api/meds/meds", json={"name": name, "dose": "10 mg", "route": "oral",
                                          "schedule": "1 tab mornings", "start_day": "2026-01-05"}))["med"]
    if stop:
        patch(ac, f"/api/meds/meds/{m['id']}", {"active": False})
    return m


def watch_item(ac, title="Synthetic quarterly panel", done=("2026-08-11",)):
    item = ok(ac.post("/api/watch/items", json={
        "title": title, "category": "lab", "cadence_n": 3, "cadence_unit": "m",
        "anchor_date": "2026-08-10", "artifact_ref": None, "note": ""}))["item"]
    events = [ok(ac.post(f"/api/watch/items/{item['id']}/done", json={"done_date": day}))["event"]
              for day in done]
    return item, events


def person(ac, name="Dr. Ada Fake"):
    return ok(ac.post("/api/careteam/people", json={
        "name": name, "role": "physician", "org": "Alpha Clinic", "notes": "desk phone only"}))["person"]


def record_item(ac, display="Asthma (synthetic)", code="195967001"):
    item = ok(ac.post("/api/records/items", json={
        "kind": "problem", "code": code, "code_system": "snomed", "display": display,
        "status": "active", "effective_dt": "2024-03-01", "source": "manual"}))["item"]
    patch(ac, f"/api/records/items/{item['id']}", {"status": "inactive"})  # a second entry for the item
    return item


def document(ac, name="discharge-quillfeather.pdf"):
    return ok(ac.upload("/api/records/documents",
                        files=[("file", (name, b"%PDF-1.4 synthetic", "application/pdf"))]))[0]["document"]


def paper(ac, doc_id):
    item = ok(ac.post("/api/library/items", json={
        "doc_id": doc_id, "title": f"Synthetic study {doc_id}", "journal": "Journal of Tests",
        "year": 2026, "authors": "Ada Synthetic", "tags": ["imaging"], "snippet": "synthetic", "score": 0.9}))["item"]
    note = ok(ac.post(f"/api/library/items/{item['id']}/notes", json={"body": "a synthetic reading note"}))["note"]
    return item, note


def lab_report(ac, value="102"):
    report_id = ok(ac.post("/api/labs/manual", json={
        "collected_at": "2026-03-14", "panel": "Metabolic Panel",
        "rows": [{"name": "Glucose", "value": value, "unit": "mg/dL", "range": "70-99"},
                 {"name": "Zzrombulin", "value": "42", "unit": "mg/dL"}]}))["report_id"]
    fact = next(f for f in ok(ac.get(f"/api/labs/reports/{report_id}"))["facts"] if f["needs_confirm"])
    ok(ac.post(f"/api/labs/facts/{fact['fact_id']}/confirm", json={"action": "confirm"}))
    return report_id


def _wait(ac, url, pick=lambda d: d):
    deadline = time.time() + 30
    while time.time() < deadline:
        job = pick(ok(ac.get(url)))
        if job["status"] in ("done", "failed"):
            assert job["status"] == "done", job
            return job
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def study(ac, note="Synthetic note on the quillfeather study"):
    """A study with a note and an AI draft (drafts are written the way the read job does)."""
    from balm.lanes.imaging.engine import store as imaging_store
    before = {s["id"] for s in ok(ac.get("/api/imaging/studies"))["studies"]}
    files = synth.make_ct(slices=2, study_date="20260301")
    body = ok(ac.upload("/api/imaging/upload",
                        [("file", (f"ct-{i}.dcm", data, "application/dicom")) for i, data in enumerate(files)]))
    _wait(ac, f"/api/imaging/jobs/{body['job_id']}")
    sid = next(s["id"] for s in ok(ac.get("/api/imaging/studies"))["studies"] if s["id"] not in before)
    n = ok(ac.post(f"/api/imaging/studies/{sid}/notes", json={"text": note}))
    uid = ac.user["id"]
    draft = imaging_store.save_draft(uid, crypto.keyring.for_user(uid), sid,
                                     {"label": "aiDraft", "status": "ok", "findings": []}, "synthetic-vision")
    timeline_mod.emit(uid, card="imaging", kind="ai_draft", occurred_at="2026-03-01",
                      title="AI draft ready for review (0 findings)", ref_type="draft", ref_id=draft["id"])
    return sid, n["id"]


def genome_file(ac, name="synthetic.vcf"):
    r = ac.upload("/api/genomics/upload", files=[("file", (name, io.BytesIO(VCF.encode()), "text/plain"))])
    assert r.status_code == 201, r.text
    f = r.json()["data"]["files"][0]
    _wait(ac, f"/api/genomics/jobs/{f['job_id']}", pick=lambda d: d["job"])
    return f["file_id"]


def trial_catalog(h):
    sample = json.loads((ROOT / "reference/trials-sample.json").read_text(encoding="utf-8"))
    ok(h.login("admin").post("/api/trials/catalog", json={"trials": sample, "source": "synthetic test load"}))
    return [row["nct_id"] for row in sample]


def save_trial(ac, nct):
    return ok(ac.post("/api/trials/saved", json={"nct_id": nct, "note": ""}))["saved"]


def trend_notes(ac, old):
    """Three AI notes on one lab trend, written through the Insights card (the
    estate's two lab reports give Glucose the two results a note needs), on a
    server where a trend keeps two: writing the third drops the oldest, and
    before the fix its entry stayed. -> (dropped, kept, newest) note ids."""
    def note():
        return ok(ac.post("/api/insights/explain", json={"group": "glu_serum"}))["explain"]["id"]

    with pytest.MonkeyPatch.context() as limit:
        limit.setattr(insights_engine, "MAX_EXPLAINS_PER_GROUP", 2)
        first_two = [note(), note()]
        with old.deleting():
            newest = note()
    left = {x["id"] for x in ok(ac.get("/api/insights/explains/glu_serum"))["explains"]}
    (dropped,) = [i for i in first_two if i not in left]
    (kept,) = [i for i in first_two if i in left]
    assert left == {kept, newest}
    return dropped, kept, newest


def kept_on_purpose(ac):
    """Entries that outlive what they point at ON PURPOSE (nothing behind these ids)."""
    uid = ac.user["id"]
    made = []
    for card, kind, ref_type in (
            ("proof", "pack", "proof_pack"), ("careteam", "pack", "pack"), ("careteam", "share", "pack"),
            ("careteam", "allow", "allow"), ("careteam", "revoke", "allow"), ("swarm", "run", "swarm_run"),
            ("genomics", "pgx_report", "genomics_pgx"), ("genomics", "rna_dataset", "genomics_rna_set"),
            ("insights", "analysis", "insights_run"), ("interview", "created", "interview"),
            ("trials", "case_link", "case"), ("case", "status", "case"), ("case", "released", "sheet"),
            ("account", "account.created", "user")):
        made.append(int(timeline_mod.emit(uid, card=card, kind=kind, occurred_at="2026-02-02",
                                          title=f"Kept on purpose {card} {kind}", ref_type=ref_type,
                                          ref_id="gone-" + os.urandom(4).hex())))
    return made


def build(h, old):
    """One account with a kept and a deleted-before-the-fix record in every card
    that deletes records. Returns what the tests need to know about it."""
    ac, bo = h.login(), h.login()
    ncts = trial_catalog(h)

    kept_visit, kept_fup, kept_att = visit(ac, facility="Larkspur clinic")
    gone_visit, _f, _a = visit(ac)
    kept_med, gone_med = med(ac, "Fabricatol"), med(ac)
    (kept_watch, kept_done), (gone_watch, _d) = (watch_item(ac, "Synthetic eye check", ("2026-08-12", "2026-08-12")),
                                                 watch_item(ac))
    kept_person, gone_person = person(ac, "Nurse Bo Fake"), person(ac)
    ok(ac.post(f"/api/careteam/people/{kept_person['id']}/allows",
               json={"scope": {"kind": "class", "cls": "imaging"}, "expires_on": "2027-06-01"}))
    kept_item, gone_item = record_item(ac, "Eczema (synthetic)", "43116000"), record_item(ac)
    kept_doc, gone_doc = document(ac, "kept-quillfeather.pdf"), document(ac)
    (kept_paper, kept_note), (gone_paper, _n) = paper(ac, "pubmed:90000001"), paper(ac, "pubmed:90000002")
    kept_report, gone_report = lab_report(ac, "95"), lab_report(ac)
    gone_ai_note, kept_ai_note, _newest = trend_notes(ac, old)  # dropped before the fix: its entry is still there
    (kept_study, kept_study_note), (gone_study, _sn) = study(ac, "Synthetic note that stays"), study(ac)
    kept_file, gone_file = genome_file(ac, "kept.vcf"), genome_file(ac, "gone.vcf")
    _kept_trial, gone_trial = save_trial(ac, ncts[0]), save_trial(ac, ncts[1])
    bo_trial = save_trial(bo, ncts[0])                      # bo will have no saved trial left
    bo_visit, _f2, _a2 = visit(bo, facility="Bo's own clinic")
    ok(bo.post(f"/api/trials/saved/{bo_trial['id']}/case", json={"case_id": "case-synthetic-1", "label": "x"}))
    case = ok(ac.post("/api/case/cases", json={"title": "Synthetic case", "condition": "synthetic"}))["case"]
    case_note = ok(ac.post(f"/api/case/cases/{case['id']}/notes", json={"body": "a synthetic case note"}))["note"]
    on_purpose = kept_on_purpose(ac)
    # an entry of mine that points at ANOTHER person's (existing) record is not mine to keep
    stray = int(timeline_mod.emit(ac.user["id"], card="visit", kind="visit", occurred_at="2026-01-01",
                                  title="Points at someone else's visit", ref_type="visit", ref_id=bo_visit["id"]))
    before = entry_ids()

    with old.deleting():
        # whole records
        ok(ac.delete(f"/api/visit/visits/{gone_visit['id']}"))
        ok(ac.delete(f"/api/meds/meds/{gone_med['id']}"))
        ok(ac.delete(f"/api/watch/items/{gone_watch['id']}"))
        ok(ac.delete(f"/api/careteam/people/{gone_person['id']}"))
        ok(ac.delete(f"/api/records/items/{gone_item['id']}"))
        ok(ac.delete(f"/api/records/documents/{gone_doc['id']}"))
        ok(ac.delete(f"/api/library/items/{gone_paper['id']}"))
        ok(ac.delete(f"/api/labs/reports/{gone_report}"))
        ok(ac.delete(f"/api/imaging/studies/{gone_study}"))
        ok(ac.delete(f"/api/genomics/files/{gone_file}"))
        whole = len(old.calls.calls)
        ok(ac.delete(f"/api/trials/saved/{gone_trial['id']}"))   # ac keeps one saved trial
        ok(bo.delete(f"/api/trials/saved/{bo_trial['id']}"))     # bo keeps none
        # parts of records that stay
        ok(ac.delete(f"/api/visit/followups/{kept_fup['id']}"))
        ok(ac.delete(f"/api/visit/visits/{kept_visit['id']}/attachments/{kept_att['id']}"))
        ok(ac.delete(f"/api/watch/items/{kept_watch['id']}/events/{kept_done[0]['id']}"))
        ok(ac.delete(f"/api/imaging/notes/{kept_study_note}"))
        # deletes that take nothing off the timeline, by design
        ok(ac.delete(f"/api/library/notes/{kept_note['id']}"))
        ok(ac.delete(f"/api/case/notes/{case_note['id']}"))
    assert entry_ids() == before, "the old delete left every entry behind"
    assert len(old.calls.whole_records()) == whole + 2 and len(old.calls.parts()) == 4

    trial_calls = [(u, kw) for u, kw in old.calls.whole_records() if kw["card"] == "trials"]
    trial_ids = {r[0] for r in rows() if r[2] == "trials" and r[6] == "trial"}
    bo_trial_ids = {r[0] for r in rows() if r[2] == "trials" and r[6] == "trial" and r[1] == bo.user["id"]}
    assert len(trial_calls) == 2 and len(trial_ids) == 3 and len(bo_trial_ids) == 1
    # A paper's id is sealed in its entries like a trial number, and ac still has
    # a saved paper: none of ac's library entries can be decided by the database.
    paper_ids = {r[0] for r in rows() if r[2] == "library" and r[6] == "doc"}
    assert len(paper_ids) == 4 and all(r[7] == "" for r in rows() if r[0] in paper_ids | trial_ids), \
        "saved and note entries of both papers; no paper id or trial number in a plain column"
    # What the cards would have removed, less what the database cannot decide
    # (ac's unsaved trial and ac's deleted paper: which trials and papers ac
    # still has saved is sealed), plus the stray.
    expected = (old.calls.ids() - (trial_ids - bo_trial_ids) - paper_ids) | {stray}
    assert any(kw == {"card": "insights", "ref_type": "insights_explain", "ref_id": gone_ai_note}
               for _u, kw in old.calls.whole_records()), "the card asks for the dropped note's entry to go"
    return {"ac": ac, "bo": bo, "expected": expected, "undecided": (trial_ids - bo_trial_ids) | paper_ids,
            "on_purpose": set(on_purpose), "before": before,
            "live": {"visit": kept_visit["id"], "meds": kept_med["id"], "watch": kept_watch["id"],
                     "careteam": kept_person["id"], "records": kept_item["id"], "document": kept_doc["id"],
                     "library": kept_paper["doc_id"], "labs": kept_report, "imaging": kept_study,
                     "genomics": kept_file, "insights": kept_ai_note}}


# ------------------------------------------------------------------ dry run
def test_dry_run_counts_what_each_cards_delete_would_have_removed_and_changes_nothing(estate, old, capsys):
    world = build(estate, old)
    expected = world["expected"]
    # (two fewer than before the paper's id was sealed in its entries: the
    # deleted paper's "saved" and "note" entries are undecided now, below)
    assert len(expected) >= 19 and len(world["undecided"]) == 6
    for card in ("visit", "meds", "watch", "careteam", "records", "imaging", "labs", "genomics", "trials",
                 "insights"):
        assert any(c == card for c, _k in by_card_kind(expected)), f"no deleted {card} record in this estate"
    assert any(c == "library" for c, _k in by_card_kind(world["undecided"])), "no deleted paper in this estate"

    con = db_mod.get_db()
    state = (rows(), audit_rows(), con.execute("PRAGMA data_version").fetchone()[0])
    files_before = {p.name: p.read_bytes() for p in Path(data_dir(estate), "audit").iterdir()}
    report = sweep.dry_run(Path(data_dir(estate)))
    assert sweep.main(["--data-dir", data_dir(estate)]) == 0
    assert (rows(), audit_rows(), con.execute("PRAGMA data_version").fetchone()[0]) == state, \
        "a dry run writes nothing: no entry, no audit row, no commit at all"
    assert {p.name: p.read_bytes() for p in Path(data_dir(estate), "audit").iterdir()} == files_before

    assert set(report.ids) == expected
    assert report.orphans == by_card_kind(expected)
    assert report.total == len(expected) and report.removed is None and report.failed == []
    assert report.accounts == {world["ac"].user["id"], world["bo"].user["id"]}
    assert report.undecided == by_card_kind(world["undecided"]) and report.undecided[("trials", "saved")] == 2, \
        "ac still has a saved trial and a saved paper: their entries are undecided"
    assert sum(n for (card, _k), n in report.undecided.items() if card == "library") == 4
    assert report.parts == {("visit", "followup"): 1, ("visit", "attachment"): 1,
                            ("watch", "done"): 1, ("imaging", "note"): 1}
    assert report.entries == len(world["before"])
    assert sum(report.kept.values()) + report.checked == report.entries
    for card, ref_type in (("proof", "proof_pack"), ("careteam", "allow"), ("careteam", "pack"),
                           ("trials", "case"), ("case", "case"), ("swarm", "swarm_run"), ("account", "user")):
        assert report.kept.get((card, ref_type)), f"{card}/{ref_type} is not a class the sweep looks at"

    out = capsys.readouterr().out
    assert "DRY RUN" in out and f"total {len(expected)} in 2 account(s)" in out
    assert "--apply --confirm" in out
    for (card, kind), n in by_card_kind(expected).items():
        assert any(line.split() == [card, kind, str(n)] for line in out.splitlines()), (card, kind, n)
    leaked = [w for w in secrets_of(world["ac"], world["bo"]) if w in out]
    assert leaked == [], "no title, record id or account id in the operator's output"


# -------------------------------------------------------------------- apply
def test_apply_removes_exactly_those_writes_one_audit_entry_and_a_second_run_removes_nothing(estate, old, capsys):
    world = build(estate, old)
    expected, before = world["expected"], world["before"]
    audit_before = audit_rows()
    counts = by_card_kind(expected)
    hidden = secrets_of(world["ac"], world["bo"])   # read now: the removed entries' titles too

    assert sweep.main(["--data-dir", data_dir(estate), "--apply", "--confirm"]) == 0
    assert entry_ids() == before - expected, "the orphans are gone and every other entry is still there"
    assert world["on_purpose"] <= entry_ids() and world["undecided"] <= entry_ids()

    # the audit log: nothing edited or removed, exactly one entry added, counts only
    after = audit_rows()
    assert after[:len(audit_before)] == audit_before and len(after) == len(audit_before) + 1
    entry = audit_mod._row_event(
        db_mod.get_db().execute("SELECT * FROM audit_log ORDER BY seq DESC LIMIT 1").fetchone())[0]
    assert entry["action"] == "timeline.orphan_sweep" and entry["actor_id"] is None
    assert entry["subject_user_id"] is None and entry["target_id"] is None and entry["ip"] is None
    meta = entry["meta"]
    assert meta["removed"] == len(expected) and meta["accounts"] == 2
    assert meta["undecided"] == len(world["undecided"]) == 6
    assert {k: v for k, v in meta.items() if "." in k} == {f"{c}.{k}": n for (c, k), n in counts.items()}
    assert all(type(v) is int for v in meta.values()), "numbers only: no title can be in it"
    assert audit_mod.verify_chain().ok
    assert verify_audit_chain.verify(Path(data_dir(estate), "balm.db"), Path(data_dir(estate), "audit")) == len(after)

    out = capsys.readouterr().out
    assert f"removed {len(expected)} entries" in out and "timeline.orphan_sweep" in out
    assert [w for w in hidden if w in out] == []

    # the live records still show on their cards' timelines, and still open
    ac, live = world["ac"], world["live"]
    left = {(e["card"], e["ref_id"]) for e in timeline_mod.list(ac.user["id"], limit=1000)}
    for card, ref in (("visit", live["visit"]), ("meds", live["meds"]), ("watch", live["watch"]),
                      ("careteam", live["careteam"]), ("records", live["records"]), ("records", live["document"]),
                      ("library", live["library"]), ("labs", live["labs"]), ("imaging", live["imaging"]),
                      ("genomics", live["genomics"]), ("insights", live["insights"])):
        assert (card, ref) in left, f"the kept {card} record lost its entry"
    assert ok(ac.get(f"/api/visit/visits/{live['visit']}"))["visit"]["id"] == live["visit"]

    # held to the cards: replaying each card's own removal finds nothing left to take
    # (but for the one trial and the one paper, with its note, that the database
    # could not decide), and the parts it would have taken one by one are all
    # still there for it
    for user_id, kw in old.calls.whole_records():
        n = timeline_mod.remove(user_id, **kw)
        undecided = {"trials": 1, "library": 2}.get(kw["card"], 0) if user_id == ac.user["id"] else 0
        assert n == undecided, kw
    assert [timeline_mod.remove(u, **kw) for u, kw in old.calls.parts()] == [1, 1, 1, 1]

    # again: nothing to remove, nothing removed; the run is still recorded
    state = entry_ids()
    assert sweep.main(["--data-dir", data_dir(estate), "--apply", "--confirm"]) == 0
    assert entry_ids() == state
    again = audit_rows()
    assert again[:len(after)] == after and len(again) == len(after) + 1
    assert json.loads(again[-1][7])["removed"] == 0
    assert "removed 0 entries" in capsys.readouterr().out
    assert audit_mod.verify_chain().ok


def test_apply_is_refused_without_confirm_and_confirm_alone_is_refused(estate, old, capsys):
    ac = estate.login()
    gone, _f, _a = visit(ac)
    with old.deleting():
        ok(ac.delete(f"/api/visit/visits/{gone['id']}"))
    state = (rows(), audit_rows())
    assert sweep.main(["--data-dir", data_dir(estate), "--apply"]) == 2
    assert sweep.main(["--data-dir", data_dir(estate), "--confirm"]) == 2
    assert (rows(), audit_rows()) == state
    assert "refused" in capsys.readouterr().err


# ------------------------------------------------------------ lookup errors
def test_a_lookup_that_fails_counts_nothing_as_orphaned_and_apply_then_removes_nothing(estate, old, capsys):
    ac = estate.login()
    gone_visit, _f, _a = visit(ac)
    gone_med = med(ac)
    with old.deleting():
        ok(ac.delete(f"/api/visit/visits/{gone_visit['id']}"))
        ok(ac.delete(f"/api/meds/meds/{gone_med['id']}"))
    visit_orphans = {r[0] for r in rows() if r[2] == "visit"}
    med_entries = {r[0] for r in rows() if r[2] == "meds"}
    assert len(visit_orphans) == 3 and len(med_entries) == 2
    state = (rows(), audit_rows())

    con = db_mod.get_db()
    con.execute("ALTER TABLE meds_list RENAME TO meds_list_away")  # the card's table cannot be read
    try:
        report = sweep.dry_run(Path(data_dir(estate)))
        assert report.failed == ["meds/med"]
        assert set(report.ids) == visit_orphans, "with no table to look in, every meds entry would 'have no record'"
        assert sweep.main(["--data-dir", data_dir(estate)]) == 1
        assert sweep.main(["--data-dir", data_dir(estate), "--apply", "--confirm"]) == 1
        out = capsys.readouterr().out
        assert "LOOKUP FAILED: meds/med" in out and "nothing was removed" in out
        assert (rows(), audit_rows()) == state, "not the meds entries, not the visit's either, and no audit entry"
    finally:
        con.execute("ALTER TABLE meds_list_away RENAME TO meds_list")
    assert sweep.main(["--data-dir", data_dir(estate), "--apply", "--confirm"]) == 0
    assert entry_ids() == set(), "with the table back, both deleted records' entries go"


def test_an_error_in_the_middle_of_the_sweep_rolls_everything_back(estate, old, monkeypatch, capsys):
    ac = estate.login()
    gone, _f, _a = visit(ac)
    with old.deleting():
        ok(ac.delete(f"/api/visit/visits/{gone['id']}"))
    state = (rows(), audit_rows())

    def broken(*a, **k):
        raise sqlite3.OperationalError("disk I/O error (synthetic)")
    monkeypatch.setattr(audit_mod, "record", broken)       # after the deletes, inside the same transaction
    assert sweep.main(["--data-dir", data_dir(estate), "--apply", "--confirm"]) == 1
    assert (rows(), audit_rows()) == state, "no removal without its audit entry"
    err = capsys.readouterr().err
    assert "nothing was removed" in err and "synthetic" not in err, "the error text is not echoed"

    def flaky(con, *, card, ref_type, records):
        raise sqlite3.DatabaseError("database disk image is malformed (synthetic)")
    monkeypatch.undo()
    monkeypatch.setattr(sweep.timeline, "orphaned", flaky)
    assert sweep.main(["--data-dir", data_dir(estate), "--apply", "--confirm"]) == 1
    assert (rows(), audit_rows()) == state
    assert "LOOKUP FAILED: visit/visit" in capsys.readouterr().out


def test_apply_refuses_a_database_it_would_have_to_migrate_or_that_has_no_audit_mirror(estate, old, tmp_path, capsys):
    ac = estate.login()
    gone, _f, _a = visit(ac)
    with old.deleting():
        ok(ac.delete(f"/api/visit/visits/{gone['id']}"))

    def copy(name, mirror):
        target = tmp_path / name
        target.mkdir()
        with closing(sqlite3.connect(target / "balm.db")) as dst:
            db_mod.get_db().backup(dst)
        if mirror:
            (target / "audit").mkdir()
        return target

    def content(directory):
        with closing(sqlite3.connect((directory / "balm.db").as_uri() + "?mode=ro", uri=True)) as con:
            return [con.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall()
                    for t in ("timeline_events", "audit_log", "schema_migrations")]

    bare = copy("bare", mirror=False)
    before = content(bare)
    assert sweep.main(["--data-dir", str(bare)]) == 0, "a dry run needs only the database file"
    assert sweep.main(["--data-dir", str(bare), "--apply", "--confirm"]) == 1
    assert "audit mirror directory is missing" in capsys.readouterr().err
    assert content(bare) == before and not (bare / "audit").exists()

    older = copy("older", mirror=True)
    with closing(sqlite3.connect(older / "balm.db")) as con, con:
        con.execute("DELETE FROM schema_migrations WHERE prefix='' AND version=4")
    before = content(older)
    assert sweep.main(["--data-dir", str(older), "--apply", "--confirm"]) == 1
    assert "older than this release" in capsys.readouterr().err
    assert content(older) == before

    assert sweep.main(["--data-dir", str(tmp_path / "nowhere")]) == 1
    assert sweep.main(["--data-dir", "relative/path"]) == 1
    assert "nothing was removed" in capsys.readouterr().err
    assert db_mod.get_db().execute("SELECT COUNT(*) FROM timeline_events").fetchone()[0] == 3, \
        "the estate's own database was never the target"


# ------------------------------------------------ as the operator runs it
def test_the_command_runs_beside_a_live_portal_as_its_own_process(estate, old, tmp_path):
    world = build(estate, old)
    expected, before = world["expected"], world["before"]
    hidden = secrets_of(world["ac"], world["bo"])
    env = {k: v for k, v in os.environ.items()
           if k not in ("PYTHONPATH", "PYTHONDONTWRITEBYTECODE", "BALM_DATA_DIR", "BALM_CURRENT")}

    def run(*args):
        return subprocess.run([sys.executable, str(SCRIPT), "--data-dir", data_dir(estate), *args],
                              cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120)

    state = (rows(), audit_rows())
    # the installed layout: the command alone in the ops kit, the code in a release
    # tree whose files are checksummed (a __pycache__ there fails `release.py verify`)
    kit, current = tmp_path / "balm-ops", tmp_path / "current"
    kit.mkdir()
    (kit / "timeline_sweep.py").write_bytes(SCRIPT.read_bytes())
    shutil.copytree(ROOT / "balm", current / "balm", ignore=shutil.ignore_patterns("__pycache__"))
    installed = subprocess.run([sys.executable, str(kit / "timeline_sweep.py"), "--data-dir", data_dir(estate)],
                               cwd=tmp_path, env={**env, "BALM_CURRENT": str(current)}, capture_output=True,
                               text=True, timeout=120)
    assert installed.returncode == 0, installed.stderr
    assert not list(tmp_path.rglob("__pycache__")), "the command writes no bytecode into the release or the kit"
    dry = run()
    assert dry.returncode == 0, dry.stderr
    assert installed.stdout == dry.stdout, "the ops-kit copy reports the same as the release's own copy"
    assert f"total {len(expected)} in 2 account(s)" in dry.stdout and "DRY RUN" in dry.stdout
    assert (rows(), audit_rows()) == state
    refused = run("--apply")
    assert refused.returncode == 2 and (rows(), audit_rows()) == state

    done = run("--apply", "--confirm")
    assert done.returncode == 0, done.stderr
    assert f"removed {len(expected)} entries" in done.stdout
    assert entry_ids() == before - expected
    assert [w for w in hidden if w in dry.stdout + dry.stderr + done.stdout + done.stderr] == []
    # the portal (this process) goes on writing to the same audit chain and mirror
    assert audit_mod.verify_chain().ok
    ok(world["ac"].post("/api/meds/meds", json={"name": "Afterwardsol", "dose": "5 mg", "route": "oral",
                                               "schedule": "nightly", "start_day": "2026-02-01"}))
    assert audit_mod.verify_chain().ok
    actions = [r[3] for r in audit_rows()]
    assert actions.count("timeline.orphan_sweep") == 1 and actions[-1] == "meds.add"

    again = run("--apply", "--confirm")
    assert again.returncode == 0 and "removed 0 entries" in again.stdout
    assert entry_ids() == before - expected | {r[0] for r in rows() if r[3] == "start" and r[0] not in before}


# ------------------------------------------------------- identity and wiring
def test_root_takes_the_database_owners_identity_before_anything_is_opened(monkeypatch, tmp_path):
    db_file = tmp_path / "balm.db"
    db_file.write_bytes(b"")
    calls = []
    real_stat = os.stat

    class Owned:
        st_uid, st_gid = 4242, 4343

    def stat(path, *args, **kwargs):  # only the database file is "owned by someone else"
        mine = isinstance(path, (str, os.PathLike)) and not args and not kwargs and Path(path) == db_file
        return Owned if mine else real_stat(path, *args, **kwargs)
    monkeypatch.setattr(sweep.os, "stat", stat)
    for name in ("setgroups", "setgid", "setuid"):
        monkeypatch.setattr(sweep.os, name, lambda value, name=name: calls.append((name, value)), raising=False)

    monkeypatch.setattr(sweep.os, "geteuid", lambda: 501)
    sweep.become_owner(db_file)
    assert calls == [], "an ordinary user stays who it is"

    monkeypatch.setattr(sweep.os, "geteuid", lambda: 0)
    sweep.become_owner(db_file)
    assert calls == [("setgroups", []), ("setgid", 4343), ("setuid", 4242)], "group first, then user"

    calls.clear()
    Owned.st_uid = 0
    sweep.become_owner(db_file)
    assert calls == [], "a root-owned database: nothing to hand over"
    with pytest.raises(sweep.SweepError):
        sweep.become_owner(tmp_path / "missing.db")


def test_the_rules_name_only_what_a_cards_delete_route_removes():
    """A static cross-check against the cards' source: every swept class is one a
    delete route hands to timeline.remove, and none of the classes a card keeps
    on purpose is swept."""
    swept = {(rule.card, rule.ref_type) for rule in sweep.RULES}
    assert len(swept) == len(sweep.RULES)
    removed_by_cards = set()
    import re
    for path in (ROOT / "balm/lanes").glob("*/routes.py"):
        text = path.read_text(encoding="utf-8")
        for call in re.finditer(r"timeline(?:_mod)?\.remove\((.*?)\)", text, re.S):
            card = re.search(r'card="([a-z_]+)"', call.group(1))
            ref_type = re.search(r'ref_type="([a-z_]+)"', call.group(1))
            assert card and ref_type, f"unreadable removal in {path.name}"
            removed_by_cards.add((card.group(1), ref_type.group(1)))
    assert swept <= removed_by_cards, "nothing is swept that its card does not itself remove on delete"
    # every class a delete route removed at the release that fixed deletion (a card
    # that learns to delete later removes its entries from its first day: no rule needed)
    # ... and the AI note Insights drops by itself to make room for a newer one
    assert swept == {("visit", "visit"), ("meds", "med"), ("watch", "watch_item"), ("careteam", "person"),
                     ("records", "records_item"), ("library", "doc"), ("imaging", "study"), ("imaging", "draft"),
                     ("labs", "labs_report"), ("labs", "labs_fact"), ("genomics", "genomics_file"),
                     ("trials", "trial"), ("insights", "insights_explain")}
    # Genomics learned to delete RNA datasets, comparisons and PGx reports with
    # their timeline entries in the same change, and Care team to delete a
    # person together with their permissions and packs (it used to refuse):
    # nothing was ever left behind, so these have no rule (see the note above).
    # The same holds for a case and its doctor sheets: until ERRATA E41 nothing in
    # a case could be deleted, and the delete routes remove their entries themselves.
    born_clean = {("genomics", "genomics_pgx"), ("genomics", "genomics_rna_set"),
                  ("genomics", "genomics_rna_cmp"),
                  ("careteam", "allow"), ("careteam", "pack"),
                  ("case", "case"), ("case", "sheet")}
    assert removed_by_cards - swept == born_clean, "a delete route removes a class the sweep has no rule for"
    for kept in (("proof", "proof_pack"), ("careteam", "allow"), ("careteam", "pack"), ("trials", "case"),
                 ("case", "case"), ("case", "sheet"), ("swarm", "swarm_run"), ("account", "user"),
                 ("genomics", "genomics_pgx"), ("insights", "insights_run"), ("interview", "interview")):
        assert kept not in swept
    # Two classes point at something from outside BALM, which the entry seals
    # (a trial number, a paper's id): the database cannot compare those, so
    # they are decided only for a person with no saved trial / paper left.
    assert {(r.card, r.ref_type) for r in sweep.RULES if r.sealed} == {("trials", "trial"), ("library", "doc")}
    assert all(column is None for r in sweep.RULES if r.sealed for _table, column in r.records)


def test_the_command_ships_in_the_release():
    listed = [name for name in (ROOT / "deploy/release-paths.txt").read_text().splitlines()
              if name and not name.startswith("#")]
    assert listed.count("deploy/timeline_sweep.py") == 1
    assert release.allowed("deploy/timeline_sweep.py")
    assert "balm/core/timeline.py" in listed
