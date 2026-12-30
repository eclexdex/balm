"""Full PVS1 via AutoPVS1 (Abou-Tayoun 2018 decision tree + the curated LOF-mechanism
gene gate, data/PVS1.level). This is the Hub LOF lever: it fires PVS1 for
tumor-suppressor / recessive genes (BRCA2 pLI~0, MLH1 low) where the simplified
pLI-gated PVS1 wrongly stays silent.

Every fact AutoPVS1 returns is turned into a content-addressed Evidence atom so the
verification spine re-derives the strength (no ungrounded assertion). The atom source
pins the AutoPVS1 git rev + PVS1.level hash, so an upgrade invalidates stale cached
PVS1 calls (orphan-drop = silent-staleness protection).

LICENSE NOTE: AutoPVS1 is GPLv3. Here it is imported IN-PROCESS for speed (research /
the-runtime-host use). For DISTRIBUTION, swap run_oracle() to an arm's-length subprocess so BALM's
tree stays non-GPL (the call sites below are structured to make that swap local).

SCOPE: only nonsense/frameshift are handled here (genome-FASTA-free). splice/init-loss/
CNV return None -> the caller falls back to the existing simplified PVS1.
"""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
import time
from typing import Optional

from . import clinical_constants as C
from .types import CriterionCall, Direction, Evidence, Strength

# Parent dir that contains the `autopvs1` package directory.
AUTOPVS1_ROOT = os.environ.get("BALM_AUTOPVS1_ROOT", "~")
LOF_FOR_AUTOPVS1 = {"frameshift", "nonsense", "splice-5", "splice-3", "init-loss"}
# These branches read genome sequence -> require a real SNV ref/alt (else fall back).
NEEDS_SEQ = {"splice-5", "splice-3", "init-loss"}

_AP: Optional[dict] = None


def _version(pkg_dir: str) -> str:
    try:
        rev = subprocess.run(["git", "-C", pkg_dir, "rev-parse", "--short", "HEAD"],
                             capture_output=True, text=True, timeout=10).stdout.strip() or "norev"
    except Exception:
        rev = "norev"
    try:
        lvl = hashlib.sha256(open(os.path.join(pkg_dir, "data", "PVS1.level"), "rb").read()).hexdigest()[:8]
    except Exception:
        lvl = "nolevel"
    return f"{rev}/{lvl}"


def _load() -> dict:
    """Lazily import AutoPVS1 once. Never raises — returns {ok: False} on any failure."""
    global _AP
    if _AP is not None:
        return _AP
    try:
        if AUTOPVS1_ROOT not in sys.path:
            sys.path.insert(0, AUTOPVS1_ROOT)
        import autopvs1  # noqa: F401  (GPLv3; in-process — see module docstring)
        from autopvs1.read_data import pvs1_levels, transcripts_hg38
        from autopvs1.pvs1 import PVS1
        from autopvs1.utils import VCFRecord, get_transcript, vep_consequence_trans
        _AP = {
            "ok": True, "transcripts": transcripts_hg38, "pvs1_levels": pvs1_levels,
            "get_transcript": get_transcript, "VCFRecord": VCFRecord,
            "vep_consequence_trans": vep_consequence_trans, "PVS1": PVS1,
            "version": _version(os.path.join(AUTOPVS1_ROOT, "autopvs1")),
        }
    except Exception as e:  # noqa: BLE001
        _AP = {"ok": False, "error": repr(e)}
    return _AP


def _parse_vcf(vid) -> tuple[str, int, Optional[str], Optional[str]]:
    """Parse chrom/pos(/ref/alt) from a MyVariant _id. ref/alt only for SNV/MNV ids."""
    s = str(vid or "")
    m = re.match(r"(chr[\w]+):g\.(\d+)([ACGTNacgtn]+)>([ACGTNacgtn]+)", s)
    if m:
        return (m.group(1), int(m.group(2)), m.group(3).upper(), m.group(4).upper())
    m2 = re.match(r"(chr[\w]+):g\.(\d+)", s)
    return (m2.group(1), int(m2.group(2)), None, None) if m2 else ("0", 0, None, None)


def run_oracle(vcf: tuple, effect_raw: str, cHGVS: str, pHGVS: str, transcript_id: str) -> dict:
    """Invoke AutoPVS1's PVS1 directly (no VEP). Returns structured facts or {ok: False}."""
    ap = _load()
    if not ap.get("ok"):
        return {"ok": False, "reason": "autopvs1_unavailable", "detail": ap.get("error")}
    try:
        cons = ap["vep_consequence_trans"](effect_raw)
        if cons not in LOF_FOR_AUTOPVS1:
            return {"ok": False, "reason": f"consequence_unsupported:{cons}"}
        chrom, pos, ref, alt = vcf[0], vcf[1], (vcf[2] if len(vcf) > 2 else None), (vcf[3] if len(vcf) > 3 else None)
        if cons in NEEDS_SEQ and (ref is None or alt is None):
            return {"ok": False, "reason": f"needs_snv_coords_for:{cons}"}
        t = ap["get_transcript"](transcript_id, ap["transcripts"])
        if t is None:
            return {"ok": False, "reason": "transcript_not_found", "detail": transcript_id}
        vr = ap["VCFRecord"](str(chrom), int(pos), ref or "N", alt or "N")
        p = ap["PVS1"](vr, cons, cHGVS, pHGVS, t, "hg38")
        return {
            "ok": True, "gene": t.gene.name, "transcript": t.full_name, "consequence": cons,
            "criterion": str(p.criterion), "strength_raw": p.strength_raw.name,
            "strength": p.strength.name, "gene_level": ap["pvs1_levels"].get(t.gene.name, "NA"),
            "version": ap["version"],
        }
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": "oracle_exception", "detail": repr(e)}


def pvs1_full_call(evidence: list[Evidence]) -> tuple[Optional[CriterionCall], list[Evidence], list[str]]:
    """Return (PVS1 CriterionCall citing autopvs1.* atoms, atoms-to-add-to-pool, flags).
    Returns (None, [], [reason]) when AutoPVS1 has no applicable verdict -> caller falls back."""
    m: dict[str, Evidence] = {}
    for e in evidence:
        m.setdefault(e.field, e)

    def v(f):
        e = m.get(f)
        if e is None:
            return None
        return e.value[0] if isinstance(e.value, list) and e.value else e.value

    effect, tid = v("snpeff.ann.effect"), v("snpeff.ann.feature_id")
    cHGVS, pHGVS, vid = v("snpeff.ann.hgvs_c"), v("snpeff.ann.hgvs_p"), v("_id")
    # pHGVS is absent for splice/init-loss (no protein change) and is not needed there;
    # only nonsense/frameshift use it (and always have it).
    if not (effect and tid and cHGVS):
        return None, [], ["no snpEff annotation for AutoPVS1"]

    res = run_oracle(_parse_vcf(vid), str(effect), str(cHGVS), str(pHGVS or ""), str(tid))
    if not res.get("ok"):
        return None, [], [f"AutoPVS1 not applied: {res.get('reason')}"]
    strength = C.AUTOPVS1_STRENGTH_TO_BALM.get(res["strength"])
    if strength is None:
        return None, [], [f"AutoPVS1 PVS1 not applicable (strength {res['strength']})"]

    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    src = f"autopvs1@{res['version']}"
    facts = [("autopvs1.criterion", res["criterion"]), ("autopvs1.strength", res["strength"]),
             ("autopvs1.strength_raw", res["strength_raw"]), ("autopvs1.gene_level", res["gene_level"]),
             ("autopvs1.consequence", res["consequence"]), ("autopvs1.transcript", res["transcript"])]
    atoms = [Evidence(source=src, field=f, value=val, query=str(vid or tid), retrieved_at=now,
                      url=f"autopvs1://{res['version']}") for f, val in facts]
    flags = []
    if res["strength"] != res["strength_raw"]:
        flags.append(f"PVS1 gene-level downgrade {res['strength_raw']}->{res['strength']} "
                     f"(gene {res['gene']} level {res['gene_level']}).")
    call = CriterionCall(
        code="PVS1", direction=Direction.PATHOGENIC, strength=strength, applies=True,
        evidence_ids=[a.id for a in atoms],
        rationale=(f"AutoPVS1 {res['criterion']} {res['strength']} (gene {res['gene']} "
                   f"level {res['gene_level']}; full Abou-Tayoun tree)."),
        proposed_by="autopvs1-oracle")
    return call, atoms, flags
