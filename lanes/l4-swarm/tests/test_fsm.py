"""S4-L4 pytest suite: happy path, gate-fail-stops-and-flags, recursion bound,
human-gate AND requirement, escalation triggers, chain verify + tamper detection."""
import json

import pytest

from attending import (AWAITING_HUMAN, ESCALATED, HALTED_FLAGGED, GATES,
                       TRANSITIONS, EzraChain, Phase, SwarmConfig)


# ---------- 1. happy path reaches HUMAN_GATE ----------

def test_happy_path_reaches_human_gate(attend):
    r = attend().run()
    assert r.phase == Phase.HUMAN_GATE.value
    assert r.status == AWAITING_HUMAN
    assert r.awaiting_human is True
    assert r.emitted is False          # the FSM itself never self-emits
    assert r.artifacts["adversary_survived"] is True
    assert r.artifacts["attested"] is True
    assert r.rounds == 2                # stub converges at round 2
    assert EzraChain.verify_chain(r.chain_path)


# ---------- 2. gate failure stops + flags, no confident output ----------

def test_gate_fail_stops_and_flags(attend):
    def bad_qc(state):
        return {"qc": {"purity_ok": False, "coverage_ok": True}, "raw_variants": []}
    att = attend(workers={Phase.P1_OMICS: bad_qc})
    r = att.run()
    assert r.status == HALTED_FLAGGED
    assert r.phase == Phase.P1_OMICS.value          # stopped at the failing source
    assert "gate_fail" in r.flags
    assert "qc_purity_coverage_pass" in (r.escalation_reason or "")
    assert "synthesis" not in r.artifacts           # never produced confident output
    assert r.emitted is False
    events = [e["event"] for e in EzraChain.events(r.chain_path)]
    assert "gate_fail" in events
    assert "transition" not in events[events.index("gate_fail"):]  # no proceed after fail
    assert EzraChain.verify_chain(r.chain_path)     # halt is still an intact chain


def test_gate_fail_at_p7_no_output(attend):
    def no_attest(state):
        return {"synthesis": "draft only", "adversary_survived": False, "attested": False}
    att = attend(workers={Phase.P7_SYNTHESIZE: no_attest})
    r = att.run()
    assert r.status == HALTED_FLAGGED
    assert r.phase == Phase.P7_SYNTHESIZE.value
    assert "gate_fail" in r.flags
    assert r.emitted is False


# ---------- 3. recursion bounded by max_wetlab_rounds ----------

def test_recursion_bound(attend):
    never = lambda s: {"converged": False, "update_note": "never converges"}
    cfg = SwarmConfig(max_wetlab_rounds=2)
    r = attend(workers={Phase.P6_UPDATE: never}, cfg=cfg).run()
    assert r.rounds == 2                            # exactly the bound, no more
    assert r.artifacts["p5_runs"] == 2              # exactly max wetlab executions
    assert r.status == ESCALATED
    assert "loop_guard" in r.escalation_reason
    assert r.phase == Phase.HUMAN_GATE.value        # escalated to human, not looped forever
    assert r.awaiting_human is True
    assert "escalation" in [e["event"] for e in EzraChain.events(r.chain_path)]


def test_recursion_bound_one(attend):
    never = lambda s: {"converged": False}
    r = attend(workers={Phase.P6_UPDATE: never},
               cfg=SwarmConfig(max_wetlab_rounds=1)).run()
    assert r.rounds == 1 and r.artifacts["p5_runs"] == 1
    assert r.status == ESCALATED


# ---------- 4. HUMAN_GATE requires adversary_survived AND attested ----------

@pytest.mark.parametrize("adv,att_ok", [(True, False), (False, True), (False, False)])
def test_human_gate_requires_both(attend, adv, att_ok):
    def synth(state):
        return {"synthesis": "draft", "adversary_survived": adv, "attested": att_ok}
    r = attend(workers={Phase.P7_SYNTHESIZE: synth}).run()
    assert r.status == HALTED_FLAGGED               # either missing -> gate fails
    assert r.phase == Phase.P7_SYNTHESIZE.value
    assert "gate_fail" in r.flags


def test_human_gate_both_true_passes(attend):
    def synth(state):
        return {"synthesis": "draft", "adversary_survived": True, "attested": True}
    r = attend(workers={Phase.P7_SYNTHESIZE: synth}).run()
    assert r.status == AWAITING_HUMAN and r.phase == Phase.HUMAN_GATE.value


# ---------- 5. escalation triggers (ambiguity / novel_resistance) ----------

def test_escalation_on_novel_resistance(attend):
    def surprise(state):
        return {"wetlab_results": [{"hyp_rank": 1, "round": 1}],
                "flags": ["novel_resistance"]}
    r = attend(workers={Phase.P5_WETLAB: surprise}).run()
    assert r.status == ESCALATED
    assert "novel_resistance" in r.flags
    assert r.phase == Phase.HUMAN_GATE.value
    assert r.emitted is False


def test_escalation_on_ambiguity(attend):
    def vague(state):
        return {"interpretations": [{"id": "SYN-VAR-1", "evidence_linked": True}],
                "flags": ["ambiguity"]}
    r = attend(workers={Phase.P3_INTERPRET: vague}).run()
    assert r.status == ESCALATED
    assert "ambiguity" in r.flags


def test_escalation_config_is_what_drives_it(attend):
    def vague(state):
        return {"interpretations": [{"id": "X", "evidence_linked": True}],
                "flags": ["ambiguity"]}
    cfg = SwarmConfig(escalate_to_human_on=["gate_fail"])   # ambiguity NOT an escalation
    r = attend(workers={Phase.P3_INTERPRET: vague}, cfg=cfg).run()
    assert r.status != ESCALATED                    # flag present but not escalated
    assert "ambiguity" in r.flags


# ---------- 6. chain integrity + tamper detection ----------

def test_chain_verifies_and_tamper_detected(attend, tmp_path):
    r = attend(case="chain-case").run()
    log = tmp_path / "logs" / "fsm.jsonl"
    assert EzraChain.verify_chain(log)
    lines = log.read_text().splitlines()
    assert len(lines) > 5
    # first record anchors at GENESIS
    first = json.loads(lines[0])
    assert first["prev"] == "GENESIS" and first["event"] == "case_open"
    # tamper: change a payload field mid-chain, keep hash as-is
    idx = 3
    rec = json.loads(lines[idx])
    rec["event"] = "TAMPERED"
    lines[idx] = json.dumps(rec)
    log.write_text("\n".join(lines) + "\n")
    assert not EzraChain.verify_chain(log)


def test_chain_tamper_deletion_detected(attend, tmp_path):
    r = attend(case="del-case").run()
    log = tmp_path / "logs" / "fsm.jsonl"
    lines = log.read_text().splitlines()
    del lines[2]                                    # remove a middle record
    log.write_text("\n".join(lines) + "\n")
    assert not EzraChain.verify_chain(log)


def test_chain_format_is_ezra(attend, tmp_path):
    attend(case="fmt-case").run()
    log = tmp_path / "logs" / "fsm.jsonl"
    for e in EzraChain.events(log):
        assert set(e) == {"case_id", "ts", "event", "payload", "prev", "hash"}


# ---------- 7. declarative table matches the spec ----------

def test_table_matches_spec():
    spec = [
        (Phase.P1_OMICS, Phase.P2_SUBTRACT, "qc_purity_coverage_pass"),
        (Phase.P2_SUBTRACT, Phase.P3_INTERPRET, "variant_read_evidence_pass"),
        (Phase.P4_HYPOTHESIZE, Phase.P5_WETLAB, "ranked_falsifiable_list_nonempty"),
        (Phase.P7_SYNTHESIZE, Phase.HUMAN_GATE, "adversary_survived_and_attested"),
    ]
    have = {(t.source, t.target, t.gate) for t in TRANSITIONS}
    for trio in spec:
        assert trio in have, trio
    rec = [t for t in TRANSITIONS if t.kind == "recursion"]
    assert len(rec) == 1
    assert (rec[0].source, rec[0].target) == (Phase.P6_UPDATE, Phase.P4_HYPOTHESIZE)
    assert rec[0].when == "not_converged"
    assert {(t.source, t.target) for t in TRANSITIONS if t.when == "converged"} == \
        {(Phase.P6_UPDATE, Phase.P7_SYNTHESIZE)}
    for g in ("intake_complete", "interpretation_recorded", "wetlab_results_recorded"):
        assert g in GATES


def test_escalation_config_defaults_spec():
    cfg = SwarmConfig()
    assert cfg.escalate_to_human_on == ["gate_fail", "ambiguity", "novel_resistance"]
