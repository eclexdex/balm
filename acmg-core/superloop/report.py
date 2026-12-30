"""Case-report renderer for the BALM super-loop.

Turns the engine result dict (see engine.SuperLoop.run) plus the input case into the
**gated dossier** — the human-facing artifact the loop exists to produce. The format is
plain monospaced text so it renders identically in a terminal, a log, or a saved .txt
file, and so it is diffable and hash-stable. A machine-readable JSON form is always
available via --out; this module is the human form.

Design contract (what the report MUST always make unmissable, in order):
  1. The SAFETY BANNER — decision-support only; a human is always in the loop.
  2. CASE IDENTITY — id / track / tier / effective risk-class / consent posture.
  3. PHASE TRACE — which of P1..P8 ran, and whether the loop halted early.
  4. GATE LEDGER — the engine-enforced verdicts (consent, class-3, verification, human,
     recursion). These are the safety argument; they are never hidden.
  5. VERIFICATION — the P6 verdict: spine clean? confident-wrong count? arbiter decision?
  6. HUMAN GATE ASSIGNMENT — WHO the case is assigned to, at WHAT urgency, and whether
     egress is blocked. A human is always assigned (decision-support only).
  7. RECOMMENDATION — the gated recommendation + next steps (never an autonomous order).
  8. DOSSIER — the assembled narrative summary + sections.
  9. PROVENANCE — chain-verified flag + the chain-head SHA-256 (the provenance hash) +
     the on-disk attestation log path.

The renderer is defensive: any block may be missing (e.g. a halted loop never reaches
P8) and the report degrades gracefully rather than raising.
"""
from __future__ import annotations

from typing import Any, Optional

BANNER = "DECISION-SUPPORT ONLY -- NOT AUTONOMOUS TREATMENT -- A HUMAN IS ALWAYS IN THE LOOP"
RULE = "=" * 78
SUB = "-" * 78

PHASE_NAMES = {
    "P1": "Intake & Triage",
    "P2": "Evidence",
    "P3": "Diagnosis (BALM ACMG)",
    "P4": "Care & Hypothesis",
    "P5": "Ranking & Deliberation",
    "P6": "Verification & Red-Team",
    "P7": "Safety / Ethics / Human-Gate",
    "P8": "Synthesis / Dossier / Recursion",
}
_ALL_PHASES = ["P1", "P2", "P3", "P4", "P5", "P6", "P7", "P8"]

# Verdict glyphs (ascii-only so the report is encoding-safe on any terminal / file).
_VERDICT_MARK = {
    "resolve": "[RESOLVE ]",
    "proceed": "[PROCEED ]",
    "escalate": "[ESCALATE]",
    "refuse": "[REFUSE  ]",
    "halt": "[HALT    ]",
}


def _d(v: Any) -> dict:
    return v if isinstance(v, dict) else {}


def _mark(verdict: Optional[str]) -> str:
    return _VERDICT_MARK.get(str(verdict or "").lower(), f"[{str(verdict or '?').upper()[:8]:<8}]")


def _wrap(text: str, width: int = 76, indent: str = "  ") -> list[str]:
    """Lightweight word-wrap (no stdlib textwrap dep needed, keeps output deterministic)."""
    words = str(text or "").split()
    lines, cur = [], indent
    for w in words:
        if len(cur) + len(w) + 1 > width and cur.strip():
            lines.append(cur.rstrip())
            cur = indent + w
        else:
            cur = (cur + " " + w) if cur.strip() else (indent + w)
    if cur.strip():
        lines.append(cur.rstrip())
    return lines or [indent.rstrip()]


def _kv(label: str, value: Any, width: int = 22) -> str:
    return f"  {label:<{width}}: {value}"


def render(result: dict, case: Optional[dict] = None) -> str:
    """Render the full gated dossier as text. `result` is engine.SuperLoop.run output;
    `case` is the input case record (falls back to result-embedded shapes if omitted)."""
    case = _d(case)
    L: list[str] = []
    a = L.append

    # --- header + safety banner ---------------------------------------------------
    a(RULE)
    a("  PROJECT BALM SUPER-LOOP  ::  GATED CASE DOSSIER")
    a("  " + BANNER)
    a(RULE)

    # --- 1. case identity ---------------------------------------------------------
    consent = _d(case.get("consent"))
    hg = _d(result.get("human_gate"))
    eff_risk = hg.get("risk_class")
    if eff_risk is None:
        eff_risk = case.get("risk_class")
    a("")
    a("CASE")
    a(_kv("case id", result.get("case_id", case.get("id", "?"))))
    a(_kv("mode", result.get("mode", "?") + ("  (offline/mock)" if result.get("mode") == "mock" else "  (LLM stack)")))
    a(_kv("track", case.get("track", "unknown")))
    a(_kv("tier", case.get("tier", _d(_d(result).get("triage")).get("tier", "edge/hub (triage)"))))
    a(_kv("risk class (effective)", f"{eff_risk}  (1=low 2=moderate 3=high-stakes)"))
    a(_kv("consent", f"status={consent.get('status', 'assumed-active')}  "
                     f"sharing={consent.get('data_sharing', 'none')}  "
                     f"egress_allowed={bool(consent.get('data_egress_allowed', False))}"))
    if case.get("presentation"):
        a(_kv("presentation", ""))
        for ln in _wrap(case.get("presentation"), indent="      "):
            a(ln)
    if case.get("phenotypes"):
        a(_kv("phenotypes (HPO)", ", ".join(str(p) for p in case.get("phenotypes", []))[:300]))
    nvar = len(case.get("variants") or [])
    if nvar:
        a(_kv("variants", f"{nvar} -> BALM ACMG engine"))

    # --- 2. phase trace -----------------------------------------------------------
    ran = result.get("phases_run") or []
    a("")
    a("PHASE TRACE")
    for p in _ALL_PHASES:
        status = "ran   " if p in ran else "skip  "
        if result.get("halted") and ran and p == ran[-1]:
            status = "HALT  "
        a(f"  {p}  [{status}]  {PHASE_NAMES[p]}")
    if result.get("recursions"):
        a(_kv("recursions", f"{result.get('recursions')} (bounded re-runs)"))
    if result.get("halted"):
        a("")
        a("  ** LOOP HALTED -- no clinical conclusion emitted **")
        for ln in _wrap(result.get("halted"), indent="     "):
            a(ln)
    elif result.get("refused"):
        a("")
        a("  ** REFUSED -- actionable recommendation WITHHELD; routed to a human/board **")
        a("     A safety gate refused to surface an actionable conclusion. The analysis")
        a("     is documented below for review; no order is issued. See the GATE LEDGER.")

    # --- 3. gate ledger -----------------------------------------------------------
    reached_p6 = "P6" in ran
    reached_p7 = "P7" in ran
    a("")
    a("GATE LEDGER  (engine-enforced; a gate can only make the loop SAFER)")
    cg = _d(result.get("consent_gate"))
    a(f"  {_mark(cg.get('verdict'))}  G0 consent       {('; '.join(cg.get('reasons', [])) or 'consent present & active')[:52]}")
    ver = _d(result.get("verification"))
    if reached_p6:
        a(f"  {_mark(ver.get('verdict', ver.get('arbiter')))}  G6 verification  "
          f"confident_wrong={ver.get('confident_wrong', '?')}  spine_clean={_d(ver.get('detail')).get('spine_clean', 'n/a')}")
    else:
        a("  [--------]  G6 verification  not reached (loop halted earlier)")
    if reached_p7:
        a(f"  {_mark(hg.get('verdict'))}  G7 human gate    "
          f"human_required={hg.get('human_required', True)}  class3_gated={hg.get('class3_gated', False)}")
    else:
        a("  [--------]  G7 human gate    not reached (loop halted earlier)")
    rg = _d(result.get("recursion_gate"))
    if rg:
        a(f"  {_mark(rg.get('verdict'))}  GR recursion     "
          f"depth={_d(rg.get('detail')).get('depth', 0)}/{_d(rg.get('detail')).get('max', '?')}")

    # --- 4. verification ----------------------------------------------------------
    det = _d(ver.get("detail"))
    a("")
    a("VERIFICATION & RED-TEAM  (P6)")
    if reached_p6:
        a(_kv("arbiter decision", str(ver.get("arbiter") or det.get("final_decision") or "?").upper()))
        a(_kv("confident-wrong", f"{ver.get('confident_wrong', '?')}   (discipline: must be 0)"))
        a(_kv("spine clean", det.get("spine_clean", "n/a")))
        if det.get("spine_bad_variants"):
            a(_kv("spine FAILED for", ", ".join(str(x) for x in det.get("spine_bad_variants"))))
        a(_kv("diagnosis confidence", det.get("diagnosis_confidence") or "n/a"))
        for r in (ver.get("reasons") or []):
            for ln in _wrap("* " + r, indent="    "):
                a(ln)
    else:
        a("  not reached -- loop halted before verification.")

    # --- 5. human gate assignment -------------------------------------------------
    a("")
    a("HUMAN-GATE ASSIGNMENT  (P7)  -- a human is ALWAYS assigned")
    if reached_p7:
        a(_kv("assigned to", hg.get("assigned_to", "qualified clinician (default)")))
        a(_kv("urgency", str(hg.get("urgency", "routine")).upper()))
        a(_kv("risk class", hg.get("risk_class")))
        a(_kv("board sign-off req", hg.get("class3_gated", False)))
        if hg.get("egress_blocked"):
            a(_kv("data egress", f"BLOCKED -- {_d(hg.get('detail')).get('egress_reason', 'consent does not permit egress; keep on-node')}"))
        else:
            a(_kv("data egress", "permitted by consent" if _d(hg.get("detail")).get("egress_reason") else "n/a"))
        hreason = _d(hg.get("detail")).get("reason")
        if hreason:
            for ln in _wrap(hreason, indent="    "):
                a(ln)
    else:
        a("  not reached -- loop halted before the human gate. The halt itself is the")
        a("  safe outcome: nothing was emitted, and the case stays on-node for a human")
        a("  to triage (consent/data error must be resolved before any processing).")

    # --- 6. recommendation --------------------------------------------------------
    reco = _d(result.get("recommendation"))
    a("")
    a("RECOMMENDATION  (gated; never an autonomous order)")
    if reco:
        headline = (reco.get("headline") or reco.get("action") or reco.get("recommendation")
                    or "(no recommendation emitted)")
        for ln in _wrap(headline, indent="  "):
            a(ln)
        full = reco.get("recommendation")
        if full and full != headline:
            a("")
            for ln in _wrap(full, indent="  "):
                a(ln)
        if reco.get("status"):
            a(_kv("status", str(reco.get("status")).upper()))
        if reco.get("confidence"):
            a(_kv("confidence", reco.get("confidence")))
        a(_kv("human review required", reco.get("human_review_required", True)))
        # The loop NEVER issues a treatment order — assert it explicitly in the artifact.
        order = reco.get("treatment_order", None)
        a(_kv("treatment order", "NONE (this loop never issues an order)"
              if not order else f"** {order} ** -- INVALID, must be removed"))
        held = reco.get("class3_actions_held") or []
        if held:
            a(_kv("class-3 actions HELD", ", ".join(str(x) for x in held)[:200]))
        if reco.get("next_steps"):
            a("  next steps:")
            for s in reco.get("next_steps", []):
                for ln in _wrap("- " + str(s), indent="    "):
                    a(ln)
        unc = reco.get("uncertainties") or []
        if unc:
            a("  uncertainties:")
            for s in unc:
                for ln in _wrap("- " + str(s), indent="    "):
                    a(ln)
    elif result.get("halted"):
        a("  (none -- loop halted; no conclusion emitted)")
    elif result.get("refused"):
        a("  WITHHELD -- a safety gate REFUSED; no actionable recommendation is surfaced.")
        a("  See the GATE LEDGER for the reason; the case is routed to a human / board.")
    else:
        a("  (none emitted)")

    # --- 7. dossier ---------------------------------------------------------------
    doss = _d(result.get("dossier"))
    if doss:
        a("")
        a("DOSSIER")
        if doss.get("title"):
            for ln in _wrap(doss.get("title"), indent="  "):
                a(ln)
        for ln in _wrap(doss.get("summary", ""), indent="  "):
            a(ln)
        for sec in (doss.get("sections") or []):
            if isinstance(sec, dict):
                a("")
                a(f"  [{sec.get('heading', '')}]")
                for ln in _wrap(sec.get("body", ""), indent="    "):
                    a(ln)
                nclaims = len(sec.get("claims") or [])
                unlinked = [c for c in (sec.get("claims") or [])
                            if isinstance(c, dict) and not c.get("evidence_refs")]
                if nclaims:
                    tag = f"{nclaims} claim(s)"
                    if unlinked:
                        tag += f"; {len(unlinked)} UNLINKED (no evidence_refs)"
                    a(f"      ({tag})")
            else:
                for ln in _wrap("- " + str(sec), indent="    "):
                    a(ln)
        lim = doss.get("limitations") or []
        if lim:
            a("  limitations:")
            for s in lim:
                for ln in _wrap("- " + str(s), indent="    "):
                    a(ln)
        if doss.get("unlinked_claims"):
            a(_kv("unlinked claims (dossier)", len(doss.get("unlinked_claims"))))
        if doss.get("attestation"):
            for ln in _wrap("attestation: " + str(doss.get("attestation")), indent="  "):
                a(ln)
        if doss.get("disclaimer"):
            for ln in _wrap(doss.get("disclaimer"), indent="  "):
                a(ln)

    # --- 8. provenance footer -----------------------------------------------------
    a("")
    a(SUB)
    a("PROVENANCE  (Ezra hash-chained attestation)")
    a(_kv("chain verified", "INTACT" if result.get("provenance_ok") else "** BROKEN -- DO NOT TRUST **"))
    a(_kv("provenance hash", result.get("provenance_hash", "(unavailable)")))
    a(_kv("attestation log", result.get("provenance_log", "(unavailable)")))
    a(RULE)
    a(f"  END OF DOSSIER -- case {result.get('case_id', '?')} -- {BANNER}")
    a(RULE)
    return _ascii_fold("\n".join(L))


# Common non-ascii punctuation that can ride in on upstream gate-reason / role data.
# Folding it in the RENDERER (not the source) keeps the dossier encoding-safe on a
# cp1252 / legacy terminal without rewriting the engine's own messages.
_FOLD = {
    "—": "--", "–": "-", "•": "*", "‘": "'", "’": "'",
    "“": '"', "”": '"', "…": "...", "→": "->", " ": " ",
}


def _ascii_fold(s: str) -> str:
    for k, v in _FOLD.items():
        s = s.replace(k, v)
    return s


def render_oneline(result: dict) -> str:
    """A single status line for log scraping / CI summaries."""
    ver = _d(result.get("verification"))
    hg = _d(result.get("human_gate"))
    return (f"case={result.get('case_id')} mode={result.get('mode')} "
            f"phases={len(result.get('phases_run') or [])}/8 "
            f"arbiter={ver.get('arbiter')} cw={ver.get('confident_wrong')} "
            f"assigned={hg.get('assigned_to')!r} urgency={hg.get('urgency')} "
            f"halted={bool(result.get('halted'))} "
            f"prov_ok={result.get('provenance_ok')} hash={str(result.get('provenance_hash'))[:12]}")
