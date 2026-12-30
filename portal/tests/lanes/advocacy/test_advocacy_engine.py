"""Advocacy engine: the response-time arithmetic, the validators, the gap
statuses and the store's status changes. Synthetic data only."""
from __future__ import annotations

import pytest

from balm.core import crypto, db
from balm.lanes.advocacy import engine, gaps

DAY = "2026-03-10"


# ------------------------------------------------------------- due dates
def test_copies_are_due_30_days_after_the_holder_gets_the_request():
    assert engine.due_date("access", "2026-03-10") == "2026-04-09"
    assert engine.due_date("access", "2026-03-10", "2026-03-14") == "2026-04-13", "counted from receipt"
    assert engine.due_date("access", "2026-01-31") == "2026-03-02"
    assert engine.due_date("access", "2028-01-31") == "2028-03-01", "leap year"
    assert engine.due_date("access", "2026-12-15") == "2027-01-14", "across the new year"


def test_the_one_extension_adds_30_days_and_a_correction_has_60():
    assert engine.due_date("access", "2026-03-10", None, True) == "2026-05-09"
    assert engine.due_date("access", "2026-03-10", "2026-03-14", True) == "2026-05-13"
    assert engine.due_date("amendment", "2026-03-10") == "2026-05-09"
    assert engine.due_date("amendment", "2026-03-10", None, True) == "2026-06-08"
    assert engine.RESPONSE_DAYS == {"access": 30, "amendment": 60} and engine.EXTENSION_DAYS == 30


def test_days_left_and_overdue_turn_over_the_day_after_the_due_date():
    assert engine.days_left("2026-04-09", "2026-03-10") == 30
    assert engine.days_left("2026-04-09", "2026-04-09") == 0
    assert engine.days_left("2026-04-09", "2026-04-10") == -1
    assert engine.days_left("", "2026-04-10") is None
    assert not engine.is_overdue("requested", "2026-04-09", "2026-04-09"), "the due day is in time"
    assert engine.is_overdue("requested", "2026-04-09", "2026-04-10")
    assert engine.is_overdue("partial", "2026-04-09", "2026-06-01")
    for closed in ("draft", "received", "refused"):
        assert not engine.is_overdue(closed, "2026-04-09", "2026-06-01"), closed


# ------------------------------------------------------------ validators
def test_dates_are_real_calendar_days():
    assert engine.check_date("2026-02-28", "d") == "2026-02-28"
    assert engine.check_date("", "d", required=False) == ""
    for bad in ("2026-02-30", "03/10/2026", "2026-3-1", None, 20260310, "1800-01-01"):
        with pytest.raises(engine.BadParam):
            engine.check_date(bad, "d")


def test_holder_amendment_link_and_key_validators():
    assert engine.check_holder({"name": "  Example Clinic ", "address": "1 A St\r\nTown"}) == {
        "name": "Example Clinic", "address": "1 A St\nTown"}
    with pytest.raises(engine.BadParam):
        engine.check_holder({"name": "", "address": "x"})
    with pytest.raises(engine.BadParam):
        engine.check_holder({"name": "x" * 201})
    am = engine.check_amendment({"record": "Visit note", "proposed": "It was the left knee."})
    assert am["mode"] == "correction" and am["record_date"] == ""
    for bad in ({"record": "", "proposed": "x"}, {"record": "x", "proposed": ""},
                {"record": "x", "proposed": "y", "mode": "erase"},
                {"record": "x", "proposed": "y", "record_date": "soon"}):
        with pytest.raises(engine.BadParam):
            engine.check_amendment(bad)
    assert engine.check_link(None) is None
    assert engine.check_link({"card": "records", "id": "abc123", "label": "Scan"}) == {
        "card": "records", "id": "abc123", "label": "Scan"}
    for bad in ({"card": "swarm", "id": "a"}, {"card": "records", "id": "../x"}, "records:1"):
        with pytest.raises(engine.BadParam):
            engine.check_link(bad)
    assert engine.check_key(gaps.gap_key("visit_note", "v1"))
    for bad in ("visit_note:v1", "x", None, "visit_note:" + "g" * 24):
        with pytest.raises(engine.BadParam):
            engine.check_key(bad)
    with pytest.raises(engine.BadParam):
        engine.check_letter_kind("disagreement", "access")
    assert engine.check_letter_kind("disagreement", "amendment") == "disagreement"
    assert engine.check_profile({"date_of_birth": "2 Jan 1970"})["date_of_birth"] == "2 Jan 1970"
    with pytest.raises(engine.BadParam):
        engine.check_profile({"date_of_birth": "1970-02-31"})


# ------------------------------------------------------------- statuses
def test_a_gap_reads_missing_requested_received_refused_or_dismissed():
    item = {"received": False, "state": "open", "request_id": "r1"}
    assert engine.gap_status(None, None) == "missing"
    assert engine.gap_status({**item, "request_id": None}, None) == "missing"
    assert engine.gap_status(item, {"status": "draft"}) == "missing", "a letter not sent yet"
    assert engine.gap_status(item, {"status": "requested"}) == "requested"
    assert engine.gap_status(item, {"status": "partial"}) == "requested", "still waiting on this one"
    assert engine.gap_status(item, {"status": "refused"}) == "refused"
    assert engine.gap_status({**item, "received": True}, {"status": "partial"}) == "received"
    assert engine.gap_status({**item, "state": "dismissed", "request_id": None}, None) == "dismissed"


def test_the_timeline_entries_follow_the_request():
    req = {"id": "r1", "kind": "access", "status": "draft", "holder": {"name": "Example Clinic"},
           "sent_on": "", "due_on": "", "closed_on": "", "extended": False}
    assert engine.timeline_entries(req) == []
    sent = {**req, "status": "requested", "sent_on": "2026-03-10", "due_on": "2026-04-09"}
    assert engine.timeline_entries(sent) == [
        {"kind": "requested", "occurred_at": "2026-03-10", "title": "Records request sent to Example Clinic"},
        {"kind": "followup", "occurred_at": "2026-04-09", "title": "Records due from Example Clinic (30-day limit)"}]
    ext = {**sent, "extended": True, "due_on": "2026-05-09"}
    assert engine.timeline_entries(ext)[1]["title"] == "Records due from Example Clinic (60-day limit)"
    got = {**sent, "status": "received", "closed_on": "2026-03-30"}
    assert [e["kind"] for e in engine.timeline_entries(got)] == ["requested", "received"]
    no = {**sent, "status": "refused", "closed_on": "2026-03-30"}
    assert [e["kind"] for e in engine.timeline_entries(no)] == ["requested", "refused"]
    am = {**sent, "kind": "amendment", "due_on": "2026-05-09"}
    assert [e["title"] for e in engine.timeline_entries(am)] == [
        "Correction request sent to Example Clinic",
        "Answer due from Example Clinic on your correction request (60-day limit)"]
    long = {**sent, "holder": {"name": "E" * 300}}
    assert all(len(e["title"]) <= engine.TITLE_MAX for e in engine.timeline_entries(long))


# ----------------------------------------------------------------- store
@pytest.fixture()
def store(solo):
    ac = solo.login()
    uid = ac.user["id"]
    return engine.Store(uid, db.get_db(), crypto.keyring.for_user(uid))


def gap(n=1, holder="Example Valley Clinic"):
    return {"key": gaps.gap_key("visit_note", f"v{n}"), "kind": "visit_note", "origin": "auto",
            "what": f"Visit note {n}", "line": f"The visit note for visit {n}.", "holder": holder,
            "holder_key": gaps.holder_key(holder), "date": f"2026-03-0{n}", "why": "No file.",
            "source": {"card": "visit", "id": f"v{n}"}}


def make(store, n=2, **body):
    body = {"holder": {"name": "Example Valley Clinic", "address": ""}, **body}
    return store.create_request("access", body, [gap(i) for i in range(1, n + 1)], day=DAY)


def kinds(store, rid=None):
    return [e["kind"] for e in reversed(store.history(request_id=rid))]


def test_missing_to_requested_to_received_with_every_step_in_the_history(store):
    req = make(store)
    assert req["status"] == "draft" and req["n_items"] == 2 and req["due_on"] == ""
    assert req["days_left"] is None and not req["overdue"]
    with pytest.raises(engine.Conflict):
        store.set_status(req["id"], {"status": "received"}, day=DAY)
    req = store.mark_sent(req["id"], {"sent_on": DAY, "sent_how": "certified_mail"}, day=DAY)
    assert (req["status"], req["due_on"], req["days_left"]) == ("requested", "2026-04-09", 30)
    first, second = req["items"]
    req = store.receive_item(req["id"], first["id"], {"received_on": "2026-03-20",
                             "link": {"card": "records", "id": "doc1", "label": "Scan"}}, day="2026-03-20")
    assert req["status"] == "partial" and req["n_received"] == 1 and req["closed_on"] == ""
    assert req["items"][0]["link"] == {"card": "records", "id": "doc1", "label": "Scan"}
    req = store.receive_item(req["id"], second["id"], {"received_on": "2026-03-25"}, day="2026-03-25")
    assert req["status"] == "received" and req["closed_on"] == "2026-03-25"
    assert req["days_left"] is None and not req["overdue"]
    assert kinds(store, req["id"]) == ["request_created", "sent", "received", "status", "received", "status"]
    texts = [e["text"] for e in store.history(request_id=req["id"])]
    assert "Status: Partial to Received (records received)." in texts
    assert any(t.startswith("Marked as sent: March 10, 2026, by certified mail. Answer due by April 9, 2026.")
               for t in texts)
    # taking one back reopens it
    req = store.receive_item(req["id"], second["id"], {"received": False}, day="2026-03-26")
    assert req["status"] == "partial" and req["items"][1]["received_on"] == ""


def test_only_one_extension_and_it_moves_the_due_date_by_30_days(store):
    req = make(store, 1)
    with pytest.raises(engine.Conflict):
        store.extend(req["id"], {}, day=DAY)  # nothing is waiting yet
    # the day they got it is entered once it is known (E41: never a day still ahead)
    store.mark_sent(req["id"], {"sent_on": DAY, "sent_how": "mail", "delivered_on": "2026-03-14"},
                    day="2026-03-14")
    req = store.extend(req["id"], {"noted_on": "2026-04-01", "note": "Records are off site"}, day="2026-04-01")
    assert req["extended"] and req["due_on"] == "2026-05-13"
    assert req["extension"] == {"noted_on": "2026-04-01", "note": "Records are off site"}
    with pytest.raises(engine.Conflict) as err:
        store.extend(req["id"], {}, day="2026-04-02")
    assert "only one extension" in str(err.value)
    req = store.extend(req["id"], {"extended": False}, day="2026-04-02")
    assert not req["extended"] and req["due_on"] == "2026-04-13" and req["extension"] is None
    with pytest.raises(engine.Conflict):
        store.extend(req["id"], {"extended": False}, day="2026-04-02")
    assert req["response_days"] == 30 and req["extension_days"] == 30


def test_overdue_is_counted_from_today_and_correcting_the_sent_date_recounts(store):
    req = make(store, 1)
    store.mark_sent(req["id"], {"sent_on": DAY, "sent_how": "mail"}, day=DAY)
    assert not store.get_request(req["id"], today="2026-04-09")["overdue"]
    late = store.get_request(req["id"], today="2026-04-30")
    assert late["overdue"] and late["days_left"] == -21
    fixed = store.mark_sent(req["id"], {"sent_on": "2026-03-20", "sent_how": "portal"}, day="2026-04-30")
    assert fixed["due_on"] == "2026-04-19" and fixed["status"] == "requested"
    for bad in ({"sent_on": "2026-06-01"}, {"sent_on": DAY, "sent_how": "pigeon"},
                {"sent_on": DAY, "delivered_on": "2026-03-01"}):
        with pytest.raises(engine.BadParam):
            store.mark_sent(req["id"], bad, day="2026-04-30")


def test_refused_partial_and_reopen(store):
    req = make(store)
    store.mark_sent(req["id"], {"sent_on": DAY}, day=DAY)
    req = store.set_status(req["id"], {"status": "refused", "on": "2026-03-20", "note": "No reason given"},
                           day="2026-03-20")
    assert req["status"] == "refused" and req["closed_on"] == "2026-03-20"
    assert req["refusal"] == {"on": "2026-03-20", "note": "No reason given"}
    with pytest.raises(engine.Conflict):
        store.set_status(req["id"], {"status": "refused"}, day="2026-03-21")
    with pytest.raises(engine.Conflict):
        store.mark_sent(req["id"], {"sent_on": DAY}, day="2026-03-21")  # closed
    req = store.set_status(req["id"], {"status": "requested"}, day="2026-03-22")
    assert req["status"] == "requested" and req["closed_on"] == "" and req["refusal"] is None
    req = store.set_status(req["id"], {"status": "partial"}, day="2026-03-23")
    assert req["status"] == "partial"
    req = store.set_status(req["id"], {"status": "received", "on": "2026-03-24"}, day="2026-03-24")
    assert req["status"] == "received" and req["n_received"] == 2
    assert {i["received_on"] for i in req["items"]} == {"2026-03-24"}
    with pytest.raises(engine.Conflict):
        store.set_status(req["id"], {"status": "requested"}, day="2026-03-25")  # records are marked
    with pytest.raises(engine.BadParam):
        store.set_status(req["id"], {"status": "draft"}, day="2026-03-25")


def test_a_correction_request_has_60_days_and_no_records_list(store):
    body = {"holder": {"name": "Example Valley Clinic"},
            "amendment": {"record": "Visit note", "proposed": "It was the left knee."}}
    with pytest.raises(engine.BadParam):
        store.create_request("amendment", {**body, "item_ids": ["x"]}, day=DAY)
    req = store.create_request("amendment", body, day=DAY)
    assert req["kind"] == "amendment" and req["items"] == [] and req["response_days"] == 60
    req = store.mark_sent(req["id"], {"sent_on": DAY}, day=DAY)
    assert req["due_on"] == "2026-05-09"
    req = store.extend(req["id"], {}, day=DAY)
    assert req["due_on"] == "2026-06-08"
    req = store.set_status(req["id"], {"status": "received", "on": "2026-04-01"}, day="2026-04-01")
    assert req["status"] == "received"
    with pytest.raises(engine.BadParam):
        store.add_letter(req["id"], "request", "x", day=DAY)  # not a records request
    assert store.add_letter(req["id"], "disagreement", "Text", day=DAY)["kind"] == "disagreement"
    with pytest.raises(engine.BadParam):
        store.create_request("access", {"holder": {"name": "X"}}, day=DAY)  # nothing to ask for


def test_tracked_gaps_dismiss_restore_and_one_request_per_record(store):
    g = gap(1)
    item = store.dismiss(g["key"], g, day=DAY)
    assert item["state"] == "dismissed" and item["origin"] == "auto"
    merged = engine.merge_gaps([g, gap(2)], store.tracked_items(), {})
    assert [x["key"] for x in merged["dismissed"]] == [g["key"]]
    assert [x["status"] for x in merged["gaps"]] == ["missing"]
    assert store.restore(g["key"], day=DAY)["state"] == "open"
    assert store.tracked_items() == [], "an untouched automatic gap leaves nothing behind"
    with pytest.raises(engine.NotFound):
        store.dismiss(gap(3)["key"], None, day=DAY)
    req = make(store, 2)
    with pytest.raises(engine.Conflict):
        store.create_request("access", {"holder": {"name": "Other"}}, [gap(1)], day=DAY)
    with pytest.raises(engine.Conflict):
        store.dismiss(g["key"], g, day=DAY)  # it is on a request
    merged = engine.merge_gaps([g, gap(2)], store.tracked_items(), {req["id"]: req})
    assert all(x["status"] == "missing" and x["drafted"] and x["request_id"] == req["id"]
               for x in merged["gaps"])
    assert store.con.execute("SELECT COUNT(*) FROM advocacy_requests").fetchone()[0] == 1, \
        "the refused request left nothing behind"


def test_manual_gaps_and_deleting_a_request_puts_records_back(store):
    mine = store.add_manual({"what": "Ultrasound from the emergency room", "holder": "Example General",
                             "date": "2026-02-02", "note": "They said they did one"}, day=DAY)
    assert mine["origin"] == "manual" and mine["kind"] == "manual" and mine["key"].startswith("manual:")
    assert mine["line"] == "Ultrasound from the emergency room (February 2, 2026)"
    with pytest.raises(engine.BadParam):
        store.add_manual({"what": ""}, day=DAY)
    req = store.create_request("access", {"holder": {"name": "Example General"},
                                          "item_ids": [mine["id"]]}, [gap(1)], day=DAY)
    assert req["n_items"] == 2
    with pytest.raises(engine.Conflict):
        store.delete_item(mine["id"], day=DAY)
    store.mark_sent(req["id"], {"sent_on": DAY}, day=DAY)
    auto = next(i for i in req["items"] if i["origin"] == "auto")
    store.receive_item(req["id"], auto["id"], {"received_on": "2026-03-12"}, day="2026-03-12")
    store.add_letter(req["id"], "request", "Letter text", day=DAY)
    info = store.delete_request(req["id"], day="2026-03-13")
    assert info == {"id": req["id"], "kind": "access", "letters": 1, "items": 2}
    left = {i["origin"]: i for i in store.tracked_items()}
    assert left["manual"]["request_id"] is None and not left["manual"]["received"], "back on the list"
    assert left["auto"]["received"] and left["auto"]["request_id"] is None, "what arrived stays received"
    assert store.history(request_id=req["id"]) == []
    assert store.history()[0]["kind"] == "request_deleted"
    assert store.con.execute("SELECT COUNT(*) FROM advocacy_letters").fetchone()[0] == 0
    assert store.delete_item(mine["id"], day=DAY)["id"] == mine["id"]
    with pytest.raises(engine.NotFound):
        store.get_request(req["id"])


def test_letters_notes_profile_and_the_summary(store):
    req = make(store, 1)
    lt = store.add_letter(req["id"], "request", "First text", day=DAY)
    assert lt["text"] == "First text" and lt["letter_date"] == DAY and lt["title"] == "Records request"
    lt = store.update_letter(lt["id"], "Edited text", day=DAY)
    assert store.get_letter(lt["id"])["text"] == "Edited text"
    with pytest.raises(engine.BadParam):
        store.update_letter(lt["id"], "", day=DAY)
    with pytest.raises(engine.BadParam):
        store.update_letter(lt["id"], "x" * (engine.LETTER_MAX + 1), day=DAY)
    with pytest.raises(engine.NotFound):
        store.update_letter("nope", "x", day=DAY)
    assert store.last_letter_day(req["id"], "request") == DAY and store.last_letter_day(req["id"], "second") == ""
    req = store.add_note(req["id"], {"text": "Spoke to records office, said two weeks", "on": "2026-03-12"}, day=DAY)
    assert req["history"][0] == {**req["history"][0], "kind": "note", "day": "2026-03-12",
                                 "text": "Spoke to records office, said two weeks"}
    with pytest.raises(engine.BadParam):
        store.add_note(req["id"], {"text": " "}, day=DAY)
    assert kinds(store, req["id"]) == ["request_created", "letter", "letter_edited", "note"]

    assert store.get_profile()["saved"] is False
    saved = store.save_profile({"full_name": "Sam Example", "email": "sam@example.test"})
    assert saved["saved"] and saved["full_name"] == "Sam Example" and saved["phone"] == ""
    assert store.clear_profile() is True and store.clear_profile() is False

    s = store.summary(DAY)
    assert (s["drafts"], s["waiting"], s["overdue"], s["requests"]) == (1, 0, 0, 1)
    store.mark_sent(req["id"], {"sent_on": DAY}, day=DAY)
    s = store.summary("2026-04-05")
    assert (s["drafts"], s["waiting"], s["overdue"], s["due_soon"]) == (0, 1, 0, 1)
    assert s["next_due"]["due_on"] == "2026-04-09" and s["next_due"]["holder"] == "Example Valley Clinic"
    s = store.summary("2026-04-10")
    assert (s["waiting"], s["overdue"]) == (0, 1) and s["most_overdue"]["days_left"] == -1


def test_stored_rows_seal_everything_a_person_can_read(store):
    req = make(store, 1, holder={"name": "Example Valley Clinic", "address": "1 Sample Road"})
    store.add_letter(req["id"], "request", "SECRET-LETTER-BODY", day=DAY)
    store.add_note(req["id"], {"text": "SECRET-NOTE"}, day=DAY)
    store.save_profile({"full_name": "SECRET-NAME"})
    for table in ("advocacy_requests", "advocacy_items", "advocacy_letters", "advocacy_log",
                  "advocacy_profile"):
        for row in store.con.execute(f"SELECT * FROM {table}"):
            blob = b"|".join(v if isinstance(v, bytes) else str(v).encode() for v in tuple(row))
            for secret in (b"Example Valley Clinic", b"Sample Road", b"SECRET", b"Visit note 1"):
                assert secret not in blob, (table, secret)
