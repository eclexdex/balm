"""balm.lanes.labs.engine.store — persistence for the labs lane.

Plaintext columns hold ONLY bookkeeping (ids, user_id, needs_confirm, the
confirm state, the report's kind and status, timestamps); every clinical
value, name, unit and range lives in an encrypted payload (AES-256-GCM under
the user's UDK, AAD bound to user + row id).

Security review H5 (2026-11-10): which test a value is (`group_key`), its
flag and the day it was collected are no longer plain columns either. They
are sealed in `facts_enc`; the test is also kept as a keyed tag (`group_tag`,
balm.lanes.atrest) so one test's values are still found by an index. The old
columns stay in the schema, always empty, and the database refuses a write
that fills them. Results are ordered by collection day after opening.
"""
from __future__ import annotations

import json
import secrets
from dataclasses import dataclass

from balm.core import db as db_mod
from balm.core.crypto import KeyShredded, require_active_user
from balm.lanes import atrest

from .normalize import COMPARED_RANGE, Fact, delta_of, settle_stored

MIGRATIONS: list[tuple[int, str]] = [
    (1, """
    CREATE TABLE IF NOT EXISTS labs_reports(
      id TEXT PRIMARY KEY,
      user_id TEXT NOT NULL,
      source_kind TEXT NOT NULL,
      status TEXT NOT NULL,
      created TEXT NOT NULL,
      job_id TEXT,
      payload_enc BLOB NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_labs_reports_user ON labs_reports(user_id, created);
    """),
    (2, """
    CREATE TABLE IF NOT EXISTS labs_facts(
      id TEXT PRIMARY KEY,
      user_id TEXT NOT NULL,
      report_id TEXT NOT NULL,
      group_key TEXT NOT NULL,
      panel TEXT,
      flag TEXT,
      needs_confirm INTEGER NOT NULL DEFAULT 0,
      confirm_status TEXT NOT NULL DEFAULT 'auto',
      collected TEXT,
      created TEXT NOT NULL,
      updated TEXT NOT NULL,
      payload_enc BLOB NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_labs_facts_series ON labs_facts(user_id, group_key, collected);
    CREATE INDEX IF NOT EXISTS idx_labs_facts_confirm ON labs_facts(user_id, needs_confirm);
    """),
    (3, """
    CREATE TABLE IF NOT EXISTS labs_prefs(
      user_id TEXT PRIMARY KEY,
      payload_enc BLOB NOT NULL,
      updated TEXT NOT NULL
    );
    """),
    (4, """
    CREATE TRIGGER labs_panel_insert BEFORE INSERT ON labs_facts
    WHEN NEW.panel IS NOT NULL
    BEGIN SELECT RAISE(ABORT, 'labs_panel_must_be_sealed'); END;
    CREATE TRIGGER labs_panel_update BEFORE UPDATE ON labs_facts
    WHEN NEW.panel IS NOT NULL
    BEGIN SELECT RAISE(ABORT, 'labs_panel_must_be_sealed'); END;
    """),
    # Security review H5 (2026-11-10): the test, the flag and the collection
    # day of a value are sealed (facts_enc), with a keyed tag for the test.
    # The triggers refuse a write that fills the old plain columns or leaves
    # the sealed one out. Rows from before are converted at start-up
    # (migrate_at_rest), which is the one UPDATE they let through for an old
    # row.
    (5, atrest.secrets_sql("labs")),
    (6, """
    ALTER TABLE labs_facts ADD COLUMN facts_enc BLOB;
    ALTER TABLE labs_facts ADD COLUMN group_tag BLOB;
    CREATE INDEX idx_labs_facts_tag ON labs_facts(user_id, group_tag);
    """),
    (7, """
    CREATE TRIGGER labs_sealed_facts_insert BEFORE INSERT ON labs_facts
    WHEN NEW.facts_enc IS NULL OR NEW.group_key<>'' OR NEW.flag IS NOT NULL
      OR NEW.collected IS NOT NULL
    BEGIN SELECT RAISE(ABORT, 'labs_sealed_required'); END;
    CREATE TRIGGER labs_sealed_facts_update BEFORE UPDATE ON labs_facts
    WHEN NEW.facts_enc IS NULL OR NEW.group_key<>'' OR NEW.flag IS NOT NULL
      OR NEW.collected IS NOT NULL
    BEGIN SELECT RAISE(ABORT, 'labs_sealed_required'); END;
    """),
]


def _require_active(con, user_id):
    try:
        require_active_user(user_id, con)
    except KeyShredded:
        raise ValueError("account_unavailable") from None


def _seal_facts(ukey, user_id: str, fact_id: str, group, flag, collected) -> bytes:
    """What the group_key / flag / collected columns used to hold, sealed."""
    return atrest.seal(ukey, "labs", "facts", user_id, fact_id,
                       {"group": group, "flag": flag, "collected": collected})


def _open_facts(ukey, user_id: str, row) -> dict:
    return atrest.open_facts(ukey, "labs", "facts", user_id, row["id"], row["facts_enc"])


def _group_tag(con, ukey, user_id: str, group, *, key: bytes | None = None):
    """The tag one test's values carry; None when the person has no tagged
    value at all (a read never makes the key)."""
    key = key or atrest.index_key(con, ukey, user_id, "labs", create=False)
    return atrest.tag(key, "group", group) if key else None


def _convert_fact(con, row, ukey) -> None:
    """One old row -> sealed, in ONE UPDATE: the legacy panel label goes into
    the payload (version 4's rule) and the test, flag and collection day go
    into facts_enc. A corrupt payload or a conflicting legacy label raises and
    leaves the row as it was."""
    uid, fid = row["user_id"], row["id"]
    payload_enc = row["payload_enc"]
    if row["panel"] is not None:
        aad = f"labs:fact:{uid}:{fid}"
        payload = ukey.open_json(payload_enc, aad)
        if not isinstance(payload, dict):
            raise ValueError("invalid_legacy_payload")
        if payload.get("panel") not in (None, row["panel"]):
            raise ValueError("conflicting_legacy_panel")
        payload["panel"] = row["panel"]
        payload_enc = ukey.seal_json(payload, aad)
    if row["facts_enc"] is None:
        key = atrest.index_key(con, ukey, uid, "labs", active_only=False)
        facts_enc = _seal_facts(ukey, uid, fid, row["group_key"], row["flag"], row["collected"])
        group_tag = atrest.tag(key, "group", row["group_key"])
    else:
        facts_enc, group_tag = row["facts_enc"], row["group_tag"]
    con.execute("UPDATE labs_facts SET payload_enc=?, panel=NULL, facts_enc=?, group_tag=?,"
                " group_key='', flag=NULL, collected=NULL WHERE id=? AND user_id=?",
                (payload_enc, facts_enc, group_tag, fid, uid))


AT_REST_STEPS = (
    atrest.Step("labs_facts", "facts_enc IS NULL OR panel IS NOT NULL", _convert_fact),
)


def migrate_at_rest():
    """Lane start-up hook: seal what old rows still hold in plain columns
    (the legacy panel label; the test, flag and collection day). Returns True
    when a row was converted, False on every later start.

    A missing key, corrupt payload or conflicting legacy label stops start-up
    (RuntimeError "labs_migration_failed") and leaves the original rows intact
    for operator recovery, never silently discarded."""
    return atrest.backfill("labs", AT_REST_STEPS) > 0


def on_user_delete(user_id):
    con = db_mod.get_db()
    with db_mod.tx(con):
        for table in ("labs_facts", "labs_reports", "labs_prefs", "labs_secrets"):
            con.execute(f"DELETE FROM {table} WHERE user_id=?", (user_id,))


# ------------------------------------------------------------------ reports
def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(10)}"


def save_report(con, ukey, user_id: str, report_id: str, *, source_kind: str,
                status: str, job_id: str | None, payload: dict) -> None:
    enc = ukey.seal_json(payload, f"labs:report:{user_id}:{report_id}")
    with db_mod.tx(con):
        _require_active(con, user_id)
        con.execute(
            "INSERT INTO labs_reports(id, user_id, source_kind, status, created,"
            " job_id, payload_enc) VALUES(?,?,?,?,?,?,?)",
            (report_id, user_id, source_kind, status, db_mod.now_iso(), job_id, enc))


def set_report_job_id(con, user_id: str, report_id: str, job_id: str) -> None:
    """Attach a job id without touching status/payload (no race with the
    worker finishing between submit and this write)."""
    with db_mod.tx(con):
        _require_active(con, user_id)
        con.execute("UPDATE labs_reports SET job_id=? WHERE id=? AND user_id=?",
                    (job_id, report_id, user_id))


def set_report_status(con, ukey, user_id: str, report_id: str, status: str,
                      payload_merge: dict | None = None) -> None:
    row = con.execute("SELECT payload_enc FROM labs_reports WHERE id=? AND user_id=?",
                      (report_id, user_id)).fetchone()
    if row is None:
        return
    payload = ukey.open_json(row["payload_enc"], f"labs:report:{user_id}:{report_id}")
    if payload_merge:
        payload.update(payload_merge)
    enc = ukey.seal_json(payload, f"labs:report:{user_id}:{report_id}")
    with db_mod.tx(con):
        _require_active(con, user_id)
        con.execute("UPDATE labs_reports SET status=?, payload_enc=? WHERE id=? AND"
                    " user_id=?",
                    (status, enc, report_id, user_id))


def get_report(con, ukey, user_id: str, report_id: str) -> dict | None:
    row = con.execute("SELECT * FROM labs_reports WHERE id=? AND user_id=?",
                      (report_id, user_id)).fetchone()
    if row is None:
        return None
    payload = ukey.open_json(row["payload_enc"], f"labs:report:{user_id}:{report_id}")
    return {"id": row["id"], "source_kind": row["source_kind"],
            "status": row["status"], "created": row["created"],
            "job_id": row["job_id"], **payload}


def list_reports(con, ukey, user_id: str, limit: int = 100) -> list[dict]:
    rows = con.execute(
        "SELECT * FROM labs_reports WHERE user_id=? ORDER BY created DESC, id LIMIT ?",
        (user_id, limit)).fetchall()
    out = []
    for row in rows:
        payload = ukey.open_json(row["payload_enc"], f"labs:report:{user_id}:{row['id']}")
        out.append({"id": row["id"], "source_kind": row["source_kind"],
                    "status": row["status"], "created": row["created"],
                    "job_id": row["job_id"], **payload})
    return out


# ------------------------------------------------------------------ facts
@dataclass
class StoredFact:
    fact: Fact
    id: str
    report_id: str
    user_id: str
    confirm_status: str
    created: str
    updated: str


def save_facts(con, ukey, user_id: str, report_id: str, facts: list[Fact]) -> list[str]:
    now = db_mod.now_iso()
    ids = []
    with db_mod.tx(con):
        _require_active(con, user_id)
        if con.execute("SELECT 1 FROM labs_reports WHERE id=? AND user_id=?",
                       (report_id, user_id)).fetchone() is None:
            raise ValueError("labs_report_unavailable")
        key = atrest.index_key(con, ukey, user_id, "labs")
        rows = []
        for f in facts:
            fid = new_id("f")
            ids.append(fid)
            payload = f.to_payload()
            payload["fact_id"] = fid
            payload["report_id"] = report_id
            enc = ukey.seal_json(payload, f"labs:fact:{user_id}:{fid}")
            rows.append((fid, user_id, report_id, 1 if f.needs_confirm else 0, "auto",
                         now, now, enc,
                         _seal_facts(ukey, user_id, fid, f.group, f.flag, f.collected),
                         atrest.tag(key, "group", f.group)))
        con.executemany(
            "INSERT INTO labs_facts(id, user_id, report_id, group_key, panel, flag,"
            " needs_confirm, confirm_status, collected, created, updated, payload_enc,"
            " facts_enc, group_tag)"
            " VALUES(?,?,?,'',NULL,NULL,?,?,NULL,?,?,?,?,?)", rows)
    return ids


def _load_fact(ukey, user_id: str, row) -> StoredFact:
    payload = ukey.open_json(row["payload_enc"], f"labs:fact:{user_id}:{row['id']}")
    payload.pop("fact_id", None)
    payload.pop("report_id", None)
    delta = payload.pop("delta", None)
    f = Fact(**{k: v for k, v in payload.items() if k in Fact.__dataclass_fields__})
    f.delta = delta
    # a value stored before 2026-11-22 is judged by today's unit rules as it
    # is read (every reader goes through here); one stored since is untouched
    settle_stored(f)
    return StoredFact(fact=f, id=row["id"], report_id=row["report_id"],
                      user_id=user_id, confirm_status=row["confirm_status"],
                      created=row["created"], updated=row["updated"])


OLDEST_FIRST, NEWEST_FIRST, LATEST_MADE = "oldest_first", "newest_first", "latest_made"


def _fact_query(con, ukey, user_id: str, where: str = "", args: tuple = (),
                order: str = OLDEST_FIRST, limit: int | None = 500):
    """The person's values in one of three orders, cut to `limit` (None: not cut):

      OLDEST_FIRST   as ORDER BY collected ASC, created ASC, id
      NEWEST_FIRST   as ORDER BY collected DESC, created DESC, id
      LATEST_MADE    ORDER BY created DESC, id (row timestamps: still SQL)

    The collection day is sealed, so for the first two every matching row's
    small sealed facts are opened and sorted in memory, exactly as SQLite
    sorted the plain column (no day sorts first ascending, last descending);
    only the rows that survive the limit have their full payload opened."""
    if order == LATEST_MADE:
        rows = con.execute(
            f"SELECT * FROM labs_facts WHERE user_id=? {where} ORDER BY created DESC, id LIMIT ?",
            (user_id, *args, -1 if limit is None else limit)).fetchall()  # SQLite: LIMIT -1 is no limit
    elif order in (OLDEST_FIRST, NEWEST_FIRST):
        way = "asc" if order == OLDEST_FIRST else "desc"
        dated = [(_open_facts(ukey, user_id, r)["collected"], r) for r in con.execute(
            f"SELECT * FROM labs_facts WHERE user_id=? {where}", (user_id, *args))]
        rows = [r for _, r in atrest.ordered(
            dated, (lambda d: d[0], way), (lambda d: d[1]["created"], way),
            (lambda d: d[1]["id"], "asc"))[:limit]]
    else:
        raise ValueError("unknown order")
    return [_load_fact(ukey, user_id, r) for r in rows]


def _facts_of_group(con, ukey, user_id: str, group: str, *, key: bytes | None = None):
    """One test's values, oldest first (as WHERE group_key=? did)."""
    tag = _group_tag(con, ukey, user_id, group, key=key)
    if tag is None:
        return []
    return _fact_query(con, ukey, user_id, "AND group_tag=? ", (tag,))


def facts_for_report(con, ukey, user_id: str, report_id: str) -> list[StoredFact]:
    return _fact_query(con, ukey, user_id, "AND report_id=? ", (report_id,))


def all_facts(con, ukey, user_id: str) -> list[StoredFact]:
    """Every value the person has, oldest first. Not cut: the account export, the
    "all results" download and Insights read this, and a cut at 500 oldest-first
    left out the NEWEST results once a person had more (bug scan 2026-11-22, S5)."""
    return _fact_query(con, ukey, user_id, limit=None)


def confirm_queue(con, ukey, user_id: str, limit: int = 100) -> list[StoredFact]:
    return list(_fact_query(con, ukey, user_id, "AND needs_confirm=1 ",
                            order=LATEST_MADE, limit=limit))


def get_fact(con, ukey, user_id: str, fact_id: str) -> StoredFact | None:
    row = con.execute("SELECT * FROM labs_facts WHERE id=? AND user_id=?",
                      (fact_id, user_id)).fetchone()
    return _load_fact(ukey, user_id, row) if row is not None else None


def update_fact(con, ukey, user_id: str, fact_id: str, fact: Fact,
                confirm_status: str) -> None:
    write_fact(con, ukey, user_id, fact_id, fact, confirm_status)


def write_fact(con, ukey, user_id: str, fact_id: str, fact: Fact,
               confirm_status: str) -> None:
    """Replace one value's payload, flag, confirm flag and confirm state (the
    route's correction and the intake pipeline both write through here).

    The flag column is sealed: the row's sealed facts are opened and sealed
    again with the new flag. The test (and its tag) and the collection day
    stay what they were when the value was stored, as the plain columns did.
    A missing row is a no-op, as the UPDATE was."""
    payload = fact.to_payload()
    payload["fact_id"] = fact_id
    enc = ukey.seal_json(payload, f"labs:fact:{user_id}:{fact_id}")
    with db_mod.tx(con):
        _require_active(con, user_id)
        row = con.execute("SELECT id, facts_enc FROM labs_facts WHERE id=? AND user_id=?",
                          (fact_id, user_id)).fetchone()
        if row is None:
            return
        old = _open_facts(ukey, user_id, row)
        con.execute(
            "UPDATE labs_facts SET payload_enc=?, facts_enc=?, needs_confirm=?,"
            " confirm_status=?, updated=? WHERE id=? AND user_id=?",
            (enc, _seal_facts(ukey, user_id, fact_id, old["group"], fact.flag, old["collected"]),
             1 if fact.needs_confirm else 0, confirm_status,
             db_mod.now_iso(), fact_id, user_id))


def _placed(sfs: list[StoredFact], way: str) -> list[StoredFact]:
    """Values in the order they were taken, as far as BALM knows it: by the day each sample
    was collected, and a value whose report printed no date BALM could read by the day it
    was uploaded. (Sorted as the column was, an undated value came last newest-first: a new
    upload whose date was not read never became the latest result while any dated one of
    that test existed, bug hunt 24 November, P5.)"""
    return atrest.ordered(sfs, (lambda s: s.fact.collected or (s.created or "")[:10], way),
                          (lambda s: s.created, way), (lambda s: s.id, "asc"))


def series(con, ukey, user_id: str, group: str, *, _key: bytes | None = None) -> list[StoredFact]:
    """Chronological confirmed/auto values of one analyte group with deltas. A change is
    worked out only between values whose dates are known: an undated value has none and
    is never the one another is compared with."""
    sfs = _facts_of_group(con, ukey, user_id, group, key=_key)
    sfs = _placed([s for s in sfs if s.confirm_status != "rejected"], "asc")
    prev: Fact | None = None
    for s in sfs:
        if s.fact.canonical_value is None or not s.fact.collected:
            s.fact.delta = None
            continue
        s.fact.delta = delta_of(s.fact, prev)
        prev = s.fact
    return sfs


UNMAPPED_GROUP = "unmapped"  # the group every test the analyte table does not know is given


def list_key(fact: Fact) -> str:
    """What the results list shows one row for: a recognised test's group; for a test the
    table does not know, the test's own key. They all share the group "unmapped", so
    keying on the group kept only the newest of them and the others vanished from the
    page and the CSV once confirmed (browser check 2026-11-10)."""
    return fact.key if fact.group == UNMAPPED_GROUP else fact.group


def latest_by_group(con, ukey, user_id: str) -> list[StoredFact]:
    """Latest fact per test (for the results list / card): one row per analyte group, and
    one per unrecognised test."""
    sfs = _placed(_fact_query(con, ukey, user_id, "", order=NEWEST_FIRST, limit=2000), "desc")
    seen: dict[str, StoredFact] = {}
    for s in sfs:
        g = list_key(s.fact)
        if g not in seen:
            seen[g] = s
    # attach deltas + previous for context
    key = atrest.index_key(con, ukey, user_id, "labs", create=False) if seen else None
    for g, s in seen.items():
        if s.fact.group == UNMAPPED_GROUP:
            continue  # different unrecognised tests are not one series: no change to state
        grp = series(con, ukey, user_id, g, _key=key)
        if len(grp) >= 2:
            # the change of this very value (the series' last one can be another value
            # of the same day, or a dated one older than this undated upload)
            s.fact.delta = next((x.fact.delta for x in grp if x.id == s.id), None)
    return list(seen.values())


def previous_fact(con, ukey, user_id: str, group: str, before_collected: str | None,
                  exclude_id: str) -> StoredFact | None:
    sfs = _facts_of_group(con, ukey, user_id, group)
    cands = [s for s in sfs if s.id != exclude_id and s.fact.canonical_value is not None
             and (before_collected is None or
                  (s.fact.collected or "") <= before_collected)]
    return cands[-1] if cands else None


def fact_ids_for_report(con, user_id: str, report_id: str) -> list[str]:
    """The ids of the values read from one report (nothing is decrypted)."""
    return [r["id"] for r in con.execute(
        "SELECT id FROM labs_facts WHERE user_id=? AND report_id=? ORDER BY id",
        (user_id, report_id))]


def delete_facts_for_report(con, user_id: str, report_id: str, keep=()) -> None:
    """Every value of the report, except the ids in `keep`."""
    keep = sorted(keep)
    with db_mod.tx(con):
        _require_active(con, user_id)
        con.execute("DELETE FROM labs_facts WHERE user_id=? AND report_id=?"
                    + (f" AND id NOT IN ({','.join('?' * len(keep))})" if keep else ""),
                    (user_id, report_id, *keep))


def delete_report(con, user_id: str, report_id: str) -> bool:
    """Remove one report and every result read from it (own rows only).
    Returns False when there is no such report for this member."""
    with db_mod.tx(con):
        _require_active(con, user_id)
        con.execute("DELETE FROM labs_facts WHERE user_id=? AND report_id=?",
                    (user_id, report_id))
        cur = con.execute("DELETE FROM labs_reports WHERE id=? AND user_id=?",
                          (report_id, user_id))
        return cur.rowcount == 1


# ------------------------------------------------------------------ prefs
def set_prefs(con, ukey, user_id: str, prefs: dict) -> None:
    enc = ukey.seal_json(prefs, f"labs:prefs:{user_id}")
    with db_mod.tx(con):
        _require_active(con, user_id)
        con.execute(
            "INSERT INTO labs_prefs(user_id, payload_enc, updated) VALUES(?,?,?)"
            " ON CONFLICT(user_id) DO UPDATE SET payload_enc=excluded.payload_enc,"
            " updated=excluded.updated",
            (user_id, enc, db_mod.now_iso()))


def get_prefs(con, ukey, user_id: str) -> dict:
    row = con.execute("SELECT payload_enc FROM labs_prefs WHERE user_id=?",
                      (user_id,)).fetchone()
    if row is None:
        return {}
    try:
        return ukey.open_json(row["payload_enc"], f"labs:prefs:{user_id}")
    except Exception:
        return {}


# ------------------------------------------------------------------ summary
def summary(con, ukey, user_id: str) -> dict:
    reports = list_reports(con, ukey, user_id, limit=50)
    done = [r for r in reports if r.get("status") in ("done", "degraded")]
    latest_panel_date = None
    for r in done:
        d = r.get("collected_at") or r.get("created", "")[:10]
        if d and (latest_panel_date is None or d > latest_panel_date):
            latest_panel_date = d
    latest = latest_by_group(con, ukey, user_id)
    out_of_range = sum(1 for s in latest if s.fact.flag in ("H", "L", "HH", "LL"))
    # a critical value BALM is not sure it read right is said as one to check, never
    # as a settled critical result (a number only the AI reader gave made the Home card
    # say "critical value", bug hunt 24 November, P14)
    critical = sum(1 for s in latest if s.fact.critical and not s.fact.needs_confirm)
    critical_to_check = sum(1 for s in latest if s.fact.critical and s.fact.needs_confirm)
    # "0 outside the usual range" is not "all within it": a test with no
    # flag counts as in range only when its number was compared with a range
    in_range = sum(1 for s in latest if not s.fact.flag and s.fact.compared == COMPARED_RANGE)
    not_compared = sum(1 for s in latest if not s.fact.flag and s.fact.compared != COMPARED_RANGE)
    n_confirm = len(confirm_queue(con, ukey, user_id, limit=500))
    return {
        "latest_panel_date": latest_panel_date,
        "analytes_tracked": len(latest),
        "out_of_range": out_of_range,
        "in_range": in_range,
        "not_compared": not_compared,
        "critical": critical,
        "critical_to_check": critical_to_check,
        "needs_confirmation": n_confirm,
        "reports": len(reports),
        "report_status": {r["id"]: r["status"] for r in reports[:20]},
    }
