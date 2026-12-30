"""Consumer raw-genotype formats: 23andMe and AncestryDNA (synthetic data only).

Neither format carries reference alleles, so zygosity is first stated relative
to the reported genotype letters; when the local reference DB knows the marker
(rsID -> ref/alt) a proper ref/alt zygosity is resolved during annotation.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterator

from .reader import WorkBudget, iter_lines

T23_HEADER = re.compile(r"#23andMe", re.I)
ANC_HEADER = re.compile(r"#AncestryDNA", re.I)
RSID = re.compile(r"^rs\d+$", re.I)
GENOTYPES = {
    "A", "C", "G", "T", "AC", "AG", "AT", "CA", "CC", "CG", "CT", "GA", "GC", "GG",
    "GT", "TA", "TC", "TG", "TT", "AA", "DD", "DI", "II", "--",
}


@dataclass
class ConsumerCall:
    rsid: str
    chrom: str
    pos: int
    genotype: str       # two letters, or per-file codes (I/D indels, - no call)
    zygosity: str       # het|hom|no_call|unknown (letters-relative)


def letters_zygosity(gt: str) -> str:
    gt = gt.upper()
    if gt in ("--", "", "."):
        return "no_call"
    if len(gt) == 1:
        return "unknown"
    a, b = gt[0], gt[1]
    if a == "-":
        return "no_call"
    if a == b:
        return "hom"
    return "het"


def _norm_chrom(c: str) -> str:
    c = c.strip()
    if c.lower().startswith("chr"):
        c = c[3:]
    return {"X": "X", "Y": "Y", "MT": "MT", "M": "MT"}.get(c.upper(), c)


def parse_23andme(source, *, budget=None) -> Iterator[ConsumerCall]:
    """rsid\\tchromosome\\tposition\\tgenotype, header lines start with #."""
    saw_banner = False
    budget = budget or WorkBudget()
    for ln, line in enumerate(iter_lines(source, budget=budget)):
        if line.startswith("#"):
            if T23_HEADER.search(line):
                saw_banner = True
            continue
        if not line.strip():
            continue
        f = line.split("\t")
        if len(f) < 4:
            continue
        rsid, chrom, pos, gt = f[0].strip(), f[1], f[2], f[3].strip().upper()
        if not RSID.match(rsid) or not pos.strip().isdigit():
            continue
        if gt not in GENOTYPES and len(gt) <= 3:
            pass  # rare codes (e.g. longer indel strings) kept as-is
        else:
            if gt not in GENOTYPES:
                continue
        budget.record()
        yield ConsumerCall(rsid=rsid, chrom=_norm_chrom(chrom), pos=int(pos),
                           genotype=gt, zygosity=letters_zygosity(gt))
    if not saw_banner:
        # 23andMe-shaped file without banner: accepted, flagged by caller via meta
        pass


def parse_ancestry(source, *, budget=None) -> Iterator[ConsumerCall]:
    """rsid\\tchromosome\\tposition\\tallele1\\tallele2."""
    budget = budget or WorkBudget()
    for line in iter_lines(source, budget=budget):
        if line.startswith("#") or not line.strip():
            continue
        f = line.split("\t")
        if len(f) < 5:
            continue
        rsid, chrom, pos, a1, a2 = (x.strip() for x in f[:5])
        if not RSID.match(rsid) or not pos.isdigit():
            continue
        gt = (a1 + a2).upper()
        if gt not in GENOTYPES:
            continue
        budget.record()
        yield ConsumerCall(rsid=rsid, chrom=_norm_chrom(chrom), pos=int(pos),
                           genotype=gt, zygosity=letters_zygosity(gt))


def consumer_meta(source, *, budget=None) -> dict:
    """Best-effort vendor + build detection from the first header lines."""
    from .reader import head

    lines = head(source, n=25, budget=budget)
    text = "\n".join(lines)
    low = text.lower()
    meta: dict = {"vendor": None, "build": None}
    if "23andme" in low:
        meta["vendor"] = "23andMe"
        m = re.search(r"build\s+(\d+)", low)
        if m:
            meta["build"] = f"b{m.group(1)}"
    elif "ancestrydna" in low:
        meta["vendor"] = "AncestryDNA"
        m = re.search(r"build\s+(\d+)", low)
        if m:
            meta["build"] = f"b{m.group(1)}"
    return meta
