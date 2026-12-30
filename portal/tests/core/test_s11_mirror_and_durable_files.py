"""Bug scan 2026-11-22, S11 (core side). Synthetic events and bytes only.

- The audit mirror cannot fall behind silently. Before, the mirror line was
  written through a file object that was never closed: a write that failed
  (full disk) was swallowed and the row committed without its line; from then
  on every backup refused. Now the line is written, synced and the file
  closed BEFORE the row is inserted; a line that cannot be written fails the
  audit record, and with it the action; nothing half-written stays.
- A stored file is on disk, whole, before its row can commit.
"""
from __future__ import annotations

import ast
import errno
import os
import re
import sqlite3
import stat
from pathlib import Path

import pytest

from balm.core import audit, blobs, db

ROOT = Path(__file__).resolve().parents[2]


class Os:
    """The os module with one call made to fail, and a log of what was called
    on which kind of file. Stands in for a full disk or a failing one."""

    def __init__(self, fail=None, when=1):
        self.fail, self.when, self.calls, self.log = fail, when, 0, []

    def __getattr__(self, name):
        return getattr(os, name)

    def _hit(self, name):
        if self.fail != name:
            return False
        self.calls += 1
        return self.calls == self.when

    def _kind(self, fd):
        return "folder" if stat.S_ISDIR(os.fstat(fd).st_mode) else "file"

    def write(self, fd, data):
        if self._hit("write"):
            raise OSError(errno.ENOSPC, "synthetic: no space left on device")
        if self.fail == "partial_write":
            self.calls += 1
            if self.calls == 1:
                self.log.append("write")
                return os.write(fd, bytes(data[:10]))
            raise OSError(errno.ENOSPC, "synthetic: no space left on device")
        self.log.append("write")
        return os.write(fd, data)

    def fsync(self, fd):
        kind = self._kind(fd)
        if self._hit("fsync") or self._hit("fsync_" + kind):
            raise OSError(errno.EIO, "synthetic: input/output error")
        self.log.append("fsync_" + kind)
        return os.fsync(fd)

    def close(self, fd):
        kind = self._kind(fd)
        os.close(fd)
        if self._hit("close") or self._hit("close_" + kind):
            raise OSError(errno.EIO, "synthetic: input/output error at close")
        self.log.append("close_" + kind)

    def replace(self, source, target):
        if self._hit("replace"):
            raise OSError(errno.EIO, "synthetic: input/output error")
        self.log.append("replace")
        return os.replace(source, target)


def mirror_bytes():
    return {p.name: p.read_bytes() for p in sorted(audit._MIRROR_DIR.glob("audit-*.jsonl"))}


def rows():
    return db.get_db().execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]


def traced(log):
    """Have the database say when the row is inserted and when it commits."""
    def note(statement):
        word = ("INSERT audit row" if statement.startswith("INSERT INTO audit_log")
                else "INSERT blob row" if statement.startswith("INSERT INTO blobs")
                else "COMMIT" if statement.startswith("COMMIT") else None)
        if word and log[-1:] != [word]:   # SQLite reports one INSERT twice
            log.append(word)
    db.get_db().set_trace_callback(note)


# ============================================================ audit mirror
@pytest.mark.parametrize("step", ["write", "partial_write", "fsync_file", "close_file"])
def test_a_mirror_line_that_cannot_be_written_fails_the_record_and_leaves_nothing(core, monkeypatch, step):
    for n in range(3):
        audit.record(None, "probe.event", meta={"n": n})
    before, count = mirror_bytes(), rows()
    with monkeypatch.context() as patch:
        patch.setattr(audit, "os", Os(fail=step))
        with pytest.raises(OSError):          # the action that asked for the row fails with it
            audit.record(None, "probe.event", meta={"n": 99})
    assert rows() == count, "no row without its line"
    assert mirror_bytes() == before, "nothing half-written stays in the mirror"
    assert audit.verify_chain().ok
    # the disk has room again: the trail goes on, with no gap
    assert audit.record(None, "probe.event", meta={"n": 4}) == count + 1
    result = audit.verify_chain()
    assert result.ok and result.checked == count + 1


def test_the_first_line_of_a_day_that_cannot_be_written_leaves_no_broken_file(core, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(audit, "os", Os(fail="fsync_folder"))
        with pytest.raises(OSError):
            audit.record(None, "probe.event")
    assert rows() == 0 and all(not content for content in mirror_bytes().values())
    assert audit.verify_chain().ok
    assert audit.record(None, "probe.event") == 1 and audit.verify_chain().checked == 1


def test_the_line_is_on_disk_and_the_file_closed_before_the_row_is_inserted(core, monkeypatch):
    fake = Os()
    monkeypatch.setattr(audit, "os", fake)
    traced(fake.log)
    audit.record(None, "probe.event")          # the first line of the day: its folder is synced too
    assert fake.log == ["write", "fsync_file", "fsync_folder", "close_folder", "close_file", "INSERT audit row", "COMMIT"]
    del fake.log[:]
    audit.record(None, "probe.event")
    assert fake.log == ["write", "fsync_file", "close_file", "INSERT audit row", "COMMIT"]
    db.get_db().set_trace_callback(None)


def test_a_caller_that_swallows_the_error_still_cannot_commit_a_row_without_its_line(core, monkeypatch):
    """The order matters: were the row inserted first, an enclosing
    transaction that carries on would commit it with no line."""
    audit.record(None, "probe.event")
    con = db.get_db()
    with db.tx(con):
        con.execute("INSERT INTO app_config(key, value_json) VALUES('synthetic-probe', '1')")
        with monkeypatch.context() as patch:
            patch.setattr(audit, "os", Os(fail="write"))
            try:
                audit.record(None, "probe.event", meta={"n": 2})
            except OSError:
                pass                              # a caller that goes on regardless
    assert con.execute("SELECT COUNT(*) FROM app_config WHERE key='synthetic-probe'").fetchone()[0] == 1
    assert rows() == 1
    assert audit.verify_chain().ok and audit.verify_chain().checked == 1


def test_a_row_that_cannot_be_inserted_takes_its_line_out_again(core):
    audit.record(None, "probe.event")
    db.get_db().execute("CREATE TRIGGER synthetic_block BEFORE INSERT ON audit_log WHEN NEW.action='probe.blocked'"
                        " BEGIN SELECT RAISE(ABORT, 'synthetic: the row cannot be inserted'); END")
    before = mirror_bytes()
    with pytest.raises(sqlite3.Error):
        audit.record(None, "probe.blocked")
    assert mirror_bytes() == before and rows() == 1
    assert audit.verify_chain().ok
    assert audit.record(None, "probe.event") == 2 and audit.verify_chain().checked == 2


def test_with_a_real_file_size_limit_the_record_raises_and_the_trail_stays_whole(core):
    """The scan's own proof (proofs/I/t/test_a_mirror.py): the mirror file
    cannot grow. It returned a sequence number and committed the row."""
    resource = pytest.importorskip("resource")
    for n in range(200):                       # the mirror must be larger than one database commit
        audit.record(None, "probe.event", meta={"n": n})
    db.get_db().execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
    mirror = sorted(audit._MIRROR_DIR.glob("audit-*.jsonl"))[-1]
    size = mirror.stat().st_size
    soft, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
    resource.setrlimit(resource.RLIMIT_FSIZE, (size, hard))        # the mirror cannot grow: write() fails
    try:
        with pytest.raises(OSError):
            audit.record(None, "probe.event", meta={"n": 999})
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, (soft, hard))
    assert mirror.stat().st_size == size and rows() == 200
    assert audit.verify_chain().ok
    assert audit.record(None, "probe.event", meta={"n": 1000}) == 201
    assert audit.verify_chain().checked == 201


def test_no_mirror_file_is_written_through_a_handle_that_is_never_closed():
    """The mistake as a class: `path.open(...).write(...)` buffers, and the
    error of the write that never happened is lost with the handle."""
    for name in ("audit.py", "blobs.py"):
        source = (ROOT / "balm/core" / name).read_text()
        assert not re.search(r"\.open\([^()]*\)\s*\.write\(", source), name
        assert not re.search(r"(?<![\w.])open\([^()]*\)\s*\.write\(", source), name


# ============================================================ stored files
def test_a_stored_file_is_on_disk_whole_before_its_row_can_commit(core, monkeypatch):
    con = db.get_db()
    con.execute("INSERT INTO users(id,email,display_name,role,password_hash,created) VALUES(?,?,?,?,?,?)",
                ("u_synthetic0001", "member1@synthetic.test", "Test Member One", "member", "x", db.now_iso()))
    store = blobs.BlobStore(str(core["data"]))
    store.put("u_synthetic0001", "labs", b"warm the key up", mime="text/plain")
    fake = Os()
    monkeypatch.setattr(blobs, "os", fake)
    traced(fake.log)
    ref = store.put("u_synthetic0001", "labs", b"SYNTHETIC STORED FILE " * 4096, mime="text/plain")
    con.set_trace_callback(None)
    wanted = ["write", "fsync_file", "close_file", "replace",
              "fsync_folder", "close_folder", "fsync_folder", "close_folder", "fsync_folder", "close_folder", "COMMIT"]
    tail = fake.log[fake.log.index("write"):]
    assert tail == wanted, "bytes synced, renamed into place, three folders synced: all before the commit"
    assert fake.log.index("INSERT blob row") < fake.log.index("write") and fake.log[-1] == "COMMIT"
    path = store._path(ref.id)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert [p.name for p in path.parent.iterdir()] == [path.name], "no temporary file is left"
    assert store.get("u_synthetic0001", ref.id) == b"SYNTHETIC STORED FILE " * 4096


@pytest.mark.parametrize("step", ["partial_write", "fsync_file", "replace", "fsync_folder"])
def test_a_stored_file_that_cannot_be_written_leaves_no_file_and_no_row(core, monkeypatch, step):
    con = db.get_db()
    con.execute("INSERT INTO users(id,email,display_name,role,password_hash,created) VALUES(?,?,?,?,?,?)",
                ("u_synthetic0001", "member1@synthetic.test", "Test Member One", "member", "x", db.now_iso()))
    store = blobs.BlobStore(str(core["data"]))
    kept = store.put("u_synthetic0001", "labs", b"an earlier stored file", mime="text/plain")
    with monkeypatch.context() as patch:
        patch.setattr(blobs, "os", Os(fail=step))
        with pytest.raises(OSError):
            store.put("u_synthetic0001", "labs", b"SYNTHETIC STORED FILE " * 4096, mime="text/plain")
    assert [r["id"] for r in con.execute("SELECT id FROM blobs")] == [kept.id], "the row was rolled back"
    files = [p for p in (core["data"] / "blobs").rglob("*") if p.is_file()]
    assert files == [store._path(kept.id)], "nothing of the failed file is left, whole or in part"
    assert store.get("u_synthetic0001", kept.id) == b"an earlier stored file"


def test_every_writer_of_a_stored_file_goes_through_the_durable_write():
    """A writer added later (a streamed upload, an archive) that writes a
    file under blobs/ any other way would bring the bug back for its files."""
    tree = ast.parse((ROOT / "balm/core/blobs.py").read_text())
    durable = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "_store_durably")
    inside = {id(node) for node in ast.walk(durable)}
    offenders = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or id(node) in inside:
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
        owner = getattr(getattr(func, "value", None), "id", "")
        if name == "open":
            # The cleanup queue syncs the directory after unlink. Only this exact
            # read-only, directory-only operation is exempt; no data file opens.
            if ast.unparse(node) == 'os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)':
                continue
            # a file opened for writing: os.open, the built-in, or <path>.open with a mode
            # (a key's .open(sealed, label) decrypts and is not a file)
            modes = [a.value for a in node.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
            writes = isinstance(func, ast.Name) or owner == "os" or any(set(m) & set("wax+") and len(m) <= 3 for m in modes)
        else:
            writes = name in ("write_bytes", "write_text", "fdopen", "copyfile", "copyfileobj", "move", "replace", "rename")
        if writes:
            offenders.append(f"line {node.lineno}: {name}()")
    assert offenders == [], offenders
    put = next(node for cls in tree.body if isinstance(cls, ast.ClassDef) and cls.name == "BlobStore"
               for node in cls.body if isinstance(node, ast.FunctionDef) and node.name == "put")
    assert any(isinstance(node, ast.Call) and getattr(node.func, "id", "") == "_store_durably" for node in ast.walk(put))
