"""Audit recovery checker negative/positive control fixtures, no live database."""
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from balm.core import audit, db
from deploy import verify_audit_chain as checker

ROOT = Path(__file__).resolve().parents[2]


def seed():
    for n in range(3):
        audit.record(None, 'observe.event', meta={'n': n})
    directory = audit._MIRROR_DIR
    assert directory is not None
    return next(directory.glob('audit-*.jsonl'))


def test_partial_verification_requires_existing_predecessor(core):
    audit.record(None, 'observe.event')
    result = audit.verify_chain(from_seq=3)
    assert not result.ok and result.checked == 0


def test_partial_verification_valid_tail_control(core):
    seed()
    result = audit.verify_chain(from_seq=4)
    assert result.ok and result.checked == 0


@pytest.mark.parametrize('bad', ['[]', 'null', 'true', '"string"', '{}', '{"seq":0}', '{"seq":true}'])
def test_checker_malformed_mirror_is_typed(core, bad):
    path = seed()
    path.write_text(path.read_text() + bad + '\n')
    with pytest.raises(checker.AuditError):
        checker.verify(core.database, path.parent)


@pytest.mark.parametrize('damage', ['row', 'gap', 'missing_line', 'ghost', 'duplicate', 'missing_dir', 'missing_db'])
def test_both_checkers_detect_restore_damage(core, damage):
    path = seed()
    lines = path.read_text().splitlines()
    if damage == 'row':
        con = db.get_db()
        con.execute('DROP TRIGGER audit_no_update')
        con.execute("UPDATE audit_log SET action='observe.forged' WHERE seq=2")
    elif damage == 'gap':
        con = db.get_db()
        con.execute('DROP TRIGGER audit_no_delete')
        con.execute('DELETE FROM audit_log WHERE seq=2')
    elif damage == 'missing_line':
        path.write_text('\n'.join(lines[:1] + lines[2:]) + '\n')
    elif damage == 'ghost':
        path.write_text(path.read_text() + '{"seq":9}\n')
    elif damage == 'duplicate':
        path.write_text(path.read_text() + lines[0] + '\n')
    elif damage == 'missing_dir':
        path.unlink()
        path.parent.rmdir()
    else:
        with pytest.raises((checker.AuditError, OSError, checker.sqlite3.Error)):
            checker.verify(core.data / 'not-created.db', path.parent)
        assert not (core.data / 'not-created.db').exists()
        return
    assert not audit.verify_chain().ok
    with pytest.raises(checker.AuditError):
        checker.verify(core.database, path.parent)


def test_cli_invalid_utf8_never_exposes_path_or_traceback(core, sensitive):
    path = seed()
    path.write_bytes(path.read_bytes() + b'\xff\n')
    completed = subprocess.run([sys.executable, str(ROOT / 'deploy/verify_audit_chain.py'),
                                str(core.database), '--audit-dir', str(path.parent)],
                               cwd=ROOT, capture_output=True, text=True, timeout=10)
    assert completed.returncode == 1
    assert completed.stdout == ''
    assert completed.stderr == 'CHAIN-BROKEN or invalid audit_log/mirror\n'


def test_checkers_agree_on_clean_and_empty(core):
    assert audit.verify_chain().ok
    assert checker.verify(core.database, audit._MIRROR_DIR) == 0
    seed()
    assert audit.verify_chain().checked == 3
    assert checker.verify(core.database, audit._MIRROR_DIR) == 3
