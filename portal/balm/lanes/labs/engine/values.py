"""Value, flag and reference-range grammar for printed lab results (deterministic, no guessing)."""
from __future__ import annotations

import re

# a number as printed: 1,250 / 4.3 / .5 / 5.0E3 (a viral load in E-notation was skipped,
# and the range bound printed after it taken as the value)
NUM = r"(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d{1,2})?"
_CMP = r"<=|>=|=<|=>|<|>|≤|≥"
COMPARATORS = {"<": "<", ">": ">", "<=": "<=", ">=": ">=", "≤": "<=", "≥": ">=", "=<": "<=", "=>": ">="}
# (a space may follow the sign: the model writes "< 0.01" as the report prints it)
VALUE_RE = re.compile(rf"^(?P<cmp>{_CMP})?\s*(?P<num>[+-]?(?:{NUM}))(?P<flag>HH|LL|H|L|A|\*|!)?$")
NUM_ONLY_RE = re.compile(rf"^[+-]?(?:{NUM})$")
DECIMAL_COMMA_RE = re.compile(r"^(?P<cmp><=|>=|<|>)?(?P<num>\d+,\d{1,2})$")
RANGE_VALUE_RE = re.compile(rf"^(?P<lo>{NUM})-(?P<hi>{NUM})$")
RATIO_RE = re.compile(r"^1:\d{1,5}$")
BP_RE = re.compile(r"^(?P<sys>\d{2,3})/(?P<dia>\d{2,3})$")
VALUE_UNIT_RE = re.compile(rf"^(?P<cmp>{_CMP})?(?P<num>{NUM})(?P<unit>[A-Za-zµμ%/][A-Za-z0-9µμ%/^*().{{}}_]*)$")

FLAG_LETTERS = {"H": "H", "L": "L", "HH": "HH", "LL": "LL", "A": "A", "AA": "AA", "N": "N", "CH": "HH", "CL": "LL",
                "H!": "HH", "L!": "LL", "!H": "HH", "!L": "LL", "H*": "H", "L*": "L", "*H": "H", "*L": "L",
                "↑": "H", "↓": "L", "C": "C?"}
FLAG_WORDS = {"HIGH": "H", "LOW": "L", "ABN": "A", "ABNORMAL": "A", "CRIT": "critical", "CRITICAL": "critical",
              "PANIC": "critical", "ALTO": "H", "BAJO": "L"}  # (a Spanish report's Alto / Bajo)

QUAL_PHRASES = [
    "not detected", "none detected", "none seen", "non-reactive", "nonreactive", "not reactive", "negative",
    "positive", "detected", "reactive", "equivocal", "indeterminate", "inconclusive", "trace", "small", "moderate",
    "large", "few", "rare", "many", "occasional", "present", "absent", "normal", "abnormal", "neg", "pos", "clear",
    "slightly cloudy", "cloudy", "turbid", "hazy", "yellow", "light yellow", "dark yellow", "pale yellow", "straw",
    "amber", "colorless", "orange", "red", "brown", "1+", "2+", "3+", "4+", "trace lysed", "trace intact",
    "slightly hazy", "moderate amount", "small amount",
]
STATUS_PHRASES = {
    "cancelled": "cancelled", "canceled": "cancelled", "test not performed": "cancelled", "not performed": "cancelled",
    "tnp": "cancelled", "qns": "cancelled", "quantity not sufficient": "cancelled", "specimen rejected": "cancelled",
    "see note": "see_note", "see comment": "see_note", "see below": "see_note", "see report": "see_note",
    "see notes": "see_note", "pending": "pending", "in process": "pending", "to follow": "pending",
}
BLANK_CELLS = {"--", "-", "—", "–", "---", "n/a", "N/A", "...", "·"}

_QUAL = sorted(((p.split(), p) for p in QUAL_PHRASES), key=lambda x: -len(x[0]))
_STATUS = sorted(((p.split(), v, p) for p, v in STATUS_PHRASES.items()), key=lambda x: -len(x[0]))


def to_number(s: str) -> float:
    return float(s.replace(",", ""))


def decimals(raw: str) -> int:
    m = re.search(r"\.(\d+)", raw)
    if not m:
        m = DECIMAL_COMMA_RE.match(raw.strip())
        return len(m.group("num").split(",")[1]) if m else 0
    return len(m.group(1))


# a decimal comma inside a range ("3,5 - 5,1", "< 5,0"), read as a point; "1,000" is left alone
_RANGE_COMMA_RE = re.compile(r"(?<![\d,])(\d+),(\d{1,2})(?![\d,])")


def parse_flag(tok: str) -> str | None:
    t = tok.strip().rstrip(",;")
    if len(t) >= 3 and ((t[0] == "(" and t[-1] == ")") or (t[0] == "[" and t[-1] == "]")):
        t = t[1:-1].strip()
    if t in FLAG_LETTERS:
        return FLAG_LETTERS[t]
    if t[:1].isupper() and t.upper() in FLAG_WORDS:
        return FLAG_WORDS[t.upper()]
    return None


def _norm_tok(t: str) -> str:
    return t.lower().strip(".,;:()[]")


def match_phrase(toks: list, i: int, kind: str = "qual"):
    """Longest qualitative/status phrase starting at toks[i]. Returns (n_tokens, phrase, status) or None."""
    words = [_norm_tok(t.text) for t in toks[i:i + 3]]
    table = _QUAL if kind == "qual" else _STATUS
    for entry in table:
        parts = entry[0]
        if words[:len(parts)] == parts:
            if kind == "qual":
                return len(parts), entry[1], None
            return len(parts), entry[2], entry[1]
    return None


# ------------------------------------------------------------------ reference ranges
RANGE_IV_RE = re.compile(rf"(?<![\d.])(?P<lo>-?(?:{NUM}))\s*(?:-|–|—|\bto\b)\s*(?P<hi>(?:{NUM}))(?![\d.])", re.I)
RANGE_1S_RE = re.compile(rf"(?P<cmp>>\s*or\s*=|<\s*or\s*=|<=|>=|=<|=>|<|>|≤|≥|less than|greater than|up to)\s*"
                         rf"(?P<v>(?:{NUM}))", re.I)
QUAL_RANGE_RE = re.compile(r"(?i)^(negative|neg|not detected|none detected|none seen|nonreactive|non-reactive|"
                           r"not reactive|normal|clear|yellow|straw|pale yellow|light yellow|absent|none|"
                           r"not estab\.?|not established|<1\+|trace|rare|few|colorless)\b")


def parse_range(raw: str) -> tuple[dict, bool]:
    """Return (reference_range dict, ok). low/high only when exactly one interval is printed."""
    t = raw.strip()
    tt = _RANGE_COMMA_RE.sub(r"\1.\2", t.strip("()[]").strip())
    ivs = list(RANGE_IV_RE.finditer(tt))
    ones = [m for m in RANGE_1S_RE.finditer(tt) if not any(iv.start() <= m.start() < iv.end() for iv in ivs)]
    low = high = None
    n = len(ivs) + len(ones)
    if n == 1:
        if ivs:
            low, high = to_number(ivs[0].group("lo")), to_number(ivs[0].group("hi"))
        else:
            c = re.sub(r"\s+", "", ones[0].group("cmp").lower())
            v = to_number(ones[0].group("v"))
            if c in ("<", "<=", "=<", "≤", "lessthan", "upto", "<or="):
                high = v
            else:
                low = v
    qual = bool(QUAL_RANGE_RE.match(tt))
    letters = re.sub(r"(?i)\bto\b", "", tt)
    text = t if (n != 1 or re.search(r"[A-Za-z]", letters)) else None
    ok = n >= 1 or qual
    return {"raw": t, "low": low, "high": high, "text": text}, ok
