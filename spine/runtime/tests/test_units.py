"""Unit tests (in-process, no network, no ports). Run: .venv/bin/python -m pytest tests/test_units.py -q"""
import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

LANE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(LANE))

from runtime import engine as engine_mod  # noqa: E402
from runtime import humangate  # noqa: E402
from runtime.casestore import (CaseError, CaseStore, advance_existing, build_new_case,  # noqa: E402
                               validate_case)
from runtime.chainlog import KEYS, LaneChain  # noqa: E402
from runtime.engine import Engine  # noqa: E402
from runtime.settings import Settings  # noqa: E402
from vendor.config import SwarmConfig  # noqa: E402
from vendor.fsm import Phase  # noqa: E402

L4 = LANE.parents[1] / "lanes" / "l4-swarm" / "attending"


# ------------------------------------------------------------------ vendor provenance
@pytest.mark.parametrize("name", ["fsm", "chain", "config"])
def test_vendor_body_byte_identical(name):
    raw = (LANE / "vendor" / f"{name}.py").read_bytes()
    lines = raw.split(b"\n")
    assert lines[0].startswith(b"# ----") and b"VENDORED COPY" in lines[1]
    end = next(i for i in range(1, 20) if lines[i].startswith(b"# ----"))
    body = b"\n".join(lines[end + 1:])
    hdr_sha = next(l for l in lines[:end] if l.startswith(b"# Source sha256:")).split(b":")[1].strip().decode()
    assert hashlib.sha256(body).hexdigest() == hdr_sha
    attrib = (LANE / "vendor" / "ATTRIBUTION.md").read_text()
    assert hdr_sha in attrib
    if (L4 / f"{name}.py").exists():          # live cross-check against the l4 original (read-only)
        assert (L4 / f"{name}.py").read_bytes() == body


# ------------------------------------------------------------------ chain
def test_chain_genesis_verify_tamper(tmp_path):
    from vendor.chain import EzraChain as L4
    p = tmp_path / "chain" / "chain.jsonl"
    ch = LaneChain(p)
    r1 = ch.append("BS-20261103-0001", "a", {"x": 1})
    ch.append("BS-20261103-0001", "b", {"y": [1, 2]})
    ch.append("BS-20261103-0002", "c", {})
    assert r1["prev"] == "GENESIS" and tuple(sorted(r1)) == tuple(sorted(KEYS))   # ERRATA-1 sentinel
    assert L4.verify_chain(p) is True                     # cross-lane verifier = the l4 code path
    v = LaneChain.verify(p)
    assert v["ok"] and v["n"] == 3 and v["cases"] == 2 and v["l4_verify_chain"]
    lines = p.read_text().splitlines()
    rec = json.loads(lines[1]); rec["payload"]["y"] = [9]
    p.write_text("\n".join([lines[0], json.dumps(rec), lines[2]]) + "\n")
    assert not LaneChain.verify(p)["ok"] and L4.verify_chain(p) is False
    p.write_text("\n".join([lines[0], lines[2]]) + "\n")      # deletion breaks linkage
    assert not LaneChain.verify(p)["ok"]


def test_chain_legacy_genesis64_migration(tmp_path):
    from runtime.chainlog import LEGACY_GENESIS64, migrate_legacy
    from vendor.chain import _hash
    p = tmp_path / "chain.jsonl"
    rec = {"case_id": "BS-20261103-0009", "ts": "2026-11-03T08:00:00Z", "event": "old", "payload": {},
           "prev": LEGACY_GENESIS64}
    rec["hash"] = _hash(rec)
    p.write_text(json.dumps(rec) + "\n")
    before = p.read_bytes()
    m = migrate_legacy(p)
    assert m["migrated"] and Path(m["archive"]).read_bytes() == before        # byte-for-byte archive
    v = LaneChain.verify(p)
    assert v["ok"] and v["n"] == 1
    ev = LaneChain.events(p)[0]
    assert ev["event"] == "chain_migrated" and ev["payload"]["archived_head"] == rec["hash"]
    assert migrate_legacy(p)["migrated"] is False                              # idempotent


def test_chain_hash_matches_vendored_l4_algorithm(tmp_path):
    from runtime.workers import validate_bundle
    ok = {"synthetic": True, "variants": [{"id": "chr7:g.117559590A>G", "source": "public"}]}
    noop = {"synthetic": True, "variants": [{"id": "chr7:g.117559590A>A", "source": "public"}]}
    assert validate_bundle(ok) == [] and any("no-op" in e for e in validate_bundle(noop))   # ERRATA-1 #4
    from vendor.chain import _hash
    ch = LaneChain(tmp_path / "c.jsonl")
    r = ch.append("BS-20261103-0003", "e", {"k": "v"})
    body = {k: r[k] for k in r if k != "hash"}
    assert _hash(body) == r["hash"]
    assert hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest() == r["hash"]


# ------------------------------------------------------------------ case store
def _case(**kw):
    c = build_new_case({"patient_ref": "Patient/SYN-UNIT-1", "status": "ready"}, "BS-20261103-abcd")
    c.update(kw)
    return c


def test_case_schema_and_atomic_save(tmp_path):
    st = CaseStore(tmp_path / "cases")
    c = _case()
    assert validate_case(c) == []
    st.save(c)
    assert json.loads((tmp_path / "cases" / "BS-20261103-abcd.json").read_text()) == c
    assert st.stray_tmp_files() == []
    assert set(c) == set(json.loads((tmp_path / "cases" / "BS-20261103-abcd.json").read_text()))
    for bad in ({"case_id": "BS-1"}, {"status": "done"}, {"patient_ref": "Patient/real-person"},
                {"consent_id": "X"}, {"fsm_chain_head": "abc"}, {"observation_refs": ["Patient/x"]}):
        assert validate_case(_case(**bad)), bad
    extra = _case(); extra["bundle"] = {}
    assert validate_case(extra)
    with pytest.raises(CaseError):
        build_new_case({"patient_ref": "Patient/SYN-1", "status": "running"}, "BS-20261103-0004")
    with pytest.raises(CaseError):
        build_new_case({"patient_ref": "Patient/SYN-1", "phase": "P3"}, "BS-20261103-0004")


def test_case_advance_forward_only():
    c = _case(status="intake")
    c2 = advance_existing(c, {"status": "consent_pending", "consent_id": "CN-20261103-00aa"})
    assert c2["status"] == "consent_pending" and c2["consent_id"] == "CN-20261103-00aa"
    with pytest.raises(CaseError):
        advance_existing(c2, {"status": "intake"})
    with pytest.raises(CaseError):
        advance_existing(_case(status="running"), {"status": "ready"})
    with pytest.raises(CaseError):
        advance_existing(c, {"patient_ref": "Patient/SYN-OTHER"})


# ------------------------------------------------------------------ human gate
def test_human_gate_record_and_reply(tmp_path):
    rd = tmp_path / "replies"
    rec = humangate.build_record("2026-11-03T08:00:00.000Z", "BS-20261103-abcd", "awaiting_human",
                                 "q " * 500, ["chain:x"], rd)
    assert tuple(sorted(rec)) == tuple(sorted(humangate.RECORD_KEYS)) and len(rec["question"]) <= 600
    assert humangate.validate_record(rec, rd) == []
    assert humangate.validate_record({**rec, "gate": "nope"}, rd)
    assert humangate.validate_record({**rec, "extra": 1}, rd)
    assert humangate.validate_record({**rec, "reply_file": "/tmp/x.json"}, rd)
    inbox = tmp_path / "inbox.jsonl"
    _, a1 = humangate.append_inbox(inbox, rec)
    _, a2 = humangate.append_inbox(inbox, {**rec, "ts": "2026-11-03T08:00:01.000Z"})
    assert a1 and not a2 and len(inbox.read_text().splitlines()) == 1      # idempotent replay
    assert humangate.read_reply(rd, "BS-20261103-abcd") == (None, None, None)
    rd.mkdir()
    (rd / "BS-20261103-abcd.json").write_text("{bad")
    assert humangate.read_reply(rd, "BS-20261103-abcd")[2]
    (rd / "BS-20261103-abcd.json").write_text(json.dumps({"decision": "Approve", "notes": "ok"}))
    r, sha, err = humangate.read_reply(rd, "BS-20261103-abcd")
    assert err is None and r["decision"] == "approve" and len(sha) == 64
    assert humangate.classify_decision("approve") == "approve"
    assert humangate.classify_decision("maybe") == "unknown"


# ------------------------------------------------------------------ engine (stub workers)
def stub_workers(**over):
    def p0(c): return {"intake": {"bundle_loaded": True, "consent_recorded": True, "synthetic": True}}
    def p1(c): return {"qc": {"purity_ok": True, "coverage_ok": True}}
    def p2(c): return {"variant_evidence": [{"id": "SYN-VAR-1", "read_support": True}]}
    def p3(c): return {"interpretations": [{"id": "SYN-VAR-1", "acmg_class": "VUS", "source": "synthetic"}]}
    def p4(c): return {"hypotheses": [{"rank": 1, "variant": "SYN-VAR-1", "statement": "h", "falsifiable": True}]}
    def p5(c): return {"wetlab_results": [{"round": c.state.art("_wetlab_rounds")}]}
    def p6(c): return {"converged": c.state.art("_wetlab_rounds") >= 2}
    def p7(c): return {"synthesis": "s", "adversary_survived": True, "attested": True}
    w = {Phase.P0_INTAKE: p0, Phase.P1_OMICS: p1, Phase.P2_SUBTRACT: p2, Phase.P3_INTERPRET: p3,
         Phase.P4_HYPOTHESIZE: p4, Phase.P5_WETLAB: p5, Phase.P6_UPDATE: p6, Phase.P7_SYNTHESIZE: p7}
    w.update(over)
    return w


CONSENT = {"intake_complete": True, "http_status": 200, "response": {"reason": "ok"},
           "error": None, "consent_status": "active"}


@pytest.fixture
def env(tmp_path, monkeypatch):
    s = Settings()
    s.home = tmp_path / "home"
    s.inbox_path = tmp_path / "inbox.jsonl"
    s.replies_dir = tmp_path / "replies"
    s.ensure_dirs()
    state = {"consent": dict(CONSENT)}
    monkeypatch.setattr(engine_mod, "consent_recheck", lambda ctx: dict(state["consent"]))

    def make(workers=None, cfg=None, status="ready", patient="Patient/SYN-UNIT-1"):
        store = CaseStore(s.cases_dir)
        chain = LaneChain(s.chain_path)
        e = Engine(s, store, chain, cfg=cfg or SwarmConfig(), workers=workers or stub_workers())
        c = build_new_case({"patient_ref": patient, "status": status}, store.new_id())
        store.save(c)
        return e, c["case_id"]
    return s, make, state


def _drive(e, cid):
    assert e.claim(cid)
    return e.run_case(cid)


def _events(s, cid):
    return [r["event"] for r in LaneChain.events(s.chain_path, cid)]


def test_engine_happy_path_to_human_gate(env):
    s, make, _ = env
    e, cid = make()
    assert _drive(e, cid) == "awaiting_human"
    c = e.store.load(cid)
    assert c["phase"] == "HUMAN_GATE" and c["fsm_chain_head"] == LaneChain.events(s.chain_path, cid)[-1]["hash"]
    entered = [r["payload"]["phase"] for r in LaneChain.events(s.chain_path, cid) if r["event"] == "phase_enter"]
    for ph in Phase:
        assert ph.value in entered
    recs = humangate.inbox_records(s.inbox_path)
    assert len(recs) == 1 and recs[0]["gate"] == "awaiting_human"
    assert humangate.validate_record(recs[0], s.replies_dir) == []
    assert LaneChain.verify(s.chain_path)["ok"]
    assert json.loads((s.runs_dir / cid / "state.json").read_text())["data"]["_wetlab_rounds"] == 2


def test_engine_gate_fail_halts_flagged(env):
    s, make, _ = env
    e, cid = make(workers=stub_workers(**{Phase.P1_OMICS: lambda c: {"qc": {"purity_ok": False, "coverage_ok": True}}}))
    assert _drive(e, cid) == "halted_flagged"
    ev = _events(s, cid)
    assert "gate_fail" in ev and "transition" not in ev[ev.index("gate_fail"):]
    assert "P3_interpret" not in [r["payload"].get("phase") for r in LaneChain.events(s.chain_path, cid)]
    rec = humangate.inbox_records(s.inbox_path)[-1]
    assert rec["gate"] == "halted_flagged" and humangate.validate_record(rec, s.replies_dir) == []


def test_engine_consent_gate_false_at_p0(env):
    s, make, _ = env
    e, cid = make(workers=stub_workers(**{Phase.P0_INTAKE: lambda c: {"intake": {"bundle_loaded": True, "consent_recorded": False}}}))
    assert _drive(e, cid) == "halted_flagged"
    fails = [r for r in LaneChain.events(s.chain_path, cid) if r["event"] == "gate_fail"]
    assert fails[0]["payload"]["gate"] == "intake_complete"


def test_engine_loop_guard_escalates(env):
    s, make, _ = env
    e, cid = make(workers=stub_workers(**{Phase.P6_UPDATE: lambda c: {"converged": False}}),
                  cfg=SwarmConfig(max_wetlab_rounds=2))
    assert _drive(e, cid) == "awaiting_human"
    rec = humangate.inbox_records(s.inbox_path)[-1]
    assert rec["gate"] == "escalation" and "loop_guard" in rec["question"]
    assert json.loads((s.runs_dir / cid / "state.json").read_text())["data"]["_wetlab_rounds"] == 2


@pytest.mark.parametrize("adv,att", [(True, False), (False, True), (False, False)])
def test_engine_p7_and_semantics(env, adv, att):
    s, make, _ = env
    e, cid = make(workers=stub_workers(**{Phase.P7_SYNTHESIZE: lambda c: {"adversary_survived": adv, "attested": att}}))
    assert _drive(e, cid) == "halted_flagged"


def test_engine_escalation_flag(env):
    s, make, _ = env
    e, cid = make(workers=stub_workers(**{Phase.P3_INTERPRET: lambda c: {"interpretations": [{"id": "x"}], "flags": ["novel_resistance"]}}))
    assert _drive(e, cid) == "awaiting_human"
    assert humangate.inbox_records(s.inbox_path)[-1]["gate"] == "escalation"


def test_engine_consent_revoked_midrun(env):
    s, make, state = env
    def p1(c):
        state["consent"] = {**CONSENT, "intake_complete": False, "consent_status": "revoked"}
        return {"qc": {"purity_ok": True, "coverage_ok": True}}
    e, cid = make(workers=stub_workers(**{Phase.P1_OMICS: p1}))
    assert _drive(e, cid) == "revoked"
    assert "consent_revoked" in _events(s, cid)
    assert "P2_subtract" not in [r["payload"].get("phase") for r in LaneChain.events(s.chain_path, cid) if r["event"] == "phase_enter"]


class Crash(BaseException):
    pass


def test_engine_resume_after_crash(env):
    s, make, _ = env
    def boom(c):
        raise Crash()
    e, cid = make(workers=stub_workers(**{Phase.P4_HYPOTHESIZE: boom}))
    assert e.claim(cid)
    with pytest.raises(Crash):
        e.run_case(cid)
    assert e.store.load(cid)["status"] == "running"
    doc = json.loads((s.runs_dir / cid / "state.json").read_text())
    assert doc["phase"] == "P4_hypothesize" and not doc["done"]
    e2 = Engine(s, CaseStore(s.cases_dir), LaneChain(s.chain_path), cfg=SwarmConfig(), workers=stub_workers())
    assert e2.run_case(cid) == "awaiting_human"
    ev = LaneChain.events(s.chain_path, cid)
    assert any(r["event"] == "run_resume" for r in ev)
    assert [r["payload"]["phase"] for r in ev if r["event"] == "phase_enter"].count("P0_intake") == 1
    assert LaneChain.verify(s.chain_path)["ok"]


def test_engine_crash_loop_guard(env):
    s, make, _ = env
    def boom(c):
        raise Crash()
    e, cid = make(workers=stub_workers(**{Phase.P2_SUBTRACT: boom}))
    assert e.claim(cid)
    for _ in range(6):                      # 1 initial run + 5 resumes, all crash in P2
        with pytest.raises(Crash):
            e.run_case(cid)
    assert e.run_case(cid) == "halted_flagged"   # 6th resume trips the guard
    assert "crash-loop guard" in humangate.inbox_records(s.inbox_path)[-1]["question"]
    assert LaneChain.verify(s.chain_path)["ok"]


def test_engine_replies(env):
    s, make, _ = env
    s.replies_dir.mkdir(parents=True, exist_ok=True)
    e, a = make()
    _drive(e, a)
    (s.replies_dir / f"{a}.json").write_text(json.dumps({"decision": "approve", "notes": "synthetic ok"}))
    assert e.poll_reply(a) == "resolved" and e.store.load(a)["status"] == "resolved"
    assert e.poll_reply(a) is None                                   # processed once
    e2, b = make()
    _drive(e2, b)
    (s.replies_dir / f"{b}.json").write_text(json.dumps({"decision": "hmm"}))
    assert e2.poll_reply(b) is None and e2.store.load(b)["status"] == "awaiting_human"
    (s.replies_dir / f"{b}.json").write_text(json.dumps({"decision": "retry", "notes": "again"}))
    assert e2.poll_reply(b) == "ready"
    assert _drive(e2, b) == "awaiting_human"
    starts = [r for r in LaneChain.events(s.chain_path, b) if r["event"] == "run_start"]
    assert [r["payload"]["attempt"] for r in starts] == [1, 2]
    (s.replies_dir / f"{b}.json").write_text(json.dumps({"decision": "reject", "notes": "no"}))
    assert e2.poll_reply(b) == "halted_flagged"
    assert LaneChain.verify(s.chain_path)["ok"]


# ================================================================== ANKLE-GATE round 4 (subject_mode)
def test_covenant_hostport_and_allowlist():
    from runtime import covenant
    assert covenant.hostport("http://127.0.0.1:4000/v1") == "127.0.0.1:4000"
    assert covenant.hostport("http://runtime.internal:8004/v1") == "runtime.internal:8004"
    assert covenant.hostport("https://api.openai.com/v1") == "api.openai.com:443"   # default port expanded
    assert covenant.hostport("http://localhost:8090") == "localhost:8090"
    assert covenant.hostport("not a url") is None
    assert covenant.assert_endpoint("llm_gate", "http://127.0.0.1:4000/v1",
                                    ["127.0.0.1:4000", "runtime.internal:8004"]) == "127.0.0.1:4000"
    with pytest.raises(covenant.CovenantViolation) as ei:
        covenant.assert_endpoint("llm_gate", "https://api.openai.com/v1", ["127.0.0.1:4000"])
    assert ei.value.host == "api.openai.com:443"
    # a different port on an allowlisted host is NOT allowed (exact host:port)
    with pytest.raises(covenant.CovenantViolation):
        covenant.assert_endpoint("llm_gate", "http://127.0.0.1:9999/v1", ["127.0.0.1:4000"])


def test_covenant_preflight_report(tmp_path):
    from runtime import covenant
    from runtime.settings import Settings
    s = Settings()
    s.gate_base_url = "http://api.cloud.example/v1"
    s.local_allowlist = ["127.0.0.1:4000"]
    s.vision_base_url = "http://vision.cloud.example/v1"
    rep = covenant.assert_case_endpoints(s, "synthetic")
    assert rep["ok"] is True and rep["violation"] is None      # synthetic: no assertion, unchanged
    rep = covenant.assert_case_endpoints(s, "real")
    assert rep["ok"] is False
    assert rep["violation"]["endpoint"] == "llm_gate" and rep["violation"]["host"] == "api.cloud.example:80"
    assert rep["checked"]["vision_base_url"] == "BLOCKED:vision.cloud.example:80"
    s.gate_base_url = "http://127.0.0.1:4000/v1"
    s.vision_base_url = None
    rep = covenant.assert_case_endpoints(s, "real")
    assert rep["ok"] is True and rep["checked"] == {"llm_gate": "127.0.0.1:4000"}


def test_settings_allowlist_sources(tmp_path):
    import importlib
    import runtime.settings as settings_mod
    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps({"local_allowlist": ["10.1.2.3:9000", "127.0.0.1:4000"]}))
    os.environ["RUNTIME_CFG"] = str(cfg)
    os.environ.pop("RUNTIME_LOCAL_ALLOWLIST", None)
    try:
        s = settings_mod.Settings.from_env()
        assert s.local_allowlist == ["10.1.2.3:9000", "127.0.0.1:4000"]      # cfg.json wins over default
        os.environ["RUNTIME_LOCAL_ALLOWLIST"] = "127.0.0.1:4000,runtime.internal:8004"
        s = settings_mod.Settings.from_env()
        assert s.local_allowlist == ["127.0.0.1:4000", "runtime.internal:8004"]  # env replaces cfg.json
    finally:
        os.environ.pop("RUNTIME_LOCAL_ALLOWLIST", None)
        os.environ.pop("RUNTIME_CFG", None)
        importlib.reload(settings_mod)


def test_casestore_subject_mode():
    base = {"case_id": "BS-20261103-0a0a", "created_ts": "2026-11-03T00:00:00Z",
            "updated_ts": "2026-11-03T00:00:00Z", "status": "ready",
            "patient_ref": "Patient/SYN-ABC", "consent_id": None, "interview_id": None,
            "questionnaire_response_refs": [], "observation_refs": [], "document_refs": [],
            "phase": None, "fsm_chain_head": None}
    from runtime.casestore import subject_mode
    # absent = synthetic (legacy fixtures stay valid)
    assert not validate_case(dict(base)) and subject_mode(base) == "synthetic"
    # materialized on save
    st = CaseStore(tmp_path_store())
    saved = st.save(dict(base))
    assert saved["subject_mode"] == "synthetic"
    # real requires the Medplum UUID; SYN-* is a mislabel on a real case
    bad = dict(base, subject_mode="real")
    assert any("Medplum UUID" in e for e in validate_case(bad))
    good = dict(base, patient_ref="Patient/3f2504e0-4f89-11d3-9a0c-0305e82c3301",
                subject_mode="real")
    assert not validate_case(good) and subject_mode(good) == "real"
    # invalid enum
    assert any("subject_mode" in e for e in validate_case(dict(base, subject_mode="banana")))
    # unknown keys still rejected
    assert any("unknown case keys" in e for e in validate_case(dict(base, extra=1)))


def tmp_path_store():
    import tempfile
    d = tempfile.mkdtemp(prefix="ankle-units-")
    return Path(d)


def test_build_and_advance_subject_mode():
    body = {"patient_ref": "Patient/3f2504e0-4f89-11d3-9a0c-0305e82c3301", "status": "ready",
            "subject_mode": "real"}
    c = build_new_case(body, "BS-20261103-0b0b")
    assert c["subject_mode"] == "real"
    with pytest.raises(CaseError):
        build_new_case(dict(body, subject_mode="banana"), "BS-20261103-0c0c")
    with pytest.raises(CaseError):
        build_new_case({"patient_ref": "Patient/SYN-REAL-LABEL", "subject_mode": "real"},
                       "BS-20261103-0d0d")
    ex = dict(c)
    with pytest.raises(CaseError):
        advance_existing(ex, {"subject_mode": "synthetic"})       # immutable
    adv = advance_existing(ex, {"status": "ready"})               # same level is legal (no-op)
    assert adv["subject_mode"] == "real"


def test_validate_bundle_mode_matrix():
    from runtime.workers import validate_bundle
    syn = {"synthetic": True, "variants": [{"id": "SYN-VAR-X1", "source": "synthetic"}]}
    assert validate_bundle(syn) == []
    assert validate_bundle(syn, "real") != []                      # synthetic bundle cannot ride real
    real = {"synthetic": False, "variants": [{"id": "rs113993960", "source": "public"}]}
    assert validate_bundle(real, "real") == []
    assert validate_bundle(real) != []                             # synthetic:true required (rail 1)
    mixed = {"synthetic": False, "variants": [{"id": "SYN-VAR-X1", "source": "synthetic"},
                                              {"id": "rs113993960", "source": "public"}]}
    errs = validate_bundle(mixed, "real")
    assert any("cannot ride a real-subject case" in e for e in errs)
