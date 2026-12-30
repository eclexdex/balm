"""balm.lanes.timeline_follow: a record's timeline entries follow the record.

It works through balm.core.timeline's own functions only (the timeline is
sealed at rest, ERRATA E28)."""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from balm.core import db as db_mod
from balm.core import timeline as timeline_mod
from balm.lanes import timeline_follow
from balm.lanes.timeline_follow import entries, follow
from balm.testing import make_harness

REF = "aa11bb22cc33dd44"          # an id BALM minted: kept plain
OUTSIDE = "pubmed:00000001"       # an id from outside: sealed


@pytest.fixture()
def harness():
    h = make_harness(lanes=[])
    yield h
    h.close()


@pytest.fixture()
def uid(harness):
    return harness.login("member").user["id"]


def _emit(uid, title, day, *, kind="thing", ref=REF, card="visit"):
    return timeline_mod.emit(uid, card=card, kind=kind, occurred_at=day, title=title,
                             ref_type="thing", ref_id=ref)


def _said(uid, ref=REF, card="visit"):
    return [(e["kind"], e["title"], e["occurred_at"])
            for e in entries(uid, card=card, ref_type="thing", ref_id=ref)]


def test_an_entry_is_written_again_only_when_it_would_change(uid):
    first = _emit(uid, "Old name", "2026-01-05")
    other = _emit(uid, "Another record", "2026-01-05", ref="ee55ff66aa77bb88")
    n = follow(uid, card="visit", ref_type="thing", ref_id=REF,
               says=lambda e: ("2026-02-01", "New name"))
    assert n == 1 and _said(uid) == [("thing", "New name", "2026-02-01")]
    now = entries(uid, card="visit", ref_type="thing", ref_id=REF)
    assert str(now[0]["id"]) != first
    assert _said(uid, ref="ee55ff66aa77bb88") == [("thing", "Another record", "2026-01-05")]
    assert str(entries(uid, card="visit", ref_type="thing", ref_id="ee55ff66aa77bb88")[0]["id"]) == other

    again = follow(uid, card="visit", ref_type="thing", ref_id=REF,
                   says=lambda e: ("2026-02-01", "New name"))
    assert again == 0
    assert entries(uid, card="visit", ref_type="thing", ref_id=REF) == now, "untouched: same id"


def test_kind_narrows_it_and_none_leaves_an_entry_alone(uid):
    _emit(uid, "Visit", "2026-01-05", kind="visit")
    _emit(uid, "Follow-up: call", "2026-03-01", kind="followup")
    assert follow(uid, card="visit", ref_type="thing", ref_id=REF, kind="visit",
                  says=lambda e: (e["occurred_at"], "Renamed")) == 1
    assert _said(uid) == [("followup", "Follow-up: call", "2026-03-01"),
                          ("visit", "Renamed", "2026-01-05")]
    assert follow(uid, card="visit", ref_type="thing", ref_id=REF,
                  says=lambda e: None) == 0
    # an answer with no day or no title is not written
    assert follow(uid, card="visit", ref_type="thing", ref_id=REF,
                  says=lambda e: ("", "x")) == 0
    assert follow(uid, card="visit", ref_type="thing", ref_id=REF,
                  says=lambda e: (e["occurred_at"], "")) == 0
    assert follow(uid, card="", ref_type="thing", ref_id=REF, says=lambda e: ("2026-01-01", "x")) == 0


def test_two_entries_that_say_the_same_both_follow(uid):
    _emit(uid, "Done: Old", "2026-11-09", kind="done")
    _emit(uid, "Done: Old", "2026-11-09", kind="done")
    assert follow(uid, card="visit", ref_type="thing", ref_id=REF,
                  says=lambda e: (e["occurred_at"], "Done: New")) == 2
    assert _said(uid) == [("done", "Done: New", "2026-11-09")] * 2


def test_a_reference_from_outside_stays_sealed(uid):
    _emit(uid, "Saved to library: Old", "2026-05-01T10:00:00+00:00", ref=OUTSIDE, card="library")
    assert follow(uid, card="library", ref_type="thing", ref_id=OUTSIDE,
                  says=lambda e: (e["occurred_at"], "Saved to library: New")) == 1
    assert _said(uid, ref=OUTSIDE, card="library") == [
        ("thing", "Saved to library: New", "2026-05-01T10:00:00+00:00")]
    rows = db_mod.get_db().execute(
        "SELECT occurred_at, ref_id, ref_enc, title_enc FROM timeline_events WHERE user_id=?",
        (uid,)).fetchall()
    assert len(rows) == 1
    assert rows[0]["occurred_at"] == "" and rows[0]["ref_id"] == "" and rows[0]["ref_enc"] is not None
    assert b"New" not in bytes(rows[0]["title_enc"])


def test_an_entry_that_cannot_be_opened_is_left_as_it_is(uid, monkeypatch):
    _emit(uid, "Old name", "2026-01-05")
    real = timeline_mod.list

    def unreadable(user_id, **kw):
        return [{**e, "title": ""} for e in real(user_id, **kw)]

    monkeypatch.setattr(timeline_mod, "list", unreadable)
    assert follow(uid, card="visit", ref_type="thing", ref_id=REF,
                  says=lambda e: ("2026-02-01", "New name")) == 0
    monkeypatch.undo()
    assert _said(uid) == [("thing", "Old name", "2026-01-05")]

    # a day that no longer opens (the test damages the sealed value): the
    # entry is not given a new day, it is left for someone to look at
    con = db_mod.get_db()
    row_id = entries(uid, card="visit", ref_type="thing", ref_id=REF)[0]["id"]
    with db_mod.tx(con):
        con.execute("UPDATE timeline_events SET occurred_enc=? WHERE id=?", (b"\x01damaged", row_id))
    assert follow(uid, card="visit", ref_type="thing", ref_id=REF,
                  says=lambda e: ("2026-02-01", "New name")) == 0
    left = con.execute("SELECT id, occurred_enc FROM timeline_events WHERE user_id=?", (uid,)).fetchall()
    assert [(r["id"], bytes(r["occurred_enc"])) for r in left] == [(row_id, b"\x01damaged")]


def test_a_change_that_fails_half_way_changes_nothing(uid, monkeypatch):
    _emit(uid, "Old one", "2026-01-05")
    _emit(uid, "Old two", "2026-01-06")
    real = timeline_mod.emit
    seen = []

    def second_fails(*a, **kw):
        seen.append(1)
        if len(seen) == 2:
            raise OSError("synthetic stop")
        return real(*a, **kw)

    monkeypatch.setattr(timeline_mod, "emit", second_fails)
    with pytest.raises(OSError):
        follow(uid, card="visit", ref_type="thing", ref_id=REF,
               says=lambda e: (e["occurred_at"], "New"))
    monkeypatch.undo()
    assert _said(uid) == [("thing", "Old one", "2026-01-05"), ("thing", "Old two", "2026-01-06")]


def test_it_never_writes_the_timeline_table_itself():
    """Structure: the module holds no SQL and reaches the timeline only
    through balm.core.timeline (ERRATA E28: its columns are sealed)."""
    source = Path(timeline_follow.__file__).read_text()
    tree = ast.parse(source)
    strings = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    code_strings = [s for s in strings if s != ast.get_docstring(tree)
                    and not any(s == ast.get_docstring(f) for f in ast.walk(tree)
                                if isinstance(f, ast.FunctionDef))]
    assert not any("timeline_events" in s or s.strip().upper().startswith(
        ("SELECT", "INSERT", "UPDATE", "DELETE")) for s in code_strings)
    assert ".execute(" not in source
    called = {n.func.attr for n in ast.walk(tree) if isinstance(n, ast.Call)
              and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name)
              and n.func.value.id == "timeline"}
    assert called == {"list", "remove", "emit"}
