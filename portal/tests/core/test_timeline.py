"""Timeline: encrypted titles, filters, search (§3)."""
from __future__ import annotations

from balm.core import crypto, timeline
from core_conftest import mkuser


def test_emit_and_list_roundtrip(core):
    uid = mkuser()
    tid = timeline.emit(
        uid, card="labs", kind="labs.uploaded", occurred_at="2026-03-04T10:00:00",
        title="Synthetic lipid panel uploaded", ref_type="blob", ref_id="b1",
    )
    assert tid
    evts = timeline.list(uid)
    assert len(evts) == 1
    assert evts[0]["title"] == "Synthetic lipid panel uploaded"
    assert evts[0]["card"] == "labs"
    assert evts[0]["kind"] == "labs.uploaded"
    assert evts[0]["ref_id"] == "b1"


def test_title_encrypted_at_rest(core):
    uid = mkuser()
    timeline.emit(
        uid, card="imaging", kind="imaging.study", occurred_at="2026-01-01",
        title="SECRET-TITLE-must-be-encrypted", ref_type="study", ref_id="s1",
    )
    con = core and __import__("balm.core.db", fromlist=["get_db"]).get_db()
    row = con.execute("SELECT title_enc FROM timeline_events").fetchone()
    assert b"SECRET-TITLE-must-be-encrypted" not in bytes(row["title_enc"])


def test_filters_cards_and_dates(core):
    uid = mkuser()
    timeline.emit(uid, card="labs", kind="k1", occurred_at="2026-01-02",
                  title="labs A", ref_type="x", ref_id="1")
    timeline.emit(uid, card="imaging", kind="k2", occurred_at="2026-02-03",
                  title="imaging B", ref_type="x", ref_id="2")
    timeline.emit(uid, card="labs", kind="k3", occurred_at="2026-03-04",
                  title="labs C", ref_type="x", ref_id="3")
    assert [e["title"] for e in timeline.list(uid, cards=["labs"])] == [
        "labs C", "labs A"
    ]
    got = [e["title"] for e in timeline.list(uid, since="2026-01-15",
                                             until="2026-02-10")]
    assert got == ["imaging B"]
    # date-only 'until' includes that whole day
    got = [e["title"] for e in timeline.list(uid, until="2026-01-02")]
    assert got == ["labs A"]
    # date-only 'since' includes date-only rows of that same day (regression:
    # reported by V-TIMELINE — a padded T00:00:00 bound excluded them)
    got = [e["title"] for e in timeline.list(uid, since="2026-01-02",
                                             until="2026-01-02")]
    assert got == ["labs A"]


def test_user_isolation(core):
    u1 = mkuser("u_tl_a")
    u2 = mkuser("u_tl_b")
    timeline.emit(u1, card="labs", kind="k", occurred_at="2026-01-01",
                  title="mine only", ref_type="x", ref_id="1")
    assert timeline.list(u2) == []
    assert len(timeline.list(u1)) == 1


def test_search_titles(core):
    uid = mkuser()
    timeline.emit(uid, card="labs", kind="k", occurred_at="2026-01-01",
                  title="Hemoglobin trend review", ref_type="x", ref_id="1")
    timeline.emit(uid, card="labs", kind="k", occurred_at="2026-01-02",
                  title="Imaging follow-up", ref_type="x", ref_id="2")
    hits = timeline.search_titles(uid, "hemoglobin")
    assert len(hits) == 1 and hits[0]["title"] == "Hemoglobin trend review"
    assert len(timeline.search_titles(uid, "")) == 2


def test_shredded_user_titles_empty_not_crash(core):
    uid = mkuser()
    timeline.emit(uid, card="labs", kind="k", occurred_at="2026-01-01",
                  title="soon unreadable", ref_type="x", ref_id="1")
    crypto.keyring.shred(uid)
    # key gone: reading a fresh UserKey raises; list must degrade to empty title
    try:
        evts = timeline.list(uid)
        assert evts[0]["title"] == ""
    except crypto.KeyShredded:
        pass  # acceptable: shred is a hard stop


# ---- remove: a lane takes a deleted record's events off the timeline
def _emit(uid, ref_id, *, kind="visit", when="2026-03-04", title="Synthetic visit", card="visit",
          ref_type="visit"):
    return timeline.emit(uid, card=card, kind=kind, occurred_at=when, title=title,
                         ref_type=ref_type, ref_id=ref_id)


def test_remove_takes_every_event_of_one_record_and_nothing_else(core):
    from balm.core import audit
    uid, other = mkuser("u_tl_rm_a"), mkuser("u_tl_rm_b")
    _emit(uid, "v1")
    _emit(uid, "v1", kind="followup", when="2026-04-01", title="Follow-up: call the clinic")
    _emit(uid, "v1", kind="attachment", title="Visit attachment: scan.pdf")
    keep = [_emit(uid, "v2", title="Another synthetic visit"),
            _emit(uid, "v1", card="meds", ref_type="med", title="Started a synthetic medicine"),
            _emit(uid, "v1", ref_type="sheet", title="A sheet with the same id")]
    theirs = _emit(other, "v1", title="Someone else's visit")
    audit.record(uid, "visit.delete", subject_user_id=uid, target_type="visit", target_id="v1")
    before = len(audit.for_subject(uid))
    assert timeline.remove(uid, card="visit", ref_type="visit", ref_id="v1") == 3
    assert sorted(str(e["id"]) for e in timeline.list(uid)) == sorted(keep)
    assert [str(e["id"]) for e in timeline.list(other)] == [theirs], "never another person's events"
    assert timeline.remove(uid, card="visit", ref_type="visit", ref_id="v1") == 0, "nothing left: no error"
    assert len(audit.for_subject(uid)) == before, "the activity log keeps its history"


def test_remove_can_be_narrowed_to_one_entry_of_a_record_that_stays(core):
    uid = mkuser("u_tl_rm_c")
    visit = _emit(uid, "v1")
    a = _emit(uid, "v1", kind="followup", when="2026-04-01", title="Follow-up: call the clinic")
    b = _emit(uid, "v1", kind="followup", when="2026-04-01", title="Follow-up: book the scan")
    c = _emit(uid, "v1", kind="followup", when="2026-05-01", title="Follow-up: call the clinic")
    d = _emit(uid, "v1", kind="followup", when="2026-04-01", title="Follow-up: call the clinic")

    def left():
        return sorted(str(e["id"]) for e in timeline.list(uid))

    # kind + day + decrypted title, at most one: the oldest match goes
    assert timeline.remove(uid, card="visit", ref_type="visit", ref_id="v1", kind="followup",
                           occurred_at="2026-04-01", title="Follow-up: call the clinic", limit=1) == 1
    assert left() == sorted([visit, b, c, d])
    assert timeline.remove(uid, card="visit", ref_type="visit", ref_id="v1", kind="followup",
                           title="Follow-up: no such text") == 0
    assert timeline.remove(uid, card="visit", ref_type="visit", ref_id="v1", kind="followup",
                           occurred_at="2026-05-01") == 1
    assert left() == sorted([visit, b, d])
    assert timeline.remove(uid, card="visit", ref_type="visit", ref_id="v1", kind="followup", limit=0) == 0
    assert timeline.remove(uid, card="visit", ref_type="visit", ref_id="v1", kind="followup") == 2
    assert left() == [visit]


def test_remove_refuses_an_empty_reference(core):
    uid = mkuser("u_tl_rm_d")
    _emit(uid, "v1")
    for kw in ({"card": "", "ref_type": "visit", "ref_id": "v1"},
               {"card": "visit", "ref_type": "", "ref_id": "v1"},
               {"card": "visit", "ref_type": "visit", "ref_id": ""}):
        assert timeline.remove(uid, **kw) == 0
    assert len(timeline.list(uid)) == 1
