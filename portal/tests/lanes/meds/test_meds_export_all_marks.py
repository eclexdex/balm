"""An export of the account carries every "taken" mark the person stored.

The export used to call the store's windowed read with no window, which
answers the last 30 days: an account export, and the card's own CSV
download, silently left out everything older.
"""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from balm.core import crypto, db
from balm.lanes.meds import engine, routes

MED = {"name": "Zytoquixinamine", "dose": "10 mg", "route": "oral",
       "schedule": "1 tab mornings", "start_day": "2015-01-05"}


def _days():
    today = date.today()
    return {"today": today.isoformat(),
            "last_week": (today - timedelta(days=6)).isoformat(),
            "two_months": (today - timedelta(days=61)).isoformat(),
            "two_years": (today - timedelta(days=730)).isoformat(),
            "ten_years": (today - timedelta(days=3660)).isoformat()}


@pytest.fixture()
def marked(harness, member):
    med = member.post("/api/meds/meds", json=MED).json()["data"]["med"]
    days = _days()
    for day in days.values():
        r = member.post(f"/api/meds/meds/{med['id']}/checkin", json={"day": day})
        assert r.status_code == 200, r.text
    return member, med, days


def test_the_account_export_carries_marks_of_any_age(harness, marked):
    member, med, days = marked
    from types import SimpleNamespace
    uid = member.user["id"]
    rc = SimpleNamespace(user=SimpleNamespace(id=uid), db=db.get_db(),
                         ukey=crypto.keyring.for_user(uid))
    files = routes.account_export(rc)
    lines = files["adherence.csv"].decode().splitlines()
    assert lines[0] == "med_id,day,taken"
    assert [line.split(",")[1] for line in lines[1:]] == sorted(days.values(), reverse=True), \
        "every mark, newest first; none dropped for being older than 30 days"
    assert all(line.split(",")[0] == med["id"] and line.endswith(",1") for line in lines[1:])


def test_the_cards_own_csv_download_is_the_whole_log_too(harness, marked):
    member, med, days = marked
    r = member.get("/api/meds/export?format=csv")
    assert r.status_code == 200, r.text
    import csv
    rows = list(csv.DictReader(r.text.splitlines()))
    assert [row["day"] for row in rows] == sorted(days.values(), reverse=True)
    assert {row["medicine"] for row in rows} == {med["name"]}


def test_the_page_still_gets_its_thirty_day_window(harness, marked):
    """What the page asks for is unchanged: with no range, the last 30 days."""
    member, med, days = marked
    shown = member.get("/api/meds/adherence").json()["data"]
    listed = {d["day"] for d in shown["days"]} if isinstance(shown, dict) else {d["day"] for d in shown}
    assert listed == {days["today"], days["last_week"]}
    store = engine.Store(member.user["id"], db.get_db(), crypto.keyring.for_user(member.user["id"]))
    assert len(store.all_marks()) == 5 and len(store.adherence()) == 2
