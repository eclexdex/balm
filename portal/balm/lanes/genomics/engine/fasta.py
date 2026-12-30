"""FASTA / FASTQ header + basic stats parsing, streaming (records counted lazily)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator

from .reader import WorkBudget, iter_lines


@dataclass
class SeqRecord:
    ident: str
    description: str
    length: int
    gc: float          # fraction of GC among ACGT (Ns excluded)
    n_count: int


@dataclass
class FastaSummary:
    records: int
    total_bases: int
    total_gc: int
    total_acgt: int
    n_count: int
    first_ids: list[str]


def parse_fasta(source, *, budget=None) -> Iterator[SeqRecord]:
    budget = budget or WorkBudget()
    ident, desc = "", ""
    counts = {"A": 0, "C": 0, "G": 0, "T": 0, "N": 0}
    started = False
    for line in iter_lines(source, budget=budget):
        if line.startswith(">"):
            if started:
                budget.record()
                yield _finish(ident, desc, counts)
            parts = line[1:].split(None, 1)
            ident = parts[0] if parts else ""
            desc = parts[1].strip() if len(parts) > 1 else ""
            counts = {k: 0 for k in counts}
            started = True
        elif started:
            s = line.strip().upper()
            for ch in s:
                if ch in counts:
                    counts[ch] += 1
    if started:
        budget.record()
        yield _finish(ident, desc, counts)


def _finish(ident, desc, counts) -> SeqRecord:
    acgt = counts["A"] + counts["C"] + counts["G"] + counts["T"]
    gc = (counts["G"] + counts["C"]) / acgt if acgt else 0.0
    return SeqRecord(ident=ident, description=desc, length=acgt + counts["N"],
                     gc=round(gc, 6), n_count=counts["N"])


def parse_fastq(source, *, budget=None) -> Iterator[SeqRecord]:
    """Minimal 4-line FASTQ: @header, seq, +, qual. Headers parsed like FASTA."""
    budget = budget or WorkBudget()
    it = iter_lines(source, budget=budget)
    while True:
        head_line = next(it, None)
        if head_line is None:
            return
        if not head_line.startswith("@"):
            continue  # tolerate blank/stray lines
        seq = next(it, "")
        plus = next(it, "")
        if not plus.startswith("+"):
            # not FASTQ-shaped; bail out
            return
        next(it, "")  # quality
        parts = head_line[1:].split(None, 1)
        ident = parts[0] if parts else ""
        desc = parts[1].strip() if len(parts) > 1 else ""
        s = seq.strip().upper()
        counts = {ch: s.count(ch) for ch in "ACGTN"}
        budget.record()
        yield _finish(ident, desc, counts)


def summarize_fasta(source, *, max_ids: int = 20, budget=None) -> FastaSummary:
    total = gc = acgt_t = ns = 0
    ids: list[str] = []
    for r in parse_fasta(source, budget=budget):
        total += 1
        a = r.length - r.n_count
        gc += round(r.gc * a)
        acgt_t += a
        ns += r.n_count
        if len(ids) < max_ids:
            ids.append(r.ident)
    return FastaSummary(records=total, total_bases=acgt_t + ns, total_gc=gc,
                        total_acgt=acgt_t, n_count=ns, first_ids=ids)


def summarize_fastq(source, *, max_ids: int = 20, budget=None) -> FastaSummary:
    total = gc = acgt_t = ns = 0
    ids: list[str] = []
    for r in parse_fastq(source, budget=budget):
        total += 1
        a = r.length - r.n_count
        gc += round(r.gc * a)
        acgt_t += a
        ns += r.n_count
        if len(ids) < max_ids:
            ids.append(r.ident)
    return FastaSummary(records=total, total_bases=acgt_t + ns, total_gc=gc,
                        total_acgt=acgt_t, n_count=ns, first_ids=ids)
