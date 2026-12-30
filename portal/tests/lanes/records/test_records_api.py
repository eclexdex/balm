"""Records lane API tests through the harness (CONTRACT §11).

Auth required, CSRF, wrong-user isolation -> 404, consent required, audit
rows with valid meta, timeline emitted, FHIR import, PDF custody, OCR
id-link (with and without the labs lane), card tile, E1 export hook.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

from balm.core import audit as audit_mod
from balm.core import crypto as crypto_mod
from balm.core import db as db_mod
from balm.core import timeline as timeline_mod
from balm.testing import make_harness


def _spec(**over):
    base = {"kind": "problem", "code": "195967001", "code_system": "snomed",
            "display": "Asthma (synthetic)", "status": "active",
            "effective_dt": "2024-03-01",
            "value": {"severity": "mild"}, "source": "manual"}
    base.update(over)
    return base


def synthetic_bundle():
    return {
        "resourceType": "Bundle", "type": "collection",
        "entry": [
            {"resource": {"resourceType": "Patient", "id": "synth-1",
                          "name": [{"text": "Synthetic Patient"}]}},
            {"resource": {"resourceType": "Condition",
                          "code": {"coding": [{
                              "system": "http://snomed.info/sct",
                              "code": "195967001",
                              "display": "Asthma (synthetic)"}]},
                          "clinicalStatus": {"coding": [{"code": "active"}]},
                          "onsetDateTime": "2024-03-01"}},
            {"resource": {"resourceType": "AllergyIntolerance",
                          "code": {"coding": [{
                              "system": "http://snomed.info/sct",
                              "code": "419263009",
                              "display": "Peanut allergy (synthetic)"}]},
                          "onsetDateTime": "2019-07-11"}},
        ],
    }


def _pdf(name="clinic.pdf", body=b"%PDF-1.4 synthetic clinic letter"):
    return [("file", (name, body, "application/pdf"))]


def _patch(u, path, json):
    """AuthedClient has no .patch; send its cookie/CSRF/Origin manually."""
    return u._c.patch(path, json=json, headers=u._headers())


# ------------------------------------------------------------- auth/CSRF
def test_unauthenticated_401(harness):
    r = harness.client.get("/api/records/items")
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "auth_required"


def test_csrf_required(harness, member):
    r = harness.client.post(
        "/api/records/items", json=_spec(),
        headers={"Cookie": f"__Host-balm_s={member.sid}",
                 "Origin": harness.settings.public_origin})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "csrf"


def test_multipart_rejected_on_json_route(harness, member):
    r = member._c.post(
        "/api/records/items",
        files={"file": ("x.pdf", b"%PDF-no", "application/pdf")},
        headers={"Cookie": f"__Host-balm_s={member.sid}",
                 "X-BALM-CSRF": member.csrf,
                 "Origin": harness.settings.public_origin})
    assert r.status_code == 400


# ------------------------------------------------------ items CRUD + iso
def test_create_get_list_update_delete(member):
    r = member.post("/api/records/items", json=_spec())
    assert r.status_code == 200, r.text
    item = r.json()["data"]["item"]
    assert item["display"] == "Asthma (synthetic)"
    prov = item["provenance"]
    assert prov["source"] == "manual"
    assert prov["received_at"]
    assert prov["entered_by"] == "Test member"  # display name, not user id
    assert prov["document_id"] is None

    r = member.get(f"/api/records/items/{item['id']}")
    assert r.status_code == 200
    assert r.json()["data"]["item"]["id"] == item["id"]
    assert r.json()["data"]["document"] is None

    r = member.get("/api/records/items")
    assert r.json()["data"]["count"] == 1

    r = member.get("/api/records/items?kind=problem")
    assert r.json()["data"]["count"] == 1
    r = member.get("/api/records/items?kind=allergy")
    assert r.json()["data"]["count"] == 0

    r = _patch(member, f"/api/records/items/{item['id']}",
               {"status": "resolved"})
    assert r.json()["data"]["item"]["status"] == "resolved"

    r = member.get("/api/records/items?q=asthma")
    assert r.json()["data"]["count"] == 1

    r = member.delete(f"/api/records/items/{item['id']}")
    assert r.status_code == 200
    assert member.get(f"/api/records/items/{item['id']}").status_code == 404


def test_validation_errors(member):
    for bad in [
        _spec(kind="diagnosis"),
        _spec(code="abc", code_system="snomed"),
        _spec(code="718-7", code_system="none"),
        _spec(code="", code_system="snomed"),
        _spec(display=""),
        _spec(status="completed"),
        _spec(effective_dt="2026-02-30"),
        _spec(value=[1]),
        _spec(source="telepathy"),
    ]:
        r = member.post("/api/records/items", json=bad)
        assert r.status_code == 400, bad
        assert r.json()["error"]["code"] == "bad_request"
    # bad kind in list filter
    assert member.get("/api/records/items?kind=zzz").status_code == 400


def test_wrong_user_isolation_404(harness, member, other, admin):
    r = member.post("/api/records/items", json=_spec())
    iid = r.json()["data"]["item"]["id"]
    for ac in (other, admin):
        assert ac.get(f"/api/records/items/{iid}").status_code == 404
        assert _patch(ac, f"/api/records/items/{iid}",
                      {"status": "resolved"}).status_code == 404
        assert ac.delete(f"/api/records/items/{iid}").status_code == 404
    assert ac.get("/api/records/items").json()["data"]["count"] == 0
    # owner still sees it
    assert member.get(f"/api/records/items/{iid}").status_code == 200


def test_consent_required(harness):
    from balm.core import consent as consent_mod
    no_store = harness.login("member", consents=())
    # `store` ships allowed with the account (DEFAULT_ALLOWED): revoke it
    consent_mod.set_consent(no_store.user["id"], "store", False,
                            actor_id=no_store.user["id"])
    r = no_store.post("/api/records/items", json=_spec())
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "consent_required"
    assert r.json()["error"]["message"] == "store"
    # writes on every ingest path are gated
    assert no_store.post("/api/records/fhir",
                         json={"bundle": synthetic_bundle()}).status_code == 409
    assert no_store.upload("/api/records/documents",
                           _pdf()).status_code == 409
    # reads stay open to the owner without store (library policy)
    assert no_store.get("/api/records/items").status_code == 200


def test_audit_and_timeline_written(harness, member):
    member.post("/api/records/items", json=_spec())
    uid = member.user["id"]
    evs = audit_mod.for_subject(uid, limit=50)
    acts = [e["action"] for e in evs]
    assert "records.item_add" in acts
    add = next(e for e in evs if e["action"] == "records.item_add")
    # the audit row says what kind of item and whether it is coded; never the
    # clinical code itself (security review H6)
    assert add["meta"] == {"kind": "problem", "coded": True, "source": "manual"}
    assert "195967001" not in json.dumps(add)
    # timeline: one event per user-visible thing
    tl = timeline_mod.list(uid, cards=["records"])
    assert any(t["kind"] == "problem" and "Asthma" in t["title"] for t in tl)
    assert tl[0]["ref_type"] == "records_item"


def test_status_change_emits_timeline(harness, member):
    r = member.post("/api/records/items", json=_spec())
    iid = r.json()["data"]["item"]["id"]
    r = _patch(member, f"/api/records/items/{iid}", {"status": "resolved"})
    tl = timeline_mod.list(member.user["id"], cards=["records"])
    kinds = [t["kind"] for t in tl]
    assert "problem" in kinds and "status" in kinds
    st = next(t for t in tl if t["kind"] == "status")
    assert "resolved" in st["title"]


def test_effective_dt_used_as_timeline_occurred_at(harness, member):
    member.post("/api/records/items", json=_spec(effective_dt="2020-06-15"))
    tl = timeline_mod.list(member.user["id"], cards=["records"])
    assert tl[0]["occurred_at"].startswith("2020-06-15")


# ------------------------------------------------------------------ FHIR
def test_fhir_import_end_to_end(harness, member):
    r = member.post("/api/records/fhir", json={"bundle": synthetic_bundle()})
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["report"]["created"] == 2
    assert data["report"]["skipped"] == 0
    assert data["report"]["patient"]["id"] == "synth-1"
    doc = data["document"]
    assert doc["doc_kind"] == "fhir"
    assert len(doc["sha256"]) == 64
    assert doc["import_report"]["created"] == 2
    assert data["items"][0]["source"] == "fhir_import"
    assert data["items"][0]["provenance"]["document"]["id"] == doc["id"]

    # items are linked to the custody document and list-filterable
    iid = data["items"][0]["id"]
    r = member.get(f"/api/records/items/{iid}")
    got = r.json()["data"]
    assert got["item"]["document_id"] == doc["id"]
    assert got["document"]["id"] == doc["id"]
    assert got["document"]["sha256"] == doc["sha256"]
    r = member.get(f"/api/records/items?document_id={doc['id']}")
    assert r.json()["data"]["count"] == 2

    # the uploaded bundle is retrievable byte-for-byte (custody blob)
    r = member.get(f"/api/records/documents/{doc['id']}/file")
    assert r.status_code == 200
    assert json.loads(r.content)["resourceType"] == "Bundle"

    # audit + timeline for the import
    evs = audit_mod.for_subject(member.user["id"], limit=20)
    assert any(e["action"] == "records.fhir_import" for e in evs)
    tl = timeline_mod.list(member.user["id"], cards=["records"])
    assert any(t["kind"] == "document"
               and t["title"] == "Health-record file imported: 2 items added"
               for t in tl)

    # fhir export round-trips (and is audited)
    r = member.get("/api/records/export/fhir")
    assert r.status_code == 200
    evs = audit_mod.for_subject(member.user["id"], limit=50)
    exp = [e for e in evs if e["action"] == "records.export"]
    assert exp and exp[0]["meta"]["format"] == "fhir" \
        and exp[0]["meta"]["items"] == 2
    out = json.loads(r.content)
    back, rep = __import__(
        "balm.lanes.records.engine", fromlist=["parse_fhir_bundle"]
    ).parse_fhir_bundle(out)
    assert rep["created"] == 2 and rep["skipped"] == 0


def test_fhir_import_bad_payloads(harness, member):
    for bad in ["nope", {"entry": "x"}, {"entry": [{}] * 501}, 42]:
        r = member.post("/api/records/fhir", json={"bundle": bad})
        assert r.status_code == 400, bad
    # unsupported-only bundle succeeds with zero created (honest report)
    r = member.post("/api/records/fhir", json={"bundle": {
        "entry": [{"resource": {"resourceType": "Observation"}}]}})
    data = r.json()["data"]
    assert data["report"]["created"] == 0
    assert data["report"]["skipped"] == 1
    assert data["items"] == []


def test_pdf_custody_flow(harness, member):
    body = b"%PDF-1.4 synthetic results letter"
    r = member.upload("/api/records/documents", _pdf("results.pdf", body))
    assert r.status_code == 200, r.text
    out = r.json()["data"][0]
    doc = out["document"]
    assert doc["doc_kind"] == "pdf" and doc["size"] == len(body)
    assert len(doc["sha256"]) == 64
    assert doc["entered_by_name"]

    # custody view + linked item
    iid = member.post("/api/records/items", json=_spec(
        display="Asthma (synthetic)")) .json()["data"]["item"]["id"]
    _patch(member, f"/api/records/items/{iid}",
           {"document_id": doc["id"]})
    r = member.get(f"/api/records/documents/{doc['id']}")
    data = r.json()["data"]
    assert data["document"]["id"] == doc["id"]
    assert [i["id"] for i in data["items"]] == [iid]

    # bytes come back intact
    r = member.get(f"/api/records/documents/{doc['id']}/file")
    assert r.status_code == 200 and r.content == body
    assert r.headers["content-type"].startswith("application/pdf")

    # wrong user: custody is invisible (404, never 403)
    other = harness.login("member")
    assert other.get(
        f"/api/records/documents/{doc['id']}").status_code == 404
    assert other.get(
        f"/api/records/documents/{doc['id']}/file").status_code == 404

    # delete document: items survive, document and blob go
    r = member.delete(f"/api/records/documents/{doc['id']}")
    assert r.status_code == 200
    it = member.get(f"/api/records/items/{iid}").json()["data"]["item"]
    assert it["document_id"] is None
    assert member.get(
        f"/api/records/documents/{doc['id']}/file").status_code == 404


def test_upload_takes_any_document_and_refuses_only_a_disguised_one(harness, member):
    """2026-11-10: a text file is a document too (it used to be refused as
    "unsupported_type" when only PDFs and photos were taken). What is still
    refused is a file that says it is a PDF and is not."""
    r = member.upload("/api/records/documents",
                      [("file", ("x.txt", b"plain text", "text/plain"))])
    assert r.status_code == 200
    out = r.json()["data"][0]
    assert out.get("error") is None
    assert (out["document"]["doc_kind"], out["document"]["mime"]) == ("text", "text/plain")
    r = member.upload("/api/records/documents",
                      [("file", ("x.pdf", b"plain text", "text/plain"))])
    assert r.json()["data"][0].get("error") == "unsupported_type"
    r = member.upload("/api/records/documents",
                      [("file", ("empty.txt", b"", "text/plain"))])
    assert r.json()["data"][0].get("error") == "empty_file"
    assert member.get("/api/records/documents").json()["data"]["count"] == 1


def test_photo_upload_is_stored_as_an_image_document(harness, member):
    """A phone photo or scan of a letter is a document too: PNG and JPEG are
    recognised by their first bytes and come back byte-for-byte."""
    png = b"\x89PNG\r\n\x1a\n" + b"synthetic scan bytes"
    jpg = b"\xff\xd8\xff\xe0" + b"synthetic photo bytes"
    r = member.upload("/api/records/documents", [
        ("file", ("letter.png", png, "image/png")),
        ("file", ("photo.jpg", jpg, "application/octet-stream")),
        ("file", ("renamed.pdf", b"not really a pdf", "application/pdf")),
    ])
    assert r.status_code == 200, r.text
    out = r.json()["data"]
    assert [o.get("error") for o in out] == [None, None, "unsupported_type"]
    a, b = out[0]["document"], out[1]["document"]
    assert (a["doc_kind"], a["mime"]) == ("image", "image/png")
    assert (b["doc_kind"], b["mime"]) == ("image", "image/jpeg")
    r = member.get(f"/api/records/documents/{a['id']}/file")
    assert r.status_code == 200 and r.content == png
    assert r.headers["content-type"].startswith("image/png")
    assert "record.png" in r.headers["content-disposition"]
    r = member.get(f"/api/records/documents/{b['id']}/file")
    assert r.content == jpg
    assert "record.jpg" in r.headers["content-disposition"]
    # lab reading stays a PDF-only action
    assert member.post(
        f"/api/records/documents/{a['id']}/ocr").status_code == 400
    # an item can be linked to the photo like any other document
    iid = member.post("/api/records/items", json=_spec(
        document_id=a["id"])).json()["data"]["item"]["id"]
    got = member.get(f"/api/records/items/{iid}").json()["data"]
    assert got["document"]["id"] == a["id"]


def test_fhir_reimport_adds_nothing_twice(harness, member):
    """Importing the same file again must not double the list: entries
    already in the registry are counted as repeats."""
    first = member.post("/api/records/fhir",
                        json={"bundle": synthetic_bundle()}).json()["data"]
    assert first["report"]["created"] == 2
    again = member.post("/api/records/fhir",
                        json={"bundle": synthetic_bundle()}).json()["data"]
    assert again["report"]["created"] == 0
    assert again["report"]["duplicates"] == 2
    assert again["items"] == []
    assert again["document"]["import_report"]["created"] == 0
    assert member.get("/api/records/items").json()["data"]["count"] == 2
    # a bundle with one new entry adds just that one
    bundle = synthetic_bundle()
    bundle["entry"].append({"resource": {
        "resourceType": "Immunization", "status": "completed",
        "vaccineCode": {"text": "Flu shot (synthetic)",
                        "coding": [{"system": "http://hl7.org/fhir/sid/cvx",
                                    "code": "140"}]},
        "occurrenceDateTime": "2025-10-10"}})
    third = member.post("/api/records/fhir",
                        json={"bundle": bundle}).json()["data"]
    assert third["report"]["created"] == 1
    assert third["report"]["duplicates"] == 2
    # the coded vaccine keeps its readable name, not its bare code
    assert third["items"][0]["display"] == "Flu shot (synthetic)"
    assert third["items"][0]["code"] == "140"


# ------------------------------------------------------------- OCR link
def test_ocr_link_degrades_without_labs(harness, member):
    r = member.upload("/api/records/documents", _pdf())
    doc = r.json()["data"][0]["document"]
    r = member.post(f"/api/records/documents/{doc['id']}/ocr")
    assert r.status_code == 200
    ocr = r.json()["data"]["ocr"]
    assert ocr["status"] == "unavailable"
    assert "labs" in ocr["reason"]
    evs = audit_mod.for_subject(member.user["id"], limit=10)
    assert any(e["action"] == "records.ocr_request"
               and e["meta"]["status"] == "unavailable" for e in evs)


def test_ocr_link_with_labs_coloaded():
    from balm.lanes.labs import LANE as LABS
    from balm.lanes.records import LANE as RECORDS
    h = make_harness(lanes=[RECORDS, LABS])
    try:
        m = h.login("member")
        r = m.upload("/api/records/documents", _pdf())
        doc = r.json()["data"][0]["document"]
        r = m.post(f"/api/records/documents/{doc['id']}/ocr")
        assert r.status_code == 200, r.text
        ocr = r.json()["data"]["ocr"]
        assert ocr["status"] == "requested"
        assert ocr["job_id"]
        # labs report row exists and is visible through the labs API
        r = m.get("/api/labs/reports")
        assert r.status_code == 200
        reports = r.json()["data"]
        reports = reports.get("reports", reports) if isinstance(
            reports, dict) else reports
        rep_ids = [x.get("id") for x in reports
                   if isinstance(x, dict)] if isinstance(reports, list) else [
            x["id"] for x in reports.get("reports", [])]
        assert any(ocr["labs_report_id"] in s for s in rep_ids if s), rep_ids
        # document meta now carries the request
        d = m.get(f"/api/records/documents/{doc['id']}").json()["data"]
        assert d["document"]["ocr_status"] == "requested"
        assert d["document"]["ocr_job_id"] == ocr["job_id"]
    finally:
        h.close()


def test_ocr_rejects_fhir_documents(harness, member):
    r = member.post("/api/records/fhir", json={"bundle": synthetic_bundle()})
    doc = r.json()["data"]["document"]
    r = member.post(f"/api/records/documents/{doc['id']}/ocr")
    assert r.status_code == 400


# --------------------------------------------------------- card + export
def test_card_summary_via_home(harness, member):
    member.post("/api/records/items", json=_spec())
    r = member.get("/api/home/cards")
    assert r.status_code == 200
    cards = r.json()["data"]["cards"]
    rec = [c for c in cards if c["kind"] == "records"]
    assert rec, cards
    rows = {row["label"]: row["value"] for row in rec[0]["rows"]}
    assert rows["Total items"] == "1"
    assert rows["Conditions"] == "1"
    assert "Vaccines" in rows and "Problems" not in rows
    assert rows["Documents"] == "0"
    assert rec[0]["source"] and rec[0]["as_of"]
    assert rec[0]["error"] is None


def test_card_summary_degrades(monkeypatch, harness, member):
    from balm.lanes.records import routes as rec_routes
    boom = RuntimeError("db gone")

    def bad_store(rc):
        raise boom

    monkeypatch.setattr(rec_routes, "_store", bad_store)
    out = rec_routes.card_summary(member_user_rc(harness, member))
    assert out["badge"]["tone"] == "fail"
    assert out["stale"] is True
    assert out["rows"][0]["label"] == "Records"


def member_user_rc(harness, member):
    """A minimal rc stand-in with just user/db/ukey for direct calls."""
    return SimpleNamespace(
        user=SimpleNamespace(id=member.user["id"], email=member.user["email"],
                             display_name=member.user["display_name"],
                             role="member"),
        db=db_mod.get_db(),
        ukey=crypto_mod.keyring.for_user(member.user["id"]),
    )


def test_summary_endpoint(harness, member):
    member.post("/api/records/items", json=_spec())
    r = member.get("/api/records/summary")
    data = r.json()["data"]
    assert data["total"] == 1
    assert data["by_kind"]["problem"] == 1
    assert data["last_added"]


def test_e1_export_hook(harness, member):
    from balm.lanes.records import routes as rec_routes
    member.post("/api/records/items", json=_spec())
    r = member.upload("/api/records/documents", _pdf())
    assert r.status_code == 200
    files = rec_routes.account_export(member_user_rc(harness, member))
    assert set(files) == {"items.json", "documents.json", "items.fhir.json"}
    items = json.loads(files["items.json"])
    assert len(items) == 1
    assert items[0]["display"] == "Asthma (synthetic)"  # decrypted
    docs = json.loads(files["documents.json"])
    assert docs[0]["filename"] == "clinic.pdf"
    assert docs[0]["sha256"]
    bundle = json.loads(files["items.fhir.json"])
    assert bundle["entry"][0]["resource"]["resourceType"] == "Condition"


# ---------------------------------------- SECFIX-B2: security review H6 and M4

def _withdraw_every_consent(ac):
    from balm.core import consent as consent_mod
    for scope in consent_mod.SCOPES:
        consent_mod.set_consent(ac.user["id"], scope, False, actor_id=ac.user["id"])


def _audit_text(uid):
    """Everything the audit log holds about this person, as one string."""
    from balm.core import db as db_mod
    rows = db_mod.get_db().execute(
        "SELECT action, target_type, target_id, meta_json FROM audit_log"
        " WHERE subject_user_id=? ORDER BY seq", (uid,)).fetchall()
    return json.dumps([dict(r) for r in rows])


def test_deleting_an_item_or_a_document_needs_no_consent(harness, member):
    """Review M4: withdrawing consent must never block cleanup."""
    item = member.post("/api/records/items", json=_spec()).json()["data"]["item"]
    up = member.upload("/api/records/documents",
                       files=[("file", ("note.txt", b"A synthetic clinic note.", "text/plain"))])
    doc = up.json()["data"][0]["document"]
    _withdraw_every_consent(member)
    r = member.post("/api/records/items", json=_spec())        # adding still needs it
    assert r.status_code == 409 and r.json()["error"]["code"] == "consent_required"
    assert member.delete(f"/api/records/items/{item['id']}").status_code == 200
    assert member.delete(f"/api/records/documents/{doc['id']}").status_code == 200
    assert member.get("/api/records/items").json()["data"]["count"] == 0
    assert member.get("/api/records/documents").json()["data"]["count"] == 0


def test_the_audit_trail_never_holds_a_code_a_name_or_a_file_name(harness, member):
    """Review H6: audit rows outlive the account; they say what happened only."""
    item = member.post("/api/records/items", json=_spec(
        display="Zymotic synthetic asthma", code="195967001", effective_dt="2019-03-04")).json()["data"]["item"]
    member.upload("/api/records/documents",
                  files=[("file", ("zebra-clinic-letter.txt", b"A synthetic clinic note.", "text/plain"))])
    member.delete(f"/api/records/items/{item['id']}")
    text = _audit_text(member.user["id"])
    for secret in ("Zymotic", "asthma", "195967001", "2019-03-04", "zebra-clinic-letter", "mild"):
        assert secret not in text, secret
    add = next(e for e in audit_mod.for_subject(member.user["id"], limit=50)
               if e["action"] == "records.item_add")
    assert add["meta"] == {"kind": "problem", "coded": True, "source": "manual"}
