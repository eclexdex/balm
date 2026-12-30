"""Nothing is left out of the account export without a word (bug scan
2026-11-22, S5: Literature team reviews, onboarding answers and unreleased
Swarm reviews were in no file, and nothing said so).

Structural: every table that holds a person's rows is either named in
`account_export.EXPORTED` (with where in the archive its rows are) or in
`account_export.NOT_EXPORTED` (with why not). A new table that is in neither
fails here, so whoever adds one has to decide. Synthetic data only.
"""
from __future__ import annotations

import inspect

import pytest

from balm import lanes as lanes_pkg
from balm.core import account_export, db
from balm.core.account_export import EXPORTED, NOT_EXPORTED
from balm.testing import make_harness

# A column that says whose row it is.
PERSON_COLUMNS = {"user_id", "owner_id", "subject_user_id"}
# Files the core writes itself (everything else is "<lane id>/<file>").
CORE_FOLDERS = {"blobs", "litteam", "onboarding"}
CORE_FILES = {"timeline.json", "consents.json", "audit.json"}

# An exception that holds sealed content is named here as well, so that
# parking a table with content among the exceptions takes two deliberate edits.
SEALED_EXCEPTIONS = {
    "records_atlas_vectors",                     # rebuildable, never the original notes
    "advocacy_secrets", "genomics_secrets", "imaging_secrets", "insights_secrets", "labs_secrets",
    "library_secrets", "meds_secrets",            # look-up keys
    "jobs",                                       # the queue: payloads and results of work
    "interview_share_codes",                      # a credential
    "interview_conversation_link",                # calendar authorization only; not answers or settings
    "meds_lookups",                               # copies of public pages
    "onboard_tune_snapshots",                     # undo copies of the set-up
}


@pytest.fixture(scope="module")
def schema():
    # afterwards the migration registry is as it was: later tests in this
    # folder register made-up tables under the real cards' names
    saved = {prefix: list(steps) for prefix, steps in db._REGISTRY.items()}
    h = make_harness(lanes=lanes_pkg.load_lanes())
    try:
        con = db.get_db()
        tables = {}
        for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            tables[name] = {row[1] for row in con.execute(f"PRAGMA table_info({name})")}
        lanes = {lane.id: lane for lane in h.app.state.lanes}
        yield tables, lanes
    finally:
        h.close()
        db._REGISTRY.clear()
        db._REGISTRY.update(saved)


def person_tables(tables: dict) -> set[str]:
    return {name for name, columns in tables.items() if columns & PERSON_COLUMNS} | {"users"}


def test_every_table_that_holds_a_persons_rows_is_exported_or_explained(schema):
    tables, _lanes = schema
    held = person_tables(tables)
    listed = set(EXPORTED) | set(NOT_EXPORTED)
    assert not set(EXPORTED) & set(NOT_EXPORTED), "a table is exported or it is not"
    assert held - listed == set(), (
        "a table holds a person's rows and is in no export: add it to a lane's export (or the core's) and to"
        " account_export.EXPORTED, or say in account_export.NOT_EXPORTED why it is not exported")
    assert listed - held == set(), "the lists name a table that no longer exists or holds nobody's rows"
    assert len(held) >= 80, "the discovery itself looks broken"


def test_every_exception_says_why_and_none_hides_content(schema):
    tables, _lanes = schema
    for table, why in NOT_EXPORTED.items():
        assert isinstance(why, str) and len(why) >= 20, table
    sealed = {t for t in NOT_EXPORTED if any(c.endswith("_enc") for c in tables[t])}
    assert sealed == SEALED_EXCEPTIONS, (
        "a table with sealed content is on the list of exceptions (or left it): if it holds something the"
        " person stored, export it; if not, name it here too")
    # the three that were silently missing are exported, not excused
    for table in ("litteam_runs", "onboard_flow_progress", "swarm_runs", "audit_log", "timeline_events"):
        assert table in EXPORTED


def first_path(where: str) -> str:
    return where.split(" ", 1)[0].rstrip(";")


def test_each_exported_table_names_a_file_its_card_really_writes(schema):
    """The place named for a table is checked against the code that writes
    the archive: the folder is an installed card (or one of the core's), and
    a fixed file name appears in that card's export function."""
    _tables, lanes = schema
    core_source = inspect.getsource(account_export)
    for table, where in EXPORTED.items():
        path = first_path(where)
        folder, _, rest = path.partition("/")
        if not rest:
            assert path in CORE_FILES and f'"{path}"' in core_source, (table, where)
            continue
        if folder in CORE_FOLDERS:
            if folder == "blobs":
                kind = rest.split("/", 1)[0]
                assert kind == "<kind>" or kind in account_export._KINDS, (table, where)
            else:
                assert f'"{path}"' in core_source, (table, where)
            continue
        assert folder in lanes and lanes[folder].export is not None, (table, where)
        name = rest.rsplit("/", 1)[-1]
        if "<" in name:
            continue  # a name made from an id: nothing fixed to look for
        assert name in inspect.getsource(lanes[folder].export), (
            f"{table}: {where} is not written by the {folder} card's export function")


def test_every_card_with_tables_of_its_own_has_an_export(schema):
    tables, lanes = schema
    for lane_id, lane in lanes.items():
        owned = [t for t in person_tables(tables) if t.startswith(lane_id + "_") and t in EXPORTED]
        if owned:
            assert lane.export is not None, f"the {lane_id} card holds {owned} and has no export"
