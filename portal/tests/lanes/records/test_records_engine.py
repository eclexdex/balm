"""Records engine unit tests: validators, FHIR parser, store, exports."""
from __future__ import annotations

import json

import pytest

from balm.core import db as db_mod
from balm.core.crypto import keyring
from balm.lanes.records import engine


# ------------------------------------------------------------ validators
@pytest.mark.parametrize("code,sysname,ok", [
    ("718-7", "loinc", True),
    ("7187", "loinc", True),
    ("195967001", "snomed", True),
    ("195967", "snomed", True),
    ("861004", "rxnorm", True),
    ("208", "cvx", True),
    ("LOCAL-1.a", "local", True),
    ("", "none", True),
    # bad shapes
    ("718 -7", "loinc", False),
    ("abc", "snomed", False),
    ("12345", "snomed", False),          # too short for SNOMED
    ("195967001000198x", "snomed", False),
    ("861004x", "rxnorm", False),
    ("", "snomed", False),               # code required
    ("718-7", "none", False),            # none cannot carry a code
    ("718-7", "bogus", False),
])
def test_code_shapes(code, sysname, ok):
    if ok:
        c, s = engine.check_code(code, sysname)
        assert c == code.strip() and s == sysname
    else:
        with pytest.raises(engine.BadParam):
            engine.check_code(code, sysname)


def test_kind_status_validation():
    assert engine.check_kind("problem") == "problem"
    with pytest.raises(engine.BadParam):
        engine.check_kind("diagnosis")
    assert engine.check_status(None, "problem") == "active"
    assert engine.check_status("resolved", "problem") == "resolved"
    with pytest.raises(engine.BadParam):
        engine.check_status("completed", "problem")  # not a problem status
    with pytest.raises(engine.BadParam):
        engine.check_status("weird", "allergy")


@pytest.mark.parametrize("dt,ok", [
    ("2026-01-02", True), ("2026-01-02T08:30:00Z", True),
    ("2026-01-02T08:30:00+05:00", True), ("2026-01-02 08:30", True),
    (None, True), ("", True),
    ("2026-13-02", False), ("not-a-date", False), ("26-1-2", False),
    ("2026-01-02T99:00:00Z", False),
])
def test_effective_dt_shapes(dt, ok):
    if ok:
        assert engine.check_dt(dt) in (None,) or isinstance(
            engine.check_dt(dt), str)
    else:
        with pytest.raises(engine.BadParam):
            engine.check_dt(dt)


def test_value_limits():
    assert engine.check_value(None) is None
    assert engine.check_value({}) is None
    assert engine.check_value({"dose": "10 mg"}) == {"dose": "10 mg"}
    with pytest.raises(engine.BadParam):
        engine.check_value([1, 2])  # must be an object
    deep = v = {}
    for _ in range(10):
        v["n"] = {}
        v = v["n"]
    with pytest.raises(engine.BadParam):
        engine.check_value(deep)
    with pytest.raises(engine.BadParam):
        engine.check_value({"x": "y" * 10000})
    # total-bytes cap: every piece is small, the whole exceeds 8 KB
    wide = {f"note_{i:03d}": "synthetic " * 14 for i in range(60)}
    assert len(json.dumps(wide)) > engine.VALUE_MAX_BYTES
    with pytest.raises(engine.BadParam):
        engine.check_value(wide)


# ---------------------------------------------------------- FHIR parser
def synthetic_bundle():
    return {
        "resourceType": "Bundle", "type": "collection",
        "entry": [
            {"resource": {"resourceType": "Patient", "id": "synth-1",
                          "name": [{"text": "Synthetic Patient"}],
                          "birthDate": "1990-04-01"}},
            {"resource": {"resourceType": "Condition", "id": "c1",
                          "code": {"coding": [{
                              "system": "http://snomed.info/sct",
                              "code": "195967001",
                              "display": "Asthma (synthetic)"}]},
                          "clinicalStatus": {"coding": [{"code": "active"}]},
                          "onsetDateTime": "2024-03-01",
                          "severity": {"text": "mild"}}},
            {"resource": {"resourceType": "AllergyIntolerance", "id": "a1",
                          "code": {"coding": [{
                              "system": "http://snomed.info/sct",
                              "code": "419263009",
                              "display": "Peanut allergy (synthetic)"}]},
                          "criticality": "high",
                          "reaction": [{"manifestation": {
                              "text": "Urticaria (synthetic)"}}],
                          "onsetDateTime": "2019-07-11"}},
            {"resource": {"resourceType": "Immunization", "id": "i1",
                          "status": "completed",
                          "vaccineCode": {"coding": [{
                              "system": "http://hl7.org/fhir/sid/cvx",
                              "code": "208",
                              "display": "Synthetic vaccine"}]},
                          "occurrenceDateTime": "2021-02-20",
                          "lotNumber": "SYN-001"}},
            {"resource": {"resourceType": "Procedure", "id": "p1",
                          "status": "completed",
                          "code": {"coding": [{
                              "system": "http://snomed.info/sct",
                              "code": "34068001",
                              "display": "Synthetic procedure"}]},
                          "performedDateTime": "2023-05-05"}},
            # skipped classes and malformed entries
            {"resource": {"resourceType": "Observation", "id": "o1"}},
            {"resource": {"resourceType": "MedicationRequest", "id": "m1"}},
            {"resource": {"resourceType": "Condition", "id": "c2",
                          "code": {"text": "Text-only synthetic condition"}}},
            {"resource": None},
            None,
        ],
    }


def test_parse_fhir_bundle_happy_path():
    items, report = engine.parse_fhir_bundle(synthetic_bundle())
    kinds = sorted(i["kind"] for i in items)
    assert kinds == ["allergy", "immunization", "problem", "problem",
                     "procedure"]
    assert report["entries"] == 10
    assert report["created"] == 5
    assert report["supported"] == 5
    assert report["skipped"] == 4  # Observation, MedicationRequest,
    #                               resource:null entry, null entry
    assert report["skipped_kinds"].get("Observation") == 1
    assert report["patient"] == {"id": "synth-1",
                                 "name": "Synthetic Patient",
                                 "birth_date": "1990-04-01"}
    by_id = {i["display"]: i for i in items}
    ast = by_id["Asthma (synthetic)"]
    assert ast["code"] == "195967001" and ast["code_system"] == "snomed"
    assert ast["status"] == "active" and ast["effective_dt"] == "2024-03-01"
    assert ast["value"]["severity"] == "mild"
    assert ast["source"] == "fhir_import"
    vac = by_id["Synthetic vaccine"]
    assert vac["kind"] == "immunization" and vac["code_system"] == "cvx"
    assert vac["value"]["lot"] == "SYN-001"
    # text-only condition has no code but registers by display
    txt = by_id["Text-only synthetic condition"]
    assert txt["code"] == "" and txt["code_system"] == "none"


def test_parse_fhir_dedupe_and_bad_dates():
    b = synthetic_bundle()
    b["entry"].append(dict(b["entry"][1]))  # exact duplicate Condition
    b["entry"].append({"resource": {
        "resourceType": "Procedure", "status": "completed",
        "performedDateTime": "yesterday",  # malformed date
        "code": {"coding": [{"system": "http://loinc.org",
                             "code": "718-7",
                             "display": "Synthetic lab proc"}]}}})
    items, report = engine.parse_fhir_bundle(b)
    assert report["duplicates"] == 1
    proc = [i for i in items if i["display"] == "Synthetic lab proc"][0]
    assert proc["effective_dt"] is None
    assert proc["value"]["raw_effective_dt"] == "yesterday"


def test_parse_fhir_entry_cap_and_shapes():
    with pytest.raises(engine.BadParam):
        engine.parse_fhir_bundle({"entry": [{}] * 501})
    with pytest.raises(engine.BadParam):
        engine.parse_fhir_bundle([1, 2, 3])
    with pytest.raises(engine.BadParam):
        engine.parse_fhir_bundle("nope")
    # a single bare resource wraps itself
    items, rep = engine.parse_fhir_bundle(
        {"resourceType": "Condition", "code": {"text": "Solo"}})
    assert len(items) == 1 and rep["entries"] == 1


def test_fhir_roundtrip_export():
    items, _ = engine.parse_fhir_bundle(synthetic_bundle())
    for i, it in enumerate(items):
        it["id"] = f"r{i}"
    bundle = engine.fhir_bundle_for(items)
    re_items, rep = engine.parse_fhir_bundle(bundle)
    assert rep["created"] == len(items)
    assert rep["skipped"] == 0
    assert sorted(i["kind"] for i in re_items) == sorted(
        i["kind"] for i in items)
    orig = {(i["kind"], i["code"], i["display"]): i for i in items}
    for it in re_items:
        o = orig[(it["kind"], it["code"], it["display"])]
        assert it["status"] == o["status"]
        assert it["effective_dt"] == o["effective_dt"]


# ----------------------------------------------------------- store layer
@pytest.fixture()
def store(harness, member):
    con = db_mod.get_db()
    ukey = keyring.for_user(member.user["id"])
    return engine.Store(member.user["id"], con, ukey)


def _spec(**over):
    base = {"kind": "problem", "code": "195967001", "code_system": "snomed",
            "display": "Asthma (synthetic)", "status": "active",
            "effective_dt": "2024-03-01",
            "value": {"severity": "mild"}, "source": "manual"}
    base.update(over)
    return base


def test_store_item_roundtrip(store):
    it = store.create_item(_spec(), entered_by="uid-1")
    got = store.get(it["id"])
    assert got["display"] == "Asthma (synthetic)"
    assert got["value"] == {"severity": "mild"}
    assert got["code"] == "195967001"
    assert got["entered_by"] == "uid-1"
    assert got["source"] == "manual"


def test_store_list_filters(store):
    store.create_item(_spec())
    store.create_item(_spec(kind="allergy", code="419263009",
                            display="Peanut (synthetic)"))
    store.create_item(_spec(kind="medication", code="861004",
                            code_system="rxnorm", display="Synthetic med"))
    assert len(store.list()) == 3
    assert len(store.list(kind="problem")) == 1
    assert len(store.list(kind="allergy")) == 1
    got = store.list(q="peanut")
    assert len(got) == 1 and got[0]["kind"] == "allergy"
    got = store.list(q="ASTHMA")
    assert len(got) == 1
    got = store.list(q="861004")
    assert len(got) == 1 and got[0]["kind"] == "medication"


def test_store_update_and_status(store):
    it = store.create_item(_spec())
    upd = store.update(it["id"], {"status": "resolved", "value": None})
    assert upd["status"] == "resolved" and upd["value"] is None
    with pytest.raises(engine.BadParam):
        store.update(it["id"], {"status": "bogus"})
    with pytest.raises(engine.NotFound):
        store.update("missing", {"status": "resolved"})


def test_store_document_custody(store):
    doc = store.add_document(blob_id="b1", doc_kind="pdf",
                             mime="application/pdf", size=10,
                             sha256="ab" * 32, filename="lab.pdf",
                             label="Synthetic clinic letter",
                             entered_by="Dr Synthetic")
    got = store.get_document(doc["id"])
    assert got["sha256"] == "ab" * 32
    assert got["filename"] == "lab.pdf"
    assert got["entered_by_name"] == "Dr Synthetic"
    assert got["ocr_status"] == "none"
    # item linked to a document
    it = store.create_item(_spec(document_id=None), document_id=doc["id"])
    assert it["document_id"] == doc["id"]
    assert len(store.list(document_id=doc["id"])) == 1
    # unknown document link rejected
    with pytest.raises(engine.NotFound):
        store.create_item(_spec(), document_id="ghost")
    # delete doc unlinks items (SET NULL) but keeps them
    store.delete_document(doc["id"])
    assert store.get(it["id"])["document_id"] is None
    with pytest.raises(engine.NotFound):
        store.get_document(doc["id"])


def test_store_counts(store):
    store.create_item(_spec())
    store.create_item(_spec(kind="allergy", code="", code_system="none",
                            display="Dust (synthetic)"))
    store.add_document(blob_id="b", doc_kind="pdf", mime="application/pdf",
                       size=1, sha256="cd" * 32, filename="x.pdf")
    c = store.counts()
    assert c["total"] == 2
    assert c["by_kind"]["problem"] == 1 and c["by_kind"]["allergy"] == 1
    assert c["by_kind"]["medication"] == 0
    assert c["documents"] == 1
    assert c["last_added"]


def test_export_builders_deterministic(store):
    store.create_item(_spec())
    items = store.list()
    a = engine.build_items_json(items)
    b = engine.build_items_json(store.list())
    assert a == b and b"severity" in a
    fhir = json.loads(engine.build_fhir_json(items))
    assert fhir["resourceType"] == "Bundle"
    assert fhir["entry"][0]["resource"]["resourceType"] == "Condition"


def test_coded_concept_without_display_uses_its_text():
    """A coding with no display of its own takes the concept's text, so a
    vaccine reads by name instead of as its bare code."""
    item = engine.parse_fhir_entry({
        "resourceType": "Immunization", "status": "completed",
        "vaccineCode": {"text": "Flu shot (synthetic)",
                        "coding": [{"system": "http://hl7.org/fhir/sid/cvx",
                                    "code": "140"}]}})
    assert item["display"] == "Flu shot (synthetic)"
    assert (item["code"], item["code_system"]) == ("140", "cvx")
    # a coding's own display still wins over the concept text
    item = engine.parse_fhir_entry({
        "resourceType": "Condition",
        "code": {"text": "free text", "coding": [{
            "system": "http://snomed.info/sct", "code": "195967001",
            "display": "Asthma (synthetic)"}]}})
    assert item["display"] == "Asthma (synthetic)"
    # nothing readable at all: the code is the last resort
    item = engine.parse_fhir_entry({
        "resourceType": "Immunization",
        "vaccineCode": {"coding": [{
            "system": "http://hl7.org/fhir/sid/cvx", "code": "140"}]}})
    assert item["display"] == "140"


def test_sniff_upload_by_magic_bytes():
    assert engine.sniff_upload(b"%PDF-1.7 x") == ("pdf", "application/pdf")
    assert engine.sniff_upload(b"\x89PNG\r\n\x1a\nrest") == ("image", "image/png")
    assert engine.sniff_upload(b"\xff\xd8\xff\xe1rest") == ("image", "image/jpeg")
    for bad in (b"", b"plain text", b"PK\x03\x04zip", b"GIF89a", b"\x89PNG"):
        assert engine.sniff_upload(bad) is None


def test_item_key_is_kind_code_date_name():
    a = {"kind": "problem", "code": "1", "effective_dt": None, "display": "X"}
    assert engine.item_key(a) == engine.item_key({**a, "effective_dt": ""})
    assert engine.item_key(a) != engine.item_key({**a, "display": "Y"})
    assert engine.item_key(a) != engine.item_key({**a, "kind": "allergy"})
