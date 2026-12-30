"""Production/full-registry SQLite erasure acknowledgement, synthetic and offline.

A checked checkpoint is necessary, not a claim about backups or arbitrary
forensic copies. Refusal before commit preserves account/MFA; failure after
commit must report pending disk cleanup without pretending rollback.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import secrets
import socket
import sqlite3
import sys
import time
import traceback

import pytest
from starlette.testclient import TestClient

from balm import lanes
from balm.core import ai, audit, auth, crypto, db, jobs, onboard_tune, totp, web
from balm.core.config import Settings

ROOT = Path(__file__).resolve().parents[2]
PASSWORD = "Synthetic-Erasure-Canyon-42!"
VECTOR = b"SYNTHETIC FORENSIC RECOVERY VECTOR"
AAD = "privacy:retained:synthetic"
ITEM = {"title": "Synthetic erasure item", "category": "other", "cadence_n": 1,
        "cadence_unit": "m", "anchor_date": "2026-01-01", "note": "Synthetic only"}


def observe(name, value):
    directory = os.environ.get("ERASURE_ARTIFACTS")
    if directory:
        target = Path(directory) / (name + ".json")
        with target.open("x") as stream:
            json.dump(value, stream, indent=2, sort_keys=True)
            stream.write("\n")


def import_origins():
    manifest_path = os.environ.get("ERASURE_SOURCE_MANIFEST")
    manifest = json.loads(Path(manifest_path).read_text()) if manifest_path else None
    result = {}
    for name, module in list(sys.modules.items()):
        if name == "balm" or name.startswith("balm."):
            filename = module.__file__
            assert filename is not None, "application module has no source origin"
            path = Path(filename).resolve()
            assert path.is_relative_to(ROOT), "application imported outside candidate root"
            rel = path.relative_to(ROOT).as_posix()
            sha = hashlib.sha256(path.read_bytes()).hexdigest()
            if manifest is not None:
                assert manifest[rel] == sha, "application import hash differs from candidate manifest"
            result[name] = {"origin": str(path), "sha256": sha}
    return result


@pytest.fixture(autouse=True)
def offline_wall(monkeypatch):
    real_connect, real_bind = socket.socket.connect, socket.socket.bind
    attempts = []

    def connect(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            attempts.append("connect")
            raise AssertionError("offline INET connection refused")
        return real_connect(sock, address)

    def bind(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            frame = traceback.extract_stack(limit=3)[-2]
            if frame.name == "_has_ipv6" and frame.filename.endswith("/urllib3/util/connection.py"):
                raise OSError("offline dependency capability probe refused")
            attempts.append("bind")
            raise AssertionError("offline INET bind refused")
        return real_bind(sock, address)

    def refuse(*args, **kwargs):
        attempts.append("dns_or_connect_ex")
        raise AssertionError("offline DNS/INET refused")

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "bind", bind)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    import_origins()
    yield
    import_origins()
    assert attempts == [], "forbidden network attempt"


@dataclass
class Account:
    production: Production
    uid: str
    sid: str
    csrf: str
    factor: str

    def request(self, method, path, **kwargs):
        headers = {"Cookie": f"__Host-balm_s={self.sid}",
                   "Origin": self.production.settings.public_origin, "X-BALM-CSRF": self.csrf}
        return self.production.client.request(method, path, headers=headers, **kwargs)

    def credentials(self):
        return {"password": PASSWORD, "code": totp.totp_at(self.factor, int(time.time()) + 30)}

    def delete(self, body=None):
        return self.request("POST", "/api/account/delete", json=body or self.credentials())


@dataclass
class Production:
    settings: Settings
    app: object
    client: TestClient
    serial: int = 0

    @property
    def database(self):
        return Path(self.settings.data_dir) / "balm.db"

    def account(self):
        self.serial += 1
        row = auth._create_user(f"synthetic-{self.serial}@erasure.fixture.test", "member",
                                "Synthetic erasure account", PASSWORD)
        self.client.cookies.clear()
        response = self.client.post("/api/auth/login", json={"email": row["email"], "password": PASSWORD},
                                    headers={"Origin": self.settings.public_origin})
        assert response.status_code == 200, "synthetic login failed"
        body = response.json()["data"]
        assert body["step"] == "enroll"
        factor = body["secret"]
        response = self.client.post("/api/auth/totp", json={"challenge": body["challenge"],
            "code": totp.totp_at(factor, int(time.time()))}, headers={"Origin": self.settings.public_origin})
        assert response.status_code == 200, "synthetic MFA enrollment failed"
        account = Account(self, row["id"], self.client.cookies["__Host-balm_s"], response.json()["data"]["csrf"], factor)
        self.client.cookies.clear()
        response = account.request("PUT", "/api/account/consents", json={"consents": {"store": True}})
        assert response.status_code == 200
        crypto.keyring.for_user(account.uid)
        assert account.request("POST", "/api/watch/items", json=ITEM).status_code == 200
        return account


@pytest.fixture
def production(tmp_path):
    saved = {name: list(entries) for name, entries in db._REGISTRY.items()}
    db.register_migrations(onboard_tune.PREFIX, onboard_tune.MIGRATIONS)
    key = tmp_path / "synthetic-generated-master.key"
    key.write_bytes(secrets.token_bytes(32))
    key.chmod(0o400)
    settings = Settings(env="prod", data_dir=str(tmp_path / "data"), master_key_file=str(key),
                            public_origin="https://erasure.fixture.test", ai_base="", lit_base="",
                            ai_key_file="", ai_allowlist=(), asr_base="", tts_base="")
    app = web.create_app(settings)
    assert [lane.id for lane in app.state.lanes] == lanes.ENABLED
    assert len(app.state.lanes) == 21
    assert type(app.state.ai) is ai.AIClient and type(app.state.lit) is ai.LitClient
    try:
        with TestClient(app, base_url=settings.public_origin, raise_server_exceptions=False) as client:
            jobs.stop()
            assert not any(thread.is_alive() for thread in jobs._THREADS)
            yield Production(settings, app, client)
    finally:
        jobs.stop()
        assert not any(thread.is_alive() for thread in jobs._THREADS)
        db.close_all()
        db._REGISTRY.clear()
        db._REGISTRY.update(saved)
        observe("origins-" + tmp_path.name, import_origins())


def protected_state(uid):
    """Fingerprint sensitive state without emitting credentials, keys or tokens.

    last_seen is intentionally excluded: middleware slides the idle deadline
    even when deletion is refused; the session itself must remain unchanged.
    """
    con = db.get_db()
    rows = {}
    for table in ("users", "user_keys", "user_shredded", "consents", "recovery_codes",
                  "login_challenges", "enrollments", "watch_items", "watch_events"):
        column = "id" if table == "users" else "user_id"
        values = [tuple(row) for row in con.execute(f"SELECT * FROM {table} WHERE {column}=?", (uid,))]
        rows[table] = hashlib.sha256(repr(values).encode()).hexdigest()
    values = [tuple(row) for row in con.execute(
        "SELECT id,user_id,csrf,created,expires_abs,revoked FROM sessions WHERE user_id=? ORDER BY id", (uid,))]
    rows["sessions"] = hashlib.sha256(repr(values).encode()).hexdigest()
    return rows


def vector(uid):
    sealed = crypto.keyring.for_user(uid).seal(VECTOR, AAD)
    wrapped = bytes(db.get_db().execute("SELECT wrapped FROM user_keys WHERE user_id=?", (uid,)).fetchone()[0])
    return wrapped, sealed


def residue(production, uid, wrapped, sealed):
    found, recovered = [], False
    for filename in ("balm.db", "balm.db-wal"):
        path = Path(production.settings.data_dir) / filename
        data = path.read_bytes() if path.exists() else b""
        offset = data.find(wrapped)
        found.append({"file": filename, "bytes": len(data), "wrapped_udk_present": offset >= 0})
        if offset >= 0:
            disk_envelope = data[offset:offset + len(wrapped)]
            recreated = crypto.UserKey(crypto.master_open(disk_envelope, f"udk:{uid}"))
            recovered |= recreated.open(sealed, AAD) == VECTOR
    return {"residue": found, "synthetic_ciphertext_recovered_from_actual_disk_residue": recovered}


def checkpoint(con):
    previous = con.execute("PRAGMA busy_timeout").fetchone()[0]
    try:
        con.execute("PRAGMA busy_timeout=0")
        return tuple(con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone())
    finally:
        con.execute(f"PRAGMA busy_timeout={int(previous)}")


def reader_for(production, uid):
    reader = sqlite3.connect(production.database, isolation_level=None, check_same_thread=False)
    reader.execute("PRAGMA query_only=ON")
    reader.execute("BEGIN")
    assert reader.execute("SELECT count(*) FROM user_keys WHERE user_id=?", (uid,)).fetchone()[0] == 1
    return reader


def assert_committed(owner):
    con = db.get_db()
    assert auth.user_by_id(owner.uid)["disabled"] == 1
    assert not crypto.keyring.has_key(owner.uid)
    for table in ("sessions", "recovery_codes", "watch_items", "consents"):
        assert con.execute(f"SELECT count(*) FROM {table} WHERE user_id=?", (owner.uid,)).fetchone()[0] == 0
    with pytest.raises(crypto.KeyShredded):
        crypto.keyring.for_user(owner.uid)
    assert con.execute("SELECT count(*) FROM audit_log WHERE action='account.delete' AND subject_user_id=?", (owner.uid,)).fetchone()[0] == 1
    assert owner.request("GET", "/api/auth/session").status_code == 401
    assert audit.verify_chain().ok


def assert_pending(response):
    assert response.status_code == 503, "committed deletion must not acknowledge incomplete disk cleanup as success"
    assert response.json()["ok"] is False
    assert response.json()["error"]["code"] == "deletion_cleanup_pending"
    message = response.json()["error"]["message"].lower()
    assert "removed" in message and "pending" in message and "operator" in message
    assert "rolled back" not in message and "unchanged" not in message
    assert "deleted" not in response.json().get("data", {})
    assert any("__Host-balm_s=" in cookie and "Max-Age=0" in cookie for cookie in response.headers.get_list("set-cookie"))


def test_no_reader_200_requires_actual_disk_key_erasure(production):
    owner, other = production.account(), production.account()
    before = protected_state(other.uid)
    wrapped, sealed = vector(owner.uid)
    assert checkpoint(db.get_db()) == (0, 0, 0)
    response = owner.delete()
    assert response.status_code == 200
    assert response.json() == {"ok": True, "data": {"deleted": True}}
    result = residue(production, owner.uid, wrapped, sealed)
    observe("no-reader", {"status": response.status_code, **result})
    assert not any(row["wrapped_udk_present"] for row in result["residue"])
    assert not result["synthetic_ciphertext_recovered_from_actual_disk_residue"]
    assert_committed(owner)
    assert protected_state(other.uid) == before
    assert other.request("GET", "/api/auth/session").status_code == 200


def test_wal_reader_refuses_before_mfa_or_account_change_then_same_factor_retry(production):
    owner, other = production.account(), production.account()
    other_before = protected_state(other.uid)
    wrapped, sealed = vector(owner.uid)
    assert checkpoint(db.get_db()) == (0, 0, 0)
    # Force a nonempty WAL whose pre-delete snapshot is pinned by this reader.
    db.get_db().execute("UPDATE users SET display_name='Synthetic WAL snapshot' WHERE id=?", (owner.uid,))
    assert Path(str(production.database) + "-wal").stat().st_size > 32
    before = protected_state(owner.uid)
    reader = reader_for(production, owner.uid)
    body = owner.credentials()
    started = time.monotonic()
    try:
        response = owner.delete(body)
        elapsed = time.monotonic() - started
        result = residue(production, owner.uid, wrapped, sealed)
        observe("wal-held-reader", {"status": response.status_code, "elapsed_s": elapsed, **result})
        assert response.status_code == 409, "pinned WAL reader must refuse before irreversible deletion"
        assert response.json()["error"]["code"] == "deletion_busy"
        assert elapsed < 5, "checkpoint readiness must not wait the default15s timeout"
        assert protected_state(owner.uid) == before
        assert protected_state(other.uid) == other_before
        assert owner.request("GET", "/api/auth/session").status_code == 200
        assert crypto.keyring.has_key(owner.uid)
        assert result["synthetic_ciphertext_recovered_from_actual_disk_residue"]
        assert db.get_db().execute("SELECT count(*) FROM audit_log WHERE action='account.delete'").fetchone()[0] == 0
        assert reader.execute("SELECT count(*) FROM user_keys WHERE user_id=?", (owner.uid,)).fetchone()[0] == 1
    finally:
        reader.rollback()
        reader.close()
    assert owner.delete(body).status_code == 200, "safe refusal must not consume the reusable MFA step"
    assert_committed(owner)
    assert not residue(production, owner.uid, wrapped, sealed)["synthetic_ciphertext_recovered_from_actual_disk_residue"]
    assert protected_state(other.uid) == other_before


class CheckpointConnection:
    """Delegate real SQLite; inject only actual checkpoint boundaries/results."""
    def __init__(self, real, callback):
        self.real, self.callback = real, callback
        self.calls = []

    def __getattr__(self, name):
        return getattr(self.real, name)

    def execute(self, sql, parameters=()):
        if sql.strip().upper() == "PRAGMA WAL_CHECKPOINT(TRUNCATE)":
            self.calls.append({"busy_timeout": self.real.execute("PRAGMA busy_timeout").fetchone()[0],
                               "in_transaction": self.real.in_transaction})
            replacement = self.callback(self, len(self.calls))
            if replacement is not None:
                return replacement
        return self.real.execute(sql, parameters)


class Result:
    def __init__(self, row):
        self.row = row

    def fetchone(self):
        return self.row


def install_checkpoint_probe(monkeypatch, callback):
    original = db.get_db
    wrappers = {}

    def get_db():
        con = original()
        if id(con) not in wrappers:
            wrappers[id(con)] = CheckpointConnection(con, callback)
        return wrappers[id(con)]

    monkeypatch.setattr(db, "get_db", get_db)
    return wrappers


@pytest.mark.parametrize("phase", ["checkpointed_main", "after_preflight", "after_commit"])
def test_real_reader_gap_reports_pending_not_rollback(production, monkeypatch, phase):
    owner, other = production.account(), production.account()
    other_before = protected_state(other.uid)
    wrapped, sealed = vector(owner.uid)
    real_con = db.get_db()
    assert checkpoint(real_con) == (0, 0, 0)
    readers, results = [], []

    def callback(proxy, number):
        if number == 1 and phase in ("checkpointed_main", "after_preflight"):
            result = tuple(proxy.real.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone())
            results.append(result)
            assert result == (0, 0, 0)
            readers.append(reader_for(production, owner.uid))
            if phase == "checkpointed_main":
                # This real second preflight sees the reader on already-truncated MAIN.
                result = tuple(proxy.real.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone())
                results.append(result)
                assert result == (0, 0, 0), "main-file reader is invisible to empty-WAL checkpoint"
            return Result(result)
        if number == 2 and phase == "after_commit":
            # A reader that begins after commit cannot see the live key, but
            # can still pin the WAL; never downgrade final busy to success.
            reader = sqlite3.connect(production.database, isolation_level=None, check_same_thread=False)
            reader.execute("BEGIN")
            assert reader.execute("SELECT count(*) FROM user_keys WHERE user_id=?", (owner.uid,)).fetchone()[0] == 0
            readers.append(reader)
        return None

    wrappers = install_checkpoint_probe(monkeypatch, callback)
    try:
        response = owner.delete()
        result = residue(production, owner.uid, wrapped, sealed)
        observe("reader-gap-" + phase, {"status": response.status_code, "preflight_results": results, **result})
        assert_pending(response)
        assert_committed(owner)
        assert protected_state(other.uid) == other_before
        assert other.request("GET", "/api/auth/session").status_code == 200
        calls = [call for proxy in wrappers.values() for call in proxy.calls]
        assert len(calls) == 2
        assert all(call == {"busy_timeout": 0, "in_transaction": False} for call in calls)
        if phase != "after_commit":
            assert result["synthetic_ciphertext_recovered_from_actual_disk_residue"], "witness must show actual old key recovery before reader release"
        assert checkpoint(real_con)[0] == 1
    finally:
        for reader in readers:
            reader.rollback()
            reader.close()
    assert checkpoint(real_con) == (0, 0, 0)
    cleared = residue(production, owner.uid, wrapped, sealed)
    assert not any(row["wrapped_udk_present"] for row in cleared["residue"])
    assert not cleared["synthetic_ciphertext_recovered_from_actual_disk_residue"]
    assert protected_state(other.uid) == other_before


@pytest.mark.parametrize("phase", ["preflight", "postcommit"])
@pytest.mark.parametrize("outcome", ["busy", "exception", "missing", "nontruncated", "not_wal"])
def test_checkpoint_failure_is_explicit_and_restores_timeout(production, monkeypatch, phase, outcome):
    owner, other = production.account(), production.account()
    before, other_before = protected_state(owner.uid), protected_state(other.uid)
    body = owner.credentials()
    target = 1 if phase == "preflight" else 2
    real_get_db = db.get_db

    def callback(proxy, number):
        if number != target:
            return None
        assert proxy.real.in_transaction is False, "checkpoint must not run inside deletion transaction"
        if outcome == "exception":
            raise sqlite3.OperationalError("SYNTHETIC_PRIVATE_CHECKPOINT_DETAIL")
        return Result({"busy": (1, 13, 0), "missing": None,
                       "nontruncated": (0, 13, 13), "not_wal": (0, -1, -1)}[outcome])

    wrappers = install_checkpoint_probe(monkeypatch, callback)
    response = owner.delete(body)
    assert "SYNTHETIC_PRIVATE_CHECKPOINT_DETAIL" not in response.text
    calls = [call for proxy in wrappers.values() for call in proxy.calls]
    observe("checkpoint-" + phase + "-" + outcome,
            {"status": response.status_code, "calls": calls, "error_code": response.json().get("error", {}).get("code")})
    assert len(calls) == target, "both preflight and final checkpoint must execute and fetch their result"
    assert all(call == {"busy_timeout": 0, "in_transaction": False} for call in calls)
    assert all(proxy.real.execute("PRAGMA busy_timeout").fetchone()[0] == 15000 for proxy in wrappers.values())
    if phase == "preflight":
        assert response.status_code == (503 if outcome == "exception" or outcome == "missing" else 409)
        assert response.json()["error"]["code"] == ("deletion_unavailable" if outcome in ("exception", "missing") else "deletion_busy")
        assert protected_state(owner.uid) == before
        assert owner.request("GET", "/api/auth/session").status_code == 200
        assert crypto.keyring.has_key(owner.uid)
        monkeypatch.setattr(db, "get_db", real_get_db)
        assert owner.delete(body).status_code == 200, "preflight failure must preserve MFA for retry"
    else:
        assert_pending(response)
    assert_committed(owner)
    assert protected_state(other.uid) == other_before
