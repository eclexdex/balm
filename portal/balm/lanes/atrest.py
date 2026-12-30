"""balm.lanes.atrest — what lanes share to keep clinical facts out of plain
columns (security review 2026-11-10, finding H5).

No cipher, key store or derivation of its own: every value is sealed by the
owner's existing UserKey (balm.core.crypto), and tags follow the scheme the
Genomics lane already uses (balm/lanes/genomics/engine/storage.py).

sealed facts   seal() / open_facts(). One small JSON object per row, in a
               column of its own, bound to lane, table, owner and row id.
               open_facts() never answers from an old plain column: a row whose
               facts are missing or do not open is an error (SealedRowError).
keyed tags     index_key() / tag(). A random key per person and lane, itself
               sealed by the person's key and kept in <lane>_secrets; a tag is
               a 128-bit HMAC of field and value under it. A tag lets a row be
               found by an exact value, and a duplicate be refused, without the
               value being readable. It shows that two rows of ONE person hold
               the same value in one field; it shows nothing across people.
ordering       ordered(). Sorts opened rows exactly as SQLite's ORDER BY did
               when the value was a plain column (NULL lowest, text by code
               point), so a list keeps the order it always had.
backfill       backfill(). At start-up, before any request or job runs, rows
               written before the facts were sealed are converted under their
               owner's key: one UPDATE per row seals the facts and empties the
               plain columns, so a row is either wholly old or wholly new.
               Rows are committed in batches; an interrupted run is finished by
               the next start; a finished one is a no-op. Anything that cannot
               be converted stops start-up: no row is dropped and none is left
               to be read in the old way.
"""
from __future__ import annotations

import hmac
import re
import secrets
from typing import Callable, Iterable, NamedTuple

from balm.core import crypto, db

BATCH = 200
_IDENT = re.compile(r"[a-z][a-z0-9_]*\Z")


class SealedRowError(RuntimeError):
    """A row's sealed facts are missing, do not open or are not an object."""

    def __init__(self, what: str = "sealed_row_unreadable"):
        super().__init__(what)


class BackfillError(RuntimeError):
    """The start-up backfill of one lane did not finish. The text names the
    lane only: never a row, a value or the reason (it reaches the log)."""

    def __init__(self, lane: str):
        super().__init__(f"{lane}_migration_failed")


def _ident(name: str) -> str:
    if not isinstance(name, str) or not _IDENT.match(name):
        raise ValueError("bad table or lane name")
    return name


# ------------------------------------------------------------- sealed facts
def aad(lane: str, table: str, user_id: str, row_id) -> str:
    return f"{lane}:{table}:facts:{user_id}:{row_id}"


def seal(ukey, lane: str, table: str, user_id: str, row_id, facts: dict) -> bytes:
    if ukey is None:
        raise SealedRowError("encryption_required")
    if not isinstance(facts, dict):
        raise SealedRowError("facts_must_be_an_object")
    return ukey.seal_json(facts, aad(lane, table, user_id, row_id))


def open_facts(ukey, lane: str, table: str, user_id: str, row_id, blob) -> dict:
    """The sealed facts of one row. Fails closed: no blob, a blob that does
    not open under this owner and row, or one that is not an object, raises."""
    if ukey is None or blob is None:
        raise SealedRowError()
    try:
        facts = ukey.open_json(bytes(blob), aad(lane, table, user_id, row_id))
    except Exception:  # noqa: BLE001 - wrong key, wrong row, damaged bytes
        raise SealedRowError() from None
    if not isinstance(facts, dict):
        raise SealedRowError()
    return facts


# --------------------------------------------------------------- keyed tags
def secrets_sql(lane: str) -> str:
    """The lane's key table (one row per person), for its migrations."""
    return (f"CREATE TABLE {_ident(lane)}_secrets("
            "user_id TEXT PRIMARY KEY, index_key_enc BLOB NOT NULL)")


def _index_aad(lane: str, user_id: str) -> str:
    return f"{lane}:index:{user_id}"


def index_key(con, ukey, user_id: str, lane: str, *, active_only: bool = True,
              create: bool = True) -> bytes | None:
    """The person's tag key for one lane, made on first use.

    `active_only` (the default) refuses to make one for an account that is
    disabled or deleted, so a late write cannot bring a deleted account's
    key row back. The start-up backfill passes False: it converts rows of
    accounts that still exist, disabled ones included.

    `create=False` is for reads: when the person has no key yet nothing was
    ever tagged for them, so None is returned and nothing is written."""
    if ukey is None:
        raise SealedRowError("encryption_required")
    table = f"{_ident(lane)}_secrets"
    row = con.execute(f"SELECT index_key_enc FROM {table} WHERE user_id=?",
                      (user_id,)).fetchone()
    if row is None and not create:
        return None
    if row is None:
        with db.tx(con):
            if active_only:
                crypto.require_active_user(user_id, con)
            row = con.execute(f"SELECT index_key_enc FROM {table} WHERE user_id=?",
                              (user_id,)).fetchone()
            if row is None:
                key = secrets.token_bytes(32)
                con.execute(f"INSERT INTO {table}(user_id, index_key_enc) VALUES(?,?)",
                            (user_id, ukey.seal(key, _index_aad(lane, user_id))))
                return key
    try:
        key = ukey.open(bytes(row["index_key_enc"]), _index_aad(lane, user_id))
    except Exception:  # noqa: BLE001
        raise SealedRowError("index_key_unreadable") from None
    if len(key) != 32:
        raise SealedRowError("index_key_unreadable")
    return key


def tag(key: bytes, field: str, value) -> bytes | None:
    """Equality tag of one value in one field (None for no value). Same
    construction as balm.lanes.genomics.engine.storage.tag."""
    if value is None or value == "":
        return None
    if not key or len(key) != 32:
        raise SealedRowError("index_key_unreadable")
    return hmac.digest(key, field.encode() + b"\0" + str(value).encode(), "sha256")[:16]


# ----------------------------------------------------------------- ordering
def _rank(value):
    """SQLite's cross-type order: NULL, then numbers, then text, then blobs.
    Text compares by code point, which is the order of its UTF-8 bytes."""
    if value is None:
        return (0, 0)
    if isinstance(value, bool):
        return (1, int(value))
    if isinstance(value, (int, float)):
        return (1, value)
    if isinstance(value, str):
        return (2, value)
    return (3, bytes(value))


def ordered(rows: Iterable, *keys) -> list:
    """Rows sorted as `ORDER BY k1 [DESC], k2 [DESC], ...` sorted them.
    Each key is (getter, "asc" | "desc"). End with a unique key (the id), as
    the SQL did, so the order is total."""
    out = list(rows)
    for getter, direction in reversed(keys):
        if direction not in ("asc", "desc"):
            raise ValueError("direction must be asc or desc")
        out.sort(key=lambda row, g=getter: _rank(g(row)), reverse=direction == "desc")
    return out


# ----------------------------------------------------------------- backfill
class Step(NamedTuple):
    """One table to convert.

    pending  SQL condition that is true for a row not yet converted.
    convert  convert(con, row, ukey): exactly one UPDATE that seals the row
             and empties its plain columns, after which `pending` is false.
    owner    the column that holds the owner's user id."""
    table: str
    pending: str
    convert: Callable
    owner: str = "user_id"


def owner_key(con, user_id: str):
    """The existing key of an account that owns rows to convert.

    keyring.for_user() guards NEW writes: it refuses a disabled account and
    makes a key when there is none. Neither is right here. The backfill
    re-seals rows that already exist, for accounts that still exist (an admin
    can disable an account and enable it again; its records stay), and a row
    whose owner has no key must never be sealed under a fresh one. So this
    asks the keyring for the stored key (keyring.existing), which refuses
    when the account was deleted (its key is shredded) or has no key."""
    return crypto.keyring.existing(user_id)


def _row_done(row) -> None:
    """Called after each converted row (a seam for the interrupted-run test)."""


def backfill(lane: str, steps: Iterable[Step], *, batch: int | None = None) -> int:
    """Convert every pending row of `steps`; returns how many were converted.
    `batch` rows are committed at a time (BATCH when not given).

    Each batch is one transaction, so a stop in the middle (a crash, a kill, a
    full disk) leaves only whole rows: converted ones stay, the rest are still
    pending and the next start takes them. secure_delete clears the old cells
    and index entries, and a checked wal_checkpoint(TRUNCATE) removes the
    write-ahead frames that still held them. A busy checkpoint or any failure
    raises BackfillError, which stops start-up: resolve it and start again."""
    con = db.get_db()
    batch = int(batch or BATCH)
    keys: dict = {}
    done = 0
    try:
        con.execute("PRAGMA secure_delete=ON")
        for step in steps:
            table, owner = _ident(step.table), _ident(step.owner)
            while True:
                with db.tx(con):
                    rows = con.execute(
                        f"SELECT rowid AS _rowid, * FROM {table} WHERE {step.pending}"
                        " ORDER BY rowid LIMIT ?", (int(batch),)).fetchall()
                    for row in rows:
                        uid = row[owner]
                        if uid not in keys:
                            keys[uid] = owner_key(con, uid)
                        step.convert(con, row, keys[uid])
                        if con.execute(f"SELECT 1 FROM {table} WHERE rowid=? AND ({step.pending})",
                                       (row["_rowid"],)).fetchone() is not None:
                            raise SealedRowError("row_not_converted")
                        _row_done(row)
                done += len(rows)
                if len(rows) < int(batch):
                    break
        # also on a start that converted nothing: a start before this one may
        # have committed its rows and then found the checkpoint busy
        if con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] != 0:
            raise SealedRowError("checkpoint_busy")
    except BaseException as exc:
        if not isinstance(exc, Exception):
            raise  # KeyboardInterrupt / SystemExit: not ours to rename
        raise BackfillError(lane) from None
    return done


def pending_count(steps: Iterable[Step]) -> int:
    """How many rows are still in the old shape (0 after a finished backfill)."""
    con = db.get_db()
    return sum(con.execute(f"SELECT COUNT(*) FROM {_ident(s.table)} WHERE {s.pending}").fetchone()[0]
               for s in steps)
