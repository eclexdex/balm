"""F6-SPEC-01: cached identities cannot authorize core writes after erasure.

Use real user creation, RequestContext, crypto and SQL; invalid states are
independent (disabled-only leaves the key; shredded-only leaves disabled=0).
"""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import sqlite3
import threading
from types import SimpleNamespace
import time

import pytest
from starlette.requests import Request

from balm.core import (account_export, audit, auth, consent, crypto, db, home, jobs, onboard_flow, onboard_tune,
                       sealed_stream, sessions, totp)
from balm.core.web import RequestContext, User

PW = "Synthetic-Guard-Only-42!"
NEW_PW = "Synthetic-Replacement-Only-73!"
WRITERS = (
    "profile", "consent", "defaults", "layout", "password", "reenroll",
    "recovery_issue", "recovery_use", "totp_verify", "challenge", "reset",
    "session_create", "session_rotate", "advance", "skip",
)
TABLES = ("consents", "consent_events", "home_layout", "sessions", "recovery_codes",
          "login_challenges", "export_downloads", "audit_log")


def snapshot(uid):
    con = db.get_db()
    result: dict = {"user": tuple(con.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone())}
    for table in TABLES:
        column = "subject_user_id" if table == "audit_log" else "user_id"
        result[table] = [tuple(row) for row in con.execute(f"SELECT * FROM {table} WHERE {column}=? ORDER BY rowid", (uid,))]
    return result


def deactivate(uid, state):
    con = db.get_db()
    if state == "disabled":
        with db.tx(con):
            con.execute("UPDATE users SET disabled=1 WHERE id=?", (uid,))
        assert crypto.keyring.has_key(uid)
        assert con.execute("SELECT 1 FROM user_shredded WHERE user_id=?", (uid,)).fetchone() is None
    else:
        crypto.keyring.shred(uid)
        assert auth.user_by_id(uid)["disabled"] == 0
        assert not crypto.keyring.has_key(uid)


@pytest.fixture
def subject(core):
    row = auth._create_user("guard@synthetic.invalid", "member", "Synthetic guard", PW)
    uid = row["id"]
    factor = auth.get_totp_secret(row)
    con = db.get_db()
    con.execute("UPDATE users SET totp_enrolled=1 WHERE id=?", (uid,))
    token = sessions.create(uid, idle_s=1800, abs_s=43200)
    app = SimpleNamespace(state=SimpleNamespace(lanes=[]))
    home.set_offered(app, ["imaging", "labs"])
    request = Request({"type": "http", "method": "PUT", "path": "/synthetic", "headers": [],
                       "query_string": b"", "balm": {"client_ip": ""}})
    rc = RequestContext(request, settings=core["settings"], app=app,
                        user=User(uid, row["email"], row["display_name"], row["role"]))
    cached = rc.ukey
    return SimpleNamespace(uid=uid, factor=factor, rc=rc, cached=cached, token=token, app=app)


def body(s, value):
    s.rc._body = json.dumps(value).encode()
    return s.rc


def prepare(writer, s):
    uid = s.uid
    if writer == "profile":
        return lambda: auth.h_account_profile_update(body(s, {"display_name": "SYNTHETIC_LATE_NAME"}))
    if writer == "consent":
        return lambda: consent.set_consent(uid, "ai_processing", True, actor_id=uid)
    if writer == "defaults":
        db.get_db().execute("DELETE FROM consents WHERE user_id=?", (uid,))
        return lambda: consent.set_defaults_for_user(uid)
    if writer == "layout":
        return lambda: home.h_layout_put(body(s, {"kinds": ["labs", "imaging"]}))
    if writer == "password":
        return lambda: auth.h_account_password_change(body(s, {"current_password": PW, "new_password": NEW_PW}))
    if writer == "reenroll":
        return lambda: auth.h_account_totp_reenroll(body(s, {"password": PW, "code": totp.totp_at(s.factor, int(time.time()))}))
    if writer == "recovery_issue":
        return lambda: auth.issue_recovery_codes(uid)
    if writer == "recovery_use":
        code = auth.issue_recovery_codes(uid)[0]
        return lambda: auth._try_recovery_code(uid, code.upper())
    if writer == "totp_verify":
        return lambda: auth._verify_user_totp(uid, s.factor, totp.totp_at(s.factor, int(time.time())))
    if writer == "challenge":
        return lambda: auth._new_challenge(uid, "enroll", auth.ENROLL_TTL_S)
    if writer == "reset":
        token = auth._new_challenge(uid, "reset", auth.RESET_TTL_S)
        # an administrator's link needs the account's own code as well
        return lambda: auth.h_reset_accept(body(s, {"token": token, "password": NEW_PW,
                                                    "code": totp.totp_at(s.factor, int(time.time()))}))
    if writer == "session_create":
        return lambda: sessions.create(uid, idle_s=1800, abs_s=43200)
    if writer == "session_rotate":
        return lambda: sessions.rotate(s.token["id"])
    if writer == "advance":
        return lambda: onboard_flow.advance(uid, "consult")
    if writer == "skip":
        return lambda: onboard_flow.skip(uid)
    raise AssertionError("unrecognized test writer")


@pytest.mark.parametrize("writer", WRITERS)
def test_live_core_writer_control(subject, writer):
    write = prepare(writer, subject)
    before = snapshot(subject.uid)
    write()
    assert snapshot(subject.uid) != before
    assert audit.verify_chain().ok


@pytest.mark.parametrize("writer", WRITERS)
@pytest.mark.parametrize("state", ["disabled", "shredded"])
def test_inactive_core_writer_refuses_without_mutation(subject, writer, state):
    write = prepare(writer, subject)
    deactivate(subject.uid, state)
    before = snapshot(subject.uid)
    assert subject.rc.ukey is subject.cached
    with pytest.raises(crypto.KeyShredded):
        write()
    assert snapshot(subject.uid) == before
    assert audit.verify_chain().ok


@pytest.mark.parametrize("state", ["disabled", "shredded"])
@pytest.mark.parametrize("writer", ["profile", "consent", "defaults", "layout", "password", "reset", "challenge", "recovery_issue", "recovery_use", "totp_verify", "session_create", "session_rotate", "advance", "skip"])
def test_guard_is_after_write_transaction_entry(subject, monkeypatch, writer, state):
    """Invalidate at the real write boundary, after any pre-transaction check."""
    write = prepare(writer, subject)
    original = db.tx
    entered = []
    after_invalidation = []

    @contextmanager
    def interleaved(con=None):
        if not entered:
            entered.append(True)
            deactivate(subject.uid, state)
            after_invalidation.append(snapshot(subject.uid))
        with original(con) as actual:
            yield actual

    monkeypatch.setattr(db, "tx", interleaved)
    # deactivate() itself joins db.tx: mark entered before invoking it above.
    with pytest.raises(crypto.KeyShredded):
        write()
    assert entered == [True]
    assert subject.rc.ukey is subject.cached
    assert snapshot(subject.uid) == after_invalidation[0]


@pytest.mark.parametrize("state", ["disabled", "shredded"])
def test_reenroll_rechecks_after_successful_factor(subject, monkeypatch, state):
    original = auth._verify_user_totp
    captured = []

    def verified_then_disabled(*args, **kwargs):
        result = original(*args, **kwargs)
        assert result is True
        deactivate(subject.uid, state)
        captured.append(snapshot(subject.uid))
        return result

    monkeypatch.setattr(auth, "_verify_user_totp", verified_then_disabled)
    with pytest.raises(crypto.KeyShredded):
        prepare("reenroll", subject)()
    assert len(captured) == 1
    assert snapshot(subject.uid) == captured[0]


@pytest.mark.parametrize("state", ["live", "disabled", "shredded"])
def test_session_touch_is_guarded_and_returns_none_for_inactive(subject, state):
    con = db.get_db()
    old = (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat(timespec="seconds")
    con.execute("UPDATE sessions SET last_seen=? WHERE user_id=?", (old, subject.uid))
    if state != "live":
        deactivate(subject.uid, state)
    before = snapshot(subject.uid)
    result = sessions.get_valid(subject.token["id"], idle_s=1800, abs_s=43200)
    if state == "live":
        assert result is not None and result["last_seen"] != old
    else:
        assert result is None
        assert snapshot(subject.uid) == before


@pytest.mark.parametrize("state", ["disabled", "shredded"])
def test_reenroll_guard_is_inside_its_write_transaction(subject, monkeypatch, state):
    original_verify, original_tx = auth._verify_user_totp, db.tx
    captured = []

    @contextmanager
    def interleaved(con=None):
        if not captured:
            # Restore before invalidate() takes its own real transaction.
            monkeypatch.setattr(db, "tx", original_tx)
            deactivate(subject.uid, state)
            captured.append(snapshot(subject.uid))
        with original_tx(con) as actual:
            yield actual

    def verified(*args, **kwargs):
        result = original_verify(*args, **kwargs)
        assert result is True
        monkeypatch.setattr(db, "tx", interleaved)
        return result

    monkeypatch.setattr(auth, "_verify_user_totp", verified)
    with pytest.raises(crypto.KeyShredded):
        prepare("reenroll", subject)()
    assert len(captured) == 1
    assert snapshot(subject.uid) == captured[0]


@pytest.mark.parametrize("change", ["disabled", "shredded", "revoked"])
def test_session_touch_revalidates_at_transaction_entry(subject, monkeypatch, change):
    original = db.tx
    entered = []
    captured = []

    @contextmanager
    def interleaved(con=None):
        if not entered:
            entered.append(True)
            if change == "revoked":
                sessions.revoke(subject.token["id"])
            else:
                deactivate(subject.uid, change)
            captured.append(snapshot(subject.uid))
        with original(con) as actual:
            yield actual

    monkeypatch.setattr(db, "tx", interleaved)
    assert sessions.get_valid(subject.token["id"], idle_s=1800, abs_s=43200) is None
    assert entered == [True]
    assert snapshot(subject.uid) == captured[0]


def test_rotation_holds_one_write_transaction_through_replacement(subject, monkeypatch):
    """A real independent connection cannot disable between rotation phases."""
    original = sessions.create
    results, failures = [], []
    workers = []

    def disable_on_independent_connection():
        con = db.get_db()
        con.execute("PRAGMA busy_timeout=0")
        try:
            with db.tx(con):
                con.execute("UPDATE users SET disabled=1 WHERE id=?", (subject.uid,))
            results.append("disabled")
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc):
                failures.append(exc)
            results.append("locked")

    def created_then_disable(*args, **kwargs):
        result = original(*args, **kwargs)
        worker = threading.Thread(target=disable_on_independent_connection, name="PROD9-GUARD-owned-rotation")
        workers.append(worker)
        worker.start()
        worker.join(5)
        assert not worker.is_alive()
        return result

    monkeypatch.setattr(sessions, "create", created_then_disable)
    try:
        replacement = sessions.rotate(subject.token["id"])
        assert results == ["locked"] and not failures
        assert auth.user_by_id(subject.uid)["disabled"] == 0
        assert sessions.get_valid(subject.token["id"], idle_s=1800, abs_s=43200) is None
        row = sessions.get_valid(replacement["id"], idle_s=1800, abs_s=43200)
        assert row is not None and row["expires_abs"] == subject.token["expires_abs"]
    finally:
        for worker in workers:
            worker.join(5)
            assert not worker.is_alive()


@pytest.mark.parametrize("state", ["disabled", "shredded"])
def test_cleanup_and_idempotent_noop_paths_remain_available(subject, state):
    onboard_flow.skip(subject.uid)
    deactivate(subject.uid, state)
    sessions.revoke(subject.token["id"])
    sessions.revoke_for_user(subject.uid)
    assert sessions.count_active(subject.uid) == 0
    assert onboard_flow.skip(subject.uid)["changed"] is False
    assert onboard_flow.advance(subject.uid, "done")["changed"] is False
    onboard_tune.ensure_schema()
    assert onboard_tune.on_user_delete(subject.uid) == 0
    assert auth._consume_challenge("missing", ("reset",)) is None


def finished_export(subject):
    """An export job that is built and waiting for its one download (only a
    finished export can be downloaded): its archive is a sealed file on disk
    (balm.core.account_export), its result a few counts."""
    uid = subject.uid
    job_id = jobs.submit("account.export", uid, {})
    key = crypto.keyring.for_user(uid)
    path = account_export.archive_path(subject.rc.settings.data_dir, uid, job_id)
    path.parent.mkdir(parents=True)
    with open(path, "wb") as out:
        writer = sealed_stream.SealedWriter(out, key, account_export._label(uid, job_id))
        writer.write(b"SYNTHETIC-EXPORT-ARCHIVE")
        writer.close()
    sealed = key.seal_json({"t": "json", "d": {"archive": {"v": 1, "bytes": writer.plain_bytes}}},
                           f"job:{job_id}:result")
    with db.tx() as con:
        con.execute("UPDATE jobs SET status='done', result_enc=? WHERE id=?", (sealed, job_id))
    return job_id, path


@pytest.mark.parametrize("state", ["live", "disabled", "shredded"])
def test_cached_export_result_cannot_recreate_download_marker(subject, monkeypatch, state):
    monkeypatch.setitem(jobs._HANDLERS, "account.export", auth.export_job_handler)
    job_id, archive = finished_export(subject)
    cached = jobs.get(job_id, subject.uid)
    original = jobs.get
    captured = []

    def cached_then_invalidated(*args):
        assert original(*args).id == cached.id
        if state != "live":
            deactivate(subject.uid, state)
        captured.append(snapshot(subject.uid))
        return cached

    monkeypatch.setattr(jobs, "get", cached_then_invalidated)
    subject.rc.request.scope["path_params"] = {"job_id": job_id}
    if state == "live":
        response = auth.h_account_export_download(subject.rc)
        assert response.status_code == 200
        assert len(snapshot(subject.uid)["export_downloads"]) == 1
        # off the disk with its one download, and still sent whole
        assert not archive.exists()
        async def sent():
            return b"".join([piece async for piece in response.body_iterator])

        assert asyncio.run(sent()) == b"SYNTHETIC-EXPORT-ARCHIVE"
    else:
        with pytest.raises(crypto.KeyShredded):
            auth.h_account_export_download(subject.rc)
        assert snapshot(subject.uid) == captured[0]
        assert archive.exists(), "a refused download uses nothing up"


@pytest.mark.parametrize("state", ["disabled", "shredded"])
def test_export_download_guard_is_inside_its_write_transaction(subject, monkeypatch, state):
    monkeypatch.setitem(jobs._HANDLERS, "account.export", auth.export_job_handler)
    job_id, archive = finished_export(subject)
    original_get, original_tx = jobs.get, db.tx
    captured = []

    @contextmanager
    def interleaved(con=None):
        if not captured:
            monkeypatch.setattr(db, "tx", original_tx)
            deactivate(subject.uid, state)
            captured.append(snapshot(subject.uid))
        with original_tx(con) as actual:
            yield actual

    def loaded_then_interleave(*args):
        result = original_get(*args)
        monkeypatch.setattr(db, "tx", interleaved)
        return result

    monkeypatch.setattr(jobs, "get", loaded_then_interleave)
    subject.rc.request.scope["path_params"] = {"job_id": job_id}
    with pytest.raises(crypto.KeyShredded):
        auth.h_account_export_download(subject.rc)
    assert len(captured) == 1
    assert snapshot(subject.uid) == captured[0]
    assert archive.exists(), "a refused download uses nothing up"
