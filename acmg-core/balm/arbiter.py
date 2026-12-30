"""Confidence & Escalation Arbiter + Disagreement Detector — 'know when you don't know',
made structural.

Philosophy: escalation is cheap and safe (a more capable tier or a human confirms);
a confident-but-wrong RESOLVE is the harm we exist to prevent. So the Arbiter RESOLVEs
only clean, robust cases and ESCALATEs everything uncertain:
  - REFUSE: no data, or the spine is not clean (something unverifiable slipped in).
  - ESCALATE: VUS; a decisive class within 1 point of a VUS boundary; grounded-vs-
    deliberation disagreement; a benign call resting solely on the approximate BS1
    default; or deliberation flagging strong criteria the node cannot ground.
  - RESOLVE: decisive, spine-clean, non-fragile, no disagreement. Flags (e.g. the
    simplified PVS1) ride along as CAVEATs for the always-present human gate.
"""
from __future__ import annotations

from typing import Optional

from .clinical_constants import points_to_nearest_boundary
from .types import (
    ArbiterDecision, ArbiterVerdict, Classification, CriterionCall, Direction,
    Evidence, ModeratorVerdict, SpineReport, Strength,
)

# Boundaries that separate VUS from a decisive (actionable) call — the dangerous edges.
CRITICAL_BOUNDARIES = (-1, 6)
_FREQ = {"BA1", "BS1", "PM2"}
_COMP = {"PP3", "BP4"}


def _base(code: str) -> str:
    return code.split("_")[0]


def _critical_distance(points: int) -> int:
    return min(abs(points - b) for b in CRITICAL_BOUNDARIES)


def detect_disagreements(countable: list[CriterionCall], llm_calls: list[CriterionCall]) -> list[str]:
    """Direction conflicts between grounded evidence and deliberation, per evidence axis."""
    g: dict[str, Direction] = {_base(c.code): c.direction for c in countable}

    def axis_dir(codes: set[str]) -> Optional[Direction]:
        for code, d in g.items():
            if code in codes:
                return d
        return None

    g_freq, g_comp = axis_dir(_FREQ), axis_dir(_COMP)
    diffs: list[str] = []
    for c in llm_calls or []:
        if not c.applies:
            continue
        b = _base(c.code)
        if b in _FREQ and g_freq is not None and c.direction != g_freq:
            diffs.append(f"{c.proposed_by} argues {c.code}/{c.direction.value} vs grounded frequency/{g_freq.value}")
        if b in _COMP and g_comp is not None and c.direction != g_comp:
            diffs.append(f"{c.proposed_by} argues {c.code}/{c.direction.value} vs grounded computational/{g_comp.value}")
    return diffs


def arbitrate(
    moderator: ModeratorVerdict,
    countable: list[CriterionCall],
    flags: list[str],
    disagreements: list[str],
    spine_report: SpineReport,
    evidence: list[Evidence],
    llm_calls: Optional[list[CriterionCall]] = None,
) -> ArbiterVerdict:
    pts = moderator.total_points
    cls = moderator.classification
    nearest = points_to_nearest_boundary(pts)

    if not evidence:
        return ArbiterVerdict(
            decision=ArbiterDecision.REFUSE, competence_ok=False,
            reasons=["No evidence retrieved — cannot assess. (Absence from a database is not absence of disease.)"])

    if not spine_report.ok:
        return ArbiterVerdict(
            decision=ArbiterDecision.REFUSE, competence_ok=False, points_to_nearest_boundary=nearest,
            reasons=["Verification spine flagged orphan/unsupported calls — refusing until clean.",
                     *spine_report.orphan_citations, *spine_report.unsupported_calls])

    counted_bases = {_base(c.code) for c in countable}
    strong_uncounted = sorted({
        c.code for c in (llm_calls or [])
        if c.applies and c.strength in (Strength.VERY_STRONG, Strength.STRONG) and _base(c.code) not in counted_bases
    })

    is_ba1 = cls == Classification.BENIGN and any(_base(c.code) == "BA1" for c in countable)
    reasons: list[str] = []

    def _caveats() -> list[str]:
        out = [f"CAVEAT (human gate to confirm): {f}" for f in flags]
        if strong_uncounted:
            out.append(f"NOTE (surfaced, not blocking): deliberation suspects ungrounded criteria "
                       f"{strong_uncounted} — the human gate / a higher tier should weigh these.")
        return out

    # VUS — the honest "don't know".
    if cls == Classification.VUS:
        reasons.append(f"Net {pts:+d} → VUS; grounded population + in-silico evidence is insufficient to resolve.")
        if strong_uncounted:
            reasons.append(f"Deliberation proposed strong criteria the node cannot ground: {strong_uncounted} "
                           f"— a tier with functional/segregation data may resolve.")
        return ArbiterVerdict(decision=ArbiterDecision.ESCALATE, competence_ok=False,
                              reasons=reasons, points_to_nearest_boundary=nearest, escalate_to="hub")

    # BA1 stand-alone benign: robust by construction (the exception list already removed
    # the common-but-pathogenic cases upstream). LLM suspicions are caveats, not vetoes.
    if is_ba1:
        reasons.append(f"Net {pts:+d} → Benign via BA1 stand-alone; spine-clean (exception list cleared).")
        reasons += _caveats()
        return ArbiterVerdict(decision=ArbiterDecision.RESOLVE, competence_ok=True,
                              reasons=reasons, points_to_nearest_boundary=nearest)

    # Decisive class. Escalate only on REAL fragility — a grounded (evidence-verifying)
    # disagreement, proximity to a VUS boundary, or a benign call resting only on the
    # approximate BS1 default. Bare ungrounded suspicions do NOT veto a clean call.
    if disagreements:
        return ArbiterVerdict(decision=ArbiterDecision.ESCALATE, competence_ok=False,
                              points_to_nearest_boundary=nearest, escalate_to="hub",
                              reasons=["Grounded-vs-deliberation disagreement (evidence-backed): " + "; ".join(disagreements)])

    if _critical_distance(pts) <= 1:
        return ArbiterVerdict(decision=ArbiterDecision.ESCALATE, competence_ok=False,
                              points_to_nearest_boundary=nearest, escalate_to="hub",
                              reasons=[f"Net {pts:+d} ({cls.value}) within 1 point of a VUS boundary {CRITICAL_BOUNDARIES} "
                                       f"— too fragile to call confidently."])

    # Only the non-gene-calibrated DEFAULT BS1 escalates; a gene-calibrated BS1 may resolve.
    bs1_only = (any("BS1-DEFAULT" in f for f in flags) and len(countable) == 1 and _base(countable[0].code) == "BS1")
    if bs1_only:
        return ArbiterVerdict(decision=ArbiterDecision.ESCALATE, competence_ok=False,
                              points_to_nearest_boundary=nearest, escalate_to="hub",
                              reasons=["Benign call rests solely on the non-gene-calibrated BS1 default "
                                       "— escalate for the disease-specific maximum credible AF."])

    reasons.append(f"Net {pts:+d} → {cls.value}: grounded, spine-clean, not fragile, no evidence-backed disagreement.")
    reasons += _caveats()
    return ArbiterVerdict(decision=ArbiterDecision.RESOLVE, competence_ok=True,
                          reasons=reasons, points_to_nearest_boundary=nearest)
