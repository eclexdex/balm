"""Security review 2026-11-10 (M4/M5), operator side. Offline, generated data.

- A restore deletes again every account that was deleted after the snapshot
  was taken, from a ledger of deletions (ids and times only) that survives the
  restore: the database being replaced, plus a sealed ledger in the store.
- The data directory a production restore replaces is not kept indefinitely.
- A backup sweeps what an interrupted run left before it starts, and an
  interrupted one leaves no database copy outside backup encryption.
- The restore drill removes everything it wrote, also when it fails.
"""
from contextlib import closing
import fcntl
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import time

import pytest
from cryptography.exceptions import InvalidTag

ROOT = Path(__file__).resolve().parents[2]
from deploy import ops
from deploy.selftest_fixture import make_synthetic_root

GONE = "u-synthetic-001"      # the fixture's account: deleted after the snapshot
STAYS = "u-synthetic-002"     # a second account that must come through untouched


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
                        (STAYS, "synthetic-two@example.test", "Synthetic Second", "member", "not-a-login-hash", db.now_iso()))
    BlobStore(str(root / "data")).put(STAYS, "labs", b"SYNTHETIC SECOND ACCOUNT BLOB", mime="text/plain")
    audit.record(None, "fixture.second", subject_user_id=STAYS)
    db.close_all()
    for name, value in dict(DESTDIR=str(root), BALM_DATA_DIR="/data", BALM_DB_PATH="/data/balm.db",
                            BALM_MASTER_KEY_FILE="/master.key", BALM_BACKUP_KEY_FILE="/backup.key",
                            BALM_BACKUP_ROOT="/staging", BACKUP_TARGET="/store", BALM_ENV="prod",
                            BACKUP_KEEP_DAILY="99", BACKUP_KEEP_WEEKLY="4", BACKUP_KEEP_MONTHLY="6").items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("BALM_PRE_RESTORE_KEEP_HOURS", raising=False)
    yield root
    db.close_all()


def delete_live_account(root, uid=GONE):
    """The owner deletes the account in the live database, the way the portal
    does it (core rows, key shred, audit entry, blob files)."""
    from balm.core import audit, auth, crypto, db
    crypto.configure(str(root / "master.key"))
    db.open(root / "data/balm.db")
    audit.configure(str(root / "data"))
    con = db.get_db()
    row = auth.user_by_id(uid)
    with db.tx(con):
        blob_ids = auth._erase_core_rows(con, uid, row["email"])
        audit.record(uid, "account.delete", subject_user_id=uid, meta={"blobs": len(blob_ids)})
    for bid in blob_ids:
        (root / "data/blobs" / bid[:2] / bid[2:4] / (bid + ".bin")).unlink()
    db.close_all()
    return blob_ids


def state_of(data, uid):
    with closing(sqlite3.connect(data / "balm.db")) as con:
        con.row_factory = sqlite3.Row
        user = con.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        return {
            "email": user["email"], "disabled": user["disabled"],
            "key": con.execute("SELECT COUNT(*) FROM user_keys WHERE user_id=?", (uid,)).fetchone()[0],
            "tombstone": con.execute("SELECT COUNT(*) FROM user_shredded WHERE user_id=?", (uid,)).fetchone()[0],
            "blobs": [r[0] for r in con.execute("SELECT id FROM blobs WHERE user_id=?", (uid,))],
            "audit": [r[0] for r in con.execute("SELECT action FROM audit_log WHERE subject_user_id=? ORDER BY seq", (uid,))],
        }


def blob_files(data):
    return sorted(p.stem for p in (data / "blobs").rglob("*.bin"))


def assert_deleted_again(data, old_blobs):
    gone = state_of(data, GONE)
    assert gone["key"] == 0 and gone["tombstone"] == 1 and gone["disabled"] == 1
    assert gone["email"] == f"deleted+{GONE}@balm.invalid" and gone["blobs"] == []
    assert gone["audit"][-1] == "account.delete_reapplied"
    assert not set(old_blobs) & set(blob_files(data)), "its ciphertext files are gone too"
    stays = state_of(data, STAYS)
    assert stays["key"] == 1 and stays["tombstone"] == 0 and stays["disabled"] == 0
    assert stays["email"] == "synthetic-two@example.test" and len(stays["blobs"]) == 1
    assert blob_files(data) == sorted(stays["blobs"])
    ops.verify(data / "balm.db", data / "audit")      # the audit chain and its mirror still agree
    ops.app_blobs(data)                               # and the remaining blob still decrypts


# ============================================================ re-deletion
def test_an_account_deleted_after_the_snapshot_is_deleted_again_by_a_production_restore(synthetic, capsys):
    identity = ops.backup()
    old_blobs = delete_live_account(synthetic)
    assert state_of(synthetic / "data", GONE)["tombstone"] == 1
    ops.restore(identity, None, confirm=True)
    assert_deleted_again(synthetic / "data", old_blobs)
    assert "deleted accounts deleted again in the restored copy: 1" in capsys.readouterr().out
    # what the replaced database knew is now in the store, sealed, ids and times only
    ledger = ops.read_ledger(synthetic / "store", synthetic / "backup.key", synthetic / "staging")
    assert list(ledger) == [GONE] and ledger[GONE][:2] == "20"
    sealed = (synthetic / "store" / ops.LEDGER).read_bytes()
    assert sealed.startswith(b"BALMBKP2") and GONE.encode() not in sealed
    assert (synthetic / "store" / ops.LEDGER).stat().st_mode & 0o777 == 0o600


def test_the_snapshot_itself_still_holds_the_account_which_is_why_this_is_needed(synthetic, monkeypatch):
    """Control: without the re-deletion the restore revives the account."""
    identity = ops.backup()
    old_blobs = delete_live_account(synthetic)
    monkeypatch.setattr(ops, "reapply_deletions", lambda stage, ledger: 0)
    ops.restore(identity, None, confirm=True)
    revived = state_of(synthetic / "data", GONE)
    assert revived["key"] == 1 and revived["tombstone"] == 0 and sorted(revived["blobs"]) == sorted(old_blobs)


def test_a_side_restore_and_a_restore_onto_a_new_host_delete_it_again_too(synthetic):
    first = ops.backup()
    old_blobs = delete_live_account(synthetic)
    # a side copy made while the deleted account is only known to the live database
    side = ops.restore(first, synthetic / "side-copy")
    assert_deleted_again(side, old_blobs)
    # the next backup writes the ledger to the store ...
    ops.backup()
    assert (synthetic / "store" / ops.LEDGER).is_file()
    # ... so a host that has lost its data directory still deletes it again
    import shutil
    shutil.rmtree(synthetic / "data")
    ops.restore(first, None, confirm=True)
    assert_deleted_again(synthetic / "data", old_blobs)


def test_a_ledger_that_was_tampered_with_or_a_database_that_cannot_be_read_stops_the_restore(synthetic):
    first = ops.backup()
    delete_live_account(synthetic)
    ops.backup()
    before = (synthetic / "data/balm.db").read_bytes()
    sealed = synthetic / "store" / ops.LEDGER
    good = sealed.read_bytes()
    damaged = bytearray(good)
    damaged[30] ^= 1
    sealed.write_bytes(damaged)
    with pytest.raises(InvalidTag):
        ops.restore(first, None, confirm=True)
    with pytest.raises(InvalidTag):
        ops.backup()                      # nor is it silently replaced by the next backup
    sealed.write_bytes(good)
    assert (synthetic / "data/balm.db").read_bytes() == before
    assert not list((synthetic / "staging").glob("pre-restore-*"))
    # the live database is the only record of deletions since the last backup
    (synthetic / "data/balm.db").write_bytes(b"SYNTHETIC DAMAGED DATABASE FILE")
    with pytest.raises(ValueError, match="deleted accounts"):
        ops.restore(first, None, confirm=True)
    assert (synthetic / "data/balm.db").read_bytes() == b"SYNTHETIC DAMAGED DATABASE FILE"
    # the operator may say to go on without it; the store's ledger is still applied
    ops.restore(first, None, confirm=True, skip_live=True)
    assert state_of(synthetic / "data", GONE)["tombstone"] == 1


def test_nothing_is_written_to_the_store_or_the_audit_trail_when_no_account_was_deleted(synthetic):
    identity = ops.backup()
    rows = ops.verify(synthetic / "data/balm.db", synthetic / "data/audit")
    ops.restore(identity, None, confirm=True)
    assert not (synthetic / "store" / ops.LEDGER).exists()
    assert ops.verify(synthetic / "data/balm.db", synthetic / "data/audit") == rows
    assert ops.merge_deletions({"u_a": "2026-11-02T00:00:00+00:00"}, {"u_a": "2026-11-01T00:00:00+00:00"}) == {
        "u_a": "2026-11-01T00:00:00+00:00"}
    with pytest.raises(ValueError):
        ops.merge_deletions({"not an id; DROP": "2026-11-01T00:00:00+00:00"})


# ======================================================= pre-restore copy
def test_the_replaced_data_directory_is_kept_for_a_time_in_staging_and_then_removed(synthetic, monkeypatch):
    identity = ops.backup()
    ops.restore(identity, None, confirm=True)
    kept = next((synthetic / "staging").glob("pre-restore-*"))
    assert (kept / "balm.db").is_file() and (synthetic / "staging").stat().st_mode & 0o777 == 0o700
    ops.backup()
    assert kept.exists(), "inside its keep time a backup leaves it"
    # the same directory, three days and a minute old
    aged = kept.with_name("pre-restore-20260101T000000Z-" + kept.name[-16:])
    kept.rename(aged)
    ops.backup()
    assert not aged.exists() and not list((synthetic / "staging").glob("pre-restore-*"))
    # BALM_PRE_RESTORE_KEEP_HOURS=0: not kept at all
    monkeypatch.setenv("BALM_PRE_RESTORE_KEEP_HOURS", "0")
    ops.restore(identity, None, confirm=True)
    assert not list((synthetic / "staging").glob("pre-restore-*"))
    monkeypatch.setenv("BALM_PRE_RESTORE_KEEP_HOURS", "9999")
    with pytest.raises(ValueError, match="KEEP_HOURS"):
        ops.keep_hours()


def test_copies_left_by_an_older_release_and_sweep_expire_now(synthetic):
    """Before 2026-11-10 the copy was left beside the data directory, undated."""
    legacy = synthetic / "data.pre-restore-0123456789abcdef"
    legacy.mkdir()
    (legacy / "balm.db").write_bytes(b"SYNTHETIC OLD COPY")
    unrelated = synthetic / "data.pre-restore-notes"
    unrelated.mkdir()
    ops.sweep()
    assert legacy.exists(), "its age is not known to be past the keep time yet"
    ops.sweep(expire_now=True)
    assert not legacy.exists() and unrelated.exists(), "only what a restore made is removed"


# ================================================================ staging
def leftovers(root):
    made = []
    for folder in (root / "staging", root / "store"):
        folder.mkdir(mode=0o700, exist_ok=True)
    for folder, name in ((root / "staging", "backup-killed0"), (root / "staging", "restore-killed0"),
                         (root / "staging", ".restore-killed0"), (root, ".restore-killed1"),
                         (root / "store", ".publish-killed0")):
        (folder / name / "payload").mkdir(parents=True)
        (folder / name / "payload/balm.db").write_bytes(b"SYNTHETIC UNENCRYPTED DATABASE COPY")
        made.append(folder / name)
    return made


def test_a_backup_and_a_restore_sweep_what_an_interrupted_run_left_before_they_start(synthetic):
    stale = leftovers(synthetic)
    # a drill works outside the staging lock; while one runs (it holds
    # drill.lock) its folder is left alone
    drill_folder = synthetic / "staging/drill-abc"
    (drill_folder / "restored").mkdir(parents=True)
    (drill_folder / "restored/balm.db").write_bytes(b"SYNTHETIC DECRYPTED SNAPSHOT")
    running = os.open(synthetic / "staging/drill.lock", os.O_CREAT | os.O_RDWR, 0o600)
    fcntl.flock(running, fcntl.LOCK_EX | fcntl.LOCK_NB)
    seen = []
    original = ops.snapshot

    def snapshot_after_sweep(source, dest):
        seen.append([p for p in stale if p.exists()])
        return original(source, dest)

    ops.snapshot = snapshot_after_sweep
    try:
        identity = ops.backup()
    finally:
        ops.snapshot = original
    assert seen == [[]], "everything stale was gone before the database was copied"
    assert drill_folder.exists(), "a drill is running: its folder is not stale"
    assert (synthetic / "store" / identity / "backup.enc").is_file()
    # the drill is gone (killed outright: the lock went with it, the folder did not)
    os.close(running)
    stale = leftovers(synthetic)
    ops.restore(identity, synthetic / "side")
    assert not [p for p in stale if p.exists()]
    assert not drill_folder.exists(), "no drill is running: what one left is removed"


def test_a_drill_in_staging_holds_its_lock_and_leaves_nothing(synthetic, capsys):
    import argparse

    identity = ops.backup()
    staging = synthetic / "staging"
    args = argparse.Namespace(selftest=False, stamp=identity, strict=True)
    # a second drill is refused while one runs, and does not disturb it
    with ops.drill_lock(staging) as held:
        assert held is True
        with pytest.raises(ValueError, match="another drill"):
            ops.drill(args)
    assert not list(staging.glob("drill-*"))
    # while a drill runs, a sweep that comes by leaves its folder alone
    folders = []
    original = ops.blob_rows

    def sweep_in_the_middle(data):
        if not folders and Path(data).name == "restored":   # the drill's own step, after its restore
            folders.append(next(staging.glob("drill-*")))
            ops.sweep()
            assert folders[0].exists() and (folders[0] / "restored/balm.db").is_file()
        return original(data)

    ops.blob_rows = sweep_in_the_middle
    try:
        ops.drill(args)
    finally:
        ops.blob_rows = original
    assert "DRILL PASS" in capsys.readouterr().out
    assert folders and not list(staging.glob("drill-*")) and not list(staging.glob("restore-*"))
    with ops.drill_lock(staging) as held:
        assert held is True, "the lock is released when the drill ends"


WORKER = r"""
import os, signal, sys
sys.path.insert(0, {root!r})
from deploy import ops
real = ops.encrypt
def stop_here(key, source, destination):
    # the unencrypted copy and the plain tar are on disk at this point
    assert (source.parent / "payload/balm.db").is_file() and source.is_file()
    os.kill(os.getpid(), signal.{how})
    real(key, source, destination)
ops.encrypt = stop_here
sys.argv = ["ops.py", "backup"]
ops.main()
"""


def run_worker(how):
    return subprocess.run([sys.executable, "-c", WORKER.format(root=str(ROOT), how=how)],
                          capture_output=True, text=True, timeout=120, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})


@pytest.mark.parametrize("how", ["SIGTERM", "SIGHUP"])
def test_a_backup_that_is_stopped_leaves_no_database_copy_behind(synthetic, how):
    result = run_worker(how)
    assert result.returncode != 0
    assert not list((synthetic / "staging").glob("backup-*")), result.stderr
    assert not list((synthetic / "store").glob(".publish-*"))
    assert not [p for p in (synthetic / "store").iterdir() if ops.SNAPSHOT.fullmatch(p.name)]


def test_a_backup_that_is_killed_outright_is_cleaned_by_the_wrapper_and_by_the_next_run(synthetic, tmp_path):
    result = run_worker("SIGKILL")
    assert result.returncode == -signal.SIGKILL
    left = list((synthetic / "staging").glob("backup-*"))
    assert len(left) == 1 and (left[0] / "payload/balm.db").is_file(), "the hazard this guards against"
    # 1) the next run sweeps before it does anything else
    ops.sweep()
    assert not list((synthetic / "staging").glob("backup-*"))
    # 2) backup.sh sweeps at once when its worker dies: a stand-in worker that
    #    leaves a copy and kills itself, and the real program for the sweep
    worker = tmp_path / "worker.sh"
    worker.write_text(
        "#!/bin/sh\n"
        'if [ "$2" = backup ]; then\n'
        f'  mkdir -p "{synthetic}/staging/backup-killed9/payload"\n'
        f'  echo SYNTHETIC > "{synthetic}/staging/backup-killed9/payload/balm.db"\n'
        "  kill -9 $$\n"
        "fi\n"
        f'exec "{sys.executable}" "$@"\n')
    worker.chmod(0o700)
    # the kit scripts take their settings from an env file, like on the host
    override = tmp_path / "ops.env"
    override.write_text('BALM_DATA_DIR="/data"\nBALM_DB_PATH="/data/balm.db"\nBALM_MASTER_KEY_FILE="/master.key"\n'
                        'BALM_BACKUP_KEY_FILE="/backup.key"\nBALM_BACKUP_ROOT="/staging"\nBACKUP_TARGET="/store"\n')
    env = {**os.environ, "BALM_PYTHON": str(worker), "PYTHONDONTWRITEBYTECODE": "1",
           "BALM_ENV_OVERRIDE_FILE": str(override)}
    env.pop("PYTHONPATH", None)
    wrapped = subprocess.run(["bash", str(ROOT / "deploy/backup.sh")], cwd=ROOT, env=env,
                             capture_output=True, text=True, timeout=120)
    assert wrapped.returncode == 137, wrapped.stdout + wrapped.stderr
    assert "sweep done" in wrapped.stdout
    assert not list((synthetic / "staging").glob("backup-*"))


def test_stopping_is_turned_into_a_normal_exit_so_folders_are_removed():
    with pytest.raises(SystemExit) as stop:
        ops._stopped(signal.SIGTERM, None)
    assert stop.value.code == 128 + signal.SIGTERM
    source = (ROOT / "deploy/ops.py").read_text()
    assert 'for name in ("SIGTERM", "SIGHUP"):' in source and "signal.signal(getattr(signal, name), _stopped)" in source


# ================================================================== drill
DRILL = r"""
import argparse, os, sys
sys.path.insert(0, {root!r})
sys.path.insert(0, {root!r} + "/deploy")
from deploy import ops
{sabotage}
sys.argv = ["ops.py", "drill", "--selftest", "--strict"]
ops.main()
"""


@pytest.mark.parametrize("sabotage", [
    "def broken(*a, **k):\n    raise ValueError('synthetic failure')\nops.restore = broken",
    "def broken(*a, **k):\n    raise ValueError('synthetic failure')\nops.backup = broken",
    "def broken(*a, **k):\n    raise ValueError('synthetic failure')\nops.blob_rows = broken",
    "import selftest_fixture\ndef broken(root):\n    root.joinpath('half-made').mkdir(parents=True)\n    raise OSError('synthetic failure')\nselftest_fixture.make_synthetic_root = broken",
    "import signal\ndef stopped(*a, **k):\n    os.kill(os.getpid(), signal.SIGTERM)\nops.verify = stopped",
])
def test_the_drill_removes_everything_it_wrote_also_when_it_fails(tmp_path, sabotage):
    env = {**os.environ, "TMPDIR": str(tmp_path), "PYTHONDONTWRITEBYTECODE": "1"}
    for name in ("DESTDIR", "BALM_ENV_OVERRIDE_FILE", "PYTHONPATH"):
        env.pop(name, None)
    result = subprocess.run([sys.executable, "-c", DRILL.format(root=str(ROOT), sabotage=sabotage)],
                            cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert result.returncode != 0 and "DRILL PASS" not in result.stdout
    assert list(tmp_path.iterdir()) == [], result.stdout + result.stderr


def test_the_drill_has_no_way_to_keep_its_unencrypted_copy(tmp_path):
    env = {**os.environ, "TMPDIR": str(tmp_path), "PYTHONDONTWRITEBYTECODE": "1"}
    for name in ("DESTDIR", "BALM_ENV_OVERRIDE_FILE", "PYTHONPATH"):
        env.pop(name, None)
    result = subprocess.run([sys.executable, str(ROOT / "deploy/ops.py"), "drill", "--selftest", "--keep"],
                            cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
    assert result.returncode == 2 and "--keep" in result.stderr
    assert list(tmp_path.iterdir()) == []
    # a selftest folder that a killed drill left is removed by the next selftest
    stale = tmp_path / "balm-drill-killed"
    stale.mkdir()
    long_ago = time.time() - ops.STALE_DRILL_S - 60
    os.utime(stale, (long_ago, long_ago))
    result = subprocess.run([sys.executable, str(ROOT / "deploy/ops.py"), "drill", "--selftest", "--strict"],
                            cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0 and "DRILL PASS" in result.stdout, result.stdout + result.stderr
    assert list(tmp_path.iterdir()) == []
