"""Actual production Settings/full18 HTTP guards; no fake AI or model calls."""
from __future__ import annotations
from dataclasses import dataclass
import json
from pathlib import Path
import secrets
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from balm import lanes
from balm.core import ai, auth, consent, crypto, db, jobs, onboard_tune, sessions, web
from balm.core.config import Settings
from balm.lanes.swarm.engine import store as swarm_store
from balm.lanes.records import engine as records
from .test_templates import sample_run, VALUE


@dataclass
class Production:
    client: TestClient
    settings: Settings
    app: object
    users: dict
    headers_by_role: dict
    def get(self, path, role="member"):
        return self.client.get(path, headers=self.headers_by_role[role])
    def post(self, path, body=None, role="member"):
        return self.client.post(path, json={} if body is None else body, headers=self.headers_by_role[role])


@pytest.fixture
def production(tmp_path):
    db.register_migrations(onboard_tune.PREFIX, onboard_tune.MIGRATIONS)
    saved = {name: list(entries) for name, entries in db._REGISTRY.items()}
    old_app, old_handlers = jobs._APP, dict(jobs._HANDLERS)
    key = tmp_path / "generated-synthetic-master.key"
    key.write_bytes(secrets.token_bytes(32))
    key.chmod(0o400)
    settings = Settings(env="prod", data_dir=str(tmp_path / "data"), master_key_file=str(key),
                        public_origin="https://reports.fixture.test", ai_base="", lit_base="",
                        ai_key_file="", ai_allowlist=(), asr_base="", tts_base="")
    app = web.create_app(settings)
    assert [lane.id for lane in app.state.lanes] == lanes.ENABLED
    assert len(app.state.lanes) == 21
    assert type(app.state.ai) is ai.AIClient and type(app.state.lit) is ai.LitClient
    try:
        with TestClient(app, base_url=settings.public_origin, raise_server_exceptions=False) as client:
            jobs.stop()
            assert not any(thread.is_alive() for thread in jobs._THREADS)
            users, headers = {}, {}
            for label, role in (("member", "member"), ("foreign", "member"), ("admin", "admin")):
                user = dict(auth._create_user(f"{label}@reports.fixture.test", role, "SYNTHETIC " + label,
                                             "Synthetic-Reports-42!"))
                db.get_db().execute("UPDATE users SET totp_enrolled=1 WHERE id=?", (user["id"],))
                for scope in consent.SCOPES:
                    consent.set_consent(user["id"], scope, True, actor_id=user["id"])
                session = sessions.create(user["id"], idle_s=settings.session_idle_s, abs_s=settings.session_abs_s)
                crypto.keyring.for_user(user["id"])
                users[label] = user
                headers[label] = {"Cookie": f"__Host-balm_s={session['id']}", "Origin": settings.public_origin,
                                  "X-BALM-CSRF": session["csrf"]}
            yield Production(client, settings, app, users, headers)
    finally:
        jobs.stop()
        assert not any(thread.is_alive() for thread in jobs._THREADS)
        db.close_all()
        jobs._APP = old_app
        jobs._HANDLERS.clear(); jobs._HANDLERS.update(old_handlers)
        db._REGISTRY.clear(); db._REGISTRY.update(saved)


def seeded_swarm(production, state="held"):
    uid = production.users["member"]["id"]
    payload = sample_run()
    rid = swarm_store.new_run(uid, question=payload["question"], records=payload["records"], job_id=None)
    swarm_store.update_payload(uid, rid, {key: payload[key] for key in
                               ("question", "records", "claims", "groups", "roster", "dropped", "synthesis", "lit_hits")})
    swarm_store.set_status(uid, rid, state)
    return rid


@pytest.mark.parametrize("fmt", ["txt", "html"])
def test_real_swarm_http_release_only_and_foreign_404(production, fmt):
    rid = seeded_swarm(production)
    path = f"/api/swarm/runs/{rid}/export?format={fmt}"
    response = production.get(path)
    assert response.status_code == 409 and response.json()["error"]["code"] == "run_held"
    for role in ("foreign", "admin"):
        foreign = production.get(path, role)
        unknown = production.get(f"/api/swarm/runs/sr_unknown/export?format={fmt}", role)
        assert foreign.status_code == unknown.status_code == 404
        assert foreign.json() == unknown.json()
    assert production.client.get(path).status_code == 401
    response = production.post(f"/api/swarm/runs/{rid}/release")
    assert response.status_code == 200 and response.json()["data"]["status"] == "released"
    exported = production.get(path)
    assert exported.status_code == 200 and "attachment" in exported.headers["content-disposition"]
    assert exported.headers["cache-control"] == "no-store"
    assert "AI-generated synthesis" in exported.text and "97.5%" in exported.text
    assert production.post(f"/api/swarm/runs/{rid}/discard").status_code == 200
    assert production.get(path).status_code == 409


def test_case_release_consent_confirm_and_real_foreign_404(production):
    response = production.post("/api/case/cases", {"title": "SYNTHETIC reports case"})
    assert response.status_code == 200, response.text
    cid = response.json()["data"]["case"]["id"]
    response = production.post(f"/api/case/cases/{cid}/sheet")
    assert response.status_code == 200, response.text
    sid = response.json()["data"]["sheet"]["id"]
    path = f"/api/case/sheets/{sid}"
    assert production.get(path + "/print").status_code == 200  # Existing owner draft preview, not a release gate.
    for role in ("foreign", "admin"):
        assert production.get(path + "/print", role).status_code == 404
    assert production.post(path + "/release", {"confirm": False}).status_code == 400
    uid = production.users["member"]["id"]
    consent.set_consent(uid, "share_clinician", False, actor_id=uid)
    response = production.post(path + "/release", {"confirm": True})
    assert response.status_code == 409 and response.json()["error"]["code"] == "consent_required"
    consent.set_consent(uid, "share_clinician", True, actor_id=uid)
    response = production.post(path + "/release", {"confirm": True})
    assert response.status_code == 200 and response.json()["data"]["sheet"]["released_at"]
    assert production.get(path + "/print").status_code == 200


def test_real_records_medication_http_and_account_hook_exports(production):
    response = production.post("/api/records/items", {"kind": "medication", "display": VALUE,
                                                    "status": "active", "value": {"dose": "4.2 mg"}})
    assert response.status_code == 200, response.text
    response = production.get("/api/records/export/fhir")
    assert response.status_code == 200, response.text
    bundle = response.json()
    assert bundle["entry"][0]["resource"]["resourceType"] == "MedicationStatement"
    assert "attachment" in response.headers["content-disposition"]
    assert production.get("/api/records/export/fhir", "foreign").json()["entry"] == []
    from balm.lanes.records.routes import account_export
    uid = production.users["member"]["id"]
    exports = account_export(SimpleNamespace(user=SimpleNamespace(id=uid), db=db.get_db(), ukey=crypto.keyring.for_user(uid)))
    assert set(exports) == {"items.json", "documents.json", "items.fhir.json"}
    assert json.loads(exports["items.fhir.json"])["entry"][0]["resource"]["resourceType"] == "MedicationStatement"
    assert "97.5%" in exports["items.json"].decode()
