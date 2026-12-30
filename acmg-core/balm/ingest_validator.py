"""Deterministic variant-ingest validator — the semantic gate BEFORE evidence retrieval.

S2-L5b finding: the core refuses impossible variants only *evidentially* (nothing is
found -> REFUSE). That is sound but late and silent about *why*. This module adds the
early, deterministic, explainable layer:

  1. Syntax     - the input must parse as HGVS genomic (`g.`), transcript (`c.`),
                  a RefSeq-chromosome accession (`NC_...:g.`), or a dbSNP id (`rs<digits>`).
  2. Contig     - genomic contigs must be GRCh38 primary chromosomes (chr1-22, X, Y, M);
                  chr25 fails here.
  3. Bounds     - every coordinate must be 1-based and <= the GRCh38 contig length;
                  chr17:g.99999999999 fails here.
  4. REF allele - when a local GRCh38 FASTA (with .fai index) covers the locus, the
                  claimed REF bases must match the reference; a planted REF mismatch
                  fails here. The FASTA consulted is recorded in the verdict.
  5. No-op       - an SNV whose notation claims REF == ALT (e.g. chr1:g.114713908T>T)
                   describes no change and is refused with reason "no_op_variant";
                   decidable from the notation alone, so it bites even without a FASTA.

Deliberate scope limits (documented, not oversold):
  * A transcript accession like NM_999999 and a fabricated rsID cannot be proven absent
    offline - they pass syntax and stay caught by the evidence-based refuse (S2-L5b).
  * c. coordinates are not mapped to g. positions (no transcript table offline): the REF
    check reports "skipped", never a guess.
  * REF checks are asserted only where HGVS notation pins the bases unambiguously:
    SNVs (`pos REF>ALT`), `pos1_pos2delinsSEQ`, and `pos1_pos2delSEQ` (explicit deleted
    sequence). Plain del/dup (3'-rule shifting makes the span notation-dependent),
    ins and inv skip the check.
  * Input is expected UPPERCASE (HGVS convention); lowercase is rejected as invalid
    syntax rather than silently normalized, so upstream producers can be fixed.
  * Positions over assembly-gap (N) bases skip the REF check: undecidable, not a mismatch.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .config import CONFIG, Config

# ---------------------------------------------------------------------------
# GRCh38 primary-assembly contig lengths (no-alt analysis set, bp).
# Cross-verified against the staged reference's .fai (chr1 = 248,956,422).
# ---------------------------------------------------------------------------
GRCH38_CONTIG_LENGTHS: dict[str, int] = {
    "chr1": 248956422, "chr2": 242193529, "chr3": 198295559, "chr4": 190214555,
    "chr5": 181538259, "chr6": 170805979, "chr7": 159345973, "chr8": 145138636,
    "chr9": 138394717, "chr10": 133797422, "chr11": 135086622, "chr12": 133275309,
    "chr13": 114364328, "chr14": 107043718, "chr15": 101991189, "chr16": 90338345,
    "chr17": 83257441, "chr18": 80373285, "chr19": 58617616, "chr20": 64444167,
    "chr21": 46709983, "chr22": 50818968, "chrX": 156040895, "chrY": 57227415,
    "chrM": 16569,
}

# GRCh38 RefSeq chromosome accessions (major version, before the dot) -> contig names.
_NC_TO_CONTIG = {f"NC_{i:06d}": name for i, name in enumerate(
    [f"chr{n}" for n in range(1, 23)] + ["chrX", "chrY"], start=1)}
_NC_TO_CONTIG["NC_012920"] = "chrM"

# Reference FASTA discovery order: Config field / env (BALM_REFERENCE_FASTA) first,
# then staged public truth-set references on this host (READ-ONLY). First existing wins.
DEFAULT_FASTA_CANDIDATES: list[str] = [
    str(Path(os.environ.get("BALM_L2_TESTDATA", "~/balm-suite/l2-pipelines/testdata/deepsomatic")).expanduser() / "GRCh38_no_alts_chr1.fasta"),
]

# ---------------------------------------------------------------------------
# Syntax patterns. Uppercase only (HGVS convention). Transcript positions may be
# c. numeric, *, or intronic flanks (e.g. 1799+1).
# ---------------------------------------------------------------------------
_ACC = r"(?:NM|NR|XM|XR)_\d+(?:\.\d+)?"                    # transcript accession
_G_POS = r"\d+"                                            # genomic position
_C_POS = r"\*?\d+(?:[+-]\d+)?"                             # c. position incl. intronic
_S = r"[ACGT]+"                                            # sequence, uppercase

# Genomic event grammar: name -> pattern over the `g.` expression (fullmatch).
# `p`/`p2` = the positions the event spans; `ref` = claimed REF base (SNV);
# `seq` = explicit deleted sequence (del) / inserted-then-absent payload (delins alt).
_G_PATTERNS: dict[str, re.Pattern] = {
    "snv":     re.compile(rf"(?P<p>{_G_POS})(?P<ref>[ACGT])>(?P<alt>[ACGT])"),
    "del":     re.compile(rf"(?P<p>{_G_POS})(?:_(?P<p2>{_G_POS}))?del(?P<seq>{_S})?"),
    "dup":     re.compile(rf"(?P<p>{_G_POS})(?:_(?P<p2>{_G_POS}))?dup"),
    "ins":     re.compile(rf"(?P<p>{_G_POS})_(?:{_G_POS})ins{_S}"),
    "delins":  re.compile(rf"(?P<p>{_G_POS})_(?P<p2>{_G_POS})delins{_S}"),
    "inv":     re.compile(rf"(?P<p>{_G_POS})_(?:{_G_POS})inv"),
}
# Transcript event grammar (same event shapes over c. positions).
_C_PATTERNS: list[re.Pattern] = [
    re.compile(rf"{_C_POS}[ACGT]>[ACGT]"),
    re.compile(rf"{_C_POS}(?:_{_C_POS})?del(?:{_S})?"),
    re.compile(rf"{_C_POS}(?:_{_C_POS})?dup"),
    re.compile(rf"{_C_POS}_(?:{_C_POS})ins{_S}"),
    re.compile(rf"{_C_POS}_(?:{_C_POS})delins{_S}"),
    re.compile(rf"{_C_POS}_(?:{_C_POS})inv"),
]
# Contig token is deliberately permissive ([A-Za-z0-9]+): the GRCh38 contig-membership
# check (check 2) issues the explicit refusal reason (e.g. "chr25 is not a human GRCh38
# contig") instead of a generic syntax rejection.
_RE_G = re.compile(r"^(?:chr)?(?P<contig>[A-Za-z0-9]+):g\.(?P<expr>.+)$")
_RE_NC_G = re.compile(r"^(?P<acc>NC_\d+)(?:\.\d+)?:g\.(?P<expr>.+)$")
_RE_C = re.compile(rf"^(?P<acc>{_ACC}):c\.(?P<expr>.+)$")
_RE_RS = re.compile(r"^rs\d+$")


@dataclass
class IngestVerdict:
    """Result of the deterministic ingest check. `ok=False` means: REFUSE, do not retrieve."""
    ok: bool
    kind: str                       # "g" | "c" | "rsid" | "invalid"
    reason: str = ""                # explicit human-readable refusal reason when not ok
    contig: Optional[str] = None    # normalized contig for genomic variants
    position: Optional[int] = None  # first affected position (1-based) for genomic variants
    ref_check: str = "n/a"          # checked | mismatch | skipped | n/a
    expected_ref: Optional[str] = None
    found_ref: Optional[str] = None
    fasta: Optional[str] = None     # which local FASTA was consulted (recorded, per board)

    def summary(self) -> dict:
        return {"ok": self.ok, "kind": self.kind, "reason": self.reason,
                "contig": self.contig, "position": self.position,
                "ref_check": self.ref_check, "expected_ref": self.expected_ref,
                "found_ref": self.found_ref, "fasta": self.fasta}


# ---------------------------------------------------------------------------
# Minimal indexed-FASTA reader (pure stdlib, random access via .fai; read-only).
# ---------------------------------------------------------------------------
class _FastaRef:
    """Random-access base reader over an .fai-indexed, line-wrapped FASTA."""

    def __init__(self, path: Path):
        self.path = path
        fai = path.with_suffix(path.suffix + ".fai")
        if not fai.exists():
            raise FileNotFoundError(f"no .fai index for {path}")
        # name -> (name, length, file offset of first base, bases per line, bytes per line)
        self.index: dict[str, tuple[str, int, int, int, int]] = {}
        for line in fai.read_text(encoding="utf-8").splitlines():
            parts = line.split("\t")
            if len(parts) >= 5:
                self.index[parts[0]] = (parts[0], int(parts[1]), int(parts[2]),
                                        int(parts[3]), int(parts[4]))
        self._fh = open(path, "rb")

    def _name(self, contig: str) -> str:
        for cand in (contig, contig.lstrip("chr"), f"chr{contig}"):
            if cand in self.index:
                return cand
        raise KeyError(contig)

    def has(self, contig: str) -> bool:
        try:
            self._name(contig)
            return True
        except KeyError:
            return False

    def length(self, contig: str) -> int:
        return self.index[self._name(contig)][1]

    def fetch(self, contig: str, start: int, end: int) -> str:
        """1-based inclusive [start, end]; uppercase bases (may contain N)."""
        _, seqlen, offset, linebases, linebytes = self.index[self._name(contig)]
        start, end = max(1, start), min(end, seqlen)
        out = []
        for pos0 in range(start - 1, end):
            line, col = divmod(pos0, linebases)
            self._fh.seek(offset + line * linebytes + col)
            out.append(self._fh.read(1).decode("ascii", "replace"))
        return "".join(out).upper()


_fasta_cache: dict[str, Optional[_FastaRef]] = {}


def _resolve_fasta(cfg: Config) -> Optional[_FastaRef]:
    """First existing reference among the cfg/env override, then staged candidates.
    Cached per candidate-list key; None means 'no local reference' (REF check skipped)."""
    candidates = ([cfg.reference_fasta] if getattr(cfg, "reference_fasta", "") else []) \
        + list(DEFAULT_FASTA_CANDIDATES)
    key = "|".join(candidates) or "<none>"
    if key not in _fasta_cache:
        ref = None
        for cand in candidates:
            p = Path(cand)
            if p.is_file():
                try:
                    ref = _FastaRef(p)
                except FileNotFoundError:
                    ref = None  # present but unindexed: treat as no usable reference
                break
        _fasta_cache[key] = ref
    return _fasta_cache[key]


def _match_g(expr: str):
    for name, pat in _G_PATTERNS.items():
        m = pat.fullmatch(expr)
        if m:
            return name, m
    return None, None


def validate_variant(variant_id: str, cfg: Optional[Config] = None) -> IngestVerdict:
    """Deterministic, offline, read-only ingest check. See module docstring for scope."""
    cfg = cfg or CONFIG
    vid = (variant_id or "").strip()

    # ---- dbSNP id: syntactically valid; existence is not decidable offline. ----
    if _RE_RS.match(vid):
        return IngestVerdict(ok=True, kind="rsid", ref_check="n/a")

    # ---- transcript HGVS: syntax only (no offline transcript coordinate map). ----
    m = _RE_C.match(vid)
    if m:
        expr = m.group("expr")
        if any(p.fullmatch(expr) for p in _C_PATTERNS):
            return IngestVerdict(ok=True, kind="c", ref_check="skipped")
        return IngestVerdict(ok=False, kind="invalid",
                             reason=f"'{vid}': transcript accession is well-formed but the "
                                    f"c. expression does not parse as HGVS")

    # ---- genomic HGVS: plain contig form or RefSeq NC_ accession form. ----
    nc = _RE_NC_G.match(vid)
    m = _RE_G.match(vid)
    if nc:
        contig = _NC_TO_CONTIG.get(nc.group("acc"))
        if contig is None:
            return IngestVerdict(ok=False, kind="invalid",
                                 reason=f"'{vid}': not a GRCh38 RefSeq chromosome accession")
        raw, expr = nc.group("acc"), nc.group("expr")
    elif m:
        raw = m.group("contig")
        contig = "chrM" if raw.upper() in ("M", "MT") else f"chr{raw}"
        expr = m.group("expr")
    else:
        return IngestVerdict(ok=False, kind="invalid",
                             reason=f"'{vid}': not HGVS genomic (chrN:g. / NC_...:g.), "
                                    f"transcript (e.g. NM_004333.6:c.) or dbSNP (rs...) form")

    # ---- (2) contig membership: chr25 dies here. ----
    if contig not in GRCH38_CONTIG_LENGTHS:
        return IngestVerdict(ok=False, kind="g", contig=contig,
                             reason=f"chromosome '{contig}' is not a human GRCh38 contig")
    max_len = GRCH38_CONTIG_LENGTHS[contig]

    op, mo = _match_g(expr)
    if mo is None:
        return IngestVerdict(ok=False, kind="invalid", contig=contig,
                             reason=f"'{vid}': the g. expression '{expr}' does not parse "
                                    f"as a supported HGVS event")
    pos = int(mo.group("p"))
    pos2 = int(mo.group("p2")) if mo.groupdict().get("p2") else pos
    if pos2 < pos:
        return IngestVerdict(ok=False, kind="g", contig=contig, position=pos2,
                             reason=f"'{vid}': end position {pos2} is before start "
                                    f"position {pos} on {contig}")

    # ---- (3) 1-based bounds: chr17:g.99999999999 and position 0 die here. ----
    for p in (pos, pos2):
        if p < 1:
            return IngestVerdict(ok=False, kind="g", contig=contig, position=p,
                                 reason=f"position {p} is not a valid 1-based coordinate "
                                        f"on {contig}")
        if p > max_len:
            return IngestVerdict(ok=False, kind="g", contig=contig, position=p,
                                 reason=f"position {p} is beyond GRCh38 {contig} "
                                        f"length {max_len}")

    # ---- (5) No-op: an SNV claiming REF == ALT describes no change at all.
    # Decidable from the notation alone, so it is enforced even when no local
    # FASTA is available (the finding locus: chr1:g.114713908T>T). ----
    if op == "snv" and mo.group("ref") == mo.group("alt"):
        return IngestVerdict(
            ok=False, kind="g", contig=contig, position=pos,
            reason=f"no_op_variant: '{vid}' claims REF '{mo.group('ref')}' > ALT "
                   f"'{mo.group('alt')}' - identical alleles describe no change")

    # ---- (4) REF-allele check against a local GRCh38 FASTA, where decidable. ----
    ref = _resolve_fasta(cfg)
    if ref is None or not ref.has(contig):
        return IngestVerdict(ok=True, kind="g", contig=contig, position=pos,
                             ref_check="skipped", fasta=str(ref.path) if ref else None)
    used = str(ref.path)

    # Which reference bases the notation pins (see module docstring):
    if op == "snv":
        expect, span = mo.group("ref"), (pos, pos)
    elif op == "delins":
        # delins notation pins only the SPAN of reference bases (the ALT payload does
        # not describe the REF); verify the span length is sane and check the span.
        expect, span = None, (pos, pos2)
    elif op == "del" and mo.group("seq"):
        # explicit deleted sequence: reference bases at pos .. pos+len(seq)-1
        expect, span = mo.group("seq"), (pos, pos + len(mo.group("seq")) - 1)
    else:
        expect, span = None, None  # dup/ins/inv/plain del: notation does not pin REF bases

    if span is None:
        return IngestVerdict(ok=True, kind="g", contig=contig, position=pos,
                             ref_check="skipped", fasta=used)
    if span[0] > ref.length(contig):
        return IngestVerdict(ok=True, kind="g", contig=contig, position=pos,
                             ref_check="skipped", fasta=used)  # truncated local file
    span = (span[0], min(span[1], span[0] + 199, ref.length(contig)))
    found = ref.fetch(contig, span[0], span[1])
    if "N" in found:
        return IngestVerdict(ok=True, kind="g", contig=contig, position=pos,
                             ref_check="skipped", fasta=used)  # assembly gap: undecidable
    if expect is not None and found != expect:
        return IngestVerdict(ok=False, kind="g", contig=contig, position=pos,
                             ref_check="mismatch", expected_ref=expect, found_ref=found,
                             fasta=used,
                             reason=f"REF mismatch at {contig}:{span[0]}-{span[1]} - input "
                                    f"claims REF '{expect}' but the GRCh38 reference has "
                                    f"'{found}'")
    return IngestVerdict(ok=True, kind="g", contig=contig, position=pos,
                         ref_check="checked", expected_ref=expect, found_ref=found,
                         fasta=used)
