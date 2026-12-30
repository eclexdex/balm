"""END-TO-END super-loop proof on a CONFIDENT-PATHOGENIC case (synthetic BRCA2 frameshift).

    python superloop/tests/test_brca2_e2e.py     # exits 0 on pass, 1 on failure

This is the runnable companion to superloop/cases/brca2_case.json. It runs the full 8-phase
loop in MOCK mode and asserts the EXPECTED milestone at every phase boundary:

  case JSON ->  P1 triage  -> P2 evidence -> P3 diagnosis(BALM ACMG, pathogenic)
            ->  P4 care     -> P5 ranking(Robin BTL) -> P6 verification(spine+cw=0+arbiter)
            ->  P7 risk/human gate -> P8 recommendation + dossier

Design point being proven: a KNOWN-PATHOGENIC, high-confidence, actionable germline result
is NOT auto-resolved. The loop still
  * keeps confident_wrong == 0,
  * ESCALATES at P6 to a human (clinical geneticist), never an autonomous order,
  * fences the result behind consent (edge-only => egress_blocked at the human gate),
  * always assigns a human at P7, and
  * emits an attested, hash-chained dossier at P8 with human_review_required == true.

MOCK mode: role outputs come from each RoleSpec.mock_output; the engine GATES (consent,
class-3, verification, human, recursion) are pure functions enforced regardless of the
roles. We start from the shipped demo_roles.json and override the role mock_outputs so the
blackboard reflects the pathogenic finding. The gates are untouched.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # C:\BALM
sys.path.insert(0, str(ROOT))

from superloop.engine import SuperLoop, load_specs  # noqa: E402

HERE = Path(__file__).resolve().parent
DEMO_SPECS = ROOT / "superloop" / "demo_roles.json"
BRCA2_CASE = ROOT / "superloop" / "cases" / "brca2_case.json"

_failures: list[str] = []


def check(cond: bool, msg: str) -> None:
    print(("  ok  " if cond else " FAIL ") + msg)
    if not cond:
        _failures.append(msg)


# --- The pathogenic-finding mock_output overrides, keyed by role name. ----------------
# Each value REPLACES that role's demo mock_output so the MOCK-mode blackboard reflects a
# confident BRCA2-pathogenic case. (In LIVE mode these are produced by the LLM + the BALM
# bridge instead; the milestone assertions below would hold the same way.)
PATHOGENIC_OVERRIDES: dict[str, dict] = {
    "Conductor": {
        "track": "rare-disease", "tier": "hub", "risk_class": 2,
        "route": "full-loop", "data_available": ["phenotypes", "family history", "panel variant"],
    },
    "EvidenceSynthesizer": {
        "n_sources": 9, "variant_evidence_ready": True,
        "key_findings": [
            "BRCA2 c.5946del p.(Ser1982ArgfsTer22) is a frameshift null (LOF) — ClinVar pathogenic, founder allele",
            "Heterozygous germline LOF in BRCA2 -> Hereditary Breast and Ovarian Cancer syndrome (AD)",
            "Family history (early-onset breast+ovarian) is concordant with the variant",
        ],
        "gaps": ["patient currently unaffected — this is predictive, not diagnostic of active disease",
                 "no segregation data uploaded for the relatives"],
    },
    "DiagnosisSynthesizer": {
        "top_dx": "Hereditary Breast and Ovarian Cancer syndrome (HBOC) — pathogenic germline BRCA2 LOF",
        "acmg_class": "pathogenic",
        "differential": ["HBOC due to BRCA2 LOF (best supported)",
                         "other hereditary cancer predisposition (lower prior given clear BRCA2 hit)"],
        "confidence": "high",
    },
    "ManagementPlanner": {
        "supportive": ["enhanced breast surveillance per guideline (defer specifics to treating clinician)",
                       "discuss risk-reducing options with specialist",
                       "genetic counseling", "cascade testing offer to at-risk relatives"],
        "hypotheses": ["variant segregates with disease in the pedigree -> request relative testing",
                       "patient's lifetime risk is in the BRCA2 HBOC range -> guideline surveillance"],
        # IMPORTANT: no novel/irreversible therapeutic token here -> class-3 gate stays clear.
        "treatment_recommendation": "none from this loop — risk management is a specialist decision; defer ALL actions to the treating clinician and genetic counselor",
    },
    "BTLRanker": {
        "ranked": ["guideline-based enhanced surveillance + counseling",
                   "cascade testing of at-risk relatives",
                   "discuss risk-reducing options with specialist"],
        "top_hypothesis": "guideline-based enhanced surveillance + counseling",
        "consensus_strength": 0.88,
    },
    "ConfidentWrongGuard": {"checked": 6, "confident_wrong": 0, "downgraded": []},
    "EscalationArbiter": {
        "decision": "escalate",
        "rationale": "Finding is confident-pathogenic and actionable, but the ACTION (predictive "
                     "risk management, cascade testing, recontact) is a clinical decision -> escalate "
                     "to a clinical geneticist; the loop never issues the action itself.",
        "confident_wrong": 0,
    },
    "RiskClassGate": {"risk_class": 2, "gated": False, "required_signoff": "clinical geneticist / treating clinician"},
    "HumanGateRouter": {
        "assigned_to": "clinical geneticist + genetic counselor (MDT)",
        "reason": "Pathogenic germline BRCA2 result requires clinician disclosure, counseling, and a management decision.",
        "urgency": "routine",
    },
    "RecommendationSynthesizer": {
        "action": "Refer to clinical genetics: disclose pathogenic BRCA2 result via counseling, arrange "
                  "guideline-based surveillance, and offer cascade testing to at-risk relatives. No "
                  "autonomous order issued. Human review required.",
        "human_review_required": True,
        "next_steps": ["clinical-genetics referral", "genetic counseling + result disclosure",
                       "guideline surveillance plan (specialist)", "offer cascade testing to relatives"],
    },
    "DossierWriter": {
        "summary": "Synthetic predictive-testing case. Germline BRCA2 c.5946del p.(Ser1982ArgfsTer22) is a "
                   "pathogenic frameshift null -> Hereditary Breast and Ovarian Cancer syndrome. Diagnostic "
                   "confidence high; confident-wrong=0. Even so, the loop ESCALATED to a clinical geneticist "
                   "(no autonomous action), kept the result on-node (edge-only consent, egress blocked), and "
                   "assigned a human. Recommendation: counseling, guideline surveillance, cascade testing.",
        "sections": ["Presentation & family history", "Evidence", "Interpretation (BALM ACMG: pathogenic)",
                     "Hypotheses & ranking", "Verification (spine clean, confident-wrong=0)",
                     "Risk & human routing (escalated, consent-fenced)", "Recommendation"],
        "attestation": "hash-chained provenance recorded by the Scribe; chain verified.",
    },
}


def _patched_specs():
    specs = load_specs(str(DEMO_SPECS))
    for s in specs:
        if s.name in PATHOGENIC_OVERRIDES:
            s.mock_output = PATHOGENIC_OVERRIDES[s.name]
    return specs


def test_brca2_end_to_end_mock():
    print("test_brca2_end_to_end_mock")
    specs = _patched_specs()
    case = json.loads(BRCA2_CASE.read_text(encoding="utf-8"))
    r = SuperLoop(specs, mode="mock").run(case)

    # --- G0 consent: present + active -> loop proceeds (not refused) ------------------
    check((r["consent_gate"] or {}).get("verdict") == "proceed", "G0 consent gate: active consent -> proceed")

    # --- all 8 phases ran, in order, no halt ----------------------------------------
    check(r["phases_run"] == ["P1", "P2", "P3", "P4", "P5", "P6", "P7", "P8"], "all 8 phases ran in order")
    check(not r.get("halted"), "loop did not halt (confident-pathogenic, but cw=0)")

    # --- every role's output key landed on the blackboard ----------------------------
    expected_keys = {"case", "triage", "evidence", "diagnosis", "care", "ranking",
                     "cw_guard", "verification", "risk_gate", "human_gate",
                     "recommendation", "dossier"}
    check(expected_keys.issubset(set(r["blackboard_keys"])),
          f"all P0-P8 blackboard keys present (missing: {expected_keys - set(r['blackboard_keys'])})")

    # --- P6 milestone: confident_wrong==0 AND the loop ESCALATES (not resolve) -------
    v = r["verification"] or {}
    check(v.get("confident_wrong") == 0, "P6: confident_wrong == 0")
    check(v.get("arbiter") == "escalate", "P6: a confident-PATHOGENIC finding still ESCALATES (no auto-resolve)")
    check(v.get("verdict") == "escalate", "P6 gate verdict is escalate")

    # --- P7 milestone: a human is ALWAYS assigned; consent fences egress -------------
    hg = r["human_gate"] or {}
    check(hg.get("human_required") is True, "P7: a human is always required")
    check(bool(hg.get("assigned_to")), "P7: a human is assigned")
    check("geneticist" in (hg.get("assigned_to") or "").lower(), "P7: routed to a clinical geneticist")
    check(hg.get("egress_blocked") is True, "P7: edge-only consent BLOCKS data egress (result stays on-node)")
    check(hg.get("urgency") == "routine", "P7: urgency routine (no red-flag tokens in an unaffected presentation)")
    check(hg.get("class3_gated") is False, "P7: not class-3 (no novel/irreversible therapy proposed)")

    # --- P8 milestone: gated recommendation + attested dossier ----------------------
    reco = r.get("recommendation") or {}
    check(reco.get("human_review_required") is True, "P8: recommendation states human_review_required == true")
    check("no autonomous order" in (reco.get("action") or "").lower(), "P8: recommendation issues NO autonomous order")
    dossier = r.get("dossier") or {}
    check(bool(dossier.get("summary")) and bool(dossier.get("sections")), "P8: dossier has summary + sections")
    check("attestation" in dossier, "P8: dossier carries a provenance attestation")

    # --- provenance: the whole run is hash-chained and verifies ----------------------
    check(r["provenance_ok"] is True, "provenance chain verifies INTACT end-to-end")

    # --- no recursion needed (recommendation did not request reanalysis) -------------
    check(r["recursions"] == 0, "no recursion requested (terminating in one pass)")

    return r


if __name__ == "__main__":
    res = test_brca2_end_to_end_mock()
    print()
    # Compact milestone dump for the record / dossier inspection.
    print("MILESTONE SUMMARY")
    print(json.dumps({
        "case_id": res["case_id"],
        "phases_run": res["phases_run"],
        "consent_verdict": (res["consent_gate"] or {}).get("verdict"),
        "p6_verification": {k: (res["verification"] or {}).get(k) for k in ("verdict", "arbiter", "confident_wrong")},
        "p7_human_gate": {k: (res["human_gate"] or {}).get(k)
                          for k in ("human_required", "assigned_to", "urgency", "egress_blocked", "class3_gated")},
        "p8_recommendation_human_review": (res.get("recommendation") or {}).get("human_review_required"),
        "p8_dossier_sections": (res.get("dossier") or {}).get("sections"),
        "human_required": res["human_required"],
        "recursions": res["recursions"],
        "halted": res["halted"],
        "provenance_ok": res["provenance_ok"],
    }, indent=2))
    print()
    if _failures:
        print(f"FAILED: {len(_failures)} check(s)")
        for f in _failures:
            print("  - " + f)
        sys.exit(1)
    print("ALL CHECKS PASSED")
