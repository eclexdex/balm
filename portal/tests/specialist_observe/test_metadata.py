"""Isolated counterexamples first: operational metadata is not free text."""
import logging

import pytest

from balm.core import audit, logs


@pytest.mark.parametrize('field', ['action', 'key', 'value'])
def test_audit_rejects_trailing_newline(core, field):
    action, meta = 'observe.event', {'code': 'safe'}
    if field == 'action':
        action += '\n'
    elif field == 'key':
        meta = {'code\n': 'safe'}
    else:
        meta = {'code': 'safe\n'}
    with pytest.raises(audit.AuditMetaError):
        audit.record(None, action, meta=meta)
    assert audit.last_seq() == 0
    assert not list((core.data / 'audit').glob('*.jsonl'))


@pytest.mark.parametrize('field', ['action', 'key', 'value', 'nonfinite', 'value_key'])
def test_invalid_audit_exception_is_value_free(core, field, sensitive, no_leak):
    action, meta = 'observe.event', {'code': 'safe'}
    if field == 'action':
        action = sensitive.clinical + ' invalid'
    elif field == 'key':
        meta = {sensitive.token + ' invalid': 1}
    elif field == 'value':
        meta = {'code': sensitive.password + ' invalid'}
    elif field == 'nonfinite':
        meta = {sensitive.provider: float('nan')}
    else:
        meta = {sensitive.clinical: []}
    with pytest.raises(audit.AuditMetaError) as caught:
        audit.record(None, action, meta=meta)
    no_leak(str(caught.value), [sensitive.clinical, sensitive.token, sensitive.password, sensitive.provider])


def test_request_method_is_closed_label(core, caplog, sensitive, no_leak):
    with caplog.at_level(logging.INFO, logger='balm.req'):
        logs.request_line(sensitive.token, '/api/observe/fail/{item_id}', 500, 4, None)
    no_leak(caplog.text, [sensitive.token])
    assert '? /api/observe/fail/{item_id} 500 4ms user=' in caplog.text


def test_audit_valid_control(core):
    audit.record(None, 'observe.event', meta={'count': 2, 'duration_ms': 1.5, 'ok': False, 'code': 'fixed-code.1:x'})
    result = audit.verify_chain()
    assert result.ok and result.checked == 1
