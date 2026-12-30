"""The check-in log a person downloads from the Medications card names each
medicine (and its dose): no internal id, formulas defused."""
from __future__ import annotations

import csv
from types import SimpleNamespace

from balm.core import crypto, db
from balm.lanes.meds import engine, routes

MED = {"name": "Zytoquixinamine", "code": "111111", "dose": "10 mg", "route": "oral",
       "schedule": "1 tab mornings", "start_day": "2026-01-05"}


def _patch(u, path, json):
    return u._c.patch(path, json=json, headers=u._headers())


def _mk(member, **over):
    r = member.post("/api/meds/meds", json={**MED, **over})
    assert r.status_code == 200, r.text
    return r.json()["data"]["med"]


def _tick(member, med, day):
    r = member.post(f"/api/meds/meds/{med['id']}/checkin", json={"day": day})
    assert r.status_code == 200, r.text


def _download(member):
    r = member.get("/api/meds/export?format=csv")
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/csv")
    assert "balm-med-adherence.csv" in r.headers["content-disposition"]
    return r.text


def test_the_download_names_each_medicine_and_its_dose(harness, member):
    a = _mk(member)
    b = _mk(member, name="Secobine", dose="")
    _tick(member, a, "2026-11-05")
    _tick(member, a, "2026-11-06")
    _tick(member, b, "2026-11-06")
    text = _download(member)
    assert text.splitlines() == [
        "medicine,dose,day,taken",
        "Secobine,,2026-11-06,1",           # newest day first, by name within a day
        "Zytoquixinamine,10 mg,2026-11-06,1",
        "Zytoquixinamine,10 mg,2026-11-05,1"]
    assert a["id"] not in text and b["id"] not in text, "no internal id in a file a person reads"


def test_the_download_says_the_name_and_dose_the_medicine_has_now(harness, member):
    med = _mk(member)
    _tick(member, med, "2026-11-06")
    r = _patch(member, f"/api/meds/meds/{med['id']}", {"name": "Renamedol", "dose": "20 mg"})
    assert r.status_code == 200, r.text
    assert _download(member).splitlines()[1:] == ["Renamedol,20 mg,2026-11-06,1"]


def test_a_name_or_dose_that_looks_like_a_formula_is_defused(harness, member):
    for name, dose in (("=HYPERLINK(1)", "+10 mg"), ("@cmd", "-5"), ("-minus", "=2*3")):
        med = _mk(member, name=name, dose=dose)
        _tick(member, med, "2026-11-06")
    rows = list(csv.DictReader(_download(member).splitlines()))
    assert sorted((r["medicine"], r["dose"]) for r in rows) == sorted([
        ("'=HYPERLINK(1)", "'+10 mg"), ("'@cmd", "'-5"), ("'-minus", "'=2*3")])
    for r in rows:
        assert r["medicine"][0] not in "=+-@" and r["dose"][0] not in "=+-@"


def test_another_persons_marks_and_names_never_appear(harness, member, other):
    mine = _mk(member)
    _tick(member, mine, "2026-11-06")
    theirs = _mk(other, name="Othersdrug")
    _tick(other, theirs, "2026-11-06")
    assert "Othersdrug" not in _download(member)
    assert _download(other).splitlines()[1:] == ["Othersdrug,10 mg,2026-11-06,1"]


def test_a_mark_whose_medicine_is_not_listed_is_still_a_row():
    out = engine.build_checkin_log_csv(
        [{"med_id": "gone", "day": "2026-11-06"}, {"med_id": "m1", "day": "2026-11-07"}],
        [{"id": "m1", "name": "Zytoquixinamine", "dose": None}]).decode().splitlines()
    assert out == ["medicine,dose,day,taken", "Zytoquixinamine,,2026-11-07,1",
                   f"{engine.NOT_LISTED},,2026-11-06,1"]


def test_the_account_export_keeps_its_own_file_as_it_was(harness, member):
    """Other cards and the full export read meds/adherence.csv beside
    medications.json: it keeps the medicine's id, which pairs the two."""
    med = _mk(member)
    _tick(member, med, "2026-11-06")
    uid = member.user["id"]
    rc = SimpleNamespace(user=SimpleNamespace(id=uid), db=db.get_db(),
                         ukey=crypto.keyring.for_user(uid))
    assert routes.account_export(rc)["adherence.csv"].decode().splitlines() == [
        "med_id,day,taken", f"{med['id']},2026-11-06,1"]
