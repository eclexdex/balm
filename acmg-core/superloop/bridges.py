"""Bridges from super-loop roles to the existing BALM interpretation engine and the
vendored Robin ranking core.

Design rule: a bridge NEVER raises into the loop. If BALM's deps or the network are
unavailable, it returns {"available": False, "reason": ...} and the role falls back to
its own (LLM or mock) output. This keeps the loop runnable on any host while letting it
use the real ACMG engine wherever BALM is installed (the-runtime-host).
"""
from __future__ import annotations

import random
from typing import Optional

from . import ranking


def balm_classify_case(case: dict, hub: bool = True, use_llm: bool = False) -> dict:
    """Run the real BALM ACMG engine over every variant in the case.

    Returns a compact, JSON-able block per variant: decision (resolve/escalate/refuse),
    classification, points, criteria codes, and the held-out ClinVar truth (for audit only).
    """
    variants = case.get("variants") or []
    if not variants:
        return {"available": False, "reason": "no variants in case", "results": []}
    try:
        from balm.attending import classify  # lazy: pulls httpx + network
    except Exception as e:  # noqa: BLE001
        return {"available": False, "reason": f"BALM import failed: {e}", "results": []}

    results: list[dict] = []
    for v in variants:
        vid = v.get("hgvs_g") or v.get("variant_id") or v.get("id")
        gene = v.get("gene")
        if not vid:
            continue
        try:
            res = classify(vid, gene_hint=gene, use_llm=use_llm, hub=hub).model_dump(mode="json")
        except Exception as e:  # noqa: BLE001
            results.append({"variant": vid, "gene": gene, "error": str(e)})
            continue
        mod = res.get("moderator") or {}
        arb = res.get("arbiter") or {}
        results.append({
            "variant": vid,
            "gene": gene,
            "decision": arb.get("decision"),
            "classification": mod.get("classification"),
            "points": mod.get("total_points"),
            "criteria": [c.get("code") for c in (mod.get("applied") or [])],
            "emitted": res.get("emitted"),
            "spine_ok": (res.get("spine") or {}).get("ok"),
            "clinvar_truth": res.get("clinvar_truth"),  # audit only — not used as input
        })

    decisions = [r.get("decision") for r in results if "decision" in r]
    classes = [r.get("classification") for r in results]
    return {
        "available": True,
        "n_variants": len(results),
        "results": results,
        "any_escalated": any(d == "escalate" for d in decisions),
        "any_pathogenic": any(c in ("pathogenic", "likely_pathogenic") for c in classes),
        "any_refused": any(d == "refuse" for d in decisions),
    }


def robin_rank(candidates: list[dict], verdicts: Optional[list] = None, seed: int = 0) -> dict:
    """Rank candidate hypotheses with the vendored Robin BTL core.

    `candidates` are dicts (each ideally with an 'id'/'name'/'hypothesis'). `verdicts` are
    pairwise judge outcomes [{"winner": id, "loser": id}, ...]. With no verdicts supplied,
    a deterministic seeded round-robin over the given prior order is used so the loop still
    produces a stable ranking offline (a placeholder for live judge calls).
    """
    if not candidates:
        return {"available": False, "reason": "no candidates", "ranked": []}
    ids = [str(c.get("id", k)) for k, c in enumerate(candidates)]

    vs: list[ranking.Verdict] = []
    if verdicts:
        for d in verdicts:
            w, l = d.get("winner"), d.get("loser")
            if w is not None and l is not None:
                vs.append(ranking.Verdict(winner_id=str(w), loser_id=str(l), judge=str(d.get("judge", ""))))
    else:
        # Offline placeholder: prior order = candidate order; earlier beats later.
        rng = random.Random(seed)
        for a, b in ranking.make_pairs(ids, rng):
            ia, ib = ids.index(a), ids.index(b)
            w, l = (a, b) if ia < ib else (b, a)
            vs.append(ranking.Verdict(winner_id=w, loser_id=l, judge="prior-order"))

    block = ranking.rank_candidates(candidates, vs)
    block["available"] = True
    block["verdicts_supplied"] = bool(verdicts)
    return block
