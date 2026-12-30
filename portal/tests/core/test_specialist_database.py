"""Database specialist regressions: generated SQLite only, no services."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3

import pytest

from balm.core import db


@pytest.fixture
def private_core(core):
    yield core
    db.close_all()


def test_close_all_invalidates_other_threads_cached_connection(private_core):
    """A parked, non-running worker must reconnect after a global close."""
    with ThreadPoolExecutor(max_workers=1) as executor:
        first = executor.submit(db.get_db).result(timeout=5)
        assert executor.submit(lambda: db.get_db().execute('SELECT 1').fetchone()[0]).result(timeout=5) == 1
        db.close_all()
        second = executor.submit(db.get_db).result(timeout=5)
        assert second is not first, 'get_db returned a globally closed TLS connection'
        assert executor.submit(lambda: db.get_db().execute('SELECT 1').fetchone()[0]).result(timeout=5) == 1
        assert executor.submit(lambda: db.get_db().execute('PRAGMA foreign_keys').fetchone()[0]).result(timeout=5) == 1


def test_close_guard_failure_preserves_connections_and_path(private_core):
    """Joining a worker is a safety precondition, not best-effort cleanup."""
    con = db.get_db()
    previous = db._CLOSE_GUARD
    original_path = db._PATH

    def refused():
        raise RuntimeError('synthetic worker still active')

    db.set_close_guard(refused)
    try:
        with pytest.raises(RuntimeError, match='synthetic worker still active'):
            db.close_all()
        assert con.execute('SELECT 1').fetchone()[0] == 1
        with pytest.raises(RuntimeError, match='synthetic worker still active'):
            db.open(Path(private_core['data']) / 'must-not-open.db')
        assert db._PATH == original_path
        assert con.execute('SELECT 1').fetchone()[0] == 1
        assert not (Path(private_core['data']) / 'must-not-open.db').exists()
    finally:
        db.set_close_guard(previous)


def test_failed_initialization_retries_same_path_without_partial_lane_sql(private_core):
    """A failed startup must not make same-path open falsely look initialized."""
    target = Path(private_core['data']) / 'retry.db'
    broken: list[tuple[int, object]] = [(1, 'CREATE TABLE specialist_probe (id TEXT); INSERT INTO specialist_missing VALUES(1);')]
    db.register_migrations('specialist', broken)
    try:
        with pytest.raises(sqlite3.Error):
            db.open(target)
        with sqlite3.connect(target) as inspect:
            assert inspect.execute("SELECT 1 FROM sqlite_master WHERE name='specialist_probe'").fetchone() is None
            assert inspect.execute("SELECT 1 FROM schema_migrations WHERE prefix='specialist'").fetchone() is None
        # Remove the deliberately invalid test registration, not migration history.
        db._REGISTRY['specialist'] = [(1, 'CREATE TABLE specialist_probe (id TEXT);')]
        db.open(target)
        con = db.get_db()
        assert con.execute("SELECT 1 FROM sqlite_master WHERE name='specialist_probe'").fetchone() is not None
        assert con.execute("SELECT count(*) FROM schema_migrations WHERE prefix='specialist'").fetchone()[0] == 1
    finally:
        db._REGISTRY.pop('specialist', None)


def test_cached_connection_is_reused_while_still_live(private_core):
    with ThreadPoolExecutor(max_workers=1) as executor:
        first = executor.submit(db.get_db).result(timeout=5)
        assert executor.submit(db.get_db).result(timeout=5) is first


def test_path_roundtrip_invalidates_other_threads_cached_connection(private_core):
    original = db._PATH
    assert isinstance(original, str)
    with ThreadPoolExecutor(max_workers=1) as executor:
        first = executor.submit(db.get_db).result(timeout=5)
        db.open(Path(private_core['data']) / 'other.db')
        db.open(original)
        second = executor.submit(db.get_db).result(timeout=5)
        assert second is not first
        assert executor.submit(lambda: db.get_db().execute('PRAGMA journal_mode').fetchone()[0]).result(timeout=5) == 'wal'


def test_successful_same_path_open_is_noop_and_close_guard_runs_before_switch(private_core):
    original_path, con = db._PATH, db.get_db()
    assert isinstance(original_path, str)
    previous = db._CLOSE_GUARD
    observations = []

    def allowed():
        observations.append(con.execute('SELECT 1').fetchone()[0])

    db.set_close_guard(allowed)
    try:
        db.open(original_path)
        assert db.get_db() is con
        assert observations == []
        db.open(Path(private_core['data']) / 'allowed.db')
        assert observations == [1]
        assert db.get_db().execute('SELECT 1').fetchone()[0] == 1
    finally:
        db.set_close_guard(previous)


def test_directory_failure_does_not_publish_initialized_path(private_core):
    blocked = Path(private_core['data']) / 'not-a-directory'
    blocked.write_text('synthetic blocker')
    with pytest.raises(OSError):
        db.open(blocked / 'database.db')
    with pytest.raises(RuntimeError, match='db not configured'):
        db.get_db()
    db.open(Path(private_core['data']) / 'recovered.db')
    assert db.get_db().execute('PRAGMA integrity_check').fetchone()[0] == 'ok'


def test_interrupted_initialization_preserves_original_exception_and_retries(private_core, monkeypatch):
    target = Path(private_core['data']) / 'interrupted.db'
    original = db.run_migrations

    def interrupted(con=None):
        raise KeyboardInterrupt('synthetic initialization interrupt')

    with monkeypatch.context() as patcher:
        patcher.setattr(db, 'run_migrations', interrupted)
        with pytest.raises(KeyboardInterrupt, match='synthetic initialization interrupt'):
            db.open(target)
    with pytest.raises(RuntimeError, match='db not configured'):
        db.get_db()
    assert db.run_migrations is original
    db.open(target)
    assert db.get_db().execute('PRAGMA integrity_check').fetchone()[0] == 'ok'


def test_sqlite_automatic_rollback_preserves_integrity_exception_and_retry(private_core):
    con = db.get_db()
    con.execute("INSERT INTO app_config(key,value_json) VALUES('specialist_unique','1')")
    with pytest.raises(sqlite3.IntegrityError):
        with db.tx(con):
            con.execute("INSERT INTO app_config(key,value_json) VALUES('specialist_pending','1')")
            con.execute("INSERT OR ROLLBACK INTO app_config(key,value_json) VALUES('specialist_unique','2')")
    assert not con.in_transaction
    assert con.execute("SELECT 1 FROM app_config WHERE key='specialist_pending'").fetchone() is None
    assert con.execute("SELECT value_json FROM app_config WHERE key='specialist_unique'").fetchone()[0] == '1'
    with db.tx(con):
        con.execute("INSERT INTO app_config(key,value_json) VALUES('specialist_pending','3')")
    assert con.execute("SELECT value_json FROM app_config WHERE key='specialist_pending'").fetchone()[0] == '3'
