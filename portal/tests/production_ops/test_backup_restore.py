"""Offline, generated-data regression tests for the canonical operations engine."""
from contextlib import closing
import errno
import hashlib

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tarfile

import pytest
from cryptography.exceptions import InvalidTag

ROOT = Path(__file__).resolve().parents[2]
from deploy import ops
from deploy.selftest_fixture import make_synthetic_root


@pytest.fixture
def synthetic(tmp_path, monkeypatch):
    from balm.core.config import ENV_DEFAULTS
    for name, value in ENV_DEFAULTS:
        monkeypatch.setenv(name, value)
    root = tmp_path / "fake-root"
    make_synthetic_root(root)
    for name, value in dict(DESTDIR=str(root), BALM_DATA_DIR="/data", BALM_DB_PATH="/data/balm.db",
                            BALM_MASTER_KEY_FILE="/master.key", BALM_BACKUP_KEY_FILE="/backup.key",
                            BALM_BACKUP_ROOT="/staging", BACKUP_TARGET="/store",
                            BACKUP_KEEP_DAILY="7", BACKUP_KEEP_WEEKLY="4", BACKUP_KEEP_MONTHLY="6").items():
        monkeypatch.setenv(name, value)
    yield root
    from balm.core import db
    db.close_all()


def test_archive_is_complete_encrypted_and_keyless(synthetic):
    identity = ops.backup()
    source = synthetic / "store" / identity
    ops.decrypt(synthetic / "backup.key", source / "backup.enc", synthetic / "inspect.tar")
    with tarfile.open(synthetic / "inspect.tar") as tar:
        names = tar.getnames()
        assert "balm.db" in names
        assert any(n.startswith("audit/audit-") for n in names)
        assert len([n for n in names if n.startswith("blobs/")]) == 2
        assert not any("key" in n or n.endswith(("-wal", "-shm")) for n in names)
    for path in (synthetic / "staging", source, synthetic / "store"):
        assert path.stat().st_mode & 0o777 == 0o700
    assert source.joinpath("backup.enc").stat().st_mode & 0o777 == 0o600
    assert not list((synthetic / "staging").glob("backup-*"))


def test_mounted_store_publication_never_renames_across_filesystems(synthetic, monkeypatch):
    original = os.rename
    target = synthetic / "store"

    def separate_filesystems(source, destination):
        source, destination = Path(source), Path(destination)
        if destination.parent == target and not source.is_relative_to(target):
            raise OSError(errno.EXDEV, "synthetic separate mounted filesystem")
        return original(source, destination)

    monkeypatch.setattr(ops.os, "rename", separate_filesystems)
    identity = ops.backup()
    assert (target / identity / "backup.enc").is_file()
    assert not list(target.glob(".publish-*"))


def test_old_snapshot_survives_new_blob_deletion(synthetic):
    from balm.core import audit, crypto, db
    from balm.core.blobs import BlobStore
    first = ops.backup()
    expected = json.loads((synthetic / "expected.json").read_text())
    crypto.configure(str(synthetic / "master.key"))
    db.open(synthetic / "data/balm.db")
    bid = next(iter(expected))
    BlobStore(str(synthetic / "data")).delete("u-synthetic-001", bid)
    audit.record(None, "fixture.deleted")
    db.close_all()
    second = ops.backup()
    assert first != second
    restored = ops.restore(first, synthetic / "old-restore")
    assert len(ops.blob_rows(restored)) == 2
    crypto.configure(str(synthetic / "master.key"))
    db.open(restored / "balm.db")
    plaintext = BlobStore(str(restored)).get("u-synthetic-001", bid)
    assert hashlib.sha256(plaintext).hexdigest() == expected[bid]["sha256"]
    db.close_all()


def test_snapshot_includes_committed_wal_without_touching_source_wal(synthetic):
    source = synthetic / "data/balm.db"
    with closing(sqlite3.connect(source)) as db:
        assert db.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        db.execute("PRAGMA wal_autocheckpoint=0")
        db.execute("CREATE TABLE synthetic_wal_probe(value TEXT)")
        db.execute("INSERT INTO synthetic_wal_probe VALUES('synthetic-committed-wal')")
        db.commit()
        wal = Path(str(source) + "-wal")
        before = ops.sha(wal)
        identity = ops.backup()
        assert ops.sha(wal) == before
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        restored = ops.restore(identity, synthetic / "wal-restore")
        with closing(sqlite3.connect(restored / "balm.db")) as restored_db:
            assert restored_db.execute("SELECT value FROM synthetic_wal_probe").fetchone()[0] == "synthetic-committed-wal"


def test_missing_or_tampered_mirror_never_publishes(synthetic):
    mirror = next((synthetic / "data/audit").glob("*.jsonl"))
    mirror.write_text(mirror.read_text().replace("fixture.created", "tampered.mutant", 1))
    with pytest.raises(ops.AuditError):
        ops.backup()
    assert not list((synthetic / "store").iterdir())
    assert not list((synthetic / "staging").glob("backup-*"))


def test_ciphertext_tamper_rejected_even_with_recomputed_public_checksum(synthetic):
    identity = ops.backup()
    bundle = synthetic / "store" / identity
    encrypted = bundle / "backup.enc"
    data = bytearray(encrypted.read_bytes())
    data[48] ^= 1
    encrypted.write_bytes(data)
    manifest = json.loads((bundle / "manifest.json").read_text())
    manifest["sha256"] = ops.sha(encrypted)
    (bundle / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(InvalidTag):
        ops.restore(identity, synthetic / "bad-restore")
    assert not (synthetic / "bad-restore").exists()
    assert not list((synthetic / "staging").glob("restore-*"))


def test_wrong_backup_key_and_unsafe_staging_fail_closed(synthetic):
    identity = ops.backup()
    key = synthetic / "backup.key"
    key.chmod(0o600)
    key.write_bytes(os.urandom(32))
    key.chmod(0o400)
    with pytest.raises(InvalidTag):
        ops.restore(identity, synthetic / "wrong-key")
    (synthetic / "staging").chmod(0o755)
    with pytest.raises(ValueError, match="0700"):
        ops.backup()


def test_separate_key_inode_and_missing_blob_guards(synthetic, monkeypatch):
    monkeypatch.setenv("BALM_BACKUP_KEY_FILE", "/master.key")
    with pytest.raises(ValueError, match="separate"):
        ops.backup()
    monkeypatch.setenv("BALM_BACKUP_KEY_FILE", "/backup.key")
    gone = next((synthetic / "data/blobs").rglob("*.bin"))
    gone.unlink()
    # Until the S11 fix (bug scan 2026-11-22) one missing stored file stopped
    # the backup of everything: no snapshot at all, every night. Now the
    # snapshot of what is there is written, the missing file is recorded in
    # it, and the run still ends non-zero.
    with pytest.raises(ops.BackupIncomplete, match="missing or damaged") as stopped:
        ops.backup()
    assert [p.name for p in (synthetic / "store").iterdir()] == [stopped.value.snapshot]
    ops.decrypt(synthetic / "backup.key", synthetic / "store" / stopped.value.snapshot / "backup.enc", synthetic / "inspect.tar")
    with tarfile.open(synthetic / "inspect.tar") as tar:
        assert json.loads(tar.extractfile("SNAPSHOT.json").read())["damaged"] == {gone.stem: "missing"}
        assert len([n for n in tar.getnames() if n.startswith("blobs/")]) == 1


def test_production_restore_preserves_entire_old_data_and_wal(synthetic):
    identity = ops.backup()
    source = synthetic / "data/balm.db"
    with closing(sqlite3.connect(source)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA wal_autocheckpoint=0")
        db.execute("CREATE TABLE synthetic_old_state(value TEXT)")
        db.execute("INSERT INTO synthetic_old_state VALUES('synthetic-after-backup')")
        db.commit()
        ops.restore(identity, None, confirm=True)
        # kept inside root-only staging (not beside the data directory), under
        # a dated name, so the next backup can remove it when its time is up
        assert not list(synthetic.glob("data.pre-restore-*"))
        old = next((synthetic / "staging").glob("pre-restore-*"))
        assert ops.PRE_RESTORE.fullmatch(old.name).group(1)
        with closing(sqlite3.connect(old / "balm.db")) as previous:
            assert previous.execute("SELECT value FROM synthetic_old_state").fetchone()[0] == "synthetic-after-backup"
    assert len(ops.blob_rows(synthetic / "data")) == 2
    assert ops.verify(synthetic / "data/balm.db", synthetic / "data/audit") == 25


def test_restore_refuses_unconfirmed_or_existing_destination(synthetic):
    identity = ops.backup()
    with pytest.raises(ValueError, match="confirm"):
        ops.restore(identity, None)
    with pytest.raises(ValueError, match="exist"):
        ops.restore(identity, synthetic / "data")


def test_canonical_strict_drill_uses_real_app_and_kills_real_mutant(tmp_path):
    env = {**os.environ, "BALM_PYTHON": sys.executable,
           "TMPDIR": str(tmp_path), "PYTHONDONTWRITEBYTECODE": "1"}
    for name in ("DESTDIR", "BALM_ENV_OVERRIDE_FILE", "PYTHONPATH"):
        env.pop(name, None)
    result = subprocess.run(["bash", "deploy/restore-drill.sh", "--selftest", "--strict"],
                            cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
    for text in ("app audit-verify ok=true", "real blob-verify decrypts=2", "real ASGI app", "audit mutant killed", "DRILL PASS"):
        assert text in result.stdout
    assert not list(tmp_path.glob("balm-drill-*"))


def test_legacy_preflight_adapter_runs_real_drills_without_auth_claim(tmp_path):
    env = {**os.environ, "BALM_PYTHON": sys.executable,
           "TMPDIR": str(tmp_path), "PYTHONDONTWRITEBYTECODE": "1"}
    for name in ("DESTDIR", "BALM_ENV_OVERRIDE_FILE", "PYTHONPATH"):
        env.pop(name, None)
    result = subprocess.run(["bash", "deploy/preflight.sh", "--e2e"], cwd=ROOT, env=env,
                            capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.count("DRILL PASS:") == 2
    assert "not auth-flow acceptance" in result.stdout
    assert "PASS=1 FAIL=0 SKIP=0" in result.stdout
    assert not list(tmp_path.glob("balm-drill-*"))
