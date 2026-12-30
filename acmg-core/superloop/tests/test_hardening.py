"""Regression tests for the post-audit hardening (the safety invariants the seam audit
surfaced). No network/LLM/pytest:  python superloop/tests/test_hardening.py

Locks in: REFUSE/HALT actually suppress emission; Class-3 visibility from the granular
RiskClassifier key; the P7 safety-screen gate; the P8 release gate; EvidenceSpine orphan
pruning escalates (not refuses); and live-role-failure escalation."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from superloop.engine import SuperLoop  # noqa: E402
from superloop import gates  # noqa: E402
import test_engine as te  # reuse the _gate_specs builder  # noqa: E402

_failures: list[str] = []


def check(cond: bool, msg: str) -> None:
    print(("  ok  " if cond else " FAIL ") + msg)
    if not cond:
        _failures.append(msg)


def run(overrides, case):
    return SuperLoop(te._gate_specs(overrides), mode="mock").run(case)


def test_class3_novel_therapeutic_suppresses_emission():
    print("test_class3_novel_therapeutic_suppresses_emission")
    r = run({"ManagementPlanner": {"phase": "P4 Care", "writes": "care",
                                    "mock_output": {"treatment_recommendation": "off-label gene therapy trial"}}},
            {"id": "c3sup", "risk_class": 3, "consent": {"data_sharing": "edge-only"}})
    check(r["refused"] is True, "Class-3 novel-therapeutic w/o board sign-off => refused")
    check(r["recommendation"] is None, "actionable recommendation WITHHELD on refuse (the critical fix)")
    check(r["dossier"] is not None, "dossier EMITTED on refuse (documents the held Class-3 action + routes to board)")
    check(r["human_required"] is True, "human still required after refuse")


def test_granular_riskclassifier_raises_class3():
    print("test_granular_riskclassifier_raises_class3")
    r = run({"RiskClassifier": {"phase": "P1 Intake", "writes": "risk_class",
                                "mock_output": {"risk_class": "3"}},  # nested string enum
             "ManagementPlanner": {"phase": "P4 Care", "writes": "care",
                                   "mock_output": {"care_plan": "experimental CRISPR construct"}}},
            {"id": "rc3", "consent": {"data_sharing": "edge-only"}})  # NO top-level risk_class
    check((r["human_gate"] or {}).get("class3_gated") is True,
          "granular RiskClassifier '3' lifts effective risk to Class-3 at the gate")
    check(r["refused"] is True, "Class-3 + novel-therapeutic in care_plan => refused")


def test_spine_orphan_pruning_escalates_not_refuses():
    print("test_spine_orphan_pruning_escalates_not_refuses")
    r = run({"EvidenceSpine": {"phase": "P6 Verification", "writes": "spine_report",
                               "mock_output": {"ok": False, "orphan_citations": ["fabricated_atom"]}}},
            {"id": "spine", "risk_class": 1, "consent": {"data_sharing": "edge-only"}})
    check((r["verification"] or {}).get("verdict") == "escalate",
          "EvidenceSpine ok=False (orphans dropped) ESCALATES, does not refuse")
    check(r["refused"] is False, "escalate does NOT suppress emission")
    check(r["dossier"] is not None, "dossier still emitted for an escalated case")


def test_dosing_hard_block_halts():
    print("test_dosing_hard_block_halts")
    r = run({"DosingSafetyGuard": {"phase": "P7 Safety", "writes": "dosing_safety",
                                   "mock_output": {"blocking": True, "decision": "refuse"}}},
            {"id": "dose", "risk_class": 1, "consent": {"data_sharing": "edge-only"}})
    check(bool(r["halted"]), "DosingSafetyGuard blocking => loop HALTS")
    check(r["refused"] is True, "dose hard-stop suppresses emission")
    check(r["dossier"] is None, "no dossier on a dosing hard stop")


def test_absolute_contraindication_refuses():
    print("test_absolute_contraindication_refuses")
    r = run({"ContraindicationChecker": {"phase": "P7 Safety", "writes": "contraindications",
                                         "mock_output": {"block": True, "absolute_blocks": 1}}},
            {"id": "contra", "risk_class": 1, "consent": {"data_sharing": "edge-only"}})
    check(r["refused"] is True, "absolute contraindication => refused")
    check(r["recommendation"] is None, "recommendation WITHHELD on absolute contraindication")
    check(r["dossier"] is not None, "dossier emitted (documents the contraindication) for the human")
    check((r["safety_gate"] or {}).get("verdict") == gates.REFUSE, "P7 safety gate recorded REFUSE")


def test_qa_reject_withholds_recommendation():
    print("test_qa_reject_withholds_recommendation")
    r = run({"QAReviewer": {"phase": "P8 Synthesis", "writes": "qa_review",
                            "mock_output": {"release_ok": False, "qa_disposition": "REJECT"}}},
            {"id": "qareject", "risk_class": 1, "consent": {"data_sharing": "edge-only"}})
    check(r["refused"] is True, "QA REJECT => refused")
    check(r["recommendation"] is None, "recommendation withheld on QA REJECT")
    check(r["dossier"] is not None, "dossier still emitted (documents the QA reject) for the human")


def test_qa_hold_escalates_and_emits():
    print("test_qa_hold_escalates_and_emits")
    # A QA HOLD / release_ok=False means 'hold for human sign-off' — escalate, NOT suppress.
    r = run({"QAReviewer": {"phase": "P8 Synthesis", "writes": "qa_review",
                            "mock_output": {"release_ok": False, "qa_disposition": "HOLD"}},
             "RecommendationSynthesizer": {"phase": "P8 Synthesis", "writes": "recommendation",
                                           "mock_output": {"headline": "refer to clinician",
                                                           "human_review_required": True, "treatment_order": None}}},
            {"id": "qahold", "risk_class": 1, "consent": {"data_sharing": "edge-only"}})
    check(r["refused"] is False, "QA HOLD escalates (hold for sign-off), does NOT refuse")
    check(r["dossier"] is not None, "dossier emitted for the human to sign off")
    check(r["recommendation"] is not None, "recommendation emitted (routed to human, not withheld)")


def test_qa_escalate_still_emits():
    print("test_qa_escalate_still_emits")
    r = run({"QAReviewer": {"phase": "P8 Synthesis", "writes": "qa_review",
                            "mock_output": {"release_ok": True, "qa_disposition": "ESCALATE"}}},
            {"id": "qaesc", "risk_class": 1, "consent": {"data_sharing": "edge-only"}})
    check(r["refused"] is False, "QA ESCALATE does NOT suppress the dossier")
    check(r["dossier"] is not None, "escalated case still ships its dossier to the human")


def test_live_role_failure_escalates():
    print("test_live_role_failure_escalates")
    r = run({"DiagnosisSynthesizer": {"phase": "P3 Diagnosis", "writes": "diagnosis",
                                      "mock_output": {"_role_failed": True, "name": "DiagnosisSynthesizer"}}},
            {"id": "rolefail", "risk_class": 1, "consent": {"data_sharing": "edge-only"}})
    check("DiagnosisSynthesizer" in (r.get("role_failures") or []), "role failure is recorded")
    check((r["verification"] or {}).get("verdict") in ("escalate", "refuse"),
          "a failed clinical role forces escalate (never a clean resolve)")
    check(r["human_required"] is True, "role failure forces a human")


if __name__ == "__main__":
    test_class3_novel_therapeutic_suppresses_emission()
    test_granular_riskclassifier_raises_class3()
    test_spine_orphan_pruning_escalates_not_refuses()
    test_dosing_hard_block_halts()
    test_absolute_contraindication_refuses()
    test_qa_reject_withholds_recommendation()
    test_qa_hold_escalates_and_emits()
    test_qa_escalate_still_emits()
    test_live_role_failure_escalates()
    print()
    if _failures:
        print(f"FAILED: {len(_failures)} check(s)")
        for f in _failures:
            print("  - " + f)
        sys.exit(1)
    print("ALL CHECKS PASSED")
