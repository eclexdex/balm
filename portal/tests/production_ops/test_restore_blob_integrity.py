"""Real restore-integrity regressions: generated state, portable source-root binding."""
from contextlib import closing
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import sys
import tarfile
from unittest.mock import patch

import pytest

ROOT = Path(os.environ.get('BALM_BACKUP_TEST_ROOT', Path(__file__).resolve().parents[2])).resolve()
sys.path.insert(0, str(ROOT))
from deploy import ops
from deploy.selftest_fixture import make_synthetic_root


def tree(path):
    return {p.relative_to(path).as_posix(): (p.stat().st_mode & 0o777,
             hashlib.sha256(p.read_bytes()).hexdigest())
            for p in sorted(path.rglob('*')) if p.is_file()}


def ops_environment(root, monkeypatch):
    from balm.core.config import ENV_DEFAULTS
    for name, value in ENV_DEFAULTS:
        monkeypatch.setenv(name, value)
    values = {
        'DESTDIR': str(root), 'BALM_DATA_DIR': '/data', 'BALM_DB_PATH': '/data/balm.db',
        'BALM_MASTER_KEY_FILE': '/master.key', 'BALM_BACKUP_KEY_FILE': '/backup.key',
        'BALM_BACKUP_ROOT': '/staging', 'BACKUP_TARGET': '/store',
        'BACKUP_KEEP_DAILY': '999', 'BACKUP_KEEP_WEEKLY': '999', 'BACKUP_KEEP_MONTHLY': '999',
        'BALM_ENV': 'prod',
    }
    for name, value in values.items():
        monkeypatch.setenv(name, value)


@pytest.fixture
def synthetic(tmp_path, monkeypatch):
    from balm.core import db
    root = tmp_path / 'fresh-synthetic-root'
    make_synthetic_root(root)
    ops_environment(root, monkeypatch)
    yield root
    db.close_all()


def decrypt_members(root, identity, label):
    plain = root / (label + '.tar')
    ops.decrypt(root / 'backup.key', root / 'store' / identity / 'backup.enc', plain)
    members = {}
    with tarfile.open(plain) as tar:
        for member in tar:
            stream = tar.extractfile(member)
            assert stream is not None
            with stream:
                members[member.name] = stream.read()
    return members


def republish_synthetic(root, identity, members, label):
    plain = root / (label + '.tar')
    with tarfile.open(plain, 'w') as tar:
        for name, content in sorted(members.items()):
            info = tarfile.TarInfo(name)
            info.mode = 0o600
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))
    bundle = root / 'store' / identity
    (bundle / 'backup.enc').rename(bundle / 'original-backup.enc')
    ops.encrypt(root / 'backup.key', plain, bundle / 'backup.enc')
    public = {'format': 2, 'snapshot': identity, 'sha256': ops.sha(bundle / 'backup.enc')}
    (bundle / 'manifest.json').rename(bundle / 'original-manifest.json')
    (bundle / 'manifest.json').write_text(json.dumps(public))


def unchecked_backup(monkeypatch):
    """A snapshot as the release before the S11 fix (bug scan 2026-11-22) took
    it: stored files copied with no check, nothing recorded. Such snapshots
    exist in every store and must keep refusing by default."""
    with monkeypatch.context() as patch:
        patch.setattr(ops, 'check_blobs', lambda data: {})
        return ops.backup()


def backup_says_so_itself(victims):
    """Since the S11 fix the backup verifies what it copies: it writes the
    snapshot, records exactly these files as not sound, and ends non-zero."""
    with pytest.raises(ops.BackupIncomplete) as stopped:
        ops.backup()
    plain = Path(ops.pathvar('BALM_BACKUP_ROOT', '/staging')) / 'inspect.tar'
    ops.decrypt(ops.pathvar('BALM_BACKUP_KEY_FILE', '/backup.key'),
                ops.pathvar('BACKUP_TARGET', '/store') / stopped.value.snapshot / 'backup.enc', plain)
    with tarfile.open(plain) as tar:
        recorded = json.loads(tar.extractfile('SNAPSHOT.json').read())['damaged']
    plain.unlink()
    assert recorded == {bid: 'damaged' for bid in victims}


def refuse_without_replacement(root, identity, error):
    data = root / 'data'
    (data / 'unrelated-private.note').write_bytes(b'SYNTHETIC_UNRELATED_KEEP')
    before = tree(data)
    inode = data.stat().st_ino
    with patch.object(ops, 'quiesce', wraps=ops.quiesce) as quiesce, \
            patch.object(ops.os, 'rename', wraps=ops.os.rename) as rename:
        with pytest.raises(error):
            ops.restore(identity, None, confirm=True)
        assert quiesce.call_count == 0
        assert rename.call_count == 0
    assert data.stat().st_ino == inode
    assert tree(data) == before
    assert not list(root.glob('data.pre-restore-*'))
    assert not list(root.glob('.restore-*'))
    assert not list((root / 'staging').glob('restore-*'))


def test_actual_import_root_and_optimization_mode():
    assert Path(ops.__file__).resolve() == ROOT / 'deploy/ops.py'
    assert sys.flags.optimize == int(os.environ.get('BALM_EXPECT_OPTIMIZE', '0'))


def test_missing_referenced_blob_in_authenticated_payload_must_not_replace_active(synthetic):
    identity = ops.backup()
    members = decrypt_members(synthetic, identity, 'before-missing-reference')
    manifest = json.loads(members['SNAPSHOT.json'])
    removed = next(name for name in members if name.startswith('blobs/'))
    members.pop(removed)
    manifest['files'].pop(removed)
    # The count still matches DB rows, but the referenced FILE is missing.
    members['SNAPSHOT.json'] = json.dumps(manifest).encode()
    republish_synthetic(synthetic, identity, members, 'after-missing-reference')
    refuse_without_replacement(synthetic, identity, ValueError)


def test_corrupt_blob_in_source_must_not_replace_active(synthetic, monkeypatch):
    blob = next((synthetic / 'data/blobs').rglob('*.bin'))
    healthy = blob.read_bytes()
    changed = bytearray(healthy)
    changed[-1] ^= 1
    blob.write_bytes(changed)
    # This is a realistic at-rest bit rot case: a valid outer backup can
    # contain an unreadable inner ciphertext. Restore must not install it.
    # (Until the S11 fix this backup reported success; that was the bug.)
    backup_says_so_itself([blob.stem])
    identity = unchecked_backup(monkeypatch)
    # Active state is healthy again; recovery must not replace it with the
    # independently authenticated outer backup's corrupt inner ciphertext.
    blob.write_bytes(healthy)
    refuse_without_replacement(synthetic, identity, ValueError)


def test_extra_unreferenced_blob_must_not_replace_active(synthetic):
    identity = ops.backup()
    members = decrypt_members(synthetic, identity, 'before-extra')
    extra = 'blobs/ee/ee/' + 'e' * 32 + '.bin'
    assert extra not in members
    members[extra] = b'SYNTHETIC_UNREFERENCED_CIPHERTEXT'
    manifest = json.loads(members['SNAPSHOT.json'])
    manifest['files'][extra] = hashlib.sha256(members[extra]).hexdigest()
    members['SNAPSHOT.json'] = json.dumps(manifest).encode()
    republish_synthetic(synthetic, identity, members, 'after-extra')
    refuse_without_replacement(synthetic, identity, ValueError)


def test_stored_size_mismatch_must_not_replace_active(synthetic, monkeypatch):
    with closing(sqlite3.connect(synthetic / 'data/balm.db')) as con, con:
        con.execute('UPDATE blobs SET size=size+1')
    backup_says_so_itself(sorted(p.stem for p in (synthetic / 'data/blobs').rglob('*.bin')))
    identity = unchecked_backup(monkeypatch)
    with closing(sqlite3.connect(synthetic / 'data/balm.db')) as con, con:
        con.execute('UPDATE blobs SET size=size-1')
    refuse_without_replacement(synthetic, identity, ValueError)


def test_wrong_master_must_not_replace_active(synthetic, monkeypatch):
    identity = ops.backup()
    wrong = synthetic / 'wrong-master.key'
    wrong.write_bytes(os.urandom(32))
    wrong.chmod(0o400)
    monkeypatch.setenv('BALM_MASTER_KEY_FILE', '/wrong-master.key')
    refuse_without_replacement(synthetic, identity, ValueError)


def test_encrypted_plaintext_hash_mismatch_must_not_replace_active(synthetic, monkeypatch):
    from balm.core import crypto, db
    crypto.configure(str(synthetic / 'master.key'))
    db.open(synthetic / 'data/balm.db')
    con = db.get_db()
    row = con.execute('SELECT id,meta_enc FROM blobs ORDER BY id LIMIT 1').fetchone()
    bid, original = row['id'], row['meta_enc']
    key = crypto.keyring.for_user('u-synthetic-001')
    meta = key.open_json(original, 'blobmeta:' + bid)
    meta['sha256'] = '0' * 64
    with db.tx(con):
        con.execute('UPDATE blobs SET meta_enc=? WHERE id=?',
                    (key.seal_json(meta, 'blobmeta:' + bid), bid))
    db.close_all()
    backup_says_so_itself([bid])
    identity = unchecked_backup(monkeypatch)
    with closing(sqlite3.connect(synthetic / 'data/balm.db')) as con, con:
        con.execute('UPDATE blobs SET meta_enc=? WHERE id=?', (original, bid))
    refuse_without_replacement(synthetic, identity, ValueError)


def test_valid_restore_decrypts_all_real_blobs(synthetic):
    from balm.core import crypto, db
    from balm.core.blobs import BlobStore
    identity = ops.backup()
    restored = ops.restore(identity, synthetic / 'good-isolated')
    assert ops.verify(restored / 'balm.db', restored / 'audit') == 25
    expected = json.loads((synthetic / 'expected.json').read_text())
    crypto.configure(str(synthetic / 'master.key'))
    db.open(restored / 'balm.db')
    for bid, values in expected.items():
        plain = BlobStore(str(restored)).get('u-synthetic-001', bid)
        assert len(plain) == values['size']
        assert hashlib.sha256(plain).hexdigest() == values['sha256']
    db.close_all()


def test_true_empty_production_state_can_restore(tmp_path, monkeypatch):
    from balm.core import audit, crypto, db
    root = tmp_path / 'empty-synthetic-root'
    root.mkdir(mode=0o700)
    for name in ('master.key', 'backup.key'):
        fd = os.open(root / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(os.urandom(32))
    data = root / 'data'
    data.mkdir(mode=0o700)
    crypto.configure(str(root / 'master.key'))
    db.open(data / 'balm.db')
    audit.configure(str(data))
    assert db.get_db().execute('SELECT count(*) FROM users').fetchone()[0] == 0
    assert db.get_db().execute('SELECT count(*) FROM audit_log').fetchone()[0] == 0
    db.close_all()
    ops_environment(root, monkeypatch)
    identity = ops.backup()
    restored = ops.restore(identity, root / 'good-empty-isolated')
    assert ops.blob_rows(restored) == []
    assert ops.verify(restored / 'balm.db', restored / 'audit') == 0
    with closing(sqlite3.connect(restored / 'balm.db')) as con:
        assert con.execute('SELECT count(*) FROM users').fetchone()[0] == 0
    db.close_all()
