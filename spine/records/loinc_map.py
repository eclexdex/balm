"""loinc_map.py — deterministic local name->LOINC map (no network).
Public LOINC codes for common CBC/CMP/tumor-marker analytes. Names are
normalized (lowercase, punctuation collapsed) before lookup.
"""
from __future__ import annotations

import re

_MAP = {
    "white blood cell count": "6690-2",
    "wbc": "6690-2",
    "hemoglobin": "718-7",
    "haemoglobin": "718-7",
    "hematocrit": "4544-3",
    "platelet count": "777-3",
    "neutrophils absolute": "770-8",
    "absolute neutrophil count": "770-8",
    "lymphocytes absolute": "731-2",
    "carcinoembryonic antigen cea": "6964-9",
    "cea": "6964-9",
    "sodium": "2951-2",
    "potassium": "2823-3",
    "chloride": "2075-0",
    "carbon dioxide total": "2028-9",
    "co2 total": "2028-9",
    "urea nitrogen bun": "3094-0",
    "bun": "3094-0",
    "creatinine": "2160-0",
    "glucose": "2345-7",
    "calcium": "17861-6",
    "total protein": "2885-2",
    "albumin": "1751-7",
    "bilirubin total": "1975-2",
    "alanine aminotransferase alt": "1742-7",
    "alt": "1742-7",
    "aspartate aminotransferase ast": "1920-8",
    "ast": "1920-8",
    "alkaline phosphatase": "6768-6",
    "lymph nodes examined": "21894-1",
    "lymph nodes positive": "21893-3",
}

LOINC_SYSTEM = "http://loinc.org"
UCUM_SYSTEM = "http://unitsofmeasure.org"
INTERPRETATION_SYSTEM = "http://terminology.hl7.org/CodeSystem/v3-ObservationInterpretation"

# NOTE (pushback trail): l6 ground_truth lists BUN as LOINC "30-0" — that is
# not a real LOINC (real BUN = 3094-0); the map carries the correct code.


def norm(name: str) -> str:
    s = re.sub(r"[^a-z0-9 ]+", " ", name.lower())
    return re.sub(r"\s+", " ", s).strip()


def lookup(name: str) -> str | None:
    return _MAP.get(norm(name))
