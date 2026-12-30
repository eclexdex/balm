"""S12 (2026-11-22): a start day is stored only when the person gave one.

A medicine added without a start day (every medicine named while joining BALM)
used to be stored as started on the day it was added, with a "Started ..."
timeline entry on that day and "(since <that day>)" on the sheet a doctor
reads. These tests hold the card, and every other card that reads the start
day, to "not known": None in what is stored and answered, "Added" on the
timeline, and no date standing in for it anywhere. Synthetic names only.
"""
from __future__ import annotations

import json
from datetime import date
from types import SimpleNamespace

import pytest

from balm.core import crypto, db as db_mod
from balm.core import timeline as timeline_mod
from balm.core import web
from balm.lanes.meds import LANE, engine, routes as meds_routes
from balm.testing import make_harness

NAME = "Metformin"
DATED = {"name": "Zytoquixinamine", "dose": "10 mg", "start_day": "2019-03-04"}

# What the two onboarding screens post (static/shell/onboard_consult.js
# draftBody, onboard_steps.js first-record card), and the Medications page
# with its start date left empty (model.js savePayload sends null).
NO_START_BODIES = [
    {"name": NAME},
    {"name": NAME, "dose": "500 mg"},
    {"name": NAME, "start_day": None},
    {"name": NAME, "start_day": ""},
    {"name": NAME, "code": "", "dose": "500 mg", "route": "oral", "schedule": "with the evening meal",
     "prescriber_id": "", "notes": "", "start_day": None},
]


def _patch(u, path, body):
    return u._c.patch(path, json=body, headers=u._headers())


def _add(u, body, **headers):
    r = u.post("/api/meds/meds", json=body, headers=headers or None)
    assert r.status_code == 200, r.text
    return r.json()["data"]["med"]


def _said(uid, med_id):
    """[(kind, title, day)] of one medicine's timeline entries."""
    mine = [e for e in timeline_mod.list(uid, cards=["meds"]) if e["ref_id"] == med_id]
    return sorted((e["kind"], e["title"], e["occurred_at"][:10]) for e in mine)


class _RC:
    """The little of a RequestContext that a lane's export and source readers use."""

    def __init__(self, harness, ac):
        self.user = SimpleNamespace(id=ac.user["id"])
        self.db = db_mod.get_db()
        self.ukey = crypto.keyring.for_user(ac.user["id"])
        self.settings = harness.settings


# ------------------------------------------------------------ the card itself
@pytest.mark.parametrize("body", NO_START_BODIES)
def test_a_medicine_added_without_a_start_day_has_none(harness, member, body):
    uid = member.user["id"]
    before = web.local_today("UTC")
    med = _add(member, body)
    after = web.local_today("UTC")
    assert med["start_day"] is None and med["end_day"] is None and med["active"] is True
    # the list and the detail say the same
    listed = member.get("/api/meds/meds").json()["data"]["meds"]
    assert [m["start_day"] for m in listed] == [None]
    assert member.get(f"/api/meds/meds/{med['id']}").json()["data"]["med"]["start_day"] is None
    # and so does what is sealed at rest
    row = db_mod.get_db().execute("SELECT * FROM meds_list WHERE id=?", (med["id"],)).fetchone()
    assert row["start_day"] == "" and row["end_day"] is None
    assert engine.Store(uid, db_mod.get_db(), crypto.keyring.for_user(uid))._days(row) == {
        "start_day": None, "end_day": None}
    # the timeline: "Added" on the day it was added, never "Started"
    tail = f" {body['dose']}" if body.get("dose") else ""
    said = _said(uid, med["id"])
    assert len(said) == 1
    kind, title, day = said[0]
    assert (kind, title) == ("added", f"Added {NAME}{tail}") and day in (before, after)
    assert not any(t.startswith("Started") for _k, t, _d in _said(uid, med["id"]))


def test_no_field_of_a_medicine_added_by_name_carries_the_day_it_was_added(harness, member):
    """Structural: the day a row was made may stand in the two bookkeeping
    fields and nowhere else, in the answer and in every export file."""
    med = _add(member, {"name": NAME, "dose": "500 mg", "notes": "with food"})
    added = med["created_day"]
    assert sorted(k for k, v in med.items() if v == added) == ["created_day", "updated_day"]
    files = LANE.export(_RC(harness, member))
    exported = json.loads(files["medications.json"])[0]
    assert exported["start_day"] is None
    assert sorted(k for k, v in exported.items() if v == added) == ["created_day", "updated_day"]
    notes = files["notes.txt"].decode()
    assert f"== {NAME} (start date not recorded) med {med['id']}" in notes
    assert added not in notes and "None" not in notes
    r = member.get("/api/meds/export?format=json")
    assert json.loads(r.content)[0]["start_day"] is None


def test_the_added_entry_is_on_the_persons_own_day(harness, member):
    """One of these two zones is always on another calendar day than UTC."""
    uid = member.user["id"]
    for zone in ("Pacific/Kiritimati", "Pacific/Pago_Pago"):
        before = web.local_today(zone)
        med = _add(member, {"name": f"{NAME} {zone[-4:]}"}, **{"X-BALM-TZ": zone})
        after = web.local_today(zone)
        (_kind, _title, day), = _said(uid, med["id"])
        assert day in (before, after), (zone, day)


def test_a_start_day_given_later_makes_started_and_one_taken_back_makes_added(harness, member):
    uid = member.user["id"]
    med = _add(member, {"name": NAME, "dose": "500 mg"})
    url = f"/api/meds/meds/{med['id']}"

    r = _patch(member, url, {"start_day": "2019-03-04"})
    assert r.status_code == 200, r.text
    assert r.json()["data"]["med"]["start_day"] == "2019-03-04"
    assert _said(uid, med["id"]) == [("start", f"Started {NAME} 500 mg", "2019-03-04")]

    # corrected: the entry moves with it
    assert _patch(member, url, {"start_day": "2018-01-02"}).status_code == 200
    assert _said(uid, med["id"]) == [("start", f"Started {NAME} 500 mg", "2018-01-02")]

    # an edit that does not mention the start day leaves it alone
    assert _patch(member, url, {"dose": "850 mg"}).json()["data"]["med"]["start_day"] == "2018-01-02"

    # taken back (null, and "" the same): not known again, and no "Started" is left
    for empty in (None, ""):
        r = _patch(member, url, {"start_day": empty})
        assert r.status_code == 200, r.text
        got = r.json()["data"]["med"]
        assert got["start_day"] is None
        assert _said(uid, med["id"]) == [("added", f"Added {NAME} 850 mg", got["created_day"])]

    # the entry follows a new name and keeps its day
    assert _patch(member, url, {"name": "Renamedol"}).status_code == 200
    assert _said(uid, med["id"]) == [("added", "Added Renamedol 850 mg", got["created_day"])]


def test_stop_and_restart_work_without_a_start_day(harness, member):
    uid = member.user["id"]
    med = _add(member, {"name": NAME})
    url = f"/api/meds/meds/{med['id']}"
    # a last day long before the medicine was added: there is no start to hold it against
    r = _patch(member, url, {"active": False, "end_day": "2001-02-03"})
    assert r.status_code == 200, r.text
    stopped = r.json()["data"]["med"]
    assert r.json()["data"]["transition"] == "stop"
    assert (stopped["active"], stopped["start_day"], stopped["end_day"]) == (False, None, "2001-02-03")
    assert [m["id"] for m in member.get("/api/meds/meds?view=history").json()["data"]["meds"]] == [med["id"]]

    r = _patch(member, url, {"active": True})
    assert r.status_code == 200, r.text
    back = r.json()["data"]["med"]
    assert r.json()["data"]["transition"] == "restart"
    assert (back["active"], back["start_day"], back["end_day"]) == (True, None, None)

    # stopped again with no day given: today, as before
    r = _patch(member, url, {"active": False})
    assert r.status_code == 200, r.text
    assert r.json()["data"]["med"]["end_day"] == engine.today_utc()
    assert r.json()["data"]["med"]["start_day"] is None

    titles = [t for _k, t, _d in _said(uid, med["id"])]
    assert sorted(t.split(" ", 1)[0] for t in titles) == ["Added", "Restarted", "Stopped", "Stopped"]
    assert ("stop", f"Stopped {NAME}", "2001-02-03") in _said(uid, med["id"])


def test_a_last_day_is_only_held_against_a_start_day_the_person_gave(harness, member):
    dated = _add(member, DATED)
    url = f"/api/meds/meds/{dated['id']}"
    # known start: a stop before it is still refused
    assert _patch(member, url, {"active": False, "end_day": "2001-02-03"}).status_code == 400
    # a start day after the planned last day is refused; one before it is not
    assert _patch(member, url, {"end_day": "2030-01-01"}).status_code == 200
    assert _patch(member, url, {"start_day": "2031-01-01"}).status_code == 400
    # the start taken back in the same edit that stops it
    r = _patch(member, url, {"active": False, "end_day": "2001-02-03", "start_day": None})
    assert r.status_code == 200, r.text
    got = r.json()["data"]["med"]
    assert (got["start_day"], got["end_day"], got["active"]) == (None, "2001-02-03", False)
    # a bad day is still a bad day
    undated = _add(member, {"name": NAME})
    assert _patch(member, f"/api/meds/meds/{undated['id']}", {"start_day": "2026-02-30"}).status_code == 400
    assert member.post("/api/meds/meds", json={"name": NAME, "start_day": "soon"}).status_code == 400


def test_every_view_of_the_card_copes_with_no_start_day(harness, member):
    undated = _add(member, {"name": NAME, "dose": "500 mg"})
    dated = _add(member, DATED)
    for view in ("all", "active"):
        got = member.get(f"/api/meds/meds?view={view}").json()["data"]["meds"]
        # dated ones first (newest start first); the undated one after them
        assert [m["id"] for m in got] == [dated["id"], undated["id"]]
    assert member.get("/api/meds/meds?view=history").json()["data"]["count"] == 0
    summary = member.get("/api/meds/summary").json()["data"]
    assert summary["active"] == 2 and summary["history"] == 0
    tile = {r["label"]: r["value"] for r in meds_routes.card_summary(_RC(harness, member))["rows"]}
    assert tile["Active"] == "2" and tile["Past"] == "0"
    # a daily tick, its window and the downloaded log
    day = engine.today_utc()
    assert member.post(f"/api/meds/meds/{undated['id']}/checkin", json={"day": day}).status_code == 200
    assert member.get("/api/meds/adherence").json()["data"]["days"] == [{"med_id": undated["id"], "day": day}]
    csv_rows = member.get("/api/meds/export?format=csv").content.decode().splitlines()
    assert csv_rows == ["medicine,dose,day,taken", f"{NAME},500 mg,{day},1"]
    # the interaction check lists it with the others
    listed = member.get("/api/meds/interactions").json()["data"]["medicines"]
    assert {m["name"] for m in listed} == {NAME, DATED["name"]}


# ------------------------------------------------------------------ the engine
def test_engine_never_fills_in_a_start_day():
    for body in NO_START_BODIES:
        assert engine.check_med(body)["start_day"] is None
    assert engine.check_med({"name": "X", "end_day": "2001-02-03"}) == {
        "name": "X", "code": "", "dose": "", "route": "", "schedule": "", "prescriber_id": "",
        "notes": "", "start_day": None, "end_day": "2001-02-03"}
    assert engine.check_start_day("2019-03-04") == "2019-03-04"
    with pytest.raises(engine.BadParam):
        engine.check_start_day("2019-02-30")
    current = {"start_day": "2019-03-04", "end_day": None}
    assert engine.check_update({"dose": "1 mg"}, current) == {"dose": "1 mg"}
    assert engine.check_update({"start_day": None}, current) == {"start_day": None}
    assert engine.check_update({"start_day": ""}, current) == {"start_day": None}
    assert engine.check_update({"end_day": "2001-02-03"}, {"start_day": None, "end_day": None}) == {
        "end_day": "2001-02-03"}


def test_notes_file_names_a_span_without_inventing_its_start():
    base = {"id": "m1", "name": NAME, "notes": "with food"}
    text = engine.build_notes_txt([
        {**base, "start_day": None, "end_day": None},
        {**base, "id": "m2", "start_day": None, "end_day": "2026-03-01"},
        {**base, "id": "m3", "start_day": "2026-01-05", "end_day": "2026-03-01"}]).decode()
    assert f"== {NAME} (start date not recorded) med m1" in text
    assert f"== {NAME} (start date not recorded..2026-03-01) med m2" in text
    assert f"== {NAME} (2026-01-05..2026-03-01) med m3" in text
    assert "None" not in text


# ------------------------------------------------- the other cards that read it
@pytest.fixture()
def wide():
    """Medications with the cards whose routes read a medicine's start day."""
    from balm.lanes.insights import LANE as INSIGHTS
    from balm.lanes.labs import LANE as LABS
    from balm.lanes.records import LANE as RECORDS
    h = make_harness(lanes=[INSIGHTS, LABS, LANE, RECORDS])
    yield h
    h.close()


def test_insights_makes_no_window_from_a_missing_start(wide):
    from balm.lanes.insights import engine as insights

    m = wide.login("member")
    _add(m, {"name": NAME})                                   # as named while joining
    _add(m, {"name": NAME, "start_day": "2026-06-15"})        # the same name, dated
    r = m.post("/api/records/items", json={"kind": "problem", "display": "Synthetic condition A",
                                           "status": "active", "effective_dt": "2026-07-01"})
    assert r.status_code in (200, 201), r.text
    for path in ("/api/insights/overview", "/api/insights/cooccurrence"):
        assert m.get(path).status_code == 200, path
    rows = m.get("/api/insights/cooccurrence").json()["data"]["rows"]
    assert [(x["med"], x["med_from"]) for x in rows] == [(NAME, "2026-06-15")]
    # the pure functions, with a known and a not-known start side by side
    meds = [{"name": NAME, "code": "", "active": True, "start_day": None, "end_day": None},
            {"name": NAME, "code": "", "active": True, "start_day": "2026-06-15", "end_day": None}]
    probs = [{"code": "", "display": "Synthetic condition A", "status": "active",
              "effective_dt": "2026-07-01", "created": "2026-07-02T00:00:00+00:00"}]
    assert [x["med_from"] for x in insights.cooccurrence(meds, probs)] == ["2026-06-15"]
    assert insights.cooccurrence(meds[:1], probs) == []
    sources = {"labs": [], "meds": meds, "problems": []}
    assert insights.input_hash(sources) == insights.input_hash({**sources, "meds": meds[::-1]})
    # giving the start day later changes what the flags were worked out from
    assert insights.input_hash(sources) != insights.input_hash(
        {**sources, "meds": [{**meds[0], "start_day": "2020-01-01"}, meds[1]]})


def test_no_other_card_states_a_start_for_a_medicine_without_one(harness, member):
    """The readers named in the S12 brief, fed by the real store and export: a
    medicine with no start day gets no "(since ...)", no "started ...", no
    place at a study date, and the day it was added never stands in."""
    from balm.lanes.advocacy import gaps as adv_gaps, sources as adv_sources
    from balm.lanes.ask import corpus
    from balm.lanes.case import sheet as case_sheet, sources as case_sources
    from balm.lanes.imaging.engine import context
    from balm.lanes.swarm.engine import run as swarm_run, sources as swarm_sources

    uid = member.user["id"]
    undated = _add(member, {"name": NAME, "dose": "500 mg", "prescriber_id": "p1"})
    dated = _add(member, {**DATED, "prescriber_id": "p2"})
    added = undated["created_day"]
    rc = _RC(harness, member)
    exported = json.loads(LANE.export(rc)["medications.json"])
    by_name = {m["name"]: m for m in exported}

    # Case: the sheet a doctor reads
    lines, why = case_sheet._medicines({"meds": case_sources._meds(rc)})
    assert why == ""
    text = {line["text"].split(":")[0]: line for line in lines}
    assert text[NAME]["text"] == f"{NAME}: 500 mg." and text[NAME]["date"] == ""
    assert text[DATED["name"]]["text"] == f"{DATED['name']}: 10 mg (since March 4, 2019)."
    assert text[DATED["name"]]["date"] == "2019-03-04"

    # Ask: what a model is told about it
    recs = {r.title: r for r in corpus._meds({"meds/medications.json": exported})}
    assert recs[NAME].date == "" and "Start date: not recorded" in recs[NAME].text
    assert "Started:" not in recs[NAME].text and added not in recs[NAME].text
    assert recs[DATED["name"]].date == "2019-03-04" and "Started: 2019-03-04" in recs[DATED["name"]].text

    # Advocacy: the line of a records request
    snapshot = {**adv_sources._meds(rc), "people": [{"id": "p1", "name": "Dr. Example One", "org": ""},
                                                   {"id": "p2", "name": "Dr. Example Two", "org": ""}]}
    found = {g["source"]["id"]: g for g in adv_gaps.find_gaps(snapshot, "2026-11-22")}
    assert found[undated["id"]]["date"] == "" and "started" not in found[undated["id"]]["line"]
    assert added not in json.dumps(found[undated["id"]])
    assert "(started March 4, 2019)" in found[dated["id"]]["line"]

    # Imaging: a stopped medicine is placed at a study date only by a start day the person gave
    study = date(2026, 6, 10)
    stopped = [{**by_name[NAME], "active": False, "end_day": "2026-07-01"},
               {**by_name[DATED["name"]], "active": False, "end_day": "2026-07-01"}]
    assert context._medicine_lines(stopped, [], study) == [f"{DATED['name']} 10 mg (stopped since)"]
    assert context._medicine_lines([by_name[NAME]], [], study) == [f"{NAME} 500 mg"]   # being taken now

    # Swarm: reads the export and finds the medicine by its timeline entry
    shown = swarm_sources.render_item(by_name[NAME], "meds")
    assert "start_day" not in shown and added not in shown
    (kind, title, _day), = _said(uid, undated["id"])
    summary = swarm_sources.RecordSummary(id="1", card="meds", kind=kind, title=title, occurred_at=_day,
                                          ref_type="med", ref_id=undated["id"])
    assert swarm_run.medicine_names([summary]) == (NAME,)     # "<verb> <name> <dose>", as for "Started"
