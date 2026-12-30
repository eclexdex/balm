"""Isolated validity/type guards and trust-boundary positive controls."""
import logging

import pytest

from balm.core import audit, db, logs
from deploy import verify_audit_chain as checker


@pytest.mark.parametrize('action', [None, 42, True, {}], ids=['none', 'int', 'bool', 'dict'])
def test_nonstring_action_has_typed_refusal(core, action):
    with pytest.raises(audit.AuditMetaError):
        audit.record(None, action)
    assert audit.last_seq() == 0


@pytest.mark.parametrize('seq', [0, -1, True, '1', 1.0], ids=['zero', 'negative', 'bool', 'string', 'float'])
def test_bad_mirror_sequence_rejected_before_db_access(core, monkeypatch, seq):
    import json
    directory = audit._MIRROR_DIR
    assert directory is not None
    (directory / 'audit-20990101.jsonl').write_text(json.dumps({'seq': seq}) + '\n')
    calls = []
    def no_connection(*args, **kwargs):
        calls.append(1)
        raise AssertionError('invalid mirror must be rejected before DB access')
    monkeypatch.setattr(checker.sqlite3, 'connect', no_connection)
    with pytest.raises(checker.AuditError):
        checker.verify(core.database, directory)
    assert not calls


@pytest.mark.parametrize('method', ['GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS', 'TRACE', 'CONNECT'])
def test_standard_methods_and_hmac_remain_compatible(core, caplog, method):
    expected = logs.hash_user_id('synthetic-owner')
    with caplog.at_level(logging.INFO, logger='balm.req'):
        logs.request_line(method, '/api/observe/{item_id}', 409, 7, 'synthetic-owner')
    assert method + ' /api/observe/{item_id} 409 7ms user=' + expected in caplog.text


def test_safe_regex_shape_does_not_certify_semantic_privacy(core, sensitive):
    # CONTRACT allows token-shaped strings. Validation is not a PHI/secret classifier.
    audit.record(None, 'observe.event', meta={'code': sensitive.clinical})
    row = db.get_db().execute('SELECT meta_json FROM audit_log').fetchone()
    assert sensitive.clinical in row['meta_json']
    assert audit.verify_chain().ok
