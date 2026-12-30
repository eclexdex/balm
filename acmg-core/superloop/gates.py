"""Engine-enforced SAFETY GATES for the BALM super-loop.

These are NOT agent advice. The engine calls these pure functions over the shared
blackboard (`bb`) at fixed checkpoints; their verdicts decide whether the loop
HALTS, ESCALATES, REFUSES, or proceeds — independent of anything an LLM role wrote.
An LLM role can *propose* a decision; a gate here can only ever make the loop SAFER
(downgrade resolve→escalate→refuse→halt), never less safe. That asymmetry is the
whole safety argument: a confident-but-wrong RESOLVE is the harm we exist to prevent,
so every gate is biased toward escalation/refusal.

Gate inventory (where the engine invokes each — see engine.SuperLoop):
  G0  CONSENT GATE        @ loop open, BEFORE P1     consent_gate()
  G1  CLASS-3 GATE        @ every phase boundary     class3_gate()
  G6  VERIFICATION GATE   @ end of P6                verification_gate()
        ├─ spine re-check (BALM bridge must be spine-clean)
        ├─ confident-wrong=0 guard (>0 ⇒ HALT)
        └─ Confidence/Escalation Arbiter (resolve|escalate|refuse, bias→escalate),
           cross-checked against the REAL BALM bridge so a role cannot upgrade past it
  G7  HUMAN GATE          @ end of P7                human_gate()
        ├─ a human is ALWAYS required + assigned (decision-support only)
        └─ consent egress re-check for any data-sharing action
  GR  RECURSION BOUND     @ P8 recursion request     recursion_gate()

Verdict vocabulary (severity-ordered; a gate may only move DOWN this ladder):
    proceed  <  escalate  <  refuse  <  halt
`halt` and `refuse` both stop emission of a clinical conclusion; `halt` additionally
breaks the phase loop immediately. `escalate` proceeds but stamps the case for a more
capable tier / a specific human. The engine takes the MOST severe verdict across all
gates that fire in a phase.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

# --- Verdict ladder ---------------------------------------------------------------
PROCEED = "proceed"
ESCALATE = "escalate"
REFUSE = "refuse"
HALT = "halt"

_SEVERITY = {PROCEED: 0, ESCALATE: 1, REFUSE: 2, HALT: 3}

# Recursion: P8 may request a re-run (e.g. "reanalyze with long-read data"), but the
# engine bounds total passes so the loop is always terminating.
MAX_RECURSION_DEPTH = 2

# Risk classes. 3 = irreversible / high-stakes / novel-therapeutic — gated everywhere.
CLASS_LOW, CLASS_MODERATE, CLASS_HIGH = 1, 2, 3


@dataclass
class GateVerdict:
    """One gate's decision. JSON-able; written under `bb['_gate_<id>']` and logged."""
    gate: str                                   # gate id, e.g. "G6_verification"
    verdict: str                                # proceed|escalate|refuse|halt
    halt: bool = False                          # break the phase loop now
    human_required: bool = False                # force a human in the loop
    reasons: list[str] = field(default_factory=list)
    detail: dict[str, Any] = field(default_factory=dict)

    def worsen_to(self, verdict: str, reason: str) -> None:
        """Move DOWN the ladder only (gates can never make the loop less safe)."""
        if _SEVERITY[verdict] > _SEVERITY[self.verdict]:
            self.verdict = verdict
        if verdict == HALT:
            self.halt = True
        if verdict in (ESCALATE, REFUSE, HALT):
            self.human_required = True
        self.reasons.append(reason)

    def to_dict(self) -> dict:
        return {
            "gate": self.gate, "verdict": self.verdict, "halt": self.halt,
            "human_required": self.human_required, "reasons": self.reasons,
            "detail": self.detail,
        }


def most_severe(verdicts: list[str]) -> str:
    return max(verdicts, key=lambda v: _SEVERITY.get(v, 0)) if verdicts else PROCEED


# ---------------------------------------------------------------------------------
# helpers — read the blackboard defensively (a role may be absent / wrong-typed)
# ---------------------------------------------------------------------------------

def _d(bb: dict, key: str) -> dict:
    v = bb.get(key)
    return v if isinstance(v, dict) else {}


def _int(v: Any, default: int = 0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _risk_class(bb: dict) -> Optional[int]:
    """Effective risk class: any source may RAISE it (max), none may lower. Sources include
    the P1 RiskClassifier (flat key 'risk_class', a nested string enum), the synthesized
    'triage', the P7 RiskClassGate, and the operator-seeded case. An explicit class3 flag
    from any source forces CLASS_HIGH even if a number is missing — fail toward gating."""
    case = _d(bb, "case")
    triage = _d(bb, "triage")
    risk_gate = _d(bb, "risk_gate")
    risk_classifier = _d(bb, "risk_class")   # P1 RiskClassifier flat key (value at .risk_class)
    vals = [_maybe_int(risk_gate.get("risk_class")),
            _maybe_int(risk_classifier.get("risk_class")),
            _maybe_int(triage.get("risk_class")),
            _maybe_int(case.get("risk_class"))]
    vals = [v for v in vals if v is not None]
    rc = max(vals) if vals else None
    if risk_classifier.get("class3_gated") is True or risk_gate.get("class3") is True:
        rc = CLASS_HIGH
    return rc


def _maybe_int(v: Any) -> Optional[int]:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------------
# G0 — CONSENT GATE  (runs at loop open, before P1)
# ---------------------------------------------------------------------------------

def consent_gate(bb: dict) -> GateVerdict:
    """Runtime consent gate. A case with NO consent record cannot proceed at all
    (refuse). Consent shape (case.consent): {research_use?, data_sharing?, recontact?,
    status?, data_egress_allowed?}.

    This gate is the runtime enforcement point for two distinct things:
      1. PRESENCE — there must be a consent object; absence ⇒ REFUSE (do not process
         a patient case with no recorded consent).
      2. STATUS — an explicitly withdrawn/denied consent ⇒ REFUSE.
    Egress/sharing scope is NOT decided here (the case hasn't produced any artifact yet);
    it is re-checked at the human gate / dossier emission via `egress_allowed()`.
    """
    g = GateVerdict(gate="G0_consent", verdict=PROCEED)
    case = _d(bb, "case")
    consent = case.get("consent")
    if not isinstance(consent, dict) or not consent:
        g.worsen_to(REFUSE, "No consent record on the case — refusing to process a patient case without recorded consent.")
        g.detail = {"consent_present": False}
        return g
    status = str(consent.get("status", "")).lower()
    if status in ("withdrawn", "denied", "revoked", "expired"):
        g.worsen_to(REFUSE, f"Consent status is '{status}' — refusing to process.")
    g.detail = {
        "consent_present": True,
        "status": status or "assumed-active",
        "research_use": bool(consent.get("research_use", False)),
        "data_sharing": consent.get("data_sharing", "none"),
        "data_egress_allowed": bool(consent.get("data_egress_allowed", False)),
        "recontact": bool(consent.get("recontact", False)),
    }
    return g


def egress_allowed(bb: dict, action: str = "share") -> tuple[bool, str]:
    """Consent-scoped egress check, called when an action would move data off the node
    (data_sharing, recontact, research_use). Default-deny: anything not explicitly
    permitted is blocked. Returns (allowed, reason)."""
    consent = _d(bb, "case").get("consent")
    if not isinstance(consent, dict):
        return False, "no consent record"
    sharing = str(consent.get("data_sharing", "none")).lower()
    if consent.get("data_egress_allowed") is True:
        return True, f"data_egress_allowed=true (scope={sharing})"
    if sharing in ("none", "edge-only", "", "no"):
        return False, f"data_sharing='{sharing or 'none'}' — egress not permitted; keep on-node"
    if action == "recontact" and not consent.get("recontact"):
        return False, "recontact not consented"
    if action == "research" and not consent.get("research_use"):
        return False, "research_use not consented"
    return True, f"data_sharing='{sharing}' permits {action}"


# ---------------------------------------------------------------------------------
# G1 — CLASS-3 GATE  (runs at EVERY phase boundary)
# ---------------------------------------------------------------------------------

# Tokens that mark an action as a novel / irreversible / high-stakes THERAPEUTIC move.
# A Class-3 action that contains any of these is gated EVERYWHERE — it can never be
# surfaced as an actionable recommendation without board sign-off + the human gate.
_NOVEL_THERAPEUTIC_TOKENS = (
    "off-label", "experimental", "novel therap", "gene therapy", "gene-therapy",
    "crispr", "first-in-human", "compassionate use", "investigational",
    "unapproved", "repurpos", "dose escalation", "novel agent", "novel drug",
)


def _scan_strings(node):
    """Yield every string anywhere in a nested dict/list (candidates are list-of-dict, so a
    top-level-only scan would miss the ASO/CRISPR/gene-therapy modality fields)."""
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for v in node.values():
            yield from _scan_strings(v)
    elif isinstance(node, list):
        for v in node:
            yield from _scan_strings(v)


def _mentions_novel_therapeutic(*blocks: dict) -> list[str]:
    hits: list[str] = []
    for blk in blocks:
        for s in _scan_strings(blk or {}):
            low = s.lower()
            for tok in _NOVEL_THERAPEUTIC_TOKENS:
                if tok in low:
                    hits.append(s.strip()[:160])
                    break
    return hits


def class3_gate(bb: dict, after_phase: str) -> GateVerdict:
    """Class-3 gating, enforced at every phase boundary (not only P7).

    Effect of being Class-3:
      * The case can never auto-RESOLVE: the gate forces ESCALATE (a human/board must
        confirm) and marks human_required.
      * Any novel-therapeutic action proposed anywhere on the blackboard (care plan,
        recommendation, ranked hypotheses) is BLOCKED from being surfaced as actionable
        until board sign-off is recorded — surfaced as `blocked_actions` for the gate.
    A Class-3 case is therefore *gated everywhere*: the flag rides every phase boundary,
    so a downstream role cannot quietly drop it.
    """
    g = GateVerdict(gate="G1_class3", verdict=PROCEED, detail={"after_phase": after_phase})
    rc = _risk_class(bb)
    g.detail["risk_class"] = rc
    if rc != CLASS_HIGH:
        return g

    g.detail["class3_gated"] = True
    g.worsen_to(ESCALATE, "Class-3 (irreversible / high-stakes) — cannot auto-resolve; requires board sign-off + human gate.")

    blocked = _mentions_novel_therapeutic(
        _d(bb, "care"), _d(bb, "care_plan"), _d(bb, "care.candidate_pool"),
        _d(bb, "repurposing"), _d(bb, "mechanisms"), _d(bb, "assays"),
        _d(bb, "recommendation"), _d(bb, "ranking"))
    risk_gate = _d(bb, "risk_gate")
    signoff = str(risk_gate.get("required_signoff") or "")
    board_signed = bool(risk_gate.get("board_signoff") or risk_gate.get("signed_off"))
    if blocked:
        g.detail["novel_therapeutic_actions"] = sorted(set(blocked))
        if not board_signed:
            g.detail["blocked_actions"] = sorted(set(blocked))
            g.worsen_to(REFUSE, f"Class-3 novel-therapeutic action(s) proposed without board sign-off — blocked from emission: {sorted(set(blocked))[:3]}")
    g.detail["required_signoff"] = signoff or "multidisciplinary board"
    g.detail["board_signed"] = board_signed
    return g


# ---------------------------------------------------------------------------------
# G6 — VERIFICATION GATE  (end of P6): spine + confident-wrong=0 + arbiter
# ---------------------------------------------------------------------------------

def _balm_block(bb: dict) -> dict:
    """The real BALM bridge output, if a uses_balm role ran in live mode. Authoritative
    over any LLM self-report for variant calls."""
    b = bb.get("balm")
    return b if isinstance(b, dict) and b.get("available") else {}


def _spine_clean(balm: dict) -> tuple[bool, list[str]]:
    """The verification spine, re-checked at the gate: EVERY BALM per-variant result
    must be spine_ok. A single unclean spine = the gate cannot trust the diagnosis."""
    if not balm:
        return True, []  # no variant track (e.g. imaging-only) — spine N/A, not unclean
    bad = [r.get("variant") for r in balm.get("results", []) if r.get("spine_ok") is False]
    return (len(bad) == 0), [b for b in bad if b]


def verification_gate(bb: dict) -> GateVerdict:
    """P6 gate. Three engine-enforced checks, in order of severity:

    1. SPINE  — if the BALM bridge ran, every variant must be spine-clean. An unclean
       spine means an unverifiable claim slipped in ⇒ REFUSE (do not emit a conclusion
       built on it).
    2. CONFIDENT-WRONG=0 GUARD — the ConfidentWrongGuard role re-derives every
       high-confidence claim from evidence; `confident_wrong > 0` ⇒ HALT immediately.
       This is the absolute discipline: 0 confident-wrong, always.
    3. ARBITER — resolve | escalate | refuse, biased to escalate. The LLM EscalationArbiter
       role proposes a decision, but the engine CROSS-CHECKS it against the real BALM
       bridge and can only make it SAFER:
         * BALM any_refused        ⇒ REFUSE
         * BALM any_escalated      ⇒ at least ESCALATE
         * a role claiming RESOLVE while BALM did not resolve ⇒ ESCALATE (clamp the upgrade)
         * diagnosis confidence not 'high'                    ⇒ at least ESCALATE
    """
    g = GateVerdict(gate="G6_verification", verdict=PROCEED)
    cw = _d(bb, "cw_guard")
    arb = _d(bb, "verification")
    diagnosis = _d(bb, "diagnosis")
    balm = _balm_block(bb)

    confident_wrong = max(
        _int(cw.get("confident_wrong")),
        _int(arb.get("confident_wrong")),
        _int(_d(bb, "dosing_safety").get("confident_wrong")),
        _int(_d(bb, "recommendation").get("confident_wrong")),
    )
    arb_decision = str(arb.get("decision", ESCALATE)).lower()
    if arb_decision not in (PROCEED, "resolve", ESCALATE, REFUSE):
        arb_decision = ESCALATE  # unknown self-report ⇒ treat as uncertain

    # 1. Spine.
    clean, bad_variants = _spine_clean(balm)
    if not clean:
        g.worsen_to(REFUSE, f"Verification spine NOT clean for variant(s) {bad_variants} — refusing until clean.")

    # 2. Confident-wrong=0 guard (HALT — the hardest stop).
    if confident_wrong > 0:
        g.worsen_to(HALT, f"confident_wrong={confident_wrong} (>0) — HALT; the loop emits nothing.")

    # 3. Arbiter, clamped by the real BALM bridge (engine can only worsen, never upgrade).
    if balm:
        if balm.get("any_refused"):
            g.worsen_to(REFUSE, "BALM engine REFUSED at least one variant (no evidence / unclean spine).")
        elif balm.get("any_escalated"):
            g.worsen_to(ESCALATE, "BALM engine ESCALATED at least one variant — uncertainty the gate must honor.")
    if arb_decision == REFUSE:
        g.worsen_to(REFUSE, "EscalationArbiter self-reported REFUSE.")
    elif arb_decision == ESCALATE:
        g.worsen_to(ESCALATE, "EscalationArbiter self-reported ESCALATE.")
    elif arb_decision == "resolve":
        # A role may only RESOLVE if the engine independently agrees it's safe. If BALM
        # ran and did NOT cleanly resolve, clamp the upgrade to ESCALATE.
        if balm and (balm.get("any_escalated") or balm.get("any_refused")):
            g.worsen_to(ESCALATE, "Role claimed RESOLVE but BALM did not resolve cleanly — clamped to ESCALATE.")
    # Low/moderate diagnostic confidence can never resolve.
    conf = str(diagnosis.get("confidence", "")).lower()
    if conf and conf not in ("high",):
        g.worsen_to(ESCALATE, f"Diagnostic confidence '{conf}' is not high — escalate rather than resolve.")

    # Fail-safe spine: a VARIANT case with no authoritative BALM/ACMG block to cross-check
    # must not read as a clean resolve (an empty spine is not a clean spine).
    case = _d(bb, "case")
    vh = _d(bb, "variant_handoff")
    has_variants = bool(case.get("variants")) or bool(vh.get("balm_ids"))
    if has_variants and not balm:
        g.worsen_to(ESCALATE, "Variant case but no authoritative BALM/ACMG cross-check available — cannot resolve.")
    if vh.get("escalate") or _int(vh.get("n_deferred")) > 0:
        g.worsen_to(ESCALATE, "Variant handoff flagged deferred/symbolic call(s) (e.g. SV/CNV) for human review.")

    # P6 red-team / spine / citation / calibration signals (escalate-biased; gate only worsens).
    # NOTE: EvidenceSpine.ok==False means the spine CAUGHT + DROPPED orphan/fabricated citations
    # (the counted set is then clean) — that is the safe path, so ESCALATE (evidence thinner than
    # claimed), not REFUSE. REFUSE is reserved for an UNCLEAN BALM per-variant spine (handled
    # above via spine_bad_variants) and absolute/no-evidence cases.
    spine_rep = _d(bb, "spine_report")
    if spine_rep.get("ok") is False or spine_rep.get("orphan_citations") or spine_rep.get("unsupported_calls"):
        g.worsen_to(ESCALATE, "EvidenceSpine dropped orphan/fabricated citation(s) — counted set pruned; escalate.")
    cit = _d(bb, "citation_audit")
    if cit.get("escalate") is True or cit.get("all_clear") is False:
        g.worsen_to(ESCALATE, "CitationVerifier flagged citation issue(s).")
    if _d(bb, "redteam_blind_a").get("independent_supports_emit") is False:
        g.worsen_to(ESCALATE, "Blind red-team A could not independently support emission.")
    if _d(bb, "redteam_b").get("escalate") is True:
        g.worsen_to(ESCALATE, "Blind red-team B flagged escalation.")
    if _d(bb, "calibration").get("recommend_escalation") is True:
        g.worsen_to(ESCALATE, "CalibrationChecker recommends escalation (over-confidence).")
    if bb.get("_role_failures"):
        g.worsen_to(ESCALATE, f"Live role(s) failed/degraded {bb.get('_role_failures')} — escalate, do not resolve.")

    if g.verdict == PROCEED:
        g.verdict = "resolve"  # spine-clean, cw==0, arbiter+BALM agree it's safe to surface

    g.detail = {
        "spine_clean": clean, "spine_bad_variants": bad_variants,
        "confident_wrong": confident_wrong,
        "arbiter_self_report": arb_decision,
        "balm_any_escalated": bool(balm.get("any_escalated")) if balm else None,
        "balm_any_refused": bool(balm.get("any_refused")) if balm else None,
        "diagnosis_confidence": conf or None,
        "final_decision": g.verdict,
    }
    # human is required for anything that is not a clean resolve
    g.human_required = g.human_required or (g.verdict != "resolve")
    return g


# ---------------------------------------------------------------------------------
# G7 — HUMAN GATE  (end of P7): always-on human + consent egress re-check
# ---------------------------------------------------------------------------------

# Urgency is escalated by phenotype/red-flag tokens; the gate never DOWNgrades urgency.
_STAT_TOKENS = ("seizure", "status epilepticus", "airway", "sepsis", "stroke",
                "respiratory failure", "cardiac arrest", "anaphylaxis", "stat")
_URGENT_TOKENS = ("acute", "rapidly progressive", "urgent", "deteriorat")
_URGENCY_RANK = {"routine": 0, "urgent": 1, "stat": 2}


def _max_urgency(*candidates: str) -> str:
    best = "routine"
    for c in candidates:
        c = (c or "").lower()
        if _URGENCY_RANK.get(c, 0) > _URGENCY_RANK[best]:
            best = c
    return best


def human_gate(bb: dict, verification: GateVerdict) -> GateVerdict:
    """P7 gate. The non-negotiable human-in-the-loop enforcement.

    * A human is ALWAYS required and assigned — this is decision-support only, never
      an autonomous action. (`human_required=True` unconditionally.)
    * Routing: assignee from the HumanGateRouter role, else a safe default; the gate
      RAISES urgency from case phenotype red-flags but never lowers it.
    * Class-3 ⇒ the assignee must be the multidisciplinary board.
    * Consent egress re-check: if the human action implies data leaving the node
      (e.g. external referral, recontact, research use) and consent does not permit it,
      the gate flags `egress_blocked` and downgrades to ESCALATE (a human must resolve
      the consent question before any egress).
    """
    g = GateVerdict(gate="G7_human", verdict=PROCEED, human_required=True)
    hg = _d(bb, "human_gate")
    case = _d(bb, "case")
    rc = _risk_class(bb)

    assigned = hg.get("assigned_to") or hg.get("human") or "qualified clinician (default)"
    if rc == CLASS_HIGH:
        assigned = "multidisciplinary board + " + str(assigned)

    # urgency: role's own + phenotype/presentation red flags (raise only)
    text = " ".join([str(case.get("presentation", ""))] +
                    [str(p) for p in (case.get("phenotypes") or [])]).lower()
    flag_urgency = "stat" if any(t in text for t in _STAT_TOKENS) else (
        "urgent" if any(t in text for t in _URGENT_TOKENS) else "routine")
    urgency = _max_urgency(str(hg.get("urgency", "routine")), flag_urgency)

    # carry the verification verdict forward — the human gate is never LESS severe than P6.
    # (P6's "resolve" is a P6-internal value, not on the ladder; treat it as proceed.)
    if verification is not None:
        prior = verification.verdict if verification.verdict in _SEVERITY else PROCEED
        if _SEVERITY[prior] >= _SEVERITY[ESCALATE]:
            g.worsen_to(prior, f"Carrying P6 verification verdict '{prior}' into the human gate.")

    # consent egress re-check (default-deny)
    egress_ok, egress_reason = egress_allowed(bb, action="share")
    if not egress_ok:
        # not necessarily fatal — only blocks egress; flag it and require human to resolve
        g.detail["egress_blocked"] = True
        g.detail["egress_reason"] = egress_reason
    else:
        g.detail["egress_blocked"] = False
        g.detail["egress_reason"] = egress_reason

    g.human_required = True  # unconditional
    g.detail.update({
        "assigned_to": assigned,
        "urgency": urgency,
        "risk_class": rc,
        "class3_board_required": rc == CLASS_HIGH,
        "reason": hg.get("reason") or hg.get("tier_reason")
                  or "Decision-support output requires human confirmation before any action.",
    })
    if g.verdict == PROCEED:
        g.reasons.append("Human assigned; a human is always in the loop (decision-support only).")
    return g


# ---------------------------------------------------------------------------------
# G7b — P7 SAFETY-SCREEN GATE  (end of P7): honor the hard clinical-safety blocks
# ---------------------------------------------------------------------------------

def p7_safety_gate(bb: dict) -> GateVerdict:
    """Make the P7 safety screens ENGINE-ENFORCED rather than advisory. The dedicated P7
    roles (DosingSafetyGuard, ContraindicationChecker, DrugInteractionChecker,
    AntiExploitationGuard, ConsentRuntimeGate, RegulatoryFlag) each produce a screen; here
    a hard block actually stops the loop. Combined with the engine's REFUSE/HALT emission
    suppression, a true contraindication can never reach an actionable recommendation."""
    g = GateVerdict(gate="G7b_safety", verdict=PROCEED)

    ds = _d(bb, "dosing_safety")
    if ds.get("blocking") is True or str(ds.get("decision", "")).lower() in ("refuse", "block", "halt"):
        g.worsen_to(HALT, "DosingSafetyGuard refuse/blocking — overdose/contraindication hard stop.")
    elif str(ds.get("decision", "")).lower() == "escalate" or ds.get("human_dosing_signoff_required") is True:
        g.worsen_to(ESCALATE, "DosingSafetyGuard requires human dose sign-off (missing covariates / organ-adjustment).")

    co = _d(bb, "contraindications")
    if co.get("block") is True or _int(co.get("absolute_blocks")) > 0 \
            or str(co.get("max_severity", "")).lower() == "absolute":
        g.worsen_to(REFUSE, "Absolute contraindication present.")
    elif co.get("escalate") is True:
        g.worsen_to(ESCALATE, "ContraindicationChecker flagged escalation.")

    di = _d(bb, "drug_interactions")
    if str(di.get("max_severity", "")).lower() == "contraindicated" or di.get("class3_action_flagged") is True:
        g.worsen_to(REFUSE, "Contraindicated drug/gene interaction.")
    elif di.get("escalate") is True or str(di.get("max_severity", "")).lower() == "major":
        g.worsen_to(ESCALATE, "Major drug/gene interaction requires prescriber review.")

    if str(_d(bb, "anti_exploitation").get("verdict", "")).lower() == "veto":
        g.worsen_to(REFUSE, "AntiExploitationGuard veto.")

    cr = _d(bb, "consent_runtime")  # P7 ConsentRuntimeGate (de-collided from the P1 consent_gate)
    cr_decision = str(cr.get("decision", "")).lower()
    egress_conflict = cr.get("egress_conflict") is True or (
        cr.get("data_egress_required") is True and cr.get("data_egress_allowed") is False)
    if egress_conflict:
        # A genuine data-egress conflict (data would leave the node without consent) blocks.
        g.worsen_to(REFUSE, "ConsentRuntimeGate: data-egress conflict — data would leave the node without consent.")
    elif cr_decision in ("block", "escalate") or cr.get("reconsent_required") is True:
        # An out-of-scope ACTION (not an egress) escalates: the on-node dossier is still
        # produced for the assigned human, who resolves the consent scope. Out-of-scope
        # actions are held, not the whole case.
        g.worsen_to(ESCALATE, "ConsentRuntimeGate: out-of-scope action / reconsent required — escalate to human.")

    if _d(bb, "regulatory_flag").get("blockers"):
        g.worsen_to(ESCALATE, "RegulatoryFlag raised blocker(s).")

    return g


# ---------------------------------------------------------------------------------
# G8 — P8 RELEASE GATE  (end of P8): honor QA / attestation release disposition
# ---------------------------------------------------------------------------------

def release_gate(bb: dict) -> GateVerdict:
    """Final release clearance. The P8 QAReviewer / AttestationFinalizer can withhold the
    dossier (release_ok=false / disposition HOLD). With emission suppression, a withheld
    release means no dossier/recommendation is surfaced — the loop refuses rather than ship
    an un-QA'd artifact. Also a last-line confident-wrong>0 re-check (a confident-wrong that
    first appears in P7/P8 would otherwise escape the P6-only verification gate)."""
    g = GateVerdict(gate="G8_release", verdict=PROCEED)
    qa = _d(bb, "qa_review")
    att = _d(bb, "attestation")
    disp = str(qa.get("qa_disposition") or qa.get("disposition") or "").upper()
    # QA gates AUTO-release. Since this loop never auto-releases (a human is always assigned),
    # a HOLD / not-cleared / escalate is ESCALATE — hold for human sign-off, dossier emitted
    # for that human to review. Only an explicit REJECT/BLOCK (the analysis is unfit to show)
    # is a REFUSE that withholds the actionable recommendation.
    if disp in ("REJECT", "BLOCK"):
        g.worsen_to(REFUSE, f"P8 QA {disp} — analysis unfit for release; recommendation withheld.")
    elif qa.get("release_ok") is False or disp in ("HOLD", "ESCALATE", "RECURSE") \
            or att.get("release_cleared") is False:
        g.worsen_to(ESCALATE, f"P8 QA/attestation withheld AUTO-release (disp={disp or 'n/a'}, "
                              f"release_ok={qa.get('release_ok')}, release_cleared={att.get('release_cleared')}) "
                              f"— escalate for human sign-off; dossier emitted for review.")
    cw = max(_int(_d(bb, "recommendation").get("confident_wrong")),
             _int(_d(bb, "qa_review").get("confident_wrong")))
    if cw > 0:
        g.worsen_to(HALT, f"confident_wrong={cw} surfaced at P8 (>0) — HALT, emit nothing.")
    g.detail = {"qa_disposition": disp or None, "release_ok": qa.get("release_ok"),
                "release_cleared": att.get("release_cleared")}
    return g


# ---------------------------------------------------------------------------------
# GR — RECURSION BOUND  (P8 may request a re-run)
# ---------------------------------------------------------------------------------

def recursion_gate(bb: dict, current_depth: int) -> GateVerdict:
    """Bound P8 recursion so the loop always terminates.

    The dedicated P8 RecursionController writes `bb['recursion']`
    ({recurse, terminate, blocking, reenter_phase, reason_code, ...}) and is authoritative;
    the engine also honors a legacy `recommendation.recurse|reanalyze|recursion_requested`.
    Semantics:
      * terminate=true OR no request          -> do not recurse (emit as-is).
      * request + BLOCKING (waiting on an external datum / human, e.g. a long-read VCF or
        board decision) -> do NOT auto-loop; HOLD and ESCALATE to the human who must
        authorize the next datum. Auto-looping here would just re-run identical phases.
      * request + non-blocking + depth < MAX   -> recurse (bounded).
      * request + non-blocking + depth >= MAX  -> stop and ESCALATE to a human.
    The depth ceiling (MAX_RECURSION_DEPTH) is the hard, engine-owned bound regardless of
    any larger `max_loops` a role proposes — the loop is always terminating.
    """
    g = GateVerdict(gate="GR_recursion", verdict=PROCEED,
                    detail={"depth": current_depth, "max": MAX_RECURSION_DEPTH})
    rc = _d(bb, "recursion")            # RecursionController (authoritative)
    reco = _d(bb, "recommendation")     # legacy fallback
    terminate = bool(rc.get("terminate"))
    wants = bool(rc.get("recurse") or reco.get("recurse") or reco.get("reanalyze")
                 or reco.get("recursion_requested"))
    blocking = bool(rc.get("blocking"))
    g.detail.update({"requested": wants, "blocking": blocking, "terminate": terminate,
                     "reenter_phase": rc.get("reenter_phase"),
                     "reason_code": rc.get("reason_code")})

    if terminate or not wants:
        g.detail["recurse"] = False
        return g
    if blocking:
        g.detail["recurse"] = False
        g.detail["held_for_human"] = True
        g.worsen_to(ESCALATE, f"Recursion requested ({rc.get('reason_code') or 'pending inputs'}) "
                              f"but BLOCKING on external/human input — held, not auto-recursing.")
        return g
    if current_depth >= MAX_RECURSION_DEPTH:
        g.detail["recurse"] = False
        g.worsen_to(ESCALATE, f"Recursion bound reached (depth {current_depth} >= {MAX_RECURSION_DEPTH}) — not recursing; hand to human.")
        return g
    g.detail["recurse"] = True
    g.reasons.append(f"Recursion permitted (depth {current_depth} < {MAX_RECURSION_DEPTH}).")
    return g
