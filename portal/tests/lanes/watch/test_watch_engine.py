"""Watch engine tests (pure cadence math + store, CONTRACT §11)."""
from __future__ import annotations

from datetime import date as _date

import pytest

from balm.core import crypto, db as db_mod
from balm.lanes.watch import engine

TODAY = "2026-11-07"          # fixed calendar for every pure test


@pytest.fixture()
def store(harness, member):
    return engine.Store(member.user["id"], db_mod.get_db(),
                        crypto.keyring.for_user(member.user["id"]))


@pytest.fixture()
def other_store(harness, other):
    return engine.Store(other.user["id"], db_mod.get_db(),
                        crypto.keyring.for_user(other.user["id"]))


def _item(**kw):
    body = {
        "title": "Synthetic quarterly lab panel",
        "category": "lab",
        "cadence_n": 3,
        "cadence_unit": "m",
        "anchor_date": "2026-08-10",
        "artifact_ref": None,
        "note": "",
    }
    body.update(kw)
    return body


# ------------------------------------------------------------ date math
def test_add_months_clamps_to_month_end():
    assert engine.add_months(_date(2026, 1, 31), 1) == _date(2026, 2, 28)
    assert engine.add_months(_date(2024, 1, 31), 1) == _date(2024, 2, 29)
    assert engine.add_months(_date(2026, 10, 31), 1) == _date(2026, 11, 30)
    assert engine.add_months(_date(2024, 2, 29), 12) == _date(2025, 2, 28)


def test_add_cadence_units():
    assert engine.add_cadence(_date(2026, 11, 7), 10, "d") == _date(2026, 11, 17)
    assert engine.add_cadence(_date(2026, 11, 7), 2, "w") == _date(2026, 11, 21)
    assert engine.add_cadence(_date(2026, 11, 7), 3, "m") == _date(2027, 2, 7)


def test_cadence_label():
    assert engine.cadence_label(3, "m") == "every 3 months"
    assert engine.cadence_label(1, "w") == "every 1 week"
    assert engine.cadence_label(30, "d") == "every 30 days"


def test_next_due_from_anchor_then_events():
    item = {"anchor_date": "2026-08-10", "cadence_n": 3,
            "cadence_unit": "m", "archived": False, "snoozed_until": ""}
    assert engine.next_due_date(item, []) == "2026-11-10"
    events = [{"done_date": "2026-11-12"}]
    assert engine.next_due_date(item, events) == "2027-02-12"
    # latest done wins regardless of list order
    events = [{"done_date": "2026-11-12"}, {"done_date": "2026-12-01"}]
    assert engine.next_due_date(item, events) == "2027-03-01"


def test_next_due_snooze_only_pushes_out():
    item = {"anchor_date": "2026-08-10", "cadence_n": 3,
            "cadence_unit": "m", "archived": False,
            "snoozed_until": "2026-12-01"}
    assert engine.next_due_date(item, []) == "2026-12-01"
    item["snoozed_until"] = "2026-10-01"   # earlier than real due: ignored
    assert engine.next_due_date(item, []) == "2026-11-10"


def test_next_due_archived_is_empty():
    item = {"anchor_date": "2026-08-10", "cadence_n": 3,
            "cadence_unit": "m", "archived": True, "snoozed_until": ""}
    assert engine.next_due_date(item, []) == ""


def test_due_band_boundaries():
    t = TODAY
    assert engine.due_band("2026-11-06", t) == "overdue"
    assert engine.due_band(t, t) == "due7"
    assert engine.due_band("2026-11-14", t) == "due7"     # today+7 inclusive
    assert engine.due_band("2026-11-15", t) == "upcoming"  # today+8 out
    assert engine.due_band("", t) == "done"


def test_days_off():
    assert engine.days_off("2026-11-07", TODAY) == 0
    assert engine.days_off("2026-11-01", TODAY) == -6
    assert engine.days_off("2026-12-07", TODAY) == 30
    assert engine.days_off("", TODAY) is None


# ------------------------------------------------------------ validators
@pytest.mark.parametrize("bad", [
    "2026-02-30", "2026-13-01", "20261107", "07/11/2026", "", None, 20261107,
    "1899-12-31",
])
def test_anchor_rejects(bad):
    with pytest.raises(engine.BadParam):
        engine.check_anchor(bad)


def test_title_required_and_capped():
    with pytest.raises(engine.BadParam):
        engine.check_title("   ")
    with pytest.raises(engine.BadParam):
        engine.check_title("x" * 201)
    assert engine.check_title(" ok ") == "ok"


def test_category_enum():
    for good in engine.CATEGORIES:
        assert engine.check_category(good) == good
    for bad in ("labs", "Lab", "", None, 1):
        with pytest.raises(engine.BadParam):
            engine.check_category(bad)


def test_cadence_bounds():
    assert engine.check_cadence(3, "m") == (3, "m")
    assert engine.check_cadence(13, "m") == (13, "m")   # annual+1 is legal
    assert engine.check_cadence(52, "w") == (52, "w")
    for bad_n, bad_u in ((0, "d"), (-1, "w"), (121, "m"), (121, "d"),
                         (521, "w"), ("3", "m"), (3.5, "m"),
                         (True, "d"), (3, "x"), (3, "months"), (3, None)):
        with pytest.raises(engine.BadParam):
            engine.check_cadence(bad_n, bad_u)


def test_snooze_bounds():
    assert engine.check_snooze_days(1) == 1
    assert engine.check_snooze_days(180) == 180
    for bad in (0, 181, -1, "7", 7.5, True, None):
        with pytest.raises(engine.BadParam):
            engine.check_snooze_days(bad)


def test_artifact_ref_charset():
    assert engine.check_artifact_ref(None) is None
    assert engine.check_artifact_ref("") is None
    assert engine.check_artifact_ref("labs-run-0042.json") == "labs-run-0042.json"
    for bad in ("has space", "x" * 65, 7, "../etc", "labs#1"):
        with pytest.raises(engine.BadParam):
            engine.check_artifact_ref(bad)


def test_note_and_event_note_caps():
    with pytest.raises(engine.BadParam):
        engine.check_note("x" * 2001)
    with pytest.raises(engine.BadParam):
        engine.check_event_note("x" * 501)
    assert engine.check_event_note(" felt fine ") == "felt fine"


# ------------------------------------------------------------------ store
def test_create_get_roundtrip(store):
    it = store.create(_item(artifact_ref="labs-run-0042",
                            note="fast before draw"))
    got = store.get(it["id"], today=TODAY)
    assert got["title"] == "Synthetic quarterly lab panel"
    assert got["category"] == "lab"
    assert got["cadence_label"] == "every 3 months"
    assert got["artifact_ref"] == "labs-run-0042"
    assert got["note"] == "fast before draw"
    assert got["n_events"] == 0
    assert got["last_done"] is None
    assert got["next_due"] == "2026-11-10"
    assert got["band"] == "due7"
    assert got["days_off"] == 3


def test_list_filters_and_archived(store):
    store.create(_item(title="labs A"))
    store.create(_item(title="imaging B", category="imaging"))
    store.create(_item(title="archived C", category="other",
                       anchor_date="2025-01-01"))
    store.update(store.list(today=TODAY)[2]["id"], {"archived": True})
    assert len(store.list(today=TODAY)) == 3
    assert len(store.list(today=TODAY, include_archived=False)) == 2
    assert len(store.list(q="imaging", today=TODAY)) == 1
    assert len(store.list(category="lab", today=TODAY)) == 1
    assert store.list(q="no-such-thing", today=TODAY) == []


def test_update_merges(store):
    it = store.create(_item())
    upd = store.update(it["id"], {"title": "Renamed panel",
                                  "cadence_n": 6}, today=TODAY)
    assert upd["title"] == "Renamed panel"
    assert upd["cadence_n"] == 6
    assert upd["cadence_label"] == "every 6 months"
    assert upd["category"] == "lab"          # untouched field survives
    assert upd["next_due"] == "2027-02-10"   # 6m from anchor


def test_update_revalidates(store):
    it = store.create(_item())
    with pytest.raises(engine.BadParam):
        store.update(it["id"], {"cadence_unit": "fortnights"})
    still = store.get(it["id"], today=TODAY)
    assert still["cadence_unit"] == "m"      # failed update changed nothing


def test_delete_cascades_events(store):
    it = store.create(_item())
    store.log_done(it["id"], "2026-11-09", "done early", today=TODAY)
    info = store.delete(it["id"])
    assert info["events_deleted"] == 1
    with pytest.raises(engine.NotFound):
        store.get(it["id"])
    assert db_mod.get_db().execute(
        "SELECT COUNT(*) AS n FROM watch_events").fetchone()["n"] == 0


def test_ownership_is_404_not_403(store, other_store):
    it = store.create(_item())
    with pytest.raises(engine.NotFound):
        other_store.get(it["id"])
    with pytest.raises(engine.NotFound):
        other_store.update(it["id"], {"title": "hijack"})
    with pytest.raises(engine.NotFound):
        other_store.delete(it["id"])
    with pytest.raises(engine.NotFound):
        other_store.log_done(it["id"], TODAY, "", today=TODAY)
    with pytest.raises(engine.NotFound):
        other_store.snooze(it["id"], 7, TODAY)
    with pytest.raises(engine.NotFound):
        other_store.list_events(it["id"])
    assert other_store.list(today=TODAY) == []


def test_log_done_advances_and_clears_snooze(store):
    it = store.create(_item())                        # due 2026-11-10
    store.snooze(it["id"], 30, TODAY)                 # pushed to 2026-12-07
    assert store.get(it["id"], today=TODAY)["next_due"] == "2026-12-07"
    res = store.log_done(it["id"], "2026-11-09", "drew today", today=TODAY)
    item = res["item"]
    assert item["snoozed_until"] == ""                # completion clears it
    assert item["next_due"] == "2027-02-09"           # 3m from done date
    assert item["last_done"] == "2026-11-09"
    assert item["n_events"] == 1
    assert res["event"]["note"] == "drew today"


def test_done_event_backdate_and_delete(store):
    it = store.create(_item())
    res = store.log_done(it["id"], "2026-10-20", "", today=TODAY)
    assert res["item"]["next_due"] == "2027-01-20"
    ev = store.list_events(it["id"])[0]
    store.delete_event(it["id"], ev["id"])
    assert store.list_events(it["id"]) == []
    assert store.get(it["id"], today=TODAY)["next_due"] == "2026-11-10"


def test_snooze_bounds_and_effect(store):
    it = store.create(_item())
    s = store.snooze(it["id"], 7, TODAY)
    assert s["snoozed_until"] == "2026-11-14"
    assert s["next_due"] == "2026-11-14"
    assert s["band"] == "due7"                        # still inside window
    s2 = store.snooze(it["id"], 60, TODAY)
    assert s2["next_due"] == "2027-01-06"
    assert s2["band"] == "upcoming"
    with pytest.raises(engine.BadParam):
        store.snooze(it["id"], 0, TODAY)


def test_event_join_enforced(store):
    it = store.create(_item())
    it2 = store.create(_item(title="second"))
    res = store.log_done(it["id"], TODAY, "", today=TODAY)
    eid = res["event"]["id"]
    with pytest.raises(engine.NotFound):              # right event, wrong item
        store.get_event(it2["id"], eid)
    with pytest.raises(engine.NotFound):
        store.delete_event(it2["id"], eid)


def test_foreign_event_row_never_visible(store, other_store):
    """A foreign-user event row aimed at my item must be a miss everywhere
    (ownership filter), never a decryption attempt."""
    it = store.create(_item())
    con = db_mod.get_db()
    eid = "foreignev" + "01"
    blob = other_store.ukey.seal_json(
        {"note": "not yours"},
        other_store._aad_event(eid, it["id"]))
    # (the row's day is sealed under the foreign owner's key, as every row's is)
    con.execute(
        "INSERT INTO watch_events(id, user_id, item_id, done_date,"
        " note_enc, facts_enc, created) VALUES(?,?,?,'',?,?,?)",
        (eid, other_store.uid, it["id"], blob,
         other_store._seal_done(eid, "2026-01-01"), "2026-01-01T00:00:00"))
    with pytest.raises(engine.NotFound):
        store.get_event(it["id"], eid)
    evs = store.list_events(it["id"])
    assert all(e["id"] != eid for e in evs)
    with pytest.raises(engine.NotFound):
        store.delete_event(it["id"], eid)


# ----------------------------------------------------------------- board
def test_board_groups_and_sorts(store):
    store.create(_item(title="overdue labs", anchor_date="2026-04-01"))
    store.create(_item(title="soon imaging", category="imaging",
                       cadence_n=1, cadence_unit="w",
                       anchor_date="2026-11-02"))     # due 11-09
    store.create(_item(title="later visit", category="visit",
                       cadence_n=26, cadence_unit="w",
                       anchor_date="2026-06-01"))     # due ~2026-11-30
    store.create(_item(title="done thing", category="other",
                       anchor_date="2026-11-06"))
    store.update(store.list(q="done thing", today=TODAY)[0]["id"],
                 {"archived": True})
    b = store.board(TODAY)
    assert [i["title"] for i in b["overdue"]] == ["overdue labs"]
    assert [i["title"] for i in b["due7"]] == ["soon imaging"]
    assert [i["title"] for i in b["upcoming"]] == ["later visit"]
    assert b["counts"] == {"overdue": 1, "due7": 1, "upcoming": 1}
    assert b["notifications"] == "none"               # D11 stated in payload
    # done_last30 counts real events in the window
    store.log_done(store.list(q="soon imaging", today=TODAY)[0]["id"],
                   "2026-11-05", "", today=TODAY)
    assert store.board(TODAY)["done_last30"] == 1


def test_board_category_and_query_filters(store):
    store.create(_item(title="labs one"))
    store.create(_item(title="scan two", category="imaging"))
    b = store.board(TODAY, category="lab")
    assert len(b["overdue"]) + len(b["due7"]) + len(b["upcoming"]) == 1
    b2 = store.board(TODAY, q="scan")
    assert len(b2["overdue"]) + len(b2["due7"]) + len(b2["upcoming"]) == 1


def test_summary_counts(store):
    store.create(_item())
    s = store.summary(TODAY)
    assert s["items"] == 1 and s["archived"] == 0
    assert s["overdue"] == 0 and s["due7"] == 1 and s["upcoming"] == 0


# ---------------------------------------------------- encryption at rest
def test_plaintext_never_stored(harness, store):
    marker_title = "MarkerTitleZZ9pluralZ"
    marker_note = "MarkerNoteQQ7alpha"
    it = store.create(_item(title=marker_title, note=marker_note))
    store.log_done(it["id"], TODAY, "MarkerEventNoteXY3", today=TODAY)
    raw = b""
    for suffix in ("", "-wal", "-shm"):
        p = harness.tmpdir / "data" / f"balm.db{suffix}"
        if p.exists():
            raw += p.read_bytes()
    assert marker_title.encode() not in raw
    assert marker_note.encode() not in raw
    assert b"MarkerEventNoteXY3" not in raw


def test_aad_forgery_rejected(store):
    it = store.create(_item())
    row = db_mod.get_db().execute(
        "SELECT detail_enc FROM watch_items WHERE id=?", (it["id"],)
    ).fetchone()
    # swap in another row's ciphertext under this row's AAD -> open fails
    other = store.create(_item(title="another"))
    row2 = db_mod.get_db().execute(
        "SELECT detail_enc FROM watch_items WHERE id=?", (other["id"],)
    ).fetchone()
    db_mod.get_db().execute(
        "UPDATE watch_items SET detail_enc=? WHERE id=?",
        (row2["detail_enc"], it["id"]))
    with pytest.raises(Exception):
        store.get(it["id"], today=TODAY)


# ------------------------------------------------------------- demo seed
def test_demo_seed_specs_synthetic_and_anchored():
    specs = engine.demo_seed_specs(TODAY)
    titles = " ".join(s["title"] for s in specs)
    assert "quarterly lab panel" in titles
    assert "annual imaging" in titles
    assert all(s["title"].startswith("Demo (synthetic):") for s in specs)
    assert all(engine.check_anchor(s["anchor_date"]) for s in specs)
    # spread across bands: at least one overdue and one upcoming at TODAY
    bands = [engine.due_band(
        engine.next_due_date(
            {**s, "archived": False, "snoozed_until": ""}, []), TODAY)
        for s in specs]
    assert "overdue" in bands and "upcoming" in bands


def test_export_builders_deterministic(store):
    it = store.create(_item())
    store.log_done(it["id"], "2026-11-09", "note one", today=TODAY)
    items = store.list(today=TODAY)
    events = {i["id"]: store.list_events(i["id"]) for i in items}
    js1 = engine.build_items_json(items, events)
    js2 = engine.build_items_json(items, events)
    assert js1 == js2
    assert b"Synthetic quarterly lab panel" in js1
    assert b"note one" in js1
    txt = engine.build_done_log_txt(items, events)
    assert b"2026-11-09" in txt
    empty = engine.build_done_log_txt([], {})
    assert empty.startswith(b"BALM watch")
    assert b"never logged done" not in empty
