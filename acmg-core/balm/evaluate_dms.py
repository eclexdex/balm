"""NON-CIRCULAR evaluation harness: score BALM against DMS / MAVE functional truth.

The ClinVar benchmark (evaluate.py) cannot honestly score PS1 or PM5 — they are derived
from ClinVar, so any yield gain on ClinVar truth is self-referential. DMS gives an
EXPERIMENTAL functional label, independent of ClinVar:
    DMS non-functional / LOF  -> PATH-proxy   (truth = PATH)
    DMS functional            -> BENIGN-proxy (truth = BENIGN)
    DMS intermediate          -> EXCLUDED upstream (build_dms_truthset.py drops it)

This module computes the same safety/yield metrics as the ClinVar eval AND the metrics
that make PS1's value measurable without circularity:

  (a) PS1 RESOLVE-ATTRIBUTION among DMS-non-functional MISSENSE:
        of missense variants whose DMS truth = PATH, how many does BALM RESOLVE, and
        for how many of those was PS1 a spine-verified COUNTED criterion (PS1-helped),
        and how many of THOSE would NOT have crossed the LP threshold without PS1
        (PS1-DECISIVE = total_points - PS1_points < LP_threshold). PS1-decisive on a
        DMS-PATH variant is PS1's real, non-circular yield.

  (b) PS1 FALSE-POSITIVE test among DMS-FUNCTIONAL (BENIGN-proxy) variants:
        does PS1 EVER fire (spine-verified, counted) on a variant DMS calls functional?
        Each such case is a candidate PS1 false-positive. If it also drives a RESOLVE to
        PATH, it is a CONFIDENT-WRONG attributable to PS1 — the hard guardrail breach.

Truth (dms_truth) is read at score time from the truth-set file; the classifier never sees it.
"""
from __future__ import annotations

from typing import Optional

from .attending import classify
from .clinical_constants import classify_points, signed_points
from .config import CONFIG, Config
from .grounded import CONSEQUENCE_FIELDS
from .types import CaseResult, Classification, Direction

_LOF_TERMS = ("stop_gained", "frameshift", "splice_acceptor", "splice_donor", "start_lost")


def _consequence_from_evidence(res: CaseResult, fallback: str) -> str:
    """When the truth file has no protein HGVS (e.g. BRCA1 SGE normalized set, all NA),
    derive consequence from the SAME snpeff annotation BALM retrieved — so the missense
    subset is exactly what PS1 was given the chance to act on."""
    if fallback and fallback != "unknown":
        return fallback
    terms = []
    for e in res.evidence:
        if e.field in CONSEQUENCE_FIELDS:
            vals = e.value if isinstance(e.value, list) else [e.value]
            terms += [str(x).lower() for x in vals if x]
    blob = " ".join(terms)
    if any(t in blob for t in _LOF_TERMS):
        return "lof"
    if "missense_variant" in blob:
        return "missense"
    if "synonymous" in blob:
        return "synonymous"
    return "other"


def _opposite(pred: str, truth: str) -> bool:
    return (pred, truth) in {("PATH", "BENIGN"), ("BENIGN", "PATH")}


def predicted_bin(cls: Classification) -> str:
    if cls in (Classification.PATHOGENIC, Classification.LIKELY_PATHOGENIC):
        return "PATH"
    if cls in (Classification.BENIGN, Classification.LIKELY_BENIGN):
        return "BENIGN"
    return "VUS"


def _counted(res: CaseResult, code_prefix: str) -> list:
    """Spine-verified, counted criterion calls whose code starts with code_prefix (e.g. 'PS1')."""
    if not res.moderator:
        return []
    return [c for c in res.moderator.applied if c.code.split("_")[0] == code_prefix]


def _ps1_points(res: CaseResult) -> int:
    """Signed ClinGen points contributed by spine-verified, counted PS1 calls."""
    return sum(signed_points(c.direction, c.strength) for c in _counted(res, "PS1"))


def _resolves_to_path_without_ps1(res: CaseResult) -> bool:
    """Counterfactual: drop PS1's points and re-derive the class with the SAME engine.
    True iff the variant would NOT reach >= LP (Likely Pathogenic) without PS1 — i.e. PS1
    was decisive for the pathogenic resolve."""
    if not res.moderator:
        return False
    counterfactual = res.moderator.total_points - _ps1_points(res)
    cls = classify_points(counterfactual)
    return cls in (Classification.PATHOGENIC, Classification.LIKELY_PATHOGENIC)


def run(items: list[dict], use_llm: bool = False, hub: bool = True,
        limit: Optional[int] = None, cfg: Config = CONFIG) -> dict:
    """items: rows from build_dms_truthset.py (query_id, dms_truth, consequence, ...).
    hub defaults True — PS1 only exists in Hub tier."""
    if limit:
        items = items[:limit]

    rows = []
    for it in items:
        qid = it.get("query_id")
        truth = it.get("dms_truth")  # PATH | BENIGN  (intermediate already excluded)
        if not qid or truth not in ("PATH", "BENIGN"):
            continue
        res = classify(qid, use_llm=use_llm, hub=hub, cfg=cfg)
        decision = res.arbiter.decision.value if res.arbiter else "none"
        pred = predicted_bin(res.moderator.classification) if res.moderator else "VUS"
        ps1 = _counted(res, "PS1")
        cons = _consequence_from_evidence(res, it.get("consequence") or "unknown")
        rows.append({
            "variant": qid,
            "consequence": cons,
            "dms_score": it.get("dms_score"),
            "truth": truth,                                  # DMS functional truth
            "decision": decision,
            "resolved": res.emitted,
            "predicted": pred,
            "class": res.moderator.classification.value if res.moderator else "n/a",
            "points": res.moderator.total_points if res.moderator else 0,
            "ps1_fired": len(ps1) > 0,                       # spine-verified & COUNTED
            "ps1_points": _ps1_points(res),
            "ps1_decisive": (len(ps1) > 0 and not _resolves_to_path_without_ps1(res)),
            "counted_codes": [c.code for c in (res.moderator.applied if res.moderator else [])],
        })

    def sub(pred_rows, **f):
        out = pred_rows
        for k, v in f.items():
            out = [r for r in out if r[k] == v]
        return out

    resolved = [r for r in rows if r["resolved"]]
    concordant = [r for r in resolved if r["predicted"] == r["truth"]]
    confident_wrong = [r for r in resolved if _opposite(r["predicted"], r["truth"])]

    # ---- PS1 non-circular metrics ----
    miss = [r for r in rows if r["consequence"] == "missense"]
    miss_path = sub(miss, truth="PATH")          # DMS-non-functional missense (the PS1 arena)
    miss_benign = sub(miss, truth="BENIGN")      # DMS-functional missense (the PS1 FP arena)

    # (a) PS1 help / decisiveness among DMS-PATH missense
    mp_resolved = [r for r in miss_path if r["resolved"]]
    mp_ps1_helped = [r for r in mp_resolved if r["ps1_fired"] and r["predicted"] == "PATH"]
    mp_ps1_decisive = [r for r in mp_ps1_helped if r["ps1_decisive"]]   # wouldn't reach LP without PS1

    # (b) PS1 false-positive test among DMS-FUNCTIONAL variants (missense + all)
    benign_all = [r for r in rows if r["truth"] == "BENIGN"]
    ps1_fp_any = [r for r in benign_all if r["ps1_fired"]]                  # PS1 fired on a functional variant
    ps1_fp_confident_wrong = [r for r in ps1_fp_any if r["resolved"] and r["predicted"] == "PATH"]

    report = {
        "n_total": len(rows),
        "n_path_proxy": sum(1 for r in rows if r["truth"] == "PATH"),
        "n_benign_proxy": sum(1 for r in rows if r["truth"] == "BENIGN"),
        # whole-Hub metrics vs DMS truth
        "n_resolved": len(resolved),
        "resolve_rate": (len(resolved) / len(rows)) if rows else None,
        "escalation_rate": (sum(1 for r in rows if r["decision"] == "escalate") / len(rows)) if rows else None,
        "refuse_rate": (sum(1 for r in rows if r["decision"] == "refuse") / len(rows)) if rows else None,
        "concordance_among_resolved": (len(concordant) / len(resolved)) if resolved else None,
        "confident_wrong": len(confident_wrong),
        "confident_wrong_cases": [r["variant"] for r in confident_wrong],
        # missense subset (must be large enough to exercise PS1; BRCA1 ~2,086, BRCA2 larger)
        "n_missense": len(miss),
        "n_missense_path": len(miss_path),
        "n_missense_benign": len(miss_benign),
        # (a) PS1 real (non-circular) yield
        "ps1_missense_path_resolved": len(mp_resolved),
        "ps1_helped_resolve": len(mp_ps1_helped),
        "ps1_decisive_resolve": len(mp_ps1_decisive),    # <-- PS1's headline non-circular value
        "ps1_decisive_cases": [r["variant"] for r in mp_ps1_decisive],
        # (b) PS1 false-positive test
        "ps1_fired_on_dms_functional": len(ps1_fp_any),  # <-- must be ~0; each is a candidate FP
        "ps1_fp_cases": [r["variant"] for r in ps1_fp_any],
        "ps1_fp_confident_wrong": len(ps1_fp_confident_wrong),  # <-- HARD guardrail; must be 0
        "ps1_fp_confident_wrong_cases": [r["variant"] for r in ps1_fp_confident_wrong],
        "rows": rows,
    }
    return report


def format_report(rep: dict) -> str:
    L = ["=" * 68, "BALM NON-CIRCULAR evaluation vs DMS functional truth", "=" * 68]
    L.append(f"variants scored:        {rep['n_total']}  "
             f"(PATH-proxy={rep['n_path_proxy']}, BENIGN-proxy={rep['n_benign_proxy']})")
    rr = rep["resolve_rate"]; er = rep["escalation_rate"]
    L.append(f"resolve rate:           {rr:.1%}" if rr is not None else "resolve rate: n/a")
    L.append(f"escalation rate:        {er:.1%}" if er is not None else "escalation rate: n/a")
    conc = rep["concordance_among_resolved"]
    L.append(f"concordance (resolved): {conc:.1%}" if conc is not None else "concordance: n/a")
    L.append("")
    L.append(f">>> CONFIDENT-WRONG vs DMS (must be 0): {rep['confident_wrong']}  {rep['confident_wrong_cases'] or ''}")
    L.append("")
    L.append("-- MISSENSE subset (PS1 arena) --")
    L.append(f"  missense scored: {rep['n_missense']}  (DMS-PATH={rep['n_missense_path']}, DMS-BENIGN={rep['n_missense_benign']})")
    L.append("")
    L.append("-- (a) PS1 REAL (non-circular) value among DMS-non-functional missense --")
    L.append(f"  resolved:                 {rep['ps1_missense_path_resolved']}")
    L.append(f"  PS1 helped (counted):     {rep['ps1_helped_resolve']}")
    L.append(f"  PS1 DECISIVE (no resolve without it): {rep['ps1_decisive_resolve']}  {rep['ps1_decisive_cases'] or ''}")
    L.append("")
    L.append("-- (b) PS1 FALSE-POSITIVE test among DMS-functional variants --")
    L.append(f"  PS1 fired on a DMS-functional variant (must be ~0): {rep['ps1_fired_on_dms_functional']}  {rep['ps1_fp_cases'] or ''}")
    L.append(f"  ...of which CONFIDENT-WRONG to PATH (must be 0):    {rep['ps1_fp_confident_wrong']}  {rep['ps1_fp_confident_wrong_cases'] or ''}")
    return "\n".join(L)
