#!/usr/bin/env python3
"""One-time sweep of timeline entries whose record no longer exists. Offline, no network.

Before release prod-20261110 no card took its entries off the Timeline when a
record was deleted, so a deleted visit, medicine, document, lab report or
imaging study stayed listed there and in the Swarm's record picker. Deleting
is fixed going forward (balm.core.timeline.remove, called by each card's delete
route). This removes the entries orphaned before that. The same holds for two
records a card replaces or drops by itself: the values of a lab report that
was read again, and the oldest AI note of a lab trend once it has its fill.

  timeline_sweep.py [--data-dir DIR]                    dry run: counts only
  timeline_sweep.py [--data-dir DIR] --apply --confirm  remove them

Run as root (or as the database's owner) with the release's own Python:

  sudo /opt/balm/current/.venv/bin/python /usr/local/lib/balm-ops/timeline_sweep.py

The portal can stay up. Root first takes the identity of the database's owner,
so nothing it creates under the data directory is left owned by root.

An entry is an orphan only when its card deletes records, the entry points at
one (reference type and id), and no row for that id is left for that person.
Existence is read from plain columns: no key is loaded and no title is read or
printed. Where a card seals the id (saved trials) the entry is left alone unless
the person has no saved record at all. A lookup that fails counts nothing as
orphaned, and --apply then removes nothing at all. Entries that outlive their
record on purpose (sharing ledger, proof packs, case history, swarm runs) are
not in RULES and are never touched. The audit log is never edited; each --apply
run appends one entry (timeline.orphan_sweep) with the counts. Running it again
finds nothing.

Exit 0 = done; 1 = a lookup or the run failed, nothing removed; 2 = usage.
"""
import sys

if __name__ == "__main__":
    # A release tree must not grow __pycache__: its files are checksummed.
    sys.dont_write_bytecode = True

import argparse  # noqa: E402
from dataclasses import dataclass, field  # noqa: E402
import os  # noqa: E402
from pathlib import Path  # noqa: E402
import re  # noqa: E402
import sqlite3  # noqa: E402

_ROOT = Path(__file__).resolve().parents[1]
if not (_ROOT / "balm/core/timeline.py").is_file():  # run from the installed ops kit
    _ROOT = Path(os.environ.get("BALM_CURRENT", "/opt/balm/current")).resolve()
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

try:
    from balm.core import audit as audit_mod  # noqa: E402
    from balm.core import db as db_mod  # noqa: E402
    from balm.core import timeline  # noqa: E402
except ImportError:
    if __name__ != "__main__":
        raise
    sys.exit("FATAL: the BALM release was not found (BALM_CURRENT, default /opt/balm/current); nothing was removed")

AUDIT_ACTION = "timeline.orphan_sweep"


@dataclass(frozen=True)
class Rule:
    """One class of entry a card removes when it deletes the record: every entry
    of `card` with this reference type. `records`: (table, id column) pairs; the
    record exists while any has a row of that person with that id. A None column
    is an id the card seals (see balm.core.timeline.orphaned)."""
    card: str
    ref_type: str
    records: tuple

    @property
    def sealed(self) -> bool:
        return any(column is None for _table, column in self.records)


# Exactly what each card's delete route hands to timeline.remove for a deleted
# record (release prod-20261110), and where that card keeps the record.
RULES = (
    # visit.delete_visit: the visit with its follow-up and attachment entries
    Rule("visit", "visit", (("visit_visits", "id"),)),
    # meds.delete_med: started / stopped / restarted
    Rule("meds", "med", (("meds_list", "id"),)),
    # watch.delete_item: its "done" entries
    Rule("watch", "watch_item", (("watch_items", "id"),)),
    # careteam.delete_person: the "added" entry. At the release this sweep
    # cleans up after, a person who had permissions or packs could not be
    # deleted at all, so no allow / pack entry was ever left behind: those
    # classes have no rule. (Deleting a person removes them with their
    # permissions, packs and those entries now, from its first day.)
    Rule("careteam", "person", (("careteam_people", "id"),)),
    # records.delete_item and delete_document share one reference type
    Rule("records", "records_item", (("records_items", "id"), ("records_documents", "id"))),
    # library.delete_item: "saved" and "note" entries point at the paper's doc_id.
    # A paper's id comes from outside BALM, so the entry seals it (security
    # review H5; balm.core.timeline.is_minted): like a saved trial, this is
    # decided only for a person with no saved paper left
    Rule("library", "doc", (("library_items", None),)),
    # imaging.delete_study: the study, its notes and report checks, and its AI drafts
    Rule("imaging", "study", (("imaging_studies", "id"),)),
    Rule("imaging", "draft", (("imaging_drafts", "id"),)),
    # labs.h_report_delete: the report and the values confirmed / corrected from it.
    # A report that is read again replaces its values (labs engine/pipeline.py):
    # the old values' entries are orphans by the same rule
    Rule("labs", "labs_report", (("labs_reports", "id"),)),
    Rule("labs", "labs_fact", (("labs_facts", "id"),)),
    # insights.explain: an analyte keeps a fixed number of AI notes and the
    # oldest is dropped to make room; its "AI note" entry goes with it
    Rule("insights", "insights_explain", (("insights_explains", "id"),)),
    # genomics.h_file_delete. PGx reports, RNA data sets and comparisons could
    # not be deleted at that release; they can now, and their entries go with
    # them from the first day, so nothing of theirs was left behind: no rule
    # (ref types genomics_pgx, genomics_rna_set, genomics_rna_cmp)
    Rule("genomics", "genomics_file", (("genomics_files", "id"),)),
    # trials.unsave: the trial id is sealed inside the saved row, so this is
    # decided only for a person with no saved trial left ("case" entries stay)
    Rule("trials", "trial", (("trials_saved", None),)),
)

# Entries for a deleted PART of a record that still exists. The cards remove
# these themselves now; the entry points at the record, which is still there,
# so they are not orphans by the rule above and most can only be told apart by
# their titles. Counted for the operator, never removed here.
#   (card, ref_type, kind, records, (part table, column pointing at the record))
PARTS = (
    ("visit", "visit", "followup", (("visit_visits", "id"),), ("visit_followups", "visit_id")),
    ("visit", "visit", "attachment", (("visit_visits", "id"),), ("visit_attachments", "visit_id")),
    ("watch", "watch_item", "done", (("watch_items", "id"),), ("watch_events", "item_id")),
    ("imaging", "study", "note", (("imaging_studies", "id"),), ("imaging_notes", "study_id")),
)

_WORD = re.compile(r"[A-Za-z0-9_.:-]{1,40}\Z")


def _word(value) -> str:
    """Card / kind / reference-type names are fixed words set by the cards. If one
    ever is not, it is not printed or written to the audit log."""
    return value if isinstance(value, str) and _WORD.match(value) else "other"


class SweepError(Exception):
    """Carries a fixed message: nothing read from the database."""


@dataclass
class Report:
    entries: int = 0                               # every entry on the timeline
    checked: int = 0                               # entries of the classes in RULES
    ids: list = field(default_factory=list)        # the orphans, by entry id
    accounts: set = field(default_factory=set)     # whose they are (counted, never printed)
    orphans: dict = field(default_factory=dict)    # (card, kind) -> n
    undecided: dict = field(default_factory=dict)  # (card, kind) -> n, sealed id
    parts: dict = field(default_factory=dict)      # (card, kind) -> n, record still exists
    kept: dict = field(default_factory=dict)       # (card, ref_type) -> n, never swept
    failed: list = field(default_factory=list)     # "card/ref_type" whose lookup failed
    removed: int | None = None
    audit_seq: int | None = None

    @property
    def total(self) -> int:
        return len(self.ids)


def scan(con) -> Report:
    """Count, changing nothing. `con` should be inside one transaction so every
    count is taken from the same state of the database."""
    report = Report()
    try:
        classes = timeline.tally(con)
    except sqlite3.Error:
        raise SweepError("the timeline could not be read") from None
    report.entries = sum(n for _card, _ref, _kind, n in classes)
    swept = {(rule.card, rule.ref_type) for rule in RULES}
    present = {(card, ref_type, kind) for card, ref_type, kind, _n in classes}
    for card, ref_type, _kind, n in classes:
        if (card, ref_type) in swept:
            report.checked += n
        else:
            key = (_word(card), _word(ref_type))
            report.kept[key] = report.kept.get(key, 0) + n
    for rule in RULES:
        if not any((card, ref_type) == (rule.card, rule.ref_type) for card, ref_type, _kind in present):
            continue  # no such entries: nothing to decide (and no table to need)
        try:
            gone = timeline.orphaned(con, card=rule.card, ref_type=rule.ref_type, records=rule.records)
            pointing = timeline.referring(con, card=rule.card, ref_type=rule.ref_type) if rule.sealed else gone
        except sqlite3.Error:
            # No answer is never "orphaned": the whole class is left alone.
            report.failed.append(f"{rule.card}/{rule.ref_type}")
            continue
        gone_ids = {event_id for event_id, _user, _kind in gone}
        for event_id, user_id, kind in gone:
            report.ids.append(event_id)
            report.accounts.add(user_id)
            key = (rule.card, _word(kind))
            report.orphans[key] = report.orphans.get(key, 0) + 1
        for event_id, _user, kind in pointing:
            if event_id not in gone_ids:
                key = (rule.card, _word(kind))
                report.undecided[key] = report.undecided.get(key, 0) + 1
    for card, ref_type, kind, records, part in PARTS:
        if (card, ref_type, kind) not in present or f"{card}/{ref_type}" in report.failed:
            continue
        try:
            extra = timeline.surplus(con, card=card, ref_type=ref_type, kind=kind, records=records, part=part)
        except sqlite3.Error:
            report.failed.append(f"{card}/{ref_type}")  # a card whose tables cannot be read: fail closed
            continue
        if extra:
            report.parts[(card, kind)] = extra
    return report


def _table(lines: list, counts: dict) -> None:
    for (card, kind), n in sorted(counts.items()):
        lines.append(f"  {card:<10} {kind:<18} {n:>6}")


def render(report: Report, *, apply: bool) -> str:
    """The operator's report: card, entry kind and counts. No ids, no titles."""
    lines = ["BALM timeline sweep: " + ("APPLY" if apply else "DRY RUN (nothing is changed)"),
             f"entries on the timeline: {report.entries}"
             f" (checked against their record: {report.checked})",
             "orphaned (the record they point at no longer exists):"]
    _table(lines, report.orphans)
    lines.append(f"  total {report.total} in {len(report.accounts)} account(s)")
    if report.undecided:
        lines.append("left alone: the card seals which record this is, and the account still has"
                     " saved records (needs the person's key):")
        _table(lines, report.undecided)
    if report.parts:
        lines.append("left alone: entries for a deleted part of a record that still exists"
                     " (at least this many; not orphans, the record is there):")
        _table(lines, report.parts)
    if report.kept:
        lines.append(f"not checked (kept on purpose, or the record cannot be deleted):"
                     f" {sum(report.kept.values())} entries")
        lines.append("  " + ", ".join(f"{card}/{ref} {n}" for (card, ref), n in sorted(report.kept.items())))
    for name in report.failed:
        lines.append(f"LOOKUP FAILED: {name}: nothing of it was counted as orphaned")
    if report.failed and apply:
        lines.append("nothing was removed: a lookup failed (see above)")
    elif apply:
        lines.append(f"removed {report.removed} entries; audit entry {AUDIT_ACTION} seq={report.audit_seq}")
    elif report.total and not report.failed:
        lines.append(f"run again with --apply --confirm to remove the {report.total} orphaned entries")
    return "\n".join(lines)


def audit_meta(report: Report) -> dict:
    """Counts only (audit meta takes numbers and short fixed words)."""
    meta = {"removed": report.removed or 0, "accounts": len(report.accounts),
            "undecided": sum(report.undecided.values())}
    for (card, kind), n in sorted(report.orphans.items()):
        meta[f"{card}.{kind}"] = n
    return meta


def become_owner(db_path: Path) -> None:
    """Root takes the identity of the database's owner before touching anything.
    Otherwise a file this command is first to create (today's audit mirror file,
    SQLite's -wal / -shm) would belong to root, and the portal could not write it."""
    try:
        info = os.stat(db_path)
    except OSError:
        raise SweepError("database not found (or not readable by this user)") from None
    if os.geteuid() != 0 or info.st_uid == 0:
        return
    os.setgroups([])
    os.setgid(info.st_gid)
    os.setuid(info.st_uid)


def _read_only(db_path: Path) -> sqlite3.Connection:
    if not db_path.is_file():
        raise SweepError("database not found (or not readable by this user)")
    con = sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=15.0,
                          isolation_level=None)
    con.execute("PRAGMA query_only=ON")
    return con


def dry_run(data_dir: Path) -> Report:
    """Count on a read-only connection: this cannot change the database."""
    con = _read_only(Path(data_dir) / "balm.db")
    try:
        con.execute("BEGIN")  # one snapshot for every count
        return scan(con)
    finally:
        con.close()


def _preflight(data_dir: Path) -> None:
    """--apply opens the database the way the portal does. Refuse first when that
    would do more than this command is for (migrate an older database, start a
    new audit mirror beside a copied database file)."""
    con = _read_only(data_dir / "balm.db")
    try:
        done = {row[0] for row in con.execute("SELECT version FROM schema_migrations WHERE prefix=''")}
        con.execute("SELECT 1 FROM timeline_events LIMIT 1").fetchall()
        con.execute("SELECT 1 FROM audit_log LIMIT 1").fetchall()
    except sqlite3.Error:
        raise SweepError("this is not a BALM database the portal has started on") from None
    finally:
        con.close()
    if not {version for version, _step in db_mod.CORE_MIGRATIONS} <= done:
        raise SweepError("the database is older than this release: start the portal on it first")
    mirror = data_dir / "audit"
    if mirror.is_symlink() or not mirror.is_dir():
        raise SweepError("the audit mirror directory is missing beside the database")


def apply(data_dir: Path) -> Report:
    """Find and remove in ONE write transaction (the portal's writers wait for
    it), with the audit entry in the same transaction: both happen or neither."""
    data_dir = Path(data_dir)
    _preflight(data_dir)
    db_mod.open(str(data_dir / "balm.db"))
    audit_mod.configure(str(data_dir))
    con = db_mod.get_db()
    with db_mod.tx(con):
        report = scan(con)
        if report.failed:
            return report  # nothing removed, nothing recorded
        report.removed = timeline.delete_ids(con, report.ids)
        if report.removed != report.total:
            raise SweepError("the timeline changed while it was being swept")  # rolls back
        report.audit_seq = audit_mod.record(None, AUDIT_ACTION, meta=audit_meta(report))
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Find (default) or remove (--apply --confirm) timeline entries whose record was deleted.")
    parser.add_argument("--data-dir", default=os.environ.get("BALM_DATA_DIR") or "/var/lib/balm",
                        help="the portal's data directory (holds balm.db); default BALM_DATA_DIR or /var/lib/balm")
    parser.add_argument("--apply", action="store_true", help="remove the orphaned entries")
    parser.add_argument("--confirm", action="store_true", help="required with --apply")
    args = parser.parse_args(argv)
    if args.apply != args.confirm:
        print("refused: removing entries needs both --apply and --confirm; without either this is a dry run",
              file=sys.stderr)
        return 2
    data_dir = Path(args.data_dir)
    try:
        if not data_dir.is_absolute():
            raise SweepError("--data-dir must be an absolute path")
        if not hasattr(timeline, "orphaned"):
            raise SweepError("the installed release is older than this command")
        become_owner(data_dir / "balm.db")
        report = apply(data_dir) if args.apply else dry_run(data_dir)
    except SweepError as exc:
        print(f"FATAL: {exc}; nothing was removed", file=sys.stderr)
        return 1
    except (sqlite3.Error, OSError, audit_mod.AuditMetaError):
        # Never echo database or path content into an operations log.
        print("FATAL: the sweep failed; nothing was removed", file=sys.stderr)
        return 1
    print(render(report, apply=args.apply))
    return 1 if report.failed else 0


if __name__ == "__main__":
    os.umask(0o027)  # what the portal's unit uses for files under the data directory
    try:
        code = main()
    finally:
        db_mod.close_all()
    sys.exit(code)
