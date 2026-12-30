"""fhirio.py — Medplum FHIR writes (Observation, DocumentReference, Binary).

Auth: OAuth2 client_credentials from a credential JSON (env MEDPLUM_CC,
default: l1-casestore client-credentials file — read-only use, never copied into
this lane; token cached in memory and refreshed on 401).
All traffic via net.http_json (loopback Medplum only).
"""
from __future__ import annotations

import json
import os
import time
import urllib.parse

import net
import loinc_map as lm

MEDPLUM_BASE = os.environ.get("MEDPLUM_BASE", "http://127.0.0.1:18800")
FHIR = MEDPLUM_BASE + "/fhir/R4"
IDENT_SYSTEM = "urn:balm:spine-records"
BALM_CODE_SYSTEM = "urn:balm:spine-records:codes"
SNOMED_SYSTEM = "http://snomed.info/sct"

# --- RECORDS-FIX B2: radiology-axis ObservationProfiles ------------------
RADIAXIS_TYPES = {"impression", "follow_up_interval", "laterality", "urgency",
                  "qualitative_finding"}
IMPRESSION_LOINC = "19005-8"  # Radiology Imaging study [Impression] (narrative)
IMPRESSION_DISPLAY = "Radiology Imaging study [Impression] (narrative)"
# lane-owned LOINC-style axis codes (real LOINC does not define these
# observation shapes; never presented as loinc.org codings)
UCUM_TIME = {"d": "d", "day": "d", "days": "d", "wk": "wk", "week": "wk",
             "weeks": "wk", "mo": "mo", "month": "mo", "months": "mo",
             "y": "y", "year": "y", "years": "y"}
LATERALITY_CODES = {"right": ("24028007", "Right"),
                    "left": ("7771000", "Left"),
                    "bilateral": ("51440002", "Bilateral")}
STATE_CODES = {"present": ("52101004", "Present"),
               "absent": ("261665006", "Absent")}

_token = {"access_token": None, "expires_at": 0}


def _cc_path() -> str:
    return os.environ.get(
        "MEDPLUM_CC",
        "~/balm-suite/l1-casestore/client-credentials-s2.json")


def _token_from_client_credentials() -> str:
    cc = json.load(open(_cc_path(), encoding="utf-8"))
    data = urllib.parse.urlencode({
        "grant_type": "client_credentials",
        "client_id": cc["client_id"],
        "client_secret": cc["client_secret"],
    }).encode()
    status, resp = net.http_json(
        "POST", cc["token_endpoint"], raw_body=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"}, timeout=30)
    if status != 200:
        raise RuntimeError(f"medplum token HTTP {status}")
    _token["access_token"] = resp["access_token"]
    _token["expires_at"] = time.time() + resp.get("expires_in", 300) - 30
    return _token["access_token"]


def _bearer() -> str:
    if _token["access_token"] is None or time.time() > _token["expires_at"]:
        _token_from_client_credentials()
    return _token["access_token"]


def _fhir(method: str, path: str, resource: dict | None = None,
          raw: bytes | None = None, ctype: str = "application/fhir+json"):
    url = FHIR + path
    status, resp = net.http_json(
        method, url, raw_body=raw if raw is not None else
        (json.dumps(resource).encode() if resource is not None else None),
        headers={"Authorization": "Bearer " + _bearer(), "Content-Type": ctype},
        timeout=60)
    if status not in (200, 201):
        raise RuntimeError(f"FHIR {method} {path} -> {status}: {str(resp)[:400]}")
    return resp


def create_binary(content: bytes, content_type: str) -> str:
    # Medplum: Binary create with security-label to allow unauthenticated-ish
    # writes is not needed here; token covers it.
    resp = _fhir("POST", "/Binary", raw=content, ctype=content_type)
    return resp["id"]


def create_document_reference(case_id: str, patient_ref: str, title: str,
                              binary_id: str, content_type: str,
                              doc_type_loinc: str, ingest_id: str,
                              effective: str | None,
                              doc_status: str | None = None) -> dict:
    # VOTER-FAIL: doc_status sets FHIR DocumentReference.docStatus
    # (preliminary = extraction incomplete, queued for re-extraction).
    # None (normal path) omits the element — existing writes unchanged.
    dr = {
        "resourceType": "DocumentReference",
        "status": "current",
        "identifier": [{"system": IDENT_SYSTEM, "value": f"{ingest_id}:doc"}],
        "type": {"coding": [{"system": lm.LOINC_SYSTEM, "code": doc_type_loinc}]},
        "subject": {"reference": patient_ref},
        "content": [{
            "attachment": {
                "contentType": content_type,
                "url": f"Binary/{binary_id}",
                "title": title,
            }}],
    }
    if effective:
        dr["date"] = effective
    if doc_status:
        dr["docStatus"] = doc_status
    return _fhir("POST", "/DocumentReference", dr)


def _ref_range(item: dict) -> list | None:
    ref = item.get("ref_range")
    if not ref:
        return None
    import re as _re
    parts = [p for p in _re.split(r"[-–—to]+", ref) if p.strip()]
    try:
        if len(parts) == 2:
            return [{
                "low": {"value": float(parts[0]), "unit": item.get("unit")},
                "high": {"value": float(parts[1]), "unit": item.get("unit")},
            }]
    except ValueError:
        pass
    return None


def _interpretation(flag: str | None) -> list | None:
    if not flag:
        return None
    f = flag.strip().upper()
    if f not in ("H", "L", "HH", "LL"):
        return None
    return [{"coding": [{"system": lm.INTERPRETATION_SYSTEM, "code": f}]}]


def _balm_code(code: str, display: str) -> dict:
    return {"coding": [{"system": BALM_CODE_SYSTEM, "code": code,
                        "display": display}]}


def _radiaxis_resource(case_id: str, patient_ref: str, item: dict,
                       doc_ref_id: str, ingest_id: str,
                       effective: str | None, status: str) -> dict:
    """RECORDS-FIX B2: structured ObservationProfiles for the radiology
    axis. Codes: impression carries real LOINC 19005-8; the other axes
    carry lane-owned codes (BALM_CODE_SYSTEM) plus SNOMED CT value codes
    for laterality (24028007 Right / 7771000 Left / 51440002 Bilateral)
    and present/absent (52101004 / 261665006). Urgency records
    report-stated and derived as SEPARATE components — the case-study
    paper turns on never confusing them."""
    t = item.get("type")
    name = item["name"]
    obs = {
        "resourceType": "Observation",
        "status": status,
        "category": [{"coding": [{
            "system": "http://terminology.hl7.org/CodeSystem/observation-category",
            "code": "imaging"}]}],
        "code": {"coding": [], "text": name},
        "subject": {"reference": patient_ref},
        "identifier": [{"system": IDENT_SYSTEM, "value": f"{ingest_id}:{name}"}],
        "derivedFrom": [{"reference": f"DocumentReference/{doc_ref_id}"}],
    }
    if effective:
        obs["effectiveDateTime"] = effective

    if t == "impression":
        obs["code"]["coding"] = [
            {"system": lm.LOINC_SYSTEM, "code": IMPRESSION_LOINC,
             "display": IMPRESSION_DISPLAY},
            {"display": name}]
        obs["valueString"] = item.get("value") or ""
        return obs

    if t == "follow_up_interval":
        obs["code"]["coding"] = [
            {"system": BALM_CODE_SYSTEM, "code": "follow-up-interval",
             "display": "Recommended follow-up interval"},
            {"display": name}]
        comps = []
        if item.get("interval") is not None:
            try:
                v = float(str(item["interval"]).strip())
            except (TypeError, ValueError):
                v = None
            u = UCUM_TIME.get(str(item.get("interval_unit") or "").strip().lower())
            if v is not None and u:
                comps.append({"code": _balm_code("interval",
                                                 "Follow-up interval length"),
                              "valueQuantity": {"value": v, "unit": u,
                                                "system": lm.UCUM_SYSTEM,
                                                "code": u}})
        if item.get("routine_urgent"):
            ru = str(item["routine_urgent"]).strip().lower()
            comps.append({"code": _balm_code("followup-priority",
                                             "Follow-up priority"),
                          "valueCodeableConcept": {
                              "coding": [{"system": BALM_CODE_SYSTEM,
                                          "code": ru,
                                          "display": ru.capitalize()}],
                              "text": ru}})
        if comps:
            obs["component"] = comps
        else:
            obs["valueString"] = str(item.get("value") or "")
        return obs

    if t == "laterality":
        obs["code"]["coding"] = [
            {"system": BALM_CODE_SYSTEM, "code": "laterality",
             "display": "Laterality"},
            {"display": name}]
        lat = str(item.get("laterality") or item.get("value") or "").strip().lower()
        code, disp = LATERALITY_CODES.get(lat, (None, lat.capitalize()))
        coding = [{"display": disp}]
        if code:
            coding[0] = {"system": SNOMED_SYSTEM, "code": code, "display": disp}
        obs["valueCodeableConcept"] = {"coding": coding,
                                       "text": item.get("value") or lat}
        return obs

    if t == "urgency":
        obs["code"]["coding"] = [
            {"system": BALM_CODE_SYSTEM, "code": "urgency",
             "display": "Report urgency"},
            {"display": name}]
        comps = []
        if item.get("stated"):
            comps.append({"code": _balm_code("urgency-stated",
                                             "Urgency, report-stated"),
                          "valueString": str(item["stated"])})
        if item.get("derived"):
            comps.append({"code": _balm_code("urgency-derived",
                                             "Urgency, derived"),
                          "valueString": str(item["derived"])})
        if comps:
            obs["component"] = comps
        else:
            obs["valueString"] = str(item.get("value") or "")
        return obs

    if t == "qualitative_finding":
        code = lm.lookup(name)
        coding = []
        if code:
            coding.append({"system": lm.LOINC_SYSTEM, "code": code})
        coding.append({"display": name})
        obs["code"]["coding"] = coding
        state = str(item.get("state") or "").strip().lower()
        if state in STATE_CODES:
            sc, sd = STATE_CODES[state]
            obs["valueCodeableConcept"] = {
                "coding": [{"system": SNOMED_SYSTEM, "code": sc, "display": sd}],
                "text": item.get("value") or state}
        else:
            obs["valueString"] = str(item.get("value") or "")
        comps = []
        if item.get("modifier"):
            comps.append({"code": _balm_code("modifier", "Finding modifier"),
                          "valueString": str(item["modifier"])})
        if comps:
            obs["component"] = comps
        return obs

    # unknown axis type — degrade honestly to the legacy shape
    return _legacy_resource(case_id, patient_ref, item, doc_ref_id,
                            ingest_id, effective, status)


def _legacy_resource(case_id: str, patient_ref: str, item: dict,
                     doc_ref_id: str, ingest_id: str, effective: str | None,
                     status: str) -> dict:
    name = item["name"]
    code = lm.lookup(name)
    coding = [{"system": lm.LOINC_SYSTEM, "code": code}] if code else []
    coding.append({"display": name})
    obs = {
        "resourceType": "Observation",
        "status": status,
        "category": [{"coding": [{
            "system": "http://terminology.hl7.org/CodeSystem/observation-category",
            "code": "laboratory"}]}],
        "code": {"coding": coding, "text": name},
        "subject": {"reference": patient_ref},
        "identifier": [{"system": IDENT_SYSTEM, "value": f"{ingest_id}:{name}"}],
        "derivedFrom": [{"reference": f"DocumentReference/{doc_ref_id}"}],
    }
    if effective:
        obs["effectiveDateTime"] = effective
    value = str(item.get("value"))
    try:
        vq = {"value": float(value)}
        if item.get("unit"):
            vq["unit"] = item["unit"]
            vq["system"] = lm.UCUM_SYSTEM
            vq["code"] = item["unit"]
        obs["valueQuantity"] = vq
    except ValueError:
        obs["valueString"] = value
    rr = _ref_range(item)
    if rr:
        obs["referenceRange"] = rr
    interp = _interpretation(item.get("flag"))
    if interp:
        obs["interpretation"] = interp
    return obs


def observation_resource(case_id: str, patient_ref: str, item: dict,
                         doc_ref_id: str, ingest_id: str,
                         effective: str | None,
                         status: str = "final") -> dict:
    """Build an Observation. Legacy lab/med/finding items keep the exact
    wave-1 shape. RECORDS-FIX B2: radiology-axis items build structured
    ObservationProfiles (impression/follow_up_interval/laterality/urgency/
    qualitative_finding); `status` lets the fused-voter caller mark
    single-attestation-by-design items preliminary."""
    if item.get("type") in RADIAXIS_TYPES:
        return _radiaxis_resource(case_id, patient_ref, item, doc_ref_id,
                                  ingest_id, effective, status)
    name = item["name"]
    code = lm.lookup(name)
    coding = [{"system": lm.LOINC_SYSTEM, "code": code}] if code else []
    coding.append({"display": name})
    obs = {
        "resourceType": "Observation",
        "status": status,
        "category": [{"coding": [{
            "system": "http://terminology.hl7.org/CodeSystem/observation-category",
            "code": "laboratory"}]}],
        "code": {"coding": coding, "text": name},
        "subject": {"reference": patient_ref},
        "identifier": [{"system": IDENT_SYSTEM, "value": f"{ingest_id}:{name}"}],
        "derivedFrom": [{"reference": f"DocumentReference/{doc_ref_id}"}],
    }
    if effective:
        obs["effectiveDateTime"] = effective
    value = str(item.get("value"))
    try:
        vq = {"value": float(value)}
        if item.get("unit"):
            vq["unit"] = item["unit"]
            vq["system"] = lm.UCUM_SYSTEM
            vq["code"] = item["unit"]
        obs["valueQuantity"] = vq
    except ValueError:
        obs["valueString"] = value
    rr = _ref_range(item)
    if rr:
        obs["referenceRange"] = rr
    interp = _interpretation(item.get("flag"))
    if interp:
        obs["interpretation"] = interp
    return obs


def create_observation(obs: dict) -> dict:
    return _fhir("POST", "/Observation", obs)


def status_fail(st: int) -> bool:
    return st not in (200, 201)


def search_observations(patient_ref: str, ingest_id: str) -> list[dict]:
    """Medplum 5.2.9 does not index Observation.identifier for token search
    (verified: sys|value, prefix, and bare-value all return 0 while the
    resources exist) — so read back by subject and filter client-side."""
    st, bundle = net.http_json(
        "GET", FHIR + "/Observation?subject=" + patient_ref + "&_count=500",
        headers={"Authorization": "Bearer " + _bearer()}, timeout=30)
    if status_fail(st):
        raise RuntimeError(f"Observation search {st}")
    out = []
    for e in bundle.get("entry", []):
        r = e.get("resource", {})
        for ident in r.get("identifier", []):
            if ident.get("system") == IDENT_SYSTEM and \
                    str(ident.get("value", "")).startswith(ingest_id + ":"):
                out.append(e)
                break
    return out
