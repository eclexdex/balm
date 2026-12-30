"""Synthetic production/full18 Genomics rollout and pre-body refusal boundary."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
import hashlib
import json
import os
from pathlib import Path
import secrets
import socket
import sys
from types import SimpleNamespace

import pytest
from starlette.requests import Request
from starlette.testclient import TestClient

from balm import lanes
from balm.core import ai, auth, consent, crypto, db, jobs, onboard_tune, sessions, web
from balm.core.config import Settings
from balm.lanes.genomics import routes

ROOT = Path(__file__).resolve().parents[2]
PRODUCERS = ["/upload", "/rna/upload", "/rna/compare", "/pgx/run", "/seq", "/explain"]
PASSWORD = "Synthetic-Genomics-Rollout-42!"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    original = socket.socket.connect
    def connect(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            raise AssertionError("offline INET prohibited")
        return original(sock, address)
    def refuse(*args, **kwargs):
        raise AssertionError("offline DNS prohibited")
    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    yield
    proof = {}
    for name, module in tuple(sys.modules.items()):
        if name == "balm" or name.startswith("balm."):
            path = Path(module.__file__).resolve()
            assert path.is_relative_to(ROOT), "actual import outside candidate"
            proof[name] = {"origin": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    output = os.environ.get("GENOSCOPE_ORIGINS")
    if output:
        Path(output).write_text(json.dumps(proof, indent=2, sort_keys=True) + "\n")


@dataclass
class Production:
    settings: Settings
    app: object
    client: TestClient
    user: dict
    sid: str
    csrf: str

    def headers(self):
        return {"Cookie": f"__Host-balm_s={self.sid}", "Origin": self.settings.public_origin,
                "X-BALM-CSRF": self.csrf}


@pytest.fixture
def production(tmp_path):
    # Register lazy core-mounted migrations BEFORE snapshotting the registry.
    db.register_migrations(onboard_tune.PREFIX, onboard_tune.MIGRATIONS)
    saved = {name: list(entries) for name, entries in db._REGISTRY.items()}
    old_app, old_handlers = jobs._APP, dict(jobs._HANDLERS)
    key = tmp_path / "generated-synthetic-master.key"
    key.write_bytes(secrets.token_bytes(32))
    key.chmod(0o400)
    settings = Settings(env="prod", data_dir=str(tmp_path / "data"), master_key_file=str(key),
                        public_origin="https://genomics.fixture.test", ai_base="", lit_base="",
                        ai_key_file="", ai_allowlist=(), asr_base="", tts_base="")
    app = web.create_app(settings)
    assert [lane.id for lane in app.state.lanes] == lanes.ENABLED
    assert len(app.state.lanes) == 21
    assert type(app.state.ai) is ai.AIClient and type(app.state.lit) is ai.LitClient
    try:
        with TestClient(app, base_url=settings.public_origin, raise_server_exceptions=False) as client:
            jobs.stop()
            assert not any(t.is_alive() for t in jobs._THREADS)
            user = dict(auth._create_user("synthetic@genomics.fixture.test", "member", "Synthetic rollout", PASSWORD))
            db.get_db().execute("UPDATE users SET totp_enrolled=1 WHERE id=?", (user["id"],))
            for scope in consent.SCOPES:
                consent.set_consent(user["id"], scope, True, actor_id=user["id"])
            session = sessions.create(user["id"], idle_s=settings.session_idle_s, abs_s=settings.session_abs_s)
            crypto.keyring.for_user(user["id"])
            yield Production(settings, app, client, user, session["id"], session["csrf"])
    finally:
        jobs.stop()
        assert not any(t.is_alive() for t in jobs._THREADS)
        db.close_all()
        jobs._APP = old_app
        jobs._HANDLERS.clear()
        jobs._HANDLERS.update(old_handlers)
        db._REGISTRY.clear()
        db._REGISTRY.update(saved)


async def invoke(app, path, headers, receive_mode="body", method="POST"):
    calls = 0
    async def receive():
        nonlocal calls
        calls += 1
        if receive_mode == "cancel":
            raise asyncio.CancelledError()
        if receive_mode == "disconnect":
            return {"type": "http.disconnect"}
        return {"type": "http.request", "body": b'{"enabled":true,"env":"dev","tool":"gc","sequence":"ACGT"}',
                "more_body": False}
    sent = []
    async def send(message):
        sent.append(message)
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "scheme": "https",
             "method": method, "path": path, "raw_path": path.encode(), "query_string": b"enabled=true&env=dev",
             "root_path": "", "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
             "client": ("127.0.0.1", 30000), "server": ("genomics.fixture.test", 443)}
    await app(scope, receive, send)
    status = next(x["status"] for x in sent if x["type"] == "http.response.start")
    body = b"".join(x.get("body", b"") for x in sent if x["type"] == "http.response.body")
    return status, json.loads(body), calls


def snapshot(production):
    con = db.get_db()
    tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")
              if r[0].startswith("genomics_") or r[0] in ("blobs", "jobs", "audit_log", "timeline_events")]
    rows = {table: hashlib.sha256(repr([tuple(r) for r in con.execute(f'SELECT * FROM "{table}"')]).encode()).hexdigest()
            for table in tables}
    root = Path(production.settings.data_dir) / "blobs"
    files = {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob("*") if p.is_file()}
    return rows, files


def test_capability_and_card_are_canonical_rollout_not_telemetry(production):
    response = production.client.get("/api/genomics/availability", headers=production.headers())
    assert response.status_code == 200
    value = response.json()["data"]
    assert value["available"] is False and value["status"] == "coming_soon"
    assert value["legacy_tools_enabled"] is False
    assert value["badge"] == "Coming soon"
    assert value["report_custody"]["href"] == "/app/records"
    assert "not live telemetry" in value["source"].lower()
    assert [r["value"] for r in value["rows"]] == ["Not commissioned", "Cataloged, not serving", "Pending"]
    class NoRead:
        settings = production.settings
        def __getattr__(self, name):
            raise AssertionError("rollout summary must not read clinical data: " + name)
    summary = routes.summary(NoRead())
    assert summary["badge"] == {"text": "Coming soon", "tone": "hold"}
    assert summary["rows"] == value["rows"]
    assert summary["source"] == value["source"] and summary["as_of"] is None
    response = production.client.get("/api/home/cards", headers=production.headers())
    assert response.status_code == 200
    tile = next(tile for tile in response.json()["data"]["cards"] if tile["kind"] == "genomics")
    assert tile["title"] == "DNA/RNA Engine" and tile["href"] == "/app/genomics"
    assert tile["rows"] == value["rows"] and tile["badge"] == summary["badge"] and tile["error"] is None
    artifact = os.environ.get("GENOSCOPE_ORIGINS")
    if artifact:
        Path(artifact).with_name("actual-capability-tile.json").write_text(json.dumps({"capability": value, "tile": tile}, indent=2) + "\n")


@pytest.mark.parametrize("path", PRODUCERS)
def test_json_producers_never_receive_even_cancellable_body(production, path):
    before = snapshot(production)
    headers = {**production.headers(), "Content-Type": "application/json", "Content-Length": "9999999999999999"}
    status, body, receives = asyncio.run(invoke(production.app, "/api/genomics" + path, headers, "body"))
    assert (status, body["error"]["code"], receives) == (503, "feature_unavailable", 0)
    assert snapshot(production) == before


@pytest.mark.parametrize("path", PRODUCERS)
@pytest.mark.parametrize("mode,length", [("body", "999999999999999999999"), ("cancel", "-1"),
                                          ("disconnect", "not-a-number"), ("body", "0")])
def test_producers_refuse_before_receive_parser_budget_and_state(production, monkeypatch, path, mode, length):
    before = snapshot(production)
    def forbidden(*args, **kwargs):
        raise AssertionError("unavailable producer touched parser/admission/blob/job/AI")
    monkeypatch.setattr(web, "_parse_uploads", forbidden)
    monkeypatch.setattr(production.app.state.blobs, "put", forbidden)
    monkeypatch.setattr(production.app.state.blobs, "get", forbidden)
    monkeypatch.setattr(jobs, "submit", forbidden)
    monkeypatch.setattr(ai, "_http_post", forbidden)
    before_admission = (web.UPLOAD_ADMISSION.active, web.UPLOAD_ADMISSION.reserved)
    headers = {**production.headers(), "Content-Type": "multipart/form-data; boundary=unfinished",
               "Content-Length": length, "X-Genomics-Enabled": "true"}
    status, body, receives = asyncio.run(invoke(production.app, "/api/genomics" + path, headers, mode))
    assert status == 503 and body["error"]["code"] == "feature_unavailable", (status, body)
    assert "coming soon" in body["error"]["message"].lower()
    assert receives == 0, "availability refusal consumed request body"
    assert snapshot(production) == before
    assert (web.UPLOAD_ADMISSION.active, web.UPLOAD_ADMISSION.reserved) == before_admission == (0, 0)


@pytest.mark.parametrize("path", PRODUCERS)
def test_auth_csrf_and_role_still_precede_availability(production, path):
    url = "/api/genomics" + path
    headers = {"Origin": production.settings.public_origin}
    assert asyncio.run(invoke(production.app, url, headers))[::2] == (401, 0)
    headers = production.headers()
    headers.pop("X-BALM-CSRF")
    status, body, count = asyncio.run(invoke(production.app, url, headers))
    assert (status, body["error"]["code"], count) == (403, "csrf", 0)
    # Exercise the actual adapter's role boundary without inventing a new role.
    route = next(r for r in routes.LANE.routes if r.path == path)
    endpoint = web.make_endpoint(route.handler, settings=production.settings, app_ref={"app": production.app},
                                 role="admin", upload=route.upload)
    async def check_role():
        request = Request({"type": "http", "headers": [], "method": "POST", "path": url,
                           "balm": {"user": production.user}})
        result = await endpoint(request)
        return result.status_code, json.loads(result.body)
    status, body = asyncio.run(check_role())
    assert (status, body["error"]["code"]) == (403, "forbidden")


@pytest.mark.parametrize("name", ["h_upload", "h_rna_upload", "h_rna_compare", "h_pgx_run", "h_seq", "h_explain"])
def test_direct_producers_have_same_pure_guard(production, name):
    handler = getattr(routes, name)
    class NoWork:
        settings = production.settings
        def __getattr__(self, key):
            raise AssertionError("direct producer read before availability: " + key)
    with pytest.raises(web.ApiError) as caught:
        handler(NoWork())
    assert (caught.value.code, caught.value.status) == ("feature_unavailable", 503)
    with pytest.raises(web.ApiError) as early:
        handler._availability_check(production.settings)
    assert early.value.code == "feature_unavailable"


@pytest.mark.parametrize("env", ["prod", "PROD", "", None, "production", "staging"])
def test_unknown_or_production_settings_fail_closed(production, env):
    from balm.lanes.genomics.availability import require_available
    with pytest.raises(web.ApiError) as caught:
        require_available(SimpleNamespace(env=env))
    assert (caught.value.code, caught.value.status) == ("feature_unavailable", 503)


@pytest.mark.parametrize("env", ["dev", "test"])
def test_explicit_nonproduction_tools_do_not_claim_dna_model_readiness(production, env):
    from balm.lanes.genomics.availability import capability, require_available
    settings = replace(production.settings, env=env)
    assert require_available(settings) is None
    value = capability(settings)
    assert value["available"] is False
    assert value["legacy_tools_enabled"] is True
    assert value["rows"][1]["value"] == "Cataloged, not serving"


def test_replayed_real_job_fails_before_clinical_read_or_compute(production, monkeypatch):
    calls = []
    def forbidden(*args, **kwargs):
        calls.append(True)
        raise AssertionError("queued production parse touched clinical data")
    monkeypatch.setattr(production.app.state.blobs, "get", forbidden)
    monkeypatch.setattr(production.app.state.blobs, "meta", forbidden)
    monkeypatch.setattr(routes.storage, "open_record", forbidden)
    monkeypatch.setattr(routes, "WorkBudget", forbidden)
    # A real persisted queued/running job, replayed via real core binding.
    jid = jobs.submit("genomics.parse", production.user["id"], {"file_id": "synthetic-not-read", "env": "dev"})
    jobs.bind(production.app)
    assert jobs.get(jid, production.user["id"]).status == "queued"
    jobs._run(jid)
    job = jobs.get(jid, production.user["id"])
    assert job.status == "failed" and "feature_unavailable" in job.error, job
    assert calls == []
    assert db.get_db().execute("SELECT COUNT(*) FROM genomics_files").fetchone()[0] == 0


def test_unbound_job_refuses_before_context_payload_or_db(monkeypatch):
    monkeypatch.setattr(jobs, "_APP", None)
    class NoRead:
        def __getattr__(self, key):
            raise AssertionError("unbound job touched " + key)
    with pytest.raises(web.ApiError) as caught:
        routes.job_parse(NoRead())
    assert caught.value.code == "feature_unavailable"


def test_full_lane_hooks_and_jobs_are_not_dropped(production):
    lane = next(lane for lane in production.app.state.lanes if lane.id == "genomics")
    assert lane.jobs["genomics.parse"] is routes.job_parse
    assert callable(lane.on_startup) and callable(lane.on_user_delete) and callable(lane.export)
    assert len(lane.migrations) == 10
    for path in ("/files", "/variants", "/rna/datasets", "/export"):
        assert production.client.get("/api/genomics" + path, headers=production.headers()).status_code == 200
