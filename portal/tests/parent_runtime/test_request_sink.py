"""Default local request sink must be real, redacted and duplicate-free."""
import logging
import re

from balm.core import crypto, logs


def test_default_request_sink_is_message_only_and_idempotent(full_app, capsys, monkeypatch):
    owner = full_app.account()
    logger = logging.getLogger('balm.req')
    before = logger.level, logger.propagate, list(logger.handlers)
    try:
        logs.configure_request_logging()
        logs.configure_request_logging()
        logs.request_line('POST', '/api/home/cards', 201, 7, owner.uid)
        def unavailable(purpose):
            raise crypto.CryptoError('SYNTHETIC_KEY_SOURCE_DETAIL')
        monkeypatch.setattr(crypto, 'secret', unavailable)
        logs.request_line('BAD\nSYNTHETIC_METHOD_DETAIL', '/api/home/cards', 503, 2, owner.uid)
        captured = capsys.readouterr()
        lines = captured.err.splitlines()
        assert captured.out == ''
        assert len(lines) == 2
        assert re.fullmatch(r'POST /api/home/cards 201 7ms user=[a-f0-9]{12}', lines[0])
        assert lines[1] == '? /api/home/cards 503 2ms user=unavailable'
        assert owner.uid not in captured.err
        assert 'SYNTHETIC_KEY_SOURCE_DETAIL' not in captured.err
        assert 'SYNTHETIC_METHOD_DETAIL' not in captured.err
        assert logger.level == logging.INFO and logger.propagate is False
        assert len(logger.handlers) == 1
    finally:
        logger.setLevel(before[0])
        logger.propagate = before[1]
        logger.handlers[:] = before[2]
