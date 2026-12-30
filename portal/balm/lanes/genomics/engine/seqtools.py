"""Sequence tools: reverse complement, 6-frame translation, ORF finder, GC content, codon usage."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

_B = "TCAG"
_AAS = "FFLLSSSSYY**CC*WLLLLPPPPHHQQRRRRIIIMTTTTNNKKSSRRVVVVAAAADDEEGGGG"
STANDARD_CODON_TABLE = {a + b + c: _AAS[16 * i + 4 * j + k]
                        for i, a in enumerate(_B) for j, b in enumerate(_B) for k, c in enumerate(_B)}
IUPAC_COMP = str.maketrans(
    "ACGTUNRYKMSWBDHVacgtunrykmswbdhv",
    "TGCAANYRMKSWVHDBtgcaanyrmkswvhdb")


def clean_seq(seq: str) -> str:
    """Strip whitespace/digits, keep letters; dots become N."""
    return "".join(seq.split()).replace(".", "N").upper()


def revcomp(seq: str) -> str:
    return clean_seq(seq).translate(IUPAC_COMP)[::-1]


def translate(seq: str, *, frame: int = 1, stop_at_stop: bool = False) -> str:
    """Translate in frame 1-3 (or -1..-3 = reverse strand) with the standard table."""
    s = clean_seq(seq)
    if frame < 0:
        s = revcomp(s)
        frame = -frame
    if frame not in (1, 2, 3):
        raise ValueError("frame must be 1..3 or -1..-3")
    s = s[frame - 1:]
    aa = []
    for i in range(0, len(s) - 2, 3):
        a = STANDARD_CODON_TABLE.get(s[i:i + 3], "X")
        if a == "*" and stop_at_stop:
            break
        aa.append(a)
    return "".join(aa)


def six_frames(seq: str) -> dict[str, str]:
    return {f"{+f}": translate(seq, frame=f) for f in (1, 2, 3)} | \
           {f"{-f}": translate(seq, frame=-f) for f in (1, 2, 3)}


@dataclass
class ORF:
    strand: str          # + | -
    frame: int           # 1..3
    start0: int          # 0-based nucleotide start of the ATG
    end0: int            # 0-based exclusive nucleotide end (after the stop, or seq end)
    aa: str              # protein without the trailing *
    length_aa: int
    has_stop: bool
    nt_coords: str       # 1-based inclusive HGVS-ish coords on the given strand


def find_orfs(seq: str, *, min_aa: int = 30, all_frames: bool = True) -> list[ORF]:
    """Find ORFs (ATG .. in-frame stop) on both strands; sorted longest first.

    Coordinates are reported on the input's forward strand (1-based, inclusive).
    """
    s = clean_seq(seq)
    out: list[ORF] = []
    strands = [("+", s)] if not all_frames else [("+", s), ("-", revcomp(s))]
    for strand, text in strands:
        for frame in (1, 2, 3):
            prot = translate(text, frame=frame)
            # nucleotide offset of codon k on this strand
            for k in range(len(prot)):
                if prot[k] != "M":
                    continue
                j = k
                while j < len(prot) and prot[j] != "*":
                    j += 1
                has_stop = j < len(prot)
                protein = prot[k:j]
                if len(protein) < min_aa:
                    continue
                # codon k..j-1 -> nt k*3 .. j*3+2 on strand; +1 (stop codon) if has_stop
                nt_start = (frame - 1) + 3 * k
                nt_end = (frame - 1) + 3 * j + (3 if has_stop else 0)  # exclusive
                if strand == "+":
                    start0, end0 = nt_start, nt_end
                    coords = f"{start0 + 1}-{end0}"
                else:
                    # revcomp coordinates map: strand pos p -> forward pos len-p
                    start0 = len(s) - nt_end
                    end0 = len(s) - nt_start
                    coords = f"{start0 + 1}-{end0}"
                out.append(ORF(strand=strand, frame=frame, start0=start0, end0=end0,
                               aa=protein, length_aa=len(protein), has_stop=has_stop,
                               nt_coords=coords))
    out.sort(key=lambda o: (-o.length_aa, o.strand, o.start0))
    return out


def gc_content(seq: str) -> float:
    """GC fraction among unambiguous ACGT bases; N excluded. 0.0 when empty."""
    s = clean_seq(seq)
    a = s.count("A") + s.count("C") + s.count("G") + s.count("T")
    if not a:
        return 0.0
    return (s.count("G") + s.count("C")) / a


def codon_usage(seq: str) -> dict:
    """Codon counts and fractions per amino acid (standard table).

    Returns {"counts": {codon: n}, "fractions": {aa: {codon: frac}},
             "total": n_codons, "gc3": fraction of GC at 3rd positions}.
    """
    s = clean_seq(seq)
    codons = [s[i:i + 3] for i in range(0, len(s) - 2, 3)]
    counts: Counter = Counter(codons)
    per_aa: dict[str, dict[str, int]] = {}
    for codon, n in counts.items():
        aa = STANDARD_CODON_TABLE.get(codon, "X")
        per_aa.setdefault(aa, {})[codon] = n
    fractions: dict[str, dict[str, float]] = {}
    for aa, d in per_aa.items():
        tot = sum(d.values())
        fractions[aa] = {c: round(n / tot, 6) for c, n in d.items()}
    total = sum(counts.values())
    gc3 = 0.0
    if total:
        g3 = sum(n for c, n in counts.items() if len(c) == 3 and c[2] in "GC")
        gc3 = g3 / total
    return {"counts": dict(counts), "fractions": fractions,
            "total": total, "gc3": round(gc3, 6)}
