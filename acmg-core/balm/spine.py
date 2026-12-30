"""The verification spine. The architectural guarantee that nothing is asserted
that cannot be shown:

  1. Every cited evidence id must resolve to a real Evidence object (else: orphan
     citation — a fabrication — dropped).
  2. A call may be COUNTED toward the classification only if its criterion is one
     this node can ground in retrieved evidence (GROUNDED_CODES) AND the cited
     evidence, recomputed, actually supports the claimed direction+strength.
  3. Everything else (criteria needing functional/segregation/phenotype data the
     node doesn't have) is SURFACED for the Arbiter but NEVER counted — so an LLM
     cannot inflate a score by asserting PS3/PM1/etc. it cannot back.
"""
from __future__ import annotations

import re
from typing import Optional

from . import clinical_constants as C
from .criteria import GROUNDED_CODES
from .grounded import CONSEQUENCE_FIELDS
from .types import CriterionCall, Direction, Evidence, SpineReport, Strength


def _as_float(v) -> Optional[float]:
    try:
        if isinstance(v, list):
            nums = [x for x in (_as_float(i) for i in v) if x is not None]
            return max(nums) if nums else None
        return float(v)
    except (TypeError, ValueError):
        return None


def _base(code: str) -> str:
    return code.split("_")[0]


def verify_grounded(call: CriterionCall, cited: list[Evidence]) -> tuple[bool, str]:
    """Recompute whether the cited evidence supports the claimed grounded criterion."""
    code = _base(call.code)
    if code == "BA1":
        v = max((x for x in (_as_float(e.value) for e in cited) if x is not None), default=None)
        return (v is not None and v > C.BA1_AF), f"BA1 requires AF>{C.BA1_AF}; cited max={v}"
    if code == "BS1":
        v = max((x for x in (_as_float(e.value) for e in cited) if x is not None), default=None)
        return (v is not None and C.BS1_AF < v <= C.BA1_AF), f"BS1 requires {C.BS1_AF}<AF<={C.BA1_AF}; cited={v}"
    if code == "PM2":
        v = min((x for x in (_as_float(e.value) for e in cited) if x is not None), default=None)
        return (v is not None and v < C.PM2_AF), f"PM2 requires AF<{C.PM2_AF}; cited min={v}"
    if code == "PVS1":
        # Path A — AutoPVS1-grounded: cited atoms carry the full-tree determination.
        # RE-DERIVE the strength and require it to equal the call's strength (closes the
        # hole where any PVS1 strength previously passed an over-loose check).
        ap_crit = ap_str = ap_raw = ap_lvl = None
        for e in cited:
            if e.field == "autopvs1.criterion":
                ap_crit = str(e.value)
            elif e.field == "autopvs1.strength":
                ap_str = str(e.value)
            elif e.field == "autopvs1.strength_raw":
                ap_raw = str(e.value)
            elif e.field == "autopvs1.gene_level":
                ap_lvl = str(e.value)
        if ap_crit is not None:
            if ap_crit not in C.AUTOPVS1_PVS1_CODES:
                return False, f"unknown AutoPVS1 criterion {ap_crit}"
            want = C.AUTOPVS1_STRENGTH_TO_BALM.get(ap_str)
            if want is None:
                return False, f"AutoPVS1 strength {ap_str} not applicable"
            if want != call.strength:
                return False, f"PVS1 strength mismatch: atoms={ap_str}->{want.value}, call={call.strength.value}"
            return True, f"PVS1 grounded by AutoPVS1 {ap_crit} {ap_str} (gene level {ap_lvl})"

        # Path B — simplified (legacy): null consequence + LOF-constrained gene, and the
        # call MUST be VeryStrong (the only strength the simplified rule can back).
        terms: set[str] = set()
        constrained = False
        for e in cited:
            if e.field in CONSEQUENCE_FIELDS:
                vals = e.value if isinstance(e.value, list) else [e.value]
                for x in vals:
                    if isinstance(x, str):
                        for p in x.replace("&", " ").replace(",", " ").split():
                            terms.add(p.lower())
            if e.field == "gnomad_constraint.pli":
                pli = _as_float(e.value)
                constrained = constrained or (pli is not None and pli >= C.PVS1_PLI_MIN)
            if e.field == "gnomad_constraint.loeuf":
                lo = _as_float(e.value)
                constrained = constrained or (lo is not None and lo < C.PVS1_LOEUF_MAX)
        ok = bool(terms & C.NULL_CONSEQUENCES) and constrained and call.strength == Strength.VERY_STRONG
        return ok, "PVS1 (simplified) requires null consequence + LOF-constrained gene + VeryStrong"
    if code == "PS1":
        for e in cited:
            if e.field == "clinvar.same_aa_pathogenic" and isinstance(e.value, dict):
                sig = str(e.value.get("significance", "")).lower()
                if e.value.get("stars", 0) >= 2 and "pathogenic" in sig and "benign" not in sig and "conflict" not in sig:
                    return True, f"PS1 same-aa pathogenic {e.value.get('variant')} ({e.value.get('stars')}*)"
        return False, "PS1 requires a same-aa pathogenic neighbor atom (>=2 stars)"
    if code == "PM1":
        aapos = None
        region = None
        for e in cited:
            if e.field == "snpeff.ann.hgvs_p":
                vv = e.value[0] if isinstance(e.value, list) and e.value else e.value
                mm = re.search(r"p\.[A-Za-z]+(\d+)", str(vv or ""))
                aapos = int(mm.group(1)) if mm else None
            if e.field == "gnomad_rmc_region" and isinstance(e.value, dict):
                region = e.value
        if aapos is None or region is None:
            return False, "PM1 requires an aapos (hgvs_p) + a constrained-region atom"
        oe, p = region.get("obs_exp"), region.get("p_value")
        ok = (oe is not None and oe <= C.PM1_OBS_EXP_MAX and (p is None or p <= C.PM1_P_MAX)
              and region.get("aa_lo", 10 ** 9) <= aapos <= region.get("aa_hi", -1))
        return ok, f"PM1 residue {aapos} in region obs/exp={oe} (<= {C.PM1_OBS_EXP_MAX})"
    if code == "PP2":
        terms: set[str] = set()
        mis_z = None
        for e in cited:
            if e.field in CONSEQUENCE_FIELDS:
                vals = e.value if isinstance(e.value, list) else [e.value]
                for x in vals:
                    if isinstance(x, str):
                        for p in x.replace("&", " ").replace(",", " ").split():
                            terms.add(p.lower())
            if e.field == "gnomad_constraint.mis_z":
                mis_z = _as_float(e.value)
        ok = ("missense_variant" in terms) and mis_z is not None and mis_z >= C.PP2_MIS_Z_MIN
        return ok, f"PP2 requires missense + mis_z>={C.PP2_MIS_Z_MIN}; cited mis_z={mis_z}"
    if code in ("PP3", "BP4"):
        for e in cited:
            tool = "revel" if e.field == "dbnsfp.revel.score" else ("cadd" if e.field == "cadd.phred" else None)
            if tool is None:
                continue
            v = _as_float(e.value)
            if v is None:
                continue
            res = C.insilico_call(tool, v)
            if res is None:
                continue
            direction, strength = res
            want = "PP3" if direction == Direction.PATHOGENIC else "BP4"
            return (want == code and strength == call.strength), f"{tool} recompute → {want}/{strength.value}"
        return False, "PP3/BP4 cite no calibrated predictor"
    return False, "not a grounded code"


def screen(calls: list[CriterionCall], evidence: list[Evidence]) -> tuple[list[CriterionCall], SpineReport]:
    """Return (countable_calls, report). countable = grounded + cited + verified."""
    id_map = {e.id: e for e in evidence}
    countable: list[CriterionCall] = []
    orphans: list[str] = []
    unsupported: list[str] = []
    notes: list[str] = []

    for call in calls:
        if not call.applies:
            continue
        missing = [i for i in call.evidence_ids if i not in id_map]
        if missing:
            orphans.extend(missing)
            unsupported.append(f"{call.code} ({call.proposed_by}): ORPHAN citation {missing} — dropped as fabrication")
            continue
        if _base(call.code) not in GROUNDED_CODES:
            notes.append(f"{call.code} ({call.proposed_by}): not groundable in retrieved evidence — surfaced, NOT counted")
            continue
        cited = [id_map[i] for i in call.evidence_ids]
        ok, reason = verify_grounded(call, cited)
        if ok:
            countable.append(call)
        else:
            unsupported.append(f"{call.code} ({call.proposed_by}): failed re-verification ({reason}) — dropped")

    report = SpineReport(
        ok=(not orphans and not unsupported),
        orphan_citations=orphans,
        unsupported_calls=unsupported,
        notes=notes,
    )
    return countable, report
