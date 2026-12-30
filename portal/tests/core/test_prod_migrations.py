"""Production REF-2/3/4/7 guards. Synthetic SQLite only, no sockets."""
from __future__ import annotations

import sqlite3

import pytest

from balm.core import audit, db


def _lane(sql):
    db.register_migrations("probe", [(1, sql)])
    db.run_migrations()


@pytest.mark.parametrize("sql", [
    "UPDATE schema_migrations SET version=99",
    "DELETE FROM schema_migrations",
    "DROP TABLE schema_migrations",
    "ALTER TABLE schema_migrations ADD COLUMN stolen TEXT",
    "CREATE INDEX probe_stolen ON schema_migrations(version)",
    "CREATE TRIGGER schema_migrations AFTER INSERT ON probe_t BEGIN SELECT 1; END",
])
def test_ref2_bookkeeping_is_not_lane_writable(core, sql):
    con = db.get_db()
    before = [tuple(r) for r in con.execute("SELECT * FROM schema_migrations")]
    with pytest.raises(sqlite3.DatabaseError):
        _lane("CREATE TABLE probe_t (id INTEGER); " + sql + ";")
    assert [tuple(r) for r in con.execute("SELECT * FROM schema_migrations")] == before
    assert con.execute("SELECT 1 FROM sqlite_master WHERE name='probe_t'").fetchone() is None


@pytest.mark.parametrize("sql", [
    "CREATE INDEX probe_stolen ON users(email)",
    "CREATE INDEX idx_probe_stolen ON users(email)",
    "CREATE INDEX probe_stolen ON audit_log(seq)",
    "CREATE TRIGGER probe_stolen AFTER INSERT ON users BEGIN INSERT INTO probe_t VALUES(1); END",
    "CREATE TRIGGER probe_stolen BEFORE UPDATE ON audit_log BEGIN SELECT RAISE(ABORT,'blocked'); END",
    "CREATE VIEW probe_stolen AS SELECT email FROM users",
    "CREATE VIEW probe_stolen AS SELECT seq FROM audit_log",
    "CREATE TRIGGER probe_stolen AFTER INSERT ON probe_t BEGIN INSERT INTO probe_t SELECT seq FROM audit_log; END",
    "CREATE TRIGGER probe_stolen AFTER INSERT ON probe_t BEGIN UPDATE users SET disabled=1; END",
])
def test_ref7_lane_objects_cannot_target_core(core, sql):
    con = db.get_db()
    with pytest.raises(sqlite3.DatabaseError):
        _lane("CREATE TABLE probe_t (id INTEGER); " + sql + ";")
    assert con.execute("SELECT 1 FROM sqlite_master WHERE name='probe_stolen'").fetchone() is None
    assert con.execute("SELECT 1 FROM schema_migrations WHERE prefix='probe'").fetchone() is None


def test_ref3_own_alter_functions_indexes_triggers_and_views_work(core):
    _lane("""
        CREATE TABLE probe_old (id INTEGER PRIMARY KEY, value TEXT UNIQUE);
        INSERT INTO probe_old(value) VALUES('SYNTHETIC');
        ALTER TABLE probe_old RENAME TO probe_t;
        ALTER TABLE probe_t RENAME COLUMN value TO label;
        ALTER TABLE probe_t ADD COLUMN spare TEXT;
        UPDATE probe_t SET spare=lower(label);
        ALTER TABLE probe_t DROP COLUMN spare;
        CREATE INDEX idx_probe_label ON probe_t(label);
        REINDEX idx_probe_label;
        CREATE VIEW probe_view AS SELECT id, length(label) AS n FROM probe_t;
        CREATE TRIGGER probe_touch AFTER INSERT ON probe_t
          BEGIN UPDATE probe_t SET label=upper(label) WHERE id=NEW.id; END;
        INSERT INTO probe_t VALUES(2,'fixture');
    """)
    con = db.get_db()
    assert [tuple(r) for r in con.execute("SELECT * FROM probe_view ORDER BY id")] == [(1, 9), (2, 7)]
    assert con.execute("SELECT label FROM probe_t WHERE id=2").fetchone()[0] == "FIXTURE"
    db.run_migrations()  # actual runner bookkeeping and repeat startup stay valid
    assert con.execute("SELECT count(*) FROM schema_migrations WHERE prefix='probe'").fetchone()[0] == 1


@pytest.mark.parametrize("sql", [
    "REINDEX idx_foreign_email", "REINDEX idx_probe_on_users", "REINDEX users",
    "DROP INDEX idx_foreign_email", "ALTER TABLE users ADD COLUMN probe_x TEXT",
    "ATTACH DATABASE ':memory:' AS probe_other", "PRAGMA writable_schema=ON",
    "SELECT load_extension('never-load-synthetic')", "SELECT probe_unsafe()",
])
def test_lane_scope_and_function_denials(core, sql):
    con = db.get_db()
    con.execute("CREATE INDEX idx_foreign_email ON users(email)")
    con.execute("CREATE INDEX idx_probe_on_users ON users(email)")
    calls = []
    con.create_function("probe_unsafe", 0, lambda: calls.append(1))
    with pytest.raises(sqlite3.DatabaseError):
        _lane(sql + ";")
    assert calls == []


@pytest.mark.parametrize("name,event", [
    ("audit_no_update", "UPDATE"), ("audit_no_delete", "DELETE"),
    ("audit_insert_guard", "INSERT"),
])
@pytest.mark.parametrize("target", ["probe_shadow", "audit_log"])
def test_ref4_shadowed_and_noop_guards_restored(core, name, event, target):
    con = db.get_db()
    audit.record(None, "probe.first")
    con.execute("CREATE TABLE probe_shadow (seq INTEGER)")
    con.execute(f"DROP TRIGGER {name}")
    con.execute(f"CREATE TRIGGER {name} BEFORE {event} ON {target} BEGIN SELECT 1; END")
    db.run_migrations()  # startup must not trust a guard's name alone
    actual = con.execute("SELECT tbl_name, sql FROM sqlite_master WHERE type='trigger' AND name=?", (name,)).fetchone()
    assert actual["tbl_name"] == "audit_log"
    assert "RAISE(ABORT" in actual["sql"]
    attacks = {
        "audit_no_update": "UPDATE audit_log SET action='probe.forged' WHERE seq=1",
        "audit_no_delete": "DELETE FROM audit_log WHERE seq=1",
        "audit_insert_guard": "INSERT INTO audit_log(seq,ts,action,prev_hash,hash) VALUES(8,'now','probe.forged','0','0')",
    }
    with pytest.raises(sqlite3.DatabaseError):
        con.execute(attacks[name])
    assert audit.verify_chain().ok


def test_ref4_absent_guards_healed(core):
    con = db.get_db()
    for name in ("audit_no_update", "audit_no_delete", "audit_insert_guard"):
        con.execute(f"DROP TRIGGER {name}")
    db.run_migrations()
    assert con.execute("SELECT count(*) FROM sqlite_master WHERE type='trigger' AND tbl_name='audit_log'").fetchone()[0] == 3
    audit.record(None, "probe.first")
    with pytest.raises(sqlite3.DatabaseError):
        con.execute("DELETE FROM audit_log")


@pytest.mark.parametrize("action,arg1,arg2", [
    (sqlite3.SQLITE_UPDATE, "schema_migrations", "version"),
    (sqlite3.SQLITE_DELETE, "schema_migrations", None),
    (sqlite3.SQLITE_DROP_TABLE, "schema_migrations", None),
    (sqlite3.SQLITE_INSERT, "schema_migrations", None),
    (sqlite3.SQLITE_CREATE_INDEX, "probe_index", "users"),
    (sqlite3.SQLITE_CREATE_TRIGGER, "probe_trigger", "users"),
    (sqlite3.SQLITE_ALTER_TABLE, "main", "users"),
    (sqlite3.SQLITE_FUNCTION, None, "load_extension"),
    (sqlite3.SQLITE_FUNCTION, None, "sqlite_rename_table"),
    (sqlite3.SQLITE_UPDATE, "sqlite_sequence", "name"),
])
def test_action_guard_absence_is_observable(core, action, arg1, arg2):
    # Pin the authorizer layer itself; rollback/snapshot/SQLite's own errors
    # must not conceal an accidentally over-wide authorization decision.
    authorize = db._lane_authorizer("probe", db.get_db())
    assert authorize(action, arg1, arg2, "main", None) == sqlite3.SQLITE_DENY


def test_own_alter_cannot_rename_into_foreign_namespace(core):
    with pytest.raises(sqlite3.DatabaseError):
        _lane("CREATE TABLE probe_t(id INTEGER); ALTER TABLE probe_t RENAME TO foreign_table;")
    assert db.get_db().execute("SELECT 1 FROM sqlite_master WHERE name='foreign_table'").fetchone() is None


def test_recursive_trigger_layer_is_present(core):
    assert db.get_db().execute("PRAGMA recursive_triggers").fetchone()[0] == 1
