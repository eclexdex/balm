"""Visit engine tests (pure store + validators, CONTRACT §11)."""
from __future__ import annotations

import json

import pytest

from balm.core import crypto, db as db_mod
from balm.core.blobs import BlobNotFound
from balm.lanes.visit import engine


@pytest.fixture()
def store(harness, member):
    return engine.Store(member.user["id"], db_mod.get_db(),
                        crypto.keyring.for_user(member.user["id"]))


def _visit(**kw):
    body = {
        "visit_date": "2026-06-15",
        "facility": "Synthetic General Hospital",
        "provider": "Dr. Ada Fake",
        "provider_contact_id": "careteam-ab12",
        "reason": "Annual synthetic check-up",
        "summary": "All fabricated values within synthetic ranges.",
    }
    body.update(kw)
    return body


# --------------------------------------------------------------- validators
@pytest.mark.parametrize("bad", [
    "2026-02-30", "2026-13-01", "20260615", "15/06/2026", "", None, 20260615,
    "1899-12-31",
])
def test_visit_date_rejects(bad):
    with pytest.raises(engine.BadParam):
        engine.check_visit_date(bad)


def test_visit_date_accepts_bounds():
    assert engine.check_visit_date("2026-06-15") == "2026-06-15"
    assert engine.check_visit_date("1900-01-01") == "1900-01-01"


def test_text_caps_reject_not_truncate():
    with pytest.raises(engine.BadParam):
        engine.check_facility("x" * 201)
    with pytest.raises(engine.BadParam):
        engine.check_reason("x" * 301)
    with pytest.raises(engine.BadParam):
        engine.check_summary("x" * 20001)
    assert engine.check_facility(" ok ") == "ok"


def test_contact_id_charset():
    assert engine.check_contact_id(None) is None
    assert engine.check_contact_id("") is None
    assert engine.check_contact_id("careteam-Ab_12") == "careteam-Ab_12"
    for bad in ("has space", "x" * 65, 7, "../etc"):
        with pytest.raises(engine.BadParam):
            engine.check_contact_id(bad)


def test_followup_validators():
    assert engine.check_followup_text(" do labs ") == "do labs"
    with pytest.raises(engine.BadParam):
        engine.check_followup_text("   ")
    with pytest.raises(engine.BadParam):
        engine.check_followup_text("x" * 301)
    with pytest.raises(engine.BadParam):
        engine.check_due("tomorrow")


def test_query_and_year():
    assert engine.check_query(None) == ""
    with pytest.raises(engine.BadParam):
        engine.check_query("x" * 201)
    assert engine.check_year("2026") == "2026"
    assert engine.check_year(None) is None
    with pytest.raises(engine.BadParam):
        engine.check_year("26")


# ------------------------------------------------------------------- store
def test_create_get_roundtrip_encrypted_at_rest(store):
    v = store.create(_visit())
    assert v["facility"] == "Synthetic General Hospital"
    assert v["provider_contact_id"] == "careteam-ab12"
    row = store.con.execute("SELECT detail_enc FROM visit_visits WHERE id=?",
                            (v["id"],)).fetchone()
    blob = bytes(row["detail_enc"])
    assert b"Synthetic General Hospital" not in blob
    assert b"Dr. Ada Fake" not in blob
    got = store.get(v["id"])
    assert got["summary"].startswith("All fabricated")


def test_update_merges_and_reseals(store):
    v = store.create(_visit())
    out = store.update(v["id"], {"facility": "Mock Clinic West",
                                 "visit_date": "2026-07-01"})
    assert out["facility"] == "Mock Clinic West"
    assert out["visit_date"] == "2026-07-01"
    assert out["reason"] == "Annual synthetic check-up"  # untouched
    with pytest.raises(engine.BadParam):
        store.update(v["id"], {"visit_date": "not-a-date"})


def test_list_orders_desc_and_filters(store):
    store.create(_visit(visit_date="2026-02-01", facility="Alpha"))
    store.create(_visit(visit_date="2025-12-31", facility="Beta"))
    store.create(_visit(visit_date="2026-10-05", facility="Gamma"))
    lst = store.list()
    assert [x["visit_date"] for x in lst] == ["2026-10-05", "2026-02-01",
                                              "2025-12-31"]
    assert [x["facility"] for x in store.list(year="2026")] == \
        ["Gamma", "Alpha"]
    assert [x["facility"] for x in store.list(q="beta")] == ["Beta"]
    assert store.list(q="nothing-matches") == []


def test_ownership_scoping(harness, member, other, store):
    v = store.create(_visit())
    stranger = engine.Store(other.user["id"], db_mod.get_db(),
                            crypto.keyring.for_user(other.user["id"]))
    with pytest.raises(engine.NotFound):
        stranger.get(v["id"])
    with pytest.raises(engine.NotFound):
        stranger.update(v["id"], {"facility": "X"})
    with pytest.raises(engine.NotFound):
        stranger.delete(v["id"])
    with pytest.raises(engine.NotFound):
        stranger.add_followup(v["id"], "steal", "2026-12-01")
    with pytest.raises(engine.NotFound):
        stranger.list_followups(v["id"])
    with pytest.raises(engine.NotFound):
        stranger.add_attachments(v["id"], ["b" * 32])
    with pytest.raises(engine.NotFound):
        stranger.attachment_row(v["id"], "nope")
    assert stranger.list() == []


def test_attachments_lifecycle_and_cap(harness, member, store):
    v = store.create(_visit())
    blobs = harness.app.state.blobs
    ids = [blobs.put(member.user["id"], "visit", f"data{i}".encode(),
                     mime="text/plain", name_hint=f"a{i}.txt").id
           for i in range(engine.ATTACH_MAX_PER_VISIT)]
    rows = store.add_attachments(v["id"], ids)
    assert len(rows) == engine.ATTACH_MAX_PER_VISIT
    with pytest.raises(engine.LimitReached):
        store.add_attachments(v["id"], [ids[0]])
    att = store.list_attachments(v["id"])
    assert len(att) == engine.ATTACH_MAX_PER_VISIT
    blob_id = store.delete_attachment(v["id"], rows[0]["id"])
    assert blob_id == ids[0]
    # wrong visit -> miss even though the row exists
    with pytest.raises(engine.NotFound):
        store.attachment_row(v["id"], rows[1]["id"] + "x")


def test_followups_lifecycle(store):
    v = store.create(_visit())
    f = store.add_followup(v["id"], "Book synthetic ultrasound",
                           "2026-12-01")
    assert f["done"] is False
    assert f["due"] == "2026-12-01"
    f2 = store.set_followup_done(f["id"], True)
    assert f2["done"] is True
    f3 = store.set_followup_done(f["id"], False)
    assert f3["done"] is False
    with pytest.raises(engine.BadParam):
        store.set_followup_done(f["id"], "yes")
    store.delete_followup(f["id"])
    with pytest.raises(engine.NotFound):
        store.get_followup(f["id"])


def test_delete_returns_blob_ids_and_cascades(harness, member, store):
    blobs = harness.app.state.blobs
    v = store.create(_visit())
    bid = blobs.put(member.user["id"], "visit", b"x", mime="text/plain",
                    name_hint="x.txt").id
    store.add_attachments(v["id"], [bid])
    store.add_followup(v["id"], "f", "2027-01-01")
    info = store.delete(v["id"])
    assert info["blob_ids"] == [bid]
    assert info["followups"] == 1
    assert store.con.execute(
        "SELECT COUNT(*) AS n FROM visit_followups WHERE visit_id=?",
        (v["id"],)).fetchone()["n"] == 0
    assert store.con.execute(
        "SELECT COUNT(*) AS n FROM visit_attachments WHERE visit_id=?",
        (v["id"],)).fetchone()["n"] == 0
    with pytest.raises(engine.NotFound):
        store.get(v["id"])


def test_summary_math_with_fixed_today(store):
    store.create(_visit(visit_date="2026-01-10", facility="Old Clinic"))
    store.create(_visit(visit_date="2026-11-01", facility="Recent"))
    store.create(_visit(visit_date="2026-12-20", facility="Future Appt"))
    v_recent = store.list(q="Recent")[0]
    store.add_followup(v_recent["id"], "overdue thing", "2026-11-05")
    store.add_followup(v_recent["id"], "future thing", "2026-11-09")
    s = store.summary(today="2026-11-07")
    assert s["visits"] == 3
    assert s["this_year"] == 3
    assert s["followups_open"] == 2
    assert s["followups_overdue"] == 1
    assert s["last_visit"] == {"date": "2026-11-01", "facility": "Recent"}
    # future visit (2026-12-20) loses to the sooner follow-up (2026-11-09)
    assert s["next_upcoming"] == {"kind": "followup", "date": "2026-11-09",
                                  "label": "future thing"}
    s2 = store.summary(today="2026-11-08")
    assert s2["next_upcoming"] == {"kind": "followup", "date": "2026-11-09",
                                   "label": "future thing"}  # overdue skipped
    store.set_followup_done(
        store.list_followups(v_recent["id"])[1]["id"], True)
    s3 = store.summary(today="2026-12-10")
    assert s3["next_upcoming"]["kind"] == "visit"  # future appt is next
    assert s3["followups_open"] == 1
    assert store.summary(today="2026-12-25")["next_upcoming"] is None


def test_summary_visit_wins_when_sooner(store):
    store.create(_visit(visit_date="2026-11-08", facility="Sooner"))
    v = store.list()[0]
    store.add_followup(v["id"], "later", "2026-11-30")
    s = store.summary(today="2026-11-07")
    assert s["next_upcoming"]["kind"] == "visit"
    assert s["next_upcoming"]["date"] == "2026-11-08"


def test_export_builders(harness, member, store):
    blobs = harness.app.state.blobs
    v = store.create(_visit())
    ref = blobs.put(member.user["id"], "visit", b"attach", mime="text/plain",
                    name_hint="report.txt")
    store.add_attachments(v["id"], [ref.id])
    store.add_followup(v["id"], "call clinic", "2026-12-01")
    fups = {v["id"]: store.list_followups(v["id"])}
    data = json.loads(engine.build_visits_json([v], fups))
    assert data[0]["facility"] == "Synthetic General Hospital"
    assert data[0]["followups"][0]["text"] == "call clinic"
    txt = engine.build_followups_txt([v], fups).decode("utf-8")
    assert "[open] 2026-12-01 call clinic" in txt
    atts = store.list_attachments(v["id"])
    meta = {ref.id: blobs.meta(member.user["id"], ref.id)}
    aj = json.loads(engine.build_attachments_json(atts, meta))
    assert aj[0]["name"] == "report.txt"
    assert aj[0]["sha256"] == ref.sha256
    aj2 = json.loads(engine.build_attachments_json(atts, {}))
    assert aj2[0]["name"] is None  # missing blob degrades, never crashes


def test_timeline_title_cap():
    t = engine.timeline_title({"facility": "F", "provider": "",
                               "reason": "r" * 500})
    assert len(t) <= engine.TITLE_MAX
    assert engine.timeline_title({"facility": "", "provider": "P",
                                  "reason": ""}) == "Visit at P"


def test_shred_via_blobstore(harness, member, store):
    """Engine hands back blob ids; the caller shreds via BlobStore.delete."""
    blobs = harness.app.state.blobs
    v = store.create(_visit())
    ref = blobs.put(member.user["id"], "visit", b"zz", mime="text/plain",
                    name_hint="z.txt")
    store.add_attachments(v["id"], [ref.id])
    info = store.delete(v["id"])
    for bid in info["blob_ids"]:
        blobs.delete(member.user["id"], bid)
    with pytest.raises(BlobNotFound):
        blobs.get(member.user["id"], ref.id)
