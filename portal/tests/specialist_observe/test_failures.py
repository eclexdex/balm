"""Audit append failures remain visible; no cross-resource atomicity fiction."""
from contextlib import contextmanager
from pathlib import Path
import sqlite3

import pytest

from balm.core import ai, audit, db


def test_mirror_write_failure_rolls_back_db_and_ai_failure_tag_is_fixed(core, sensitive, monkeypatch, capsys, no_leak):
    # The mirror line is written through os.open since ERRATA E33 (written, synced and closed
    # before the row is inserted); before that it went through Path.open. Refuse both.
    import os
    original_open, original_os_open = Path.open, os.open
    def refuse(path, *args, **kwargs):
        if path.parent == audit._MIRROR_DIR:
            raise OSError(sensitive.filename + sensitive.token)
        return original_open(path, *args, **kwargs)
    def refuse_os(path, *args, **kwargs):
        if isinstance(path, (str, os.PathLike)) and Path(path).parent == audit._MIRROR_DIR:
            raise OSError(sensitive.filename + sensitive.token)
        return original_os_open(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'open', refuse)
    monkeypatch.setattr(os, 'open', refuse_os)
    with pytest.raises(OSError):
        audit.record(None, 'observe.event')
    assert audit.last_seq() == 0
    ai._audit_call('synthetic-owner', 'observe.chat', 'fixed-model', 1, False)
    text = capsys.readouterr().err
    assert text == 'balm.core.ai: audit write failed\n'
    no_leak(text, [sensitive.filename, sensitive.token])


@pytest.mark.parametrize('lost_undo', [False, True])
def test_commit_failure_recovers_or_detects_mirror_orphan(core, monkeypatch, lost_undo):
    original_tx = db.tx
    @contextmanager
    def fail_before_commit(con):
        with original_tx(con):
            yield
            raise sqlite3.OperationalError('synthetic commit failure')
    monkeypatch.setattr(db, 'tx', fail_before_commit)
    if lost_undo:
        # Abrupt process loss can prevent the owner from running its undo.
        monkeypatch.setattr(db, 'on_rollback', lambda *args: None)
    with pytest.raises(sqlite3.OperationalError):
        audit.record(None, 'observe.event')
    assert audit.last_seq() == 0
    from deploy.verify_audit_chain import AuditError, verify
    if lost_undo:
        assert not audit.verify_chain().ok
        with pytest.raises(AuditError):
            verify(core.database, audit._MIRROR_DIR)
    else:
        assert audit.verify_chain().ok
        assert verify(core.database, audit._MIRROR_DIR) == 0


def test_core_and_independent_read_errors_fail_closed(core, monkeypatch):
    audit.record(None, 'observe.event')
    original_open = Path.open
    def refuse(path, *args, **kwargs):
        if path.parent == audit._MIRROR_DIR:
            raise PermissionError('synthetic mirror read failure')
        return original_open(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'open', refuse)
    assert not audit.verify_chain().ok
    from deploy.verify_audit_chain import verify
    with pytest.raises(PermissionError):
        verify(core.database, audit._MIRROR_DIR)
