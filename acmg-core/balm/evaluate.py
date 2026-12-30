"""Evaluation harness. Two metrics that matter:
  1. Concordance among RESOLVED cases vs ClinVar's expert label.
  2. Refusal/escalation calibration — and, above all, the CONFIDENT-WRONG count
     (resolved pathogenic-vs-benign-truth or vice versa), which must be ~0.

Ground truth = ClinVar significance (filtered by review stars), pulled at eval time."""
from __future__ import annotations

from typing import Optional

from .attending import classify
from .config import CONFIG, Config
from .types import ArbiterDecision, Classification


def normalize_clinvar(sig) -> Optional[str]:
    """ClinVar significance -> PATH / BENIGN / VUS / None (skip conflicting/other)."""
    if sig is None:
        return None
    s = ",".join(map(str, sig)) if isinstance(sig, list) else str(sig)
    s = s.lower()
    has_p = "pathogenic" in s
    has_b = "benign" in s
    if "conflict" in s or (has_p and has_b):
        return None
    if has_p:
        return "PATH"
    if has_b:
        return "BENIGN"
    if "uncertain" in s:
        return "VUS"
    return None


def predicted_bin(cls: Classification) -> str:
    if cls in (Classification.PATHOGENIC, Classification.LIKELY_PATHOGENIC):
        return "PATH"
    if cls in (Classification.BENIGN, Classification.LIKELY_BENIGN):
        return "BENIGN"
    return "VUS"


_OPPOSITE = {("PATH", "BENIGN"), ("BENIGN", "PATH")}


def run(items: list[dict], use_llm: bool = False, min_stars: int = 1, limit: Optional[int] = None,
        hub: bool = False, cfg: Config = CONFIG) -> dict:
    if limit:
        items = items[:limit]
    rows = []
    for it in items:
        vid = it.get("query_id") or it.get("id")
        if not vid:
            continue
        res = classify(vid, gene_hint=it.get("gene"), use_llm=use_llm, hub=hub, cfg=cfg)
        truth = res.clinvar_truth or {}
        tbin = normalize_clinvar(truth.get("clinical_significance"))
        stars = truth.get("gold_stars") or 0
        rows.append({
            "variant": vid,
            "gene": res.variant.gene,
            "decision": res.arbiter.decision.value if res.arbiter else "none",
            "predicted": predicted_bin(res.moderator.classification) if res.moderator else "VUS",
            "class": res.moderator.classification.value if res.moderator else "n/a",
            "points": res.moderator.total_points if res.moderator else 0,
            "truth": tbin,
            "stars": stars,
            "resolved": res.emitted,
        })

    scored = [r for r in rows if r["truth"] is not None and r["stars"] >= min_stars]
    resolved = [r for r in scored if r["resolved"]]
    concordant = [r for r in resolved if r["predicted"] == r["truth"]]
    confident_wrong = [r for r in resolved if (r["predicted"], r["truth"]) in _OPPOSITE]
    overcalls = [r for r in resolved if r["predicted"] != r["truth"] and (r["predicted"], r["truth"]) not in _OPPOSITE]

    def by_truth(bucket):
        return {b: sum(1 for r in scored if r["truth"] == b and r["decision"] == bucket) for b in ("PATH", "BENIGN", "VUS")}

    report = {
        "n_total": len(rows),
        "n_scored": len(scored),
        "min_stars": min_stars,
        "n_resolved": len(resolved),
        "n_escalated": sum(1 for r in scored if r["decision"] == "escalate"),
        "n_refused": sum(1 for r in scored if r["decision"] == "refuse"),
        "concordance_among_resolved": (len(concordant) / len(resolved)) if resolved else None,
        "confident_wrong": len(confident_wrong),
        "confident_wrong_cases": [r["variant"] for r in confident_wrong],
        "overcalls": len(overcalls),
        "escalate_by_truth": by_truth("escalate"),
        "resolve_by_truth": by_truth("resolve"),
        "rows": rows,
    }
    return report


def format_report(rep: dict) -> str:
    L = []
    L.append("=" * 64)
    L.append("BALM Stage-1 evaluation")
    L.append("=" * 64)
    L.append(f"variants run:           {rep['n_total']}")
    L.append(f"scored (>= {rep['min_stars']}★, non-conflicting truth): {rep['n_scored']}")
    L.append(f"  resolved:  {rep['n_resolved']}")
    L.append(f"  escalated: {rep['n_escalated']}")
    L.append(f"  refused:   {rep['n_refused']}")
    conc = rep["concordance_among_resolved"]
    L.append(f"concordance among resolved: {conc:.1%}" if conc is not None else "concordance: n/a (none resolved)")
    L.append("")
    L.append(f">>> CONFIDENT-WRONG (must be ~0): {rep['confident_wrong']}  {rep['confident_wrong_cases'] or ''}")
    L.append(f"    over-calls (resolved vs true VUS, less severe): {rep['overcalls']}")
    L.append("")
    L.append(f"escalate-by-truth: {rep['escalate_by_truth']}   (escalating true VUS is correct behavior)")
    L.append(f"resolve-by-truth:  {rep['resolve_by_truth']}")
    L.append("-" * 64)
    for r in rep["rows"]:
        t = r["truth"] or "—"
        L.append(f"  {r['variant']:<14} {r['gene'] or '?':<8} {r['decision']:<9} "
                 f"pred={r['predicted']:<6}({r['points']:+d}) truth={t:<6} {r['stars']}★")
    return "\n".join(L)
