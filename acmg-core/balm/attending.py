"""The Attending — case orchestrator. Owns the pipeline for one variant and
enforces the gates. No raw analysis of its own; it composes the specialists:

  evidence → gene-constraint → grounded engine → SPINE → Moderator
           → deliberation (cross-check + missing) → Disagreement → ARBITER
"""
from __future__ import annotations

from typing import Optional

from . import clinical_constants as C
from . import deliberation
from . import spine as spine_mod
from .arbiter import arbitrate, detect_disagreements
from .clinical_constants import assert_verified
from .config import CONFIG, Config
from .clinvar_residue import ResidueRetriever
from .evidence import EvidenceRetriever
from .exceptions import is_ba1_exception
from .ingest_validator import validate_variant
from .filtering_af import FilteringAFRetriever
from .gene_constraint import GeneConstraintRetriever
from .grounded import CONSEQUENCE_FIELDS, grounded_criteria
from .maxaf import gene_maxaf
from .regional_constraint import RegionalConstraintRetriever
from .llm import LLMClient
from .moderator import moderate
from .scribe import Scribe
from .types import (
    ArbiterDecision, ArbiterVerdict, CaseResult, Direction, ModeratorVerdict,
    SpineReport, Variant,
)


def _safe(s: str) -> str:
    return "".join(ch if ch.isalnum() else "_" for ch in s)[:80] or "case"


def _has_null_consequence(evidence) -> bool:
    """Whether any retrieved consequence is LOF — gene-constraint (gnomAD GraphQL) is
    only needed to ground PVS1, so skip the call otherwise."""
    for e in evidence:
        if e.field in CONSEQUENCE_FIELDS:
            vals = e.value if isinstance(e.value, list) else [e.value]
            for x in vals:
                if isinstance(x, str):
                    for p in x.replace("&", " ").replace(",", " ").split():
                        if p.lower() in C.NULL_CONSEQUENCES:
                            return True
    return False


_GENE_FIELDS = ("dbnsfp.genename", "snpeff.ann.genename", "dbsnp.gene.symbol")


def _is_missense(evidence) -> bool:
    for e in evidence:
        if e.field in CONSEQUENCE_FIELDS:
            vals = e.value if isinstance(e.value, list) else [e.value]
            for x in vals:
                if isinstance(x, str) and "missense_variant" in x:
                    return True
    return False


def _gene_from_evidence(evidence, hint: Optional[str]) -> Optional[str]:
    if hint:
        return hint
    by = {}
    for e in evidence:
        by.setdefault(e.field, e)
    for f in _GENE_FIELDS:  # dbNSFP is missense-only; snpEff/dbSNP cover LOF variants too
        e = by.get(f)
        if e is not None:
            v = e.value[0] if isinstance(e.value, list) and e.value else e.value
            if v:
                return str(v)
    return None


def classify(variant_id: str, gene_hint: Optional[str] = None, use_llm: bool = True,
             hub: bool = False, cfg: Config = CONFIG) -> CaseResult:
    assert_verified()
    case_id = _safe(variant_id)
    scribe = Scribe(cfg.log_dir / f"{case_id}.jsonl", case_id)
    scribe.log("case_open", {"variant": variant_id, "use_llm": use_llm, "tier": "hub" if hub else "edge"})

    # ---- Deterministic ingest gate (S4-L5c): impossible variants are REFUSEd
    # semantically and explicitly BEFORE any evidence retrieval happens.
    # Checks: HGVS syntax, GRCh38 contig membership, 1-based position bounds,
    # and REF-allele match against a local GRCh38 FASTA when one is available.
    # See balm/ingest_validator.py for scope and documented limits. ----
    ingest = validate_variant(variant_id, cfg)
    scribe.log("ingest_validation", ingest.summary())
    if not ingest.ok:
        verdict = ArbiterVerdict(
            decision=ArbiterDecision.REFUSE, competence_ok=False,
            reasons=[f"Ingest validation REFUSE (before evidence retrieval): {ingest.reason}"])
        result = CaseResult(variant=Variant(query_id=variant_id, gene=gene_hint,
                                           note="refused at ingest validation"),
                            arbiter=verdict, spine=SpineReport(ok=True), emitted=False)
        scribe.log("case_result", result.model_dump())
        return result

    retr = EvidenceRetriever(scribe, cfg)
    evidence = retr.fetch(variant_id)
    truth = retr.clinvar_truth(variant_id)  # ground truth for eval; NOT passed to the classifier
    variant = Variant(query_id=variant_id, gene=gene_hint)

    if not evidence:
        verdict = arbitrate(ModeratorVerdict(), [], [], [], SpineReport(ok=True), evidence)
        result = CaseResult(variant=variant, evidence=[], moderator=ModeratorVerdict(),
                            arbiter=verdict, spine=SpineReport(ok=True), clinvar_truth=truth, emitted=False)
        scribe.log("case_result", result.model_dump())
        return result

    variant.gene = _gene_from_evidence(evidence, gene_hint)
    # Gene constraint grounds PVS1 (null variants) and, at Hub, PP2 (missense).
    needs_constraint = _has_null_consequence(evidence) or hub
    gene_ev = GeneConstraintRetriever(scribe, cfg).fetch(variant.gene) if needs_constraint else []
    if hub and _is_missense(evidence):  # regional missense constraint for PM1; ClinVar same-aa for PS1
        gene_ev = gene_ev + RegionalConstraintRetriever(scribe, cfg).fetch(variant.gene)
        _hgvsp = next((e.value for e in evidence if e.field == "snpeff.ann.hgvs_p"), None)
        _self_id = next((e.value for e in evidence if e.field == "_id"), None)
        gene_ev = gene_ev + ResidueRetriever(scribe, cfg).fetch(variant.gene, _hgvsp, _self_id)
    if hub and gene_maxaf(variant.gene):  # gnomAD faf95 for gene-calibrated BS1
        vid = next((e.value for e in evidence if e.field == "_id"), None)
        gene_ev = gene_ev + FilteringAFRetriever(scribe, cfg).fetch(vid)

    ba1_exempt = is_ba1_exception([variant.query_id, variant.gene])
    grounded_calls, flags = grounded_criteria(evidence, gene_ev, ba1_exempt=ba1_exempt, hub=hub, gene=variant.gene)

    # Hub: full PVS1 (AutoPVS1) supersedes the simplified PVS1 when it has a verdict.
    extra_atoms: list = []
    if hub:
        from .pvs1_full import pvs1_full_call
        ap_call, ap_atoms, ap_flags = pvs1_full_call(evidence)
        if ap_call is not None:
            grounded_calls = [c for c in grounded_calls if c.code.split("_")[0] != "PVS1"]
            grounded_calls.append(ap_call)
            extra_atoms = ap_atoms
            flags += ap_flags
            scribe.log("pvs1_full", {"applied": True, "strength": ap_call.strength.value})
        elif ap_flags:
            scribe.log("pvs1_full", {"applied": False, "reason": ap_flags[0]})

    pool = evidence + gene_ev + extra_atoms
    countable, sreport = spine_mod.screen(grounded_calls, pool)
    mod = moderate(countable)

    advocate: list = []
    skeptic: list = []
    if use_llm:
        try:
            client = LLMClient(scribe, cfg)
            advocate = deliberation.run_cell(client, "advocate", Direction.PATHOGENIC, cfg.advocate_model, variant, pool)
            skeptic = deliberation.run_cell(client, "skeptic", Direction.BENIGN, cfg.skeptic_model, variant, pool)
        except Exception as e:  # noqa: BLE001 — deliberation is advisory; degrade, don't fail the case
            scribe.log("deliberation_error", {"error": str(e)})
            sreport.notes.append(f"Deliberation unavailable ({e}) — reduced adversarial coverage.")

    llm_calls = advocate + skeptic
    # Screen LLM calls: llm_countable = the subset that cites real, spine-verifying
    # evidence. Only THOSE can constitute a disagreement; bare suspicions cannot veto.
    llm_countable, llm_report = spine_mod.screen(llm_calls, pool)
    if llm_report.orphan_citations:
        sreport.notes.append(
            f"Contained {len(llm_report.orphan_citations)} fabricated LLM citation(s) — detected by spine, not counted.")
    sreport.notes.extend(llm_report.notes)

    disagreements = detect_disagreements(countable, llm_countable)
    verdict = arbitrate(mod, countable, flags, disagreements, sreport, evidence, llm_calls=llm_calls)

    result = CaseResult(
        variant=variant, evidence=pool, advocate_calls=advocate, skeptic_calls=skeptic,
        moderator=mod, arbiter=verdict, spine=sreport, clinvar_truth=truth,
        emitted=(verdict.decision == ArbiterDecision.RESOLVE),
    )
    scribe.log("case_result", result.model_dump())
    return result
