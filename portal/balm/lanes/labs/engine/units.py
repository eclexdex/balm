"""Unit recognition and UCUM normalization (no conversions here: conversions are analyte-specific, see loinc_table)."""
from __future__ import annotations

import re

# normalized key (see unit_key) -> UCUM code
UNIT_MAP: dict[str, str] = {
    # mass concentration
    "mg/dl": "mg/dL", "g/dl": "g/dL", "ug/dl": "ug/dL", "ng/dl": "ng/dL", "pg/dl": "pg/dL", "mg%": "mg/dL",
    "mg/l": "mg/L", "g/l": "g/L", "ug/l": "ug/L", "ng/l": "ng/L",
    "mg/ml": "mg/mL", "ug/ml": "ug/mL", "ng/ml": "ng/mL", "pg/ml": "pg/mL",
    # substance concentration
    "mol/l": "mol/L", "mmol/l": "mmol/L", "umol/l": "umol/L", "nmol/l": "nmol/L", "pmol/l": "pmol/L",
    "meq/l": "meq/L", "mmol/mol": "mmol/mol", "mosm/kg": "mosm/kg",
    # number concentration
    "k/ul": "10*3/uL", "x10e3/ul": "10*3/uL", "x10^3/ul": "10*3/uL", "10^3/ul": "10*3/uL", "10*3/ul": "10*3/uL",
    "x10(3)/ul": "10*3/uL", "10e3/ul": "10*3/uL", "thou/ul": "10*3/uL", "thousand/ul": "10*3/uL",
    "k/mm3": "10*3/uL", "10^3/mm3": "10*3/uL", "x10^3/mm3": "10*3/uL", "x1000/ul": "10*3/uL", "x10e03/ul": "10*3/uL",
    "10^9/l": "10*9/L", "x10^9/l": "10*9/L", "x10e9/l": "10*9/L", "10*9/l": "10*9/L", "x10(9)/l": "10*9/L",
    "10e9/l": "10*9/L", "giga/l": "10*9/L",
    "m/ul": "10*6/uL", "x10e6/ul": "10*6/uL", "x10^6/ul": "10*6/uL", "10^6/ul": "10*6/uL", "10*6/ul": "10*6/uL",
    "x10(6)/ul": "10*6/uL", "mil/ul": "10*6/uL", "million/ul": "10*6/uL", "m/mm3": "10*6/uL", "10^6/mm3": "10*6/uL",
    "10^12/l": "10*12/L", "x10^12/l": "10*12/L", "x10e12/l": "10*12/L", "10*12/l": "10*12/L", "x10(12)/l": "10*12/L",
    "tera/l": "10*12/L",
    "/ul": "/uL", "cells/ul": "/uL", "/mm3": "/uL", "cells/mm3": "/uL", "#/ul": "/uL",
    "/hpf": "/[HPF]", "perhpf": "/[HPF]", "cells/hpf": "/[HPF]", "/lpf": "/[LPF]", "perlpf": "/[LPF]",
    "/100wbc": "/100{WBCs}", "/100wbcs": "/100{WBCs}", "per100wbc": "/100{WBCs}",
    # fractions
    "%": "%", "percent": "%", "%oftotalhgb": "%", "l/l": "L/L",
    # red-cell indices
    "fl": "fL", "pg": "pg",
    # catalytic / arbitrary units
    "u/l": "U/L", "units/l": "U/L", "iu/l": "[IU]/L", "u/ml": "U/mL", "units/ml": "U/mL", "iu/ml": "[IU]/mL",
    "ku/l": "kU/L", "uiu/ml": "u[IU]/mL", "uu/ml": "uU/mL", "miu/l": "m[IU]/L", "miu/ml": "m[IU]/mL",
    # time / ratios
    "sec": "s", "secs": "s", "seconds": "s", "second": "s", "ratio": "{ratio}", "index": "{index}",
    # sedimentation rate (the ESR entry's one unit was missing: every ESR waited for a unit)
    "mm/h": "mm/h", "mm/hr": "mm/h", "mm/hour": "mm/h", "mm/1hr": "mm/h", "mm/1h": "mm/h",
    # renal
    "ml/min/1.73m2": "mL/min/{1.73_m2}", "ml/min/1.73m^2": "mL/min/{1.73_m2}", "ml/min/1.73": "mL/min/{1.73_m2}",
    "ml/min/1.73sqm": "mL/min/{1.73_m2}", "ml/min/1.73_m2": "mL/min/{1.73_m2}", "ml/min/bsa": "mL/min/{1.73_m2}",
    "ml/min/{1.73_m2}": "mL/min/{1.73_m2}", "ml/min/1.73msq": "mL/min/{1.73_m2}", "ml/min": "mL/min",
    "mg/g": "mg/g", "mg/gcreat": "mg/g{creat}", "mg/gcr": "mg/g{creat}", "mg/gcrt": "mg/g{creat}",
    "mg/mgcreat": "mg/mg{creat}", "mg/mg": "mg/mg", "ug/mgcreat": "ug/mg{creat}",
    # D-dimer
    "ug/mlfeu": "ug/mL{FEU}", "mg/lfeu": "mg/L{FEU}", "ng/mlfeu": "ng/mL{FEU}", "ugfeu/ml": "ug/mL{FEU}",
    "ng/mlddu": "ng/mL{DDU}", "ngddu/ml": "ng/mL{DDU}",
    # urine
    "eu/dl": "{EhrlichU}/dL", "ehrlichu/dl": "{EhrlichU}/dL",
    # vitals
    "mmhg": "mm[Hg]", "bpm": "/min", "/min": "/min", "beats/min": "/min", "breaths/min": "/min",
    "°f": "[degF]", "degf": "[degF]", "°c": "Cel", "degc": "Cel",
    "kg": "kg", "lb": "[lb_av]", "lbs": "[lb_av]", "cm": "cm", "kg/m2": "kg/m2", "kg/m^2": "kg/m2",
}

# units that are also common words/letters: only accepted when the resolved analyte expects them
RISKY_UNIT_MAP: dict[str, str] = {"in": "[in_i]", "s": "s"}


_SUPER = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")


def unit_key(raw: str) -> str:
    s = raw.strip()
    if len(s) > 2 and ((s[0] == "(" and s[-1] == ")") or (s[0] == "[" and s[-1] == "]")):
        s = s[1:-1]
    # "10⁹/L", "×10¹²/L", "10³/µL": a power of ten in superscript is "10^9" (other
    # superscripts are plain digits: "m²", "mm³")
    s = re.sub(r"10([⁰¹²³⁴⁵⁶⁷⁸⁹]+)", lambda m: "10^" + m.group(1).translate(_SUPER), s)
    s = s.lower().replace("µ", "u").replace("μ", "u").replace("×", "x").replace("²", "2").replace("³", "3")
    s = s.replace("mcg", "ug").replace("mcl", "ul")
    s = re.sub(r"\s+", "", s)
    return s.rstrip(".,;")


def lookup_unit(raw: str | None) -> str | None:
    if not raw:
        return None
    return UNIT_MAP.get(unit_key(raw))


def match_unit_at(text: str, toks: list, i: int, max_n: int = 4):
    """Longest run of 1..max_n tokens starting at toks[i] that spells a known unit.

    Returns (n_tokens, ucum, start, end) with line-relative offsets, or None.
    """
    for n in range(min(max_n, len(toks) - i), 0, -1):
        s, e = toks[i].s, toks[i + n - 1].e
        raw = text[s:e]
        if n > 1 and re.search(r"\s{2,}", raw):        # never join across layout columns
            continue
        u = lookup_unit(raw)
        if u:
            return n, u, s, e
    return None
