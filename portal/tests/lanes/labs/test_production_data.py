"""Fresh synthetic panel witnesses for QL-4."""
import secrets

from balm.core import db


def test_manual_panel_is_sealed_not_a_plaintext_label(harness):
    ac = harness.login()
    panel = "Synthetic panel SYNQL4" + secrets.token_hex(12)
    response = ac.post("/api/labs/manual", json={"panel": panel,
        "rows": [{"name": "Glucose", "value": "95", "unit": "mg/dL"}]})
    assert response.status_code == 201, response.text
    rid = response.json()["data"]["report_id"]
    result = ac.get("/api/labs/reports/" + rid).json()["data"]
    assert result["report"]["panel"] == panel
    assert result["facts"][0]["panel"] == panel
    rows = db.get_db().execute("SELECT panel FROM labs_facts WHERE user_id=?",
                              (ac.user["id"],)).fetchall()
    assert rows and all(row["panel"] is None for row in rows)
    from pathlib import Path
    for path in Path(harness.settings.data_dir).rglob("*"):
        if path.is_file():
            assert panel.encode() not in path.read_bytes(), str(path)


def test_ai_consent_checked_before_fact_decryption(harness, monkeypatch):
    from balm.core import consent
    from balm.lanes.labs.engine import store
    ac = harness.login()
    ac.post("/api/labs/manual", json={"rows": [{"name": "Glucose", "value": "95", "unit": "mg/dL"}]})
    fid = ac.get("/api/labs/results").json()["data"][0]["fact_id"]
    consent.set_consent(ac.user["id"], "ai_processing", False, actor_id=ac.user["id"])
    calls = []
    original = store._load_fact
    def witness(*args, **kwargs):
        calls.append(True)
        return original(*args, **kwargs)
    monkeypatch.setattr(store, "_load_fact", witness)
    response = ac.post("/api/labs/explain", json={"fact_id": fid})
    assert response.status_code == 409
    assert calls == []


def test_revoked_store_consent_precedes_intake_decryption(harness, monkeypatch):
    import time
    from balm.core import consent, jobs
    ac = harness.login()
    jobs.stop()
    response = ac.upload("/api/labs/upload", files=[("file", ("synthetic.csv",
        b"name,value,unit\nGlucose,95,mg/dL\n", "text/csv"))])
    assert response.status_code == 200, response.text
    jid = response.json()["data"][0]["job_id"]
    consent.set_consent(ac.user["id"], "store", False, actor_id=ac.user["id"])
    calls = []
    original = harness.app.state.blobs.get
    def witness(*args, **kwargs):
        calls.append(True)
        return original(*args, **kwargs)
    monkeypatch.setattr(harness.app.state.blobs, "get", witness)
    try:
        jobs.start(harness.app)
        deadline = time.monotonic() + 15
        status = None
        while time.monotonic() < deadline:
            status = ac.get("/api/labs/jobs/" + jid).json()["data"]["status"]
            if status in ("done", "failed"):
                break
            time.sleep(0.02)
        assert status == "failed"
        assert calls == []
    finally:
        jobs.stop()
        jobs.start(harness.app)
