"""CORE-FIX-D pins — continuation items landed by the CORE-FIX-D seat.

- INSIGHTS-C request: lane migrations may CREATE INDEX with names like
  idx_<lane>_* (SQLite emits SQLITE_REINDEX with the bare index name).
- LOOK-FIX2 request (F-UX-2): GET /api/auth/invite/{token} read-only peek.
- Migration idempotency: run_migrations() twice over a copied pre-fix
  database must leave every table's row count byte-identical.
"""
from __future__ import annotations

import shutil
import sqlite3

import pytest

from balm.core import audit as audit_mod
from balm.core import db as db_mod
from balm.core.ai import AIClient, AIUnavailable
from balm.core.config import Settings

PW = "correct-horse-battery-9"


# ------------------------------------------------ INSIGHTS-C: idx_ REINDEX
def test_lane_migration_idx_prefixed_index_allowed(core):
    """CREATE INDEX idx_labs_* inside a labs migration must succeed even
    though the index name does not start with 'labs_' (SQLite fires
    SQLITE_REINDEX with the bare index name while executing it)."""
    db_mod.register_migrations(
        "labs",
        [(1, "CREATE TABLE labs_reports (user_id TEXT NOT NULL, created TEXT);"
             " CREATE INDEX idx_labs_reports_user"
             " ON labs_reports(user_id, created);")],
    )
    try:
        db_mod.run_migrations()
        con = db_mod.get_db()
        idx = con.execute(
            "SELECT COUNT(*) AS c FROM sqlite_master WHERE type='index'"
            " AND name='idx_labs_reports_user'"
        ).fetchone()
        assert idx["c"] == 1
        mig = con.execute(
            "SELECT COUNT(*) AS c FROM schema_migrations"
            " WHERE prefix='labs' AND version=1"
        ).fetchone()
        assert mig["c"] == 1
    finally:
        db_mod._REGISTRY.pop("labs", None)


def test_lane_migration_foreign_idx_name_denied(core):
    """A lane may not create an index named after ANOTHER lane's prefix
    (idx_labs_* from prefix 'other' stays denied)."""
    db_mod.register_migrations(
        "other",
        [(1, "CREATE TABLE other_t (user_id TEXT NOT NULL);"
             " CREATE INDEX idx_labs_stolen ON other_t(user_id);")],
    )
    try:
        with pytest.raises(sqlite3.DatabaseError):
            db_mod.run_migrations()
        con = db_mod.get_db()
        idx = con.execute(
            "SELECT COUNT(*) AS c FROM sqlite_master WHERE type='index'"
            " AND name='idx_labs_stolen'"
        ).fetchone()
        assert idx["c"] == 0
    finally:
        db_mod._REGISTRY.pop("other", None)


# ------------------------------------------------ LOOK-FIX2: invite peek
def test_invite_peek_live_then_consumed_then_bogus(harness):
    h = harness
    admin = h.login("admin")
    r = admin.post(
        "/api/admin/invites",
        json={"email": "peek@example.test", "role": "clinician",
              "display_name": "Peek"},
    )
    assert r.status_code == 200, r.text
    token = r.json()["data"]["link"].rsplit("/", 1)[1]

    # live, unused, unexpired -> email + role, no auth needed (pre-auth GET)
    r = h.client.get(f"/api/auth/invite/{token}")
    assert r.status_code == 200, r.text
    assert r.json()["data"] == {"email": "peek@example.test",
                                "role": "clinician"}

    # consuming the invite through the real flow kills the peek
    r = h.client.post(
        "/api/auth/invite/accept",
        json={"token": token, "password": PW, "display_name": "Peeker"},
        headers={"Origin": h.settings.public_origin},
    )
    assert r.status_code == 200, r.text
    r = h.client.get(f"/api/auth/invite/{token}")
    assert r.status_code == 404

    # bogus token -> 404
    r = h.client.get("/api/auth/invite/not-a-real-token")
    assert r.status_code == 404


def test_invite_peek_revoked_invite_is_404(harness):
    h = harness
    admin = h.login("admin")
    r = admin.post(
        "/api/admin/invites",
        json={"email": "peekrev@example.test", "role": "member",
              "display_name": "Rev"},
    )
    token = r.json()["data"]["link"].rsplit("/", 1)[1]
    invites = admin.get("/api/admin/invites").json()["data"]["invites"]
    iid = next(i["id"] for i in invites if i["email"] == "peekrev@example.test")
    assert admin.delete(f"/api/admin/invites/{iid}").status_code == 200
    r = h.client.get(f"/api/auth/invite/{token}")
    assert r.status_code == 404


# ------------------------------------------- F-ORCH-7 layer pin (QC-1 too)
def test_replace_attack_blocked_by_continuity_guard(core):
    """QC-1 layer pin: the INSERT-phase continuity guard is the OBSERVABLE
    REPLACE-bypass defense — it fires (message 'continuity') before
    SQLite's internal delete, which the recursive_triggers pragma + the
    delete trigger cover as the second layer."""
    audit_mod.record(None, "test.one")
    audit_mod.record(None, "test.two")
    con = db_mod.get_db()
    row = con.execute("SELECT * FROM audit_log WHERE seq=2").fetchone()
    with pytest.raises(sqlite3.DatabaseError, match="continuity"):
        con.execute(
            "INSERT OR REPLACE INTO audit_log(seq, ts, actor_id, action,"
            " subject_user_id, target_type, target_id, meta_json, ip_hmac,"
            " prev_hash, hash) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            tuple(row),
        )
    # the row was NOT overwritten
    again = con.execute("SELECT action FROM audit_log WHERE seq=2").fetchone()
    assert again["action"] == "test.two"


def test_forch7_unparseable_ai_base_degrades_cleanly(core):
    """F-ORCH-7: a NON-EMPTY but unparseable BALM_AI_BASE (here: '/', which
    concatenates to the exact '/v1/chat/completions' shape from the
    original finding) degrades to AIUnavailable (503 ai_unavailable); the
    ConfigError wrap in _check_allowed keeps the raw error out of the UI."""
    s = Settings(env="dev", data_dir=core["data"],
                 master_key_file=core["key"],
                 public_origin="http://127.0.0.1:18801", ai_base="/")
    client = AIClient(s)
    with pytest.raises(AIUnavailable, match="not configured"):
        client.chat([{"role": "user", "content": "hi"}],
                    purpose="test", user_id="u_x")


# ----------------------------------------------- migration idempotency
def test_migrations_idempotent_row_counts_on_copied_prefix_db(core, tmp_path):
    """Run the full (post-fix) migration set TWICE over a COPY of a pre-fix
    database; every table's row count must be identical after run 1 and
    run 2 (no migration doubles rows or rewrites schema mid-run)."""
    saved = db_mod._REGISTRY[""]
    ts = None
    try:
        db_mod._REGISTRY[""] = [s for s in saved if s[0] == 1]
        pre_dir = tmp_path / "prefix"
        db_mod.open(str(pre_dir / "balm.db"))  # v1-only schema
        con = db_mod.get_db()
        ts = db_mod.now_iso()
        with db_mod.tx(con):
            con.execute(
                "INSERT INTO users(id, email, display_name, role,"
                " password_hash, totp_secret, totp_enrolled, created)"
                " VALUES('u_idem','idem@example.test','Idem','member',"
                "'x','JBSWY3DPEHPK3PXP',1,?)",
                (ts,),
            )
            con.execute(
                "INSERT INTO sessions(id, user_id, csrf, created, last_seen,"
                " expires_abs, revoked) VALUES(?,?,?,?,?,?,0)",
                ("s_" + "b" * 48, "u_idem", "c", ts, ts,
                 "2999-01-01T00:00:00+00:00"),
            )
            con.execute(
                "INSERT INTO jobs(id, kind, user_id, status, payload_enc,"
                " error, created, updated)"
                " VALUES('j_idem','genomics.parse','u_idem','failed',?,?,?,?)",
                (b"x", "VCFParseError: sample 'IDEM' not in VCF samples",
                 ts, ts),
            )
            con.execute("INSERT INTO consents(user_id, scope, allowed, updated)"
                        " VALUES('u_idem','store',1,?)", (ts,))
            audit_row = con.execute(
                "SELECT COUNT(*) AS c FROM audit_log"
            ).fetchone()
            if audit_row["c"] == 0:  # give the chain one event to migrate
                con.execute(
                    "INSERT INTO audit_log(seq, ts, actor_id, action,"
                    " subject_user_id, target_type, target_id, meta_json,"
                    " ip_hmac, prev_hash, hash)"
                    " VALUES(1,?,?,?,?,?,?,?,?,?,?)",
                    (ts, None, "test.one", "u_idem", None, None, None, None,
                     "0" * 64, "0" * 64),
                )
        # quiesce the fixture: flush the WAL into the main file so the
        # COPY below carries every row (a pre-fix DB fixture is a closed,
        # checkpointed file by definition)
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        # work on a COPY, never the original fixture
        mig_dir = tmp_path / "migrated"
        mig_dir.mkdir()
        db_copy = mig_dir / "balm.db"
        shutil.copy(pre_dir / "balm.db", db_copy)
        db_mod._REGISTRY[""] = saved
        db_mod.open(str(db_copy))
        db_mod.run_migrations()

        def snapshot():
            con = db_mod.get_db()
            tables = [
                r["name"] for r in con.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                    " AND name NOT LIKE 'sqlite_%' ORDER BY name"
                )
            ]
            return {t: con.execute(f"SELECT COUNT(*) FROM '{t}'").fetchone()[0]
                    for t in tables}

        first = snapshot()
        db_mod.run_migrations()  # second run must be a no-op
        second = snapshot()
        assert first == second
        assert first["users"] == 1
        assert first["sessions"] == 1
        assert first["jobs"] == 1
        assert first["schema_migrations"] >= 1
    finally:
        db_mod._REGISTRY[""] = saved
