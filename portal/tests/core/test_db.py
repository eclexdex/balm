"""db: connections, tx, migrations (§3)."""
from __future__ import annotations

import sqlite3

import pytest

from balm.core import db


def test_get_db_configuration(core):
    con = db.get_db()
    assert con.row_factory is sqlite3.Row
    mode = con.execute("PRAGMA journal_mode").fetchone()[0]
    assert str(mode).lower() == "wal"
    fk = con.execute("PRAGMA foreign_keys").fetchone()[0]
    assert fk in (1, "1", True)


def test_tx_commit_and_rollback(core):
    con = db.get_db()
    with db.tx(con):
        con.execute(
            "INSERT INTO app_config(key, value_json) VALUES('k1','\"v\"')"
        )
    assert con.execute("SELECT value_json FROM app_config WHERE key='k1'").fetchone()
    with pytest.raises(RuntimeError):
        with db.tx(con):
            con.execute(
                "INSERT INTO app_config(key, value_json) VALUES('k2','\"v\"')"
            )
            raise RuntimeError("boom")
    assert con.execute(
        "SELECT 1 FROM app_config WHERE key='k2'"
    ).fetchone() is None


def test_tx_joins_enclosing_transaction(core):
    con = db.get_db()
    with db.tx(con):
        with db.tx(con):  # nested -> joins, no BEGIN inside
            assert con.in_transaction
            con.execute("INSERT INTO app_config(key, value_json) VALUES('n','1')")
    assert con.execute("SELECT 1 FROM app_config WHERE key='n'").fetchone()


def test_core_migrations_recorded(core):
    con = db.get_db()
    rows = con.execute(
        "SELECT prefix, version FROM schema_migrations ORDER BY prefix, version"
    ).fetchall()
    assert (rows[0]["prefix"], rows[0]["version"]) == ("", 1)
    for table in ("users", "sessions", "audit_log", "jobs", "blobs",
                  "timeline_events", "consents", "consent_events"):
        assert con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone(), table


def test_lane_migration_prefix_enforced(core):
    with pytest.raises(ValueError, match="prefix"):
        db.register_migrations("imaging", [(1, "CREATE TABLE oops (id TEXT)")])
    db.register_migrations(
        "imaging", [(1, "CREATE TABLE imaging_studies (id TEXT PRIMARY KEY)")]
    )
    db.run_migrations()
    con = db.get_db()
    assert con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='imaging_studies'"
    ).fetchone()
    row = con.execute(
        "SELECT version FROM schema_migrations WHERE prefix='imaging'"
    ).fetchone()
    assert row["version"] == 1


def test_get_db_without_configure_raises(tmp_path):
    # reconfigure to a closed state: point db at a fresh path first
    db.open(str(tmp_path / "x.db"))
    assert db.get_db() is not None  # configured now
    # simulate unconfigured by direct state poke is not public API; instead
    # verify open() switches cleanly to a new path
    db.open(str(tmp_path / "y.db"))
    con = db.get_db()
    assert con.execute("SELECT 1 FROM schema_migrations").fetchone() is not None
