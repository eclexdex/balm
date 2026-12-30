"""S4-L1c step 3: create SYNTHETIC mCODE-4.0.0 resources through provenance_bridge.py
and run $validate against the loaded mCODE profiles. Includes controls:
 - base-shape control (unknown element must error -> proves $validate runs),
 - profile-enforcement probe (tumor-marker-test without value[x]: min=1 only in profile).
Everything synthetic ('Dana Whitfield' persona, invented MRN); no real data.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

LANE = Path(os.environ.get("BALM_CASESTORE_HOME") or Path(__file__).resolve().parent).expanduser()
sys.path.insert(0, str(LANE))
from provenance_bridge import ProvenanceBridge, EzraChain, LOG_PATH  # noqa: E402

MCS = "http://hl7.org/fhir/us/mcode/StructureDefinition/"
OUT = LANE / "outputs" / "s4-validate-results.json"
bridge = ProvenanceBridge()
results = {}

PAT = {
    "resourceType": "Patient",
    "meta": {"profile": [MCS + "mcode-cancer-patient"]},
    "identifier": [{"use": "usual", "type": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/v2-0203", "code": "MR"}]},
                    "system": "urn:balm:synthetic-mrn", "value": "SYN-000-4242"}],
    "name": [{"family": "Whitfield", "given": ["Dana"]}],
    "gender": "female",
    "birthDate": "1962-07-19",
    "address": [{"line": ["1 Example Way"], "city": "Example City", "state": "XX", "postalCode": "00000", "country": "US"}],
    "telecom": [{"system": "phone", "value": "tel:+15555550100"}],
}

COND = {
    "resourceType": "Condition",
    "meta": {"profile": [MCS + "mcode-primary-cancer-condition"]},
    "extension": [{
        "url": MCS + "mcode-histology-morphology-behavior",
        "valueCodeableConcept": {"coding": [{"system": "http://snomed.info/sct", "code": "1755008",
                                             "display": "Adenocarcinoma, NOS (morphologic abnormality)"}]}}],
    "clinicalStatus": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/condition-clinical", "code": "active"}]},
    "verificationStatus": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/condition-ver-status", "code": "confirmed"}]},
    "category": [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/condition-category", "code": "problem-list-item"}]}],
    "code": {"coding": [{"system": "http://hl7.org/fhir/sid/icd-10-cm", "code": "C18.7",
                         "display": "Malignant neoplasm of sigmoid colon"}]},
    "subject": {"reference": "Patient/PATID"},
    "onsetDateTime": "2023-04-12",
    "recordedDate": "2023-04-18",
}

OBS = {
    "resourceType": "Observation",
    "meta": {"profile": [MCS + "mcode-tumor-marker-test"]},
    "status": "final",
    "category": [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/observation-category", "code": "laboratory"}]}],
    "code": {"coding": [{"system": "http://loinc.org", "code": "2039-6",
                         "display": "Carcinoembryonic Ag [Mass/volume] in Serum or Plasma"}]},
    "subject": {"reference": "Patient/PATID"},
    "effectiveDateTime": "2026-10-20",
    "valueQuantity": {"value": 8.4, "unit": "ng/mL", "system": "http://unitsofmeasure.org", "code": "ng/mL"},
}

STAGE = {
    "resourceType": "Observation",
    "meta": {"profile": [MCS + "mcode-cancer-stage"]},
    "status": "final",
    "category": [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/observation-category", "code": "survey"}]}],
    "code": {"coding": [{"system": "http://ncicb.nci.nih.gov/xml/owl/EVS/Thesaurus.owl", "code": "C177555",
                         "display": "AJCC v8 Clinical Stage"}]},
    "subject": {"reference": "Patient/PATID"},
    "focus": [{"reference": "Condition/CONDID"}],
    "effectiveDateTime": "2023-04-20",
    "valueCodeableConcept": {"coding": [{"system": "http://snomed.info/sct", "code": "1222806003",
                                         "display": "American Joint Committee on Cancer stage IIIC (qualifier value)"}]},
    "method": {"coding": [{"system": "http://snomed.info/sct", "code": "897275008",
                           "display": "American Joint Commission on Cancer, Cancer Staging Manual, 8th edition neoplasm staging system (tumor staging)"}]},
}

def show(label, r):
    results[label] = r
    OUT.write_text(json.dumps(results, indent=1))

# --- create the four resources (bridge = chain + Provenance) ---
r = bridge.write(PAT, detail="mcode CancerPatient (synthetic)")
pat_id = r["resource"]["id"] if r.get("ok") else None
show("create_CancerPatient", {k: r.get(k) for k in ("ok", "status", "provenance_status")} | {"id": pat_id})
print("Patient:", r.get("status"), "id", pat_id)
time.sleep(0.4)
COND["subject"]["reference"] = f"Patient/{pat_id}"
r = bridge.write(COND, detail="mcode PrimaryCancerCondition (synthetic sigmoid colon adenocarcinoma)")
cond_id = r["resource"]["id"] if r.get("ok") else None
show("create_PrimaryCancerCondition", {k: r.get(k) for k in ("ok", "status", "provenance_status")} | {"id": cond_id})
print("Condition:", r.get("status"), "id", cond_id)
time.sleep(0.4)
OBS["subject"]["reference"] = f"Patient/{pat_id}"
STAGE["subject"]["reference"] = f"Patient/{pat_id}"
STAGE["focus"][0]["reference"] = f"Condition/{cond_id}"
r = bridge.write(OBS, detail="mcode TumorMarkerTest CEA (synthetic)")
obs_id = r["resource"]["id"] if r.get("ok") else None
show("create_TumorMarkerTest", {k: r.get(k) for k in ("ok", "status", "provenance_status")} | {"id": obs_id})
print("Observation CEA:", r.get("status"), "id", obs_id)
time.sleep(0.4)
r = bridge.write(STAGE, detail="mcode CancerStage AJCC v8 clinical stage III (synthetic)")
stg_id = r["resource"]["id"] if r.get("ok") else None
show("create_CancerStage", {k: r.get(k) for k in ("ok", "status", "provenance_status")} | {"id": stg_id})
print("Observation stage:", r.get("status"), "id", stg_id)
time.sleep(0.4)

# --- $validate against the profiles (type-level op, meta.profile carries the profile) ---
def validate(label, resource, type_level=True):
    path = ("Observation" if resource["resourceType"] == "Observation" else resource["resourceType"]) + "/$validate" if type_level else "$validate"
    st, outcome = bridge.fhir("POST", path, resource)
    results[label] = {"http": st, "operationOutcome": outcome}
    OUT.write_text(json.dumps(results, indent=1))
    print(f"\n== $validate {label}: HTTP {st}")
    issues = outcome.get("issue", [])
    if not issues:
        print("   issue[]: (empty) -> server reports valid")
    for i in issues:
        print("   -", i.get("severity"), "|", i.get("code"), "|", i.get("expression"), "|", i.get("details", {}).get("text") or i.get("diagnostics"))
    return st, issues

time.sleep(0.4)
validate("validate_CancerPatient", PAT | {"id": pat_id})
time.sleep(0.4)
validate("validate_PrimaryCancerCondition", COND | {"id": cond_id})
time.sleep(0.4)
validate("validate_TumorMarkerTest_CEA", OBS | {"id": obs_id})
time.sleep(0.4)
validate("validate_CancerStage", STAGE | {"id": stg_id})
time.sleep(0.4)

# --- control 1: base-shape violation (unknown element) must be caught ---
bad = dict(PAT); bad["bogusElement"] = "x"
validate("control_base_shape_violation", bad)
time.sleep(0.4)

# --- control 2: profile probe — tumor marker test WITHOUT value[x] (min=1 in mCODE profile, 0 in base) ---
probe = dict(OBS); probe.pop("valueQuantity")
st, issues = validate("probe_profile_missing_value", probe)
print("\nPROFILE-ENFORCEMENT VERDICT:",
      "profile enforced" if issues else "NOT enforced (base-shape validation only)")

# --- confirm the profile itself is in the store ---
st, f = bridge.fhir("GET", "StructureDefinition?url=" + MCS + "mcode-cancer-patient")
print("\nSD search mcode-cancer-patient:", st, "entries:", f.get("total"))
st, f = bridge.fhir("GET", "ValueSet?url=http://hl7.org/fhir/us/mcode/ValueSet/mcode-tumor-marker-test-vs")
print("VS search mcode-tumor-marker-test-vs:", st, "entries:", f.get("total"))
print("chain verify:", EzraChain.verify_chain(LOG_PATH))
print("\nreceipt output:", OUT)
