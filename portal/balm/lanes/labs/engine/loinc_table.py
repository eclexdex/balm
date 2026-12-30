"""Curated local LOINC table for RX3-LABS.

LOINC codes and names are from LOINC (https://loinc.org), (c) Regenstrief Institute, Inc., used under the LOINC
license (free; attribution notice required). Long common names were checked at build time against the NLM Clinical
Tables LOINC index by tools/verify_loinc.py -> data/loinc_verified.json (runtime reads only the local file).

Entries are keyed per (analyte, property/unit family, specimen): the LOINC chosen for a printed row depends on the
printed label AND the printed unit AND the specimen context. `group` ties unit variants of one measured quantity
together for trending; `conv` lists ANALYTE-SPECIFIC conversions to the group's canonical unit: {ucum: (factor, offset)}.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

# Adapted into balm.lanes.labs from the RX3-LABS reference lane (read-only reuse
# per CONTRACT §10). Codes/names © Regenstrief Institute, used under the LOINC
# license; the RX3 receipt states these 143 codes were verified against the NLM
# index at that lane's build time. This copy runs fully offline.

LOINC_SYSTEM = "http://loinc.org"


@dataclass(frozen=True)
class Analyte:
    key: str
    group: str
    loinc: str
    display: str
    aliases: tuple
    specimen: str                 # blood | serum_plasma | plasma | urine | body
    units: tuple                  # allowed UCUM codes (empty = unitless analyte)
    canonical: str | None
    conv: tuple                   # ((ucum, factor, offset), ...) -> canonical
    confidence: float = 0.95
    needs_confirm: bool = False   # mapping inherently under-specified (method/equation not printed)
    category: str = "lab"
    qual: bool = False            # qualitative results allowed
    range_value: bool = False     # values like "0-2" allowed (urine sediment)
    unitless: bool = False
    confirm_q: str | None = None  # plain-language question when needs_confirm


def _e(key, group, loinc, display, aliases, specimen, units, canonical=None, conv=(), **kw) -> Analyte:
    if canonical is None and units:
        canonical = units[0]
    return Analyte(key, group, loinc, display, tuple(aliases), specimen, tuple(units), canonical,
                   tuple(conv), **kw)


CNT3 = ("10*3/uL", "10*9/L", "/uL")
CNT3_CONV = (("10*9/L", 1.0, 0.0), ("/uL", 0.001, 0.0))
ENZ = ("U/L", "[IU]/L")
ENZ_CONV = (("[IU]/L", 1.0, 0.0),)
LYTE = ("mmol/L", "meq/L")
LYTE_CONV = (("meq/L", 1.0, 0.0),)
EGFR_U = ("mL/min/{1.73_m2}",)


def _diff(cell, pct_code, pct_disp, abs_code, abs_disp, names, pct_extra=(), abs_extra=()):
    pct_aliases = [f"{n} %" for n in names] + [f"% {n}" for n in names] + [f"{n} percent" for n in names] + \
                  [f"{n} relative" for n in names] + [f"{n} (%)" for n in names] + list(names) + list(pct_extra)
    abs_aliases = [f"{n} absolute" for n in names] + [f"absolute {n}" for n in names] + [f"{n} abs" for n in names] + \
                  [f"abs {n}" for n in names] + [f"{n} #" for n in names] + [f"{n} (absolute)" for n in names] + \
                  [f"{n} count" for n in names] + list(names) + list(abs_extra)
    return [
        _e(f"{cell}_pct", f"{cell}_pct", pct_code, pct_disp, pct_aliases, "blood", ("%",)),
        _e(f"{cell}_abs", f"{cell}_abs", abs_code, abs_disp, abs_aliases, "blood", CNT3, "10*3/uL", CNT3_CONV),
    ]


ENTRIES: list[Analyte] = [
    # ------------------------------------------------------------------ CBC
    _e("wbc", "wbc", "6690-2", "Leukocytes [#/volume] in Blood by Automated count",
       ["WBC", "White Blood Cell Count", "White Blood Cells", "WBC Count", "Leukocytes", "Leukocyte Count",
        "White Count", "White Cell Count", "Total WBC", "WBC (White Blood Cell Count)"], "blood", CNT3, "10*3/uL",
       CNT3_CONV),
    _e("rbc", "rbc", "789-8", "Erythrocytes [#/volume] in Blood by Automated count",
       ["RBC", "Red Blood Cell Count", "Red Blood Cells", "RBC Count", "Erythrocytes", "Erythrocyte Count",
        "Red Cell Count"], "blood", ("10*6/uL", "10*12/L"), "10*6/uL", (("10*12/L", 1.0, 0.0),)),
    _e("hgb", "hgb", "718-7", "Hemoglobin [Mass/volume] in Blood",
       ["Hemoglobin", "Hgb", "Hb", "Haemoglobin", "HGB"], "blood", ("g/dL", "g/L"), "g/dL",
       (("g/L", 0.1, 0.0),)),
    _e("hgb_molar", "hgb", "59260-0", "Hemoglobin [Moles/volume] in Blood",
       ["Hemoglobin", "Hgb", "Hb", "Haemoglobin"], "blood", ("mmol/L",), "g/dL", (("mmol/L", 1.6114, 0.0),)),
    _e("hct", "hct", "4544-3", "Hematocrit [Volume Fraction] of Blood by Automated count",
       ["Hematocrit", "Hct", "Haematocrit", "PCV"], "blood", ("%", "L/L"), "%", (("L/L", 100.0, 0.0),)),
    _e("mcv", "mcv", "787-2", "MCV [Entitic volume] by Automated count",
       ["MCV", "Mean Corpuscular Volume", "Mean Cell Volume"], "blood", ("fL",)),
    _e("mch", "mch", "785-6", "MCH [Entitic mass] by Automated count",
       ["MCH", "Mean Corpuscular Hemoglobin", "Mean Cell Hemoglobin"], "blood", ("pg",)),
    _e("mchc", "mchc", "786-4", "MCHC [Mass/volume] by Automated count",
       ["MCHC", "Mean Corpuscular Hemoglobin Concentration", "Mean Cell Hemoglobin Concentration"], "blood",
       ("g/dL", "g/L"), "g/dL", (("g/L", 0.1, 0.0),)),
    _e("rdw_cv", "rdw_cv", "788-0", "Erythrocyte distribution width [Ratio] by Automated count",
       ["RDW", "RDW-CV", "RDW CV", "Red Cell Distribution Width", "Red Cell Dist Width",
        "Red Blood Cell Distribution Width", "RBC Distribution Width"], "blood", ("%",)),
    _e("rdw_sd", "rdw_sd", "21000-5", "Erythrocyte distribution width [Entitic volume] by Automated count",
       ["RDW-SD", "RDW SD", "RDW"], "blood", ("fL",), confidence=0.6, needs_confirm=True,
       confirm_q="'{name}' (RDW-SD, fL) maps to LOINC 21000-5, which is deprecated. Please confirm the code."),
    _e("plt", "plt", "777-3", "Platelets [#/volume] in Blood by Automated count",
       ["Platelets", "Platelet Count", "PLT", "Plt Count", "Platelet", "PLT Count", "Platelet Ct"], "blood", CNT3,
       "10*3/uL", CNT3_CONV),
    _e("mpv", "mpv", "32623-1", "Platelet mean volume [Entitic volume] in Blood by Automated count",
       ["MPV", "Mean Platelet Volume"], "blood", ("fL",)),
    *_diff("neut", "770-8", "Neutrophils/100 leukocytes in Blood by Automated count",
           "751-8", "Neutrophils [#/volume] in Blood by Automated count",
           ["Neutrophils", "Neutrophil", "Neut", "Neutro", "Polys"], abs_extra=["ANC", "Absolute Neutrophil Count"]),
    *_diff("lymph", "736-9", "Lymphocytes/100 leukocytes in Blood by Automated count",
           "731-0", "Lymphocytes [#/volume] in Blood by Automated count",
           ["Lymphocytes", "Lymphocyte", "Lymphs", "Lymph"], abs_extra=["ALC", "Absolute Lymphocyte Count"]),
    *_diff("mono", "5905-5", "Monocytes/100 leukocytes in Blood by Automated count",
           "742-7", "Monocytes [#/volume] in Blood by Automated count",
           ["Monocytes", "Monocyte", "Monos", "Mono"]),
    *_diff("eos", "713-8", "Eosinophils/100 leukocytes in Blood by Automated count",
           "711-2", "Eosinophils [#/volume] in Blood by Automated count",
           ["Eosinophils", "Eosinophil", "Eos", "Eosin"]),
    *_diff("baso", "706-2", "Basophils/100 leukocytes in Blood by Automated count",
           "704-7", "Basophils [#/volume] in Blood by Automated count",
           ["Basophils", "Basophil", "Basos", "Baso"]),
    *_diff("ig", "71695-1", "Immature granulocytes/100 leukocytes in Blood by Automated count",
           "53115-2", "Immature granulocytes [#/volume] in Blood by Automated count",
           ["Immature Granulocytes", "Immature Grans", "Immature Gran", "IG", "Imm Gran"]),
    _e("nrbc", "nrbc", "58413-6", "Nucleated erythrocytes/100 leukocytes [Ratio] in Blood by Automated count",
       ["NRBC", "nRBC", "Nucleated RBC", "Nucleated RBCs", "NRBC %", "Nucleated Red Blood Cells"], "blood",
       ("/100{WBCs}", "%"), "/100{WBCs}", (("%", 1.0, 0.0),)),
    # ------------------------------------------------------------------ chemistry (CMP / BMP)
    _e("glu", "glu_serum", "2345-7", "Glucose [Mass/volume] in Serum or Plasma",
       ["Glucose", "Glucose Level", "Glucose, Serum", "Serum Glucose", "Glucose Random", "Glucose, Random", "GLU"],
       "serum_plasma", ("mg/dL",), "mg/dL"),
    _e("glu_molar", "glu_serum", "14749-6", "Glucose [Moles/volume] in Serum or Plasma",
       ["Glucose", "Glucose Level", "Glucose, Serum", "Serum Glucose", "Glucose Random", "GLU"], "serum_plasma",
       ("mmol/L",), "mg/dL", (("mmol/L", 18.016, 0.0),)),
    _e("glu_fast", "glu_fasting", "1558-6", "Fasting glucose [Mass/volume] in Serum or Plasma",
       ["Glucose, Fasting", "Fasting Glucose", "Glucose Fasting", "Fasting Blood Glucose"], "serum_plasma",
       ("mg/dL",), "mg/dL"),
    _e("bun", "bun", "3094-0", "Urea nitrogen [Mass/volume] in Serum or Plasma",
       ["BUN", "Urea Nitrogen", "Urea Nitrogen (BUN)", "Blood Urea Nitrogen", "Urea Nitrogen, Blood", "UN",
        "BUN (Urea Nitrogen)"], "serum_plasma", ("mg/dL",)),
    _e("creat", "creat_serum", "2160-0", "Creatinine [Mass/volume] in Serum or Plasma",
       ["Creatinine", "Creat", "Creatinine, Serum", "Serum Creatinine", "CREA", "Cr", "Creatinine Level"],
       "serum_plasma", ("mg/dL",), "mg/dL"),
    _e("creat_molar", "creat_serum", "14682-9", "Creatinine [Moles/volume] in Serum or Plasma",
       ["Creatinine", "Creat", "Creatinine, Serum", "Serum Creatinine", "CREA", "Cr"], "serum_plasma",
       ("umol/L",), "mg/dL", (("umol/L", 1 / 88.4, 0.0),)),
    _e("creat_urine", "creat_urine", "2161-8", "Creatinine [Mass/volume] in Urine",
       ["Creatinine", "Creatinine, Urine", "Urine Creatinine", "Creatinine, Random Urine"], "urine", ("mg/dL",)),
    _e("bun_creat", "bun_creat", "3097-3", "Urea nitrogen/Creatinine [Mass Ratio] in Serum or Plasma",
       ["BUN/Creatinine Ratio", "BUN/Creat Ratio", "BUN/Cr Ratio", "Urea N/Creat Ratio", "BUN Creatinine Ratio"],
       "serum_plasma", ("{ratio}",), unitless=True),
    _e("egfr_2021", "egfr", "98979-8",
       "Glomerular filtration rate/1.73 sq M.predicted [Volume Rate/Area] in Serum, Plasma or Blood by Creatinine-based formula (CKD-EPI 2021)",
       ["eGFR CKD-EPI 2021", "eGFR (CKD-EPI 2021)", "eGFR 2021 CKD-EPI", "eGFR CKD-EPI (2021)", "eGFRcr (CKD-EPI 2021)",
        "eGFR (CKD-EPI 2021 equation)", "Estimated GFR (CKD-EPI 2021)", "eGFR CKD-EPI Cr 2021", "eGFR 2021"],
       "serum_plasma", EGFR_U),
    _e("egfr_ckdepi", "egfr", "62238-1",
       "Glomerular filtration rate/1.73 sq M.predicted [Volume Rate/Area] in Serum, Plasma or Blood by Creatinine-based formula (CKD-EPI)",
       ["eGFR CKD-EPI", "eGFR (CKD-EPI)", "Estimated GFR (CKD-EPI)", "eGFRcr (CKD-EPI)"], "serum_plasma", EGFR_U,
       confidence=0.85),
    _e("egfr_mdrd", "egfr", "33914-3",
       "Glomerular filtration rate/1.73 sq M.predicted [Volume Rate/Area] in Serum or Plasma by Creatinine-based formula (MDRD)",
       ["eGFR MDRD", "eGFR (MDRD)", "Estimated GFR (MDRD)", "GFR, Estimated (MDRD)"], "serum_plasma", EGFR_U),
    _e("egfr_nonblack", "egfr", "48642-3",
       "Glomerular filtration rate/1.73 sq M.predicted among non-blacks [Volume Rate/Area] in Serum, Plasma or Blood by Creatinine-based formula (MDRD)",
       ["eGFR Non-Afr. American", "eGFR Non-African American", "eGFR If NonAfricn Am", "eGFR Non-Black",
        "eGFR, Non-African American", "eGFR Non-Afr Amer", "eGFR (non-African American)"], "serum_plasma", EGFR_U,
       confidence=0.9),
    _e("egfr_black", "egfr", "48643-1",
       "Glomerular filtration rate/1.73 sq M.predicted among blacks [Volume Rate/Area] in Serum, Plasma or Blood by Creatinine-based formula (MDRD)",
       ["eGFR African American", "eGFR If Africn Am", "eGFR Black", "eGFR, African American", "eGFR Afr Amer",
        "eGFR (African American)"], "serum_plasma", EGFR_U, confidence=0.9),
    _e("egfr_unspec", "egfr", "98979-8",
       "Glomerular filtration rate/1.73 sq M.predicted [Volume Rate/Area] in Serum, Plasma or Blood by Creatinine-based formula (CKD-EPI 2021)",
       ["eGFR", "GFR, Estimated", "Estimated GFR", "eGFR (calc)", "GFR Estimated", "eGFR, Calculated", "GFR",
        "Est GFR", "eGFR Cr"], "serum_plasma", EGFR_U, confidence=0.5, needs_confirm=True,
       confirm_q="The report does not say which equation produced '{name}' (CKD-EPI 2021, CKD-EPI 2009, MDRD). "
                 "Which equation was used?"),
    _e("na", "na", "2951-2", "Sodium [Moles/volume] in Serum or Plasma",
       ["Sodium", "Na", "Sodium, Serum", "Serum Sodium", "Sodium Level"], "serum_plasma", LYTE, "mmol/L", LYTE_CONV),
    _e("k", "k", "2823-3", "Potassium [Moles/volume] in Serum or Plasma",
       ["Potassium", "K", "Potassium, Serum", "Serum Potassium", "Potassium Level"], "serum_plasma", LYTE, "mmol/L",
       LYTE_CONV),
    _e("cl", "cl", "2075-0", "Chloride [Moles/volume] in Serum or Plasma",
       ["Chloride", "Cl", "Chloride, Serum", "Serum Chloride"], "serum_plasma", LYTE, "mmol/L", LYTE_CONV),
    _e("co2", "co2", "2028-9", "Carbon dioxide, total [Moles/volume] in Serum or Plasma",
       ["CO2", "Carbon Dioxide", "Carbon Dioxide, Total", "Total CO2", "TCO2", "CO2 Content", "Carbon Dioxide (CO2)",
        "CO2, Total", "CO2 Total"], "serum_plasma", LYTE, "mmol/L", LYTE_CONV),
    _e("hco3", "hco3", "1963-8", "Bicarbonate [Moles/volume] in Serum or Plasma",
       ["Bicarbonate", "HCO3", "Bicarb", "Bicarbonate, Serum"], "serum_plasma", LYTE, "mmol/L", LYTE_CONV,
       confidence=0.85),
    _e("agap", "agap", "33037-3", "Anion gap in Serum or Plasma",
       ["Anion Gap", "AGAP", "Anion Gap, Serum"], "serum_plasma", LYTE, "mmol/L", LYTE_CONV, confidence=0.85),
    _e("ca", "ca", "17861-6", "Calcium [Mass/volume] in Serum or Plasma",
       ["Calcium", "Ca", "Calcium, Total", "Total Calcium", "Calcium, Serum", "Serum Calcium", "Calcium Level"],
       "serum_plasma", ("mg/dL",), "mg/dL"),
    _e("ca_molar", "ca", "2000-8", "Calcium [Moles/volume] in Serum or Plasma",
       ["Calcium", "Ca", "Calcium, Total", "Total Calcium", "Calcium, Serum"], "serum_plasma", ("mmol/L",), "mg/dL",
       (("mmol/L", 4.008, 0.0),)),
    _e("tp", "tp", "2885-2", "Protein [Mass/volume] in Serum or Plasma",
       ["Protein, Total", "Total Protein", "Protein Total", "Protein", "TP", "Protein, Total, Serum",
        "Total Protein, Serum"], "serum_plasma", ("g/dL", "g/L"), "g/dL", (("g/L", 0.1, 0.0),)),
    _e("alb", "alb", "1751-7", "Albumin [Mass/volume] in Serum or Plasma",
       ["Albumin", "Alb", "Albumin, Serum", "Serum Albumin"], "serum_plasma", ("g/dL", "g/L"), "g/dL",
       (("g/L", 0.1, 0.0),)),
    _e("glob", "glob", "10834-0", "Globulin [Mass/volume] in Serum by calculation",
       ["Globulin", "Globulin, Total", "Globulin (calc)", "Total Globulin", "Globulin, Calculated"], "serum_plasma",
       ("g/dL", "g/L"), "g/dL", (("g/L", 0.1, 0.0),)),
    _e("ag_ratio", "ag_ratio", "1759-0", "Albumin/Globulin [Mass Ratio] in Serum or Plasma",
       ["A/G Ratio", "Albumin/Globulin Ratio", "A:G Ratio", "AG Ratio", "Alb/Glob Ratio", "A/G Ratio (calc)"],
       "serum_plasma", ("{ratio}",), unitless=True),
    _e("tbili", "tbili", "1975-2", "Bilirubin.total [Mass/volume] in Serum or Plasma",
       ["Bilirubin, Total", "Total Bilirubin", "Bilirubin Total", "T. Bili", "TBIL", "T Bili", "Bili Total",
        "Bilirubin", "Total Bili", "Bilirubin, Total, Serum"], "serum_plasma", ("mg/dL",), "mg/dL"),
    _e("tbili_molar", "tbili", "14631-6", "Bilirubin.total [Moles/volume] in Serum or Plasma",
       ["Bilirubin, Total", "Total Bilirubin", "Bilirubin Total", "Bilirubin", "TBIL"], "serum_plasma", ("umol/L",),
       "mg/dL", (("umol/L", 1 / 17.1, 0.0),)),
    _e("dbili", "dbili", "1968-7", "Bilirubin.direct [Mass/volume] in Serum or Plasma",
       ["Bilirubin, Direct", "Direct Bilirubin", "D. Bili", "DBIL", "Conjugated Bilirubin", "Bilirubin Direct",
        "Bili Direct"], "serum_plasma", ("mg/dL",)),
    _e("ibili", "ibili", "1971-1", "Bilirubin.indirect [Mass/volume] in Serum or Plasma",
       ["Bilirubin, Indirect", "Indirect Bilirubin", "Bilirubin Indirect"], "serum_plasma", ("mg/dL",)),
    _e("alp", "alp", "6768-6", "Alkaline phosphatase [Enzymatic activity/volume] in Serum or Plasma",
       ["Alkaline Phosphatase", "Alk Phos", "ALP", "Alk. Phosphatase", "Alkaline Phosphatase, Serum", "ALKP",
        "Alk Phosphatase"], "serum_plasma", ENZ, "U/L", ENZ_CONV),
    _e("alt", "alt", "1742-6", "Alanine aminotransferase [Enzymatic activity/volume] in Serum or Plasma",
       ["ALT", "ALT (SGPT)", "SGPT", "Alanine Aminotransferase", "Alanine Transaminase", "ALT/SGPT", "SGPT (ALT)",
        "Alanine Aminotransferase (ALT)"], "serum_plasma", ENZ, "U/L", ENZ_CONV),
    _e("ast", "ast", "1920-8", "Aspartate aminotransferase [Enzymatic activity/volume] in Serum or Plasma",
       ["AST", "AST (SGOT)", "SGOT", "Aspartate Aminotransferase", "Aspartate Transaminase", "AST/SGOT",
        "SGOT (AST)", "Aspartate Aminotransferase (AST)"], "serum_plasma", ENZ, "U/L", ENZ_CONV),
    _e("ggt", "ggt", "2324-2", "Gamma glutamyl transferase [Enzymatic activity/volume] in Serum or Plasma",
       ["GGT", "Gamma GT", "Gamma-Glutamyl Transferase", "GGTP", "Gamma Glutamyltransferase",
        "Gamma Glutamyl Transferase"], "serum_plasma", ENZ, "U/L", ENZ_CONV),
    _e("ldh", "ldh", "2532-0", "Lactate dehydrogenase [Enzymatic activity/volume] in Serum or Plasma",
       ["LDH", "LD", "Lactate Dehydrogenase", "LDH, Total", "Lactic Dehydrogenase", "Lactate Dehydrogenase (LD)",
        "LD (LDH)", "LDH Total"], "serum_plasma", ENZ, "U/L", ENZ_CONV),
    _e("mg", "mg", "19123-9", "Magnesium [Mass/volume] in Serum or Plasma",
       ["Magnesium", "Mg", "Magnesium, Serum", "Serum Magnesium", "Magnesium Level"], "serum_plasma",
       ("mg/dL",), "mg/dL"),
    _e("mg_molar", "mg", "2601-3", "Magnesium [Moles/volume] in Serum or Plasma",
       ["Magnesium", "Mg", "Magnesium, Serum"], "serum_plasma", ("mmol/L", "meq/L"), "mg/dL",
       (("mmol/L", 2.431, 0.0), ("meq/L", 1.2153, 0.0))),
    _e("phos", "phos", "2777-1", "Phosphate [Mass/volume] in Serum or Plasma",
       ["Phosphorus", "Phosphate", "Phos", "Inorganic Phosphorus", "Phosphorus, Serum", "PO4",
        "Phosphorus, Inorganic", "Phosphate, Serum"], "serum_plasma", ("mg/dL",), "mg/dL"),
    _e("phos_molar", "phos", "14879-1", "Phosphate [Moles/volume] in Serum or Plasma",
       ["Phosphorus", "Phosphate", "Phos", "Inorganic Phosphorus", "PO4"], "serum_plasma", ("mmol/L",), "mg/dL",
       (("mmol/L", 3.097, 0.0),)),
    _e("urate", "urate", "3084-1", "Urate [Mass/volume] in Serum or Plasma",
       ["Uric Acid", "Urate", "Uric Acid, Serum"], "serum_plasma", ("mg/dL",), "mg/dL"),
    _e("urate_molar", "urate", "14933-6", "Urate [Moles/volume] in Serum or Plasma",
       ["Uric Acid", "Urate"], "serum_plasma", ("umol/L",), "mg/dL", (("umol/L", 1 / 59.48, 0.0),)),
    _e("lipase", "lipase", "3040-3", "Lipase [Enzymatic activity/volume] in Serum or Plasma",
       ["Lipase", "Lipase, Serum"], "serum_plasma", ENZ, "U/L", ENZ_CONV),
    _e("amylase", "amylase", "1798-8", "Amylase [Enzymatic activity/volume] in Serum or Plasma",
       ["Amylase", "Amylase, Serum"], "serum_plasma", ENZ, "U/L", ENZ_CONV),
    _e("crp", "crp", "1988-5", "C reactive protein [Mass/volume] in Serum or Plasma",
       ["CRP", "C-Reactive Protein", "C Reactive Protein"], "serum_plasma", ("mg/L", "mg/dL"), "mg/L",
       (("mg/dL", 10.0, 0.0),)),
    _e("hscrp", "hscrp", "30522-7", "C reactive protein [Mass/volume] in Serum or Plasma by High sensitivity method",
       ["hs-CRP", "hsCRP", "CRP, High Sensitivity", "High Sensitivity CRP", "C-Reactive Protein, High Sensitivity"],
       "serum_plasma", ("mg/L",)),
    _e("prealb", "prealb", "14338-8", "Prealbumin [Mass/volume] in Serum or Plasma",
       ["Prealbumin", "Pre-Albumin", "Transthyretin"], "serum_plasma", ("mg/dL",)),
    _e("lactate", "lactate", "2524-7", "Lactate [Moles/volume] in Serum or Plasma",
       ["Lactate", "Lactic Acid"], "serum_plasma", ("mmol/L",)),
    # ------------------------------------------------------------------ lipids
    _e("chol", "chol", "2093-3", "Cholesterol [Mass/volume] in Serum or Plasma",
       ["Cholesterol, Total", "Total Cholesterol", "Cholesterol", "Cholesterol Total", "Chol", "Chol, Total"],
       "serum_plasma", ("mg/dL",), "mg/dL"),
    _e("chol_molar", "chol", "14647-2", "Cholesterol [Moles/volume] in Serum or Plasma",
       ["Cholesterol, Total", "Total Cholesterol", "Cholesterol", "Chol"], "serum_plasma", ("mmol/L",), "mg/dL",
       (("mmol/L", 38.67, 0.0),)),
    _e("hdl", "hdl", "2085-9", "Cholesterol in HDL [Mass/volume] in Serum or Plasma",
       ["HDL Cholesterol", "HDL", "HDL-C", "HDL Chol", "Cholesterol in HDL", "HDL-Cholesterol",
        "Cholesterol, HDL"], "serum_plasma", ("mg/dL",), "mg/dL"),
    _e("ldl_calc", "ldl", "13457-7", "Cholesterol in LDL [Mass/volume] in Serum or Plasma by calculation",
       ["LDL Cholesterol Calc", "LDL-C (calc)", "LDL Calculated", "LDL Chol Calc", "LDL Cholesterol (Calculated)",
        "LDL-Cholesterol Calc", "LDL Calc", "LDL Chol Calc (NIH)", "LDL-Cholesterol (calc)", "LDL, Calculated",
        "Cholesterol, LDL, Calculated"], "serum_plasma", ("mg/dL",), "mg/dL"),
    _e("ldl_direct", "ldl", "18262-6", "Cholesterol in LDL [Mass/volume] in Serum or Plasma by Direct assay",
       ["LDL Direct", "Direct LDL", "LDL Cholesterol Direct", "LDL-C Direct", "LDL, Direct"], "serum_plasma",
       ("mg/dL",), "mg/dL"),
    _e("ldl_unspec", "ldl", "13457-7", "Cholesterol in LDL [Mass/volume] in Serum or Plasma by calculation",
       ["LDL", "LDL Cholesterol", "LDL-C", "LDL-Cholesterol", "Cholesterol, LDL", "LDL Chol"], "serum_plasma",
       ("mg/dL",), "mg/dL", confidence=0.6, needs_confirm=True,
       confirm_q="The report does not say whether '{name}' was calculated or measured directly. Which method?"),
    _e("trig", "trig", "2571-8", "Triglyceride [Mass/volume] in Serum or Plasma",
       ["Triglycerides", "Triglyceride", "TRIG", "TG", "Triglycerides, Serum"], "serum_plasma", ("mg/dL",), "mg/dL"),
    _e("nonhdl", "nonhdl", "43396-1", "Cholesterol non HDL [Mass/volume] in Serum or Plasma",
       ["Non-HDL Cholesterol", "Non HDL Cholesterol", "Non-HDL-C", "Non HDL Chol (calc)", "Non-HDL Chol",
        "Cholesterol, Non-HDL"], "serum_plasma", ("mg/dL",)),
    _e("chol_hdl", "chol_hdl", "9830-1", "Cholesterol.total/Cholesterol in HDL [Mass Ratio] in Serum or Plasma",
       ["Chol/HDL Ratio", "Cholesterol/HDL Ratio", "Total Cholesterol/HDL Ratio", "CHOL/HDLC Ratio", "TC/HDL Ratio",
        "Chol/HDLC Ratio"], "serum_plasma", ("{ratio}",), unitless=True),
    # ------------------------------------------------------------------ diabetes
    _e("a1c", "a1c", "4548-4", "Hemoglobin A1c/Hemoglobin.total in Blood",
       ["Hemoglobin A1c", "HbA1c", "Hgb A1c", "A1c", "Hemoglobin A1C", "Glycohemoglobin", "Glycated Hemoglobin",
        "HA1C", "Hb A1c", "Hemoglobin A1c (HbA1c)", "Glycosylated Hemoglobin", "Hgb A1C"], "blood", ("%",), "%"),
    _e("a1c_ifcc", "a1c", "59261-8", "Hemoglobin A1c/Hemoglobin.total in Blood by IFCC protocol",
       ["Hemoglobin A1c", "HbA1c", "Hgb A1c", "A1c", "HbA1c (IFCC)", "Hemoglobin A1c (IFCC)"], "blood",
       ("mmol/mol",), "%", (("mmol/mol", 0.09148, 2.152),), confidence=0.6, needs_confirm=True,
       confirm_q="'{name}' is reported in mmol/mol (IFCC). The LOINC for IFCC-standardized HbA1c is under revision; "
                 "please confirm the code."),
    _e("eag", "eag", "27353-2", "Glucose mean value [Mass/volume] in Blood Estimated from glycated hemoglobin",
       ["eAG", "Estimated Average Glucose", "Est. Average Glucose", "Estimated Avg Glucose", "Est Avg Glucose"],
       "blood", ("mg/dL",)),
    # ------------------------------------------------------------------ thyroid
    _e("tsh", "tsh", "3016-3", "Thyrotropin [Units/volume] in Serum or Plasma",
       ["TSH", "Thyroid Stimulating Hormone", "Thyrotropin", "TSH, 3rd Generation", "TSH (3rd gen)",
        "TSH, Ultrasensitive", "TSH High Sensitivity", "TSH, High Sensitivity", "TSH 3rd Generation"],
       "serum_plasma", ("u[IU]/mL", "m[IU]/L", "uU/mL"), "u[IU]/mL", (("m[IU]/L", 1.0, 0.0), ("uU/mL", 1.0, 0.0))),
    _e("ft4", "ft4", "3024-7", "Thyroxine (T4) free [Mass/volume] in Serum or Plasma",
       ["Free T4", "T4, Free", "FT4", "Thyroxine, Free", "Free Thyroxine", "T4 Free (Direct)", "Free T4 (Direct)",
        "T4, Free (Direct)", "T4 Free", "Thyroxine (T4), Free"], "serum_plasma", ("ng/dL",), "ng/dL"),
    _e("ft4_molar", "ft4", "14920-3", "Thyroxine (T4) free [Moles/volume] in Serum or Plasma",
       ["Free T4", "T4, Free", "FT4", "Thyroxine, Free", "Free Thyroxine", "T4 Free"], "serum_plasma", ("pmol/L",),
       "ng/dL", (("pmol/L", 1 / 12.87, 0.0),)),
    _e("ft3", "ft3", "3051-0", "Triiodothyronine (T3) Free [Mass/volume] in Serum or Plasma",
       ["Free T3", "T3, Free", "FT3", "Triiodothyronine, Free", "T3 Free"], "serum_plasma", ("pg/mL",)),
    _e("t4", "t4", "3026-2", "Thyroxine (T4) [Mass/volume] in Serum or Plasma",
       ["T4, Total", "Thyroxine (T4)", "T4 Total", "Thyroxine, Total", "Total T4"], "serum_plasma", ("ug/dL",)),
    # ------------------------------------------------------------------ coagulation
    _e("pt", "pt", "5902-2", "Prothrombin time (PT)",
       ["PT", "Prothrombin Time", "Protime", "Pro Time", "Prothrombin Time (PT)"], "plasma", ("s",)),
    _e("inr", "inr", "6301-6", "INR in Platelet poor plasma by Coagulation assay",
       ["INR", "PT INR", "INR (PT)", "International Normalized Ratio", "Prothrombin Time - INR", "PT-INR"], "plasma",
       ("{ratio}",), unitless=True, confidence=0.85),
    _e("aptt", "aptt", "3173-2", "aPTT in Blood by Coagulation assay",
       ["aPTT", "PTT", "APTT", "Activated PTT", "Partial Thromboplastin Time", "Activated Partial Thromboplastin Time",
        "PTT (aPTT)"], "plasma", ("s",), confidence=0.8),
    _e("fib", "fib", "3255-7", "Fibrinogen [Mass/volume] in Platelet poor plasma by Coagulation assay",
       ["Fibrinogen", "Fibrinogen Activity", "Fibrinogen, Clauss"], "plasma", ("mg/dL",)),
    _e("ddimer_feu", "ddimer_feu", "48065-7", "Fibrin D-dimer FEU [Mass/volume] in Platelet poor plasma",
       ["D-Dimer", "D Dimer", "D-Dimer, Quant", "D-Dimer, Quantitative", "D-Dimer FEU"], "plasma",
       ("ug/mL{FEU}", "mg/L{FEU}", "ng/mL{FEU}"), "ug/mL{FEU}", (("mg/L{FEU}", 1.0, 0.0), ("ng/mL{FEU}", 0.001, 0.0))),
    _e("ddimer_ddu", "ddimer_ddu", "48066-5", "Fibrin D-dimer DDU [Mass/volume] in Platelet poor plasma",
       ["D-Dimer", "D Dimer", "D-Dimer, Quant", "D-Dimer DDU"], "plasma", ("ng/mL{DDU}",)),
    # ------------------------------------------------------------------ iron studies / vitamins
    _e("iron", "iron", "2498-4", "Iron [Mass/volume] in Serum or Plasma",
       ["Iron", "Iron, Total", "Serum Iron", "Iron, Serum", "Fe", "Total Iron"], "serum_plasma", ("ug/dL",), "ug/dL"),
    _e("iron_molar", "iron", "14798-3", "Iron [Moles/volume] in Serum or Plasma",
       ["Iron", "Iron, Total", "Serum Iron", "Iron, Serum", "Fe"], "serum_plasma", ("umol/L",), "ug/dL",
       (("umol/L", 5.585, 0.0),)),
    _e("tibc", "tibc", "2500-7", "Iron binding capacity [Mass/volume] in Serum or Plasma",
       ["TIBC", "Iron Binding Capacity", "Total Iron Binding Capacity", "Iron Binding Capacity (TIBC)",
        "Iron Bind. Cap. (TIBC)", "Iron Binding Cap"], "serum_plasma", ("ug/dL",), "ug/dL"),
    _e("uibc", "uibc", "2501-5", "Iron binding capacity.unsaturated [Mass/volume] in Serum or Plasma",
       ["UIBC", "Unsaturated Iron Binding Capacity", "Unsat. Iron Binding Cap"], "serum_plasma", ("ug/dL",)),
    _e("tsat", "tsat", "2502-3", "Iron saturation [Mass Fraction] in Serum or Plasma",
       ["Iron Saturation", "% Saturation", "Transferrin Saturation", "Iron % Saturation", "TSAT", "% Iron Saturation",
        "Iron Sat", "Saturation, Iron", "Iron Saturation %", "% Transferrin Saturation"], "serum_plasma", ("%",)),
    _e("ferritin", "ferritin", "2276-4", "Ferritin [Mass/volume] in Serum or Plasma",
       ["Ferritin", "Ferritin, Serum", "Serum Ferritin"], "serum_plasma", ("ng/mL", "ug/L"), "ng/mL",
       (("ug/L", 1.0, 0.0),)),
    _e("transferrin", "transferrin", "3034-6", "Transferrin [Mass/volume] in Serum or Plasma",
       ["Transferrin"], "serum_plasma", ("mg/dL",)),
    _e("b12", "b12", "2132-9", "Cobalamin (Vitamin B12) [Mass/volume] in Serum or Plasma",
       ["Vitamin B12", "B12", "Cobalamin", "Vitamin B-12", "Vit B12"], "serum_plasma", ("pg/mL", "ng/L"), "pg/mL",
       (("ng/L", 1.0, 0.0),)),
    _e("folate", "folate", "2284-8", "Folate [Mass/volume] in Serum or Plasma",
       ["Folate", "Folic Acid", "Folate, Serum", "Serum Folate"], "serum_plasma", ("ng/mL",)),
    _e("vitd", "vitd", "62292-8", "25-Hydroxyvitamin D2+D3 [Mass/volume] in Serum or Plasma",
       ["Vitamin D, 25-Hydroxy", "25-OH Vitamin D", "Vitamin D 25-Hydroxy", "Vitamin D, 25-OH, Total", "25(OH)D",
        "25-Hydroxy Vitamin D", "Vitamin D, 25-OH", "25-OH Vit D", "Vitamin D 25 OH"], "serum_plasma",
       ("ng/mL", "nmol/L"), "ng/mL", (("nmol/L", 0.4006, 0.0),), confidence=0.85),
    # ------------------------------------------------------------------ tumor markers
    _e("cea", "cea", "2039-6", "Carcinoembryonic Ag [Mass/volume] in Serum or Plasma",
       ["CEA", "Carcinoembryonic Antigen", "Carcinoembryonic Ag", "CEA, Serum", "CEA (Carcinoembryonic Antigen)"],
       "serum_plasma", ("ng/mL", "ug/L"), "ng/mL", (("ug/L", 1.0, 0.0),)),
    _e("ca199", "ca199", "24108-3", "Cancer Ag 19-9 [Units/volume] in Serum or Plasma",
       ["CA 19-9", "CA19-9", "Cancer Antigen 19-9", "CA 19.9", "Carbohydrate Antigen 19-9", "CA-19-9",
        "CA 19-9 Antigen"], "serum_plasma", ("U/mL", "kU/L"), "U/mL", (("kU/L", 1.0, 0.0),)),
    _e("ca125", "ca125", "10334-1", "Cancer Ag 125 [Units/volume] in Serum or Plasma",
       ["CA-125", "CA 125", "CA125", "Cancer Antigen 125", "CA 125 Antigen"], "serum_plasma", ("U/mL", "kU/L"),
       "U/mL", (("kU/L", 1.0, 0.0),)),
    _e("afp", "afp", "1834-1", "Alpha-1-Fetoprotein [Mass/volume] in Serum or Plasma",
       ["AFP", "Alpha-Fetoprotein", "Alpha Fetoprotein", "AFP, Tumor Marker", "Alpha-1-Fetoprotein",
        "AFP Tumor Marker"], "serum_plasma", ("ng/mL", "ug/L"), "ng/mL", (("ug/L", 1.0, 0.0),)),
    _e("afp_iu", "afp", "19176-7", "Alpha-1-Fetoprotein [Units/volume] in Serum or Plasma",
       ["AFP", "Alpha-Fetoprotein", "Alpha Fetoprotein", "AFP, Tumor Marker", "Alpha-1-Fetoprotein"],
       "serum_plasma", ("[IU]/mL",), "ng/mL", (("[IU]/mL", 1.21, 0.0),), confidence=0.85),
    _e("psa", "psa", "2857-1", "Prostate specific Ag [Mass/volume] in Serum or Plasma",
       ["PSA", "PSA, Total", "Prostate Specific Antigen", "PSA Total"], "serum_plasma", ("ng/mL",)),
    _e("ca153", "ca153", "6875-9", "Cancer Ag 15-3 [Units/volume] in Serum or Plasma",
       ["CA 15-3", "CA15-3", "Cancer Antigen 15-3"], "serum_plasma", ("U/mL",)),
    _e("ca2729", "ca2729", "17842-6", "Cancer Ag 27-29 [Units/volume] in Serum or Plasma",
       ["CA 27.29", "CA 27-29", "CA27.29", "Cancer Antigen 27.29"], "serum_plasma", ("U/mL",)),
    # ------------------------------------------------------------------ urinalysis
    _e("ua_color", "ua_color", "5778-6", "Color of Urine", ["Color", "Urine Color", "Colour"], "urine", (),
       qual=True, unitless=True),
    _e("ua_appear", "ua_appear", "5767-9", "Appearance of Urine", ["Appearance", "Urine Appearance", "Character"],
       "urine", (), qual=True, unitless=True),
    _e("ua_clarity", "ua_clarity", "32167-9", "Clarity of Urine", ["Clarity", "Urine Clarity"], "urine", (),
       qual=True, unitless=True),
    _e("ua_sg", "ua_sg", "5811-5", "Specific gravity of Urine by Test strip",
       ["Specific Gravity", "Sp Gravity", "SG", "Spec Grav", "Urine Specific Gravity", "Specific Gravity, Urine"],
       "urine", (), unitless=True),
    _e("ua_ph", "ua_ph", "5803-2", "pH of Urine by Test strip", ["pH", "Urine pH", "pH, Urine"], "urine", (),
       unitless=True),
    _e("ua_prot", "ua_prot", "5804-0", "Protein [Mass/volume] in Urine by Test strip",
       ["Protein", "Urine Protein", "Protein, Urine", "Protein, Qualitative"], "urine", ("mg/dL",), qual=True,
       unitless=True, confidence=0.85),
    _e("ua_glu", "ua_glu", "5792-7", "Glucose [Mass/volume] in Urine by Test strip",
       ["Glucose", "Urine Glucose", "Glucose, Urine", "Glucose, Qualitative"], "urine", ("mg/dL",), qual=True,
       unitless=True, confidence=0.85),
    _e("ua_ket", "ua_ket", "5797-6", "Ketones [Mass/volume] in Urine by Test strip",
       ["Ketones", "Ketone", "Urine Ketones", "Ketones, Urine"], "urine", ("mg/dL",), qual=True, unitless=True,
       confidence=0.85),
    _e("ua_blood", "ua_blood", "5794-3", "Hemoglobin [Presence] in Urine by Test strip",
       ["Blood", "Occult Blood", "Urine Blood", "Blood, Urine"], "urine", (), qual=True, unitless=True),
    _e("ua_bili", "ua_bili", "5770-3", "Bilirubin.total [Presence] in Urine by Test strip",
       ["Bilirubin", "Urine Bilirubin", "Bilirubin, Urine"], "urine", (), qual=True, unitless=True),
    _e("ua_urobil", "ua_urobil", "5818-0", "Urobilinogen [Presence] in Urine by Test strip",
       ["Urobilinogen", "Urine Urobilinogen", "Urobilinogen, Urine"], "urine", (), qual=True, unitless=True,
       confidence=0.85),
    _e("ua_urobil_mass", "ua_urobil_mass", "20405-7", "Urobilinogen [Mass/volume] in Urine by Test strip",
       ["Urobilinogen", "Urine Urobilinogen", "Urobilinogen, Urine"], "urine", ("mg/dL",), confidence=0.85),
    _e("ua_urobil_eu", "ua_urobil_eu", "19161-9", "Urobilinogen [Units/volume] in Urine by Test strip",
       ["Urobilinogen", "Urine Urobilinogen", "Urobilinogen, Urine"], "urine", ("{EhrlichU}/dL",), confidence=0.85),
    _e("ua_nitrite", "ua_nitrite", "5802-4", "Nitrite [Presence] in Urine by Test strip",
       ["Nitrite", "Nitrites", "Urine Nitrite", "Nitrite, Urine"], "urine", (), qual=True, unitless=True),
    _e("ua_le", "ua_le", "5799-2", "Leukocyte esterase [Presence] in Urine by Test strip",
       ["Leukocyte Esterase", "Leukocytes", "LE", "Leuk Esterase", "Leukocyte Esterase, Urine"], "urine", (),
       qual=True, unitless=True),
    _e("ua_wbc", "ua_wbc", "5821-4", "Leukocytes [#/area] in Urine sediment by Microscopy high power field",
       ["WBC", "WBC/HPF", "White Blood Cells", "Leukocytes", "WBC, Urine", "Urine WBC", "WBCs"], "urine",
       ("/[HPF]",), qual=True, range_value=True, unitless=True),
    _e("ua_rbc", "ua_rbc", "13945-1", "Erythrocytes [#/area] in Urine sediment by Microscopy high power field",
       ["RBC", "RBC/HPF", "Red Blood Cells", "Erythrocytes", "RBC, Urine", "Urine RBC", "RBCs"], "urine",
       ("/[HPF]",), qual=True, range_value=True, unitless=True),
    _e("ua_sqepi", "ua_sqepi", "11277-1",
       "Epithelial cells.squamous [#/area] in Urine sediment by Microscopy high power field",
       ["Squamous Epithelial Cells", "Squamous Epithelial", "Epithelial Cells, Squamous", "Squamous Epi Cells",
        "Epithelial Cells", "Squamous Epithelial Cell"], "urine", ("/[HPF]",), qual=True, range_value=True,
       unitless=True, confidence=0.85),
    _e("ua_bact", "ua_bact", "25145-4", "Bacteria [Presence] in Urine sediment by Light microscopy",
       ["Bacteria", "Bacteria, Urine", "Urine Bacteria"], "urine", ("/[HPF]",), qual=True, unitless=True,
       confidence=0.85),
    _e("ua_hyal", "ua_hyal", "5796-8", "Hyaline casts [#/area] in Urine sediment by Microscopy low power field",
       ["Hyaline Casts", "Hyaline Cast", "Casts, Hyaline"], "urine", ("/[LPF]",), qual=True, range_value=True,
       unitless=True),
    _e("upcr", "upcr", "2890-2", "Protein/Creatinine [Mass Ratio] in Urine",
       ["Protein/Creatinine Ratio", "UPCR", "Urine Protein/Creatinine Ratio", "Protein/Creat Ratio",
        "Protein/Creatinine Ratio, Urine"], "urine", ("mg/g{creat}", "mg/mg{creat}", "mg/g", "mg/mg"),
       "mg/g{creat}", (("mg/g", 1.0, 0.0), ("mg/mg{creat}", 1000.0, 0.0), ("mg/mg", 1000.0, 0.0))),
    _e("uacr", "uacr", "9318-7", "Albumin/Creatinine [Mass Ratio] in Urine",
       ["Albumin/Creatinine Ratio", "Microalbumin/Creatinine Ratio", "UACR", "ACR", "Albumin/Creat Ratio",
        "Microalb/Creat Ratio"], "urine", ("mg/g{creat}", "mg/g", "ug/mg{creat}"), "mg/g{creat}",
       (("mg/g", 1.0, 0.0), ("ug/mg{creat}", 1.0, 0.0))),
    # ------------------------------------------------------------------ vitals (category vital)
    _e("bp", "bp", "85354-9", "Blood pressure panel with all children optional",
       ["Blood Pressure", "BP", "B/P"], "body", ("mm[Hg]",), category="vital", unitless=True),
    _e("hr", "hr", "8867-4", "Heart rate", ["Heart Rate", "Pulse", "HR", "Pulse Rate"], "body", ("/min",),
       category="vital", unitless=True),
    _e("temp", "temp", "8310-5", "Body temperature", ["Temperature", "Temp", "Body Temperature"], "body",
       ("[degF]", "Cel"), "Cel", (("[degF]", 5 / 9, -32 * 5 / 9),), category="vital"),
    _e("rr", "rr", "9279-1", "Respiratory rate", ["Respiratory Rate", "Resp", "RR", "Respirations", "Resp Rate"],
       "body", ("/min",), category="vital", unitless=True),
    _e("spo2", "spo2", "59408-5", "Oxygen saturation in Arterial blood by Pulse oximetry",
       ["SpO2", "O2 Sat", "Pulse Ox", "Oxygen Saturation", "SpO2 (Pulse Oximetry)"], "body", ("%",),
       category="vital"),
    _e("weight", "weight", "29463-7", "Body weight", ["Weight", "Wt", "Body Weight"], "body", ("kg", "[lb_av]"),
       "kg", (("[lb_av]", 0.45359237, 0.0),), category="vital"),
    _e("height", "height", "8302-2", "Body height", ["Height", "Ht", "Body Height"], "body", ("cm", "[in_i]"),
       "cm", (("[in_i]", 2.54, 0.0),), category="vital"),
    _e("bmi", "bmi", "39156-5", "Body mass index (BMI) [Ratio]", ["BMI", "Body Mass Index"], "body", ("kg/m2",),
       category="vital"),
]

BP_COMPONENTS = {"systolic": ("8480-6", "Systolic blood pressure"), "diastolic": ("8462-4", "Diastolic blood pressure")}

_SQ_RE = re.compile(r"[^a-z0-9]+")


def squash(s: str) -> str:
    s = s.lower().replace("µ", "u").replace("μ", "u").replace("%", " pct ").replace("#", " abs ")
    # an accented letter is its plain letter ("Triglicéridos", "Nitrógeno"): dropped, it
    # made the printed name a different key from the same name typed without the accent
    s = "".join(ch for ch in unicodedata.normalize("NFKD", s) if not unicodedata.combining(ch))
    return _SQ_RE.sub("", s)


ALIAS_INDEX: dict[str, list[Analyte]] = {}
for _a in ENTRIES:
    for _al in _a.aliases:
        _lst = ALIAS_INDEX.setdefault(squash(_al), [])
        if _a not in _lst:
            _lst.append(_a)
BY_KEY = {a.key: a for a in ENTRIES}


def display_for(loinc: str, fallback: str) -> str:
    return fallback


# ------------------------------------------------------------------ label cleaning
_FOOT_SUFFIX_RE = re.compile(r"(?:\s*(?:\(\d{1,2}\)|\[\w{1,2}\]|[¹²³⁴⁵⁶⁷⁸⁹⁰]+|\*{1,3}|†|‡))+$")
_PAREN_RE = re.compile(r"\s*[\(\[]([^()\[\]]{1,24})[\)\]]\s*$")
_SPEC_SUFFIX_RE = re.compile(r"(?i)[,\s-]+\b(serum|plasma|whole blood|blood|urine|ur|random urine)\s*$")


@dataclass
class CleanLabel:
    clean: str
    unit_raw: str | None = None
    unit_ucum: str | None = None
    unit_rel: tuple | None = None     # (start, end) of the unit inside the raw label
    specimen_hint: str | None = None


def clean_label(raw: str) -> CleanLabel:
    from .units import lookup_unit
    s = raw.rstrip()
    s = re.sub(r"^[\-\*\u2022>\s]+", "", s)
    lead = len(raw) - len(raw.lstrip()) + (len(raw.lstrip()) - len(raw.lstrip().lstrip("-*\u2022> ")))
    s = s.rstrip(":").rstrip()
    s = _FOOT_SUFFIX_RE.sub("", s).rstrip(":").rstrip()
    out = CleanLabel(clean=s)
    m = _PAREN_RE.search(s)
    if m:
        u = lookup_unit(m.group(1))
        if u:
            out.unit_raw, out.unit_ucum = m.group(1), u
            out.unit_rel = (lead + m.start(1), lead + m.end(1))
            s = s[:m.start()].rstrip()
    m = _SPEC_SUFFIX_RE.search(s)
    if m and len(s[:m.start()].strip()) >= 2:
        sp = m.group(1).lower()
        out.specimen_hint = "urine" if sp.startswith("ur") or "urine" in sp else "serum_plasma" if sp in (
            "serum", "plasma") else "blood"
    out.clean = s
    return out


def lookup_alias(label_clean: str) -> list[Analyte]:
    key = squash(label_clean)
    c = ALIAS_INDEX.get(key)
    if c:
        return list(c)
    m = _BENIGN_PAREN_RE.search(label_clean)     # "Creatinine (SI)", "Glucose (conventional)"
    if m and len(label_clean[:m.start()].strip()) >= 2:
        c = ALIAS_INDEX.get(squash(label_clean[:m.start()]))
        if c:
            return list(c)
    m = _SPEC_SUFFIX_RE.search(label_clean)     # "Glucose, Urine" style when not an explicit alias
    if m:
        c = ALIAS_INDEX.get(squash(label_clean[:m.start()]))
        if c:
            return list(c)
    return []


_BENIGN_PAREN_RE = re.compile(r"(?i)\s*\((?:si|si units?|conv\.?|conventional|us|us units|auto|automated|serum|plasma)\)\s*$")
_CONF_MAP = str.maketrans({"0": "o", "1": "l", "5": "s", "8": "b", "|": "l"})


def deconfuse(s: str) -> str:
    """Undo common OCR letter/digit confusions inside word-like tokens (same length: offsets stay valid)."""
    return re.sub(r"[A-Za-z0-9|]+", lambda m: m.group().translate(_CONF_MAP)
                  if re.search(r"[A-Za-z]{2}", m.group()) else m.group(), s)


def lookup_alias_fuzzy(label_clean: str) -> list[Analyte]:
    """OCR-tolerant lookup (0->o, 1->l, 5->s, 8->b, rn->m). Only used after the exact lookup failed."""
    for variant in (deconfuse(label_clean), deconfuse(label_clean).replace("rn", "m")):
        if variant != label_clean:
            c = lookup_alias(variant)
            if c:
                return c
    return []


@dataclass
class Resolution:
    entry: Analyte | None
    confidence: float
    needs_confirm: bool
    reason: str | None
    candidates: list


# Resolution.reason (and the confirm reason) for a word result on a test that is a number
WORD_RESULT = "word_result"


def _spec_ok(a: Analyte, spec: str | None) -> bool:
    if spec is None:
        return True
    if spec == "urine":
        return a.specimen == "urine"
    return a.specimen != "urine"


def resolve(cands: list[Analyte], unit_ucum: str | None, specimen_ctx: str | None, value_kind: str) -> Resolution:
    """Pick the LOINC entry for a printed label given unit, specimen context and value kind. Never guesses."""
    if not cands:
        return Resolution(None, 0.0, False, "unmapped", [])
    c = list(cands)
    spec_filtered = [a for a in c if _spec_ok(a, specimen_ctx)]
    if spec_filtered:
        c = spec_filtered
    elif specimen_ctx:
        return Resolution(c[0], 0.4, True, "specimen_mismatch", cands)
    if specimen_ctx is None and len({a.specimen == "urine" for a in c}) > 1:
        # no section context: qualitative / HPF results point to urinalysis, quantitative to serum/blood
        # (the kinds normalize.prepare gives: a word is "qual", a span like "0-2" is "range_value";
        # this tested "string" / "range", which prepare never gives, so urine words went to blood tests)
        if value_kind in ("qual", "range_value") or unit_ucum in ("/[HPF]", "/[LPF]"):
            c = [a for a in c if a.specimen == "urine"] or c
        else:
            c = [a for a in c if a.specimen != "urine"] or c
    if unit_ucum:
        u_ok = [a for a in c if unit_ucum in a.units]
        if not u_ok:
            return Resolution(c[0], 0.4, True, "unit_incompatible", cands)
        c = u_ok
    else:
        if len({a.loinc for a in c}) > 1:
            unitless = [a for a in c if a.unitless]
            if len({a.loinc for a in unitless}) == 1:
                c = unitless
    if value_kind == "qual":
        q = [a for a in c if a.qual]
        if q:
            c = q
    elif value_kind == "range_value":
        q = [a for a in c if a.range_value]
        if q:
            c = q
    if len({a.loinc for a in c}) > 1:
        return Resolution(c[0], 0.5, True, "ambiguous", c)
    a = c[0]
    conf = a.confidence
    if value_kind in ("qual", "range_value") and not (a.qual or a.range_value) and a.category != "vital":
        # a word or a span where this test gives one number ("Platelets Clumped",
        # "Protein Trace" read as serum total protein): never taken without a check
        return Resolution(a, min(conf, 0.5), True, WORD_RESULT, c)
    if not unit_ucum and a.units and not a.unitless and value_kind == "quantity":
        return Resolution(a, min(conf, 0.7), True, "unit_missing", c)
    return Resolution(a, conf, a.needs_confirm, "method_unspecified" if a.needs_confirm else None, c)


def to_canonical(a: Analyte, number: float | None, ucum: str | None):
    """Analyte-specific conversion to the group's canonical unit. Returns (value, ucum, rule) or None."""
    if number is None or ucum is None or a.canonical is None:
        return None
    if ucum == a.canonical:
        return number, ucum, "identity"
    for u, f, off in a.conv:
        if u == ucum:
            return number * f + off, a.canonical, f"{a.group}:{u}->{a.canonical} x{f:g}" + (f" +{off:g}" if off else "")
    return None


def group_entry(group: str) -> Analyte | None:
    for a in ENTRIES:
        if a.group == group and a.canonical:
            return a
    return None


PANEL_RE = re.compile(
    r"(?i)\b(cbc|complete blood count|hemogram|differential|metabolic panel|chemistry|cmp|bmp|hepatic|liver|"
    r"lipid|urinalysis|urine|microscopic|iron|tibc|ferritin|thyroid|coagulation|coag|tumor marker|panel|"
    r"electrolytes|renal function|hemoglobin a1c|vitals|vital signs|magnesium|phosphorus|chem|"
    r"blood gas(?:es)?|abg|vbg|co-?oximetry)\b")
URINE_SECTION_RE = re.compile(r"(?i)\b(urinalysis|urine|\bua\b|microscopic exam)")
# A blood-gas section: its "pH" is the blood's (ph_art), not the urine's, and "Ca++" there is ionized calcium.
GAS_SECTION_RE = re.compile(r"(?i)\b(blood gas(?:es)?|arterial|abg|vbg|co-?oximetry)\b")
# Parts of a urinalysis that do not name urine again ("MICROSCOPIC", "DIPSTICK"): the section goes on.
URINE_PART_RE = re.compile(r"(?i)\b(microscopic|microscopy|dipstick|sediment)\b")


def section_specimen(title: str | None, current: str | None = None) -> str | None:
    """The specimen a section heading (or a model row's panel) names: "urine" for a urinalysis,
    "blood" for a blood gas, else None. `current`: the section the heading follows; a part of a
    urinalysis keeps it urine, and any other heading ends it (a chemistry section after a
    urinalysis is blood again)."""
    if not title:
        return None
    if URINE_SECTION_RE.search(title):
        return "urine"
    if GAS_SECTION_RE.search(title):
        return "blood"
    if current == "urine" and URINE_PART_RE.search(title):
        return "urine"
    return None
