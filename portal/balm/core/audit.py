"""balm.core.audit — hash-chained, append-only audit log (CONTRACT §3).

Chain: hash = sha256(canonical_json(event_without_hash)), canonical =
json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True);
prev_hash of seq 1 = 64 zeros. Also appended to data_dir/audit/audit-YYYYMMDD.jsonl.
Rows are never updated/deleted (SQLite triggers RAISE on UPDATE/DELETE).
ip stored as HMAC-SHA256(ip) under a server secret.

What a row may say (security review H6). A row is plain text, can never be
rewritten, is mirrored to a file, sits in every backup and is kept after the
account is deleted. So it holds what happened and how much, never what a
record says: the action, counts, yes/no and short fixed codes. Every action,
each of its detail fields with the codes it may carry, and what its target
id may be are listed in balm.core.audit_fields. record() checks a row
against that list before writing it (_admit):

  * a detail value is a number, a boolean, or a string the list allows for
    that action and field; a target id is an id minted here or a listed code;
  * anything else is not written. In production the value is replaced by the
    fixed marker "withheld", the row counts them in `withheld_n`, the process
    counts them per action (withheld_counts()) and the request goes on: an
    audit row is never a reason to fail what the person asked for;
  * under test the same call raises AuditMetaError, so a new action, field
    or code fails the tests of the code that writes it until it is listed.
    Two things keep older tests meaningful: a row a test writes by hand (not
    through application code) is checked for shape only, as before; and the
    fields listed in audit_fields.PENDING (call sites that still pass
    something that may not be written) are withheld in production and, under
    test, written under the old shape rule, because the tests of those call
    sites still describe the old call. That list can only shrink.

Rows already written are not touched (they are hash-linked): this applies to
what is written from now on.
"""
from __future__ import annotations

import hashlib
import hmac as _hmac
import json
import logging
import math
import os
import re
import sys
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from . import audit_fields, crypto, db

WITHHELD = audit_fields.WITHHELD
WITHHELD_COUNT = audit_fields.WITHHELD_COUNT
UNREGISTERED_ACTION = audit_fields.UNREGISTERED_ACTION
_log = logging.getLogger("balm.audit")

_ACTION_RE = re.compile(r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$")
_META_VAL_RE = re.compile(r"^[A-Za-z0-9_.:\-]{1,64}$")
_META_KEY_RE = re.compile(r"^[A-Za-z0-9_.:\-]{1,64}$")
ZERO_HASH = "0" * 64


class AuditMetaError(Exception):
    pass


@dataclass
class VerifyResult:
    ok: bool
    checked: int
    first_bad_seq: int | None = None


_MIRROR_DIR: Path | None = None


def configure(data_dir: str) -> None:
    global _MIRROR_DIR
    _MIRROR_DIR = Path(data_dir) / "audit"
    _MIRROR_DIR.mkdir(parents=True, exist_ok=True)


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def hash_ip(ip: str | None) -> str | None:
    if not ip:
        return None
    key = crypto.secret("audit-ip")
    return _hmac.new(key, ip.encode("utf-8"), hashlib.sha256).hexdigest()


def _validate(action: str, meta: dict | None) -> None:
    if not isinstance(action, str) or not _ACTION_RE.fullmatch(action):
        raise AuditMetaError("bad action (want name.verb)")
    if meta is not None:
        if not isinstance(meta, dict):
            raise AuditMetaError("meta must be a dict")
        for k, v in meta.items():
            if not isinstance(k, str) or not _META_KEY_RE.fullmatch(k):
                raise AuditMetaError("bad meta key")
            if isinstance(v, bool) or isinstance(v, int):
                continue
            if isinstance(v, float):
                # QC-6: non-finite floats serialize as Infinity/NaN —
                # invalid JSON per RFC 8259 — and would poison the mirror.
                if math.isinf(v) or math.isnan(v):
                    raise AuditMetaError(
                        "bad meta value: non-finite float"
                    )
                continue
            if isinstance(v, str) and _META_VAL_RE.fullmatch(v):
                continue
            raise AuditMetaError(
                "bad meta value: int/float/bool or [A-Za-z0-9_.:-]{1,64} only"
            )


# ------------------------------------------------- what a row may say (H6)
_STRICT: bool | None = None      # None: decided by the environment (see strict())
_WITHHELD: dict[str, int] = {}   # action -> values withheld since the process started
_WITHHELD_LOCK = threading.Lock()
# Modules that only pass an audit call on: the code that wrote the row is
# the first caller that is not one of these.
_FORWARDERS = ("balm.core.audit", "balm.core.web")
_PLAIN_NAME = re.compile(r"[a-z][a-z0-9_]{0,31}")
_HOW = " (list it in balm/core/audit_fields.py)"


def set_strict(value: bool | None) -> None:
    """True: an unlisted detail raises. False: it is withheld and counted
    (production). None: decided by the environment (the default)."""
    global _STRICT
    _STRICT = value


def strict() -> bool:
    """Raise on an unlisted detail? Yes under test (pytest is running), or
    when BALM_AUDIT_STRICT says so; otherwise no: production withholds."""
    if _STRICT is not None:
        return _STRICT
    env = os.environ.get("BALM_AUDIT_STRICT", "").strip().lower()
    if env in ("1", "true", "yes", "on"):
        return True
    if env in ("0", "false", "no", "off"):
        return False
    return "PYTEST_CURRENT_TEST" in os.environ


def withheld_counts() -> dict[str, int]:
    """Values withheld since this process started, by action."""
    with _WITHHELD_LOCK:
        return dict(_WITHHELD)


def _count_withheld(action: str, n: int, *, expected: bool) -> None:
    with _WITHHELD_LOCK:
        _WITHHELD[action] = _WITHHELD.get(action, 0) + n
    if not expected:  # a fixed word and a listed action name: nothing of the value
        _log.warning("audit_detail_withheld action=%s n=%d", action, n)


def _written_by_application() -> bool:
    """Was record() called by application code (balm.*, deploy.*), or by a
    test that writes a row by hand? Only asked under test."""
    frame = sys._getframe(2)
    while frame is not None:
        name = frame.f_globals.get("__name__", "")
        if name not in _FORWARDERS:
            return name in ("balm", "deploy") or name.startswith(("balm.", "deploy."))
        frame = frame.f_back
    return False


def _admit(action, target_type, target_id, meta, *, raising: bool):
    """-> (action, target_type, target_id, meta) as they may be written.

    Everything the list in audit_fields does not allow is taken out: raised
    on when `raising`, otherwise replaced by WITHHELD (a value, a target id)
    or dropped (an unlisted field: its name could carry something too) and
    counted. The messages name listed things only, never a value."""
    entry = audit_fields.REGISTRY.get(action) if isinstance(action, str) else None
    if entry is None:
        if raising:
            named = action if isinstance(action, str) and _ACTION_RE.fullmatch(action) else "this"
            raise AuditMetaError(f"audit action {named} is not registered" + _HOW)
        _count_withheld(UNREGISTERED_ACTION, 1, expected=False)
        return UNREGISTERED_ACTION, None, None, {WITHHELD_COUNT: 1}
    unexpected = 0   # not allowed and not known about
    pending = 0      # known call sites that still pass something not allowed

    def refuse(what: str) -> None:
        nonlocal unexpected
        if raising:
            raise AuditMetaError(f"audit {action}: {what}" + _HOW)
        unexpected += 1

    # ---- target
    if target_type is not None and target_type not in entry["targets"]:
        refuse("target type is not registered")
        target_type = None
        if target_id is not None:
            target_id = WITHHELD
    elif target_id is not None:
        kind = entry["targets"].get(target_type)   # None: no target type, or one that takes no id
        if not (isinstance(target_id, str) and kind is not None
                and audit_fields.allows(kind, target_id)):
            if not audit_fields.is_pending(action, "@target"):
                refuse("target id is not an id minted here or a registered code")
                target_id = WITHHELD
            elif not raising:
                pending += 1
                target_id = WITHHELD
    # ---- detail
    out = None
    if meta is not None:
        if not isinstance(meta, dict):
            refuse("detail is not a dict")
            meta = {}
        out = {}
        for key, value in meta.items():
            plain = isinstance(key, str) and _PLAIN_NAME.fullmatch(key) is not None
            if isinstance(key, str) and key in entry["fields"]:
                kind = entry["fields"][key]
            elif (isinstance(key, str) and entry["numbered"] is not None
                    and entry["numbered"].fullmatch(key)):
                kind = audit_fields.COUNT
            elif isinstance(key, str) and audit_fields.is_pending(action, key):
                if raising:   # under test: as the call site's own tests expect it
                    _validate(action, {key: value})
                    out[key] = value
                else:
                    pending += 1
                    out[key] = WITHHELD
                continue
            else:
                refuse(f"field {key if plain else '(unnamed)'} is not registered")
                continue
            if isinstance(value, (bool, int)):
                out[key] = value
            elif isinstance(value, float) and math.isfinite(value):
                out[key] = value
            elif isinstance(value, str) and audit_fields.allows(kind, value):
                out[key] = value
            else:
                refuse(f"value of {key} is not a number, a yes/no or a registered code")
                out[key] = WITHHELD
    if unexpected or pending:
        out = dict(out or {})
        out[WITHHELD_COUNT] = unexpected + pending
        if pending:
            _count_withheld(action, pending, expected=True)
        if unexpected:
            _count_withheld(action, unexpected, expected=False)
    return action, target_type, target_id, out


def record(
    actor_id: str | None,
    action: str,
    *,
    subject_user_id: str | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
    meta: dict | None = None,
    ip: str | None = None,
) -> int:
    """Append an audit event; returns its seq. What is written is what
    audit_fields allows for this action (see the module notes): in
    production the rest is withheld and counted, and this never raises on
    the detail; under test it raises AuditMetaError. The mirror line is on
    disk before the row is inserted: a mirror write error raises (OSError)
    with nothing inserted, so the action fails rather than go unmirrored.
    Filesystem and DB commits are not atomic together: a later DB failure
    can leave a mirror orphan, which verify_chain detects and never
    silently repairs (the operator does: deploy/ops.py mirror-repair)."""
    if not strict():
        action, target_type, target_id, meta = _admit(
            action, target_type, target_id, meta, raising=False)
    elif _written_by_application():
        action, target_type, target_id, meta = _admit(
            action, target_type, target_id, meta, raising=True)
    else:
        _validate(action, meta)  # a row a test writes by hand: shape only
    con = db.get_db()
    ts = db.now_iso()
    with db.tx(con):
        # BEGIN IMMEDIATE holds the write lock, so MAX(seq)+1 is race-free and
        # the row is inserted once with its final hash (triggers forbid UPDATE).
        row = con.execute("SELECT COALESCE(MAX(seq),0) AS m FROM audit_log").fetchone()
        seq = row["m"] + 1
        prev = con.execute(
            "SELECT hash FROM audit_log WHERE seq=?", (seq - 1,)
        ).fetchone()
        prev_hash = prev["hash"] if prev else ZERO_HASH
        event = {
            "seq": seq,
            "ts": ts,
            "actor_id": actor_id,
            "action": action,
            "subject_user_id": subject_user_id,
            "target_type": target_type,
            "target_id": target_id,
            "meta": meta,
            "ip": hash_ip(ip),
            "prev_hash": prev_hash,
        }
        h = hashlib.sha256(canonical(event).encode("ascii")).hexdigest()
        full = dict(event)
        full["hash"] = h
        day = ts.split("T")[0].replace("-", "")
        # The mirror line first: on disk before the row exists, and taken out
        # again if the row cannot be inserted (see _mirror_line).
        with _mirror_line(_MIRROR_DIR and _MIRROR_DIR / f"audit-{day}.jsonl",
                          canonical(full) + "\n"):
            con.execute(
                "INSERT INTO audit_log(seq, ts, actor_id, action, subject_user_id,"
                " target_type, target_id, meta_json, ip_hmac, prev_hash, hash)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    seq,
                    ts,
                    actor_id,
                    action,
                    subject_user_id,
                    target_type,
                    target_id,
                    canonical(meta) if meta is not None else None,
                    hash_ip(ip),
                    prev_hash,
                    h,
                ),
            )
    return seq


@contextmanager
def _mirror_line(path: Path | None, line: str):
    """Append one line to the mirror file and run the block that inserts its
    row. The line is written, synced to disk and the file closed BEFORE the
    block runs, so the mirror can never be behind the database: a line that
    cannot be written (full disk, quota, I/O error) raises here, nothing is
    inserted, and the action that asked for the audit row fails with it.

    Nothing half-written stays: a failed write is cut back to the size the
    file had, and so is the whole line when the insert itself fails. If the
    outer transaction fails later, undo our own tail while still holding the
    writer lock. A process death or implicit rollback that already released
    the lock can still leave a line with no row, which both verifiers report and
    the operator repairs (deploy/ops.py mirror-repair). No mirror configured
    (path None): only the block runs."""
    if path is None:
        yield
        return
    data = line.encode("utf-8")
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o666)
    before = None
    try:
        # At the end explicitly: some systems check a size limit against the
        # descriptor's position, which append mode alone leaves at 0.
        before = os.lseek(fd, 0, os.SEEK_END)
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view):]
        os.fsync(fd)
        if before == 0:  # a new day's file: its name must be on disk too
            folder = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(folder)
            finally:
                os.close(folder)
    except BaseException:
        try:
            if before is not None:
                os.ftruncate(fd, before)
        except OSError:
            pass
        try:
            os.close(fd)
        except OSError:
            pass
        raise
    def undo_line():
        # Never truncate a different line, even one with exactly the same size.
        try:
            with path.open("r+b") as mirror:
                if mirror.seek(0, os.SEEK_END) != before + len(data):
                    return
                mirror.seek(before)
                if mirror.read() == data:
                    mirror.truncate(before)
                    os.fsync(mirror.fileno())
        except OSError:
            pass  # the independent mirror verifier still detects a discrepancy

    try:
        os.close(fd)
        yield
    except BaseException:
        undo_line()
        raise
    else:
        db.on_rollback(db.get_db(), undo_line)


def _row_event(row) -> tuple[dict, str]:
    meta = json.loads(row["meta_json"]) if row["meta_json"] else None
    event = {
        "seq": row["seq"],
        "ts": row["ts"],
        "actor_id": row["actor_id"],
        "action": row["action"],
        "subject_user_id": row["subject_user_id"],
        "target_type": row["target_type"],
        "target_id": row["target_id"],
        "meta": meta,
        "ip": row["ip_hmac"],
        "prev_hash": row["prev_hash"],
    }
    return event, row["hash"]


def verify_chain(from_seq: int = 1) -> VerifyResult:
    """Verify row hashes + prev links + the JSONL mirror. Detects a tampered
    row, a tampered/missing mirror line, a deleted DB tail row that still
    exists in the mirror (QC-2), and mirror ghost lines with no DB row
    (QC-9)."""
    if type(from_seq) is not int or from_seq < 1:
        raise ValueError("from_seq must be a positive integer")
    con = db.get_db()
    mirror: dict[int, str] = {}
    if _MIRROR_DIR is None or not _MIRROR_DIR.is_dir():
        return VerifyResult(False, 0, from_seq)
    try:
        for f in sorted(_MIRROR_DIR.glob("audit-*.jsonl")):
            with f.open(encoding="utf-8") as stream:
                for raw_line in stream:
                    line = raw_line.rstrip("\n")
                    obj = json.loads(line)
                    seq = obj.get("seq") if isinstance(obj, dict) else None
                    if type(seq) is not int or seq < 1:
                        return VerifyResult(False, 0, from_seq)
                    if seq in mirror:
                        return VerifyResult(False, 0, seq)
                    mirror[seq] = line
    except (OSError, UnicodeError, ValueError, TypeError):
        # A corrupt line can be the ONLY surviving evidence of a deleted tail.
        # Never silently skip it, including during partial verification (REF-8).
        return VerifyResult(False, 0, from_seq)
    prev_hash = ZERO_HASH if from_seq <= 1 else None
    if from_seq > 1:
        previous = con.execute("SELECT hash FROM audit_log WHERE seq=?", (from_seq - 1,)).fetchone()
        if previous is None:
            return VerifyResult(False, 0, from_seq)
        prev_hash = previous["hash"]
    checked = 0
    expected_seq = from_seq
    db_seqs: set[int] = set()
    for row in con.execute(
        "SELECT * FROM audit_log WHERE seq>=? ORDER BY seq", (from_seq,)
    ):
        try:
            event, stored_hash = _row_event(row)
        except (ValueError, TypeError):
            return VerifyResult(False, checked, row["seq"])
        db_seqs.add(row["seq"])
        if row["seq"] != expected_seq or row["prev_hash"] != prev_hash:
            return VerifyResult(False, checked, row["seq"])
        calc = hashlib.sha256(canonical(event).encode("ascii")).hexdigest()
        if calc != stored_hash:
            return VerifyResult(False, checked, row["seq"])
        full = dict(event)
        full["hash"] = stored_hash
        line = mirror.get(row["seq"])
        if line is None or line != canonical(full):
            return VerifyResult(False, checked, row["seq"])
        prev_hash = stored_hash
        checked += 1
        expected_seq += 1
    # QC-2/QC-9: the mirror is tamper evidence, so rows the mirror has but
    # the DB does not (deleted tail, ghost line) must fail verification.
    mirror_only = {s for s in mirror if s >= from_seq} - db_seqs
    if mirror_only:
        return VerifyResult(False, checked, min(mirror_only))
    return VerifyResult(True, checked, None)


def for_subject(
    user_id: str, limit: int = 100, before_seq: int | None = None
) -> list[dict]:
    con = db.get_db()
    if before_seq is None:
        rows = con.execute(
            "SELECT * FROM audit_log WHERE subject_user_id=? ORDER BY seq DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()
    else:
        rows = con.execute(
            "SELECT * FROM audit_log WHERE subject_user_id=? AND seq<?"
            " ORDER BY seq DESC LIMIT ?",
            (user_id, before_seq, limit),
        ).fetchall()
    out = []
    for row in rows:
        event, stored_hash = _row_event(row)
        event["hash"] = stored_hash
        out.append(event)
    return out


def last_seq() -> int:
    con = db.get_db()
    row = con.execute("SELECT MAX(seq) AS m FROM audit_log").fetchone()
    return row["m"] or 0
