"""VCF -> BALM handoff (the new ingest mode).

This is the clean seam between the NEW secondary-analysis front end (Dorado ->
minimap2 -> Clair3/DeepVariant/ClairS -> normalized VCF) and the EXISTING
interpretation engine (attending.classify -> MyVariant.info /variant/{id}).

The interpretation engine queries MyVariant.info at
    GET /v1/variant/{query_id}?assembly=hg38
and its own `_id` field is the hg38 key  chrN:g.POSref>alt  (VERIFIED:
chr7:g.140753336A>T round-trips to _id == "chr7:g.140753336A>T"). So the ONLY
job here is to turn each normalized VCF record into exactly that string and feed
it to classify() (or emit an eval testset row of shape
{"query_id","gene","note","source"} that the existing harness already consumes).

PRECONDITION: the VCF MUST already be bcftools-normalized on GRCh38:
    bcftools norm -f GRCh38.fa -m -any -c x  (left-align, split multiallelics)
so every record is biallelic and left-aligned. We do NOT normalize here; we only
format. SNV/indel only in Stage 1 (SV/CNV deferred -- BALM cannot interpret them
yet; see plan risk list).

Usage:
    python -m balm.vcf_ingest calls.norm.vcf.gz --emit-testset > cohort.jsonl
    python -m balm.vcf_ingest calls.norm.vcf.gz --classify --hub
"""
from __future__ import annotations

import argparse
import gzip
import json
import sys
from dataclasses import dataclass
from typing import Iterator, Optional

# MyVariant hg38 keys are 1..22, X, Y, MT with a "chr" prefix and no "chr" on MT->"MT".
_CHROM_MAP = {**{str(i): str(i) for i in range(1, 23)}, "X": "X", "Y": "Y",
              "M": "MT", "MT": "MT"}


def _norm_chrom(chrom: str) -> Optional[str]:
    c = chrom[3:] if chrom.lower().startswith("chr") else chrom
    return _CHROM_MAP.get(c.upper() if c.upper() in ("X", "Y", "M", "MT") else c)


def to_myvariant_id(chrom: str, pos: int, ref: str, alt: str) -> Optional[str]:
    """Build the MyVariant.info hg38 HGVS key chrN:g.POSref>alt that BALM ingests.

    Substitution (incl. MNV): chrN:g.POSREF>ALT
    Deletion  (ref longer):   chrN:g.START_ENDdel
    Insertion (alt longer):   chrN:g.POS_POS+1insSEQ
    Returns None for records that cannot be keyed (e.g. symbolic <DEL>/<DUP> SVs,
    which are DEFERRED -- BALM has no SV interpretation path today).
    """
    c = _norm_chrom(chrom)
    if c is None:
        return None
    ref, alt = ref.upper(), alt.upper()
    if alt.startswith("<") or "[" in alt or "]" in alt:
        return None  # symbolic SV / breakend -> deferred
    if not ref or not alt or any(b not in "ACGTN" for b in ref + alt):
        return None
    # Pure substitution / MNV (equal length).
    if len(ref) == len(alt):
        return f"chr{c}:g.{pos}{ref}>{alt}"
    # Left-anchored indels (assumes bcftools-normalized: shared leading base).
    if len(ref) > len(alt) and ref.startswith(alt):
        # Deletion of ref[len(alt):], starting one base after the anchor.
        del_start = pos + len(alt)
        del_end = pos + len(ref) - 1
        if del_start == del_end:
            return f"chr{c}:g.{del_start}del"
        return f"chr{c}:g.{del_start}_{del_end}del"
    if len(alt) > len(ref) and alt.startswith(ref):
        ins_seq = alt[len(ref):]
        anchor = pos + len(ref) - 1
        return f"chr{c}:g.{anchor}_{anchor + 1}ins{ins_seq}"
    # Complex / non-left-anchored -> let MyVariant's own HGVS fail loudly upstream.
    return f"chr{c}:g.{pos}{ref}>{alt}"


@dataclass
class VcfRecord:
    chrom: str
    pos: int
    ref: str
    alt: str
    filt: str
    gene: Optional[str]
    query_id: Optional[str]


def _open(path: str):
    return gzip.open(path, "rt") if path.endswith(".gz") else open(path, "r")


def _gene_from_info(info: str) -> Optional[str]:
    # Best-effort: ANN (snpEff/VEP) "...|GENE|..." or a GENE=... key. Optional --
    # BALM re-derives the gene from MyVariant evidence anyway (gene is a hint only).
    for kv in info.split(";"):
        if kv.startswith("ANN="):
            fields = kv[4:].split(",")[0].split("|")
            if len(fields) > 3 and fields[3]:
                return fields[3]
        if kv.startswith("GENE="):
            return kv[5:]
    return None


def parse_vcf(path: str, pass_only: bool = True) -> Iterator[VcfRecord]:
    """Yield biallelic SNV/indel records from a NORMALIZED VCF. Multiallelic rows
    (comma in ALT) are skipped with a warning -- run `bcftools norm -m -any` first."""
    with _open(path) as fh:
        for line in fh:
            if line.startswith("#"):
                continue
            f = line.rstrip("\n").split("\t")
            if len(f) < 8:
                continue
            chrom, pos, _id, ref, alt, _qual, filt, info = f[:8]
            if pass_only and filt not in (".", "PASS"):
                continue
            if "," in alt:
                sys.stderr.write(f"[skip multiallelic, normalize first] {chrom}:{pos} {ref}>{alt}\n")
                continue
            qid = to_myvariant_id(chrom, int(pos), ref, alt)
            yield VcfRecord(chrom, int(pos), ref, alt, filt,
                            _gene_from_info(info), qid)


def emit_testset(path: str, source: str = "vcf-ingest", pass_only: bool = True) -> int:
    """Stream JSONL rows of the exact shape the existing eval harness consumes:
    {"query_id","gene","note","source"}. Deferred (un-keyable) records are dropped
    with a stderr note so SV/CNV silence is auditable, not invisible."""
    n_ok = n_def = 0
    for r in parse_vcf(path, pass_only=pass_only):
        if r.query_id is None:
            n_def += 1
            sys.stderr.write(f"[deferred: not BALM-interpretable] {r.chrom}:{r.pos} {r.ref}>{r.alt}\n")
            continue
        print(json.dumps({"query_id": r.query_id, "gene": r.gene,
                          "note": f"from {source}; FILTER={r.filt}", "source": source}))
        n_ok += 1
    sys.stderr.write(f"[vcf-ingest] emitted={n_ok} deferred={n_def}\n")
    return n_ok


def classify_vcf(path: str, use_llm: bool = True, hub: bool = False,
                 pass_only: bool = True) -> None:
    """Run each keyable record straight through the existing engine."""
    from .attending import classify  # lazy: keep ingest importable without the engine
    for r in parse_vcf(path, pass_only=pass_only):
        if r.query_id is None:
            sys.stderr.write(f"[deferred] {r.chrom}:{r.pos} {r.ref}>{r.alt}\n")
            continue
        res = classify(r.query_id, gene_hint=r.gene, use_llm=use_llm, hub=hub)
        cls = res.moderator.classification.value if res.moderator else "n/a"
        print(json.dumps({"query_id": r.query_id, "gene": res.variant.gene,
                          "classification": cls,
                          "arbiter": res.arbiter.decision.value if res.arbiter else None,
                          "emitted": res.emitted}))


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="balm.vcf_ingest")
    p.add_argument("vcf", help="bcftools-normalized GRCh38 VCF (.vcf or .vcf.gz)")
    p.add_argument("--emit-testset", action="store_true", help="emit JSONL testset rows")
    p.add_argument("--classify", action="store_true", help="classify each record now")
    p.add_argument("--hub", action="store_true")
    p.add_argument("--no-llm", action="store_true")
    p.add_argument("--all-filters", action="store_true", help="include non-PASS records")
    p.add_argument("--source", default="vcf-ingest")
    a = p.parse_args(argv)
    pass_only = not a.all_filters
    if a.classify:
        classify_vcf(a.vcf, use_llm=not a.no_llm, hub=a.hub, pass_only=pass_only)
    else:  # default to testset emission
        emit_testset(a.vcf, source=a.source, pass_only=pass_only)
    return 0


if __name__ == "__main__":
    sys.exit(main())
