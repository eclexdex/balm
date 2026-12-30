"""Variant annotation: ClinVar-style significance from the local reference DB,
gene resolution (HGNC aliases, PGx marker genes) and RX7 HGVS sanity checks."""
from __future__ import annotations

import re

from . import pgx
from .hgvs import check_variant as hgvs_check_variant

RS_RE = re.compile(r"^rs\d+$", re.I)
PROT_PREFIX = re.compile(r"^[A-Z]{2}_\d+(\.\d+):")  # ClinVar NP_ accession prefix

# Only immutable public reference data is normalized once, never patient input.
# Preserve marker iteration order when rsID and coordinate hits disagree.
_PGX_MARKERS = tuple(
    (gene, rsid, rsid.lower(), gdef["chrom"], marker.get("pos"), marker)
    for gene, gdef in pgx.GENES.items() for rsid, marker in gdef["markers"].items()
)


def _pgx_marker_lookup(rsid: str, chrom: str, pos: int) -> dict | None:
    """Map a marker rsID to its PGx gene (the pgx table is itself a reference)."""
    normalized = rsid.lower()
    for gene, rsid_m, lower, chromosome, position, mk in _PGX_MARKERS:
        if (normalized and lower == normalized) or (
                position and pos == position and chrom == chromosome):
            return {"gene": gene, "marker": rsid_m, "ref": mk["ref"],
                    "alt": mk["alt"], "note": mk.get("note", "")}
    return None


def resolve_zygosity(genotype: str, ref: str | None, alt: str | None) -> str:
    """Consumer letters -> ref/alt zygosity when ref+alt are known."""
    gt = (genotype or "").upper()
    if not gt or len(gt) < 2 or gt in ("--", ".."):
        return "no_call"
    if not ref or not alt:
        if gt[0] == gt[1]:
            return "hom"
        return "het"
    a, b = gt[0], gt[1]
    states = []
    for x in (a, b):
        if x == ref.upper():
            states.append(0)
        elif x == alt.upper():
            states.append(1)
        else:
            return "unknown"
    s = states[0] + states[1]
    return {0: "hom_ref", 1: "het", 2: "hom_alt"}[s]


def annotate(refdb, *, chrom: str, pos: int, ref: str, alt: str, rsid: str = "",
             gene: str | None = None, hgvs_c: str | None = None,
             hgvs_p: str | None = None) -> dict:
    """Merge ClinVar-style annotation, gene resolution and HGVS checks.

    Never raises on a missing reference: returns availability flags instead.
    """
    out: dict = {
        "gene": gene, "significance": None, "review": None,
        "source": None, "hgvs_checks": None, "reference_available": refdb.available,
    }
    cv = refdb.clinvar_by_variant(chrom, pos, ref, alt)
    if cv is None and RS_RE.match(rsid or ""):
        hits = refdb.clinvar_by_rsid(rsid)
        if hits:
            cv = next((h for h in hits if h["ref"] == ref and h["alt"] == alt), hits[0])
    if cv:
        out["significance"] = cv["significance"]
        out["review"] = cv["review"]
        out["source"] = "local ClinVar subset"
        gene = gene or cv["gene"]
        out["gene"] = gene
        out["clinvar_hgvs_c"] = cv.get("hgvs_c")
        out["clinvar_hgvs_p"] = cv.get("hgvs_p")
        hgvs_c = hgvs_c or cv.get("hgvs_c")
        hgvs_p = hgvs_p or cv.get("hgvs_p")
    pm = _pgx_marker_lookup(rsid or "", chrom, pos)
    if pm:
        gene = gene or pm["gene"]
        out["gene"] = gene
        out["pgx_marker"] = {"gene": pm["gene"], "rsid": pm["marker"],
                             "ref": pm["ref"], "alt": pm["alt"], "note": pm["note"]}
    if gene and refdb.available and (hgvs_c or hgvs_p):
        g = refdb.gene(gene)
        transcript = None
        if g and g.get("mane_select"):
            transcript = g["mane_select"]
        # ClinVar-style protein strings carry an NP_ accession prefix
        if hgvs_p:
            hgvs_p = PROT_PREFIX.sub("", hgvs_p)
        res = hgvs_check_variant(gene if (g or not transcript) else None,
                                 hgvs_c, hgvs_p, transcript, refdb)
        out["hgvs_checks"] = res
    return out
