"""balm.lanes.labs.engine.analytes — combined analyte table + ranges + criticals.

Base entries are the RX3-LABS curated LOINC table (143 entries, codes verified
against the NLM index at RX3 build time — see loinc_table.py header).

ADDITIONAL entries below were written for BALM by this seat. LOINC codes there
come from this seat's own knowledge and were NOT machine-verified (no network in
this sandbox), so every one of them ships with confidence=0.55 and
needs_confirm=True until a deploy-time build script re-verifies them (see the
receipt: request to OPS/CORE deploy kit).

Reference ranges: adult default ranges used ONLY when the report itself prints
no range. They are generic textbook-style defaults for the synthetic corpus,
not clinical advice, and carry a `source: "table"` marker everywhere they are
used; report-provided ranges always win.
"""
from __future__ import annotations

from .loinc_table import (
    ENTRIES as _BASE_ENTRIES,
    Analyte,
    _e,
    resolve,
    to_canonical,
    group_entry,
    squash,
    _BENIGN_PAREN_RE,
    _SPEC_SUFFIX_RE,
)

CNT3 = ("10*3/uL", "10*9/L", "/uL")
CNT3_CONV = (("10*9/L", 1.0, 0.0), ("/uL", 0.001, 0.0))

_MEM = dict(confidence=0.55, needs_confirm=True,
            confirm_q="{name}: LOINC {code} is written from memory and not yet "
                       "machine-verified; confirm the code before export.")


def _mem(key, group, loinc, display, aliases, specimen, units, canonical=None,
         conv=(), **kw) -> Analyte:
    m = dict(_MEM)
    m.update(kw)
    if conv and len(conv) == 3 and isinstance(conv[0], str):
        conv = (conv,)  # tolerate a single flat triple
    return _e(key, group, loinc, display, aliases, specimen, units, canonical,
              conv, **m)


ADDITIONAL: list[Analyte] = [
    # ------------------------------------------------------ cardiac / critical care
    _mem("ck", "ck", "2157-6", "Creatine kinase [Enzymatic activity/volume] in Serum or Plasma",
         ["CK", "CPK", "Creatine Kinase", "Creatine Phosphokinase", "CK Total", "Total CK"],
         "serum_plasma", ("U/L",)),
    _mem("trop_i", "trop_i", "10839-9", "Troponin I [Mass/volume] in Serum or Plasma",
         ["Troponin I", "Troponin-I", "TnI", "cTnI", "Troponin I, Serum"], "serum_plasma",
         ("ng/mL", "ug/L", "ng/dL"), "ng/mL", (("ug/L", 1.0, 0.0), ("ng/dL", 0.1, 0.0))),
    _mem("trop_t", "trop_t", "45997-1", "Troponin T [Mass/volume] in Serum or Plasma",
         ["Troponin T", "TnT", "cTnT", "Troponin T, Serum"], "serum_plasma",
         ("ng/mL", "ng/L", "ug/L"), "ng/mL", (("ng/L", 0.001, 0.0), ("ug/L", 1.0, 0.0))),
    _mem("bnp", "bnp", "30934-4", "Natriuretic peptide B [Mass/volume] in Serum or Plasma",
         ["BNP", "B-type Natriuretic Peptide", "Brain Natriuretic Peptide"], "serum_plasma",
         ("pg/mL", "ng/L"), "pg/mL", (("ng/L", 1.0, 0.0))),
    _mem("nt_probnp", "nt_probnp", "33762-6", "Natriuretic peptide.B prohormone N-Terminal [Mass/volume] in Serum or Plasma",
         ["NT-proBNP", "NT ProBNP", "NTproBNP", "N-terminal pro-BNP"], "serum_plasma",
         ("pg/mL", "ng/L"), "pg/mL", (("ng/L", 1.0, 0.0))),
    # ------------------------------------------------------ renal / metabolic extras
    _mem("ca_ion", "ca_ion", "17862-4", "Calcium.ionized [Mass/volume] in Serum or Plasma",
         ["Ionized Calcium", "Calcium, Ionized", "Ca++", "iCa", "Free Calcium"], "serum_plasma",
         ("mg/dL", "mmol/L"), "mg/dL", (("mmol/L", 4.008, 0.0))),
    _mem("cystatin_c", "cystatin_c", "4473-4", "Cystatin C [Mass/volume] in Serum or Plasma",
         ["Cystatin C", "Cystatin-C", "CysC"], "serum_plasma", ("mg/L",)),
    _mem("ammonia", "ammonia", "16121-9", "Ammonia [Mass/volume] in Plasma",
         ["Ammonia", "NH3", "Ammonia, Plasma"], "plasma", ("ug/dL", "umol/L"), "ug/dL",
         (("umol/L", 1.703, 0.0))),
    _mem("lactate_fluid", "lactate_fluid", "16121-9", "placeholder", [], "body", ()),
    # ------------------------------------------------------ endocrine
    _mem("cortisol_am", "cortisol_am", "2143-6", "Cortisol [Mass/volume] in Serum or Plasma",
         ["Cortisol", "Cortisol, AM", "AM Cortisol", "Serum Cortisol"], "serum_plasma",
         ("ug/dL", "nmol/L"), "ug/dL", (("nmol/L", 0.0362, 0.0))),
    _mem("hcg_qual", "hcg_qual", "2116-4", "Choriogonadotropin.beta subunit [Presence] in Serum or Urine",
         ["hCG", "HCG", "Pregnancy Test", "hCG, Qualitative", "Beta hCG Qualitative"],
         "serum_plasma", (), qual=True, unitless=True),
    _mem("hcg_quant", "hcg_quant", "2112-3", "Choriogonadotropin.beta subunit [Mass/volume] in Serum or Plasma",
         ["hCG, Quantitative", "Quantitative hCG", "Beta hCG", "hCG Quant"], "serum_plasma",
         # the UCUM codes units.lookup_unit gives ("mIU/mL" was never matched: unit_incompatible)
         ("m[IU]/mL", "[IU]/L", "U/L"), "[IU]/L", (("m[IU]/mL", 1.0, 0.0), ("U/L", 1.0, 0.0))),
    # ------------------------------------------------------ hematology extras
    _mem("esr", "esr", "4537-7", "Erythrocyte sedimentation rate [Rate] in Blood by Westergren method",
         ["ESR", "Sed Rate", "Sedimentation Rate", "Erythrocyte Sedimentation Rate",
          "ESR, Westergren"], "blood", ("mm/h",)),
    _mem("retic_pct", "retic_pct", "6867-6", "Reticulocytes/100 erythrocytes [Ratio] in Blood by Automated count",
         ["Reticulocyte %", "Retic %", "Reticulocytes, Percent", "Retic Count %"], "blood",
         ("%",)),
    _mem("retic_abs", "retic_abs", "32283-1", "Reticulocytes [#/volume] in Blood by Automated count",
         ["Reticulocyte Count", "Absolute Reticulocyte Count", "Retic Absolute", "ARC",
          "Reticulocytes, Absolute"], "blood", ("10*3/uL", "10*9/L"), "10*3/uL", CNT3_CONV),
    # ------------------------------------------------------ blood gas (arterial)
    _mem("ph_art", "ph_art", "2744-1", "pH of Arterial blood",
         ["pH", "pH, Arterial", "Arterial pH", "pH (art)"], "blood", ("[pH]",), unitless=True),
    _mem("pco2_art", "pco2_art", "2019-8", "Carbon dioxide [Partial pressure] in Arterial blood",
         ["pCO2", "PaCO2", "PCO2, Arterial", "Carbon Dioxide, Partial Pressure"], "blood",
         ("mm[Hg]",)),
    _mem("po2_art", "po2_art", "2703-7", "Oxygen [Partial pressure] in Arterial blood",
         ["pO2", "PaO2", "PO2, Arterial", "Oxygen, Partial Pressure"], "blood", ("mm[Hg]",)),
    _mem("cohb", "cohb", "20564-1", "Carboxyhemoglobin [Moles/volume fraction] in Arterial blood",
         ["Carboxyhemoglobin", "COHb", "Carboxyhemoglobin %", "CO-Hb"], "blood", ("%",)),
    # ------------------------------------------------------ therapeutic drug monitoring
    _mem("acetaminophen", "acetaminophen", "11038-8", "Acetaminophen [Mass/volume] in Serum or Plasma",
         ["Acetaminophen", "Acetaminophen Level", "Paracetamol", "APAP"], "serum_plasma",
         ("ug/mL", "mg/L"), "ug/mL", (("mg/L", 1.0, 0.0))),
    _mem("salicylate", "salicylate", "2598-3", "Salicylate [Mass/volume] in Serum or Plasma",
         ["Salicylate", "Salicylate Level", "Aspirin Level", "ASA Level"], "serum_plasma",
         ("mg/dL",)),
    _mem("ethanol", "ethanol", "5639-0", "Ethanol [Mass/volume] in Serum or Plasma",
         ["Ethanol", "Alcohol", "Blood Alcohol", "Ethanol Level", "ETOH"], "serum_plasma",
         ("mg/dL", "g/dL", "mmol/L"), "mg/dL",
         (("g/dL", 100.0, 0.0), ("mmol/L", 4.61, 0.0))),
    _mem("lithium", "lithium", "14334-7", "Lithium [Moles/volume] in Serum or Plasma",
         ["Lithium", "Lithium Level", "Li"], "serum_plasma", ("mmol/L", "meq/L", "mEq/L"),
         "mmol/L", (("meq/L", 1.0, 0.0))),
    _mem("digoxin", "digoxin", "10555-5", "Digoxin [Mass/volume] in Serum or Plasma",
         ["Digoxin", "Digoxin Level"], "serum_plasma", ("ng/mL", "ug/L"), "ng/mL",
         (("ug/L", 1.0, 0.0))),
    _mem("phenytoin", "phenytoin", "8247-9", "Phenytoin [Mass/volume] in Serum or Plasma",
         ["Phenytoin", "Phenytoin Level", "Dilantin Level", "Dilantin"], "serum_plasma",
         ("ug/mL", "mg/L"), "ug/mL", (("mg/L", 1.0, 0.0))),
    _mem("carbamazepine", "carbamazepine", "15176-3", "Carbamazepine [Mass/volume] in Serum or Plasma",
         ["Carbamazepine", "Carbamazepine Level", "Tegretol Level"], "serum_plasma",
         ("ug/mL", "mg/L"), "ug/mL", (("mg/L", 1.0, 0.0))),
    _mem("valproate", "valproate", "16101-6", "Valproate [Mass/volume] in Serum or Plasma",
         ["Valproate", "Valproic Acid", "Valproic Acid Level", "Depakote Level"],
         "serum_plasma", ("ug/mL", "mg/L"), "ug/mL", (("mg/L", 1.0, 0.0))),
    _mem("theophylline", "theophylline", "14108-4", "Theophylline [Mass/volume] in Serum or Plasma",
         ["Theophylline", "Theophylline Level"], "serum_plasma", ("ug/mL", "mg/L"), "ug/mL",
         (("mg/L", 1.0, 0.0))),
    _mem("vancomycin", "vancomycin", "1812-6", "Vancomycin [Mass/volume] in Serum or Plasma",
         ["Vancomycin", "Vancomycin Level", "Vancomycin Trough", "Vanco Trough", "Vanco"],
         "serum_plasma", ("ug/mL", "mg/L"), "ug/mL", (("mg/L", 1.0, 0.0))),
    _mem("gentamicin", "gentamicin", "1808-4", "Gentamicin [Mass/volume] in Serum or Plasma",
         ["Gentamicin", "Gentamicin Level", "Gentamicin Trough"], "serum_plasma",
         ("ug/mL", "mg/L"), "ug/mL", (("mg/L", 1.0, 0.0))),
    _mem("methotrexate", "methotrexate", "15176-2", "Methotrexate [Mass/volume] in Serum or Plasma",
         ["Methotrexate", "Methotrexate Level", "MTX Level"], "serum_plasma",
         ("umol/L", "ng/mL"), "umol/L", (("ng/mL", 0.0022, 0.0))),
]
ADDITIONAL = [a for a in ADDITIONAL if a.display != "placeholder"]

ALL_ENTRIES: list[Analyte] = list(_BASE_ENTRIES) + list(ADDITIONAL)

# ---------------------------------------------------------------- lookup indexes
ALIAS_INDEX: dict[str, list[Analyte]] = {}
for _a in ALL_ENTRIES:
    for _al in _a.aliases:
        _lst = ALIAS_INDEX.setdefault(squash(_al), [])
        if _a not in _lst:
            _lst.append(_a)
BY_KEY = {a.key: a for a in ALL_ENTRIES}

# The names a Spanish-language report prints for common tests (the same tests and codes; a
# report in Spanish was refused as "not a lab report", bug hunt 24 November). squash()
# folds accents, so "Triglicéridos" and "Trigliceridos" are one name. Listed in the order
# the English name lists its entries, so the unit and the section choose as they do there.
SPANISH_ALIASES: dict[str, tuple] = {
    "Glucosa": ("glu", "glu_molar", "ua_glu"), "Glucosa en suero": ("glu", "glu_molar"),
    "Glucosa en ayunas": ("glu_fast",), "Nitrógeno ureico": ("bun",), "Nitrógeno ureico (BUN)": ("bun",),
    "Nitrógeno ureico en sangre": ("bun",), "Creatinina": ("creat", "creat_molar", "creat_urine"),
    "Sodio": ("na",), "Potasio": ("k",), "Cloro": ("cl",), "Cloruro": ("cl",),
    "Calcio": ("ca", "ca_molar"), "Magnesio": ("mg", "mg_molar"), "Fósforo": ("phos", "phos_molar"),
    "Ácido úrico": ("urate", "urate_molar"), "Proteínas totales": ("tp",), "Albúmina": ("alb",),
    "Bilirrubina total": ("tbili", "tbili_molar"), "Fosfatasa alcalina": ("alp",),
    "TGO": ("ast",), "TGP": ("alt",),
    "Colesterol total": ("chol", "chol_molar"), "Colesterol": ("chol", "chol_molar"),
    "Colesterol HDL": ("hdl",), "Colesterol LDL": ("ldl_unspec",), "Triglicéridos": ("trig",),
    "Hemoglobina": ("hgb", "hgb_molar"), "Hematocrito": ("hct",),
    "Leucocitos": ("wbc", "ua_le", "ua_wbc"), "Eritrocitos": ("rbc", "ua_rbc"), "Plaquetas": ("plt",),
    "Hemoglobina glicosilada": ("a1c", "a1c_ifcc"), "Hemoglobina glucosilada": ("a1c", "a1c_ifcc"),
    "Hierro": ("iron", "iron_molar"), "Ferritina": ("ferritin",), "Vitamina B12": ("b12",),
    "Tirotropina": ("tsh",), "T4 libre": ("ft4", "ft4_molar"),
}
for _name, _keys in SPANISH_ALIASES.items():
    _lst = ALIAS_INDEX.setdefault(squash(_name), [])
    for _k in _keys:
        if BY_KEY[_k] not in _lst:
            _lst.append(BY_KEY[_k])


def _plus_key(label: str) -> str:
    """squash() drops "+", so "Ca++" (ionized calcium) became "ca", total calcium's alias."""
    return squash(label.replace("+", " plus "))


# aliases spelled with "+", looked up before the plain ones ("K+" is not among them: it
# finds nothing here and is potassium as before)
PLUS_INDEX: dict[str, list[Analyte]] = {}
for _a in ALL_ENTRIES:
    for _al in _a.aliases:
        if "+" in _al:
            _lst = PLUS_INDEX.setdefault(_plus_key(_al), [])
            if _a not in _lst:
                _lst.append(_a)


def lookup_alias(label_clean: str, specimen: str | None = None) -> list[Analyte]:
    """The table entries a printed label can name. `specimen`: the specimen the report's
    section names ("urine", "blood", ...; normalize.prepare passes the row's). An entry added
    for BALM that shares a label with the base table (a blood-gas "pH" beside the urine "pH")
    is a candidate only when the section names a specimen; resolve() then picks by it. With
    no section the base table's answer stands, as before."""
    from .loinc_table import lookup_alias as _base_lookup
    if "+" in label_clean:
        c = PLUS_INDEX.get(_plus_key(label_clean))
        if c:
            return list(c)
    c = _base_lookup(label_clean)
    if c:
        out = [BY_KEY.get(a.key, a) for a in c]
        if specimen is not None:
            for a in ALIAS_INDEX.get(squash(label_clean), []):
                if a not in out:
                    out.append(a)
        return out
    key = squash(label_clean)
    c = ALIAS_INDEX.get(key)
    if c:
        return list(c)
    m = _BENIGN_PAREN_RE.search(label_clean)
    if m and len(label_clean[:m.start()].strip()) >= 2:
        c = ALIAS_INDEX.get(squash(label_clean[:m.start()]))
        if c:
            return list(c)
    return []


def lookup_alias_fuzzy(label_clean: str) -> list[Analyte]:
    from .loinc_table import deconfuse
    for variant in (deconfuse(label_clean), deconfuse(label_clean).replace("rn", "m")):
        if variant != label_clean:
            c = lookup_alias(variant)
            if c:
                return c
    return []


def n_entries() -> int:
    return len(ALL_ENTRIES)


# ------------------------------------------------------- default reference ranges
# Adult generic defaults, synthetic-corpus calibration (NOT clinical advice).
# Report-provided ranges always take precedence (see normalize.py).
# sex: "M" | "F" | None (None = both). age applies when age_years >= 18.
# Range fields are in the GROUP CANONICAL unit of the analyte entry.
RANGES: dict[str, list[dict]] = {
    # key: [{sex, age_min, age_max, low, high, text}]
    "wbc": [{"sex": None, "low": 4.5, "high": 11.0}],
    "rbc": [{"sex": "M", "low": 4.5, "high": 5.9}, {"sex": "F", "low": 4.1, "high": 5.1}],
    "hgb": [{"sex": "M", "low": 13.5, "high": 17.5}, {"sex": "F", "low": 12.0, "high": 15.5}],
    "hct": [{"sex": "M", "low": 41.0, "high": 53.0}, {"sex": "F", "low": 36.0, "high": 46.0}],
    "mcv": [{"sex": None, "low": 80.0, "high": 100.0}],
    "mch": [{"sex": None, "low": 27.0, "high": 33.0}],
    "mchc": [{"sex": None, "low": 32.0, "high": 36.0}],
    "rdw_cv": [{"sex": None, "low": 11.5, "high": 14.5}],
    "plt": [{"sex": None, "low": 150.0, "high": 400.0}],
    "mpv": [{"sex": None, "low": 7.5, "high": 11.5}],
    "neut_pct": [{"sex": None, "low": 40.0, "high": 75.0}],
    "lymph_pct": [{"sex": None, "low": 20.0, "high": 45.0}],
    "mono_pct": [{"sex": None, "low": 2.0, "high": 10.0}],
    "eos_pct": [{"sex": None, "low": 1.0, "high": 6.0}],
    "baso_pct": [{"sex": None, "low": 0.0, "high": 2.0}],
    "glu_serum": [{"sex": None, "low": 70.0, "high": 99.0}],
    "glu_fasting": [{"sex": None, "low": 70.0, "high": 99.0}],
    "bun": [{"sex": None, "low": 7.0, "high": 20.0}],
    "creat_serum": [{"sex": "M", "low": 0.74, "high": 1.35}, {"sex": "F", "low": 0.59, "high": 1.04}],
    "na": [{"sex": None, "low": 135.0, "high": 145.0}],
    "k": [{"sex": None, "low": 3.5, "high": 5.1}],
    "cl": [{"sex": None, "low": 98.0, "high": 107.0}],
    "co2": [{"sex": None, "low": 22.0, "high": 29.0}],
    "ca": [{"sex": None, "low": 8.6, "high": 10.3}],
    "ca_ion": [{"sex": None, "low": 4.5, "high": 5.3}],
    "tp": [{"sex": None, "low": 6.4, "high": 8.3}],
    "alb": [{"sex": None, "low": 3.5, "high": 5.2}],
    "tbili": [{"sex": None, "low": 0.2, "high": 1.2}],
    "dbili": [{"sex": None, "low": 0.0, "high": 0.3}],
    "alp": [{"sex": None, "low": 40.0, "high": 130.0}],
    "alt": [{"sex": None, "low": 7.0, "high": 56.0}],
    "ast": [{"sex": None, "low": 10.0, "high": 40.0}],
    "ggt": [{"sex": None, "low": 8.0, "high": 61.0}],
    "chol": [{"sex": None, "low": 0.0, "high": 200.0}],
    "trig": [{"sex": None, "low": 0.0, "high": 150.0}],
    "hdl": [{"sex": "M", "low": 40.0, "high": None}, {"sex": "F", "low": 50.0, "high": None}],
    "ldl": [{"sex": None, "low": 0.0, "high": 100.0}],
    "tsh": [{"sex": None, "low": 0.45, "high": 4.50}],
    "ft4": [{"sex": None, "low": 0.82, "high": 1.77}],
    "a1c": [{"sex": None, "low": 4.0, "high": 5.6}],
    "urate": [{"sex": "M", "low": 3.5, "high": 7.2}, {"sex": "F", "low": 2.6, "high": 6.0}],
    "ferritin": [{"sex": "M", "low": 30.0, "high": 400.0}, {"sex": "F", "low": 13.0, "high": 150.0}],
    "crp": [{"sex": None, "low": 0.0, "high": 8.0}],
    "hscrp": [{"sex": None, "low": 0.0, "high": 1.0}],
    "vitd": [{"sex": None, "low": 30.0, "high": 100.0}],
    "b12": [{"sex": None, "low": 200.0, "high": 900.0}],
    "folate": [{"sex": None, "low": 3.0, "high": 20.0}],
    "trop_i": [{"sex": None, "low": 0.0, "high": 0.04}],
    "trop_t": [{"sex": None, "low": 0.0, "high": 0.01}],
    "bnp": [{"sex": None, "low": 0.0, "high": 100.0}],
    "nt_probnp": [{"sex": None, "low": 0.0, "high": 125.0}],
    "ck": [{"sex": "M", "low": 39.0, "high": 308.0}, {"sex": "F", "low": 26.0, "high": 192.0}],
    "esr": [{"sex": "M", "low": 0.0, "high": 20.0}, {"sex": "F", "low": 0.0, "high": 30.0}],
    "ph_art": [{"sex": None, "low": 7.35, "high": 7.45}],
    "pco2_art": [{"sex": None, "low": 35.0, "high": 45.0}],
    "po2_art": [{"sex": None, "low": 80.0, "high": 100.0}],
    "lithium": [{"sex": None, "low": 0.6, "high": 1.2}],
    "digoxin": [{"sex": None, "low": 0.5, "high": 2.0}],
    "phenytoin": [{"sex": None, "low": 10.0, "high": 20.0}],
    "carbamazepine": [{"sex": None, "low": 4.0, "high": 12.0}],
    "valproate": [{"sex": None, "low": 50.0, "high": 100.0}],
    "theophylline": [{"sex": None, "low": 10.0, "high": 20.0}],
    "vancomycin": [{"sex": None, "low": 10.0, "high": 20.0}],
    "cortisol_am": [{"sex": None, "low": 6.2, "high": 19.4}],
}

# group -> (crit_low, crit_high) in the group canonical unit; values at or
# beyond a bound (strictly beyond for the bound itself, see normalize.flag_of)
# are marked critical. Synthetic-corpus calibration, not clinical advice.
CRITICALS: dict[str, tuple[float | None, float | None]] = {
    "glu_serum": (50.0, 400.0),
    "glu_fasting": (50.0, 400.0),
    "na": (120.0, 160.0),
    "k": (2.8, 6.2),
    "ca": (6.5, 12.5),
    "ca_ion": (3.5, 6.5),
    "mg": (1.0, 4.7),
    "phos": (1.0, 8.9),
    "hgb": (7.0, 20.0),
    "plt": (50.0, 1000.0),
    "wbc": (2.0, 30.0),
    # 0.5 x10*3/uL (the group's canonical unit) is 500 cells/uL. The bound was
    # written as 500, in cells/uL, which marked every normal count critical.
    "neut_abs": (0.5, None),
    "tbili": (None, 15.0),
    "ammonia": (None, 100.0),
    "ethanol": (None, 300.0),
    "acetaminophen": (None, 150.0),
    "salicylate": (None, 60.0),
    "lithium": (None, 1.5),
    "digoxin": (None, 2.5),
    "trop_i": (None, 0.5),
    "trop_t": (None, 0.1),
    "ph_art": (7.2, 7.6),
    "pco2_art": (25.0, 60.0),
    "po2_art": (50.0, None),
    "lactate": (None, 4.0),
}


def table_range(group: str, sex: str | None, age_years: int | None) -> dict | None:
    """Default range for an analyte group by sex/age (adult). None when unknown."""
    rows = RANGES.get(group)
    if not rows:
        return None
    adult = age_years is None or age_years >= 18
    for r in rows:
        if not adult and r.get("age_min") is None and r.get("age_max") is not None:
            continue
        if r.get("sex") in (None, sex):
            return {"low": r.get("low"), "high": r.get("high"),
                    "text": _range_text(r.get("low"), r.get("high")),
                    "source": "table"}
    return None


def _range_text(low, high) -> str | None:
    if low is None and high is None:
        return None
    def f(v):
        return f"{v:g}"
    if low is None:
        return f"< {f(high)}"
    if high is None:
        return f"> {f(low)}"
    return f"{f(low)} - {f(high)}"


def critical_of(group: str) -> tuple[float | None, float | None]:
    return CRITICALS.get(group, (None, None))


# panel assignment for page grouping (analyte key -> panel label)
PANEL_OF_CATEGORY = {
    "cbc": "Complete Blood Count",
    "chemistry": "Metabolic Panel",
    "lipid": "Lipid Panel",
    "thyroid": "Thyroid",
    "urine": "Urinalysis",
    "iron": "Iron Studies",
    "cardiac": "Cardiac & Critical",
    "coag": "Coagulation",
    "tdm": "Drug Levels",
    "gas": "Blood Gas",
    "tumor": "Tumor Markers",
    "endocrine": "Endocrine",
    "vitamin": "Vitamins",
    "serology": "Serology",
    "vitals": "Vitals",
}

_PANEL_OVERRIDES = {
    # common groups -> panel bucket keys
    "a1c": "chemistry", "tsh": "thyroid", "ft4": "thyroid", "ft3": "thyroid", "t4": "thyroid",
    "chol": "lipid", "ldl": "lipid", "hdl": "lipid", "trig": "lipid", "nonhdl": "lipid",
    "ua_ph": "urine", "ua_glu": "urine", "ua_prot": "urine", "ua_blood": "urine",
    "ua_ket": "urine", "ua_nitrite": "urine", "ua_le": "urine", "ua_sg": "urine",
    "trop_i": "cardiac", "trop_t": "cardiac", "bnp": "cardiac", "nt_probnp": "cardiac",
    "ck": "cardiac", "ddimer_feu": "cardiac", "ddimer_ddu": "cardiac",
    "inr": "coag", "pt": "coag", "aptt": "coag", "fib": "coag",
    "ph_art": "gas", "pco2_art": "gas", "po2_art": "gas", "lactate": "gas", "cohb": "gas",
    "acetaminophen": "tdm", "salicylate": "tdm", "ethanol": "tdm", "lithium": "tdm",
    "digoxin": "tdm", "phenytoin": "tdm", "carbamazepine": "tdm", "valproate": "tdm",
    "theophylline": "tdm", "vancomycin": "tdm", "gentamicin": "tdm", "methotrexate": "tdm",
    "cea": "tumor", "afp": "tumor", "psa": "tumor", "ca125": "tumor", "ca153": "tumor",
    "ca199": "tumor", "ca2729": "tumor",
    "cortisol_am": "endocrine", "hcg_qual": "endocrine", "hcg_quant": "endocrine",
    "vitd": "vitamin", "b12": "vitamin", "folate": "vitamin",
    "fer": "iron", "ferritin": "iron", "iron": "iron", "tibc": "iron", "transferrin": "iron", "tsat": "iron",
    "hr": "vitals", "bp": "vitals", "spo2": "vitals", "temp": "vitals", "rr": "vitals",
    "weight": "vitals", "height": "vitals", "bmi": "vitals",
}


def panel_of(entry: Analyte | None) -> str:
    """Panel bucket label for grouping on the page."""
    if entry is None:
        return "Other"
    key = entry.group
    if key in _PANEL_OVERRIDES:
        cat = _PANEL_OVERRIDES[key]
    else:
        cat = "chemistry"
        # heuristics over specimen/category for the long tail
        if entry.specimen == "urine":
            cat = "urine"
        elif entry.category == "vital":
            cat = "vitals"
        elif key.startswith("ua_"):
            cat = "urine"
        elif key in ("wbc", "rbc", "hgb", "hct", "mcv", "mch", "mchc", "rdw_cv", "rdw_sd",
                     "plt", "mpv", "nrbc", "esr", "retic_pct", "retic_abs") or key.endswith("_pct") \
                or key.endswith("_abs"):
            cat = "cbc"
    return PANEL_OF_CATEGORY.get(cat, "Other")
