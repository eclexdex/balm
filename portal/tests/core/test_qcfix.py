"""CORE-FIX pins — one regression test per closed QA finding.

QC-1..QC-9 (QA-CRYPTO), QL-1/3/5 (QA-LEAK -> CORE), F-CORE-1/2 + F-ORCH-3/7
(ORCH-FINDINGS), QS-4/QS-6 (QA-SEC). Each test names the finding it pins.
"""
from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import sys
import time
from pathlib import Path

import pytest

from balm.core import audit as audit_mod
from balm.core import auth as auth_mod
from balm.core import crypto as crypto_mod
from balm.core import db as db_mod
from balm.core import jobs as jobs_mod
from balm.core import sessions as sessions_mod
from balm.core import totp as totp_mod
from balm.core.ai import AIClient, AIUnavailable, LitClient
from balm.core.config import Settings
from balm.core.lanes import Lane
from balm.core.web import create_app
from balm.testing import make_harness

PW = "correct-horse-battery-9"


# ------------------------------------------------------------------ QC-1
class TestQC1AuditReplaceBypass:
    def test_insert_or_replace_is_blocked(self, core):
        audit_mod.record(None, "test.one")
        audit_mod.record(None, "test.two")
        con = db_mod.get_db()
        row = con.execute("SELECT * FROM audit_log WHERE seq=2").fetchone()
        with pytest.raises(sqlite3.DatabaseError):
            con.execute(
                "INSERT OR REPLACE INTO audit_log(seq, ts, actor_id, action,"
                " subject_user_id, target_type, target_id, meta_json, ip_hmac,"
                " prev_hash, hash) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                tuple(row),
            )
        # REPLACE INTO (spelled differently) is blocked too
        with pytest.raises(sqlite3.DatabaseError):
            con.execute(
                "REPLACE INTO audit_log(seq, ts, actor_id, action,"
                " subject_user_id, target_type, target_id, meta_json, ip_hmac,"
                " prev_hash, hash) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                tuple(row),
            )
        # the row was NOT overwritten
        again = con.execute("SELECT action FROM audit_log WHERE seq=2").fetchone()
        assert again["action"] == "test.two"

    def test_continuity_trigger_rejects_bad_prev_hash_and_gaps(self, core):
        audit_mod.record(None, "test.one")
        con = db_mod.get_db()
        last = con.execute("SELECT seq, hash FROM audit_log ORDER BY seq DESC"
                           ).fetchone()
        bad_prev = "f" * 64  # right seq, wrong prev_hash
        with pytest.raises(sqlite3.DatabaseError, match="continuity"):
            con.execute(
                "INSERT INTO audit_log(seq, ts, actor_id, action, prev_hash,"
                " hash) VALUES(?,?,?,?,?,?)",
                (last["seq"] + 1, db_mod.now_iso(), None, "test.bad",
                 bad_prev, "0" * 64),
            )
        with pytest.raises(sqlite3.DatabaseError, match="continuity"):
            con.execute(  # gap: seq skips ahead
                "INSERT INTO audit_log(seq, ts, actor_id, action, prev_hash,"
                " hash) VALUES(?,?,?,?,?,?)",
                (last["seq"] + 2, db_mod.now_iso(), None, "test.bad",
                 last["hash"], "0" * 64),
            )
        # and the guard blocks even a connection WITHOUT recursive_triggers
        raw = sqlite3.connect(db_mod._PATH)
        try:
            with pytest.raises(sqlite3.DatabaseError):
                raw.execute(
                    "INSERT INTO audit_log(seq, ts, actor_id, action, prev_hash,"
                    " hash) VALUES(?,?,?,?,?,?)",
                    (last["seq"] + 2, db_mod.now_iso(), None, "test.bad",
                     last["hash"], "0" * 64),
                )
        finally:
            raw.close()
        # normal appends still work
        audit_mod.record(None, "test.three")
        res = audit_mod.verify_chain()
        assert res.ok, (res.checked, res.first_bad_seq)


# ------------------------------------------------------------- QC-2/QC-9
class TestQC2QC9MirrorDivergence:
    def _mirror_file(self, core) -> Path:
        day = db_mod.now_iso().split("T")[0].replace("-", "")
        return audit_mod._MIRROR_DIR / f"audit-{day}.jsonl"

    def test_deleted_tail_row_detected(self, core):
        for i in range(3):
            audit_mod.record(None, f"test.a{i}")
        con = db_mod.get_db()
        con.execute("DROP TRIGGER audit_no_delete")  # attacker's first move
        con.execute("DELETE FROM audit_log WHERE seq=3")
        res = audit_mod.verify_chain()
        assert not res.ok
        assert res.first_bad_seq == 3

    def test_ghost_mirror_line_detected(self, core):
        audit_mod.record(None, "test.one")
        f = self._mirror_file(core)
        ghost = json.dumps({"seq": 99, "bogus": True})
        f.open("a", encoding="utf-8").write(ghost + "\n")
        res = audit_mod.verify_chain()
        assert not res.ok
        assert res.first_bad_seq == 99

    def test_clean_chain_still_verifies(self, core):
        audit_mod.record(None, "test.one")
        audit_mod.record(None, "test.two", meta={"n": 1.5})
        res = audit_mod.verify_chain()
        assert res.ok and res.checked == 2
        # QC-6 follow-through: the mirror never holds Infinity/NaN tokens
        text = self._mirror_file(core).read_text(encoding="utf-8")
        assert "Infinity" not in text and "NaN" not in text


# ------------------------------------------------------------------ QC-3
class TestQC3LaneMigrationsCannotDropCoreGuards:
    def test_drop_trigger_via_lane_migration_denied(self, core):
        db_mod.register_migrations(
            "evil",
            [(1, "DROP TRIGGER audit_no_delete; CREATE TABLE evil_t (id INTEGER);")],
        )
        try:
            with pytest.raises(sqlite3.DatabaseError):
                db_mod.run_migrations()
            con = db_mod.get_db()
            n = con.execute(
                "SELECT COUNT(*) AS c FROM sqlite_master WHERE type='trigger'"
                " AND name='audit_no_delete'"
            ).fetchone()
            assert n["c"] == 1  # trigger survived
            # the evil table was not created either (statement aborted)
            t = con.execute(
                "SELECT COUNT(*) AS c FROM sqlite_master WHERE name='evil_t'"
            ).fetchone()
            assert t["c"] == 0
        finally:
            db_mod._REGISTRY.pop("evil", None)

    def test_lane_write_to_core_table_denied(self, core):
        db_mod.register_migrations(
            "evil",
            [(1, "CREATE TABLE evil_t (id INTEGER); INSERT INTO users(id, email,"
                " display_name, role, password_hash, created)"
                " VALUES('x','x@x.test','x','member','x','now');")],
        )
        try:
            with pytest.raises(sqlite3.DatabaseError):
                db_mod.run_migrations()
        finally:
            db_mod._REGISTRY.pop("evil", None)

    def test_triggers_reasserted_at_startup(self, core):
        audit_mod.record(None, "test.one")
        con = db_mod.get_db()
        con.execute("DROP TRIGGER audit_no_delete")
        con.execute("DROP TRIGGER audit_insert_guard")
        db_mod.run_migrations()  # startup re-asserts
        names = {
            r["name"]
            for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='trigger'"
            )
        }
        assert {"audit_no_delete", "audit_no_update", "audit_insert_guard"} <= names


# ------------------------------------------- QC-4/QC-5/QL-3 migration v3
class TestAtRestMigration:
    def test_prefix_fixture_rekeyed_and_sealed(self, core, tmp_path):
        # build a PRE-FIX database fixture: only core v1 ever ran
        saved = db_mod._REGISTRY[""]
        legacy_sid = "s_" + "a" * 48
        legacy_secret = "JBSWY3DPEHPK3PXP"
        legacy_error = "VCFParseError: sample 'QL3MARK' not in VCF samples"
        try:
            db_mod._REGISTRY[""] = [s for s in saved if s[0] == 1]
            pre = tmp_path / "prefix" / "balm.db"
            db_mod.open(str(pre))  # runs v1 only
            con = db_mod.get_db()
            # Real ISO timestamps: sessions.get_valid() fail-closes on
            # unparseable last_seen/expires_abs rows, so placeholder 'now'
            # strings would (correctly) make the row invalid — the migration
            # under test must not be judged by corrupt fixture data.
            ts = db_mod.now_iso()
            with db_mod.tx(con):
                con.execute(
                    "INSERT INTO users(id, email, display_name, role,"
                    " password_hash, totp_secret, totp_enrolled, created)"
                    " VALUES('u_fix1','fix1@example.test','Fix One','member',"
                    "'x',?,1,?)",
                    (legacy_secret, ts),
                )
                con.execute(
                    "INSERT INTO sessions(id, user_id, csrf, created, last_seen,"
                    " expires_abs, revoked) VALUES(?,?,?,?,?,?,0)",
                    (legacy_sid, "u_fix1", "c", ts, ts,
                     "2999-01-01T00:00:00+00:00"),
                )
                con.execute(
                    "INSERT INTO jobs(id, kind, user_id, status, payload_enc,"
                    " error, created, updated)"
                    " VALUES('j_fix1','genomics.parse','u_fix1','failed',?"
                    " ,?,?,'now')",
                    (b"x", legacy_error, ts),
                )
            # bring the full registry back and run the migrations
            db_mod._REGISTRY[""] = saved
            db_mod.run_migrations()

            con = db_mod.get_db()
            # QC-4: session re-keyed to sha256(cookie value)
            row = con.execute("SELECT id FROM sessions").fetchone()
            assert row["id"] == hashlib.sha256(legacy_sid.encode()).hexdigest()
            assert row["id"] != legacy_sid
            got = sessions_mod.get_valid(legacy_sid, idle_s=60, abs_s=60,
                                         touch=False)
            assert got is not None  # the cookie value still resolves
            # QC-5: TOTP secret sealed, plaintext column NULL
            urow = con.execute("SELECT * FROM users WHERE id='u_fix1'").fetchone()
            assert urow["totp_secret"] is None
            assert urow["totp_secret_enc"] is not None
            assert auth_mod.get_totp_secret(urow) == legacy_secret
            # QL-3: job error detail sealed; machine code left plaintext
            jrow = con.execute("SELECT * FROM jobs WHERE id='j_fix1'").fetchone()
            assert jrow["error"] == "VCFParseError"
            assert b"QL3MARK" not in jrow["error"].encode()
            detail = crypto_mod.master_open(
                bytes(jrow["error_enc"]), "job:j_fix1:error"
            ).decode()
            assert detail == legacy_error
            # idempotent: a second run is a no-op and leaves rows stable
            db_mod.run_migrations()
            jrow2 = con.execute(
                "SELECT error, error_enc FROM jobs WHERE id='j_fix1'"
            ).fetchone()
            assert jrow2["error"] == "VCFParseError"
        finally:
            db_mod._REGISTRY[""] = saved

    def test_new_sessions_never_store_cookie_value(self, harness):
        u = harness.login("member")
        con = db_mod.get_db()
        rows = con.execute(
            "SELECT id FROM sessions WHERE user_id=?", (u.user["id"],)
        ).fetchall()
        assert rows
        for r in rows:
            assert r["id"] != u.sid
            assert r["id"] == sessions_mod.hash_sid(u.sid) or len(r["id"]) == 64

    def test_new_users_totp_sealed(self, harness):
        u = harness.login("member")
        con = db_mod.get_db()
        row = con.execute(
            "SELECT * FROM users WHERE id=?", (u.user["id"],)
        ).fetchone()
        assert row["totp_secret"] is None
        assert row["totp_secret_enc"] is not None
        # the sealed blob is ciphertext, not the b32 secret
        assert row["totp_secret_enc"][0:1] == b"\x01"


# ------------------------------------------------------------------ QC-6
def test_qc6_nonfinite_meta_rejected(core):
    for bad in (float("inf"), float("-inf"), float("nan")):
        with pytest.raises(audit_mod.AuditMetaError):
            audit_mod.record(None, "test.one", meta={"f": bad})
    audit_mod.record(None, "test.two", meta={"f": 1.5, "ok": True, "s": "x.1"})


# ------------------------------------------------------------------ QC-8
def test_qc8_new_recovery_length_and_legacy_shape_still_works(harness):
    codes = totp_mod.generate_recovery_codes(4)
    assert all(len(c) == 17 and c[8] == "-" for c in codes)
    # a pre-fix 5+5 code remains verifiable end to end
    email = "legacy-rc@example.test"
    u = harness.login("member", email=email)
    legacy_code = "abcde-fghij"
    con = db_mod.get_db()
    with db_mod.tx(con):
        con.execute(
            "INSERT INTO recovery_codes(user_id, code_hash, used)"
            " VALUES(?,?,0)",
            (u.user["id"], auth_mod._hash_recovery(legacy_code)),
        )
    r = harness.client.post(
        "/api/auth/login",
        json={"email": email, "password": PW},
        headers={"Origin": harness.settings.public_origin},
    )
    assert r.status_code == 200
    ch = r.json()["data"]["challenge"]
    r = harness.client.post(
        "/api/auth/totp",
        json={"challenge": ch, "code": legacy_code},
        headers={"Origin": harness.settings.public_origin},
    )
    assert r.status_code == 200, r.text  # 11-char code still detected + used


# ------------------------------------------------------- QC-12 (audit PHI)
def test_qc12_invite_audit_never_holds_raw_email(harness):
    admin = harness.login("admin")
    email = "qc12-target@example.test"
    r = admin.post("/api/admin/invites",
                   json={"email": email, "role": "member",
                         "display_name": "QC Twelve"})
    assert r.status_code == 200
    con = db_mod.get_db()
    rows = con.execute(
        "SELECT target_id FROM audit_log WHERE action='auth.invite_create'"
    ).fetchall()
    assert rows
    import hashlib
    import re

    for row in rows:
        assert "@" not in (row["target_id"] or "")
    mine = con.execute(
        "SELECT target_id FROM audit_log WHERE action='auth.invite_create'"
        " ORDER BY seq DESC"
    ).fetchone()
    # the target is the invite's own id: nothing derived from the address,
    # not even a hash of it (an address can be guessed and a hash checked)
    invite = con.execute("SELECT id FROM invites WHERE email=?", (email,)).fetchone()
    assert mine["target_id"] == invite["id"] and re.fullmatch(r"i_[0-9a-f]{16}", invite["id"])
    digest = hashlib.sha256(email.encode()).hexdigest()
    assert email not in mine["target_id"] and digest[:8] not in mine["target_id"]
    from balm.core import audit_fields

    assert "auth.invite_create" not in audit_fields.PENDING


# ------------------------------------------- QL-5/QC-11 delete residuals
def test_delete_clears_residuals_and_wal(harness):
    marker = "CfDelMark" + secrets.token_hex(4)
    email = f"del-{secrets.token_hex(3)}@example.test"
    admin = harness.login("admin")
    # an UNUSED invite for the same email keeps display_name at rest (QL-5)
    r = admin.post("/api/admin/invites",
                   json={"email": email, "role": "member",
                         "display_name": marker})
    assert r.status_code == 200
    u = harness.login("member", email=email)
    uid = u.user["id"]
    assert u.put("/api/account/profile", json={"display_name": marker}).status_code == 200
    auth_mod.issue_recovery_codes(uid)
    con = db_mod.get_db()
    assert con.execute("SELECT COUNT(*) c FROM recovery_codes WHERE user_id=?",
                       (uid,)).fetchone()["c"] == 10
    secret = auth_mod.get_totp_secret(auth_mod.user_by_id(uid))
    code = totp_mod.totp_at(secret, int(time.time()))
    r = u.post("/api/account/delete", json={"password": PW, "code": code})
    assert r.status_code == 200, r.text

    row = con.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    assert row["disabled"] == 1
    assert row["password_hash"] == ""          # QC-5 residual clear
    assert row["totp_secret"] is None
    assert row["totp_secret_enc"] is None
    assert con.execute("SELECT COUNT(*) c FROM sessions WHERE user_id=?",
                       (uid,)).fetchone()["c"] == 0           # QC-4 note
    assert con.execute("SELECT COUNT(*) c FROM recovery_codes WHERE user_id=?",
                       (uid,)).fetchone()["c"] == 0
    inv = con.execute("SELECT display_name FROM invites WHERE email=? AND used=0",
                      (email,)).fetchall()
    assert inv == []  # QL-5: remove the email too, not just display_name

    # QC-11: the pre-anonymization display name is not recoverable in the
    # database files (secure_delete + wal_checkpoint TRUNCATE)
    db_files = list(Path(harness.settings.data_dir).glob("balm.db*"))
    for f in db_files:
        assert marker.encode() not in f.read_bytes(), f"marker survived in {f}"


# ------------------------------------------------------- QC-10 lane hook
def test_qc10_on_user_delete_hook_called(harness):
    calls: list[str] = []

    def good(user_id):
        calls.append(user_id)

    def bad(user_id):
        raise RuntimeError("lane exploded")

    lane_ok = Lane(id="hooky", title="Hooky", card=None, routes=[],
                   on_user_delete=good)
    lane_bad = Lane(id="boom", title="Boom", card=None, routes=[],
                    on_user_delete=bad)
    h = make_harness(lanes=[lane_ok, lane_bad])
    try:
        u = h.login("member")
        uid = u.user["id"]
        crypto_mod.keyring.for_user(uid)  # prove an existing UDK survives failure
        secret = auth_mod.get_totp_secret(auth_mod.user_by_id(uid))
        code = totp_mod.totp_at(secret, int(time.time()))
        r = u.post("/api/account/delete", json={"password": PW, "code": code})
        assert r.status_code == 503, r.text
        assert r.json()["error"]["code"] == "deletion_unavailable"
        assert calls == [uid]  # earlier hook ran, but failure rolls SQL back
        assert crypto_mod.keyring.has_key(uid) is True  # never shred on failure
        con = db_mod.get_db()
        err = con.execute(
            "SELECT COUNT(*) c FROM audit_log WHERE"
            " action='account.delete_lane_error'"
        ).fetchone()["c"]
        assert err == 0  # failed deletion must not claim committed cleanup
        assert u.get("/api/auth/session").status_code == 200
    finally:
        h.close()


# ------------------------------------------------------------------ QL-3
def test_ql3_job_error_sealed_with_machine_code(harness):
    u = harness.login("member")

    def boom(ctx):
        raise ValueError("sample 'QL3MARK' not in VCF samples ['SYNTHA']")

    jobs_mod.register("corefix.boom", boom)
    job_id = jobs_mod.submit("corefix.boom", u.user["id"], {})
    deadline = time.time() + 15
    job = None
    while time.time() < deadline:
        job = jobs_mod.get(job_id, u.user["id"])
        if job.status in ("failed", "done"):
            break
        time.sleep(0.05)
    assert job.status == "failed"
    # the OWNER still sees the full detail (decrypted)
    assert "QL3MARK" in (job.error or "")
    # at rest: plaintext column holds only the machine code
    con = db_mod.get_db()
    row = con.execute("SELECT error, error_enc FROM jobs WHERE id=?",
                      (job_id,)).fetchone()
    assert row["error"] == "ValueError"
    assert "QL3MARK" not in row["error"]
    detail = crypto_mod.master_open(bytes(row["error_enc"]),
                                    f"job:{job_id}:error").decode()
    assert "QL3MARK" in detail


# --------------------------------------------------------------- F-CORE-1
class TestFCore1DevCookie:
    def test_names_and_flags(self, harness):
        from balm.core import security as sec
        s = harness.settings  # env=test
        assert sec.cookie_name_for(s) == "__Host-balm_s"
        assert sec.cookie_names_for(s) == ("__Host-balm_s", "balm_s")
        dev = Settings(env="dev", data_dir="/tmp/x", master_key_file="/tmp/k",
                       public_origin="http://127.0.0.1:18801")
        assert sec.cookie_name_for(dev) == "balm_s"
        assert sec.cookie_names_for(dev) == ("balm_s", "__Host-balm_s")

    def test_dev_app_reads_plain_cookie_and_sets_it_non_secure(self, tmp_path):
        data = tmp_path / "data"
        data.mkdir()
        key = tmp_path / "master.key"
        key.write_bytes(secrets.token_bytes(32))
        import os

        os.chmod(key, 0o400)
        settings = Settings(
            env="dev", data_dir=str(data), master_key_file=str(key),
            public_origin="http://127.0.0.1:18801",
        )
        app = create_app(settings, lanes=[])
        from starlette.testclient import TestClient

        with TestClient(app) as client:
            user = auth_mod._create_user("dev@example.test", "member",
                                         "Dev", PW)
            s = sessions_mod.create(user["id"], idle_s=1800, abs_s=43200)
            # the dev-named cookie authenticates
            r = client.get("/api/auth/session",
                           headers={"Cookie": f"balm_s={s['id']}"})
            assert r.status_code == 200, r.text
            assert r.json()["data"]["user"]["email"] == "dev@example.test"
            # ...and a __Host- cookie still works (browsers that keep it)
            r = client.get("/api/auth/session",
                           headers={"Cookie": f"__Host-balm_s={s['id']}"})
            assert r.status_code == 200
        # the login flow mints the dev cookie WITHOUT the Secure flag
        from starlette.responses import Response

        from balm.core.web import RequestContext
        rc = RequestContext(None, settings=settings, app=app)
        rc.set_session_cookie("s_x", 60)
        resp = Response()
        rc._apply_cookies(resp)
        sc = resp.headers.get("set-cookie", "")
        assert sc.startswith("balm_s=")
        assert "secure" not in sc.lower()
        assert "HttpOnly" in sc and "SameSite=strict" in sc
        db_mod.close_all()

    def test_prod_shape_unchanged(self, harness):
        from starlette.responses import Response

        from balm.core.web import RequestContext
        rc = RequestContext(None, settings=harness.settings, app=None)
        rc.set_session_cookie("s_x", 60)
        resp = Response()
        rc._apply_cookies(resp)
        sc = resp.headers.get("set-cookie", "")
        assert sc.startswith("__Host-balm_s=")
        assert "Secure" in sc


# --------------------------------------------------------------- F-CORE-2
def test_fcore2_serve_disables_access_log(monkeypatch, tmp_path):
    from balm.core import cli as cli_mod

    # cmd_serve loads the REAL lane registry; snapshot it so this test does
    # not leak lane migrations into later harnesses in the same process.
    saved_registry = {k: list(v) for k, v in db_mod._REGISTRY.items()}
    key = tmp_path / "master.key"
    key.write_bytes(secrets.token_bytes(32))
    import os

    os.chmod(key, 0o400)
    monkeypatch.setenv("BALM_ENV", "dev")
    monkeypatch.setenv("BALM_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("BALM_MASTER_KEY_FILE", str(key))
    monkeypatch.setenv("BALM_PUBLIC_ORIGIN", "http://127.0.0.1:19999")
    captured: dict = {}

    class _UvicornStub:
        @staticmethod
        def run(app, **kw):
            captured.update(kw)

    monkeypatch.setitem(sys.modules, "uvicorn", _UvicornStub)
    try:
        assert cli_mod.cmd_serve(type("A", (), {"host": None, "port": None})()) == 0
    finally:
        db_mod.close_all()
        db_mod._REGISTRY.clear()
        db_mod._REGISTRY.update(saved_registry)
    assert captured["access_log"] is False  # F-CORE-2 / QL-1
    assert captured["forwarded_allow_ips"] == ""  # QS-1 no implicit trust
    assert captured["proxy_headers"] is False


# --------------------------------------------------------------- F-ORCH-3
def test_forch3_admin_page_served(harness):
    r = harness.client.get("/admin")
    assert r.status_code == 200
    assert "html" in r.headers.get("content-type", "")
    # member + anonymous also get the shell; /api/admin/* enforces the role
    u = harness.login("member")
    assert u.get("/admin").status_code == 200


# --------------------------------------------------------------- F-ORCH-7
def test_forch7_unconfigured_ai_degrades_cleanly(harness):
    s = Settings(env="dev", data_dir=harness.settings.data_dir,
                 master_key_file=harness.settings.master_key_file,
                 public_origin="http://127.0.0.1:18801")
    client = AIClient(s)
    with pytest.raises(AIUnavailable, match="not configured"):
        client.chat([{"role": "user", "content": "hi"}],
                    purpose="test", user_id="u_x")
    with pytest.raises(AIUnavailable, match="not configured"):
        client.vision(b"\x89PNG", "what is this", purpose="t", user_id="u_x")
    with pytest.raises(AIUnavailable, match="not configured"):
        client.embed(["hi"], purpose="t", user_id="u_x")
    with pytest.raises(AIUnavailable, match="not configured"):
        LitClient(s).search("query", user_id="u_x", purpose="t")


# ------------------------------------------------------------------ QS-4
def test_qs4_weak_password_does_not_burn_reset_link(harness):
    admin = harness.login("admin")
    email = "resetqs4@example.test"
    u = harness.login("member", email=email)
    r = admin.post(f"/api/admin/users/{u.user['id']}/reset-link", json={})
    assert r.status_code == 200
    token = r.json()["data"]["link"].rsplit("/", 1)[1]

    import time as _time

    from balm.core import auth as _auth
    from balm.core import totp as _totp

    secret = _auth.get_totp_secret(_auth.user_by_email(email))

    def accept(password):
        # the reset needs the account's own code too (review H1); a refused
        # password must not use it up either
        return harness.client.post(
            "/api/auth/reset/accept",
            json={"token": token, "password": password,
                  "code": _totp.totp_at(secret, int(_time.time()))},
            headers={"Origin": harness.settings.public_origin},
        )

    weak = accept("passwordpassword")   # QS-3-class weak password
    assert weak.status_code == 400
    strong = accept("sturdy-signal-canyon-42")
    assert strong.status_code == 200, strong.text  # link NOT burned
    # and the new password actually works
    r = harness.client.post(
        "/api/auth/login",
        json={"email": email, "password": "sturdy-signal-canyon-42"},
        headers={"Origin": harness.settings.public_origin},
    )
    assert r.status_code == 200


# ------------------------------------------------------------------ QS-6
def test_qs6_malformed_multipart_is_400_not_500(lane_harness):
    u = lane_harness.login("member")
    r = lane_harness.client.post(
        "/api/dummy/docs",
        content=b"garbage-without-any-part-headers",
        headers={
            "Content-Type": "multipart/form-data; boundary=----x",
            "Cookie": f"__Host-balm_s={u.sid}",
            "X-BALM-CSRF": u.csrf,
            "Origin": lane_harness.settings.public_origin,
        },
    )
    assert r.status_code == 400, r.text
    assert r.json()["error"]["code"] == "bad_request"


# ------------------------------------------------------------ QS-3 (cheap)
def test_qs3_password_policy_composition(harness):
    admin = harness.login("admin")
    email = "pwqs3@example.test"
    r = admin.post("/api/admin/invites",
                   json={"email": email, "role": "member"})
    token = r.json()["data"]["link"].rsplit("/", 1)[1]

    def accept(password):
        return harness.client.post(
            "/api/auth/invite/accept",
            json={"token": token, "password": password,
                  "display_name": "QS Three"},
            headers={"Origin": harness.settings.public_origin},
        )

    # weak attempts are rejected WITHOUT burning the invite (existing order)
    for bad in ("passwordpassword", "letmeinletmein12", "            "):
        resp = accept(bad)
        assert resp.status_code == 400, bad
    resp = accept("a-fine-long-passphrase-77")
    assert resp.status_code == 200, resp.text
