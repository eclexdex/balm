"""Security review H5: no column is plain by accident.

The whole schema is enumerated (every lane, core) and every column must be
classified in atrest_classes.py: sealed, tagged, retired (an old plain column
the database keeps empty), bookkeeping with a reason, identity, or an open
item of a lane H5 does not cover. A new column fails this test until someone
classifies it, which is the moment to ask whether it should be sealed.

The classes are checked against the database, not only against the list: a
sealed column holds ciphertext, a retired one refuses a value.
"""
from __future__ import annotations

import sqlite3

import pytest

import atrest_classes as classes

from balm.core import db


def _schema(con) -> dict:
    return {t: [(c[1], (c[2] or "").upper()) for c in con.execute(f'PRAGMA table_xinfo("{t}")')]
            for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}


def classify(table: str, column: str) -> str | None:
    key = (table, column)
    hits = []
    if column.endswith("_enc") or key in classes.SEALED_BY_NAME:
        hits.append("sealed")
    if column.endswith("_tag") or key in classes.TAGGED_BY_NAME:
        hits.append("tagged")
    if key in classes.RETIRED:
        hits.append("retired")
    if key in classes.IDENTITY:
        hits.append("identity")
    if key in classes.OPEN:
        hits.append("open")
    if key in classes.BOOKKEEPING:
        hits.append("bookkeeping")
    elif column in classes.GENERIC and not hits:
        hits.append("bookkeeping")
    assert len(hits) <= 1, f"{table}.{column} is classified twice: {hits}"
    return hits[0] if hits else None


def test_every_column_of_every_table_is_classified(estate):
    harness, ac, _ = estate
    schema = _schema(db.get_db())
    assert len(schema) > 60, "the whole registry must be loaded"
    unclassified = sorted(f"{t}.{c}" for t, cols in schema.items() for c, _ in cols
                          if classify(t, c) is None)
    assert unclassified == [], (
        "new plain columns. Seal them (balm/lanes/atrest.py) or classify them in "
        "tests/lanes/atrest/atrest_classes.py with a reason: " + ", ".join(unclassified))


def test_the_lists_name_only_columns_that_exist(estate):
    harness, ac, _ = estate
    have = {(t, c) for t, cols in _schema(db.get_db()).items() for c, _ in cols}
    for name in ("SEALED_BY_NAME", "TAGGED_BY_NAME", "RETIRED", "IDENTITY", "BOOKKEEPING", "OPEN"):
        stale = sorted(f"{t}.{c}" for t, c in getattr(classes, name) if (t, c) not in have)
        assert stale == [], f"{name} lists columns that are gone: {stale}"


def test_every_reason_is_written_down():
    for name in ("SEALED_BY_NAME", "TAGGED_BY_NAME", "IDENTITY", "BOOKKEEPING", "OPEN"):
        for key, reason in getattr(classes, name).items():
            assert isinstance(reason, str) and len(reason.strip()) >= 2, f"{name}{key} has no reason"
    assert all(len(r) >= 2 for r in classes.GENERIC.values())


def test_nothing_is_open():
    """No plain column that says something about a person's care is left for
    later: the open class is empty and stays empty."""
    assert classes.OPEN == {}


def test_sealed_and_tagged_columns_are_binary(estate):
    """A sealed column is declared BLOB and holds the envelope (version byte
    0x01, then nonce and ciphertext). A tag is 16 or more bytes, or (the two
    older ones and the interview share code) at least 32 hex characters."""
    import re

    harness, ac, _ = estate
    con = db.get_db()
    for table, cols in _schema(con).items():
        for column, decl in cols:
            kind = classify(table, column)
            if kind not in ("sealed", "tagged"):
                continue
            if kind == "sealed":
                assert decl == "BLOB", f"{table}.{column} is sealed but declared {decl or 'nothing'}"
            for (value,) in con.execute(f"SELECT {column} FROM {table} WHERE {column} IS NOT NULL LIMIT 50"):
                if kind == "tagged" and isinstance(value, str):
                    assert re.fullmatch(r"[0-9a-f]{32,}", value), f"{table}.{column} is not a tag"
                    continue
                assert isinstance(value, (bytes, memoryview)), f"{table}.{column} holds text"
                raw = bytes(value)
                if kind == "sealed" and (table, column) not in classes.SEALED_BY_NAME:
                    assert raw[:1] == b"\x01" and len(raw) >= 29, f"{table}.{column} is not an envelope"
                if kind == "tagged":
                    assert len(raw) >= 16, f"{table}.{column} is too short to be a keyed tag"


def test_tags_are_keyed_per_person(estate):
    """The same value in two accounts gives two different tags (so a tag says
    nothing across people, and cannot be looked up in a dictionary)."""
    from atrest_fixtures import populate

    harness, ac, _ = estate
    other = harness.login("member")
    populate(harness, other)
    con = db.get_db()
    for table, column in (("imaging_studies", "uid_tag"), ("imaging_series", "uid_tag"),
                          ("imaging_instances", "uid_tag"), ("labs_facts", "group_tag"),
                          ("meds_adherence", "day_tag"), ("insights_explains", "group_tag"),
                          ("advocacy_items", "gap_tag"), ("library_items", "doc_tag")):
        mine = {bytes(r[0]) for r in con.execute(
            f"SELECT {column} FROM {table} WHERE user_id=?", (ac.user["id"],))}
        theirs = {bytes(r[0]) for r in con.execute(
            f"SELECT {column} FROM {table} WHERE user_id=?", (other.user["id"],))}
        assert mine and theirs and not (mine & theirs), f"{table}.{column} is the same for two people"


_VALUE = "1999-12-31"   # what a careless writer would put back


@pytest.mark.parametrize("table,column", sorted(classes.RETIRED, key=str))
def test_a_retired_column_refuses_a_value(estate, table, column):
    """The database itself refuses to put a value back into an old plain
    column, on a row that exists (UPDATE) and on a new one (INSERT)."""
    harness, ac, _ = estate
    con = db.get_db()
    row = con.execute(f"SELECT rowid AS _r, * FROM {table} WHERE user_id=? LIMIT 1",
                      (ac.user["id"],)).fetchone()
    assert row is not None, f"no row in {table} to try"
    with pytest.raises(sqlite3.DatabaseError, match="sealed|must_be_sealed"):
        con.execute(f"UPDATE {table} SET {column}=? WHERE rowid=?", (_VALUE, row["_r"]))
    after = con.execute(f"SELECT {column} FROM {table} WHERE rowid=?", (row["_r"],)).fetchone()[0]
    assert after == row[column], "the refused value was written"
    # a new row in the old shape: a copy of this row with a fresh id and the value in
    values = {k: row[k] for k in row.keys() if k != "_r"}
    if "id" in values and isinstance(values["id"], str):
        values["id"] = values["id"] + "_copy"
    elif "id" in values:
        values.pop("id")
    values[column] = _VALUE
    with pytest.raises(sqlite3.DatabaseError):
        con.execute(f"INSERT INTO {table}({','.join(values)}) VALUES({','.join('?' * len(values))})",
                    tuple(values.values()))
    assert not con.in_transaction
