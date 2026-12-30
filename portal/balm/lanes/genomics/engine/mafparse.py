"""NCI MAF (Mutation Annotation Format) parser, streaming."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterator

from .reader import WorkBudget, iter_lines

IMPACT_BY_CLASS = {
    "Nonsense_Mutation": "HIGH", "Frame_Shift_Del": "HIGH", "Frame_Shift_Ins": "HIGH",
    "Splice_Site": "HIGH", "Translation_Start_Site": "HIGH", "Nonstop_Mutation": "HIGH",
    "Missense_Mutation": "MODERATE", "In_Frame_Ins": "MODERATE", "In_Frame_Del": "MODERATE",
    "Targeted_Region": "MODERATE",
    "Silent": "LOW", "RNA": "LOW", "3'UTR": "LOW", "5'UTR": "LOW",
    "Intron": "MODIFIER", "IGR": "MODIFIER", "Splice_Region": "LOW",
}


@dataclass
class MafVariant:
    gene: str
    chrom: str
    pos: int
    end: int
    ref: str
    alt: str
    variant_class: str
    variant_type: str  # SNP|DNP|TNP|ONP|INS|DEL
    rsid: str
    t_ref: int | None
    t_alt: int | None
    vaf: float | None
    hgvs_c: str | None = None
    hgvs_p: str | None = None
    impact: str | None = None
    zygosity: str = "unknown"
    phased: bool = False
    genotype: str = ""
    extra: dict = field(default_factory=dict)


def _split_cols(header: str) -> list[str]:
    return header.lstrip("#").strip().split("\t")


def parse_maf(source, *, budget=None) -> Iterator[MafVariant]:
    budget = budget or WorkBudget()
    cols: list[str] | None = None
    for line in iter_lines(source, budget=budget):
        if not line.strip():
            continue
        if line.startswith("#"):
            continue
        if cols is None:
            if line.startswith("Hugo_Symbol"):
                cols = _split_cols(line)
            continue
        f = line.split("\t")
        if len(f) < 2:
            continue
        row = {c: f[i] if i < len(f) else "" for i, c in enumerate(cols)}
        pos_str = (row.get("Start_Position") or "").strip()
        if not pos_str.isdigit() or int(pos_str) <= 0:
            continue
        pos = int(pos_str)
        ref = (row.get("Reference_Allele") or "-").upper()
        alt1 = (row.get("Tumor_Seq_Allele1") or ref).upper()
        alt2 = (row.get("Tumor_Seq_Allele2") or ref).upper()
        alts = {a for a in (alt1, alt2) if a and a != "-"} - {ref}
        alt = sorted(alts)[0] if alts else ref
        vaf = None
        tr, ta = row.get("t_ref_count"), row.get("t_alt_count")
        try:
            if tr not in (None, "", ".") and ta not in (None, "", "."):
                tr_i, ta_i = int(tr), int(ta)
                if tr_i + ta_i > 0:
                    vaf = ta_i / (tr_i + ta_i)
        except ValueError:
            pass
        vc = row.get("Variant_Classification", "")
        vt = row.get("Variant_Type", "SNP")
        budget.record()
        yield MafVariant(
            gene=row.get("Hugo_Symbol", ""),
            chrom=(row.get("Chromosome") or "").replace("chr", ""),
            pos=pos,
            end=int(row["End_Position"]) if row.get("End_Position", "").isdigit() else pos,
            ref=ref,
            alt=alt,
            variant_class=vc,
            variant_type=vt,
            impact=IMPACT_BY_CLASS.get(vc),
            rsid=(row.get("dbSNP_RS") or "") if row.get("dbSNP_RS") not in (None, "NA", "", ".") else "",
            t_ref=int(tr) if tr not in (None, "", ".") and tr.isdigit() else None,
            t_alt=int(ta) if ta not in (None, "", ".") and ta.isdigit() else None,
            vaf=vaf,
            hgvs_c=row.get("HGVSc") or None,
            hgvs_p=(row.get("HGVSp_Short") or row.get("HGVSp")) or None,
            extra={k: row[k] for k in ("NCBI_Build", "Tumor_Sample_Barcode",
                                       "Transcript_ID", "SWISSPROT") if row.get(k)},
        )
