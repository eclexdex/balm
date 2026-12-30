"""A registered live worker must prevent DB close, not merely print a warning."""
import threading

import pytest

from balm.core import db, jobs


def test_registered_worker_survivor_refuses_database_close_guard(full_app):
    owner = full_app.account()
    entered, release = threading.Event(), threading.Event()
    def held(context):
        entered.set()
        if not release.wait(20):
            raise RuntimeError('generated worker release deadline exceeded')
        return {'generated': True}
    jobs.register('parent.held', held)
    jobs.submit('parent.held', owner.uid, {})
    jobs.start(full_app.app)
    try:
        assert entered.wait(5)
        connection = db.get_db()
        # Exercise the actual registered guard, deliberately NOT close_all:
        # the unfixed application must never close a live SQLite connection.
        with pytest.raises(RuntimeError, match='database close refused'):
            db._run_close_guard()
        assert any(thread.is_alive() for thread in jobs._THREADS)
        assert connection.execute('SELECT 1').fetchone()[0] == 1
    finally:
        release.set()
        jobs.stop()
        assert not any(thread.is_alive() for thread in jobs._THREADS)


def test_empty_pool_stop_and_close_guard_are_idempotent(full_app):
    jobs.stop()
    db._run_close_guard()
    db._run_close_guard()
    assert db.get_db().execute('SELECT 1').fetchone()[0] == 1
