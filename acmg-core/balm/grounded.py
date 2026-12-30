"""Deterministic grounded-criteria engine. Computes the ACMG criteria that are
fully derivable from retrieved data (BA1, BS1, PM2_Supporting, PVS1-simplified,
PP3/BP4) DIRECTLY from Evidence atoms — no LLM. Every emitted CriterionCall cites
the exact Evidence id(s) it rests on, so the spine can re-verify and nothing can be
asserted that isn't shown.

Returns (calls, flags). `flags` are review caveats for the Arbiter (e.g. the
approximate BS1 default, the simplified PVS1)."""
from __future__ import annotations

import re
from typing import Optional

from . import clinical_constants as C
from . import maxaf
from .types import CriterionCall, Direction, Evidence, Strength

POPMAX_FIELDS = [
    "gnomad_genome.af.popmax_computed", "gnomad_exome.af.popmax_computed",
    "gnomad_genome.af.af_grpmax", "gnomad_genome.af.af_popmax",
    "gnomad_exome.af.af_grpmax", "gnomad_exome.af.af_popmax",
]
GLOBAL_FIELDS = ["gnomad_genome.af.af", "gnomad_exome.af.af"]
AN_FIELDS = ["gnomad_genome.an.an", "gnomad_exome.an.an"]
CONSEQUENCE_FIELDS = ["snpeff.ann.effect", "cadd.consequence"]


def _as_float(v) -> Optional[float]:
    try:
        if isinstance(v, list):
            nums = [x for x in (_as_float(i) for i in v) if x is not None]
            return max(nums) if nums else None
        return float(v)
    except (TypeError, ValueError):
        return None


def _by_field(evidence: list[Evidence]) -> dict[str, Evidence]:
    m: dict[str, Evidence] = {}
    for e in evidence:
        m.setdefault(e.field, e)
    return m


def _max_af(m: dict[str, Evidence], fields: list[str]) -> tuple[Optional[float], Optional[Evidence]]:
    best, best_e = None, None
    for f in fields:
        e = m.get(f)
        if e is None:
            continue
        v = _as_float(e.value)
        if v is None:
            continue
        if best is None or v > best:
            best, best_e = v, e
    return best, best_e


def _consequences(m: dict[str, Evidence]) -> tuple[set[str], list[Evidence]]:
    terms: set[str] = set()
    ev: list[Evidence] = []
    for f in CONSEQUENCE_FIELDS:
        e = m.get(f)
        if e is None:
            continue
        ev.append(e)
        vals = e.value if isinstance(e.value, list) else [e.value]
        for x in vals:
            if isinstance(x, str):
                for part in x.replace("&", " ").replace(",", " ").split():
                    terms.add(part.strip().lower())
    return terms, ev


def _aapos(m: dict[str, Evidence]) -> tuple[Optional[int], Optional[Evidence]]:
    """Protein position from snpEff hgvs_p (e.g. p.Ala1729Val -> 1729), with its atom."""
    e = m.get("snpeff.ann.hgvs_p")
    if e is None:
        return None, None
    v = e.value[0] if isinstance(e.value, list) and e.value else e.value
    mm = re.search(r"p\.[A-Za-z]+(\d+)", str(v or ""))
    return (int(mm.group(1)), e) if mm else (None, None)


def grounded_criteria(
    evidence: list[Evidence], gene_evidence: list[Evidence], ba1_exempt: bool = False,
    hub: bool = False, gene: Optional[str] = None
) -> tuple[list[CriterionCall], list[str]]:
    m = _by_field(evidence)
    gc = _by_field(gene_evidence)
    calls: list[CriterionCall] = []
    flags: list[str] = []

    # --- Allele frequency: BA1 (override) > BS1 > PM2 (mutually exclusive by freq) ---
    popmax, popmax_e = _max_af(m, POPMAX_FIELDS)
    glob, glob_e = _max_af(m, GLOBAL_FIELDS)
    benign_freq = popmax if popmax is not None else glob
    benign_e = popmax_e if popmax_e is not None else glob_e
    benign_af_applied = False

    # Power guard: an underpowered frequency (AN < 2000) must not drive a benign-by-AF call.
    an_val, _an_e = _max_af(m, AN_FIELDS)
    an_ok = an_val is None or an_val >= C.AN_MIN

    if ba1_exempt:
        flags.append("On the ClinGen BA1 exception list — high allele frequency does NOT imply benign "
                     "(recessive / reduced-penetrance / founder; Ghosh 2018). BA1/BS1 suppressed → escalate for review.")
    elif benign_freq is not None and benign_e is not None and benign_freq > C.BA1_AF and an_ok:
        calls.append(CriterionCall(
            code="BA1", direction=Direction.BENIGN, strength=Strength.STANDALONE, applies=True,
            evidence_ids=[benign_e.id],
            rationale=f"{benign_e.field}={benign_freq:.4g} > BA1 threshold {C.BA1_AF} → stand-alone benign.",
            proposed_by="grounded-engine"))
        benign_af_applied = True
    elif benign_freq is not None and benign_e is not None and benign_freq > C.BS1_AF and an_ok:
        # Prefer faf95 (ClinGen-mandated filtering AF) for the calibration decision; cite popmax
        # too (always in-band -> spine-verifiable). Gene in the maxAF table -> CALIBRATED (Arbiter
        # may resolve); else DEFAULT (Arbiter escalates).
        faf_e = gc.get("gnomad.faf95")
        faf = _as_float(faf_e.value) if faf_e is not None else None
        decide = faf if faf is not None else benign_freq
        cal = maxaf.gene_maxaf(gene)
        ids = [benign_e.id] + ([faf_e.id] if faf_e is not None else [])
        if cal is not None and decide >= cal["maxAF"]:
            calls.append(CriterionCall(
                code="BS1", direction=Direction.BENIGN, strength=Strength.STRONG, applies=True,
                evidence_ids=ids,
                rationale=(f"faf/popmax {decide:.4g} >= gene-calibrated maxAF {cal['maxAF']} for "
                           f"{gene} ({cal.get('inheritance')}) — too common for the disease."),
                proposed_by="grounded-engine"))
            flags.append(f"BS1-CALIBRATED ({gene}: maxAF {cal['maxAF']}, {cal.get('inheritance')}; "
                         f"seed table — verify per VCEP / Whiffin).")
        else:
            calls.append(CriterionCall(
                code="BS1", direction=Direction.BENIGN, strength=Strength.STRONG, applies=True,
                evidence_ids=[benign_e.id],
                rationale=(f"{benign_e.field}={benign_freq:.4g} > BS1 default {C.BS1_AF} "
                           f"(APPROXIMATE — not gene-calibrated)."),
                proposed_by="grounded-engine"))
            flags.append("BS1-DEFAULT: non-gene-calibrated threshold — confirm against the disease-specific maximum credible AF.")
        benign_af_applied = True

    if not benign_af_applied and glob is not None and glob_e is not None and glob < C.PM2_AF:
        calls.append(CriterionCall(
            code="PM2_supporting", direction=Direction.PATHOGENIC, strength=Strength.SUPPORTING, applies=True,
            evidence_ids=[glob_e.id],
            rationale=f"{glob_e.field}={glob:.3g} < PM2 rarity {C.PM2_AF} → PM2_Supporting (SVI downgrade).",
            proposed_by="grounded-engine"))

    # --- PVS1 (simplified): null consequence + LOF-constrained gene ---
    cons, cons_ev = _consequences(m)
    is_null = bool(cons & C.NULL_CONSEQUENCES)
    pli = _as_float(gc["gnomad_constraint.pli"].value) if "gnomad_constraint.pli" in gc else None
    loeuf = _as_float(gc["gnomad_constraint.loeuf"].value) if "gnomad_constraint.loeuf" in gc else None
    constrained = (pli is not None and pli >= C.PVS1_PLI_MIN) or (loeuf is not None and loeuf < C.PVS1_LOEUF_MAX)
    pvs1_applied = False
    if is_null and constrained and not benign_af_applied:
        ids = [e.id for e in cons_ev]
        if "gnomad_constraint.pli" in gc:
            ids.append(gc["gnomad_constraint.pli"].id)
        if "gnomad_constraint.loeuf" in gc:
            ids.append(gc["gnomad_constraint.loeuf"].id)
        null_terms = sorted(cons & C.NULL_CONSEQUENCES)
        calls.append(CriterionCall(
            code="PVS1", direction=Direction.PATHOGENIC, strength=Strength.VERY_STRONG, applies=True,
            evidence_ids=ids,
            rationale=(f"null consequence {null_terms} in LOF-constrained gene "
                       f"(pLI={pli}, LOEUF={loeuf}). SIMPLIFIED PVS1."),
            proposed_by="grounded-engine"))
        pvs1_applied = True
        flags.append("PVS1 applied via the SIMPLIFIED rule (consequence + gene constraint), NOT the full Abou Tayoun 2018 decision tree (NMD escape / 3'-truncation / exon-skipping not modeled) — confirm.")

    # --- PP3/BP4: one calibrated tool, REVEL preferred, CADD fallback.
    # Skip if PVS1 fired (PVS1 supersedes) or a benign-AF criterion fired (BA1/BS1). ---
    if not pvs1_applied and not benign_af_applied:
        revel_e = m.get("dbnsfp.revel.score")
        cadd_e = m.get("cadd.phred")
        tool, ev = None, None
        if revel_e is not None and _as_float(revel_e.value) is not None:
            tool, ev = "revel", revel_e
        elif cadd_e is not None and _as_float(cadd_e.value) is not None:
            tool, ev = "cadd", cadd_e
        if tool and ev is not None:
            res = C.insilico_call(tool, _as_float(ev.value))
            if res is not None:
                direction, strength = res
                code = "PP3" if direction == Direction.PATHOGENIC else "BP4"
                calls.append(CriterionCall(
                    code=code, direction=direction, strength=strength, applies=True,
                    evidence_ids=[ev.id],
                    rationale=f"{tool.upper()}={_as_float(ev.value):.4g} → {code} {strength.value} (Pejaver 2022).",
                    proposed_by="grounded-engine"))

    # --- PM1 (HUB): residue in a gnomAD missense-CONSTRAINED region (RMC, Samocha 2017) ---
    pm1_fired = False
    if hub and not benign_af_applied and "missense_variant" in cons:
        aapos, hgvsp_e = _aapos(m)
        if aapos is not None and hgvsp_e is not None:
            for e in gene_evidence:
                if e.field != "gnomad_rmc_region" or not isinstance(e.value, dict):
                    continue
                rg = e.value
                oe, p = rg.get("obs_exp"), rg.get("p_value")
                if (oe is not None and oe <= C.PM1_OBS_EXP_MAX and (p is None or p <= C.PM1_P_MAX)
                        and rg.get("aa_lo", 10 ** 9) <= aapos <= rg.get("aa_hi", -1)):
                    calls.append(CriterionCall(
                        code="PM1", direction=Direction.PATHOGENIC, strength=Strength.MODERATE, applies=True,
                        evidence_ids=[hgvsp_e.id, e.id],
                        rationale=f"residue {aapos} in a missense-constrained region (obs/exp={oe:.2f} <= {C.PM1_OBS_EXP_MAX}).",
                        proposed_by="grounded-engine"))
                    pm1_fired = True
                    break

    # --- PP2 (HUB): missense in a missense-constrained GENE (gnomAD mis_z >= 3.09) ---
    # ClinVar-independent. Suppressed when PM1 fired (correlated gene-constraint -> no double-count).
    if hub and not benign_af_applied and not pm1_fired:
        is_missense = "missense_variant" in cons
        mis_z = _as_float(gc["gnomad_constraint.mis_z"].value) if "gnomad_constraint.mis_z" in gc else None
        bp4_fired = any(c.code == "BP4" for c in calls)
        if is_missense and not bp4_fired and mis_z is not None and mis_z >= C.PP2_MIS_Z_MIN:
            ids = [e.id for e in cons_ev] + [gc["gnomad_constraint.mis_z"].id]
            calls.append(CriterionCall(
                code="PP2", direction=Direction.PATHOGENIC, strength=Strength.SUPPORTING, applies=True,
                evidence_ids=ids,
                rationale=f"missense in a missense-constrained gene (mis_z={mis_z:.2f} >= {C.PP2_MIS_Z_MIN}).",
                proposed_by="grounded-engine"))

    # --- PS1 (HUB): same amino-acid change as an established pathogenic variant (ClinVar) ---
    if hub and not benign_af_applied and "missense_variant" in cons:
        sa = next((e for e in gene_evidence if e.field == "clinvar.same_aa_pathogenic"), None)
        hgvsp_e = m.get("snpeff.ann.hgvs_p")
        if sa is not None and hgvsp_e is not None and isinstance(sa.value, dict):
            calls.append(CriterionCall(
                code="PS1", direction=Direction.PATHOGENIC, strength=Strength.STRONG, applies=True,
                evidence_ids=[sa.id, hgvsp_e.id],
                rationale=(f"same amino-acid change as an established pathogenic ClinVar variant "
                           f"{sa.value.get('variant')} ({sa.value.get('stars')}*)."),
                proposed_by="grounded-engine"))

    return calls, flags
