"""Bug scan 2026-11-22, S11: when the audit mirror and the database disagree.

Before: every backup then refused to run, for good, and there was no command
to put it right. The disagreement can come about two ways and both are
covered here: an entry whose mirror line was never written, and a mirror line
whose entry was never committed (an action that failed after its audit line
was on disk, or the process dying in between).

`ops.py mirror-repair` says what differs; with --confirm it rebuilds the
mirror from a database whose own hash chain verifies, keeps the mirror it
replaces, and says what it did. Offline, generated data only.
"""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
from deploy import ops
from deploy.selftest_fixture import make_synthetic_root

ACCOUNT = "u-synthetic-001"


@pytest.fixture
def synthetic(tmp_path, monkeypatch):
    from balm.core import db
    from balm.core.config import ENV_DEFAULTS
    for name, value in ENV_DEFAULTS:
        monkeypatch.setenv(name, value)
    root = tmp_path / "fake-root"
    make_synthetic_root(root)
    db.close_all()
    for name, value in dict(DESTDIR=str(root), BALM_DATA_DIR="/data", BALM_DB_PATH="/data/balm.db",
                            BALM_MASTER_KEY_FILE="/master.key", BALM_BACKUP_KEY_FILE="/backup.key",
                            BALM_BACKUP_ROOT="/staging", BACKUP_TARGET="/store", BALM_ENV="prod").items():
        monkeypatch.setenv(name, value)
    yield root
    db.close_all()


def mirror_of(root):
    folder = root / "data/audit"
    return {p.name: p.read_bytes() for p in sorted(folder.glob("audit-*.jsonl"))} if folder.is_dir() else None


def open_app(root):
    from balm.core import audit, crypto, db
    crypto.configure(str(root / "master.key"))
    db.open(root / "data/balm.db")
    audit.configure(str(root / "data"))
    return audit, db


def kept_copies(root):
    return sorted((root / "staging").glob("mirror-before-repair-*"))


def test_an_entry_with_no_mirror_line_is_seen_reported_and_repaired(synthetic, capsys):
    """What the scan found: the line was never written, the row committed."""
    mirror = next((synthetic / "data/audit").glob("*.jsonl"))
    whole = mirror.read_bytes()
    mirror.write_bytes(b"\n".join(whole.split(b"\n")[:-2]) + b"\n")      # the last entry's line is not there
    broken = mirror_of(synthetic)
    with pytest.raises(ops.AuditError):
        ops.backup()
    capsys.readouterr()
    # without --confirm: what differs, in words, and nothing changes
    assert ops.mirror_repair() is False
    out = capsys.readouterr().out
    assert "mirror-repair (dry run): the database's audit chain verifies (25 entries)" in out
    assert "1 entry of the database has no matching line in the mirror, 0 lines of the mirror have no entry" in out
    assert "(first at entry 25)" in out and "Nothing was changed" in out and "--confirm" in out
    assert mirror_of(synthetic) == broken and not kept_copies(synthetic)
    # with it: rebuilt from the database, verified, and it says what it did
    assert ops.mirror_repair(confirm=True) is True
    out = capsys.readouterr().out
    assert "the audit mirror was rebuilt from the database: 25 entries in 1 day file, and it verifies" in out
    assert "Before: 1 entry of the database has no matching line" in out
    assert mirror_of(synthetic) == {mirror.name: whole}, "byte for byte what the application had written"
    assert ops.verify(synthetic / "data/balm.db", synthetic / "data/audit") == 25
    ops.app_audit(synthetic / "data")                  # the application's own verifier agrees
    # the mirror that was replaced is kept, whole, where only root looks
    kept = kept_copies(synthetic)
    assert len(kept) == 1 and str(kept[0]) in out
    assert {p.name: p.read_bytes() for p in kept[0].iterdir()} == broken
    assert stat.S_IMODE(kept[0].stat().st_mode) == 0o700
    # and backups run again
    capsys.readouterr()
    identity = ops.backup()
    assert (synthetic / "store" / identity / "backup.enc").is_file()
    assert ops.backup_status() == 0
    # asked again, there is nothing to do and nothing is touched
    capsys.readouterr()
    assert ops.mirror_repair(confirm=True) is True
    assert "nothing to repair" in capsys.readouterr().out and len(kept_copies(synthetic)) == 1


def test_a_line_whose_entry_was_never_committed_is_covered_too(synthetic, capsys, monkeypatch):
    """The opposite failure, made the way it really happens: the action fails
    after its audit line is on disk, so the line has no entry; the next
    action then gets the same number."""
    audit, db = open_app(synthetic)
    con = db.get_db()
    # A normal exception now unwinds the mirror while the writer lock is held.
    # Simulate loss of the process after sync: no Python undo callback survives.
    with monkeypatch.context() as crash:
        crash.setattr(db, "on_rollback", lambda *args: None)
        with pytest.raises(RuntimeError):
            with db.tx(con):
                audit.record(None, "fixture.created", subject_user_id=ACCOUNT, meta={"n": 100})
                raise RuntimeError("synthetic: the action fails after its audit line was written")
    assert con.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0] == 25
    assert not audit.verify_chain().ok, "the application's verifier reports the orphan; it never repairs it"
    audit.record(None, "fixture.created", subject_user_id=ACCOUNT, meta={"n": 101})   # entry 26, a second line 26
    db.close_all()
    orphaned = mirror_of(synthetic)
    assert sum(content.count(b'"seq":26,') for content in orphaned.values()) == 2
    with pytest.raises(ops.AuditError):
        ops.backup()                                   # the next backup refuses, as it must
    assert "ops.py mirror-repair" in capsys.readouterr().err
    assert ops.mirror_repair() is False
    out = capsys.readouterr().out
    assert "the database's audit chain verifies (26 entries)" in out
    assert "1 line of the mirror has no entry in the database or cannot be read" in out
    assert ops.mirror_repair(confirm=True) is True
    assert ops.verify(synthetic / "data/balm.db", synthetic / "data/audit") == 26
    ops.app_audit(synthetic / "data")
    # the line the database does not have exists only in the kept copy now
    kept = kept_copies(synthetic)[0]
    assert {p.name: p.read_bytes() for p in kept.iterdir()} == orphaned
    assert all(content.count(b'"n":100') == 0 for content in mirror_of(synthetic).values())
    capsys.readouterr()
    ops.backup()


@pytest.mark.parametrize("damage", ["torn_last_line", "blank_line", "not_json", "line_from_nowhere", "file_gone", "folder_gone"])
def test_whatever_happened_to_the_mirror_it_comes_back_as_the_application_wrote_it(synthetic, capsys, damage):
    folder = synthetic / "data/audit"
    mirror = next(folder.glob("*.jsonl"))
    whole = mirror.read_bytes()
    lines = whole.split(b"\n")[:-1]
    folder_mode = stat.S_IMODE(folder.stat().st_mode)
    if damage == "torn_last_line":                    # the power went while a line was being written
        mirror.write_bytes(whole + b'{"action":"fixture.created","actor_id":null,"has')
    elif damage == "blank_line":
        mirror.write_bytes(b"\n".join(lines[:3] + [b""] + lines[3:]) + b"\n")
    elif damage == "not_json":
        mirror.write_bytes(b"\n".join(lines[:3] + [b"\xff\xfe not text"] + lines[4:]) + b"\n")
    elif damage == "line_from_nowhere":
        (folder / "audit-20990101.jsonl").write_text('{"seq":900,"action":"synthetic.ghost"}\n')
    elif damage == "file_gone":
        mirror.unlink()
    else:
        mirror.unlink()
        folder.rmdir()
    with pytest.raises((ops.AuditError, ValueError)):
        ops.verify(synthetic / "data/balm.db", folder)
    assert ops.mirror_repair() is False
    assert "Nothing was changed" in capsys.readouterr().out
    assert ops.mirror_repair(confirm=True) is True
    assert mirror_of(synthetic) == {mirror.name: whole}
    # the folder keeps the mode it had (0700 when it had to be made anew); the files are the portal's to append to
    assert stat.S_IMODE(folder.stat().st_mode) == (0o700 if damage == "folder_gone" else folder_mode)
    assert stat.S_IMODE(mirror.stat().st_mode) == 0o640
    assert folder.stat().st_uid == (synthetic / "data").stat().st_uid
    assert not list((synthetic / "data").glob(".audit-rebuild-*")), "nothing of the rebuild is left in the data directory"
    assert len(kept_copies(synthetic)) == (0 if damage == "folder_gone" else 1)
    ops.app_audit(synthetic / "data")


def test_entries_of_several_days_go_back_to_their_own_day_files(synthetic, monkeypatch, capsys):
    audit, db = open_app(synthetic)
    with monkeypatch.context() as patch:
        patch.setattr(db, "now_iso", lambda: "2026-11-20T10:00:00+00:00")
        audit.record(None, "fixture.created", subject_user_id=ACCOUNT, meta={"n": 200})
        audit.record(None, "fixture.created", subject_user_id=ACCOUNT, meta={"n": 201})
    audit.record(None, "fixture.created", subject_user_id=ACCOUNT, meta={"n": 202})
    db.close_all()
    written = mirror_of(synthetic)
    assert len(written) == 2 and "audit-20261120.jsonl" in written
    for path in (synthetic / "data/audit").iterdir():
        path.write_bytes(b"")                         # every line lost
    assert ops.mirror_repair(confirm=True) is True
    assert "28 entries in 2 day files" in capsys.readouterr().out
    assert mirror_of(synthetic) == written


def test_a_database_whose_own_chain_does_not_verify_is_never_used_to_rebuild(synthetic, capsys):
    mirror = next((synthetic / "data/audit").glob("*.jsonl"))
    with closing(sqlite3.connect(synthetic / "data/balm.db")) as con, con:
        for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name='audit_log'").fetchall():
            con.execute(f'DROP TRIGGER "{name}"')
        con.execute("UPDATE audit_log SET action='synthetic.changed' WHERE seq=7")
    before = mirror_of(synthetic)
    for confirm in (False, True):
        with pytest.raises(ValueError, match="does not verify"):
            ops.mirror_repair(confirm=confirm)
        assert "mirror-repair REFUSED: the audit chain in the database itself does not verify" in capsys.readouterr().err
    assert mirror_of(synthetic) == before and not kept_copies(synthetic)
    # a backup says which half is wrong, and does not point at a repair that cannot help
    with pytest.raises(ops.AuditError):
        ops.backup()
    err = capsys.readouterr().err
    assert "the audit chain in the database itself does not verify" in err and "mirror-repair" not in err
    assert json.loads((synthetic / "staging" / ops.STATUS).read_text())["reason"] == "chain"
    assert mirror.exists()


def test_what_a_repair_that_was_killed_left_is_cleared_by_the_next_one(synthetic):
    left = synthetic / "data/.audit-rebuild-killed0"
    left.mkdir()
    (left / "audit-20261122.jsonl").write_text("{}\n")
    assert ops.mirror_repair() is True
    assert not left.exists()


def test_as_a_command_the_dry_run_ends_non_zero_when_the_mirror_differs(synthetic):
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("PYTHONPATH", None)

    def run(*argv):
        return subprocess.run([sys.executable, str(ROOT / "deploy/ops.py"), "mirror-repair", *argv], cwd=ROOT, env=env,
                              capture_output=True, text=True, timeout=120)

    fine = run()
    assert fine.returncode == 0 and "nothing to repair" in fine.stdout, fine.stdout + fine.stderr
    mirror = next((synthetic / "data/audit").glob("*.jsonl"))
    whole = mirror.read_bytes()
    mirror.write_bytes(whole[: len(whole) // 2])
    differs = run()
    assert differs.returncode == 1 and "mirror-repair (dry run)" in differs.stdout and mirror.read_bytes() == whole[: len(whole) // 2]
    done = run("--confirm")
    assert done.returncode == 0 and "was rebuilt from the database" in done.stdout, done.stdout + done.stderr
    assert mirror.read_bytes() == whole
    assert run().returncode == 0
