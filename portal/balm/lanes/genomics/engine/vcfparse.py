"""Streaming VCF 4.1-4.3 parser (multi-sample, phased GT, multi-allelic, .gz).

Yields one record per (ALT allele) with zygosity/VAF resolved against a chosen
sample. Never loads the file into memory (see reader.open_binary). Indel
left-alignment against a reference genome is OUT OF SCOPE per the brief; a flag
notes it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import BinaryIO, Iterator

from .reader import WorkBudget, iter_lines

VCF_VERSION = re.compile(r"##fileformat=VCFv(\d+)\.(\d+)")
SUPPORTED = {(4, 1), (4, 2), (4, 3)}
SYMBOLIC = re.compile(r"^[<\[\]*]")
MISSING_GT = {"./.", ".", ".|.", ""}


def parse_info(s: str) -> dict:
    out: dict = {}
    if s in (".", ""):
        return out
    for kv in s.split(";"):
        if "=" in kv:
            k, v = kv.split("=", 1)
            out[k] = v
        else:
            out[kv] = True
    return out


def chrom_key(c: str) -> str:
    return c[3:] if c.lower().startswith("chr") else c


@dataclass
class Variant:
    chrom: str
    pos: int
    ref: str
    alt: str
    alt_index: int  # 1-based index into the ALT column
    rsid: str
    quality: str
    filter: str
    zygosity: str  # hom_ref|het|hom_alt|hemizygous|unknown|no_call
    phased: bool
    genotype: str
    vaf: float | None
    depth: int | None
    gene: str | None = None
    hgvs_c: str | None = None
    hgvs_p: str | None = None
    impact: str | None = None
    consequence: str | None = None
    info: dict = field(default_factory=dict)
    symbolic: bool = False


@dataclass
class VCFSource:
    name: str = ""


class VCFParseError(Exception):
    pass


def _zygosity(gt: str, alt_index: int) -> tuple[str, bool, str]:
    """Return (zygosity, phased, raw_gt) for one ALT index."""
    if gt in MISSING_GT or gt == "|".join(["."] * 2):
        return "no_call", "|" in gt, gt
    phased = "|" in gt
    alleles = re.split(r"[/|]", gt)
    if all(a == "." for a in alleles):
        return "no_call", phased, gt
    copies = sum(1 for a in alleles if a == str(alt_index))
    total = sum(1 for a in alleles if a != ".")
    if copies == 0:
        return "hom_ref", phased, gt
    if total == 1:
        return "hemizygous", phased, gt
    if copies == total:
        return "hom_alt", phased, gt
    return "het", phased, gt


def _vaf_from(fmt_vals: dict, info: dict, alt_index: int) -> tuple[float | None, int | None]:
    depth = None
    ad = fmt_vals.get("AD")
    if ad and re.fullmatch(r"[\d,.]+", ad):
        parts = [int(x) if x.isdigit() else None for x in ad.split(",")]
        if len(parts) > alt_index and parts[alt_index] is not None:
            dp = fmt_vals.get("DP")
            if dp and dp.isdigit():
                depth = int(dp)
                total = sum(p for p in parts if p is not None)
                if total > 0 and total >= parts[alt_index]:
                    return parts[alt_index] / total, depth
            if parts[0] is not None and parts[0] + parts[alt_index] > 0:
                return parts[alt_index] / (parts[0] + parts[alt_index]), depth
    af = info.get("AF")
    if af and re.fullmatch(r"0\.\d+|1(?:\.0+)?|0", af.split(",")[0]):
        v = float(af.split(",")[min(alt_index - 1, len(af.split(",")) - 1)])
        if 0.0 <= v <= 1.0:
            return v, depth
    return None, depth


def _csq_gene_hgvs(meta: dict, info: dict) -> dict:
    """Pull gene / HGVS.c / HGVS.p / impact from a VEP CSQ or SnpEff ANN block."""
    out = {}
    block = info.get("CSQ") or info.get("ANN")
    fmt = meta.get("csq_format") or []
    if not block or not fmt:
        return out
    entry = block.split(",")[0]
    f = entry.split("|")
    up = {k.upper(): v for k, v in zip(fmt, f)}
    gene = up.get("GENE") or up.get("SYMBOL") or up.get("Gene_Name")
    if gene and gene not in ("", "."):
        out["gene"] = gene
    for key, dest in (("HGVS.C", "hgvs_c"), ("HGVSC", "hgvs_c"), ("HGVS.P", "hgvs_p"), ("HGVSP", "hgvs_p")):
        v = up.get(key, "")
        if v and v != ".":
            out[dest] = v
    csq_imp = (up.get("CONSEQUENCE") or up.get("ANNOTATION") or "").split("&")[0]
    if csq_imp:
        out["consequence"] = csq_imp
    imp = up.get("IMPACT", "")
    if imp:
        out["impact"] = imp.upper()
    return out


class VCFReader:
    """Streaming VCF reader: parse the header eagerly, then iterate records."""

    def __init__(self, source, *, sample: str | None = None,
                 include_filtered: bool = False, budget=None):
        self.meta: dict = {
            "version": None, "build": None, "samples": [], "csq_format": None,
            "source": None, "tumor_sample": None, "normal_sample": None,
        }
        self.stats = {
            "records": 0, "variants": 0, "filtered_skipped": 0,
            "multiallelic": 0, "malformed": 0, "symbolic": 0,
        }
        self._sample = sample
        self._include_filtered = include_filtered
        self.budget = budget or WorkBudget()
        self._it = iter_lines(source, budget=self.budget)
        self._fmt: list[str] = []
        self._read_header()
        self._pick_sample()

    # ---------------------------------------------------------------- header
    def _read_header(self) -> None:
        saw_chrom = False
        for line in self._it:
            if not line:
                continue
            if line.startswith("##"):
                self._meta_line(line)
                continue
            if line.startswith("#CHROM"):
                cols = line[1:].split("\t")
                if len(cols) < 8:
                    raise VCFParseError("#CHROM header must have at least 8 columns")
                self.meta["samples"] = cols[9:]
                saw_chrom = True
                continue
            if not saw_chrom:
                raise VCFParseError("data line before #CHROM header")
            # first data line: stash it and stop consuming
            self._pending = line
            return
        self._pending = None

    def _meta_line(self, line: str) -> None:
        m = VCF_VERSION.match(line)
        if m:
            self.meta["version"] = f"{m.group(1)}.{m.group(2)}"
        low = line.lower()
        if re.search(r"grch38|hg38|hs38", low):
            self.meta["build"] = "GRCh38"
        elif re.search(r"grch37|hg19|b37|hs37", low) and self.meta["build"] is None:
            self.meta["build"] = "GRCh37"
        m = re.match(r"##(?:reference|contig|assembly)=", line)
        m2 = re.match(r"##(tumor_sample|normal_sample|source)=(.+)", line)
        if m2:
            key = m2.group(1)
            if key == "source":
                self.meta["source"] = m2.group(2)[:80]
            else:
                self.meta[key] = m2.group(2).strip()
        m3 = re.match(r'##INFO=<ID=(?:CSQ|ANN),.*Format: ([^">]+)', line)
        if m3:
            self.meta["csq_format"] = m3.group(1).strip().split("|")

    def _pick_sample(self) -> None:
        samples = self.meta["samples"]
        if not samples:
            self.sample = None
            if self._sample:
                raise VCFParseError(f"sample {self._sample!r} requested but this VCF has no sample columns")
            return
        if self._sample:
            if self._sample not in samples:
                raise VCFParseError(
                    f"sample {self._sample!r} not in VCF samples {samples}")
            self.sample = self._sample
            return
        if len(samples) == 1:
            self.sample = samples[0]
            return
        for pref in (self.meta["tumor_sample"],):
            if pref in samples:
                self.sample = pref
                return
        self.sample = samples[0]
        self.sample_note = (
            f"multiple samples {samples}; using {self.sample} (pass ?sample= to choose)")
        self.meta["sample_note"] = self.sample_note

    # ---------------------------------------------------------------- records
    def __iter__(self) -> Iterator[Variant]:
        line = getattr(self, "_pending", None)
        self._pending = None
        while line is not None:
            yield from self._one(line)
            line = next(self._it, None)

    def _one(self, line: str) -> Iterator[Variant]:
        f = line.split("\t")
        if len(f) < 8:
            self.stats["malformed"] += 1
            return
        self.stats["records"] += 1
        chrom, pos_s, vid, ref, alt_col, qual, filt, info_s = f[:8]
        try:
            pos = int(pos_s)
        except ValueError:
            self.stats["malformed"] += 1
            return
        info = parse_info(info_s)
        if filt not in ("PASS", ".", "") and not self._include_filtered:
            self.stats["filtered_skipped"] += 1
            return
        alts = alt_col.split(",")
        if len(alts) > 1:
            self.stats["multiallelic"] += 1
        fmt = f[8].split(":") if len(f) > 8 and f[8] not in (".", "") else []
        gtv = ""
        fmt_vals: dict = {}
        if self.sample and fmt:
            idx = self.meta["samples"].index(self.sample)
            if 9 + idx < len(f):
                vals = f[9 + idx].split(":")
                fmt_vals = dict(zip(fmt, vals))
                if "GT" in fmt and fmt.index("GT") < len(vals):
                    gtv = vals[fmt.index("GT")]
        ann = _csq_gene_hgvs(self.meta, info)
        for i, alt in enumerate(alts, start=1):
            self.budget.record()
            symbolic = bool(SYMBOLIC.match(alt)) or alt == "."
            if symbolic:
                self.stats["symbolic"] += 1
            zyg, phased, raw_gt = _zygosity(gtv, i)
            vaf, depth = _vaf_from(fmt_vals, info, i)
            self.stats["variants"] += 1
            yield Variant(
                chrom=chrom_key(chrom), pos=pos, ref=ref.upper(), alt=alt.upper(),
                alt_index=i, rsid="" if vid == "." else vid, quality=qual, filter=filt,
                zygosity=zyg, phased=phased, genotype=raw_gt, vaf=vaf, depth=depth,
                gene=ann.get("gene"), hgvs_c=ann.get("hgvs_c"), hgvs_p=ann.get("hgvs_p"),
                impact=ann.get("impact"), consequence=ann.get("consequence"),
                info={k: v for k, v in info.items() if k in ("DP", "AF", "AC", "AN", "GENE", "GENEINFO")},
                symbolic=symbolic,
            )


def vcf_version_ok(version: str | None) -> bool:
    if not version:
        return False
    m = re.fullmatch(r"(\d+)\.(\d+)", version)
    if not m:
        return False
    return (int(m.group(1)), int(m.group(2))) in SUPPORTED
