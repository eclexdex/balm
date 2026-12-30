"""Real production/full18 fixture, synthetic only; no balm.testing or AI substitutes."""
from __future__ import annotations
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import secrets
import socket
import sys
import time

import pytest
from starlette.testclient import TestClient
from starlette.applications import Starlette
from balm import lanes
from balm.core import ai, auth, crypto, db, jobs, totp, web
from balm.core.config import Settings

ROOT = Path(__file__).resolve().parents[2]
PASSWORD = "Synthetic-Advocacy-Sapphire-84!"

@dataclass(repr=False)
class Member:
    production: Production
    uid: str
    sid: str = field(repr=False)
    csrf: str = field(repr=False)
    factor: str = field(repr=False)

    def request(self, method, path, **kwargs):
        return self.production.client.request(method, path, headers={
            "Cookie": f"__Host-balm_s={self.sid}", "X-BALM-CSRF": self.csrf,
            "Origin": self.production.settings.public_origin}, **kwargs)

    def delete(self):
        return self.request("POST", "/api/account/delete", json={"password": PASSWORD,
            "code": totp.totp_at(self.factor, int(time.time()) + 30)})

    def consent(self, **changes):
        response = self.request("PUT", "/api/account/consents", json={"consents": changes})
        assert response.status_code == 200

@dataclass
class Production:
    settings: Settings
    app: Starlette
    client: TestClient
    serial: int = 0

    def member(self):
        self.serial += 1
        row = auth._create_user(f"advocacy-{self.serial}@synthetic.invalid", "member", "Synthetic advocacy member", PASSWORD)
        self.client.cookies.clear()
        response = self.client.post("/api/auth/login", json={"email": row["email"], "password": PASSWORD},
            headers={"Origin": self.settings.public_origin})
        assert response.status_code == 200
        body = response.json()["data"]
        assert body["step"] == "enroll"
        response = self.client.post("/api/auth/totp", json={"challenge": body["challenge"],
            "code": totp.totp_at(body["secret"], int(time.time()))}, headers={"Origin": self.settings.public_origin})
        assert response.status_code == 200
        member = Member(self, row["id"], self.client.cookies["__Host-balm_s"], response.json()["data"]["csrf"], body["secret"])
        self.client.cookies.clear()
        member.consent(store=True, share_clinician=True)
        crypto.keyring.for_user(member.uid)
        return member


def import_proof():
    result = {}
    for name, mod in list(sys.modules.items()):
        if name == "balm" or name.startswith("balm."):
            filename = mod.__file__
            assert filename is not None
            path = Path(filename).resolve()
            assert path.is_relative_to(ROOT), "application imported outside private candidate"
            result[name] = {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    return result

@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("offline advocacy test attempted network")
    real_connect, real_bind = socket.socket.connect, socket.socket.bind
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    def connect(sock, address):
        return refuse() if sock.family in (socket.AF_INET, socket.AF_INET6) else real_connect(sock, address)
    def bind(sock, address):
        return refuse() if sock.family in (socket.AF_INET, socket.AF_INET6) else real_bind(sock, address)
    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    monkeypatch.setattr(socket.socket, "bind", bind)
    yield

@pytest.fixture
def production(tmp_path):
    key = tmp_path / "generated-synthetic-master.key"
    key.write_bytes(secrets.token_bytes(32))
    key.chmod(0o400)
    settings = Settings(env="prod", data_dir=str(tmp_path / "data"), master_key_file=str(key),
        public_origin="https://advocacy.synthetic.invalid", ai_base="", lit_base="", ai_key_file="", ai_allowlist=())
    app = web.create_app(settings)
    assert [lane.id for lane in app.state.lanes] == lanes.ENABLED
    assert len(app.state.lanes) == 21
    assert type(app.state.ai) is ai.AIClient and type(app.state.lit) is ai.LitClient
    try:
        with TestClient(app, base_url=settings.public_origin, raise_server_exceptions=False) as client:
            yield Production(settings, app, client)
    finally:
        jobs.stop()
        assert not any(thread.is_alive() for thread in jobs._THREADS)
        proof = import_proof()
        directory = os.environ.get("ADVOCACY_ORIGINS")
        if directory:
            target = Path(directory)
            target.mkdir(parents=True, exist_ok=True)
            (target / (tmp_path.name + ".json")).write_text(json.dumps(proof, indent=2) + "\n")
        db.close_all()
