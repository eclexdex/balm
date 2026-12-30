# PORTED from ROOT/../lanes/RX7-GENOMIC/src/balm_rx_genomic/hgvs.py (CONTRACT §10 read-only
# reference reuse; see RX7-GENOMIC/RECEIPT.md). Local modifications are marked EDIT below.
"""HGVS syntax validation, 1<->3-letter normalisation and c./p. consistency against local MANE sequences.

Never "fixes" a value: the raw text is always kept; problems become errors (-> needs_confirm) or warnings.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

AA1TO3 = {"A": "Ala", "R": "Arg", "N": "Asn", "D": "Asp", "C": "Cys", "Q": "Gln", "E": "Glu", "G": "Gly",
          "H": "His", "I": "Ile", "L": "Leu", "K": "Lys", "M": "Met", "F": "Phe", "P": "Pro", "S": "Ser",
          "T": "Thr", "W": "Trp", "Y": "Tyr", "V": "Val", "U": "Sec", "*": "Ter"}
AA3TO1 = {v: k for k, v in AA1TO3.items()}
AA3_ALT = "Ala|Arg|Asn|Asp|Cys|Gln|Glu|Gly|His|Ile|Leu|Lys|Met|Phe|Pro|Ser|Thr|Trp|Tyr|Val|Sec|Ter|Xaa"
AA = rf"(?:{AA3_ALT}|[ACDEFGHIKLMNPQRSTVWYUX*])"
_B = "TCAG"
_AAS = "FFLLSSSSYY**CC*WLLLLPPPPHHQQRRRRIIIMTTTTNNKKSSRRVVVVAAAADDEEGGGG"
CODON = {a + b + c: _AAS[16 * i + 4 * j + k] for i, a in enumerate(_B) for j, b in enumerate(_B) for k, c in enumerate(_B)}
COMP = str.maketrans("ACGTN", "TGCAN")

P_SUB = re.compile(rf"^(?P<ref>{AA})(?P<pos>\d+)(?P<alt>{AA}|=|\?)$")
P_FS = re.compile(rf"^(?P<ref>{AA})(?P<pos>\d+)(?P<alt>{AA})?fs(?:(?P<ter>Ter|\*|X)(?P<n>\d+|\?)?)?$")
P_EDIT = re.compile(rf"^(?P<ref>{AA})(?P<pos>\d+)(?:_(?P<ref2>{AA})(?P<pos2>\d+))?(?P<edit>delins|del|dup|ins)(?P<alt>(?:{AA})+|\d+)?$")
P_EXT = re.compile(rf"^(?P<ref>Ter|\*|X|Met|M)(?P<pos>-?\d+)(?P<alt>{AA})?ext(?P<ter>Ter|\*|X|Met|M)?(?P<n>-?\d+|\?)$")
P_SPECIAL = re.compile(r"^(?:\?|0\??|=|(?:Met|M)1\?)$")

POS = r"(?:[-*]?\d+(?:[+-]\d+)?)"
C_SUB = re.compile(rf"^(?P<pos>{POS})(?P<ref>[ACGTN])>(?P<alt>[ACGTN])$")
C_EDIT = re.compile(rf"^(?P<pos>{POS})(?:_(?P<pos2>{POS}))?(?P<edit>delins|del|dup|ins|inv)(?P<seq>[ACGTN]+|\d+)?$")
C_REPEAT = re.compile(rf"^(?P<pos>{POS})(?:_(?P<pos2>{POS}))?(?P<seq>[ACGTN]+)\[(?P<n>\d+)\]$")
G_SUB = re.compile(r"^(?P<pos>\d+)(?P<ref>[ACGTN])>(?P<alt>[ACGTN])$")
G_EDIT = re.compile(r"^(?P<pos>\d+)(?:_(?P<pos2>\d+))?(?P<edit>delins|del|dup|ins|inv)(?P<seq>[ACGTN]+|\d+)?$")
TX_PREFIX = re.compile(r"^(?P<acc>(?:NM|NR|XM|NC|NG|LRG|ENST)_?\d+(?:\.\d+)?)(?:\((?P<gene>[A-Za-z0-9-]+)\))?:")


def translate(seq: str) -> str:
    return "".join(CODON.get(seq[i:i + 3], "X") for i in range(0, len(seq) - 2, 3))


def _aa1(sym: str | None) -> str | None:
    if sym is None:
        return None
    if sym in AA3TO1:
        return AA3TO1[sym]
    if sym == "X" or sym == "Xaa":
        return "*" if sym == "X" else "X"
    return sym


def _aa3(sym1: str) -> str:
    return AA1TO3.get(sym1, "Xaa")


@dataclass
class ProteinChange:
    raw: str
    kind: str                       # sub|missense|nonsense|syn|fs|del|dup|ins|delins|ext|start_loss|unknown|no_protein
    ref: str | None = None          # 1-letter
    pos: int | None = None
    ref2: str | None = None
    pos2: int | None = None
    alt: str = ""                   # 1-letter string
    fs_ter: str | None = None
    predicted: bool = False
    notation: str = "1"             # 1 | 3 | mixed
    warnings: list[str] = field(default_factory=list)

    def fmt(self, three: bool) -> str:
        a = (lambda s: "".join(_aa3(c) for c in s)) if three else (lambda s: s)
        if self.kind in ("unknown", "no_protein", "start_loss") and self.pos is None:
            return "p." + self.raw.replace("p.", "").strip("()")
        if self.kind == "start_loss":
            return f"p.{a('M')}1?"
        loc = f"{a(self.ref)}{self.pos}" + (f"_{a(self.ref2)}{self.pos2}" if self.pos2 else "")
        if self.kind == "syn":
            return f"p.{loc}="
        if self.kind in ("missense", "nonsense", "sub"):
            return f"p.{loc}{a(self.alt)}"
        if self.kind == "fs":
            ter = ("Ter" if three else "*") if self.fs_ter is not None else ""
            n = self.fs_ter if self.fs_ter not in (None, "") else ""
            return f"p.{loc}{a(self.alt) if self.alt else ''}fs{ter}{n}"
        if self.kind in ("del", "dup"):
            return f"p.{loc}{self.kind}"
        if self.kind in ("ins", "delins"):
            return f"p.{loc}{self.kind}{a(self.alt) if self.alt and not self.alt.isdigit() else self.alt}"
        if self.kind == "ext":
            return f"p.{loc}{a(self.alt)}ext{'Ter' if three else '*'}{self.fs_ter or '?'}"
        return "p." + self.raw


def _uppercase_three_letter(body: str) -> str | None:
    m = re.fullmatch(r"([A-Z]{3})(\d+)([A-Z]{3})", body)
    if m and m.group(1).title() in AA3TO1 and m.group(3).title() in AA3TO1:
        return f"{m.group(1).title()}{m.group(2)}{m.group(3).title()}"
    return None


def parse_p(text: str) -> tuple[ProteinChange | None, list[str]]:
    raw = text.strip()
    body = raw[2:] if raw.startswith("p.") else raw
    predicted = body.startswith("(") and body.endswith(")")
    body = body.strip("()")
    warnings: list[str] = []
    if not raw.startswith("p."):
        warnings.append("missing 'p.' prefix")
    up = _uppercase_three_letter(body)
    if up:
        body = up
        warnings.append("upper-case three-letter amino acids")
    if P_SPECIAL.match(body):
        kind = "start_loss" if body.endswith("1?") else ("no_protein" if body.startswith("0") else "unknown")
        pc = ProteinChange(raw, kind, ref="M" if kind == "start_loss" else None, pos=1 if kind == "start_loss" else None,
                           predicted=predicted, warnings=warnings)
        return pc, []
    three = bool(re.search(AA3_ALT, body))
    one = bool(re.match(r"^[ACDEFGHIKLMNPQRSTVWYUX*]\d", body)) or bool(re.search(r"\d[ACDEFGHIKLMNPQRSTVWYX*](?![a-z])", body))
    notation = "mixed" if (three and one and not re.fullmatch(rf"(?:{AA3_ALT}|\d|_|fs|del|dup|ins|ext|=|\*|\?|-)+", body)) else ("3" if three else "1")
    if notation == "mixed":
        warnings.append("mixed one- and three-letter amino-acid codes")
    if "X" in re.sub(AA3_ALT, "", body):
        warnings.append("legacy 'X' used for stop; read as Ter")
    for rx, kind in ((P_FS, "fs"), (P_EXT, "ext"), (P_SUB, "sub"), (P_EDIT, "edit")):
        m = rx.match(body)
        if not m:
            continue
        g = m.groupdict()
        ref1 = _aa1(g.get("ref"))
        if kind == "fs":
            pc = ProteinChange(raw, "fs", ref1, int(g["pos"]), alt=_aa1(g["alt"]) or "",
                               fs_ter=(g.get("n") or "") if g.get("ter") else None)
        elif kind == "ext":
            pc = ProteinChange(raw, "ext", ref1, int(g["pos"]), alt=_aa1(g.get("alt")) or "", fs_ter=g.get("n"))
        elif kind == "sub":
            alt = g["alt"]
            if alt == "=":
                pc = ProteinChange(raw, "syn", ref1, int(g["pos"]), alt=ref1)
            elif alt == "?":
                pc = ProteinChange(raw, "unknown", ref1, int(g["pos"]))
            else:
                a1 = _aa1(alt)
                k = "nonsense" if a1 == "*" else ("syn" if a1 == ref1 else "missense")
                pc = ProteinChange(raw, k, ref1, int(g["pos"]), alt=a1)
        else:
            alt = g.get("alt") or ""
            alt1 = alt if alt.isdigit() else "".join(_aa1(x) for x in re.findall(AA, alt))
            pc = ProteinChange(raw, g["edit"], ref1, int(g["pos"]), _aa1(g.get("ref2")),
                               int(g["pos2"]) if g.get("pos2") else None, alt=alt1)
            if g["edit"] in ("ins", "delins") and not alt:
                return None, [f"p.{g['edit']} without inserted residues"]
            if g["edit"] == "ins" and not g.get("pos2"):
                return None, ["p.ins needs two flanking residues (Xaa#_Yaa#ins...)"]
            if pc.pos2 and pc.pos2 <= pc.pos:
                return None, ["p. range end before start"]
        pc.predicted, pc.notation, pc.warnings = predicted, notation, warnings
        return pc, []
    return None, [f"not a valid HGVS protein change: {raw!r}"]


@dataclass
class CPos:
    raw: str
    base: int
    offset: int = 0
    region: str = "cds"   # cds | utr5 | utr3

    @classmethod
    def parse(cls, s: str) -> "CPos":
        m = re.fullmatch(r"([-*]?)(\d+)(?:([+-])(\d+))?", s)
        if not m:
            raise ValueError(s)
        sign, n, osign, off = m.groups()
        base = int(n)
        region = "utr3" if sign == "*" else ("utr5" if sign == "-" else "cds")
        if sign == "-":
            base = -base
        offset = (int(off) if osign == "+" else -int(off)) if off else 0
        return cls(s, base, offset, region)


@dataclass
class DnaChange:
    raw: str
    level: str               # c | g | n
    kind: str                # sub | del | dup | ins | delins | inv | repeat
    pos: CPos | int
    pos2: CPos | int | None = None
    ref: str = ""
    alt: str = ""
    accession: str | None = None
    warnings: list[str] = field(default_factory=list)

    @property
    def intronic(self) -> bool:
        return any(isinstance(p, CPos) and p.offset for p in (self.pos, self.pos2) if p is not None)

    def norm(self) -> str:
        if self.level in ("c", "n"):
            loc = self.pos.raw + (f"_{self.pos2.raw}" if self.pos2 else "")
        else:
            loc = str(self.pos) + (f"_{self.pos2}" if self.pos2 else "")
        if self.kind == "sub":
            body = f"{loc}{self.ref}>{self.alt}"
        elif self.kind == "repeat":
            body = f"{loc}{self.alt}"
        else:
            body = f"{loc}{self.kind}{self.alt if self.kind in ('ins', 'delins') else ''}"
        return (f"{self.accession}:" if self.accession else "") + f"{self.level}.{body}"


def parse_dna(text: str, default_level: str | None = None) -> tuple[DnaChange | None, list[str]]:
    raw = text.strip()
    acc = None
    m = TX_PREFIX.match(raw)
    rest = raw
    if m:
        acc = m.group("acc")
        rest = raw[m.end():]
    lm = re.match(r"^([cgn])\.", rest)
    warnings = []
    if lm:
        level, body = lm.group(1), rest[2:]
    elif default_level:
        level, body = default_level, rest
        warnings.append(f"missing '{default_level}.' prefix")
    else:
        return None, [f"no c./g./n. prefix: {raw!r}"]
    body = body.strip("()")
    if level in ("c", "n"):
        sub, edit, rep = C_SUB, C_EDIT, C_REPEAT
    else:
        sub, edit, rep = G_SUB, G_EDIT, None

    def P(s):
        return CPos.parse(s) if level in ("c", "n") else int(s)
    try:
        if (mm := sub.match(body)):
            if mm["ref"] == mm["alt"]:
                return None, ["substitution with identical ref and alt"]
            d = DnaChange(raw, level, "sub", P(mm["pos"]), ref=mm["ref"], alt=mm["alt"], accession=acc)
        elif (mm := edit.match(body)):
            seq = mm["seq"] or ""
            d = DnaChange(raw, level, mm["edit"], P(mm["pos"]), P(mm["pos2"]) if mm["pos2"] else None,
                          ref=seq if mm["edit"] in ("del", "dup") and not seq.isdigit() else "",
                          alt=seq if mm["edit"] in ("ins", "delins") else "", accession=acc)
            if mm["edit"] in ("ins", "delins") and (not seq or seq.isdigit()):
                if not seq:
                    return None, [f"{mm['edit']} without inserted sequence"]
            if mm["edit"] == "ins" and d.pos2 is None:
                return None, ["insertion needs two flanking positions (e.g. c.76_77insT)"]
            if mm["edit"] in ("del", "dup") and seq and seq.isdigit():
                d.warnings.append("deleted/duplicated length given as a number (legacy)")
        elif rep and (mm := rep.match(body)):
            d = DnaChange(raw, level, "repeat", P(mm["pos"]), P(mm["pos2"]) if mm["pos2"] else None,
                          alt=f"{mm['seq']}[{mm['n']}]", accession=acc)
        else:
            return None, [f"not a valid HGVS {level}. change: {raw!r}"]
    except ValueError as e:
        return None, [f"bad position {e}"]
    d.warnings = warnings + d.warnings
    if level == "c":
        for p in (d.pos, d.pos2):
            if p is not None and p.region == "cds" and p.base == 0:
                return None, ["c.0 does not exist"]
    if d.pos2 is not None:
        a, b = d.pos, d.pos2
        ka = (a.base if a.region != "utr3" else 10**9 + a.base, a.offset) if level in ("c", "n") else (a, 0)
        kb = (b.base if b.region != "utr3" else 10**9 + b.base, b.offset) if level in ("c", "n") else (b, 0)
        if kb <= ka:
            return None, ["range end is not after range start"]
        if d.kind == "ins" and level == "c" and not d.intronic and a.region == b.region == "cds" and b.base != a.base + 1:
            return None, ["insertion flanking positions are not adjacent"]
        if d.kind == "ins" and level == "g" and b != a + 1:
            return None, ["insertion flanking positions are not adjacent"]
    return d, []


# ---------------------------------------------------------------------------- reference-backed checks
def _mrna_index(s: dict, p: CPos) -> int | None:
    if p.offset:
        return None
    if p.region == "cds":
        return s["cds_start"] + p.base - 1
    if p.region == "utr5":
        return s["cds_start"] + p.base
    return s["cds_end"] + p.base - 1


def _span_len(d: DnaChange) -> int | None:
    if d.intronic:
        return None
    if d.level == "g":
        return (d.pos2 - d.pos + 1) if d.pos2 else 1
    if d.pos2 is None:
        return 1
    if d.pos.region == d.pos2.region == "cds":
        return d.pos2.base - d.pos.base + 1
    return None


def check_variant(gene: str | None, c_text: str | None, p_text: str | None, transcript: str | None, ref,
                  g_text: str | None = None) -> dict:
    """Validate a reported variant. Returns a dict with normalized forms, checks, errors (-> needs_confirm), warnings."""
    out = {"errors": [], "warnings": [], "checks": {}, "normalized": {}}
    c = p = g = None
    if c_text:
        c, errs = parse_dna(c_text, default_level="c")
        out["errors"] += errs
        if c:
            out["warnings"] += c.warnings
            if c.accession and not transcript:
                transcript = c.accession
            out["normalized"]["c"] = c.norm().split(":")[-1]
    if p_text:
        p, errs = parse_p(p_text)
        out["errors"] += errs
        if p:
            out["warnings"] += p.warnings
            out["normalized"]["p3"] = p.fmt(True)
            out["normalized"]["p1"] = p.fmt(False)
            out["normalized"]["p_predicted"] = p.predicted
    if g_text:
        g, errs = parse_dna(g_text, default_level="g")
        out["errors"] += errs
        if g:
            out["normalized"]["g"] = g.norm()
    if ref is None or not gene:
        out["checks"]["reference"] = "not_checked:no_reference_or_gene"
        return out
    tx = ref.check_transcript(gene, transcript)
    out["checks"]["transcript"] = tx["status"]
    out["checks"]["mane_select"] = tx.get("mane_select")
    if tx["status"] == "transcript_of_other_gene":
        out["errors"].append(f"transcript {transcript} belongs to {tx.get('transcript_gene')}, not {gene}")
        return out
    if tx["status"] in ("non_mane_transcript",) or tx["status"].endswith("other_version"):
        out["warnings"].append(f"transcript {transcript} is not the MANE Select {tx.get('mane_select')}; "
                               "position checks skipped")
        out["checks"]["c_ref"] = out["checks"]["p_ref"] = "not_checked:non_mane_transcript"
        return out
    s = ref.seq_for(gene, transcript if tx["status"] in ("mane_select", "mane_plus_clinical") else None)
    if s is None:
        out["checks"]["c_ref"] = out["checks"]["p_ref"] = "not_checked:no_local_sequence"
        return out
    out["checks"]["reference_transcript"] = s["transcript"]
    m, prot = s["mrna"], s["protein_seq"]
    cds_len = s["cds_end"] - s["cds_start"]
    # ---- c. reference checks
    if c is not None and c.level == "c":
        if c.intronic:
            out["checks"]["c_ref"] = "not_checked:intronic_needs_genome"
        else:
            idx = _mrna_index(s, c.pos)
            if c.pos.region == "cds" and c.pos.base > cds_len or (c.pos2 is not None and c.pos2.region == "cds" and c.pos2.base > cds_len):
                out["errors"].append(f"c. position beyond the CDS of {s['transcript']} (length {cds_len})")
            elif idx is None or idx < 0 or idx >= len(m):
                out["checks"]["c_ref"] = "not_checked:outside_transcript"
            elif c.kind == "sub":
                have = m[idx]
                out["checks"]["c_ref"] = "match" if have == c.ref else "mismatch"
                if have != c.ref:
                    out["errors"].append(f"reference base at {c.norm()} is {have} on {s['transcript']}, report says {c.ref}")
            elif c.kind in ("del", "dup") and c.ref:
                n = _span_len(c)
                have = m[idx: idx + (n or len(c.ref))]
                out["checks"]["c_ref"] = "match" if have == c.ref else "mismatch"
                if have != c.ref:
                    out["errors"].append(f"{c.kind} sequence {c.ref} does not match reference {have} on {s['transcript']}")
            else:
                out["checks"]["c_ref"] = "not_applicable"
    # ---- p. reference checks
    if p is not None and p.pos is not None and p.ref:
        bad = []
        for aa, pos in ((p.ref, p.pos), (p.ref2, p.pos2)):
            if aa is None or pos is None:
                continue
            if aa == "*":
                if pos != len(prot) + 1:
                    bad.append(f"stop codon is at {len(prot) + 1}, not {pos}")
            elif pos < 1 or pos > len(prot):
                bad.append(f"protein position {pos} outside 1..{len(prot)}")
            elif prot[pos - 1] != aa:
                bad.append(f"residue {pos} of {s['protein']} is {_aa3(prot[pos - 1])}, report says {_aa3(aa)}")
        out["checks"]["p_ref"] = "mismatch" if bad else "match"
        out["errors"] += bad
    # ---- c. -> p. consistency (CDS substitutions exactly; indels by frame)
    if c is not None and p is not None and c.level == "c" and not c.intronic and c.pos.region == "cds":
        exp = None
        if c.kind == "sub" and c.pos.base <= cds_len:
            k = (c.pos.base - 1) // 3
            codon = m[s["cds_start"] + 3 * k: s["cds_start"] + 3 * k + 3]
            ph = (c.pos.base - 1) % 3
            mut = codon[:ph] + c.alt + codon[ph + 1:]
            ra, aa_alt = CODON.get(codon, "X"), CODON.get(mut, "X")
            if k == 0 and ra == "M" and aa_alt != "M":
                exp = ("start_loss", None, None)
            elif ra == "*" and aa_alt != "*":
                exp = ("ext", k + 1, aa_alt)
            else:
                exp = ("syn" if ra == aa_alt else ("nonsense" if aa_alt == "*" else "missense"), k + 1, aa_alt)
            ok = (p.kind == exp[0] or (exp[0] == "missense" and p.kind == "sub")) and \
                (exp[1] is None or p.pos == exp[1]) and (exp[0] in ("syn", "start_loss", "ext") or p.alt == exp[2])
            if p.kind == "unknown":
                ok = True
            out["checks"]["c_p_consistent"] = bool(ok)
            out["normalized"]["p_expected_from_c"] = (
                f"p.{_aa3(ra)}{k + 1}{'=' if exp[0] == 'syn' else _aa3(aa_alt)}" if exp[0] in ("missense", "nonsense", "syn") else exp[0])
            if not ok:
                out["errors"].append(f"{c.norm()} predicts {out['normalized']['p_expected_from_c']} on "
                                     f"{s['transcript']}, report says {p.fmt(True)}")
        elif c.kind in ("del", "dup", "ins", "delins"):
            n = _span_len(c)
            if n is not None:
                delta = {"del": -n, "dup": n, "ins": len(c.alt), "delins": len(c.alt) - n}[c.kind]
                frameshift = delta % 3 != 0
                ok = (p.kind in ("fs", "nonsense", "unknown")) if frameshift else (p.kind != "fs")
                out["checks"]["c_p_consistent"] = bool(ok)
                if not ok:
                    out["errors"].append(f"{c.norm()} is {'a frameshift' if frameshift else 'in-frame'} "
                                         f"but the report gives {p.fmt(True)}")
    return out


def revcomp(s: str) -> str:
    return s.translate(COMP)[::-1]
