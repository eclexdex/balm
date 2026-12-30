"""Engine unit tests: validators, catalog ingest/search, sealed stores,
gist derivation, matching, export builders, on-disk privacy."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from balm.core import db as db_mod
from balm.core.crypto import keyring
from balm.lanes.trials import LANE, engine
from balm.testing import make_harness

from .conftest import sample_rows


@pytest.fixture()
def h():
    h = make_harness(lanes=[LANE])
    yield h
    h.close()


@pytest.fixture()
def con(h):
    return db_mod.get_db()


def ukey_of(h, email):
    from balm.core import auth as auth_mod
    u = auth_mod.user_by_email(email) or auth_mod._create_user(
        email, "member", "T", "correct-horse-battery-9")
    return u["id"], keyring.for_user(u["id"])


ROW = {
    "nct_id": "NCT00000001",
    "title": "Synthetic Aromatase Study",
    "status": "RECRUITING",
    "phase": "PHASE3",
    "study_type": "INTERVENTIONAL",
    "purpose": "TREATMENT",
    "start_date": "2026-01-15",
    "completion_date": "2029-06",
    "sponsor": "Fabricated Pharma",
    "conditions": "Breast Cancer; ER Positive Breast Cancer",
    "keywords": "Synthetic; Study",
    "mesh": "Breast Neoplasms",
    "interventions": "Drug: Aromatase-Inhibitor-A; Drug: Placebo",
    "primary_outcome": "",
    "enrollment": 1200,
    "n_va_sites": 2,
    "va_cities": "Fairfax; Norfolk",
}


# ------------------------------------------------------------ validators
def test_check_nct(h):
    assert engine.check_nct(" nct00000001 ") == "NCT00000001"
    for bad in ("NCT1234", "nct123456789", "NCT1234567", "", "XYZ00000001",
                None, 123):
        with pytest.raises(engine.BadParam):
            engine.check_nct(bad)


def test_check_text_enum_and_date(h):
    assert engine.check_text("PHASE2", 32, "phase", enum=True) == "PHASE2"
    with pytest.raises(engine.BadParam):
        engine.check_text("phase 2!", 32, "phase", enum=True)
    assert engine.check_text("2032-01", 16, "completion_date",
                             datelike=True) == "2032-01"
    assert engine.check_text("2032", 16, "start_date", datelike=True) == "2032"
    with pytest.raises(engine.BadParam):
        engine.check_text("2032-1", 16, "start_date", datelike=True)
    with pytest.raises(engine.BadParam):
        engine.check_text("Jan 2032", 16, "start_date", datelike=True)
    assert engine.check_text(None, 32, "status") == ""


def test_check_int_and_note_case(h):
    assert engine.check_int("", 100, "x") is None
    assert engine.check_int("42", 100, "x") == 42
    with pytest.raises(engine.BadParam):
        engine.check_int(-1, 100, "x")
    with pytest.raises(engine.BadParam):
        engine.check_int(True, 100, "x")
    assert engine.check_note("  hi  ") == "hi"
    with pytest.raises(engine.BadParam):
        engine.check_note("x" * (engine.NOTE_MAX + 1))
    assert engine.check_case_id("case-2026.07:pancreas/a") == \
        "case-2026.07:pancreas/a"
    with pytest.raises(engine.BadParam):
        engine.check_case_id("../etc/passwd")
    with pytest.raises(engine.BadParam):
        engine.check_case_id("")


def test_normalize_row(h):
    norm = engine.normalize_row({**ROW, "unknown_future_field": "zzz",
                                 "phase": None})
    assert norm["phase"] == ""           # missing -> empty, never invented
    assert norm["enrollment"] == 1200
    assert "unknown_future_field" not in norm
    assert set(norm) == set(engine.CATALOG_FIELDS)
    norm2 = engine.normalize_row({"nct_id": "NCT00000002"})
    assert norm2["title"] == "" and norm2["enrollment"] is None
    # nct_id shape is the catalog's job (check_nct at ingest time), but a
    # bad field TYPE anywhere else is rejected here
    with pytest.raises(engine.BadParam):
        engine.normalize_row({"nct_id": "NCT00000003", "title": 5})
    with pytest.raises(engine.BadParam):
        engine.normalize_row({"nct_id": "NCT00000003", "json": object()})
    j = engine.normalize_row({**ROW, "json": {"extra": True}})
    assert json.loads(j["json"]) == {"extra": True}


# --------------------------------------------------------- catalog ingest
def test_ingest_upsert_and_meta(h, con):
    cat = engine.Catalog(con)
    res = cat.ingest([ROW], source="unit")
    assert (res["inserted"], res["updated"], res["total"]) == (1, 0, 1)
    res2 = cat.ingest([{**ROW, "title": "Renamed"}], source="unit-v2")
    assert (res2["inserted"], res2["updated"], res2["total"]) == (0, 1, 1)
    assert cat.get("NCT00000001")["title"] == "Renamed"
    m = cat.meta()
    assert m["count"] == 1 and m["source"] == "unit-v2" and m["loaded"]
    assert cat.stale() is False


def test_ingest_all_or_nothing(h, con):
    cat = engine.Catalog(con)
    with pytest.raises(engine.BadParam):
        cat.ingest([ROW, {"nct_id": "GARBAGE"}], source="x")
    assert cat.count() == 0  # nothing partial
    with pytest.raises(engine.BadParam):
        cat.ingest([ROW, ROW], source="x")  # dup within batch
    with pytest.raises(engine.BadParam):
        cat.ingest("nope", source="x")
    assert cat.meta()["loaded"] is False


def test_stale_clock(h, con):
    cat = engine.Catalog(con)
    cat.ingest([ROW], source="unit")
    real_date = engine.date

    class FakeDate(real_date):
        @classmethod
        def today(cls):
            t = real_date.today()
            return cls(t.year + 1, t.month, t.day)

    engine.date = FakeDate
    try:
        assert cat.stale() is True
    finally:
        engine.date = real_date


# ------------------------------------------------------------ search
def _load_sample(h, con) -> engine.Catalog:
    cat = engine.Catalog(con)
    cat.ingest(sample_rows(), source="sample")
    return cat


def test_search_full_sample(h, con):
    cat = _load_sample(h, con)
    res = cat.search(limit=100)
    assert res["total"] == 60 and len(res["trials"]) == 60
    # recruiting rows float to the front, then latest start_date first
    first = res["trials"][0]
    assert first["status"] == "RECRUITING"
    recruiting = [t for t in res["trials"] if t["status"] == "RECRUITING"]
    dates = [t["start_date"] for t in recruiting]
    assert dates == sorted(dates, reverse=True)


def test_search_filters(h, con):
    cat = _load_sample(h, con)
    assert cat.search(phase="PHASE3")["total"] == 23
    assert cat.search(status="NOT_YET_RECRUITING")["total"] == 1
    breast = cat.search(condition="breast")
    assert breast["total"] > 0
    assert all("BREAST" in t["conditions"].upper()
               for t in breast["trials"])
    drug = cat.search(intervention="pembrolizumab")
    assert drug["total"] >= 1
    assert all("pembrolizumab" in t["interventions"].lower()
               for t in drug["trials"])
    q = cat.search(q="glioblastoma")
    assert q["total"] >= 1
    both = cat.search(phase="PHASE1", status="RECRUITING")
    assert both["total"] == len([t for t in cat.search(limit=100)["trials"]
                                 if t["phase"] == "PHASE1"
                                 and t["status"] == "RECRUITING"])
    # honest empty: nothing invented, nothing fuzzy-substituted
    empty = cat.search(q="zzz-no-such-trial-zzz")
    assert empty["total"] == 0 and empty["trials"] == []
    # pagination
    p1 = cat.search(limit=10, offset=0)
    p2 = cat.search(limit=10, offset=10)
    assert len(p1["trials"]) == 10 and len(p2["trials"]) == 10
    assert p1["trials"][0]["nct_id"] != p2["trials"][0]["nct_id"]
    assert p1["total"] == 60


def test_search_like_escaping_and_validation(h, con):
    cat = _load_sample(h, con)
    assert cat.search(q="%")["total"] == 0   # literal percent, not wildcard
    # literal underscore: matches exactly the source rows that contain one
    expect_us = sum(
        1 for r in sample_rows()
        if "_" in " ".join(str(r.get(f) or "") for f in
                           ("title", "conditions", "keywords", "mesh",
                            "interventions", "sponsor", "nct_id")))
    assert expect_us > 0
    assert cat.search(q="_")["total"] == expect_us
    with pytest.raises(engine.BadParam):
        cat.search(limit=0)
    with pytest.raises(engine.BadParam):
        cat.search(limit=101)
    with pytest.raises(engine.BadParam):
        cat.search(offset=-1)
    with pytest.raises(engine.BadParam):
        cat.search(phase="phase 1")  # enum charset


def test_facets_from_data_only(h, con):
    cat = _load_sample(h, con)
    f = cat.facets()
    phases = {p["value"] for p in f["phase"]}
    assert phases == {"PHASE1", "PHASE2", "PHASE3", "NA"}  # exactly present
    statuses = {s["value"] for s in f["status"]}
    assert statuses == {"RECRUITING", "ACTIVE_NOT_RECRUITING",
                        "NOT_YET_RECRUITING"}
    assert f["conditions"][0]["count"] >= f["conditions"][-1]["count"]
    for c in f["conditions"]:
        assert c["value"] == c["value"].strip().lower()


def test_catalog_get_verbatim(h, con):
    cat = _load_sample(h, con)
    src = next(r for r in sample_rows() if r["nct_id"] == "NCT07749586")
    t = cat.get("NCT07749586")
    for f in engine.TEXT_FIELDS:
        assert t[f] == (src.get(f) or "").strip(), f
    assert t["enrollment"] == src["enrollment"]
    assert t["n_va_sites"] == src["n_va_sites"]
    assert cat.get("NCT99999999") is None


# ------------------------------------------------------- saved + cases
def test_saved_roundtrip_and_dup(h, con):
    uid, ukey = ukey_of(h, "member@example.test")
    s = engine.SavedStore(uid, con, ukey)
    item = s.save("NCT00000001", "ask about this Tuesday")
    assert item["nct_id"] == "NCT00000001"
    assert item["note"] == "ask about this Tuesday"
    with pytest.raises(engine.Duplicate):
        s.save("NCT00000001", "again")
    item2 = s.update_note(item["id"], "updated note")
    assert item2["note"] == "updated note"
    assert [i["nct_id"] for i in s.list()] == ["NCT00000001"]
    s.delete(item["id"])
    with pytest.raises(engine.NotFound):
        s.get(item["id"])


def test_saved_ownership_is_404_not_403(h, con):
    uid_a, key_a = ukey_of(h, "member@example.test")
    uid_b, key_b = ukey_of(h, "other@example.test")
    a = engine.SavedStore(uid_a, con, key_a)
    b = engine.SavedStore(uid_b, con, key_b)
    item = a.save("NCT00000001", "private note")
    with pytest.raises(engine.NotFound):
        b.get(item["id"])
    with pytest.raises(engine.NotFound):
        b.update_note(item["id"], "steal")
    with pytest.raises(engine.NotFound):
        b.delete(item["id"])
    assert b.list() == []


def test_case_links_and_cascade(h, con):
    uid, ukey = ukey_of(h, "member@example.test")
    s = engine.SavedStore(uid, con, ukey)
    c = engine.CaseStore(uid, con, ukey)
    item = s.save("NCT00000001", "")
    link = c.link(s, item["id"], "case-2026.01", "Second opinion")
    assert link["case_id"] == "case-2026.01"
    with pytest.raises(engine.Duplicate):
        c.link(s, item["id"], "case-2026.01", "again")
    assert len(c.list_all()) == 1
    uid_b, key_b = ukey_of(h, "other@example.test")
    sb = engine.SavedStore(uid_b, con, key_b)
    cb = engine.CaseStore(uid_b, con, key_b)
    with pytest.raises(engine.NotFound):
        cb.link(sb, item["id"], "case-x", "")  # other member's saved row
    c.delete(link["id"])
    assert c.list_all() == []
    link2 = c.link(s, item["id"], "case-2026.02", "")
    s.delete(item["id"])  # cascades the link away
    assert c.list_all() == []


# ------------------------------------------------------------- gist
def test_gist_derived_only_from_fields(h):
    lines = engine.trial_gist(engine.normalize_row(ROW))
    assert any("Breast Cancer" in l for l in lines)
    assert any("Drug: Aromatase-Inhibitor-A" in l for l in lines)
    assert any("Phase3" in l for l in lines)
    assert any("1,200" in l for l in lines)
    assert engine.NO_ELIGIBILITY_LINE in lines
    empty = engine.trial_gist({"nct_id": "NCT00000009"})
    assert empty == [engine.NO_ELIGIBILITY_LINE]


def test_status_tone(h):
    assert engine.status_tone("RECRUITING") == "pass"
    assert engine.status_tone("ACTIVE_NOT_RECRUITING") == "run"
    assert engine.status_tone("TERMINATED") == "fail"
    assert engine.status_tone("WHATEVER_ELSE") == "hold"
    assert engine.status_tone("") == "hold"


def test_matching_recruiting(h, con):
    cat = _load_sample(h, con)
    uid, ukey = ukey_of(h, "member@example.test")
    s = engine.SavedStore(uid, con, ukey)
    # empty list -> honest zero, no error
    m0 = engine.matching_recruiting(cat, [])
    assert m0["count"] == 0 and m0["latest"] is None
    # save the glioblastoma trial -> matching recruiting must share that term
    gb = next(r for r in sample_rows()
              if "Glioblastoma" in r["conditions"] and
              r["status"] == "RECRUITING")
    s.save(gb["nct_id"], "")
    m = engine.matching_recruiting(cat, s.list())
    assert m["count"] >= 1
    assert "glioblastoma" in m["terms"]
    assert m["latest"]["status"] == "RECRUITING"
    terms = engine.split_terms(gb["conditions"])
    assert any(t in m["latest"]["conditions"].lower() for t in terms)


# ------------------------------------------------------------ exports
def test_export_builders_formula_guard(h, con):
    uid, ukey = ukey_of(h, "member@example.test")
    s = engine.SavedStore(uid, con, ukey)
    c = engine.CaseStore(uid, con, ukey)
    item = s.save("NCT00000001", "=HYPERLINK(\"evil\")")
    link = c.link(s, item["id"], "case-2026.01", "=SUM(A1)")
    cat = engine.Catalog(con)
    cat.ingest([ROW], source="unit")
    by_nct = {item["nct_id"]: cat.get(item["nct_id"])}
    csv_out = engine.build_saved_csv(s.list(), c.list_all(), by_nct).decode()
    assert "'=HYPERLINK" in csv_out          # note formula-guarded
    assert "case-2026.01" in csv_out
    js = json.loads(engine.build_saved_json(s.list(), c.list_all(),
                                            by_nct, cat.meta()))
    assert js["informational"] == engine.INFO_LINE
    assert js["saved"][0]["note"] == "=HYPERLINK(\"evil\")"
    cases_csv = engine.build_cases_csv(c.list_all(), s.list()).decode()
    assert "'=SUM(A1)" in cases_csv
    txt = engine.build_saved_txt(s.list(), by_nct, cat.meta()).decode()
    assert engine.INFO_LINE in txt
    assert "My note: =HYPERLINK" in txt


# ---------------------------------------------------- on-disk privacy
def test_personal_data_sealed_on_disk(h, con):
    """QL-2 class guard: note text, case label AND the saved nct_id must
    not appear as plaintext in the db file (or its WAL). The saved nct
    (NCT00000077) is deliberately NOT in the catalog so its only possible
    plaintext home would be the sealed saved row."""
    cat = engine.Catalog(con)
    cat.ingest([ROW], source="unit")
    uid, ukey = ukey_of(h, "member@example.test")
    s = engine.SavedStore(uid, con, ukey)
    c = engine.CaseStore(uid, con, ukey)
    item = s.save("NCT00000077", "SECRET-NOTE-marker-4815162342")
    c.link(s, item["id"], "case-secref-99", "SECRET-LABEL-marker")
    con.commit()
    blobs = b""
    for p in sorted(Path(h.settings.data_dir).rglob("balm.db*")):
        blobs += p.read_bytes()
    # public catalog row IS plaintext (public reference data)...
    assert b"Synthetic Aromatase Study" in blobs
    assert b"NCT00000001" in blobs
    # ...but nothing personal is
    assert b"SECRET-NOTE-marker-4815162342" not in blobs
    assert b"SECRET-LABEL-marker" not in blobs
    assert b"case-secref-99" not in blobs
    assert b"NCT00000077" not in blobs, "saved nct_id must be sealed"
