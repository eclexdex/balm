"""Production auth/web/privacy witnesses. No external service or real identities."""
from __future__ import annotations

import logging
import sys
import threading
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest
from starlette.requests import Request

from balm.core import auth, cli, db, security, totp
from balm.core.config import Settings
from balm.core.lanes import Lane, Route
from balm.core.web import BadRequest, RequestContext
from balm.testing import make_harness


def test_qs1_server_never_implicitly_trusts_forwarding(harness, monkeypatch):
    captured = {}
    monkeypatch.setattr(Settings, "from_env", classmethod(lambda cls: harness.settings))
    monkeypatch.setattr(cli, "__name__", "balm.core.cli")
    import balm.core.web as web
    monkeypatch.setattr(web, "create_app", lambda settings: harness.app)
    monkeypatch.setitem(sys.modules, "uvicorn", SimpleNamespace(run=lambda app, **kw: captured.update(kw)))
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "*")  # uvicorn ambient env must not opt in
    assert cli.cmd_serve(SimpleNamespace(host=None, port=None)) == 0
    assert captured["proxy_headers"] is False
    assert captured["access_log"] is False


@pytest.mark.parametrize("trusted,peer,xff,expected", [
    ((), "127.0.0.1", "203.0.113.7", "127.0.0.1"),
    (("127.0.0.1",), "198.51.100.8", "203.0.113.7", "198.51.100.8"),
    (("127.0.0.1",), "127.0.0.1", "203.0.113.7", "203.0.113.7"),
    (("127.0.0.1",), "127.0.0.1", "198.51.100.1, 203.0.113.7", "203.0.113.7"),
    (("127.0.0.0/8", "192.0.2.0/24"), "127.0.0.1", "198.51.100.1, 192.0.2.4", "198.51.100.1"),
    (("::1",), "::1", "2001:db8::1", "2001:db8::1"),
    (("127.0.0.1",), "127.0.0.1", "garbage", "127.0.0.1"),
    (("127.0.0.1",), "127.0.0.1", "203.0.113.7, garbage", "127.0.0.1"),
])
def test_qs1_forwarded_chain_requires_explicit_trusted_peer(harness, trusted, peer, xff, expected):
    settings = replace(harness.settings, forwarded_allow_ips=trusted)
    scope = {"type": "http", "client": (peer, 1234),
             "headers": [(b"x-forwarded-for", xff.encode())]}
    assert security.client_ip(scope, settings) == expected


def test_qs1_spoofed_xff_cannot_rotate_throttle_identity(harness, monkeypatch):
    # Exercise the app at an actual ASGI socket-peer boundary without TCP.
    from starlette.testclient import TestClient
    monkeypatch.setattr(auth, "_dummy_verify", lambda password: None)
    with TestClient(harness.app, client=("127.0.0.1", 1234)) as client:
        for i in range(31):
            response = client.post("/api/auth/login", json={"email": f"synthetic-{i}@example.test", "password": "incorrect-value"},
                                   headers={"Origin": harness.settings.public_origin,
                                            "X-Forwarded-For": f"203.0.113.{i}"})
            assert response.status_code == (401 if i < 30 else 429)


@pytest.mark.parametrize("password", [
    "passwordpassword", "letmeinletmein12", "administrator1A", "abc123abc123",
    " " * 12, "\t" * 12, "short", "Vela!7Ridge$2" * 100,
], ids=["doubled", "doubled_suffix", "root_tail", "doubled_numeric", "spaces", "tabs", "short", "oversized"])
def test_qs3_existing_password_guards(password):
    with pytest.raises(BadRequest):
        auth.check_password_policy(password)


def test_qs3_password_bound_applies_before_login_argon2(harness, monkeypatch):
    calls = []
    monkeypatch.setattr(auth, "_dummy_verify", lambda password: calls.append(len(password)))
    response = harness.client.post("/api/auth/login", json={"email": "synthetic@example.test", "password": "x" * 1025},
                                   headers={"Origin": harness.settings.public_origin})
    assert response.status_code == 400
    assert calls == []


def test_qs4_reset_password_update_failure_does_not_burn_link(harness, monkeypatch):
    user = harness.login()
    token = auth._new_challenge(user.user["id"], "reset", 60)
    con = db.get_db()
    original = con.execute("SELECT password_hash FROM users WHERE id=?", (user.user["id"],)).fetchone()[0]
    con.execute("CREATE TRIGGER synthetic_reset_failure BEFORE UPDATE OF password_hash ON users BEGIN SELECT RAISE(ABORT,'synthetic failure'); END")
    # the reset needs the account's own code too; the failed attempt must not use it up
    secret = auth.get_totp_secret(auth.user_by_id(user.user["id"]))
    body = {"token": token, "password": "sturdy-signal-canyon-42", "code": totp.totp_at(secret, int(time.time()))}
    response = harness.client.post("/api/auth/reset/accept", json=body, headers={"Origin": harness.settings.public_origin})
    assert response.status_code == 500
    surviving = auth._peek_challenge(token, ("reset",))
    assert surviving is not None
    assert con.execute("SELECT password_hash FROM users WHERE id=?", (user.user["id"],)).fetchone()[0] == original
    con.execute("DROP TRIGGER synthetic_reset_failure")
    response = harness.client.post("/api/auth/reset/accept", json=body, headers={"Origin": harness.settings.public_origin})
    assert response.status_code == 200
    assert auth._peek_challenge(token, ("reset",)) is None


@pytest.mark.parametrize("path", ["/api", "/api/", "/api/nonexistent/synthetic"])
def test_qs7_api_404_always_json(harness, path):
    response = harness.client.get(path)
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == {"ok": False, "error": {"code": "not_found", "message": "not found"}}
    assert response.headers["cache-control"] == "no-store"


def test_production_errors_and_unknown_paths_never_log_content(caplog, capsys):
    marker = "SYNTHETIC clinical words 8844"
    def broken(rc):
        raise ValueError(rc.json()["text"])
    def bad_audit(rc):
        rc.audit("probe.bad", meta={rc.json()["text"]: 1})
    h = make_harness(lanes=[Lane(id="privacy", title="Privacy", card=None,
                                routes=[Route("POST", "fail", broken), Route("POST", "audit", bad_audit)])])
    try:
        user = h.login()
        with caplog.at_level(logging.INFO, logger="balm.req"):
            response = user.post("/api/privacy/fail", json={"text": marker})
            assert response.status_code == 500
            assert marker not in response.text
            response = user.post("/api/privacy/audit", json={"text": marker})
            assert response.status_code == 400
            assert marker not in response.text
            h.client.get("/api/SYNTHETIC_PRIVATE_PATH_8844?text=private")
        captured = capsys.readouterr()
        assert marker not in captured.out + captured.err + caplog.text
        assert "SYNTHETIC_PRIVATE_PATH_8844" not in caplog.text
        rows = db.get_db().execute("SELECT * FROM audit_log").fetchall()
        assert marker not in str([tuple(r) for r in rows])
    finally:
        h.close()


def test_totp_replay_claim_is_atomic(harness, monkeypatch):
    user = harness.login()
    uid = user.user["id"]
    secret = auth.get_totp_secret(auth.user_by_id(uid))
    fixed = 1_800_000_000
    code = totp.totp_at(secret, fixed)
    barrier = threading.Barrier(2)
    real = totp.verify
    def racing_verify(secret, code, **kw):
        result = real(secret, code, at=fixed, **kw)
        barrier.wait(timeout=5)
        return result
    monkeypatch.setattr(totp, "verify", racing_verify)
    results, errors = [], []
    def worker():
        try:
            results.append(auth._verify_user_totp(uid, secret, code))
        except Exception as exc:
            errors.append(type(exc).__name__)
    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert errors == []
    assert sorted(results) == [False, True]


def test_qs2_casefolded_recovery_remains_single_use(harness):
    user = harness.login()
    code = auth.issue_recovery_codes(user.user["id"])[0]
    assert len(code) == 17
    assert auth._try_recovery_code(user.user["id"], code.upper())
    assert not auth._try_recovery_code(user.user["id"], code.lower())


def test_enroll_confirm_records_used_totp_step(harness, monkeypatch):
    user = auth._create_user("synthetic-enroll@example.test", "member", "Synthetic", "correct-horse-battery-9")
    secret = auth.get_totp_secret(user)
    fixed = 1_800_000_000
    monkeypatch.setattr(totp.time, "time", lambda: fixed)
    code = totp.totp_at(secret, fixed)
    token = auth._new_challenge(user["id"], "enroll", 60)
    response = harness.client.post("/api/auth/enroll/confirm", json={"enroll_token": token, "code": code}, headers={"Origin": harness.settings.public_origin})
    assert response.status_code == 200
    enrolled = auth.user_by_id(user["id"])
    assert enrolled["totp_enrolled"] == 1
    assert enrolled["totp_step_used"] == fixed // 30
    replayed = auth._verify_user_totp(user["id"], secret, code)
    assert not replayed


def test_nonascii_csrf_is_clean_rejection(harness):
    user = harness.login()
    response = harness.client.put("/api/account/profile", json={"display_name": "Synthetic"},
        headers=[(b"cookie", f"__Host-balm_s={user.sid}".encode()),
                 (b"origin", harness.settings.public_origin.encode()), (b"x-balm-csrf", b"\xff")])
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "csrf"


@pytest.mark.parametrize("kind", ["missing_boundary", "bad_header", "huge_filename", "truncated", "big_field", "big_file"])
def test_qs6_multipart_matrix_is_clean_400_or_413(lane_harness, kind, caplog):
    user = lane_harness.login()
    ctype = "multipart/form-data; boundary=probe"
    if kind == "missing_boundary":
        ctype = "multipart/form-data"
        body = b"no boundary"
    elif kind == "bad_header":
        body = b"--probe\r\nInvalid Header: no\r\n\r\nsynthetic\r\n--probe--\r\n"
    else:
        filename = "x" * 5000 if kind == "huge_filename" else "synthetic.txt"
        header = f'--probe\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n\r\n'.encode()
        if kind == "big_field":
            header = b'--probe\r\nContent-Disposition: form-data; name="field"\r\n\r\n'
        data = b"x" * ((9 if kind == "big_file" else 2) * 1024 * 1024) if kind.startswith("big_") else b"synthetic"
        body = header + data + (b"" if kind == "truncated" else b"\r\n--probe--\r\n")
    response = lane_harness.client.post("/api/dummy/docs", content=body,
                                       headers=user._headers({"Content-Type": ctype}))
    assert response.status_code in (400, 413)
    assert response.json()["error"]["code"] in ("bad_request", "too_large")
    assert "Traceback" not in caplog.text


def test_qs6_truncated_batch_never_accepts_completed_prefix(lane_harness):
    user = lane_harness.login()
    part = b'--probe\r\nContent-Disposition: form-data; name="file"; filename="synthetic.txt"\r\n\r\nsynthetic'
    body = part + b"\r\n" + part  # first file complete; second lacks closing boundary
    response = lane_harness.client.post("/api/dummy/docs", content=body,
                                       headers=user._headers({"Content-Type": "multipart/form-data; boundary=probe"}))
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "bad_request"
    assert db.get_db().execute("SELECT count(*) FROM blobs WHERE user_id=?", (user.user["id"],)).fetchone()[0] == 0


def test_qs6_wire_budget_stops_stream_before_spooling_entire_body(harness):
    import asyncio
    from starlette.datastructures import Headers
    from balm.core.web import TooLarge, _parse_uploads
    consumed = []
    class SyntheticRequest:
        headers = Headers({"Content-Type": "multipart/form-data; boundary=probe"})
        async def stream(self):
            yield b'--probe\r\nContent-Disposition: form-data; name="file"; filename="synthetic.bin"\r\n\r\n'
            for i in range(12):
                consumed.append(i)
                yield b"x" * (256 * 1024)
            yield b"\r\n--probe--\r\n"
    with pytest.raises(TooLarge):
        asyncio.run(_parse_uploads(SyntheticRequest(), replace(harness.settings, upload_max_mb=1)))
    assert len(consumed) < 12


def test_qs6_file_budget_is_independent_of_wire_overhead(lane_harness):
    user = lane_harness.login()
    response = user.upload("/api/dummy/docs", files=[("file", ("synthetic.bin", b"x" * (8 * 1024 * 1024 + 1), "application/octet-stream"))])
    assert response.status_code == 413


def test_verify_password_never_hashes_oversized_input(monkeypatch):
    calls = []
    monkeypatch.setattr(auth, "_ph", SimpleNamespace(verify=lambda *args: calls.append(1) or True))
    assert not auth.verify_password("synthetic", "x" * 1025)
    assert calls == []


def test_job_claim_error_never_logs_exception_values(harness, monkeypatch, capsys):
    from balm.core import jobs
    stop = threading.Event()
    monkeypatch.setattr(jobs, "_STOP", stop)
    def broken():
        stop.set()
        raise RuntimeError("SYNTHETIC_PRIVATE_CLAIM_8844")
    monkeypatch.setattr(jobs, "_claim", broken)
    jobs._worker_loop()
    assert "SYNTHETIC_PRIVATE_CLAIM_8844" not in capsys.readouterr().err
