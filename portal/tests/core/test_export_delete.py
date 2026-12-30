"""Account export (ERRATA E1) + delete-account crypto-shred."""
from __future__ import annotations

import hashlib
import io
import json
import time
import zipfile

from util_lane import make_test_lane

PW = "correct-horse-battery-9"


def _wait_job_done(h, u, job_id, timeout=10.0):
    from balm.core import jobs as jobs_mod

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        j = jobs_mod.get(job_id, u.user["id"])
        if j.status == "done":
            return u.get(f"/api/account/export/{job_id}")
        if j.status == "failed":
            raise AssertionError(f"export job failed: {j.error}")
        time.sleep(0.1)
    raise AssertionError("export job timed out")


def _future_code(secret, steps=1):
    """A code for a nearby step (verify accepts ±1), avoiding same-step replay."""
    t = int(time.time())
    from balm.core import totp as totp_mod

    return totp_mod.totp_at(secret, (t // 30 + steps) * 30)


def _setup_user_with_data(h):
    from balm.core import totp as totp_mod

    admin = h.login("admin")
    r = admin.post("/api/admin/invites",
                   json={"email": "exporter@example.test", "role": "member"})
    token = r.json()["data"]["link"].rsplit("/", 1)[1]
    o = h.client.post("/api/auth/invite/accept",
                      json={"token": token, "password": PW,
                            "display_name": "Exporter"},
                      headers={"Origin": h.settings.public_origin})
    d = o.json()["data"]
    code = totp_mod.totp_at(d["secret"], (int(time.time()) // 30 - 1) * 30)
    r = h.client.post("/api/auth/enroll/confirm",
                      json={"enroll_token": d["enroll_token"], "code": code},
                      headers={"Origin": h.settings.public_origin})
    r = h.client.post("/api/auth/login",
                      json={"email": "exporter@example.test", "password": PW},
                      headers={"Origin": h.settings.public_origin})
    ch = r.json()["data"]["challenge"]
    code2 = totp_mod.totp_at(d["secret"], int(time.time()))
    r = h.client.post("/api/auth/totp", json={"challenge": ch, "code": code2},
                      headers={"Origin": h.settings.public_origin})
    assert r.status_code == 200
    # upload a blob through the lane
    u = h.login("member", email="exporter@example.test")
    r = u.upload("/api/dummy/docs",
                 files=[("f", ("panel.txt", b"synthetic export payload", "text/plain"))])
    assert r.status_code == 200, r.text
    return u, d["secret"]


def test_export_zip_contents_and_lane_hook(tmp_path):
    from balm.testing import make_harness

    h = make_harness(lanes=[make_test_lane()])
    try:
        u, secret = _setup_user_with_data(h)
        r = u.post("/api/account/export", json={})
        assert r.status_code == 202, r.text
        job_id = r.json()["data"]["job_id"]
        r = _wait_job_done(h, u, job_id)
        assert r is not None and r.status_code == 200
        zf = zipfile.ZipFile(io.BytesIO(r.content))
        names = set(zf.namelist())
        assert "manifest.json" in names
        assert "timeline.json" in names and "consents.json" in names
        assert "audit.json" in names
        assert any(n.startswith("blobs/") for n in names)
        assert "dummy/docs.json" in names  # ERRATA E1 lane export hook
        assert zf.read("dummy/docs.json") == b'{"docs": "synthetic"}'
        manifest = json.loads(zf.read("manifest.json"))
        for path, sha in manifest["files"].items():
            assert hashlib.sha256(zf.read(path)).hexdigest() == sha
        tl = json.loads(zf.read("timeline.json"))
        assert any("Uploaded panel.txt" == e["title"] for e in tl)
        # download ONCE: second attempt 404
        r = u.get(f"/api/account/export/{job_id}")
        assert r.status_code == 404
    finally:
        h.close()


def test_export_job_is_owner_scoped(tmp_path):
    from balm.testing import make_harness

    h = make_harness(lanes=[make_test_lane()])
    try:
        u, _ = _setup_user_with_data(h)
        other = h.login("member")
        r = u.post("/api/account/export", json={})
        job_id = r.json()["data"]["job_id"]
        r = other.get(f"/api/account/export/{job_id}")
        assert r.status_code == 404  # other user's job -> NotFound
    finally:
        h.close()


def test_delete_account_crypto_shreds(tmp_path):
    from balm.core import crypto
    from balm.core import db as db_mod
    from balm.testing import make_harness

    h = make_harness(lanes=[make_test_lane()])
    try:
        u, secret = _setup_user_with_data(h)
        uid = u.user["id"]
        from balm.core import totp as totp_mod

        r = u.post("/api/account/delete",
                   json={"password": PW, "code": _future_code(secret)})
        assert r.status_code == 200, r.text
        # session revoked
        r = u.get("/api/auth/session")
        assert r.status_code == 401
        # UDK shredded; a new key cannot be minted for this user
        assert not crypto.keyring.has_key(uid)
        import pytest

        with pytest.raises(crypto.KeyShredded):
            crypto.keyring.for_user(uid)
        # blobs gone
        con = db_mod.get_db()
        n = con.execute("SELECT COUNT(*) AS c FROM blobs WHERE user_id=?",
                        (uid,)).fetchone()["c"]
        assert n == 0
        # login with the old email fails (uniform 401)
        r = h.client.post("/api/auth/login",
                          json={"email": "exporter@example.test", "password": PW},
                          headers={"Origin": h.settings.public_origin})
        assert r.status_code == 401
        # audit records the deletion
        row = con.execute(
            "SELECT action, meta_json FROM audit_log WHERE action='account.delete'"
        ).fetchone()
        assert row is not None
    finally:
        h.close()


def test_delete_account_requires_password_and_totp(tmp_path):
    from balm.core import totp as totp_mod
    from balm.testing import make_harness

    h = make_harness(lanes=[make_test_lane()])
    try:
        u, secret = _setup_user_with_data(h)
        # A wrong password or code on a signed-in Account action is 403
        # reauth_failed (QA 2026-11-09): 401 means "sign in again" and sent
        # the browser to /login, throwing the form away.
        r = u.post("/api/account/delete",
                   json={"password": "wrong-password-99", "code": "000000"})
        assert r.status_code == 403
        assert r.json()["error"]["code"] == "reauth_failed"
        r = u.post("/api/account/delete",
                   json={"password": PW, "code": "000000"})
        if r.status_code == 200:  # 1-in-a-million the real code is 000000
            r = u.post("/api/account/delete",
                       json={"password": PW, "code": "999999"})
        assert r.status_code == 403
        assert r.json()["error"]["code"] == "reauth_failed"
        # user still alive
        assert u.get("/api/auth/session").status_code == 200
    finally:
        h.close()
