"""The seam between the DNA-processing (secondary-analysis) engine and BALM's
variant-INTERPRETATION engine.

The DNA pipeline (Dorado -> minimap2 -> Clair3 / wf-human-variation) emits a VCF of
called variants on GRCh38. This module turns each VCF record into BALM's MyVariant-style
id (chrN:g.POSref>alt / del / ins) and runs it through classify(), producing a clinical
triage view: which variants are flagged pathogenic, which benign, which need a human.

Pre-normalize for clinical use (left-align + split multiallelic against the SAME hg38
fasta the aligner used):  bcftools norm -f hg38.fa -m- in.vcf > norm.vcf
SNVs are exact; indels are converted best-effort (assumes normalized input). Structural /
CNV / repeat records are DEFERRED (BALM does SNV/indel ACMG today)."""
from __future__ import annotations

from typing import Iterator, Optional

from .attending import classify
from .config import CONFIG, Config


def vcf_to_hgvs_g(chrom: str, pos, ref: str, alt: str) -> Optional[str]:
    """VCF (CHROM,POS,REF,ALT) -> hg38 g. HGVS id BALM/MyVariant resolves. None if not SNV/indel."""
    c = str(chrom)
    c = c if c.startswith("chr") else "chr" + c
    try:
        pos = int(pos)
    except (TypeError, ValueError):
        return None
    ref, alt = str(ref).upper(), str(alt).upper()
    if not ref or not alt or alt in (".", "*") or ref == alt or set(ref + alt) - set("ACGTN"):
        return None
    if len(ref) == 1 and len(alt) == 1:                      # SNV
        return f"{c}:g.{pos}{ref}>{alt}"
    # strip shared prefix then shared suffix (VCF anchor handling)
    i = 0
    while i < len(ref) and i < len(alt) and ref[i] == alt[i]:
        i += 1
    r, a = ref[i:], alt[i:]
    j = 0
    while j < len(r) and j < len(a) and r[-1 - j] == a[-1 - j]:
        j += 1
    if j:
        r, a = r[:len(r) - j], a[:len(a) - j]
    start = pos + i
    if r and not a:                                          # deletion
        end = start + len(r) - 1
        return f"{c}:g.{start}del" if len(r) == 1 else f"{c}:g.{start}_{end}del"
    if a and not r:                                          # insertion
        return f"{c}:g.{start - 1}_{start}ins{a}"
    if r and a:                                              # delins
        end = start + len(r) - 1
        loc = f"{start}" if len(r) == 1 else f"{start}_{end}"
        return f"{c}:g.{loc}delins{a}"
    return None


def read_vcf(path: str, pass_only: bool = True) -> Iterator[dict]:
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if not line or line.startswith("#"):
                continue
            f = line.rstrip("\n").split("\t")
            if len(f) < 5:
                continue
            chrom, pos, _id, ref, alt = f[0], f[1], f[2], f[3], f[4]
            flt = f[6] if len(f) > 6 else "."
            if pass_only and flt not in ("PASS", ".", ""):
                continue
            yield {"chrom": chrom, "pos": pos, "ref": ref, "alt": alt, "filter": flt}


_PATH = ("pathogenic", "likely_pathogenic")
_BEN = ("benign", "likely_benign")


def run(vcf_path: str, use_llm: bool = False, hub: bool = True, limit: Optional[int] = None,
        pass_only: bool = True, cfg: Config = CONFIG) -> dict:
    rows, n_records, n_skipped = [], 0, 0
    for rec in read_vcf(vcf_path, pass_only):
        n_records += 1
        for alt in str(rec["alt"]).split(","):
            vid = vcf_to_hgvs_g(rec["chrom"], rec["pos"], rec["ref"], alt)
            if vid is None:
                n_skipped += 1
                continue
            if limit and len(rows) >= limit:
                break
            res = classify(vid, use_llm=use_llm, hub=hub, cfg=cfg)
            cls = res.moderator.classification.value if res.moderator else "n/a"
            rows.append({
                "vcf": f"{rec['chrom']}:{rec['pos']}:{rec['ref']}>{alt}", "variant": vid,
                "gene": res.variant.gene, "decision": res.arbiter.decision.value if res.arbiter else "none",
                "resolved": res.emitted, "class": cls,
                "criteria": sorted({c.code for c in (res.moderator.applied if res.moderator else [])}),
            })
        if limit and len(rows) >= limit:
            break

    flagged = [r for r in rows if r["resolved"] and r["class"] in _PATH]
    benign = [r for r in rows if r["resolved"] and r["class"] in _BEN]
    escalate = [r for r in rows if r["decision"] == "escalate"]
    return {
        "vcf": vcf_path, "records_read": n_records, "alleles_classified": len(rows),
        "non_snv_indel_skipped": n_skipped,
        "flagged_pathogenic": len(flagged), "flagged_cases": [(r["variant"], r["gene"], r["class"]) for r in flagged],
        "resolved_benign": len(benign),
        "escalated_for_human_review": len(escalate),
        "rows": rows,
    }


def format_report(rep: dict) -> str:
    L = ["=" * 64, "BALM — DNA pipeline VCF -> interpretation (the seam)", "=" * 64,
         f"VCF:                 {rep['vcf']}",
         f"records read:        {rep['records_read']}",
         f"alleles classified:  {rep['alleles_classified']}  (SV/CNV/other skipped: {rep['non_snv_indel_skipped']})",
         "",
         f">>> FLAGGED PATHOGENIC (for the clinician): {rep['flagged_pathogenic']}"]
    for v, g, c in rep["flagged_cases"]:
        L.append(f"      {g or '?':<10} {v:<28} {c}")
    L.append(f"    resolved benign:            {rep['resolved_benign']}")
    L.append(f"    escalated for human review: {rep['escalated_for_human_review']}")
    L.append("-" * 64)
    L.append("Pre-normalize clinically: bcftools norm -f hg38.fa -m- ; SV/CNV deferred (SNV/indel ACMG today).")
    return "\n".join(L)
