"""Engine tests: validators, allow-state math, encrypted store, ledger
integrity rules, at-rest privacy scan, export builders. Pure engine via
the harness's real DB + UDK (CONTRACT §11)."""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from balm.core import crypto as crypto_mod, db as db_mod
from balm.lanes.careteam import engine


def store_for(harness, ac):
    uid = ac.user["id"]
    return engine.Store(uid, db_mod.get_db(),
                        crypto_mod.keyring.for_user(uid))


TODAY = "2026-11-07"


# ------------------------------------------------------------ validators
@pytest.mark.parametrize("bad", [
    {"name": "", "role": "physician"},                  # name required
    {"name": "x" * 201, "role": "physician"},           # name cap
    {"name": "Ada", "role": "wizard"},                  # role enum
    {"name": "Ada", "role": None},                      # role required
    {"name": "Ada", "role": "physician", "org": "o" * 201},
    {"name": "Ada", "role": "physician", "notes": "n" * 2001},
])
def test_person_validation_rejects(bad):
    with pytest.raises(engine.BadParam):
        engine.check_person(bad)


def test_person_validation_ok():
    p = engine.check_person({"name": " Dr. Ada Fake ", "role": " physician ",
                             "org": "Alpha Clinic", "notes": "likes email"})
    assert p == {"name": "Dr. Ada Fake", "role": "physician",
                 "org": "Alpha Clinic", "notes": "likes email"}


@pytest.mark.parametrize("scope", [
    {}, "all", {"kind": "everything"}, {"kind": "class"},
    {"kind": "class", "cls": "banking"}, {"kind": "cases"},
    {"kind": "cases", "case_ids": []}, {"kind": "cases", "case_ids": "c1"},
    {"kind": "cases", "case_ids": ["bad id!"]},
    {"kind": "cases", "case_ids": [f"c{i}" for i in range(51)]},
])
def test_scope_validation_rejects(scope):
    with pytest.raises(engine.BadParam):
        engine.check_scope(scope)


def test_scope_validation_ok_and_labels():
    assert engine.check_scope({"kind": "all"}) == {"kind": "all"}
    assert engine.check_scope(
        {"kind": "class", "cls": "imaging"}) == {"kind": "class",
                                                 "cls": "imaging"}
    got = engine.check_scope({"kind": "cases",
                              "case_ids": ["c-1", "c-1", "c_2", " c-3 "]})
    assert got["case_ids"] == ["c-1", "c_2", "c-3"]  # dedup + trim
    assert engine.scope_label(got) == "3 cases"
    assert engine.scope_label(engine.check_scope({"kind": "all"})) == \
        "everything"
    assert engine.scope_label(
        engine.check_scope({"kind": "class", "cls": "labs"})) == "all labs"
    assert engine.scope_label({"kind": "cases", "case_ids": ["x"]}) == \
        "1 case"


def test_period_rules():
    engine.check_period("2026-01-01", "2026-01-01")   # same day ok
    engine.check_period("2026-01-01", "2027-01-01")
    with pytest.raises(engine.BadParam):
        engine.check_period("2026-02-01", "2026-01-31")
    with pytest.raises(engine.BadParam):
        engine.check_expires("2026-13-01")   # not a real date
    with pytest.raises(engine.BadParam):
        engine.check_expires("2026-1-1")     # shape
    with pytest.raises(engine.BadParam):
        engine.check_allowed_on("1899-12-31")  # year floor


# -------------------------------------------------------- allow-state math
def _g(expires, revoked=False):
    return {"expires_on": expires, "revoked": revoked}


def test_allow_status_math():
    assert engine.allow_status(_g("2027-01-01"), TODAY) == "active"
    assert engine.allow_status(_g("2026-12-08"), TODAY) == "active"   # 31d
    assert engine.allow_status(_g("2026-12-07"), TODAY) == "expiring"  # 30d
    assert engine.allow_status(_g("2026-12-06"), TODAY) == "expiring"  # 29d
    assert engine.allow_status(_g("2026-11-07"), TODAY) == "expiring"  # 0d
    assert engine.allow_status(_g("2026-11-06"), TODAY) == "expired"
    assert engine.allow_status(_g("2027-01-01", revoked=True), TODAY) \
        == "revoked"
    assert engine.days_left("2026-11-17", TODAY) == 10


def test_allow_active_includes_expiring_not_expired():
    assert engine.allow_active(_g("2026-11-07"), TODAY)
    assert engine.allow_active(_g("2026-12-06"), TODAY)
    assert not engine.allow_active(_g("2026-11-06"), TODAY)
    assert not engine.allow_active(_g("2027-01-01", revoked=True), TODAY)


# ------------------------------------------------------------------ store
def test_person_crud_roundtrip(harness, member):
    st = store_for(harness, member)
    p = st.create_person({"name": "Dr. Ada Fake", "role": "physician",
                          "org": "Alpha Clinic", "notes": "phone via desk"})
    assert p["name"] == "Dr. Ada Fake" and p["n_allows"] == 0
    got = st.get_person(p["id"])
    assert got["org"] == "Alpha Clinic"
    upd = st.update_person(p["id"], {"org": "Beta Hospital"})
    assert upd["org"] == "Beta Hospital" and upd["name"] == "Dr. Ada Fake"
    assert [x["id"] for x in st.list_people()] == [p["id"]]
    q = st.list_people(q="beta hospital")
    assert len(q) == 1
    assert st.list_people(role="pharmacy") == []
    info = st.delete_person(p["id"])
    assert info == {"id": p["id"], "allow_ids": [], "pack_ids": [], "allows_deleted": 0,
                    "allows_ended": 0, "packs_deleted": 0, "packs_delivered": 0}
    with pytest.raises(engine.NotFound):
        st.get_person(p["id"])


def test_allow_lifecycle_and_ledger_rules(harness, member):
    st = store_for(harness, member)
    p = st.create_person({"name": "Dr. Ada Fake", "role": "physician",
                          "org": "Alpha Clinic"})
    g = st.create_allow(p["id"], {
        "scope": {"kind": "class", "cls": "imaging"},
        "expires_on": "2026-12-01", "note": "knee films"},
        today=TODAY)
    assert g["status"] == "expiring" and g["allowed_on"] == TODAY
    assert g["scope"] == {"kind": "class", "cls": "imaging"}

    # revoke is once-only
    r = st.revoke_allow(g["id"])
    assert r["revoked"] and r["revoked_at"]
    with pytest.raises(engine.Conflict):
        st.revoke_allow(g["id"])

    # extend: forward-only, never on a revoked allow
    with pytest.raises(engine.Conflict):
        st.extend_allow(g["id"], "2027-01-01", today=TODAY)
    g2 = st.create_allow(p["id"], {"scope": {"kind": "all"},
                                   "expires_on": "2026-12-01"}, today=TODAY)
    with pytest.raises(engine.BadParam):
        st.extend_allow(g2["id"], "2026-11-01", today=TODAY)  # shorten
    ext = st.extend_allow(g2["id"], "2027-03-01", today=TODAY)
    assert ext["expires_on"] == "2027-03-01" and not ext["revoked"]

    # packs only for active allows
    with pytest.raises(engine.BadParam):   # revoked allow
        st.prepare_pack(g["id"], "", today=TODAY)
    old = st.create_allow(p["id"], {"scope": {"kind": "all"},
                                    "allowed_on": "2026-09-01",
                                    "expires_on": "2026-10-01"}, today=TODAY)
    with pytest.raises(engine.BadParam):   # already expired
        st.prepare_pack(old["id"], "", today=TODAY)


def test_pack_delivery_rules(harness, member):
    st = store_for(harness, member)
    p = st.create_person({"name": "Ruth Pharm", "role": "pharmacy"})
    g = st.create_allow(p["id"], {"scope": {"kind": "class", "cls": "labs"},
                                  "expires_on": "2027-06-01"}, today=TODAY)
    pack = st.prepare_pack(g["id"], "for the med review", today=TODAY)
    assert pack["status"] == engine.PACK_PENDING
    assert pack["person_name"] == "Ruth Pharm"
    assert pack["scope"]["cls"] == "labs"
    assert pack["prepare_note"] == "for the med review"
    assert pack["job_id"] is None and pack["delivered_at"] is None

    with pytest.raises(engine.BadParam):   # note required
        st.deliver_pack(pack["id"], "   ")
    d = st.deliver_pack(pack["id"], "handed over at visit",
                        method="in person")
    assert d["delivered_at"] and d["delivery_note"] == "handed over at visit"
    assert d["delivered_by_method"] == "in person"
    with pytest.raises(engine.Conflict):   # one delivery record per pack
        st.deliver_pack(pack["id"], "again")

    # deleting the person takes their permissions and packs with them, in
    # one go (a pack row holds the person's name): deleting is never refused
    info = st.delete_person(p["id"])
    assert info["id"] == p["id"] and pack["id"] in info["pack_ids"]
    assert info["packs_deleted"] == len(info["pack_ids"]) >= 1 and info["packs_delivered"] == 1
    assert info["allows_deleted"] == len(info["allow_ids"]) >= 1
    assert st.list_allows(today=TODAY) == [] and st.list_packs() == []
    with pytest.raises(engine.NotFound):
        st.delete_person(p["id"])


def test_ownership_is_a_miss_not_a_leak(harness, member, other):
    st1, st2 = store_for(harness, member), store_for(harness, other)
    p = st1.create_person({"name": "Dr. Ada Fake", "role": "physician"})
    g = st1.create_allow(p["id"], {"scope": {"kind": "all"},
                                   "expires_on": "2027-01-01"}, today=TODAY)
    pack = st1.prepare_pack(g["id"], "", today=TODAY)
    for fn, arg in [(st2.get_person, p["id"]),
                    (st2.get_allow, g["id"]),
                    (st2.get_pack, pack["id"])]:
        with pytest.raises(engine.NotFound):
            fn(arg)
    assert st2.list_people() == [] and st2.list_allows() == []
    assert st2.list_allows(person_id=p["id"]) == []

    # a second user's key cannot open the first user's blob (AAD + UDK)
    row = st1.con.execute(
        "SELECT detail_enc FROM careteam_people WHERE id=?",
        (p["id"],)).fetchone()
    with pytest.raises(Exception):
        st2.ukey.open_json(row["detail_enc"], st2._aad_person(p["id"]))
    # even the owner's key fails under a forged AAD
    with pytest.raises(Exception):
        st1.ukey.open_json(row["detail_enc"],
                           f"careteam_person:{p['id']}:someone-else")


def test_summary_counts(harness, member):
    st = store_for(harness, member)
    p = st.create_person({"name": "Dr. Ada Fake", "role": "physician"})
    q = st.create_person({"name": "Ruth Pharm", "role": "pharmacy"})
    st.create_allow(p["id"], {"scope": {"kind": "all"},
                              "expires_on": "2027-06-01"}, today=TODAY)
    st.create_allow(q["id"], {"scope": {"kind": "class", "cls": "imaging"},
                              "expires_on": "2026-11-20"}, today=TODAY)
    st.create_allow(q["id"], {"scope": {"kind": "cases",
                                        "case_ids": ["case-1"]},
                              "allowed_on": "2026-09-01",
                              "expires_on": "2026-10-01"},
                    today=TODAY)  # expired
    g4 = st.create_allow(q["id"], {"scope": {"kind": "class", "cls": "labs"},
                                   "expires_on": "2027-01-01"}, today=TODAY)
    st.revoke_allow(g4["id"])
    pack = st.prepare_pack(
        st.list_allows(person_id=p["id"], today=TODAY)[0]["id"], "",
        today=TODAY)
    s = st.summary(TODAY)
    assert s["people"] == 2
    assert s["allows"] == 4
    assert s["allows_active"] == 2        # 2027-06-01 + 2026-11-20
    assert s["allows_expiring"] == 1      # 2026-11-20
    assert s["allows_expired"] == 1
    assert s["allows_revoked"] == 1
    assert s["packs_pending"] == 1
    assert s["packs_delivered"] == 0
    st.deliver_pack(pack["id"], "done", method="email")
    assert st.summary(TODAY)["packs_delivered"] == 1


# ------------------------------------------------------ at-rest privacy
def test_plaintext_never_touches_disk(harness, member, tmp_path):
    import sqlite3

    st = store_for(harness, member)
    p = st.create_person({"name": "Dr. Ada Fake", "role": "physician",
                          "org": "Alpha Clinic",
                          "notes": "prefers fax machine ALPHA-NOTES-9"})
    g = st.create_allow(p["id"], {
        "scope": {"kind": "cases", "case_ids": ["case-xyz-42"]},
        "expires_on": "2027-01-01", "note": "ALLOW-NOTE-7"},
        today=TODAY)
    pack = st.prepare_pack(g["id"], "", today=TODAY)
    st.deliver_pack(pack["id"], "DELIVERY-NOTE-8", method="courier")
    # Never close_all() mid-harness: job worker threads hold connections.
    # Snapshot every committed page via the live connection's backup API,
    # then also read the raw files (db + wal) as-is.
    snap = tmp_path / "snapshot.db"
    dst = sqlite3.connect(str(snap))
    db_mod.get_db().backup(dst)
    dst.close()
    blobs = snap.read_bytes()
    for f in Path(harness.settings.data_dir).rglob("balm.db*"):
        blobs += f.read_bytes()
    markers = ["Dr. Ada Fake", "Alpha Clinic", "ALPHA-NOTES-9",
               "ALLOW-NOTE-7", "DELIVERY-NOTE-8", "case-xyz-42"]
    for m in markers:
        assert m.encode() not in blobs, f"plaintext marker {m!r} on disk"


# --------------------------------------------------------- export builders
def test_export_builders_deterministic(harness, member):
    st = store_for(harness, member)
    p = st.create_person({"name": "Dr. Ada Fake", "role": "physician",
                          "org": "Alpha Clinic"})
    g = st.create_allow(p["id"], {"scope": {"kind": "class",
                                            "cls": "imaging"},
                                  "expires_on": "2027-01-01"}, today=TODAY)
    pack = st.prepare_pack(g["id"], "why", today=TODAY)
    people = st.list_people()
    allows = st.list_allows(today=TODAY)
    packs = st.list_packs()
    pj = json.loads(engine.build_people_json(people))
    gj = json.loads(engine.build_allows_json(allows))
    kj = json.loads(engine.build_packs_json(packs))
    assert pj[0]["name"] == "Dr. Ada Fake"
    assert gj[0]["scope_label"] == "all imaging"
    assert kj[0]["prepare_note"] == "why"
    # byte-stable across rebuilds (sorted keys)
    assert engine.build_allows_json(
        st.list_allows(today=TODAY)) == engine.build_allows_json(allows)


def test_timeline_titles_capped():
    person = {"name": "X" * 300, "role": "other"}
    t = engine.timeline_title_person(person)
    assert len(t) <= engine.TITLE_MAX and t.startswith("Care team:")
    g = {"scope": {"kind": "all"}, "expires_on": "2027-01-01"}
    assert engine.timeline_title_allow(g, "Ada") == \
        "Sharing allowed: Ada — everything until 2027-01-01"
    labs = {"scope": {"kind": "class", "cls": "labs"},
            "expires_on": "2027-01-01"}
    assert engine.timeline_title_allow(labs, "Ada") == \
        "Sharing allowed: Ada — all lab results until 2027-01-01"
    assert engine.timeline_title_revoke("Ada") == "Sharing withdrawn: Ada"
    assert engine.timeline_title_delivery({"person_name": "Ada"}) == \
        "Records handed over: Ada"
    # the role shows in words, never as the stored id
    assert engine.timeline_title_person(
        {"name": "Ada", "role": "physician"}) == "Care team: Ada (doctor)"


def test_scope_words_use_card_names():
    assert engine.scope_words({"kind": "all"}) == "everything"
    assert engine.scope_words({"kind": "class", "cls": "meds"}) == \
        "all medications"
    assert engine.scope_words({"kind": "class", "cls": "genomics"}) == \
        "all DNA/RNA results"
    assert engine.scope_words({"kind": "cases", "case_ids": ["a", "b"]}) == \
        "2 cases"
    # every shareable class has words (no raw id falls through)
    for cls in engine.SCOPE_CLASSES:
        assert engine.scope_words({"kind": "class", "cls": cls}) != \
            f"all {cls}" or cls in ("imaging", "records", "library", "trials")
