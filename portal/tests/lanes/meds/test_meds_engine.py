"""Meds engine unit tests: validators, encrypted store, ownership, day-bucket
adherence, export builders. No HTTP here (see test_meds_api.py; the
interaction check has its own file, test_meds_interactions.py)."""
from __future__ import annotations

import json
import re
from datetime import date, timedelta

import pytest

from balm.core import audit as audit_mod
from balm.core import auth as auth_mod
from balm.core import crypto, db as db_mod
from balm.lanes.meds import engine


# ------------------------------------------------------------- validators
def test_check_code_rxcui_shape():
    assert engine.check_code(None) == ""
    assert engine.check_code(" 104969 ") == "104969"
    for bad in ("abc", "RxNorm:1", "12.5", "104969012", "-1", "1_2", 7,
                "104 969"):
        with pytest.raises(engine.BadParam):
            engine.check_code(bad)


def test_check_code_accepts_exact_shapes():
    assert engine.check_code("104969") == "104969"
    assert engine.check_code("12345678") == "12345678"
    assert engine.check_code("0") == "0"


def test_check_day_calendar_and_bounds():
    for bad in ("2026-13-01", "2026-02-30", "20260101", "26-01-02",
                "2026-1-1", "2026-11-07T10:00", 7, None, "1899-12-31",
                "2101-01-01"):
        with pytest.raises(engine.BadParam):
            engine.check_day(bad)
    assert engine.check_day("2026-11-07") == "2026-11-07"


def test_check_checkin_day_future_rejected():
    today = engine.today_utc()
    assert engine.check_checkin_day(today) == today
    slack = (date.fromisoformat(today)
             + timedelta(days=engine.CHECKIN_SLACK_DAYS)).isoformat()
    assert engine.check_checkin_day(slack) == slack
    beyond = (date.fromisoformat(today) + timedelta(days=2)).isoformat()
    with pytest.raises(engine.BadParam):
        engine.check_checkin_day(beyond)


def test_check_route_enum():
    assert engine.check_route(None) == ""
    assert engine.check_route(" ORAL ") == "oral"
    assert engine.check_route("other") == "other"
    for bad in ("pill", "oral/inhaled", 7, "IV"):
        with pytest.raises(engine.BadParam):
            engine.check_route(bad)


def test_check_prescriber_charset():
    assert engine.check_prescriber(None) == ""
    assert engine.check_prescriber("dr-synthetic.7") == "dr-synthetic.7"
    for bad in ("has space", "x" * 65, "../etc", "a'b", 7):
        with pytest.raises(engine.BadParam):
            engine.check_prescriber(bad)


def test_check_med_end_before_start_rejected():
    with pytest.raises(engine.BadParam):
        engine.check_med({"name": "X", "start_day": "2026-11-07",
                          "end_day": "2026-11-06"})
    clean = engine.check_med({"name": "X", "start_day": "2026-11-07"})
    assert clean["end_day"] is None
    assert clean["start_day"] == "2026-11-07"


def test_check_med_name_required():
    with pytest.raises(engine.BadParam):
        engine.check_med({"name": "  "})
    with pytest.raises(engine.BadParam):
        engine.check_med({"name": "x" * 201})


def test_check_update_partial_merge():
    current = {"name": "Old", "code": "111111", "dose": "10 mg",
               "route": "oral", "schedule": "mornings",
               "prescriber_id": "", "notes": "note",
               "start_day": "2026-01-01", "end_day": None}
    clean = engine.check_update({"dose": "20 mg"}, current)
    assert clean == {"dose": "20 mg"}
    with pytest.raises(engine.BadParam):
        engine.check_update({"active": "nope"}, current)
    # explicit end clear + start move must still keep end >= start
    with pytest.raises(engine.BadParam):
        engine.check_update({"start_day": "2026-06-01",
                             "end_day": "2026-05-01"}, current)


# ------------------------------------------------------------------ store
@pytest.fixture()
def two_users(tmp_path):
    """Two real synthetic members on a temp DB with meds migrations."""
    (tmp_path / "master.key").write_bytes(b"k" * 32)
    db_mod.register_migrations("meds", engine.MIGRATIONS)
    db_mod.open(str(tmp_path / "t.db"))
    crypto.configure(str(tmp_path / "master.key"))
    audit_mod.configure(str(tmp_path))

    class U:
        def __init__(self, uid):
            self.id = uid
            self.con = db_mod.get_db()
            self.ukey = crypto.keyring.for_user(uid)

    import secrets as _s

    a = auth_mod._create_user(f"a-{_s.token_hex(4)}@example.test", "member",
                              "A", "correct-horse-battery-9")
    b = auth_mod._create_user(f"b-{_s.token_hex(4)}@example.test", "member",
                              "B", "correct-horse-battery-9")
    return U(a["id"]), U(b["id"])


def _med(name="Zytoquixinamine", **kw):
    return {"name": name, "code": "111111", "dose": "10 mg",
            "route": "oral", "schedule": "1 tab mornings",
            "prescriber_id": "dr-synthetic", "notes": "take with food",
            "start_day": "2026-01-05", **kw}


def test_store_roundtrip(two_users):
    a, _ = two_users
    s = engine.Store(a.id, a.con, a.ukey)
    med = s.create(_med())
    assert med["name"] == "Zytoquixinamine"
    assert med["active"] is True
    assert med["code"] == "111111"
    got = s.get(med["id"])
    assert got == med  # same shape on decrypt


def test_store_ciphertext_at_rest(two_users, tmp_path):
    """No readable field may appear in the DB file or the sealed blob."""
    a, _ = two_users
    s = engine.Store(a.id, a.con, a.ukey)
    med = s.create(_med(notes="VeryPrivateAdherenceNote"))
    row = a.con.execute("SELECT * FROM meds_list WHERE id=?",
                        (med["id"],)).fetchone()
    blob = bytes(row["detail_enc"])
    for needle in (b"Zytoquixinamine", b"10 mg", b"dr-synthetic",
                   b"VeryPrivateAdherenceNote", b"111111"):
        assert needle not in blob, needle
    assert blob[:1] == b"\x01"  # core crypto format version byte
    # whole-file scan: nothing readable outside core tables' own data
    raw = (tmp_path / "t.db").read_bytes()
    for needle in (b"Zytoquixinamine", b"VeryPrivateAdherenceNote",
                   b"dr-synthetic"):
        assert needle not in raw, needle
    # wrong AAD (forged row move) must fail closed
    with pytest.raises(Exception):
        a.ukey.open_json(blob, f"meds_med:{med['id']}:attacker")


def test_store_ownership_isolation(two_users):
    """Another member's rows are misses (NotFound), never returned."""
    a, b = two_users
    sa = engine.Store(a.id, a.con, a.ukey)
    med = sa.create(_med())
    sa.checkin(med["id"], "2026-11-06")
    sb = engine.Store(b.id, b.con, b.ukey)
    with pytest.raises(engine.NotFound):
        sb.get(med["id"])
    with pytest.raises(engine.NotFound):
        sb.update(med["id"], {"dose": "99 mg"})
    with pytest.raises(engine.NotFound):
        sb.delete(med["id"])
    with pytest.raises(engine.NotFound):
        sb.checkin(med["id"], "2026-11-07")
    with pytest.raises(engine.NotFound):
        sb.undo_checkin(med["id"], "2026-11-06")
    assert sb.list("all") == []
    assert sb.adherence() == []


def test_stop_restart_transitions(two_users):
    a, _ = two_users
    s = engine.Store(a.id, a.con, a.ukey)
    med = s.create(_med())
    stopped, transition = s.update(med["id"], {"active": False})
    assert transition == "stop"
    assert stopped["active"] is False
    assert stopped["end_day"] == engine.today_utc()
    # explicit stop date rides along
    med2 = s.create(_med(name="Secobine", code="222222"))
    stopped2, t2 = s.update(med2["id"], {"active": False,
                                         "end_day": "2026-03-01"})
    assert t2 == "stop" and stopped2["end_day"] == "2026-03-01"
    # no-op flip is not a transition
    same, t3 = s.update(med2["id"], {"active": False})
    assert t3 is None
    # restart clears the end day
    back, t4 = s.update(med2["id"], {"active": True})
    assert t4 == "restart" and back["active"] is True
    assert back["end_day"] is None
    # views: med stopped -> history; med2 restarted -> active
    assert [m["id"] for m in s.list("active")] == [med2["id"]]
    assert [m["id"] for m in s.list("history")] == [med["id"]]


def test_stop_before_start_rejected(two_users):
    a, _ = two_users
    s = engine.Store(a.id, a.con, a.ukey)
    med = s.create(_med(start_day=engine.today_utc()))
    with pytest.raises(engine.BadParam):
        s.update(med["id"], {"active": False, "end_day": "2020-01-01"})


def test_checkin_day_bucket_idempotent(two_users):
    """ONE row per (user, med, day); the row IS the taken mark."""
    a, _ = two_users
    s = engine.Store(a.id, a.con, a.ukey)
    med = s.create(_med())
    s.checkin(med["id"], "2026-11-06")
    s.checkin(med["id"], "2026-11-06")  # idempotent
    rows = a.con.execute(
        "SELECT * FROM meds_adherence WHERE med_id=?", (med["id"],)
    ).fetchall()
    assert len(rows) == 1
    # Security review H5: the day is sealed. The old plain column holds the
    # row's own id (never a day); the store still reads the day back.
    assert rows[0]["day"] == rows[0]["id"]
    assert rows[0]["day_enc"] is not None and rows[0]["day_tag"] is not None
    assert b"2026-11-06" not in bytes(rows[0]["day_enc"])
    assert s.adherence("2026-11-01", "2026-11-30") == [
        {"med_id": med["id"], "day": "2026-11-06"}]
    s.undo_checkin(med["id"], "2026-11-06")
    n = a.con.execute(
        "SELECT COUNT(*) AS n FROM meds_adherence WHERE med_id=?",
        (med["id"],)).fetchone()["n"]
    assert n == 0


def test_adherence_schema_is_day_only(two_users):
    """Privacy posture: no meds_* column holds anything finer than a day."""
    a, _ = two_users
    s = engine.Store(a.id, a.con, a.ukey)
    med = s.create(_med())
    s.checkin(med["id"], "2026-11-06")
    cols = [r["name"] for r in
            a.con.execute("PRAGMA table_info(meds_adherence)").fetchall()]
    # day_enc / day_tag: the day sealed and its keyed tag (security review H5)
    assert cols == ["id", "user_id", "med_id", "day", "day_enc", "day_tag"]
    day_re = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
    # what is stored is still a calendar day and nothing finer; it is read
    # through the store now, and no plain column holds it
    marks = s.adherence("2026-11-01", "2026-11-30")
    assert marks and all(day_re.fullmatch(m["day"]) for m in marks)
    for r in a.con.execute("SELECT * FROM meds_adherence").fetchall():
        assert r["day"] == r["id"] and not day_re.fullmatch(r["day"])
    list_cols = [r["name"] for r in
                 a.con.execute("PRAGMA table_info(meds_list)").fetchall()]
    for c in list_cols:
        assert not re.search(r"at$|time", c), c
    got = s.get(med["id"])
    for c in ("start_day", "end_day", "created_day", "updated_day"):
        assert got[c] is None or day_re.fullmatch(got[c]), (c, got[c])
    for r in a.con.execute("SELECT * FROM meds_list").fetchall():
        assert r["start_day"] == "" and r["end_day"] is None  # sealed in days_enc
        for c in ("created_day", "updated_day"):
            assert day_re.fullmatch(r[c]), (c, r[c])


def test_adherence_range_and_counts(two_users):
    a, _ = two_users
    s = engine.Store(a.id, a.con, a.ukey)
    m1 = s.create(_med())
    later = (date.today() + timedelta(days=45)).isoformat()
    m2 = s.create(_med(name="Secobine", code="222222", end_day=later))
    s.checkin(m1["id"], "2026-11-05")
    s.checkin(m2["id"], "2026-11-05")
    s.checkin(m1["id"], "2026-11-07")
    days = s.adherence("2026-11-01", "2026-11-30")
    assert {(d["med_id"], d["day"]) for d in days} == {
        (m1["id"], "2026-11-05"), (m2["id"], "2026-11-05"),
        (m1["id"], "2026-11-07")}
    mine = s.adherence(med_id=m1["id"])
    assert all(d["med_id"] == m1["id"] for d in mine)
    with pytest.raises(engine.BadParam):
        s.adherence("2026-11-30", "2026-11-01")  # from > to
    c = s.counts()
    assert c["active"] == 2
    assert c["next_stop"] == later
    assert c["with_code"] == 2
    # a course that already ran out is history, not an active medication
    s.create(_med(name="Tertiamine", code="333333",
                  start_day="2025-03-01", end_day="2025-03-07"))
    c = s.counts()
    assert c["active"] == 2 and c["history"] == 1
    assert c["next_stop"] == later and c["with_code"] == 2


def test_is_current_boundaries():
    today = "2026-11-09"
    assert engine.is_current({"active": True, "end_day": None}, today)
    assert engine.is_current({"active": True, "end_day": today}, today), \
        "the last day of a course still counts"
    assert engine.is_current({"active": True, "end_day": "2026-12-01"}, today)
    assert not engine.is_current({"active": True, "end_day": "2026-11-08"},
                                 today)
    assert not engine.is_current({"active": False, "end_day": None}, today)
    assert not engine.is_current({"active": False, "end_day": "2026-12-01"},
                                 today)


# ------------------------------------------------------------ exports
def test_export_builders(two_users):
    a, _ = two_users
    s = engine.Store(a.id, a.con, a.ukey)
    m = s.create(_med())
    s.checkin(m["id"], "2026-11-06")
    meds = s.list("all")
    blob = engine.build_meds_json(meds)
    data = json.loads(blob)
    assert data[0]["name"] == "Zytoquixinamine"
    assert data[0]["prescriber_id"] == "dr-synthetic"
    csv_bytes = engine.build_adherence_csv(
        [{"med_id": "=SUM(A1)", "day": "2026-11-06"}])
    assert csv_bytes.startswith(b"med_id,day,taken")
    assert b"'=SUM(A1)" in csv_bytes  # formula-injection guard
    notes = engine.build_notes_txt(meds)
    assert b"VeryPrivateAdherenceNote" not in notes  # notes field is "take with food"
    assert b"take with food" in notes
