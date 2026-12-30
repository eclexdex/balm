"""Keyless helpers behind the operator's orphan sweep (deploy/timeline_sweep.py).

balm.core.timeline.orphaned / referring / tally / surplus / delete_ids read
plain columns only and take the connection to use. The record tables here are
made up for the test ("zz_*"); the real cards are driven in
tests/deploy/test_timeline_sweep.py. Synthetic data only.

What an entry points at is plain only when it is an id BALM minted (rid()
below makes ids of that shape, as every card does). A reference from outside,
such as a trial number or a paper's id, is sealed (security review H5): the
helpers cannot compare it and treat it as "may still exist".
"""
from __future__ import annotations

import hashlib
import sqlite3

import pytest

from balm.core import audit, db, timeline
from core_conftest import mkuser


@pytest.fixture
def shelf(core):
    """Two made-up record tables and one made-up part table."""
    con = db.get_db()
    with db.tx(con):
        con.execute("CREATE TABLE zz_records(id TEXT PRIMARY KEY, user_id TEXT NOT NULL)")
        con.execute("CREATE TABLE zz_papers(id TEXT PRIMARY KEY, user_id TEXT NOT NULL, doc_id TEXT NOT NULL)")
        con.execute("CREATE TABLE zz_sealed(id TEXT PRIMARY KEY, user_id TEXT NOT NULL, data_enc BLOB)")
        con.execute("CREATE TABLE zz_parts(id TEXT PRIMARY KEY, user_id TEXT NOT NULL, record_id TEXT NOT NULL)")
    return core


def rid(name: str) -> str:
    """An id of the shape BALM mints for a row ("r_" and 16 hex digits)."""
    return "r_" + hashlib.sha256(name.encode()).hexdigest()[:16]


def record(uid, row_id, table="zz_records"):
    con = db.get_db()
    with db.tx(con):
        con.execute(f"INSERT INTO {table}(id, user_id) VALUES(?,?)", (row_id, uid))


def emit(uid, ref_id, *, kind="thing", card="zz", ref_type="zz_record", title="Synthetic entry"):
    return int(timeline.emit(uid, card=card, kind=kind, occurred_at="2026-03-04", title=title,
                             ref_type=ref_type, ref_id=ref_id))


RECORDS = (("zz_records", "id"),)


def ids(rows):
    return [r[0] for r in rows]


def test_an_entry_is_orphaned_only_when_its_own_persons_record_is_gone(shelf):
    a, b = mkuser("u_orph_a"), mkuser("u_orph_b")
    record(a, rid("r-live"))
    record(b, rid("r-b-only"))
    live = emit(a, rid("r-live"))
    gone = emit(a, rid("r-gone"), kind="part")
    emit(a, rid("r-gone"), ref_type="zz_other")            # another reference type: not asked about
    emit(a, rid("r-gone"), card="yy")                      # another card
    theirs = emit(a, rid("r-b-only"))                      # someone else's record is not mine
    owners = emit(b, rid("r-b-only"))
    no_ref = emit(a, "")                              # points at nothing: never an orphan
    con = db.get_db()
    found = timeline.orphaned(con, card="zz", ref_type="zz_record", records=RECORDS)
    assert found == [(gone, a, "part"), (theirs, a, "thing")]
    assert live not in ids(found) and owners not in ids(found) and no_ref not in ids(found)
    assert ids(timeline.referring(con, card="zz", ref_type="zz_record")) == [live, gone, theirs, owners], \
        "every entry of the class that carries an id, oldest first"


def test_a_record_in_any_of_the_cards_tables_keeps_the_entry(shelf):
    uid = mkuser("u_orph_c")
    con = db.get_db()
    with db.tx(con):
        con.execute("INSERT INTO zz_papers(id, user_id, doc_id) VALUES(?, ?, ?)",
                    (rid("p1"), uid, rid("doc-1")))
    record(uid, rid("r1"))
    in_first, in_second, nowhere = emit(uid, rid("r1")), emit(uid, rid("doc-1")), emit(uid, rid("p1"))
    found = ids(timeline.orphaned(con, card="zz", ref_type="zz_record",
                                  records=(("zz_records", "id"), ("zz_papers", "doc_id"))))
    assert found == [nowhere], "p1 is a row id, not what the entries point at"
    assert in_first not in found and in_second not in found


def test_a_reference_from_outside_is_sealed_and_never_called_orphaned_by_comparison(shelf):
    """A paper's id or a trial number is not an id BALM minted: it is sealed in
    the entry (the plain column is empty), so it cannot be compared with a
    column. The entry is kept while the person has ANY row in the card's
    tables and goes only when they have none, exactly like a sealed id."""
    has_some, has_none = mkuser("u_orph_l"), mkuser("u_orph_m")
    con = db.get_db()
    with db.tx(con):
        con.execute("INSERT INTO zz_papers(id, user_id, doc_id) VALUES(?, ?, 'pmid:11111111')",
                    (rid("paper"), has_some))
    kept = emit(has_some, "pmid:11111111")
    unknown = emit(has_some, "pmid:99999999")        # no such paper, but that cannot be told
    gone = emit(has_none, "pmid:11111111")
    rows = {r["id"]: r for r in con.execute("SELECT id, ref_id, ref_enc FROM timeline_events")}
    for event_id in (kept, unknown, gone):
        assert rows[event_id]["ref_id"] == "" and rows[event_id]["ref_enc"] is not None
        assert b"pmid" not in bytes(rows[event_id]["ref_enc"])
    found = ids(timeline.orphaned(con, card="zz", ref_type="zz_record",
                                  records=(("zz_papers", "doc_id"),)))
    assert found == [gone]
    assert ids(timeline.referring(con, card="zz", ref_type="zz_record")) == [kept, unknown, gone]
    # and the person still reads the reference, and can remove by it
    assert [e["ref_id"] for e in timeline.list(has_some)] == ["pmid:99999999", "pmid:11111111"]
    assert timeline.remove(has_some, card="zz", ref_type="zz_record", ref_id="pmid:99999999") == 1
    assert [int(e["id"]) for e in timeline.list(has_some)] == [kept]


def test_a_sealed_id_is_decided_only_for_a_person_with_no_record_left(shelf):
    has_some, has_none = mkuser("u_orph_d"), mkuser("u_orph_e")
    record(has_some, rid("row-1"), table="zz_sealed")
    undecided = emit(has_some, "NCT-A")
    gone = emit(has_none, "NCT-A")
    con = db.get_db()
    found = timeline.orphaned(con, card="zz", ref_type="zz_record", records=(("zz_sealed", None),))
    assert ids(found) == [gone]
    assert undecided in ids(timeline.referring(con, card="zz", ref_type="zz_record"))


def test_a_failed_lookup_raises_and_never_answers_orphaned(shelf):
    uid = mkuser("u_orph_f")
    emit(uid, rid("r-gone"))
    con = db.get_db()
    with pytest.raises(sqlite3.Error):
        timeline.orphaned(con, card="zz", ref_type="zz_record", records=(("zz_missing", "id"),))
    with pytest.raises(sqlite3.Error):
        timeline.orphaned(con, card="zz", ref_type="zz_record", records=(("zz_records", "no_such_column"),))
    with pytest.raises(sqlite3.Error):
        timeline.surplus(con, card="zz", ref_type="zz_record", kind="thing", records=RECORDS,
                         part=("zz_missing", "record_id"))
    for bad in ((("zz_records; DROP TABLE users", "id"),), (("zz_records", "id = id OR 1"),), ()):
        with pytest.raises(ValueError):
            timeline.orphaned(con, card="zz", ref_type="zz_record", records=bad)
    assert len(timeline.list(uid)) == 1


def test_the_helpers_read_on_a_read_only_connection_and_cannot_write_through_it(shelf):
    uid = mkuser("u_orph_g")
    gone = emit(uid, rid("r-gone"))
    ro = sqlite3.connect((shelf["data"] / "balm.db").as_uri() + "?mode=ro", uri=True, isolation_level=None)
    try:
        assert ids(timeline.orphaned(ro, card="zz", ref_type="zz_record", records=RECORDS)) == [gone]
        assert ("zz", "zz_record", "thing", 1) in timeline.tally(ro)
        with pytest.raises(sqlite3.Error):
            timeline.delete_ids(ro, [gone])
    finally:
        ro.close()
    assert len(timeline.list(uid)) == 1


def test_surplus_counts_entries_beyond_the_parts_of_a_record_that_still_exists(shelf):
    uid = mkuser("u_orph_h")
    record(uid, rid("r1"))
    record(uid, rid("r2"))
    con = db.get_db()
    with db.tx(con):
        con.execute("INSERT INTO zz_parts(id, user_id, record_id) VALUES('pa', ?, ?)", (uid, rid("r1")))
        for part_id in ("pb", "pc", "pd"):  # more parts than entries: never negative
            con.execute("INSERT INTO zz_parts(id, user_id, record_id) VALUES(?, ?, ?)",
                        (part_id, uid, rid("r2")))
    for _ in range(3):
        emit(uid, rid("r1"), kind="part")       # three entries, one part left: two are leftovers
    emit(uid, rid("r2"), kind="part")
    emit(uid, rid("r-gone"), kind="part")       # its record is gone: an orphan, not a leftover part
    emit(uid, rid("r1"), kind="thing")

    def count(kind):
        return timeline.surplus(con, card="zz", ref_type="zz_record", kind=kind, records=RECORDS,
                                part=("zz_parts", "record_id"))
    assert count("part") == 2
    assert count("nothing-of-this-kind") == 0


def test_tally_names_every_class_and_delete_ids_takes_only_what_it_is_given(shelf):
    uid, other = mkuser("u_orph_i"), mkuser("u_orph_j")
    a, b, c = emit(uid, rid("r1")), emit(uid, rid("r2"), kind="part"), emit(other, rid("r1"))
    con = db.get_db()
    assert timeline.tally(con) == [("zz", "zz_record", "part", 1), ("zz", "zz_record", "thing", 2)]
    audit.record(uid, "zz.delete", subject_user_id=uid)
    before = audit.last_seq()
    assert timeline.delete_ids(con, [a, c]) == 2
    assert timeline.delete_ids(con, [a, c, 987654321]) == 0, "already gone or never there: no error"
    assert [int(e["id"]) for e in timeline.list(uid)] == [b]
    assert timeline.list(other) == []
    assert audit.last_seq() == before, "only timeline rows go"


def test_delete_ids_joins_the_callers_transaction(shelf):
    uid = mkuser("u_orph_k")
    a = emit(uid, rid("r1"))
    con = db.get_db()
    with pytest.raises(RuntimeError):
        with db.tx(con):
            assert timeline.delete_ids(con, [a]) == 1
            raise RuntimeError("the caller changes its mind")
    assert [int(e["id"]) for e in timeline.list(uid)] == [a], "rolled back with the caller"
