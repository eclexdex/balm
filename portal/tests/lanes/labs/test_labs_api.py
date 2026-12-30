"""API tests through the real app + harness (CONTRACT §11)."""
from __future__ import annotations

import json
import time

import pytest

from .conftest import model_script_from_gold, vision_script_from_gold, wait_job


def _upload(ac, path, name=None, mime="application/pdf", extra_field=None):
    data = open(path, "rb").read()
    files = [("files", (name or path.name, data, mime))]
    if extra_field:
        files.append(extra_field)
    return ac.upload("/api/labs/upload", files=files)


def _ingest_pdf(harness, ac, pdf_name, key, *, perturb=None, drop=None,
                fail_chat=False):
    """Upload a corpus PDF with a gold-scripted model voter; wait for the job."""
    gold_rows = key["files"][pdf_name]["rows"]
    script = model_script_from_gold(gold_rows, perturb=perturb, drop=drop)
    harness.fake_ai.add_script(json.dumps(script))
    if fail_chat:
        harness.fake_ai.fail_next = True
    r = _upload(ac, harness.tmpdir / "x" if False else _corpus(harness) / pdf_name)
    assert r.status_code == 200, r.text
    out = r.json()["data"][0]
    job = wait_job(ac, out["job_id"])
    assert job["status"] == "done", job
    return out["report_id"], job


def _corpus(harness):
    from pathlib import Path
    return Path(__file__).parent / "corpus"


# ------------------------------------------------------------------ upload
def test_upload_pdf_two_voter_flow(harness, member, key):
    rid, job = _ingest_pdf(harness, member, "A-portal-cmp.pdf", key,
                           perturb={"glu_serum": "107"}, drop={"na"})
    assert job["result"]["status"] == "done"
    assert job["result"]["facts"] == 6
    # one perturbation + one dropped row land in the confirm queue
    assert job["result"]["needs_confirm"] >= 2
    r = member.get(f"/api/labs/reports/{rid}")
    assert r.status_code == 200
    body = r.json()["data"]
    facts = body["facts"]
    glu = [f for f in facts if f["group"] == "glu_serum"][0]
    assert glu["value_raw"] == "102"
    assert glu["needs_confirm"] and "voter_disagreement" in glu["confirm_reasons"]
    cands = sorted(c["value"] for c in glu["candidates"])
    assert cands == ["102", "107"]
    na = [f for f in facts if f["group"] == "na"][0]
    assert "single_voter" in na["confirm_reasons"]
    # consent-clean rows are auto-accepted
    k = [f for f in facts if f["group"] == "k"][0]
    assert not k["needs_confirm"]


def test_upload_audits_and_timeline(harness, member, key):
    rid, _ = _ingest_pdf(harness, member, "F-corrected.pdf", key)
    r = member.get("/api/labs/audit")
    actions = [e["action"] for e in r.json()["data"]]
    assert "labs.upload" in actions and "labs.extract" in actions
    r = member.get("/api/labs/timeline")
    events = r.json()["data"]
    assert any(e["kind"] == "report_ingested" for e in events)


def test_upload_requires_store_consent(harness):
    from balm.core import consent as consent_mod
    ac = harness.login("member", consents=consent_mod.SCOPES[:1])  # no 'store'
    # ensure store missing
    from balm.core import consent as c
    c.set_consent(ac.user["id"], "store", False, actor_id=ac.user["id"])
    r = _upload(ac, _corpus(harness) / "A-portal-cmp.pdf")
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "consent_required"


def test_upload_requires_auth(harness, member):
    files = [("files", ("a.pdf", b"%PDF-1.4 junk", "application/pdf"))]
    r = harness.client.post("/api/labs/upload", files=files)
    # core middleware rejects unauthenticated/malformed origin before the
    # handler runs; either gate is acceptable proof the route is protected
    assert r.status_code in (401, 403)
    assert r.json()["ok"] is False


def test_image_upload_requires_ai_consent(harness):
    from balm.core import consent as consent_mod
    scopes = tuple(s for s in consent_mod.SCOPES if s != "ai_processing")
    ac = harness.login("member", consents=scopes)
    from balm.core import consent as c
    c.set_consent(ac.user["id"], "store", True, actor_id=ac.user["id"])
    c.set_consent(ac.user["id"], "ai_processing", False, actor_id=ac.user["id"])
    files = [("files", ("p.png", open(_corpus(harness) / "P-photo-cbc.png", "rb").read(),
                        "image/png"))]
    r = ac.upload("/api/labs/upload", files=files)
    assert r.status_code == 409
    assert "ai_processing" in r.json()["error"]["message"]


def test_image_two_vision_passes(harness):
    ac = harness.login("member")
    png = (_corpus(harness) / "P-photo-cbc.png").read_bytes()
    rows = [
        {"name": "WBC", "value": "6.1", "unit": "10*3/uL",
         "reference_range": "4.5-11.0", "flag": None, "panel": None,
         "collected": None, "note": None},
        {"name": "Hemoglobin", "value": "14.2", "unit": "g/dL",
         "reference_range": "12.0-15.5", "flag": None, "panel": None,
         "collected": None, "note": None},
    ]
    harness.fake_ai.add_script(json.dumps(rows))  # vision pass A
    harness.fake_ai.add_script(json.dumps(rows))  # vision pass B
    r = ac.upload("/api/labs/upload",
                  files=[("files", ("p.png", png, "image/png"))])
    assert r.status_code == 200, r.text
    job = wait_job(ac, r.json()["data"][0]["job_id"])
    assert job["result"]["status"] == "done"
    assert job["result"]["facts"] == 2
    assert job["result"]["needs_confirm"] == 0
    vis = [c for c in harness.fake_ai.calls if c["method"] == "vision"]
    assert len(vis) == 2
    assert vis[0]["purpose"] == "labs.extraction"


def test_image_ai_down_needs_review_then_retry(harness):
    ac = harness.login("member")
    png = (_corpus(harness) / "P-photo-cbc.png").read_bytes()
    harness.fake_ai.fail_next = True
    r = ac.upload("/api/labs/upload",
                  files=[("files", ("p.png", png, "image/png"))])
    rid = r.json()["data"][0]["report_id"]
    job = wait_job(ac, r.json()["data"][0]["job_id"])
    assert job["result"]["status"] == "needs_review"
    assert job["result"]["error"] == "ai_unavailable"
    rr = ac.get(f"/api/labs/reports/{rid}").json()["data"]["report"]
    assert rr["status"] == "needs_review" and rr["error"] == "ai_unavailable"
    # retry once the gate is back
    rows = [{"name": "WBC", "value": "6.1", "unit": "10*3/uL",
             "reference_range": "4.5-11.0", "flag": None, "panel": None,
             "collected": None, "note": None}]
    harness.fake_ai.add_script(json.dumps(rows))
    harness.fake_ai.add_script(json.dumps(rows))
    r2 = ac.post("/api/labs/retry", json={"report_id": rid})
    assert r2.status_code == 200, r2.text
    job2 = wait_job(ac, r2.json()["data"]["job_id"])
    assert job2["result"]["status"] == "done"
    assert job2["result"]["facts"] == 1


def test_pdf_ai_down_degrades_visibly(harness):
    ac = harness.login("member")
    harness.fake_ai.fail_next = True  # model voter unavailable
    r = _upload(ac, _corpus(harness) / "B-labcorp-cbc.pdf")
    out = r.json()["data"][0]
    job = wait_job(ac, out["job_id"])
    assert job["result"]["status"] == "degraded"
    assert job["result"]["degraded"] is True
    rr = ac.get(f"/api/labs/reports/{out['report_id']}").json()["data"]
    assert rr["report"]["degraded_voter"] is True
    assert rr["facts"] and all(f["needs_confirm"] for f in rr["facts"])
    reasons = rr["facts"][0]["confirm_reasons"]
    assert "ai_unavailable_single_voter" in reasons


def test_no_ai_consent_degrades_instead_of_calling(harness):
    from balm.core import consent as c
    ac = harness.login("member")
    c.set_consent(ac.user["id"], "store", True, actor_id=ac.user["id"])
    c.set_consent(ac.user["id"], "ai_processing", False, actor_id=ac.user["id"])
    r = _upload(ac, _corpus(harness) / "A-portal-cmp.pdf")
    job = wait_job(ac, r.json()["data"][0]["job_id"])
    assert job["result"]["status"] == "degraded"
    calls = [x for x in harness.fake_ai.calls if x["user_id"] == ac.user["id"]]
    assert calls == []  # no AI call without consent, ever
    rr = ac.get(f"/api/labs/reports/{r.json()['data'][0]['report_id']}").json()["data"]
    assert all(f["needs_confirm"] for f in rr["facts"])


# ------------------------------------------------------------------ csv
def test_csv_upload(harness):
    ac = harness.login("member")
    csv_rows = [
        {"name": "Glucose", "value": "102", "unit": "mg/dL",
         "reference_range": "70-99", "flag": "H", "panel": None,
         "collected": "2026-03-14", "note": None},
        {"name": "Sodium", "value": "140", "unit": "mmol/L",
         "reference_range": "135-145", "flag": None, "panel": None,
         "collected": "2026-03-14", "note": None},
    ]
    harness.fake_ai.add_script(json.dumps(csv_rows))
    data = (_corpus(harness) / "M-portal-export.csv").read_bytes()
    r = ac.upload("/api/labs/upload",
                  files=[("files", ("m.csv", data, "text/csv"))])
    job = wait_job(ac, r.json()["data"][0]["job_id"])
    assert job["result"]["status"] == "done"
    assert job["result"]["facts"] == 6  # CSV has 6 rows (incl. comparator)
    rr = ac.get(f"/api/labs/reports/{r.json()['data'][0]['report_id']}").json()["data"]
    glu = [f for f in rr["facts"] if f["group"] == "glu_serum"][0]
    assert glu["collected"] == "2026-03-14"


# ------------------------------------------------------------------ manual
def test_manual_entry(harness):
    ac = harness.login("member")
    r = ac.post("/api/labs/manual", json={
        "collected_at": "2026-03-14", "panel": "Metabolic Panel",
        "rows": [{"name": "Glucose", "value": "102", "unit": "mg/dL",
                  "range": "70-99"},
                 {"name": "Zzrombulin", "value": "42", "unit": "mg/dL"}]})
    assert r.status_code == 201, r.text
    rid = r.json()["data"]["report_id"]
    rr = ac.get(f"/api/labs/reports/{rid}").json()["data"]
    by_group = {f["group"]: f for f in rr["facts"]}
    glu = by_group["glu_serum"]
    assert glu["flag"] == "H" and not glu["needs_confirm"]  # human value accepted
    zz = [f for f in rr["facts"] if f["group"].startswith("unmapped")][0]
    assert zz["needs_confirm"] and "unmapped_analyte" in zz["confirm_reasons"]
    tl = ac.get("/api/labs/timeline").json()["data"]
    assert any(e["kind"] == "manual_entry" for e in tl)


def test_manual_validation(harness):
    ac = harness.login("member")
    assert ac.post("/api/labs/manual", json={"rows": []}).status_code == 400
    r = ac.post("/api/labs/manual", json={
        "collected_at": "not-a-date",
        "rows": [{"name": "Glucose", "value": "1"}]})
    assert r.status_code == 400


# ------------------------------------------------------------------ reads
def test_results_summary_series(harness, member, key):
    rid, _ = _ingest_pdf(harness, member, "A-portal-cmp.pdf", key)
    r = member.get("/api/labs/results")
    assert r.status_code == 200
    groups = r.json()["data"]
    glu = [g for g in groups if g["group"] == "glu_serum"][0]
    assert glu["panel"]
    s = member.get("/api/labs/summary").json()["data"]
    assert s["latest_panel_date"] and s["needs_confirmation"] >= 1
    assert s["out_of_range"] >= 1  # glucose 102 flagged H
    assert "analytes_tracked" in s
    # trend report extends the glucose series with dated points + deltas
    rid2, _ = _ingest_pdf(harness, member, "D-portal-trend.pdf", key)
    r = member.get("/api/labs/analytes/glu_serum")
    series = r.json()["data"]["facts"]
    assert len(series) >= 4
    assert series[-1]["delta"] is not None
    assert series[-1]["delta"]["direction"] == "down"


def test_analyte_not_found(harness, member):
    r = member.get("/api/labs/analytes/nope")
    assert r.status_code == 404


# ------------------------------------------------------------------ confirm
def test_confirm_queue_and_confirm(harness, member, key):
    rid, _ = _ingest_pdf(harness, member, "A-portal-cmp.pdf", key,
                         perturb={"glu_serum": "107"})
    q = member.get("/api/labs/confirm-queue").json()["data"]
    assert q
    glu = [f for f in q if f["group"] == "glu_serum"][0]
    fid = glu["fact_id"]
    r = member.post(f"/api/labs/facts/{fid}/confirm", json={"action": "confirm"})
    assert r.status_code == 200, r.text
    f = r.json()["data"]
    assert f["needs_confirm"] is False and f["confirm_status"] == "confirmed"
    q2 = member.get("/api/labs/confirm-queue").json()["data"]
    assert fid not in [x["fact_id"] for x in q2]
    # audited + timeline
    ev = member.get("/api/labs/audit").json()["data"]
    assert any(e["action"] == "labs.confirm" for e in ev)
    tl = member.get("/api/labs/timeline").json()["data"]
    assert any(e["kind"] == "value_confirmed" for e in tl)


def test_correct_keeps_original(harness, member, key):
    rid, _ = _ingest_pdf(harness, member, "A-portal-cmp.pdf", key)
    q = member.get("/api/labs/confirm-queue").json()["data"]
    mine = [f for f in q if f["report_id"] == rid]
    assert mine
    fid = mine[0]["fact_id"]
    before = mine[0]["value_raw"]
    r = member.post(f"/api/labs/facts/{fid}/confirm",
                    json={"action": "correct", "value": "7.7"})
    assert r.status_code == 200, r.text
    f = r.json()["data"]
    assert f["value_raw"] == "7.7"
    assert f["confirm_status"] == "corrected"
    assert f["original"]["value_raw"] == before
    ev = member.get("/api/labs/audit").json()["data"]
    assert any(e["action"] == "labs.correct" and e.get("meta", {}).get("correct")
               for e in ev)
    tl = member.get("/api/labs/timeline").json()["data"]
    assert any(e["kind"] == "value_corrected" for e in tl)
    # FHIR keeps the provenance note
    r = member.get(f"/api/labs/reports/{rid}/fhir")
    notes = [n["text"] for obs in r.json()["entry"]
             for n in obs["resource"].get("note", [])]
    assert any("originally" in t for t in notes)


def test_confirm_bad_action_and_missing(harness, member):
    r = member.post("/api/labs/facts/f_missing/confirm",
                    json={"action": "confirm"})
    assert r.status_code == 404
    q = member.get("/api/labs/confirm-queue").json()["data"]
    if q:
        r = member.post(f"/api/labs/facts/{q[0]['fact_id']}/confirm",
                        json={"action": "bogus"})
        assert r.status_code == 400


# ------------------------------------------------------------------ explain
def test_explain_consents_and_draft(harness, member, key):
    rid, _ = _ingest_pdf(harness, member, "A-portal-cmp.pdf", key)
    facts = member.get(f"/api/labs/reports/{rid}").json()["data"]["facts"]
    fid = facts[0]["fact_id"]
    r = member.post("/api/labs/explain", json={"fact_id": fid})
    assert r.status_code == 200, r.text
    d = r.json()["data"]
    assert d["ai_draft"] is True
    assert d["model"]
    assert d["text"]
    assert d["citations"] and d["citations"][0]["pmid"]
    calls = [c for c in harness.fake_lit.calls
             if c["user_id"] == member.user["id"]]
    assert calls and calls[-1]["purpose"] == "labs.explain"


def test_explain_requires_consents(harness):
    from balm.core import consent as consent_mod
    scopes = ("store",)  # no ai_processing, no literature
    ac = harness.login("member", consents=scopes)
    ac.post("/api/labs/manual", json={
        "rows": [{"name": "Glucose", "value": "99", "unit": "mg/dL"}]})
    q = ac.get("/api/labs/confirm-queue").json()["data"]
    facts = ac.get("/api/labs/results").json()["data"]
    assert facts
    # find any fact id via results list payload
    fid = facts[0].get("fact_id")
    r = ac.post("/api/labs/explain", json={"fact_id": fid})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "consent_required"


def test_explain_ai_down_503(harness, member, key):
    rid, _ = _ingest_pdf(harness, member, "F-corrected.pdf", key)
    facts = member.get(f"/api/labs/reports/{rid}").json()["data"]["facts"]
    fid = facts[0]["fact_id"]
    harness.fake_ai.fail_next = True
    r = member.post("/api/labs/explain", json={"fact_id": fid})
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "ai_unavailable"


# ------------------------------------------------------------------ FHIR
def test_fhir_export(harness, member, key):
    rid, _ = _ingest_pdf(harness, member, "E-si-molar.pdf", key)
    r = member.get("/api/labs/fhir")
    assert r.status_code == 200
    assert "fhir+json" in r.headers["content-type"]
    b = r.json()
    assert b["resourceType"] == "Bundle" and b["entry"]
    codes = [e["resource"]["code"]["coding"][0]["code"] for e in b["entry"]
             if e["resource"]["code"].get("coding")]
    assert "2345-7" in codes  # glucose
    vals = [e["resource"].get("valueQuantity", {}).get("value")
            for e in b["entry"]]
    assert any(abs(v - 100.8896) < 1e-3 for v in vals if v)  # 5.6 mmol/L
    r2 = member.get(f"/api/labs/reports/{rid}/fhir")
    assert r2.status_code == 200
    assert r2.headers.get("content-disposition", "").startswith("attachment")
    ev = member.get("/api/labs/audit").json()["data"]
    assert any(e["action"] == "labs.fhir_export" for e in ev)


# ------------------------------------------------------------------ isolation
def test_isolation_between_users(harness, member, other, key):
    rid, _ = _ingest_pdf(harness, member, "A-portal-cmp.pdf", key)
    r = other.get(f"/api/labs/reports/{rid}")
    assert r.status_code == 404
    facts = member.get(f"/api/labs/reports/{rid}").json()["data"]["facts"]
    fid = facts[0]["fact_id"]
    r = other.post(f"/api/labs/facts/{fid}/confirm", json={"action": "confirm"})
    assert r.status_code == 404
    r = other.get(f"/api/labs/analytes/glu_serum")
    assert r.status_code == 404  # other user has no data for the group
    job_id = member.get(f"/api/labs/reports/{rid}").json()["data"]["report"]["job_id"]
    r = other.get(f"/api/labs/jobs/{job_id}")
    assert r.status_code == 404  # jobs are owner-scoped too


# ------------------------------------------------------------------ prefs
def test_prefs(harness):
    ac = harness.login("member")
    r = ac.put("/api/labs/prefs", json={"sex": "F", "birth_year": 1986})
    assert r.status_code == 200
    assert ac.get("/api/labs/prefs").json()["data"] == {"sex": "F",
                                                        "birth_year": 1986}
    assert ac.put("/api/labs/prefs", json={"sex": "X"}).status_code == 400
    assert ac.put("/api/labs/prefs", json={"birth_year": 1500}).status_code == 400


def test_prefs_drive_table_ranges(harness):
    ac = harness.login("member")
    ac.put("/api/labs/prefs", json={"sex": "M", "birth_year": 1980})
    r = ac.post("/api/labs/manual", json={
        "rows": [{"name": "Creatinine", "value": "1.30", "unit": "mg/dL"}]})
    rid = r.json()["data"]["report_id"]
    facts = ac.get(f"/api/labs/reports/{rid}").json()["data"]["facts"]
    f = [x for x in facts if x["group"] == "creat_serum"][0]
    assert f["flag"] is None and f["range_source"] == "table"


# ------------------------------------------------------------------ misc
def test_job_status_shape(harness, member, key):
    rid, job_data = None, None
    r = _upload(member, _corpus(harness) / "A-portal-cmp.pdf")
    out = r.json()["data"][0]
    job = wait_job(member, out["job_id"])
    assert set(job) >= {"id", "kind", "status", "progress", "result", "error"}
    assert job["kind"] == "labs.intake"
    assert job["progress"] == 100


def test_table_route(harness, member):
    r = member.get("/api/labs/table")
    assert r.status_code == 200
    d = r.json()["data"]
    assert d["entries"] >= 150 and d["ranges"] >= 50


def test_export_hook(harness, member, key):
    rid, _ = _ingest_pdf(harness, member, "A-portal-cmp.pdf", key)
    from balm.core.web import RequestContext, User
    from balm.lanes.labs.routes import export_hook
    app = harness.client.app if hasattr(harness.client, "app") else None
    rc = RequestContext(None, settings=harness.settings,
                        app=harness.app,
                        user=User(member.user["id"], "x@x.test", "X", "member"))
    files = export_hook(rc)
    assert set(files) == {"labs.json", "labs-fhir-bundle.json"}
    data = json.loads(files["labs.json"])
    assert data["facts"] and data["reports"]
    bundle = json.loads(files["labs-fhir-bundle.json"])
    assert bundle["total"] == len(data["facts"])
    ev = member.get("/api/labs/audit").json()["data"]
    assert any(e["action"] == "labs.export_account" for e in ev)


def test_bad_multipart_rejected(harness, member):
    # multipart on a non-upload route
    r = member.post("/api/labs/manual", json={"rows": []}, headers={
        "Content-Type": "application/json"})
    assert r.status_code in (400, 401, 403)


def test_home_card_tile(harness, member, key):
    rid, _ = _ingest_pdf(harness, member, "A-portal-cmp.pdf", key)
    r = member.get("/api/home/cards")
    assert r.status_code == 200, r.text
    cards = r.json()["data"]["cards"]
    lab = [c for c in cards if c["kind"] == "labs"][0]
    assert lab["rows"], lab
    assert lab["source"] and lab["as_of"]
    labels = " ".join(row["label"] for row in lab["rows"])
    assert "Latest results" in labels and "Outside usual range" in labels
    # a patient reads this tile: no lab-engineering words
    assert "Analyte" not in labels and "panel" not in labels


def test_audit_meta_contains_no_values(harness, member, key):
    _ingest_pdf(harness, member, "A-portal-cmp.pdf", key)
    ev = member.get("/api/labs/audit").json()["data"]
    for e in ev:
        for k, v in (e.get("meta") or {}).items():
            assert isinstance(v, (int, float, bool, str))
            if isinstance(v, str):
                assert len(v) <= 64


# ------------------------------------------------ not a lab report / delete
def _plain_pdf(path, lines):
    """A synthetic one-page text PDF (same renderer as the corpus)."""
    from reportlab.pdfgen import canvas
    c = canvas.Canvas(str(path), pagesize=(612, 792))
    y = 740
    c.setFont("Courier", 10)
    for ln in lines:
        c.drawString(54, y, ln)
        y -= 16
    c.showPage()
    c.save()
    return path


_LETTER = [
    "Example Clinic - Visit summary (synthetic test document)",
    "Patient: Test Patient          Date of visit: 2026-10-02",
    "Blood pressure 128/82, pulse 72, weight 81 kg, height 178 cm.",
    "Plan: rest for 2 weeks, ice 3 times a day, review in 6 weeks.",
    "Invoice number 20481   Amount due 45.00   Room 12",
]


def test_non_lab_pdf_is_refused_not_queued_as_results(harness, tmp_path):
    """A visit letter (or an invoice) is not a lab report: nothing read from
    it may be stored as "results waiting for confirmation". With the AI reader
    down it is "no results read" (the layout may be one the parser does not
    know, E36); with both readers finding nothing it is "not a lab report"."""
    ac = harness.login("member")
    pdf = _plain_pdf(tmp_path / "visit-letter.pdf", _LETTER)
    # the parser alone would have produced junk rows from this page
    from balm.lanes.labs.engine import parse, pdf_text, pipeline
    from balm.lanes.labs.engine.agree import single_voter_rows
    rows, _ = parse.parse_pages(pdf_text.to_doc_text(pdf.read_bytes()))
    junk = single_voter_rows(rows, sex=None, age_years=None)
    assert junk and not pipeline.looks_like_lab_report(junk)

    for fail_model in (True, False):      # AI voter down, then agreeing
        if fail_model:
            harness.fake_ai.fail_next = True
        else:
            harness.fake_ai.add_script(json.dumps([
                {"name": "Invoice number", "value": "20481", "unit": None,
                 "reference_range": None, "flag": None, "panel": None,
                 "collected": None, "note": None}]))
        r = _upload(ac, pdf)
        assert r.status_code == 200, r.text
        out = r.json()["data"][0]
        job = wait_job(ac, out["job_id"])
        assert job["status"] == "done", job
        res = job["result"]
        expected = "no_results_read" if fail_model else "not_a_lab_report"
        assert res["status"] == "needs_review"
        assert res["error"] == expected
        assert res["facts"] == 0 and res["needs_confirm"] == 0
        body = ac.get(f"/api/labs/reports/{out['report_id']}").json()["data"]
        assert body["facts"] == []
        assert body["report"]["status"] == "needs_review"
        assert body["report"]["error"] == expected
        assert body["report"]["n_facts"] == 0
    # nothing reached the results, the confirm queue, the tile or the timeline
    assert ac.get("/api/labs/results").json()["data"] == []
    assert ac.get("/api/labs/confirm-queue").json()["data"] == []
    summ = ac.get("/api/labs/summary").json()["data"]
    assert summ["analytes_tracked"] == 0 and summ["needs_confirmation"] == 0
    assert summ["latest_panel_date"] is None
    assert ac.get("/api/labs/timeline").json()["data"] == []
    # the audit row says why, in structural terms only
    evs = [e for e in ac.get("/api/labs/audit").json()["data"]
           if e["action"] == "labs.extract"]
    assert sorted(e["meta"].get("refused") for e in evs) == ["no_results_read", "not_a_lab_report"]


def test_looks_like_lab_report_rule():
    from types import SimpleNamespace as F
    from balm.lanes.labs.engine.pipeline import looks_like_lab_report
    assert not looks_like_lab_report([])
    assert not looks_like_lab_report([F(group="unmapped"), F(group="unmapped")])
    assert looks_like_lab_report([F(group="unmapped"), F(group="na")])


def test_real_lab_pdf_still_ingests_with_the_model_down(harness, key):
    """The refusal must not catch a real report: with the model voter down,
    the deterministic parser alone still recognises the tests."""
    ac = harness.login("member")
    rid, job = _ingest_pdf(harness, ac, "A-portal-cmp.pdf", key,
                           fail_chat=True)
    assert job["result"]["status"] == "degraded"
    assert job["result"]["facts"] == 6
    # every result carries the report's collection date (printed once, in the
    # header), so it has a date in the table and a place on the trend chart
    body = ac.get(f"/api/labs/reports/{rid}").json()["data"]
    assert body["report"]["collected_at"] == "2026-03-14"
    assert {f["collected"] for f in body["facts"]} == {"2026-03-14"}
    tl = ac.get("/api/labs/timeline").json()["data"]
    assert tl[0]["title"] == ("Lab report added: 6 results, 6 to check"
                              " (the AI double-check was unavailable)")


def test_delete_report_removes_results_and_the_uploaded_file(harness, key):
    ac = harness.login("member")
    rid, job = _ingest_pdf(harness, ac, "A-portal-cmp.pdf", key)
    assert len(ac.get("/api/labs/results").json()["data"]) == 6
    report = ac.get(f"/api/labs/reports/{rid}").json()["data"]["report"]

    # another member cannot see or delete it (404, never 403)
    other = harness.login("member")
    assert other.delete(f"/api/labs/reports/{rid}").status_code == 404
    assert len(ac.get("/api/labs/results").json()["data"]) == 6

    r = ac.delete(f"/api/labs/reports/{rid}")
    assert r.status_code == 200, r.text
    d = r.json()["data"]
    assert d == {"deleted": rid, "results_deleted": 6, "file_deleted": True}
    assert ac.get(f"/api/labs/reports/{rid}").status_code == 404
    assert ac.get("/api/labs/results").json()["data"] == []
    assert ac.get("/api/labs/confirm-queue").json()["data"] == []
    assert all(x["id"] != rid
               for x in ac.get("/api/labs/reports").json()["data"])
    assert ac.delete(f"/api/labs/reports/{rid}").status_code == 404
    evs = [e for e in ac.get("/api/labs/audit").json()["data"]
           if e["action"] == "labs.report_delete"]
    assert evs and evs[0]["meta"] == {"n": 6, "file": True}
    assert report["id"] == rid


def test_delete_report_keeps_a_file_that_belongs_to_records(harness):
    """A report read from a Records document shares that document's file;
    deleting the report must leave the Records file alone."""
    from balm.core import crypto, db as db_mod
    from balm.core.blobs import BlobStore
    from balm.lanes.labs.engine import store
    ac = harness.login("member")
    uid = ac.user["id"]
    blobs = harness.client.app.state.blobs
    assert isinstance(blobs, BlobStore)
    ref = blobs.put(uid, "records_doc", b"%PDF-1.4 a records document",
                    mime="application/pdf", name_hint="letter.pdf")
    rid = store.new_id("r")
    store.save_report(db_mod.get_db(), crypto.keyring.for_user(uid), uid, rid,
                      source_kind="file", status="needs_review", job_id=None,
                      payload={"filename": "letter.pdf", "blob_id": ref.id,
                               "error": "not_a_lab_report"})
    r = ac.delete(f"/api/labs/reports/{rid}")
    assert r.status_code == 200, r.text
    assert r.json()["data"]["file_deleted"] is False
    assert blobs.get(uid, ref.id).startswith(b"%PDF")   # still there

    # a typed-in report has no file at all
    m = ac.post("/api/labs/manual", json={"collected_at": "2026-11-01", "rows": [
        {"name": "Glucose", "value": "101", "unit": "mg/dL"}]})
    assert m.status_code == 201, m.text
    mid = m.json()["data"]["report_id"]
    d = ac.delete(f"/api/labs/reports/{mid}").json()["data"]
    assert d["results_deleted"] == 1 and d["file_deleted"] is False
    assert ac.get("/api/labs/results").json()["data"] == []


def test_reading_a_report_again_takes_the_old_values_off_the_timeline(harness):
    """A read that is run again (a retry of one that stopped part-way, a job
    picked up after a restart) replaces the report's values. The "value
    confirmed" and "value corrected" entries of the old values used to stay
    on the timeline, pointing at values that no longer exist, beside a second
    "Lab report added" entry."""
    from balm.core import crypto, db as db_mod
    from balm.core import timeline as timeline_mod
    from balm.lanes.labs.engine import store
    ac, bystander = harness.login("member"), harness.login("member")
    uid = ac.user["id"]
    rows = [{"name": "Glucose", "value": "102", "unit": "mg/dL", "reference_range": "70-99", "flag": "H",
             "panel": None, "collected": "2026-03-14", "note": None},
            {"name": "Sodium", "value": "140", "unit": "mmol/L", "reference_range": "135-145", "flag": None,
             "panel": None, "collected": "2026-03-14", "note": None}]
    data = (_corpus(harness) / "M-portal-export.csv").read_bytes()

    def events(user_id=uid):
        return [(e["kind"], e["ref_type"], e["ref_id"]) for e in timeline_mod.list(user_id, cards=["labs"], limit=200)]

    def facts(rid):
        return ac.get(f"/api/labs/reports/{rid}").json()["data"]["facts"]

    harness.fake_ai.add_script(json.dumps(rows))
    r = ac.upload("/api/labs/upload", files=[("files", ("m.csv", data, "text/csv"))])
    rid = r.json()["data"][0]["report_id"]
    assert wait_job(ac, r.json()["data"][0]["job_id"])["result"]["status"] == "done"
    first = facts(rid)
    confirmed, corrected = first[0]["fact_id"], first[1]["fact_id"]
    assert ac.post(f"/api/labs/facts/{confirmed}/confirm", json={"action": "confirm"}).status_code == 200
    assert ac.post(f"/api/labs/facts/{corrected}/confirm",
                   json={"action": "correct", "value": "141"}).status_code == 200
    # someone else's report, with a confirmed value of its own, is not touched below
    theirs = bystander.post("/api/labs/manual", json={"collected_at": "2026-03-14", "rows": [
        {"name": "Zzrombulin", "value": "42", "unit": "mg/dL"}]}).json()["data"]["report_id"]
    their_fact = bystander.get(f"/api/labs/reports/{theirs}").json()["data"]["facts"][0]["fact_id"]
    assert bystander.post(f"/api/labs/facts/{their_fact}/confirm", json={"action": "confirm"}).status_code == 200
    before_theirs = events(bystander.user["id"])
    assert sorted(events()) == sorted([("report_ingested", "labs_report", rid),
                                       ("value_confirmed", "labs_fact", confirmed),
                                       ("value_corrected", "labs_fact", corrected)])

    # the read stopped part-way, and is run again
    store.set_report_status(db_mod.get_db(), crypto.keyring.for_user(uid), uid, rid, "failed",
                            {"error": "synthetic"})
    harness.fake_ai.add_script(json.dumps(rows))
    again = ac.post("/api/labs/retry", json={"report_id": rid})
    assert again.status_code == 200, again.text
    assert wait_job(ac, again.json()["data"]["job_id"])["result"]["status"] == "done"
    second = facts(rid)
    assert len(second) == len(first) and not {f["fact_id"] for f in second} & {f["fact_id"] for f in first}, \
        "the values were replaced: new values, new ids"
    assert events() == [("report_ingested", "labs_report", rid)], \
        "one entry for the report as it now is; nothing points at a value that is gone"
    assert events(bystander.user["id"]) == before_theirs
    # the audit log still has the confirmation and the correction
    actions = [e["action"] for e in ac.get("/api/labs/audit").json()["data"]]
    assert "labs.confirm" in actions and "labs.correct" in actions

    # a value confirmed after the re-read keeps its entry as before
    assert ac.post(f"/api/labs/facts/{second[0]['fact_id']}/confirm", json={"action": "confirm"}).status_code == 200
    assert sorted(events()) == sorted([("report_ingested", "labs_report", rid),
                                       ("value_confirmed", "labs_fact", second[0]["fact_id"])])


# ------------- SECFIX-B2: security review H6, M4 and the literature query
def _manual(ac, rows, collected="2019-03-04"):
    r = ac.post("/api/labs/manual", json={"collected_at": collected, "panel": "Metabolic Panel",
                                          "rows": rows})
    assert r.status_code == 201, r.text
    rid = r.json()["data"]["report_id"]
    return rid, ac.get(f"/api/labs/reports/{rid}").json()["data"]["facts"]


def test_deleting_a_report_needs_no_consent(harness):
    """Review M4: withdrawing consent must never block cleanup."""
    from balm.core import consent as c
    ac = harness.login("member")
    rid, _facts = _manual(ac, [{"name": "Glucose", "value": "102", "unit": "mg/dL"}])
    for scope in c.SCOPES:
        c.set_consent(ac.user["id"], scope, False, actor_id=ac.user["id"])
    r = ac.post("/api/labs/manual", json={"rows": [{"name": "Glucose", "value": "99", "unit": "mg/dL"}]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "consent_required"   # adding still needs it
    r = ac.delete(f"/api/labs/reports/{rid}")
    assert r.status_code == 200, r.text
    assert r.json()["data"]["results_deleted"] == 1
    assert ac.get("/api/labs/reports").json()["data"] == []


def test_the_literature_search_carries_the_table_name_of_the_test_and_nothing_else(harness):
    """Review (Low): only the analyte table's own name for a recognised test
    reaches the literature service. A label BALM did not recognise is what
    the report or the person wrote, so nothing is searched for it."""
    from balm.lanes.labs.engine import analytes
    ac = harness.login("member")
    typed = "Zzrombulin for Jane Doe 1960-01-02 record 0012345"
    _rid, facts = _manual(ac, [{"name": "Glucose", "value": "102", "unit": "mg/dL", "range": "70-99"},
                               {"name": typed, "value": "42", "unit": "mg/dL"}])
    known = next(f for f in facts if f["group"] != "unmapped")
    unknown = next(f for f in facts if f["group"] == "unmapped")
    table_name = analytes.BY_KEY[known["key"]].display.split("[")[0].strip()

    harness.fake_lit.calls.clear()
    r = ac.post("/api/labs/explain", json={"fact_id": known["fact_id"]})
    assert r.status_code == 200, r.text
    (call,) = [c for c in harness.fake_lit.calls if c["user_id"] == ac.user["id"]]
    assert call["query"] == f"{table_name} reference range clinical significance"
    for secret in ("102", "70-99", "2019-03-04", "mg/dL", known["fact_id"]):
        assert secret not in call["query"], secret
    assert len(r.json()["data"]["citations"]) == 2

    harness.fake_lit.calls.clear()
    r = ac.post("/api/labs/explain", json={"fact_id": unknown["fact_id"]})
    assert r.status_code == 200, r.text
    assert [c for c in harness.fake_lit.calls if c["user_id"] == ac.user["id"]] == [], (
        "a label the table does not know is never sent to the literature service")
    assert r.json()["data"]["citations"] == [] and r.json()["data"]["ai_draft"] is True
    asked = harness.fake_ai.calls[-1]["messages"][0]["content"]
    assert typed in asked, "the explanation itself (ai_processing consent) still names the test"


def test_the_literature_term_comes_from_the_table_not_from_the_fact(harness):
    from types import SimpleNamespace
    from balm.lanes.labs import routes as labs_routes
    from balm.lanes.labs.engine import analytes
    key = next(iter(analytes.BY_KEY))
    entry = analytes.BY_KEY[key]
    fact = SimpleNamespace(key=key, name="Jane Doe 1960-01-02", name_raw="Jane Doe 1960-01-02")
    assert labs_routes.literature_term(fact) == entry.display.split("[")[0].strip()
    for missing in ("unmapped:jane_doe", "", None):
        assert labs_routes.literature_term(SimpleNamespace(key=missing, name="Jane Doe")) is None
    sent = []
    lit = labs_routes._TableNameLit(SimpleNamespace(search=lambda q, **kw: sent.append(q) or ["hit"]), "Glucose")
    assert lit.search("anything the caller built: Jane Doe 13.5", k=4) == ["hit"]
    assert sent == ["Glucose reference range clinical significance"]
    assert labs_routes._TableNameLit(None, None).search("Jane Doe") == []


def test_audit_rows_hold_codes_and_counts_only(harness):
    """Review H6: the declared type of an upload is the browser's text; the
    audit row keeps one of four fixed words. An export of everything has no
    target id (it used to be the word "all")."""
    from balm.core import audit as audit_mod
    ac = harness.login("member")
    r = ac.upload("/api/labs/upload",
                  files=[("file", ("zebra-results.csv", b"name,value\nGlucose,102\n",
                                   "Zytoquixinamine/notes"))])
    assert r.status_code == 200, r.text
    _manual(ac, [{"name": "Glucose", "value": "987.5", "unit": "mg/dL"}])
    assert ac.get("/api/labs/fhir").status_code == 200
    rows = {e["action"]: e for e in audit_mod.for_subject(ac.user["id"], limit=50)}
    assert rows["labs.upload"]["meta"]["mime"] == "other"
    assert (rows["labs.fhir_export"]["target_type"], rows["labs.fhir_export"]["target_id"]) == ("labs", None)
    text = json.dumps([e for e in audit_mod.for_subject(ac.user["id"], limit=50)
                       if e["action"].startswith("labs.")])
    # (values with a dot or a letter outside a-f: an id minted here is hex and
    # could hold a short run of digits by chance)
    for secret in ("Zytoquixinamine", "zebra", "Glucose", "987.5", "2019-03-04"):
        assert secret not in text, secret


def test_two_unrecognised_tests_each_keep_their_row_in_the_results(harness):
    """Browser check 2026-11-10: every test the analyte table does not know shares the group
    "unmapped", and the results list kept one row per group, so a second unrecognised test
    vanished from the page and the CSV once it was confirmed."""
    ac = harness.login("member")
    r = ac.post("/api/labs/manual", json={
        "collected_at": "2026-03-14", "panel": "Special Tests",
        "rows": [{"name": "Zzrombulin", "value": "42", "unit": "mg/dL"},
                 {"name": "Quxofactor", "value": "7", "unit": "mg/dL"},
                 {"name": "Glucose", "value": "102", "unit": "mg/dL", "range": "70-99"}]})
    assert r.status_code == 201, r.text
    for f in ac.get("/api/labs/confirm-queue").json()["data"]:
        assert ac.post(f"/api/labs/facts/{f['fact_id']}/confirm", json={"action": "confirm"}).status_code == 200
    results = ac.get("/api/labs/results").json()["data"]
    names = sorted(g["name_raw"] if "name_raw" in g else g["name"] for g in results)
    assert sum("zzrombulin" in n.lower() for n in names) == 1, names
    assert sum("quxofactor" in n.lower() for n in names) == 1, names
    assert sum("glucose" in n.lower() for n in names) == 1, names
    # a later value of the same unrecognised test replaces its own row, not the other's
    r = ac.post("/api/labs/manual", json={"collected_at": "2026-04-20", "panel": "Special Tests",
                                          "rows": [{"name": "Zzrombulin", "value": "50", "unit": "mg/dL"}]})
    assert r.status_code == 201, r.text
    for f in ac.get("/api/labs/confirm-queue").json()["data"]:
        ac.post(f"/api/labs/facts/{f['fact_id']}/confirm", json={"action": "confirm"})
    results = ac.get("/api/labs/results").json()["data"]
    zz = [g for g in results if "zzrombulin" in (g.get("name_raw") or g.get("name") or "").lower()]
    qx = [g for g in results if "quxofactor" in (g.get("name_raw") or g.get("name") or "").lower()]
    assert len(zz) == 1 and zz[0]["collected"] == "2026-04-20" and zz[0]["value_raw"] == "50"
    assert len(qx) == 1 and qx[0]["collected"] == "2026-03-14"
