"""FHIR R4 Observation export shape."""
from __future__ import annotations

import json

import pytest

from balm.lanes.labs.engine import fhir
from balm.lanes.labs.engine.normalize import Fact


def mk(**over):
    base = dict(key="glu", group="glu_serum", name="Glucose", name_raw="Glucose",
                loinc="2345-7", loinc_display="Glucose [Mass/volume] in Serum or Plasma",
                panel="Metabolic Panel", value_raw="102", value_kind="number",
                number=102.0, cmp=None, qual=None, unit_raw="mg/dL",
                unit_ucum="mg/dL", canonical_value=102.0, canonical_unit="mg/dL",
                conv_rule=None, range_raw="70-99 mg/dL", range_low=70.0,
                range_high=99.0, range_text="70 - 99", range_source="report",
                flag="H", critical=False)
    base.update(over)
    return Fact(**base)


def test_observation_required_fields():
    o = fhir.observation(mk())
    assert o["resourceType"] == "Observation"
    assert o["status"] == "final"
    assert o["code"]["coding"][0]["system"] == "http://loinc.org"
    assert o["code"]["coding"][0]["code"] == "2345-7"
    assert o["subject"]["reference"] == "Patient/self"
    assert o["effectiveDateTime"]
    vq = o["valueQuantity"]
    assert vq["value"] == 102 and vq["code"] == "mg/dL"
    assert vq["system"] == "http://unitsofmeasure.org"
    assert o["category"][0]["coding"][0]["code"] == "laboratory"


def test_status_preliminary_when_needs_confirm():
    o = fhir.observation(mk(needs_confirm=True))
    assert o["status"] == "preliminary"


def test_reference_range_with_source():
    o = fhir.observation(mk())
    rr = o["referenceRange"][0]
    assert rr["low"]["value"] == 70 and rr["high"]["value"] == 99
    assert "report" in rr["text"]


def test_interpretation_coding_high():
    o = fhir.observation(mk(flag="H"))
    cod = o["interpretation"][0]["coding"][0]
    assert cod["code"] == "H" and cod["display"] == "High"


def test_interpretation_critical():
    o = fhir.observation(mk(flag="HH", critical=True))
    assert o["interpretation"][0]["coding"][0]["code"] == "H"
    assert o["interpretation"][0]["text"] == "critical"


def test_qualitative_value_string():
    o = fhir.observation(mk(value_kind="qual", qual="Negative", flag=None,
                            canonical_value=None, number=None))
    assert o["valueString"] == "Negative"
    assert "valueQuantity" not in o


def test_comparator_note_and_quantity():
    o = fhir.observation(mk(cmp="<", value_raw="<40", value_kind="comparator"))
    assert any("printed as <40" in n["text"] for n in o["note"])


def test_correction_provenance_in_notes():
    o = fhir.observation(mk(original={"value_raw": "107", "unit_raw": "mg/dL",
                                      "number": 107.0, "canonical_value": 107.0}))
    assert any("originally 107" in n["text"] for n in o["note"])


def test_printed_value_note_never_lost():
    o = fhir.observation(mk())
    assert any("printed value: 102" in n["text"] for n in o["note"])


def test_invalid_loinc_dropped_from_coding():
    o = fhir.observation(mk(loinc="not-a-code"))
    assert "coding" not in o["code"] or all(
        c["system"] != "http://loinc.org" for c in o["code"].get("coding", []))
    assert o["code"]["text"]


def test_unit_conversion_note():
    o = fhir.observation(mk(conv_rule="glu_serum:mmol/L->mg/dL x18.016"))
    assert any("unit conversion" in n["text"] for n in o["note"])


def test_bundle_shape():
    b = fhir.bundle([mk(), mk(group="na", key="na", loinc="2951-2")])
    assert b["resourceType"] == "Bundle" and b["type"] == "collection"
    assert b["total"] == 2 and len(b["entry"]) == 2
    assert b["entry"][0]["fullUrl"].startswith("urn:uuid:")
    data = json.loads(fhir.to_json(b))
    assert data["total"] == 2


def test_identifier_present():
    o = fhir.observation(mk())
    assert o["identifier"][0]["system"].startswith("https://")
