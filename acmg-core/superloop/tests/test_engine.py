"""Offline self-tests for the super-loop runtime. No network, no LLM, no pytest:

    python superloop/tests/test_engine.py     # exits 0 on pass, 1 on failure

Covers the load-bearing guarantees: 8-phase flow over the blackboard, the P6 verification
gate + P7 human gate, hash-chained provenance integrity, the confident-wrong HALT, and the
vendored Robin BTL ranking.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # C:\BALM
sys.path.insert(0, str(ROOT))

from superloop.engine import SuperLoop, load_specs, RoleSpec  # noqa: E402
from superloop import ranking  # noqa: E402
from superloop import gates  # noqa: E402

HERE = Path(__file__).resolve().parent
DEMO_SPECS = ROOT / "superloop" / "demo_roles.json"
DEMO_CASE = ROOT / "superloop" / "cases" / "demo_case.json"

_failures: list[str] = []


def check(cond: bool, msg: str) -> None:
    print(("  ok  " if cond else " FAIL ") + msg)
    if not cond:
        _failures.append(msg)


def test_end_to_end_mock():
    print("test_end_to_end_mock")
    specs = load_specs(str(DEMO_SPECS))
    case = json.loads(DEMO_CASE.read_text(encoding="utf-8"))
    r = SuperLoop(specs, mode="mock").run(case)
    check(r["phases_run"] == ["P1", "P2", "P3", "P4", "P5", "P6", "P7", "P8"], "all 8 phases ran")
    check((r["verification"] or {}).get("arbiter") == "escalate", "P6 arbiter decided escalate")
    check((r["verification"] or {}).get("confident_wrong") == 0, "confident_wrong == 0")
    check((r["human_gate"] or {}).get("human_required") is True, "P7 human gate always requires a human")
    check(bool((r["human_gate"] or {}).get("assigned_to")), "a human is assigned")
    check(r["provenance_ok"] is True, "provenance chain verifies INTACT")
    check(r.get("recommendation") is not None, "a recommendation was synthesized")
    check(r.get("dossier") is not None, "a dossier was assembled")
    check(not r.get("halted"), "loop did not halt")


def test_confident_wrong_halts():
    print("test_confident_wrong_halts")
    specs = [
        RoleSpec.from_dict({"name": "ConfidentWrongGuard", "phase": "P6 Verification",
                            "writes": "cw_guard", "mock_output": {"confident_wrong": 2}}),
        RoleSpec.from_dict({"name": "EscalationArbiter", "phase": "P6 Verification",
                            "writes": "verification", "mock_output": {"decision": "refuse", "confident_wrong": 2}}),
        RoleSpec.from_dict({"name": "DossierWriter", "phase": "P8 Synthesis",
                            "writes": "dossier", "mock_output": {"summary": "should not be reached"}}),
    ]
    r = SuperLoop(specs, mode="mock").run({"id": "cw-test"})
    check(bool(r.get("halted")), "loop HALTS when confident_wrong > 0")
    check(r.get("dossier") is None, "no dossier emitted after a confident-wrong halt")
    check("P8" not in r["phases_run"] or r.get("dossier") is None, "P8 synthesis blocked by halt")


def test_btl_ranking_orders_correctly():
    print("test_btl_ranking_orders_correctly")
    # A consistently beats B and C; B beats C. Expect A > B > C.
    cands = [{"id": "A", "name": "A"}, {"id": "B", "name": "B"}, {"id": "C", "name": "C"}]
    vs = ([ranking.Verdict("A", "B")] * 3 + [ranking.Verdict("A", "C")] * 3 + [ranking.Verdict("B", "C")] * 3)
    block = ranking.rank_candidates(cands, vs)
    order = [row["name"] for row in block["ranked"]]
    check(order == ["A", "B", "C"], f"BTL order A>B>C (got {order})")
    check(block["top_hypothesis"] == "A", "top hypothesis is A")


def test_provenance_tamper_detected():
    print("test_provenance_tamper_detected")
    specs = load_specs(str(DEMO_SPECS))
    case = json.loads(DEMO_CASE.read_text(encoding="utf-8"))
    case = dict(case, id="tamper-test")
    SuperLoop(specs, mode="mock").run(case)
    from balm.config import CONFIG
    from balm.scribe import Scribe
    log = CONFIG.log_dir / "superloop_tamper-test.jsonl"
    check(Scribe.verify_chain(log) is True, "fresh chain verifies")
    lines = log.read_text(encoding="utf-8").splitlines()
    if len(lines) > 2:
        rec = json.loads(lines[1])
        rec["payload"] = {"tampered": True}
        lines[1] = json.dumps(rec)
        log.write_text("\n".join(lines) + "\n", encoding="utf-8")
        check(Scribe.verify_chain(log) is False, "tampering a record breaks chain verification")
    log.unlink(missing_ok=True)


def _gate_specs(extra: dict | None = None) -> list[RoleSpec]:
    """Minimal P6/P7 spec set; `extra` overrides individual role mock_outputs."""
    extra = extra or {}
    base = {
        "DiagnosisSynthesizer": {"phase": "P3 Diagnosis", "writes": "diagnosis",
                                 "mock_output": {"confidence": "high", "acmg_class": "benign"}},
        "ConfidentWrongGuard": {"phase": "P6 Verification", "writes": "cw_guard",
                                "mock_output": {"confident_wrong": 0}},
        "EscalationArbiter": {"phase": "P6 Verification", "writes": "verification",
                              "mock_output": {"decision": "resolve", "confident_wrong": 0}},
        "RiskClassGate": {"phase": "P7 Safety", "writes": "risk_gate",
                          "mock_output": {"risk_class": 1, "gated": False}},
        "HumanGateRouter": {"phase": "P7 Safety", "writes": "human_gate",
                            "mock_output": {"assigned_to": "clinician", "urgency": "routine"}},
        "DossierWriter": {"phase": "P8 Synthesis", "writes": "dossier",
                          "mock_output": {"summary": "ok"}},
    }
    for name, over in extra.items():
        base.setdefault(name, {"phase": "P6 Verification", "writes": name})
        base[name] = {**base[name], **over}
    return [RoleSpec.from_dict({"name": n, **d}) for n, d in base.items()]


def test_consent_gate_refuses_without_consent():
    print("test_consent_gate_refuses_without_consent")
    r = SuperLoop(_gate_specs(), mode="mock").run({"id": "no-consent"})  # no consent key
    check((r["consent_gate"] or {}).get("verdict") == gates.REFUSE, "G0 refuses a case with no consent record")
    check(bool(r.get("halted")), "loop halts at the consent gate")
    check(r["phases_run"] == [], "no phase runs without consent")
    check(r.get("dossier") is None, "no dossier without consent")


def test_consent_gate_blocks_egress():
    print("test_consent_gate_blocks_egress")
    case = {"id": "edge-only", "risk_class": 1, "consent": {"data_sharing": "edge-only"}}
    r = SuperLoop(_gate_specs(), mode="mock").run(case)
    check((r["human_gate"] or {}).get("egress_blocked") is True, "edge-only consent blocks data egress at the human gate")


def test_class3_gate_forces_escalation_everywhere():
    print("test_class3_gate_forces_escalation_everywhere")
    case = {"id": "class3", "risk_class": 3, "consent": {"data_sharing": "edge-only"}}
    specs = _gate_specs({  # a clean, high-confidence resolve that MUST be clamped by Class-3
        "EscalationArbiter": {"mock_output": {"decision": "resolve", "confident_wrong": 0}},
        "ManagementPlanner": {"phase": "P4 Care", "writes": "care",
                              "mock_output": {"treatment_recommendation": "off-label gene therapy trial"}},
    })
    r = SuperLoop(specs, mode="mock").run(case)
    check((r["human_gate"] or {}).get("class3_gated") is True, "Class-3 routed to board at the human gate")
    # the class-3 gate, called directly, blocks a novel-therapeutic action w/o board sign-off
    c3 = gates.class3_gate({"care": {"treatment_recommendation": "off-label gene therapy trial"},
                            "risk_gate": {"risk_class": 3}}, after_phase="P7")
    check(c3.verdict in (gates.REFUSE,), "Class-3 novel-therapeutic w/o board sign-off is REFUSED")
    check(bool(c3.detail.get("blocked_actions")), "novel-therapeutic action is blocked from emission")


def test_verification_gate_clamps_resolve_when_balm_escalates():
    print("test_verification_gate_clamps_resolve_when_balm_escalates")
    bb = {
        "diagnosis": {"confidence": "high"},
        "cw_guard": {"confident_wrong": 0},
        "verification": {"decision": "resolve", "confident_wrong": 0},
        "balm": {"available": True, "any_escalated": True, "any_refused": False,
                 "results": [{"variant": "v1", "spine_ok": True}]},
    }
    gv = gates.verification_gate(bb)
    check(gv.verdict == gates.ESCALATE, "role RESOLVE is clamped to ESCALATE when BALM escalated")
    check(gv.human_required is True, "escalation forces a human")


def test_verification_gate_refuses_on_unclean_spine():
    print("test_verification_gate_refuses_on_unclean_spine")
    bb = {
        "diagnosis": {"confidence": "high"}, "cw_guard": {"confident_wrong": 0},
        "verification": {"decision": "resolve"},
        "balm": {"available": True, "results": [{"variant": "v1", "spine_ok": False}]},
    }
    gv = gates.verification_gate(bb)
    check(gv.verdict == gates.REFUSE, "an unclean verification spine forces REFUSE")


def test_verification_gate_resolves_when_clean():
    print("test_verification_gate_resolves_when_clean")
    bb = {
        "diagnosis": {"confidence": "high"}, "cw_guard": {"confident_wrong": 0},
        "verification": {"decision": "resolve", "confident_wrong": 0},
        "balm": {"available": True, "any_escalated": False, "any_refused": False,
                 "results": [{"variant": "v1", "spine_ok": True}]},
    }
    gv = gates.verification_gate(bb)
    check(gv.verdict == "resolve", "clean spine + cw=0 + BALM resolve + high confidence => resolve")


def test_recursion_bound_terminates():
    print("test_recursion_bound_terminates")
    # P8 always asks to recurse; the engine must stop at MAX_RECURSION_DEPTH.
    specs = _gate_specs({
        "RecommendationSynthesizer": {"phase": "P8 Synthesis", "writes": "recommendation",
                                      "mock_output": {"recurse": True, "human_review_required": True}},
    })
    case = {"id": "recurse", "risk_class": 1, "consent": {"data_sharing": "edge-only"}}
    r = SuperLoop(specs, mode="mock").run(case)
    check(r["recursions"] == gates.MAX_RECURSION_DEPTH, f"recursion stops at the bound ({gates.MAX_RECURSION_DEPTH})")
    check((r["recursion_gate"] or {}).get("verdict") == gates.ESCALATE, "hitting the bound escalates to a human")


def test_human_always_required_on_escalate():
    print("test_human_always_required_on_escalate")
    case = {"id": "human", "risk_class": 2, "consent": {"data_sharing": "edge-only"},
            "presentation": "acute rapidly progressive seizures"}
    r = SuperLoop(_gate_specs({"DiagnosisSynthesizer": {"phase": "P3 Diagnosis", "writes": "diagnosis",
                                                        "mock_output": {"confidence": "low"}}}),
                  mode="mock").run(case)
    check(r.get("human_required") is True, "a human is always required")
    check((r["human_gate"] or {}).get("urgency") == "stat", "phenotype red-flag (seizure) raises urgency to stat")


if __name__ == "__main__":
    test_end_to_end_mock()
    test_confident_wrong_halts()
    test_btl_ranking_orders_correctly()
    test_provenance_tamper_detected()
    test_consent_gate_refuses_without_consent()
    test_consent_gate_blocks_egress()
    test_class3_gate_forces_escalation_everywhere()
    test_verification_gate_clamps_resolve_when_balm_escalates()
    test_verification_gate_refuses_on_unclean_spine()
    test_verification_gate_resolves_when_clean()
    test_recursion_bound_terminates()
    test_human_always_required_on_escalate()
    print()
    if _failures:
        print(f"FAILED: {len(_failures)} check(s)")
        for f in _failures:
            print("  - " + f)
        sys.exit(1)
    print("ALL CHECKS PASSED")
