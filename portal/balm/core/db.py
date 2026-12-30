"""balm.core.db — SQLite access (CONTRACT §3).

get_db() -> sqlite3.Connection (WAL, foreign_keys ON, row_factory Row)
tx() context manager (BEGIN IMMEDIATE / COMMIT / ROLLBACK)
register_migrations(prefix, steps) — lane tables MUST start with <prefix>_.
Migrations run in order at startup, recorded in schema_migrations.
"""
from __future__ import annotations

import hashlib
import re
import sqlite3
import threading
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

_LOCK = threading.Lock()
_PATH: str | None = None
_LOCAL = threading.local()
_ALL: dict[int, sqlite3.Connection] = {}  # conn obj id -> conn (for close_all)


class _ThreadConnection:
    """Kept in _LOCAL beside the thread's connection (ERRATA E41). CPython
    drops a thread's threading.local values when the thread ends, so this is
    freed then and closes the connection: a helper turn thread or an idle
    request worker that ends no longer leaves its connection (two file
    descriptors) open in _ALL for the life of the process."""

    __slots__ = ("conn",)

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def __del__(self):
        try:
            _release(self.conn)
        except Exception:  # noqa: BLE001 — interpreter shutdown: nothing to release
            pass


def _release(conn: sqlite3.Connection) -> None:
    # Takes no lock: it runs wherever the thread's locals are dropped, which
    # includes close_all_locked() under _LOCK. id(conn) cannot be reused
    # while conn is alive, so this removes only conn's own entry.
    if _ALL.get(id(conn)) is conn:
        _ALL.pop(id(conn), None)
    try:
        conn.close()  # rolls back a transaction the thread left open
    except sqlite3.Error:
        pass

# Close guard: called (NOT under _LOCK) before any existing connection is
# closed. balm.core.jobs registers its worker stop here so connections are
# never closed underneath a live jobs worker (that is a sqlite
# use-after-free -> SIGSEGV, reproduced in tmp/CORE-FIX-C/repro_segfault2.py).
_CLOSE_GUARD: Callable[[], None] | None = None


def set_close_guard(fn: Callable[[], None] | None) -> None:
    """Register a callable run before connections are closed (jobs uses
    this to join its workers first). Must not call back into open()/close()."""
    global _CLOSE_GUARD
    _CLOSE_GUARD = fn


def _run_close_guard() -> None:
    if _CLOSE_GUARD is not None:
        # A failed worker join must leave its connections open, not turn a
        # shutdown failure into a possible sqlite use-after-free.
        _CLOSE_GUARD()

CORE_MIGRATIONS: list[tuple[int, str]] = [
    (
        1,
        """
CREATE TABLE users (
    id TEXT PRIMARY KEY,
    email TEXT UNIQUE NOT NULL,
    display_name TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'member',
    password_hash TEXT NOT NULL,
    totp_secret TEXT,
    totp_enrolled INTEGER NOT NULL DEFAULT 0,
    totp_step_used INTEGER NOT NULL DEFAULT 0,
    disabled INTEGER NOT NULL DEFAULT 0,
    created TEXT NOT NULL
);
CREATE TABLE user_keys (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    wrapped BLOB NOT NULL,
    created TEXT NOT NULL
);
CREATE TABLE blobs (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    mime TEXT NOT NULL,
    size INTEGER NOT NULL,
    meta_enc BLOB NOT NULL,
    dek_wrapped BLOB NOT NULL,
    created TEXT NOT NULL
);
CREATE INDEX blobs_user ON blobs(user_id, kind);
CREATE TABLE sessions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    csrf TEXT NOT NULL,
    created TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    expires_abs TEXT NOT NULL,
    revoked INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE invites (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL,
    role TEXT NOT NULL,
    display_name TEXT,
    token_hash TEXT UNIQUE NOT NULL,
    created TEXT NOT NULL,
    expires TEXT NOT NULL,
    used INTEGER NOT NULL DEFAULT 0,
    revoked INTEGER NOT NULL DEFAULT 0,
    invited_by TEXT
);
CREATE TABLE login_challenges (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    created TEXT NOT NULL,
    expires TEXT NOT NULL
);
CREATE TABLE enrollments (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    secret TEXT NOT NULL,
    created TEXT NOT NULL,
    expires TEXT NOT NULL
);
CREATE TABLE recovery_codes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    code_hash TEXT NOT NULL,
    used INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE login_fails (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    key_hmac TEXT NOT NULL,
    ts TEXT NOT NULL
);
CREATE INDEX login_fails_lookup ON login_fails(kind, key_hmac, ts);
CREATE TABLE audit_log (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    actor_id TEXT,
    action TEXT NOT NULL,
    subject_user_id TEXT,
    target_type TEXT,
    target_id TEXT,
    meta_json TEXT,
    ip_hmac TEXT,
    prev_hash TEXT NOT NULL,
    hash TEXT NOT NULL
);
CREATE TRIGGER audit_no_update BEFORE UPDATE ON audit_log
BEGIN
    SELECT RAISE(ABORT, 'audit_log is append-only');
END;
CREATE TRIGGER audit_no_delete BEFORE DELETE ON audit_log
BEGIN
    SELECT RAISE(ABORT, 'audit_log is append-only');
END;
CREATE TABLE timeline_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    card TEXT NOT NULL,
    kind TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    title_enc BLOB NOT NULL,
    ref_type TEXT NOT NULL,
    ref_id TEXT NOT NULL,
    created TEXT NOT NULL
);
CREATE INDEX timeline_user ON timeline_events(user_id, occurred_at);
CREATE TABLE consents (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    scope TEXT NOT NULL,
    allowed INTEGER NOT NULL DEFAULT 0,
    updated TEXT NOT NULL,
    PRIMARY KEY (user_id, scope)
);
CREATE TABLE consent_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    scope TEXT NOT NULL,
    allowed INTEGER NOT NULL,
    actor_id TEXT,
    ts TEXT NOT NULL
);
CREATE TABLE jobs (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    status TEXT NOT NULL,
    progress_pct INTEGER NOT NULL DEFAULT 0,
    progress_stage TEXT,
    payload_enc BLOB NOT NULL,
    result_enc BLOB,
    error TEXT,
    created TEXT NOT NULL,
    updated TEXT NOT NULL
);
CREATE INDEX jobs_status ON jobs(status, created);
CREATE TABLE home_layout (
    user_id TEXT PRIMARY KEY,
    kinds_json TEXT NOT NULL
);
CREATE TABLE app_config (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL
);
CREATE TABLE export_downloads (
    job_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    downloaded_at TEXT NOT NULL
);
CREATE TABLE user_shredded (
    user_id TEXT PRIMARY KEY,
    shredded_at TEXT NOT NULL
);
""",
    ),
    (
        # QC-4/QC-5/QL-3 (CORE-FIX): at-rest columns. users.totp_secret is
        # never populated again (kept for schema compat, NULLed by v3);
        # jobs.error carries only a machine code, the detail is sealed.
        2,
        """
ALTER TABLE users ADD COLUMN totp_secret_enc BLOB;
ALTER TABLE jobs ADD COLUMN error_enc BLOB;
""",
    ),
    (
        # QC-4/QC-5/QL-3 backfill of pre-fix rows (needs the master key, so
        # this is a Python step, not SQL): sessions re-keyed to sha256(sid),
        # TOTP secrets sealed under the master key, plaintext job error text
        # sealed. balm.core.crypto MUST be configured before migrations run
        # (balm.core.web.create_app configures crypto before db.open).
        3,
        "_migrate_v3_at_rest",
    ),
    (
        # ONB-FLOW: first-login onboarding state (art -> consult -> tune ->
        # done; balm/core/onboard_flow.py owns every write). New accounts
        # start at 'art'; every account that exists when this step runs is
        # backfilled to 'done' (existing users are not onboards). A CORE
        # step on purpose: the QC-3 lane authorizer denies ALTER/UPDATE of
        # users from any lane prefix (probe: tmp/ONB-FLOW/probe_authorizer.py).
        4,
        """
ALTER TABLE users ADD COLUMN onboarding_state TEXT NOT NULL DEFAULT 'art';
UPDATE users SET onboarding_state='done';
""",
    ),
    (
        # Security review H5 (2026-11-10): WHEN a timeline event happened is
        # sealed. Lanes pass the date of the visit, the lab draw, the scan,
        # the day a medicine was started: occurred_at held those clinical
        # dates in plain text beside the card and kind. occurred_enc holds it
        # now (the owner's key, AAD timeline:<id>:occurred, written by
        # balm/core/timeline.py). occurred_at stays in the schema, always
        # empty; the triggers refuse a write that fills it or, after the row
        # exists, leaves the sealed value out.
        5,
        """
ALTER TABLE timeline_events ADD COLUMN occurred_enc BLOB;
CREATE TRIGGER timeline_sealed_insert BEFORE INSERT ON timeline_events
WHEN NEW.occurred_at <> ''
BEGIN
    SELECT RAISE(ABORT, 'timeline_sealed_required');
END;
CREATE TRIGGER timeline_sealed_update BEFORE UPDATE ON timeline_events
WHEN NEW.occurred_at <> '' OR NEW.occurred_enc IS NULL
BEGIN
    SELECT RAISE(ABORT, 'timeline_sealed_required');
END;
""",
    ),
    (
        # H5 backfill of events written before step 5 (needs each owner's
        # key, so a Python step): one transaction, all rows or none.
        6,
        "_migrate_v6_timeline_at_rest",
    ),
    (
        # H5, what an event points at: ref_id stays plain only for an id BALM
        # minted itself (a row, a job, a stored file). A reference from
        # outside (a trial number, a paper's id: which trial or paper a person
        # saved) is sealed in ref_enc and the plain column is empty
        # (balm/core/timeline.py decides, by timeline.is_minted). The triggers
        # are replaced by ones that also refuse a plain ref_id which cannot be
        # a minted id: shorter than 16 characters, or holding anything but
        # lower-case letters, digits and "_".
        7,
        """
ALTER TABLE timeline_events ADD COLUMN ref_enc BLOB;
DROP TRIGGER timeline_sealed_insert;
DROP TRIGGER timeline_sealed_update;
CREATE TRIGGER timeline_sealed_insert BEFORE INSERT ON timeline_events
WHEN NEW.occurred_at <> ''
  OR (NEW.ref_id <> '' AND (LENGTH(NEW.ref_id) < 16 OR NEW.ref_id GLOB '*[^0-9a-z_]*'))
BEGIN
    SELECT RAISE(ABORT, 'timeline_sealed_required');
END;
CREATE TRIGGER timeline_sealed_update BEFORE UPDATE ON timeline_events
WHEN NEW.occurred_at <> '' OR NEW.occurred_enc IS NULL
  OR (NEW.ref_id <> '' AND (LENGTH(NEW.ref_id) < 16 OR NEW.ref_id GLOB '*[^0-9a-z_]*'))
BEGIN
    SELECT RAISE(ABORT, 'timeline_sealed_required');
END;
""",
    ),
    (
        # backfill for step 7: seal the references from outside that events
        # written before it hold in plain text (one transaction, as step 6)
        8,
        "_migrate_v8_timeline_refs",
    ),
    (
        # Purge queue contains only server-minted blob IDs, never keys or names.
        9,
        """
CREATE TABLE blob_unlinks (
    id TEXT NOT NULL PRIMARY KEY CHECK(length(id)=32 AND id NOT GLOB '*[^0-9a-f]*')
);
""",
    ),
]

# Audit append-only guards. QC-1: recursive_triggers (set in _connect) makes
# REPLACE fire the delete trigger; the BEFORE INSERT trigger enforces chain
# continuity (seq contiguity + prev_hash linkage) in-DB for EVERY writer.
# QC-3: assert_core_triggers() re-creates them at every startup, so a lane
# migration (or any DROP TRIGGER) cannot permanently remove the guard.
_AUDIT_TRIGGER_SQL = """
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit_log
BEGIN
    SELECT RAISE(ABORT, 'audit_log is append-only');
END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit_log
BEGIN
    SELECT RAISE(ABORT, 'audit_log is append-only');
END;
CREATE TRIGGER IF NOT EXISTS audit_insert_guard BEFORE INSERT ON audit_log
WHEN NEW.seq <> (SELECT COALESCE(MAX(seq), 0) + 1 FROM audit_log)
  OR NEW.prev_hash IS NOT COALESCE(
        (SELECT hash FROM audit_log WHERE seq = NEW.seq - 1),
        '0000000000000000000000000000000000000000000000000000000000000000'
     )
BEGIN
    SELECT RAISE(ABORT, 'audit_log insert breaks chain continuity');
END;
"""


def assert_core_triggers(con: sqlite3.Connection | None = None) -> None:
    """Verify the actual target AND body; atomically repair absent/shadowed guards.

    IF NOT EXISTS alone trusts an attacker's same-named no-op trigger (REF-4).
    Never leave a window between DROP and replacement, even on legacy DBs.
    """
    con = con or get_db()
    def normalized(sql):
        return " ".join(sql.replace("IF NOT EXISTS ", "").rstrip(";\n ").split())

    with tx(con):
        for statement in _sql_statements(_AUDIT_TRIGGER_SQL):
            match = re.search(r"CREATE TRIGGER IF NOT EXISTS (\w+)", statement)
            if match is None:
                raise RuntimeError("invalid trusted audit guard definition")
            name = match.group(1)
            row = con.execute(
                "SELECT tbl_name, sql FROM sqlite_master WHERE type='trigger' AND name=?",
                (name,),
            ).fetchone()
            if row is None or row["tbl_name"] != "audit_log" or normalized(row["sql"]) != normalized(statement):
                con.execute(f'DROP TRIGGER IF EXISTS "{name}"')
                con.execute(statement)
            actual = con.execute(
                "SELECT tbl_name, sql FROM sqlite_master WHERE type='trigger' AND name=?",
                (name,),
            ).fetchone()
            if actual is None or actual["tbl_name"] != "audit_log" or normalized(actual["sql"]) != normalized(statement):
                raise RuntimeError("audit guard verification failed")


def _migrate_v3_at_rest(con: sqlite3.Connection) -> None:
    from . import crypto

    if not crypto.master_loaded():
        raise crypto.CryptoError(
            "master key must be configured before at-rest migrations run"
        )
    # QC-4: sessions re-keyed to sha256(cookie value); cookie values unchanged
    rows = con.execute("SELECT id FROM sessions").fetchall()
    for r in rows:
        con.execute(
            "UPDATE sessions SET id=? WHERE id=?",
            (hashlib.sha256(r["id"].encode()).hexdigest(), r["id"]),
        )
    # QC-5: seal every plaintext TOTP secret under the master key
    rows = con.execute(
        "SELECT id, totp_secret FROM users WHERE totp_secret IS NOT NULL"
    ).fetchall()
    for r in rows:
        enc = crypto.master_seal(r["totp_secret"].encode(), f"totp:{r['id']}")
        con.execute(
            "UPDATE users SET totp_secret_enc=?, totp_secret=NULL WHERE id=?",
            (enc, r["id"]),
        )
    # QL-3: seal existing plaintext job error text; keep a machine code only
    rows = con.execute(
        "SELECT id, error FROM jobs WHERE error IS NOT NULL"
    ).fetchall()
    for r in rows:
        enc = crypto.master_seal(r["error"][:500].encode("utf-8"),
                                 f"job:{r['id']}:error")
        con.execute(
            "UPDATE jobs SET error=?, error_enc=? WHERE id=?",
            (r["error"].split(":", 1)[0][:64], enc, r["id"]),
        )


def _migrate_v6_timeline_at_rest(con: sqlite3.Connection) -> None:
    """Seal occurred_at of every event written before core step 5, under its
    owner's existing key (crypto.keyring.existing: active or disabled, never a
    new key). Each row is one UPDATE that seals the value and empties the
    plain column; the runner commits all of them with the version row or
    none, so an interrupted run is simply run again by the next start. An
    event whose owner has no key (it cannot exist: deleting an account
    deletes its events) stops start-up rather than being dropped or left."""
    from . import crypto

    if not crypto.master_loaded():
        raise crypto.CryptoError(
            "master key must be configured before at-rest migrations run"
        )
    keys: dict = {}
    rows = con.execute(
        "SELECT id, user_id, occurred_at FROM timeline_events"
        " WHERE occurred_enc IS NULL ORDER BY id"
    ).fetchall()
    for r in rows:
        uid = r["user_id"]
        if uid not in keys:
            keys[uid] = crypto.keyring.existing(uid)
        con.execute(
            "UPDATE timeline_events SET occurred_enc=?, occurred_at='' WHERE id=?",
            (keys[uid].seal(str(r["occurred_at"]).encode("utf-8"),
                            f"timeline:{r['id']}:occurred"), r["id"]),
        )


def _migrate_v8_timeline_refs(con: sqlite3.Connection) -> None:
    """Seal ref_id of every event whose reference is not an id BALM minted
    (timeline.is_minted): one UPDATE per row seals it under the owner's
    existing key and empties the plain column. All rows or none, as step 6."""
    from . import crypto, timeline

    if not crypto.master_loaded():
        raise crypto.CryptoError(
            "master key must be configured before at-rest migrations run"
        )
    keys: dict = {}
    rows = con.execute(
        "SELECT id, user_id, ref_id FROM timeline_events"
        " WHERE ref_enc IS NULL AND ref_id <> '' ORDER BY id"
    ).fetchall()
    for r in rows:
        ref = str(r["ref_id"])
        if timeline.is_minted(ref):
            continue
        uid = r["user_id"]
        if uid not in keys:
            keys[uid] = crypto.keyring.existing(uid)
        con.execute(
            "UPDATE timeline_events SET ref_enc=?, ref_id='' WHERE id=?",
            (keys[uid].seal(ref.encode("utf-8"), f"timeline:{r['id']}:ref"), r["id"]),
        )


_REGISTRY: dict[str, list[tuple[int, object]]] = {"": list(CORE_MIGRATIONS)}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def validate_migrations(prefix: str, steps: list[tuple[int, object]]) -> None:
    """Raise ValueError if any CREATE TABLE in steps lacks the <prefix>_ rule.

    Steps are either SQL strings or ``"_migrate_<name>"`` markers resolved to
    core-internal Python callables at run time (core prefix only)."""
    if prefix and not re.fullmatch(r"[a-z][a-z0-9_]*", prefix):
        raise ValueError("invalid lane migration prefix")
    for _ver, sql in steps:
        if not isinstance(sql, str):
            raise ValueError("migration steps must be (version, sql) tuples")
        if sql.startswith("_migrate_"):
            if prefix:
                raise ValueError("python migration steps are core-only")
            continue
        for m in re.finditer(r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?\"?(\w+)\"?", sql, re.I):
            name = m.group(1)
            if prefix and not name.startswith(prefix + "_"):
                raise ValueError(
                    f"lane table {name!r} must start with prefix {prefix + '_'!r}"
                )


def register_migrations(prefix: str, steps: list[tuple[int, object]]) -> None:
    """Register lane migrations. Every CREATE TABLE in the SQL must start with
    '<prefix>_' when a prefix is given (core tables have no prefix).

    Idempotent per (prefix, version, sql): registering the exact same step
    twice in one process is a no-op; the same (prefix, version) with
    DIFFERENT sql raises ValueError (divergent history must never be
    silently re-applied)."""
    validate_migrations(prefix, steps)
    with _LOCK:
        cur = _REGISTRY.setdefault(prefix, [])
        seen = {version: sql for version, sql in cur}
        pending = []
        for version, sql in steps:
            prior = seen.get(version)
            if prior is None:
                pending.append((version, sql))
                seen[version] = sql  # also catches duplicates within `steps`
            elif prior == sql:
                continue  # exact re-registration: no-op
            else:
                raise ValueError(
                    f"migration conflict: prefix {prefix!r} version {version} "
                    "registered twice with different SQL"
                )
        cur.extend(pending)


def _connect(path: str) -> sqlite3.Connection:
    con = sqlite3.connect(
        path, check_same_thread=False, isolation_level=None, timeout=15.0
    )
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=NORMAL")
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA busy_timeout=15000")
    # QC-1: REPLACE conflict-resolution must fire DELETE triggers, else
    # INSERT OR REPLACE silently bypasses the audit append-only guards.
    con.execute("PRAGMA recursive_triggers=ON")
    # QC-11: zero overwritten/freed cell content so in-place UPDATEs of
    # sensitive columns do not leave recoverable pre-images in the file.
    con.execute("PRAGMA secure_delete=ON")
    return con


def open(path: str | Path) -> None:
    """Configure the database location (idempotent; closes old connections).

    Before closing, the close guard runs (jobs workers are joined) so no
    connection is closed while a worker thread is executing on it."""
    global _PATH
    path = str(Path(path))
    with _LOCK:
        same = _PATH == path
    if not same:
        _run_close_guard()  # outside _LOCK: workers call get_db() (takes _LOCK)
    with _LOCK:
        if _PATH == path:
            return
        close_all_locked()
        _PATH = path
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        con = get_db()  # create + run core migrations
        run_migrations(con)
    except BaseException:
        # A partially migrated path is not a successful initialization.
        # Leave committed migration history intact, but force a same-path
        # retry to reconnect and finish the remaining atomic steps.
        with _LOCK:
            close_all_locked()
            _PATH = None
        raise


def close_all_locked() -> None:
    for con in list(_ALL.values()):
        try:
            con.close()
        except sqlite3.Error:
            pass
    _ALL.clear()
    _LOCAL.conn = None
    _LOCAL.path = None
    _LOCAL.owner = None  # its connection was closed above


def close_all() -> None:
    _run_close_guard()  # join jobs workers before their connections die
    with _LOCK:
        close_all_locked()


def get_db() -> sqlite3.Connection:
    if _PATH is None:
        raise RuntimeError("db not configured; call balm.core.db.open() first")
    conn = getattr(_LOCAL, "conn", None)
    with _LOCK:
        if (conn is not None and getattr(_LOCAL, "path", None) == _PATH
                and _ALL.get(id(conn)) is conn):
            return conn
    # close_all() can clear only the calling thread's TLS. Other threads
    # may still cache a closed connection, including after a path roundtrip.
    if conn is not None:
        try:
            conn.close()
        except sqlite3.Error:
            pass
    conn = _connect(_PATH)
    _LOCAL.conn = conn
    _LOCAL.path = _PATH
    _LOCAL.owner = _ThreadConnection(conn)  # closes it when this thread ends
    with _LOCK:
        _ALL[id(conn)] = conn
    return conn


def on_rollback(con: sqlite3.Connection, undo: Callable[[], None]) -> None:
    """Bind an external write to its owning tx; joined writes unwind last-first."""
    owner = getattr(_LOCAL, "rollback", None)
    if owner is not None and owner[0] is con:
        owner[1].callback(undo)


@contextmanager
def tx(con: sqlite3.Connection | None = None):
    con = con or get_db()
    if con.in_transaction:  # join an enclosing transaction
        yield con
        return
    previous = getattr(_LOCAL, "rollback", None)
    undo = ExitStack()
    con.execute("BEGIN IMMEDIATE")
    _LOCAL.rollback = (con, undo)
    try:
        yield con
        con.execute("COMMIT")
    except BaseException:
        # Unwind only while we still own the writer lock. SQLite can already
        # have rolled back; never trim a mirror after another writer took over.
        if con.in_transaction:
            try:
                undo.close()
            finally:
                con.execute("ROLLBACK")
        raise
    finally:
        _LOCAL.rollback = previous


_NEUTRAL_ACTIONS = {
    sqlite3.SQLITE_SELECT, sqlite3.SQLITE_RECURSIVE,
}
# Deliberately NOT all SQLITE_FUNCTIONs: no extension loading, filesystem UDFs,
# eval or application-defined functions. These pure builtins support data fixes.
_LANE_FUNCTIONS = frozenset({
    "abs", "coalesce", "count", "ifnull", "length", "like", "lower", "ltrim",
    "max", "min", "nullif", "printf", "replace", "round", "rtrim", "substr",
    "substring", "sum", "total", "trim", "typeof", "upper",
})
_ALTER_FUNCTIONS = frozenset({
    "sqlite_rename_table", "sqlite_rename_column", "sqlite_rename_test",
    "sqlite_rename_quotefix", "sqlite_drop_column",
})
_SCHEMA_TABLES = {"sqlite_master", "sqlite_temp_master"}


def _lane_authorizer(prefix: str, con: sqlite3.Connection | None = None):
    """Action-aware lane scope (SQLite's argument meanings differ per action).

    The runner, not lane SQL, owns transactions and migration bookkeeping.
    Structural actions gate SQLite's implicit sqlite_master writes. A schema
    snapshot also checks ALTER's destination, which SQLite does not authorize.
    """
    indexes = {
        r[0]: r[1] for r in (con.execute(
            "SELECT name, tbl_name FROM sqlite_master WHERE type='index'"
        ) if con is not None else [])
    }
    altering = False

    def _name_ok(arg) -> bool:
        return isinstance(arg, str) and arg.startswith(prefix + "_")

    def _index_ok(name) -> bool:
        return _name_ok(name) or (isinstance(name, str) and name.startswith("idx_" + prefix + "_"))

    def auth(action, arg1, arg2, _db, _trigger):
        nonlocal altering
        if action in _NEUTRAL_ACTIONS:
            return sqlite3.SQLITE_OK
        ok = False
        if action == sqlite3.SQLITE_READ:
            # Direct migration SELECTs may read FK/core data for backfills;
            # a persistent view/trigger may NOT read core/other-lane data.
            ok = _trigger is None or _name_ok(arg1)
        elif action == sqlite3.SQLITE_FUNCTION:
            name = (arg2 or "").lower()
            ok = name in _LANE_FUNCTIONS or (altering and name in _ALTER_FUNCTIONS)
        elif action == sqlite3.SQLITE_ALTER_TABLE:
            ok = arg1 == "main" and _name_ok(arg2)
            altering = ok
        elif action in (sqlite3.SQLITE_CREATE_INDEX, sqlite3.SQLITE_DROP_INDEX):
            autoindex = isinstance(arg1, str) and arg1.startswith(f"sqlite_autoindex_{arg2}_")
            ok = _name_ok(arg2) and (_index_ok(arg1) or autoindex)
            if ok and action == sqlite3.SQLITE_CREATE_INDEX:
                indexes[arg1] = arg2
        elif action in (sqlite3.SQLITE_CREATE_TRIGGER, sqlite3.SQLITE_DROP_TRIGGER):
            ok = _name_ok(arg1) and _name_ok(arg2)
        elif action in (sqlite3.SQLITE_CREATE_VIEW, sqlite3.SQLITE_DROP_VIEW,
                        sqlite3.SQLITE_CREATE_TABLE, sqlite3.SQLITE_DROP_TABLE,
                        sqlite3.SQLITE_ANALYZE):
            ok = _name_ok(arg1)
        elif action == sqlite3.SQLITE_REINDEX:
            # Bare index name, not a table: require BOTH namespace and target.
            ok = _index_ok(arg1) and _name_ok(indexes.get(arg1))
        elif action in (sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE):
            ok = _name_ok(arg1) or (arg1 in _SCHEMA_TABLES and _trigger is None)
            # RENAME TABLE internally updates sqlite_sequence.name even for
            # a non-AUTOINCREMENT table when that catalog exists. This allow
            # lasts only for the current, already-authorized ALTER statement.
            if altering and action == sqlite3.SQLITE_UPDATE and arg1 == "sqlite_sequence" and arg2 == "name":
                ok = True
        return sqlite3.SQLITE_OK if ok else sqlite3.SQLITE_DENY

    return auth


def _sql_statements(sql: str):
    """Split using SQLite's parser boundary test (including trigger bodies).

    Unlike executescript this never implicitly commits a surrounding tx.
    """
    buf = ""
    for char in sql:
        buf += char
        if char == ";" and sqlite3.complete_statement(buf):
            yield buf.strip()
            buf = ""
    if buf.strip():
        yield buf.strip() + ";"


def _protected_schema(con, prefix):
    return {
        (r[0], r[1]): (r[2], r[3])
        for r in con.execute("SELECT type, name, tbl_name, sql FROM sqlite_master")
        if not r[2].startswith(prefix + "_")
    }


def _validate_lane_objects(con, prefix):
    """Compile deferred view/trigger programs BEFORE commit; never execute them.

    SQLite only authorizes a trigger body or view SELECT when it is used, not
    at CREATE time. EXPLAIN catches dormant cross-scope bodies as well (REF-7).
    """
    objects = con.execute(
        "SELECT type, name, tbl_name FROM sqlite_master WHERE type IN ('view','trigger')"
    ).fetchall()
    statements = []
    targets = set()
    for kind, name, table in objects:
        if not name.startswith(prefix + "_"):
            continue
        if kind == "view":
            statements.append(f'SELECT * FROM "{name.replace(chr(34), chr(34) * 2)}" LIMIT 0')
        else:
            targets.add(table)
    for table in targets:
        quoted = '"' + table.replace('"', '""') + '"'
        columns = [r[1] for r in con.execute(f"PRAGMA table_xinfo({quoted})") if r[6] == 0]
        assignments = ",".join('"' + c.replace('"', '""') + '"="' + c.replace('"', '""') + '"' for c in columns)
        statements.extend([f"EXPLAIN INSERT INTO {quoted} DEFAULT VALUES",
                           f"EXPLAIN UPDATE {quoted} SET {assignments}",
                           f"EXPLAIN DELETE FROM {quoted}"])
    con.set_authorizer(_lane_authorizer(prefix, con))
    try:
        for statement in statements:
            try:
                con.execute(statement).fetchall()
            except sqlite3.OperationalError as exc:
                # A view without an INSTEAD OF trigger cannot handle that
                # operation; nothing is deferred there that could execute.
                if "cannot modify" not in str(exc) or "because it is a view" not in str(exc):
                    raise
    finally:
        con.set_authorizer(None)


def run_migrations(con: sqlite3.Connection | None = None) -> None:
    con = con or get_db()
    con.executescript(
        "BEGIN IMMEDIATE;\n"
        "CREATE TABLE IF NOT EXISTS schema_migrations (\n"
        "    prefix TEXT NOT NULL,\n"
        "    version INTEGER NOT NULL,\n"
        "    applied_at TEXT NOT NULL,\n"
        "    PRIMARY KEY (prefix, version)\n"
        ");\n"
        "COMMIT;"
    )
    for prefix in sorted(_REGISTRY.keys()):  # "" (core) sorts first
        applied = {
            r[0] for r in con.execute(
                "SELECT version FROM schema_migrations WHERE prefix=?", (prefix,)
            )
        }
        for version, sql in sorted(_REGISTRY[prefix], key=lambda s: s[0]):
            if version in applied:
                continue
            if isinstance(sql, str) and sql.startswith("_migrate_"):
                fn = globals().get(sql)
                if not callable(fn):
                    raise ValueError(f"unknown python migration {sql!r}")
                try:
                    con.execute("BEGIN IMMEDIATE")
                    fn(con)
                    con.execute(
                        "INSERT INTO schema_migrations(prefix, version, applied_at)"
                        " VALUES(?,?,?)",
                        (prefix, version, now_iso()),
                    )
                    con.execute("COMMIT")
                except BaseException:
                    try:
                        con.execute("ROLLBACK")
                    except sqlite3.Error:
                        pass
                    raise
                continue
            if not isinstance(sql, str):
                raise ValueError("migration SQL must be a string")
            with tx(con):
                protected = _protected_schema(con, prefix) if prefix else None
                for statement in _sql_statements(sql):
                    if prefix:
                        con.set_authorizer(_lane_authorizer(prefix, con))
                    try:
                        con.execute(statement)
                    finally:
                        con.set_authorizer(None)
                    if prefix and _protected_schema(con, prefix) != protected:
                        raise sqlite3.DatabaseError("lane migration changed protected schema")
                if prefix:
                    _validate_lane_objects(con, prefix)
                con.execute(
                    "INSERT INTO schema_migrations(prefix, version, applied_at) VALUES(?,?,?)",
                    (prefix, version, now_iso()),
                )
        if not prefix:
            assert_core_triggers(con)  # repair before any lane SQL can run
    # QC-3/QC-1: the audit append-only guards are re-asserted at EVERY
    # startup (heals a DROP TRIGGER, installs the continuity guard on
    # pre-fix databases).
    assert_core_triggers(con)
