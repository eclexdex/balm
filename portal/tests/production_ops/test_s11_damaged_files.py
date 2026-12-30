"""Bug scan 2026-11-22, S11 (operator side). Offline, generated data only.

Before: a stored file that was damaged on disk was copied into every nightly
snapshot unchecked, the backup said OK, and every restore of those snapshots
was refused for every account with no way round it. And a backup that had
stopped was noticed by nobody: the health probe did not look.

Now:
- a backup verifies every stored file it copies, with the check a restore
  uses; what fails is recorded in the snapshot (ids and fixed codes), the
  snapshot of everything else is written, the run says so and ends non-zero;
- a restore installs everything that verifies. Damage the snapshot recorded
  never stops it; damage it did not record refuses unless the operator passes
  --without-damaged-files. Nothing is left out silently;
- the health probe fails when the newest snapshot is too old or the last
  backup run failed.
"""
from contextlib import closing
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tarfile
from datetime import datetime, timedelta, timezone

import pytest

ROOT = Path(__file__).resolve().parents[2]
from deploy import ops
from deploy.selftest_fixture import make_synthetic_root

FIRST = "u-synthetic-001"      # the fixture's account: two stored files
SECOND = "u_5eC0nd0000000002"  # a second account: one stored file
SECRET_NAME = "synthetic-fixture"            # the name hint of the fixture's files
SECOND_TEXT = b"SYNTHETIC SECOND ACCOUNT STORED FILE"


@pytest.fixture
def synthetic(tmp_path, monkeypatch):
    from balm.core import audit, crypto, db
    from balm.core.blobs import BlobStore
    from balm.core.config import ENV_DEFAULTS
    for name, value in ENV_DEFAULTS:
        monkeypatch.setenv(name, value)
    root = tmp_path / "fake-root"
    make_synthetic_root(root)
    crypto.configure(str(root / "master.key"))
    db.open(root / "data/balm.db")
    audit.configure(str(root / "data"))
    db.get_db().execute("INSERT INTO users(id,email,display_name,role,password_hash,created) VALUES(?,?,?,?,?,?)",
                        (SECOND, "member2@synthetic.test", "Test Member Two", "member", "not-a-login-hash", db.now_iso()))
    BlobStore(str(root / "data")).put(SECOND, "labs", SECOND_TEXT, mime="text/plain", name_hint="second-synthetic")
    audit.record(None, "fixture.second", subject_user_id=SECOND)
    db.close_all()
    for name, value in dict(DESTDIR=str(root), BALM_DATA_DIR="/data", BALM_DB_PATH="/data/balm.db",
                            BALM_MASTER_KEY_FILE="/master.key", BALM_BACKUP_KEY_FILE="/backup.key",
                            BALM_BACKUP_ROOT="/staging", BACKUP_TARGET="/store", BALM_ENV="prod",
                            BACKUP_KEEP_DAILY="99", BACKUP_KEEP_WEEKLY="4", BACKUP_KEEP_MONTHLY="6").items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("BALM_BACKUP_MAX_AGE_HOURS", raising=False)
    yield root
    db.close_all()


def blob_file(data, bid):
    return data / "blobs" / bid[:2] / bid[2:4] / (bid + ".bin")


def blobs_of(root, user):
    with closing(sqlite3.connect(root / "data/balm.db")) as con:
        return [row[0] for row in con.execute("SELECT id FROM blobs WHERE user_id=? ORDER BY id", (user,))]


def manifest_of(root, identity):
    plain = root / ("inspect-" + identity + ".tar")
    ops.decrypt(root / "backup.key", root / "store" / identity / "backup.enc", plain)
    with tarfile.open(plain) as tar:
        names = tar.getnames()
        manifest = json.loads(tar.extractfile("SNAPSHOT.json").read())
    plain.unlink()
    return manifest, names


def status_of(root):
    return json.loads((root / "staging" / ops.STATUS).read_text())


def read_plain(root, data, user, bid):
    from balm.core import crypto, db
    from balm.core.blobs import BlobStore
    crypto.configure(str(root / "master.key"))
    db.open(data / "balm.db")
    try:
        return BlobStore(str(data)).get(user, bid)
    finally:
        db.close_all()


def old_release_backup(monkeypatch):
    """A snapshot as the release before this fix wrote it: files copied with
    no check, nothing recorded."""
    with monkeypatch.context() as patch:
        patch.setattr(ops, "check_blobs", lambda data: {})
        return ops.backup()


# What can happen to a stored file on disk. Each changes one file of FIRST.
def cut_short(path):
    with path.open("r+b") as f:
        f.truncate(path.stat().st_size // 2)


def last_byte_changed(path):
    data = bytearray(path.read_bytes())
    data[-1] ^= 1
    path.write_bytes(data)


def first_byte_changed(path):
    data = bytearray(path.read_bytes())
    data[0] ^= 0xFF
    path.write_bytes(data)


def zero_filled(path):
    path.write_bytes(bytes(path.stat().st_size))


def emptied(path):
    path.write_bytes(b"")


def grown(path):
    path.write_bytes(path.read_bytes() + b"\0" * 16)


def removed(path):
    path.unlink()


DAMAGE = {"cut_short": (cut_short, "damaged"), "last_byte_changed": (last_byte_changed, "damaged"),
          "first_byte_changed": (first_byte_changed, "damaged"), "zero_filled": (zero_filled, "damaged"),
          "emptied": (emptied, "damaged"), "grown": (grown, "damaged"), "removed": (removed, "missing")}


# ================================================================== backup
@pytest.mark.parametrize("kind", sorted(DAMAGE))
def test_what_a_backup_accepts_a_restore_accepts_whatever_happened_to_one_file(synthetic, capsys, kind):
    """The class of the bug, not one example: for every kind of damage the
    backup must say so itself, and its snapshot must restore without help."""
    harm, code = DAMAGE[kind]
    victim, other = blobs_of(synthetic, FIRST)
    harm(blob_file(synthetic / "data", victim))
    with pytest.raises(ops.BackupIncomplete) as stopped:
        ops.backup()
    out = capsys.readouterr().out
    identity = stopped.value.snapshot
    # the snapshot of everything that is sound was still written ...
    assert (synthetic / "store" / identity / "backup.enc").is_file()
    assert f"backup snapshot={identity} " in out
    # ... one plain line says how many, and nothing of a file's name or content
    line = [text for text in out.splitlines() if text.startswith("BACKUP INCOMPLETE")]
    assert len(line) == 1 and "1 of 3 stored files (1 account)" in line[0]
    # ... and the snapshot records which file, by id and a fixed code only
    manifest, names = manifest_of(synthetic, identity)
    assert manifest["damaged"] == {victim: code}
    assert manifest["blobs"] == 3
    assert status_of(synthetic)["state"] == "failed" and status_of(synthetic)["reason"] == "damaged_files"
    assert status_of(synthetic)["damaged"] == {victim: code}
    for text in (out, json.dumps(manifest["damaged"]), (synthetic / "staging" / ops.STATUS).read_text()):
        assert SECRET_NAME not in text and "second-synthetic" not in text
    # a restore of that snapshot is NOT refused: every other file comes back
    restored = ops.restore(identity, synthetic / "side")
    out = capsys.readouterr().out
    assert "RESTORED WITH LOSS: 1 stored file of 1 account is MISSING" in out
    assert "1 recorded as damaged when the snapshot was taken, 0 found damaged now" in out
    assert not blob_file(restored, victim).exists(), "what did not verify is never installed"
    assert ops.missing_files(restored) == {victim: code}
    assert len(read_plain(synthetic, restored, FIRST, other)) > 2000
    assert read_plain(synthetic, restored, SECOND, blobs_of(synthetic, SECOND)[0]) == SECOND_TEXT
    ops.app_blobs(restored)        # the copy is consistent with its own marker


def test_a_healthy_store_backs_up_clean_and_its_snapshot_is_what_the_last_release_wrote(synthetic, capsys):
    identity = ops.backup()
    out = capsys.readouterr().out
    assert "INCOMPLETE" not in out and "NOT VERIFIED" not in out
    manifest, _names = manifest_of(synthetic, identity)
    # no new key: the release before this one reads it, and reads nothing new into it
    assert sorted(manifest) == ["audit_rows", "blobs", "files", "format", "snapshot"] and manifest["format"] == 2
    run = status_of(synthetic)
    assert run["state"] == "ok" and run["snapshot"] == identity and run["damaged"] == {} and run["verified"] is True
    restored = ops.restore(identity, synthetic / "side")
    assert not (restored / ops.MISSING).exists()
    assert "WITH LOSS" not in capsys.readouterr().out


def test_backup_and_restore_use_one_and_the_same_check(synthetic, monkeypatch):
    """A second, different verifier on one side is how the two came to
    disagree. Both must go through check_blobs."""
    seen = []
    real = ops.check_blobs

    def spy(data):
        seen.append(Path(data).name)
        return real(data)

    monkeypatch.setattr(ops, "check_blobs", spy)
    identity = ops.backup()
    assert seen == ["payload"], "the backup verifies the copies that go into the snapshot"
    ops.restore(identity, synthetic / "side")
    assert seen[1] == "data", "the restore verifies what it unpacked, before anything is installed"
    source = (ROOT / "deploy/ops.py").read_text()
    restore_body = source.split("\ndef restore(", 1)[1].split("\ndef drill(", 1)[0]
    backup_body = source.split("\ndef _backup(", 1)[1].split("\ndef prune(", 1)[0]
    assert "check_blobs(payload)" in restore_body and "check_blobs(payload)" in backup_body
    assert "blob-verify" not in restore_body and "blob-verify" not in backup_body


def test_the_bytes_of_a_damaged_file_stay_in_the_snapshot(synthetic):
    """A backup discards nothing on a verdict: the copy is in the encrypted
    archive (it is never installed), a file that is not there cannot be."""
    victim, gone = blobs_of(synthetic, FIRST)
    cut_short(blob_file(synthetic / "data", victim))
    removed(blob_file(synthetic / "data", gone))
    with pytest.raises(ops.BackupIncomplete) as stopped:
        ops.backup()
    manifest, names = manifest_of(synthetic, stopped.value.snapshot)
    assert manifest["damaged"] == {victim: "damaged", gone: "missing"}
    held = {Path(name).stem for name in names if name.startswith("blobs/")}
    assert victim in held and gone not in held and len(held) == 2


def test_a_kind_of_stored_file_nobody_listed_and_a_large_one_verify(synthetic):
    """No list of kinds anywhere in the check (another card may add one), and
    a file is read in pieces: its size does not matter."""
    from balm.core import crypto, db
    from balm.core.blobs import BlobStore
    crypto.configure(str(synthetic / "master.key"))
    db.open(synthetic / "data/balm.db")
    big = os.urandom(5 * 1024 * 1024 + 17)
    ref = BlobStore(str(synthetic / "data")).put(SECOND, "a_kind_added_next_year", big, mime="application/zip")
    empty = BlobStore(str(synthetic / "data")).put(SECOND, "another.new-kind", b"", mime="text/plain")
    db.close_all()
    assert ops.check_blobs(synthetic / "data") == {}
    identity = ops.backup()
    restored = ops.restore(identity, synthetic / "side")
    assert hashlib.sha256(read_plain(synthetic, restored, SECOND, ref.id)).digest() == hashlib.sha256(big).digest()
    assert read_plain(synthetic, restored, SECOND, empty.id) == b""
    # and one changed byte in the middle of the large file is found
    data = bytearray(blob_file(synthetic / "data", ref.id).read_bytes())
    data[3 * 1024 * 1024] ^= 1
    blob_file(synthetic / "data", ref.id).write_bytes(data)
    assert ops.check_blobs(synthetic / "data") == {ref.id: "damaged"}


def test_a_disabled_account_does_not_make_every_snapshot_unrestorable(synthetic, capsys):
    """Found on the way: the application's reader refuses a disabled account,
    so one disabled account with a stored file made every restore refuse."""
    with closing(sqlite3.connect(synthetic / "data/balm.db")) as con, con:
        con.execute("UPDATE users SET disabled=1 WHERE id=?", (SECOND,))
    assert ops.check_blobs(synthetic / "data") == {}
    identity = ops.backup()
    restored = ops.restore(identity, synthetic / "side")
    assert blob_file(restored, blobs_of(synthetic, SECOND)[0]).is_file()
    assert not (restored / ops.MISSING).exists()
    # the drill reads the active account's files with the application itself
    # and says which it left to the restore's own check
    assert ops.drill(argparse.Namespace(selftest=False, stamp=identity, strict=True)) == 0
    out = capsys.readouterr().out
    assert "real blob-verify decrypts=2" in out and "1 more stored file of disabled accounts" in out
    assert "DRILL PASS" in out


def test_when_the_files_cannot_be_checked_the_snapshot_is_still_written_and_the_run_fails(synthetic, monkeypatch, capsys):
    """The check needs the master key. If this service cannot use it, that
    must not stop backups, and must not pass for a verified backup either."""
    wrong = synthetic / "other-master.key"
    wrong.write_bytes(os.urandom(32))
    wrong.chmod(0o400)
    monkeypatch.setenv("BALM_MASTER_KEY_FILE", "/other-master.key")
    with pytest.raises(ValueError, match="master key does not open"):
        ops.check_blobs(synthetic / "data")
    with pytest.raises(ops.BackupIncomplete) as stopped:
        ops.backup()
    out = capsys.readouterr().out
    assert "BACKUP NOT VERIFIED" in out and "INCOMPLETE" not in out
    run = status_of(synthetic)
    assert run["state"] == "failed" and run["reason"] == "not_verified" and run["verified"] is False
    manifest, _names = manifest_of(synthetic, stopped.value.snapshot)
    assert "damaged" not in manifest, "nothing is recorded as damaged that was not found damaged"
    # the wrong key at restore time is not "damaged files": no option gets past it
    for option in (False, True):
        with pytest.raises(ValueError, match="master key does not open"):
            ops.restore(stopped.value.snapshot, synthetic / f"side-{option}", without_damaged=option)
        assert not (synthetic / f"side-{option}").exists()
    monkeypatch.setenv("BALM_MASTER_KEY_FILE", "/master.key")
    restored = ops.restore(stopped.value.snapshot, synthetic / "side")
    assert not (restored / ops.MISSING).exists()


def test_a_file_the_disk_will_not_give_and_a_row_whose_key_is_damaged_are_recorded_too(synthetic, capsys):
    if os.geteuid() == 0:
        pytest.skip("root reads a file whatever its mode")
    unreadable, keyless = blobs_of(synthetic, FIRST)
    locked = blob_file(synthetic / "data", unreadable)
    locked.chmod(0o000)                                              # stands for an input/output error
    try:
        _the_unreadable_file_and_the_damaged_key_are_recorded(synthetic, capsys, unreadable, keyless)
    finally:
        # readable again: a file nobody can open, left in the temp folder, fails any later
        # test that reads through that folder (tests/lanes/genomics/test_production_data.py did)
        locked.chmod(0o600)


def _the_unreadable_file_and_the_damaged_key_are_recorded(synthetic, capsys, unreadable, keyless):
    with closing(sqlite3.connect(synthetic / "data/balm.db")) as con, con:
        sealed = bytearray(con.execute("SELECT dek_wrapped FROM blobs WHERE id=?", (keyless,)).fetchone()[0])
        sealed[20] ^= 1                                               # the row's own key no longer opens
        con.execute("UPDATE blobs SET dek_wrapped=? WHERE id=?", (bytes(sealed), keyless))
    with pytest.raises(ops.BackupIncomplete) as stopped:
        ops.backup()
    assert "2 of 3 stored files (1 account)" in capsys.readouterr().out
    manifest, names = manifest_of(synthetic, stopped.value.snapshot)
    assert manifest["damaged"] == {unreadable: "unreadable", keyless: "nokey"}
    # what could not be read is not in the archive; what could be copied is
    assert {Path(name).stem for name in names if name.startswith("blobs/")} == {keyless, blobs_of(synthetic, SECOND)[0]}
    restored = ops.restore(stopped.value.snapshot, synthetic / "side")
    assert ops.missing_files(restored) == {unreadable: "unreadable", keyless: "nokey"}
    assert read_plain(synthetic, restored, SECOND, blobs_of(synthetic, SECOND)[0]) == SECOND_TEXT
    assert "RESTORED WITH LOSS: 2 stored files of 1 account are MISSING" in capsys.readouterr().out


def test_copying_a_stored_file_tells_damage_from_a_backup_that_cannot_write(synthetic, tmp_path):
    source = blob_file(synthetic / "data", blobs_of(synthetic, FIRST)[0])
    assert ops.copy_blob(source, tmp_path / "a/b/copy.bin") is None
    assert (tmp_path / "a/b/copy.bin").read_bytes() == source.read_bytes()
    assert ops.copy_blob(source.with_name("0" * 32 + ".bin"), tmp_path / "c/copy.bin") == "missing"
    assert not (tmp_path / "c/copy.bin").exists()
    # the copy cannot be written (it exists): that is the backup's failure, not the file's
    with pytest.raises(OSError):
        ops.copy_blob(source, tmp_path / "a/b/copy.bin")
    # a symlink in the store is refused outright, as before
    link = source.with_name("f" * 32 + ".bin")
    link.symlink_to(source)
    with pytest.raises(ValueError, match="unsafe"):
        ops.copy_blob(link, tmp_path / "d/copy.bin")


def test_the_check_reads_only_and_says_ids_and_fixed_words_only(synthetic):
    data = synthetic / "data"
    victim = blobs_of(synthetic, FIRST)[0]
    cut_short(blob_file(data, victim))
    before = {p.relative_to(data).as_posix(): (p.stat().st_size, p.stat().st_mtime_ns) for p in data.rglob("*") if p.is_file()}
    env = {**os.environ, "BALM_MASTER_KEY_FILE": str(synthetic / "master.key"), "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("PYTHONPATH", None)
    result = subprocess.run([sys.executable, str(ROOT / "deploy/ops.py"), "blob-check", str(data)],
                            capture_output=True, text=True, env=env, cwd=ROOT, timeout=120)
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert lines[0] == "keys 2 2" and lines[-1] == "done 3"
    assert sorted(lines[1:-1]) == sorted(f"{bid} {'damaged' if bid == victim else 'ok'}"
                                         for bid in blobs_of(synthetic, FIRST) + blobs_of(synthetic, SECOND))
    after = {p.relative_to(data).as_posix(): (p.stat().st_size, p.stat().st_mtime_ns) for p in data.rglob("*") if p.is_file()}
    assert after == before, "no file of the data directory is written, created or removed"


# ================================================================= restore
def refused_and_nothing_replaced(root, identity, **options):
    data = root / "data"
    before = {p.relative_to(data).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
              for p in sorted(data.rglob("*")) if p.is_file()}
    inode = data.stat().st_ino
    with pytest.raises(ValueError, match="did not record"):
        ops.restore(identity, None, confirm=True, **options)
    assert data.stat().st_ino == inode
    assert {p.relative_to(data).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(data.rglob("*")) if p.is_file()} == before
    assert not list((root / "staging").glob("restore-*")) and not list((root / "staging").glob("pre-restore-*"))


def test_a_snapshot_of_the_last_release_with_a_damaged_file_refuses_by_default_and_restores_the_rest_when_told(
        synthetic, monkeypatch, capsys):
    victim, other = blobs_of(synthetic, FIRST)
    healthy = blob_file(synthetic / "data", victim).read_bytes()
    cut_short(blob_file(synthetic / "data", victim))
    identity = old_release_backup(monkeypatch)
    assert "damaged" not in manifest_of(synthetic, identity)[0]
    blob_file(synthetic / "data", victim).write_bytes(healthy)   # the live store is fine again
    capsys.readouterr()
    # by default: refused, in plain words with the count, nothing replaced
    refused_and_nothing_replaced(synthetic, identity)
    err = capsys.readouterr().err
    assert "RESTORE REFUSED: 1 stored file of 1 account in this snapshot is damaged" in err
    assert "--without-damaged-files" in err and "of 3 stored files in all" in err
    # with the named option: everything else is restored, and it says so loudly
    ops.restore(identity, None, confirm=True, without_damaged=True)
    out = capsys.readouterr().out
    assert "RESTORED WITH LOSS: 1 stored file of 1 account is MISSING" in out
    assert "0 recorded as damaged when the snapshot was taken, 1 found damaged now" in out
    data = synthetic / "data"
    assert ops.missing_files(data) == {victim: "damaged"} and not blob_file(data, victim).exists()
    assert len(read_plain(synthetic, data, FIRST, other)) > 2000
    assert read_plain(synthetic, data, SECOND, blobs_of(synthetic, SECOND)[0]) == SECOND_TEXT
    assert ops.verify(data / "balm.db", data / "audit") == 26
    # the data directory it replaced is kept, damaged-file-free live copy included
    kept = next((synthetic / "staging").glob("pre-restore-*"))
    assert blob_file(kept, victim).read_bytes() == healthy


def test_a_healthy_snapshot_of_the_last_release_still_restores(synthetic, monkeypatch):
    identity = old_release_backup(monkeypatch)
    (synthetic / "staging" / ops.STATUS).unlink()     # that release left no record of its runs either
    restored = ops.restore(identity, synthetic / "side")
    assert not (restored / ops.MISSING).exists() and len(ops.blob_rows(restored)) == 3
    ops.app_blobs(restored)


def test_the_next_backup_after_a_restore_with_loss_says_so_again(synthetic, monkeypatch, capsys):
    """The rows of the files that are gone stay: nothing forgets them."""
    victim = blobs_of(synthetic, FIRST)[0]
    cut_short(blob_file(synthetic / "data", victim))
    with pytest.raises(ops.BackupIncomplete) as stopped:
        ops.backup()
    ops.restore(stopped.value.snapshot, None, confirm=True)
    capsys.readouterr()
    with pytest.raises(ops.BackupIncomplete) as again:
        ops.backup()
    assert manifest_of(synthetic, again.value.snapshot)[0]["damaged"] == {victim: "missing"}
    assert "1 of 3 stored files (1 account)" in capsys.readouterr().out


def republish(root, identity, change):
    """Rewrite a snapshot's inner manifest (the operator's key is needed for
    this: it stands for a snapshot written by something other than this kit)."""
    plain = root / "republish.tar"
    bundle = root / "store" / identity
    ops.decrypt(root / "backup.key", bundle / "backup.enc", plain)
    work = root / "republish"
    with tarfile.open(plain) as tar:
        tar.extractall(work, filter="data")
    manifest = json.loads((work / "SNAPSHOT.json").read_text())
    change(manifest, work)
    (work / "SNAPSHOT.json").write_text(json.dumps(manifest))
    plain.unlink()
    with tarfile.open(plain, "w") as tar:
        for item in sorted(work.rglob("*")):
            if item.is_file():
                tar.add(item, arcname=item.relative_to(work).as_posix(), recursive=False)
    (bundle / "backup.enc").unlink()
    ops.encrypt(root / "backup.key", plain, bundle / "backup.enc")
    (bundle / "manifest.json").write_text(json.dumps(
        {"format": 2, "snapshot": identity, "sha256": ops.sha(bundle / "backup.enc")}))
    shutil.rmtree(work)
    plain.unlink()


@pytest.mark.parametrize("case", ["file_absent_without_a_record", "record_names_no_row", "unknown_code",
                                  "record_is_a_list", "file_without_a_row"])
def test_a_damage_record_cannot_be_used_to_slip_a_changed_archive_past_the_checks(synthetic, case):
    identity = ops.backup()
    victim = blobs_of(synthetic, FIRST)[0]
    name = f"blobs/{victim[:2]}/{victim[2:4]}/{victim}.bin"

    def change(manifest, work):
        if case == "file_absent_without_a_record":
            (work / name).unlink()
            manifest["files"].pop(name)
        elif case == "record_names_no_row":
            manifest["damaged"] = {"0" * 32: "missing"}
        elif case == "unknown_code":
            manifest["damaged"] = {victim: "fine really"}
        elif case == "record_is_a_list":
            manifest["damaged"] = [victim]
        else:
            extra = "blobs/ee/ee/" + "e" * 32 + ".bin"
            (work / extra).parent.mkdir(parents=True)
            (work / extra).write_bytes(b"SYNTHETIC CIPHERTEXT WITH NO ROW")
            manifest["files"][extra] = ops.sha(work / extra)
            manifest["damaged"] = {"e" * 32: "damaged"}

    republish(synthetic, identity, change)
    for option in (False, True):
        with pytest.raises(ValueError, match="coverage mismatch|unknown format"):
            ops.restore(identity, synthetic / f"side-{option}", without_damaged=option)
        assert not (synthetic / f"side-{option}").exists()


# =================================================================== drill
def test_the_drill_behaves_like_the_restore_and_a_loss_is_not_a_pass(synthetic, monkeypatch, capsys):
    victim = blobs_of(synthetic, FIRST)[0]
    healthy = blob_file(synthetic / "data", victim).read_bytes()
    cut_short(blob_file(synthetic / "data", victim))
    unrecorded = old_release_backup(monkeypatch)
    with pytest.raises(ops.BackupIncomplete) as stopped:
        ops.backup()
    recorded = stopped.value.snapshot
    blob_file(synthetic / "data", victim).write_bytes(healthy)
    staging = synthetic / "staging"
    capsys.readouterr()
    # damage the snapshot did not record: refused like a restore, and nothing left behind
    with pytest.raises(ValueError, match="did not record"):
        ops.drill(argparse.Namespace(selftest=False, stamp=unrecorded, strict=True, without_damaged_files=False))
    assert "RESTORE REFUSED" in capsys.readouterr().err and not list(staging.glob("drill-*"))
    # the same snapshot with the option, and the one that recorded its damage:
    # every check runs on what was restored, the loss is said, and it is not a pass
    for stamp, option in ((unrecorded, True), (recorded, False)):
        lost = ops.drill(argparse.Namespace(selftest=False, stamp=stamp, strict=True, without_damaged_files=option))
        out = capsys.readouterr().out
        assert lost == 1
        assert "RESTORED WITH LOSS: 1 stored file of 1 account is MISSING" in out
        assert "DRILL: THE SNAPSHOT RESTORES, WITH LOSS: 1 stored file is missing" in out
        assert "DRILL PASS" not in out
        assert "real blob-verify decrypts=2" in out and "audit mutant killed" in out
        assert not list(staging.glob("drill-*")) and not list(staging.glob("restore-*"))
    # as a command: non-zero
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("PYTHONPATH", None)
    result = subprocess.run([sys.executable, str(ROOT / "deploy/ops.py"), "drill", "--stamp", recorded, "--strict"],
                            cwd=ROOT, env=env, capture_output=True, text=True, timeout=180)
    assert result.returncode == 1 and "DRILL NOT PASSED" in result.stderr, result.stdout + result.stderr
    assert "DRILL PASS" not in result.stdout


def test_as_commands_the_backup_ends_non_zero_and_restore_takes_the_named_option(synthetic, monkeypatch):
    victim = blobs_of(synthetic, FIRST)[0]
    cut_short(blob_file(synthetic / "data", victim))
    unrecorded = old_release_backup(monkeypatch)
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("PYTHONPATH", None)

    def run(*argv):
        return subprocess.run([sys.executable, str(ROOT / "deploy/ops.py"), *argv], cwd=ROOT, env=env,
                              capture_output=True, text=True, timeout=180)

    backup = run("backup")
    assert backup.returncode == 1, backup.stdout + backup.stderr
    assert "BACKUP INCOMPLETE: 1 of 3 stored files (1 account)" in backup.stdout
    assert "BACKUP ENDED WITH ERRORS" in backup.stderr and "no unverified restore installed" not in backup.stderr
    refused = run("restore", unrecorded, "--to", str(synthetic / "side"))
    assert refused.returncode == 1 and "RESTORE REFUSED" in refused.stderr and not (synthetic / "side").exists()
    told = run("restore", unrecorded, "--to", str(synthetic / "side"), "--without-damaged-files")
    assert told.returncode == 0, told.stdout + told.stderr
    assert "RESTORED WITH LOSS" in told.stdout and (synthetic / "side" / ops.MISSING).is_file()


# ============================================================ health probe
def status_lines(capsys):
    failed = ops.backup_status()
    return failed, capsys.readouterr().out


def age_newest_snapshot(root, hours):
    newest = sorted(p for p in (root / "store").iterdir() if ops.SNAPSHOT.fullmatch(p.name))[-1]
    then = datetime.now(timezone.utc) - timedelta(hours=hours)
    newest.rename(newest.with_name(then.strftime("%Y%m%dT%H%M%SZ") + newest.name[16:]))


def test_the_health_probe_notices_that_backups_have_stopped(synthetic, capsys, monkeypatch):
    # the store folder is not even there, then there but empty: never backed up
    failed, out = status_lines(capsys)
    assert failed == 1 and "FAIL the backup store cannot be read" in out
    (synthetic / "store").mkdir(mode=0o700)
    failed, out = status_lines(capsys)
    assert failed == 1 and "FAIL there is no backup snapshot yet" in out
    # a good run
    ops.backup()
    capsys.readouterr()
    failed, out = status_lines(capsys)
    assert failed == 0 and out.count("OK   ") == 2 and "FAIL" not in out
    assert "the newest backup snapshot is 0 minutes old" in out and "the last backup run ended well" in out
    # a day goes by without one: 25 hours is still inside the limit, 27 is not
    age_newest_snapshot(synthetic, 25)
    assert status_lines(capsys)[0] == 0
    age_newest_snapshot(synthetic, 27)
    failed, out = status_lines(capsys)
    assert failed == 1 and "FAIL the newest backup snapshot is 27 hours old (the limit is 26 hours): backups have stopped" in out
    monkeypatch.setenv("BALM_BACKUP_MAX_AGE_HOURS", "48")
    assert status_lines(capsys)[0] == 0
    monkeypatch.setenv("BALM_BACKUP_MAX_AGE_HOURS", "0")
    with pytest.raises(ValueError):
        ops.backup_status()
    # the store is not there (not mounted)
    monkeypatch.delenv("BALM_BACKUP_MAX_AGE_HOURS")
    monkeypatch.setenv("BACKUP_TARGET", "/not-mounted")
    failed, out = status_lines(capsys)
    assert failed == 1 and "FAIL the backup store cannot be read" in out


def test_the_health_probe_says_why_the_last_backup_run_failed(synthetic, capsys):
    # a damaged stored file: a fresh snapshot exists, and the probe still fails
    victim = blobs_of(synthetic, FIRST)[0]
    healthy = blob_file(synthetic / "data", victim).read_bytes()
    cut_short(blob_file(synthetic / "data", victim))
    with pytest.raises(ops.BackupIncomplete):
        ops.backup()
    capsys.readouterr()
    failed, out = status_lines(capsys)
    assert failed == 1 and "OK   the newest backup snapshot is" in out
    assert "FAIL the last backup run failed" in out and "1 of 3 stored files (1 account) are missing or damaged on disk" in out
    blob_file(synthetic / "data", victim).write_bytes(healthy)
    # the audit mirror and the database disagree: no snapshot, and the way out is named
    mirror = next((synthetic / "data/audit").glob("*.jsonl"))
    lines = mirror.read_text().splitlines()
    mirror.write_text("\n".join(lines[:-1]) + "\n")
    with pytest.raises(ops.AuditError):
        ops.backup()
    assert "BACKUP REFUSED: the audit trail's mirror files and the database do not agree" in capsys.readouterr().err
    assert status_of(synthetic)["reason"] == "mirror" and status_of(synthetic)["snapshot"] is None
    failed, out = status_lines(capsys)
    assert failed == 1 and "the audit mirror and the database do not agree" in out and "ops.py mirror-repair" in out
    mirror.write_text("\n".join(lines) + "\n")
    # and a run that ends well clears it
    ops.backup()
    capsys.readouterr()
    assert status_lines(capsys)[0] == 0


def test_a_backup_that_was_killed_or_never_finished_is_noticed(synthetic, capsys):
    ops.backup()
    staging = synthetic / "staging"
    started = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    ops.note_run(staging, state="running", started=started, snapshot=None)
    capsys.readouterr()
    failed, out = status_lines(capsys)
    assert failed == 0 and "a backup is running" in out
    # backup.sh sweeps when its worker dies; the sweep holds the lock, so a
    # run still marked as running is one that was killed
    ops.sweep()
    capsys.readouterr()
    assert status_of(synthetic)["state"] == "failed" and status_of(synthetic)["reason"] == "killed"
    failed, out = status_lines(capsys)
    assert failed == 1 and "FAIL the last backup run failed" in out and "killed before it finished" in out
    # no sweep came by (power cut): after three hours the probe says so itself
    long_ago = (datetime.now(timezone.utc) - timedelta(hours=4)).strftime("%Y-%m-%dT%H:%M:%SZ")
    ops.note_run(staging, state="running", started=long_ago, snapshot=None)
    failed, out = status_lines(capsys)
    assert failed == 1 and f"FAIL a backup that started at {long_ago} never finished" in out
    # a record nobody can read is a failure, not a pass
    (staging / ops.STATUS).write_text("{not json")
    failed, out = status_lines(capsys)
    assert failed == 1 and "FAIL the record of the last backup run cannot be read" in out


def test_a_backup_that_is_stopped_leaves_the_reason(synthetic):
    worker = (
        "import os, signal, sys\n"
        f"sys.path.insert(0, {str(ROOT)!r})\n"
        "from deploy import ops\n"
        "def stop_here(*a, **k):\n"
        "    os.kill(os.getpid(), signal.SIGTERM)\n"
        "ops.encrypt = stop_here\n"
        "sys.argv = ['ops.py', 'backup']\n"
        "ops.main()\n")
    result = subprocess.run([sys.executable, "-c", worker], capture_output=True, text=True, timeout=120,
                            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    assert result.returncode != 0
    run = status_of(synthetic)
    assert run["state"] == "failed" and run["reason"] == "stopped" and run["snapshot"] is None
    assert not list((synthetic / "staging").glob(ops.STATUS + ".*"))


def test_the_status_command_only_reads(synthetic):
    ops.backup()
    watched = [synthetic / "staging", synthetic / "store"]

    def listing():
        return {p.as_posix(): (p.stat().st_mtime_ns, p.stat().st_size) for folder in watched for p in [folder, *folder.rglob("*")]}

    before = listing()
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("PYTHONPATH", None)
    # as any user that can read the two folders: it needs no key and makes no folder
    env["BALM_BACKUP_KEY_FILE"] = "/no-such-key"
    result = subprocess.run([sys.executable, str(ROOT / "deploy/ops.py"), "backup-status"], cwd=ROOT, env=env,
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0 and result.stdout.count("OK   ") == 2, result.stdout + result.stderr
    assert listing() == before


def health_check(root, tmp_path, python=sys.executable):
    """The real health-check.sh with the listener and the disk stubbed (no
    HTTP call, no system query) and a real, healthy generated database."""
    bin_dir = tmp_path / "synthetic-bin"
    bin_dir.mkdir(exist_ok=True)
    (bin_dir / "curl").write_text("#!/bin/sh\nprintf 401\n")
    (bin_dir / "df").write_text('#!/bin/sh\nprintf "Filesystem Size Used Avail Capacity Mounted\\nsynthetic 1G 1M 999M 1%% synthetic\\n"\n')
    for path in bin_dir.iterdir():
        path.chmod(0o700)
    override = tmp_path / "health.env"
    override.write_text(f'BALM_DB_PATH="{root}/data/balm.db"\nBALM_DATA_DIR="{root}/data"\nBALM_BIND_PORT=8700\n'
                        'BALM_BACKUP_ROOT="/staging"\nBACKUP_TARGET="/store"\nBALM_AI_BASE=""\nBALM_LIT_BASE=""\n')
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(tmp_path), "TMPDIR": str(tmp_path),
           "DESTDIR": str(root), "BALM_ENV_OVERRIDE_FILE": str(override), "BALM_PYTHON": str(python)}
    return subprocess.run(["bash", str(ROOT / "deploy/health-check.sh")], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=60)


def test_the_health_check_script_fails_in_plain_words_when_backups_stop(synthetic, tmp_path):
    if not shutil.which("sqlite3"):
        pytest.skip("sqlite3 command not installed")
    ops.backup()
    from balm.core import db
    db.close_all()
    healthy = health_check(synthetic, tmp_path)
    assert healthy.returncode == 0, healthy.stdout + healthy.stderr
    assert "OK   the newest backup snapshot is" in healthy.stdout and "OK   the last backup run ended well" in healthy.stdout
    age_newest_snapshot(synthetic, 30)
    stale = health_check(synthetic, tmp_path)
    assert stale.returncode == 1
    assert "FAIL the newest backup snapshot is 30 hours old (the limit is 26 hours): backups have stopped" in stale.stdout
    # the program that reads the backups' state cannot run: that is a failure too, said once
    broken = health_check(synthetic, tmp_path, python=tmp_path / "no-such-python")
    assert broken.returncode == 1
    assert broken.stdout.count("FAIL the state of the backups could not be read") == 1
    assert "no-such-python" not in broken.stdout
