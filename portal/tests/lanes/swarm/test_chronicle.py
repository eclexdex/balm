"""EVENTS lane: the run chronicle — real event history + model provenance.

Covers the recorder itself (shape, ordering, sanitising, the bounded record
with its clipping disclosed, frozen frames) and the instrumented real runner
(the synthetic FakeAI harness of test_swarm_run): failed seats, ordering
without hindsight, and encrypted readback through the store.
"""
from __future__ import annotations

import copy
import dataclasses
import json
import sys
from pathlib import Path

import pytest

from balm.core import ai as ai_mod
from balm.testing import FakeAI

from balm.lanes.swarm.engine import chronicle as C

sys.path.insert(0, str(Path(__file__).parent))
import test_swarm_run as T  # noqa: E402  the real synthetic runner harness


# ---------------------------------------------------------------- recorder

def test_record_shape_seq_and_sanitising():
    ch = C.Chronicle()
    ids = [0, 1, 2]
    ev = ch.record("read", "claims", seat="historian", label="kept 3",
                   detail="two\nlines   with\ttabs  here", claim_ids=ids,
                   seats=[{"role": "historian", "status": "done", "claims": 3},
                          {"role": "ghost", "status": "queued", "claims": "2"},
                          "not a dict"],
                   issues=[{"title": "Is the size measured?", "status": "open",
                            "positions": [{"seat": "x", "private": "thinking"}]}])
    assert set(ev) == {"seq", "phase", "label", "seat", "kind", "detail",
                       "claim_ids", "seats", "issues"}
    assert ev["seq"] == 0 and ev["kind"] == "claims" and ev["seat"] == "historian"
    assert "\n" not in ev["detail"] and "\t" not in ev["detail"]
    assert ev["detail"] == "two lines with tabs here"
    assert ev["claim_ids"] == [0, 1, 2]
    assert ev["seats"] == [{"role": "historian", "status": "done", "claims": 3},
                           {"role": "ghost", "status": "queued", "claims": 2}]
    # an issue frame carries title and status only — never positions, never
    # anything the seat said
    assert ev["issues"] == [{"title": "Is the size measured?", "status": "open"}]
    ch.record("respond", "table")
    ch.record("final", "final")
    seqs = [e["seq"] for e in ch.as_dict()["events"]]
    assert seqs == sorted(seqs) and len(seqs) == 3
    # a caller mutating the list it passed cannot reach back into the frame
    ids.append(99)
    assert ev["claim_ids"] == [0, 1, 2]


def test_bounded_record_discloses_its_clipping(monkeypatch):
    monkeypatch.setattr(C, "MAX_EVENTS", 10)
    ch = C.Chronicle()
    for i in range(30):
        ch.record("respond", "noise", detail=f"tick {i}")
    d = ch.as_dict()
    assert d["truncated"] is True
    assert d["dropped_events"] == 20
    assert len(d["events"]) == 10
    # the run-ending events keep reserved room: a clipped history still says how it ended
    ch.record("final", "final", detail="answer ready")
    ch.record("final", "failed", detail="run stopped")
    kinds = [e["kind"] for e in ch.as_dict()["events"]]
    assert kinds[-2:] == ["final", "failed"]
    assert not any(k == "noise" for k in kinds[-2:])


def test_as_dict_frames_are_frozen():
    ch = C.Chronicle()
    roster = [{"role": "historian", "stage": "reading", "claims": 1}]
    ch.record("read", "claims", seat="historian",
              seats=C.Chronicle.seats_state(roster), issues=[])
    frozen = ch.as_dict()
    snapshot_of_frozen = json.loads(json.dumps(frozen))
    roster[0]["stage"] = "failed"          # the run moves on
    roster[0]["claims"] = 9
    ch.record("final", "final")            # and later events arrive
    ch.model_call("historian", "chat-model", "dep-1")
    assert frozen == snapshot_of_frozen    # nothing reached back into it


class AttestAI(FakeAI):
    """FakeAI that attests deployment ids like the real client does (AIResult.
    model_id): historian and literature are served by one engine on every one
    of their turns, every other call by its own; the planner's reply came from
    the reasoning fallback."""

    SHARED = {"historian", "literature"}

    def chat(self, messages, *, role, purpose, user_id, **kw):
        result = super().chat(messages, role=role, purpose=purpose, user_id=user_id, **kw)
        seat = str(purpose).rsplit(".", 1)[-1]
        deployment = "dep-77" if seat in self.SHARED and str(purpose).startswith("swarm.") else \
            f"dep-{purpose}"
        # the harness FakeAI answers with its own lean result; attest like the
        # real client (balm.core.ai.AIResult carries model_id / fallback_from)
        return ai_mod.AIResult(text=result.text, model=result.model,
                               tokens_in=result.tokens_in, tokens_out=result.tokens_out,
                               model_id=deployment,
                               fallback_from="reason-fallback" if purpose == "swarm.plan" else None)


def _full_run(ai_class=FakeAI, **kw):
    runner, ai, lit, src = T.make_runner(**kw)
    runner.ai = ai = ai_class()
    T.script_rounds(ai)
    payload = runner.run("u1", "sr_test", "Is the nodule stable?", ["1", "2"])
    return runner, ai, payload


# ------------------------------------------------------- the real runner

def test_full_run_payload_carries_the_chronicle():
    _, _, payload = _full_run()
    old_keys = {"question", "records", "roster", "claims", "groups", "dropped",
                "lit_hits", "synthesis", "rounds", "plan"}  # the shape stands: additive only
    assert old_keys <= set(payload)
    ch = payload["chronicle"]
    assert ch["version"] == 1
    assert ch["truncated"] is False
    kinds = [e["kind"] for e in ch["events"]]
    for wanted in ("phase", "claims", "table", "final"):
        assert wanted in kinds, kinds
    assert kinds[-1] == "final"
    seqs = [e["seq"] for e in ch["events"]]
    assert seqs == list(range(len(seqs)))
    # every event frame carries its own public summaries, and no frame carries
    # more claims than existed when it was frozen (frames are ordered)
    seen_claim_ids: set[int] = set()
    for e in ch["events"]:
        assert set(e) == {"seq", "phase", "label", "seat", "kind", "detail",
                          "claim_ids", "seats", "issues"}
        assert e["claim_ids"] and isinstance(e["claim_ids"][0], int) if e["kind"] == "claims" else True
        for cid in e["claim_ids"]:
            assert cid in seen_claim_ids or cid >= max(seen_claim_ids, default=-1)
            seen_claim_ids.add(cid)
        for s in e["seats"]:
            assert set(s) == {"role", "status", "claims"}
        for i in e["issues"]:
            assert set(i) == {"title", "status"}
    # claims reference the payload's claim list by index, forever stable
    claims = payload["claims"]
    read_ids = {cid for e in ch["events"] if e["kind"] == "claims" for cid in e["claim_ids"]}
    assert read_ids and all(0 <= cid < len(claims) for cid in read_ids)


def test_first_read_is_frozen_apart_from_later_changes():
    _, _, payload = _full_run()
    ch = payload["chronicle"]
    assert ch["first"] is not None
    claims = payload["claims"]
    by_role = {}
    for idx, c in enumerate(claims):
        if c.get("round") == "read":
            by_role.setdefault(c["agent"], []).append(idx)
    first = {f["role"]: f for f in ch["first"]}
    for role, ids in by_role.items():
        assert first[role]["claims"] == ids
        assert first[role]["status"] == "done"
    # a seat that added claims later is listed by its READ claims only
    responder = next(r for r, f in first.items()
                     if any(c["agent"] == r and c.get("round") != "read" for c in claims))
    assert len(first[responder]["claims"]) < sum(1 for c in claims if c["agent"] == responder)


def test_failed_seat_is_an_immutable_checkpoint():
    runner, ai, _lit, _src = T.make_runner()
    # take the imaging reader out for its first read (scripted first: the
    # first reply matching a purpose is the one popped): the run answers without it
    ai.add_script("", purpose="swarm.agent.radiology", fail=True)
    T.script_rounds(ai)
    payload = runner.run("u1", "sr_test", "Is the nodule stable?", ["1", "2"])
    ch = payload["chronicle"]
    fails = [e for e in ch["events"] if e["kind"] == "seat_failed"]
    assert [e["seat"] for e in fails] == ["radiology"]
    assert fails[0]["detail"]  # a plain reason, never a stack trace
    assert all("\n" not in e["detail"] for e in ch["events"])
    # every later frame tells the truth about it, without hindsight backwards
    after = [e for e in ch["events"] if e["seq"] > fails[0]["seq"]]
    assert after and all(any(s["role"] == "radiology" and s["status"] == "failed" for s in e["seats"])
                         for e in after)
    before = [e for e in ch["events"] if e["seq"] < fails[0]["seq"]]
    assert all(not any(s["role"] == "radiology" and s["status"] == "failed" for s in e["seats"])
               for e in before)


def test_models_track_only_what_the_results_attest():
    _, _, payload = _full_run(AttestAI)
    models = {m["role"]: m for m in payload["chronicle"]["models"]}
    for role in T.READERS:
        m = models[role]
        assert m["calls"] >= 1 and m["model"] and m["model_id"]
    # a seat's own engine is visible by name: its last attested call's id
    # (the shape carries one attested deployment per seat, so the last stands)
    assert "radiology" in models["radiology"]["model_id"]
    # historian and literature run on one engine: that is visible, and is
    # never presented as independent corroboration
    assert models["historian"]["model_id"] == models["literature"]["model_id"] == "dep-77"
    assert "literature" in models["historian"]["same_model_as"]
    assert "historian" in models["literature"]["same_model_as"]
    assert models["radiology"]["same_model_as"] == []
    assert models["planner"]["fallback_from"] == "reason-fallback"
    assert models["referee"]["calls"] >= 1
    for m in models.values():
        assert set(m) == {"role", "model", "model_id", "fallback_from", "calls", "same_model_as"}
        assert " " not in (m["model_id"] or "")  # attested ids pass through plain


def test_frames_replay_without_hindsight_and_stay_frozen():
    runner, ai, _lit, _src = T.make_runner()
    T.script_rounds(ai)
    partials = []
    runner.run("u1", "sr_test", "Is the nodule stable?", ["1", "2"],
               progress=None, on_agent_done=lambda p: partials.append(copy.deepcopy(p)))
    assert partials, "the instrumented runner still emits live snapshots"
    sealed = [json.loads(json.dumps(p["chronicle"])) for p in partials]
    kinds_last = [p["chronicle"]["events"][-1]["kind"] for p in partials if p["chronicle"]["events"]]
    assert "final" not in kinds_last  # no partial frame references the ending
    # every snapshot's chronicle is a frozen frame: after the run finished,
    # each captured copy still says exactly what it said at its moment
    for snap, was in zip(partials, sealed):
        assert snap["chronicle"] == was
    # frames never point at claims that did not exist yet at their moment
    for p, was in zip(partials, sealed):
        n_claims = len(p["claims"])
        for e in was["events"]:
            assert all(0 <= cid <= n_claims for cid in e["claim_ids"])


def test_no_raw_text_leaks_into_the_record():
    _, _, payload = _full_run()
    blob = json.dumps(payload["chronicle"])
    # the record is plain statuses: the answer's words and the record titles
    # belong to the payload proper, not to the chronicle's frames
    for probe in ("synthesis", "record:1", "lung nodule", "study 1", "prompt", "http"):
        assert probe.lower() not in blob.lower(), probe


# ------------------------------------------------- store: encrypted readback

CHRONICLE_FIXTURE = {"version": 1,
                     "events": [{"seq": 0, "phase": "read", "label": "first read", "seat": "historian",
                                 "kind": "claims", "detail": "1 claim", "claim_ids": [0],
                                 "seats": [{"role": "historian", "status": "done", "claims": 1}],
                                 "issues": []}],
                     "first": [{"role": "historian", "claims": [0], "status": "done"}],
                     "models": [{"role": "historian", "model": "chat-model", "model_id": "dep-9",
                                 "fallback_from": None, "calls": 1, "same_model_as": []}],
                     "truncated": False, "dropped_events": 0}


def test_encrypted_readback_keeps_the_chronicle(harness):
    from balm.lanes.swarm.engine import store
    ac = harness.login()
    uid = ac.user["id"]
    run_id = store.new_run(uid, question="q", records=[{"id": "1"}], job_id=None)
    payload = {"question": "q", "records": [{"id": "1"}], "roster": [], "claims": [],
               "groups": [], "dropped": {"uncited": 0, "foreign": 0, "foreign_cites": 0},
               "lit_hits": [], "synthesis": None, "chronicle": CHRONICLE_FIXTURE}
    store.update_payload(uid, run_id, payload)
    got = store.get(uid, run_id)
    assert got["chronicle"] == CHRONICLE_FIXTURE  # get() spreads the decrypted payload
    # the blob on disk really is encrypted: no chronicle JSON in the raw row
    import sqlite3
    from balm.core import db
    con = db.get_db()
    row = con.execute("SELECT payload_enc FROM swarm_runs WHERE id=?", (run_id,)).fetchone()
    assert b"chronicle" not in bytes(row["payload_enc"])


def test_old_runs_without_a_chronicle_still_read(harness):
    """Older payloads never carried the key: reads, runs without one (progress
    only, on_agent_done None) and the store all keep working — chronicle is
    additive, never assumed."""
    from balm.lanes.swarm.engine import store
    ac = harness.login()
    uid = ac.user["id"]
    run_id = store.new_run(uid, question="q", records=[{"id": "1"}], job_id=None)
    store.update_payload(uid, run_id, {"question": "q", "records": [], "claims": [], "dropped": {}})
    assert "chronicle" not in store.get(uid, run_id)

    # a run whose recorder records nothing still finishes (non-review path)
    runner, ai, _lit, _src = T.make_runner()
    T.script_rounds(ai)
    payload = runner.run("u1", "sr_plain", "Is the nodule stable?", ["1", "2"])  # no on_agent_done
    assert payload["chronicle"]["version"] == 1 and payload["synthesis"]

def test_referee_and_reroutes_have_separate_deployment_receipts():
    _, ai, payload = _full_run(AttestAI)
    rows = [m for m in payload['chronicle']['models'] if m['role']=='referee']
    assert any(m['model_id']=='dep-swarm.referee' for m in rows)
    assert sum(m['calls'] for m in rows)==sum(str(c.get('purpose','')).startswith('swarm.referee') for c in ai.calls)
    ch=C.Chronicle()
    ch.model_call('reader','alias','first')
    ch.model_call('reader','alias','second')
    ch.model_call('reader','another')
    assert [(m['model_id'],m['calls']) for m in ch.as_dict()['models']]==[('first',1),('second',1),(None,1)]
