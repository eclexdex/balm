"""balm.lanes.labs.engine.fhir — FHIR R4 Observation export (shape only, no
external validator in the sandbox; tests check structure + required fields).

Conventions:
  status: final when the value is human-confirmed (or two-voter accepted),
          preliminary while needs_confirm;
  valueQuantity uses the CANONICAL UCUM unit, valueString for qualitative;
  referenceRange carries low/high in the fact's range_unit (the unit of the
  exported value) + the range text;
  interpretation coding: H/L/HH/LL -> v3 ObservationInterpretation;
  note[0].text keeps the printed value verbatim + correction provenance so the
  export never loses the original (CONTRACT: confirm keeps the original).
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone

LOINC_SYS = "http://loinc.org"
UCUM_SYS = "http://unitsofmeasure.org"
V3_INTERP = "http://terminology.hl7.org/CodeSystem/v3-ObservationInterpretation"
OBS_CATEGORY = "http://terminology.hl7.org/CodeSystem/observation-category"

_INTERP = {"H": "H", "L": "L", "HH": "H", "LL": "L", "A": "A"}
LOINC_RE = re.compile(r"^\d{3,6}-\d$")


def observation(fact, *, patient_ref: str = "Patient/self",
                as_of: str | None = None, fact_id: str | None = None) -> dict:
    status = "preliminary" if fact.needs_confirm else "final"
    code_coding = []
    if fact.loinc and LOINC_RE.match(fact.loinc):
        code_coding.append({"system": LOINC_SYS, "code": fact.loinc,
                            "display": fact.loinc_display or fact.name})
    code: dict = {"text": fact.name_raw or fact.name}
    if code_coding:
        code["coding"] = code_coding

    value: dict
    if fact.value_kind in ("number", "comparator") and fact.canonical_value is not None:
        value = {"valueQuantity": {
            "value": _num(fact.canonical_value),
            "unit": fact.canonical_unit or fact.unit_ucum or "",
        }}
        if fact.canonical_unit:
            value["valueQuantity"]["system"] = UCUM_SYS
            value["valueQuantity"]["code"] = fact.canonical_unit
        if _COMPARATOR.get(fact.cmp or ""):
            # a censored result ("<0.01") is not the exact number: FHIR's own comparator
            value["valueQuantity"]["comparator"] = _COMPARATOR[fact.cmp]
    elif fact.value_kind == "comparator":
        value = {"valueString": fact.value_raw}
    else:
        value = {"valueString": fact.qual or fact.value_raw}

    eff = fact.collected or as_of or _now_iso()
    obs = {
        "resourceType": "Observation",
        "status": status,
        "category": [{"coding": [{"system": OBS_CATEGORY, "code": "laboratory"}]}],
        "code": code,
        "subject": {"reference": patient_ref},
        "effectiveDateTime": eff,
        **value,
    }
    # comparators also carry a comparison note
    if fact.value_kind == "comparator" and fact.canonical_value is not None:
        obs.setdefault("note", []).append({
            "text": f"printed as {fact.value_raw} (comparator)"})
    if fact.flag:
        obs["interpretation"] = [{"coding": [
            {"system": V3_INTERP, "code": _INTERP.get(fact.flag, fact.flag),
             "display": {"H": "High", "L": "Low", "HH": "Critical high",
                         "LL": "Critical low", "A": "Abnormal"}
             .get(fact.flag, fact.flag)}]}]
        if fact.flag in ("HH", "LL"):
            obs["interpretation"][0]["text"] = "critical"
    rr: dict = {}
    if fact.range_low is not None or fact.range_high is not None or fact.range_text:
        rr = {}
        # the unit the bounds are stated in (normalize.judge keeps it the unit
        # of the value as exported); never the value's unit by assumption
        range_unit = getattr(fact, "range_unit", None)
        if fact.range_low is not None:
            rr["low"] = {"value": _num(fact.range_low)}
            if range_unit:
                rr["low"]["unit"] = range_unit
                rr["low"].update({"system": UCUM_SYS, "code": range_unit})
        if fact.range_high is not None:
            rr["high"] = {"value": _num(fact.range_high)}
            if range_unit:
                rr["high"]["unit"] = range_unit
                rr["high"].update({"system": UCUM_SYS, "code": range_unit})
        if fact.range_text:
            rr["text"] = f"{fact.range_text} (source: {fact.range_source or 'unknown'})"
        obs["referenceRange"] = [rr]
    notes = []
    if fact.value_raw:
        notes.append({"text": f"printed value: {fact.value_raw}"
                               + (f" {fact.unit_raw}" if fact.unit_raw else "")})
    if fact.note:
        notes.append({"text": fact.note})
    if fact.original:
        notes.append({"text": (f"corrected; originally {fact.original.get('value_raw','')}"
                               f" {fact.original.get('unit_raw') or ''}").strip()})
    if fact.conv_rule:
        notes.append({"text": f"unit conversion: {fact.conv_rule}"})
    if notes:
        obs["note"] = obs.get("note", []) + notes
    obs["identifier"] = [{"system": "https://balm.example.com/labs",
                          "value": fact_id or getattr(fact, "fact_id", None) or fact.key}]
    return obs


# FHIR's Quantity.comparator codes, from the signs a report prints
_COMPARATOR = {"<": "<", ">": ">", "<=": "<=", ">=": ">=", "=<": "<=", "=>": ">=", "≤": "<=", "≥": ">="}
# fullUrl of a stored result: a UUID made from its id, so it is the same in every export
_RESULT_NS = uuid.UUID("5b0c7a46-4d43-5e6b-9a37-2f7c1f0b8e11")


def bundle(facts: list, *, patient_ref: str = "Patient/self", ids: list | None = None) -> dict:
    """`ids`: each fact's stored id, in order. Every Observation is named by its own result
    (fullUrl a urn:uuid made from the id, identifier the id): named by the test, all the
    glucose results of an export shared one fullUrl and one identifier (FHIR bdl-7), and an
    importer kept one of them. A fact with no id gets a fresh UUID."""
    entries = []
    for n, f in enumerate(facts):
        fid = (ids[n] if ids is not None else None) or getattr(f, "fact_id", None)
        full = uuid.uuid5(_RESULT_NS, fid) if fid else uuid.uuid4()
        entries.append({
            "fullUrl": f"urn:uuid:{full}",
            "resource": observation(f, patient_ref=patient_ref, fact_id=fid),
        })
    return {
        "resourceType": "Bundle",
        "type": "collection",
        "timestamp": _now_iso(),
        "total": len(entries),
        "entry": entries,
    }


def to_json(bundle_dict: dict) -> bytes:
    return (json.dumps(bundle_dict, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _num(v: float):
    r = round(v, 6)
    return int(r) if r == int(r) else r


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
