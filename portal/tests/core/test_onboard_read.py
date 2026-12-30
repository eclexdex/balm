"""The set-up interview's answers become entries by a local read (ERRATA E37).

The case: the review split every answer at each comma and " and " and
ticked every piece. "Metformin 1,000 mg twice a day" became the medicines
"Metformin 1" and "000 mg twice a day"; "No diabetes" became a condition;
"allergic to penicillin" a medicine; one date went on every past event; the
13th medicine was dropped; an answer was cut at 2,000 characters; and two
windows saved every entry twice. All answers here are invented.
"""
from __future__ import annotations

import json

import pytest

from balm.core import onboard_read as rd
from balm.core import onboard_voice as ov
from balm.testing import make_harness

ANSWERS = {
    "conditions": "No diabetes, high blood pressure; Hand, foot and mouth disease",
    "medications": "Metformin 1,000 mg twice a day, Vitamin D 2,000 IU; allergic to penicillin",
    "history": "Knee surgery in 2019 and an MRI of my back",
}
MODEL_REPLY = json.dumps({
    "problems": [{"text": "high blood pressure"}, {"text": "Hand, foot and mouth disease"}],
    "medicines": [{"text": "Metformin 1,000 mg twice a day"}, {"text": "Vitamin D 2,000 IU"}],
    "allergies": [{"text": "penicillin"}],
    "events": [{"text": "Knee surgery", "date": "2019"}, {"text": "an MRI of my back", "date": None}],
})
ALL = {"meds": True, "records": True, "visit": True}


@pytest.fixture
def h():
    from balm.lanes.meds import LANE as MEDS
    from balm.lanes.records import LANE as RECORDS
    from balm.lanes.visit.routes import LANE as VISIT

    harness = make_harness(lanes=[MEDS, RECORDS, VISIT])
    yield harness
    harness.close()


def turn(ac, **body):
    r = ac.post("/api/onboard/turn", json=body)
    assert r.status_code == 200, r.text
    return r.json()["data"]


def walk(ac, answers: dict) -> dict:
    """Answer the real script's questions: list/date questions from `answers`,
    every choice with its first option, everything else skipped."""
    d = turn(ac)
    while not d["done"]:
        q = d["question"]
        if q["id"] in answers:
            d = turn(ac, session=d["session"], text=answers[q["id"]])
        elif q["options"] and not q.get("multi"):
            d = turn(ac, session=d["session"], choice=q["options"][0]["value"])
        else:
            d = turn(ac, session=d["session"], action="skip")
    return d


def progress(ac) -> dict:
    r = ac.get("/api/onboard/progress")
    assert r.status_code == 200, r.text
    return r.json()["data"]


def reads(h):
    return [c for c in h.fake_ai.calls if c["method"] == "chat" and c["purpose"] == rd.PURPOSE]


# ------------------------------------------------------------- the rules read
def test_the_rules_never_cut_a_number_or_a_name_at_and_and_leave_out_what_is_not_there():
    got = rd.rule_read(ANSWERS, list(ANSWERS))
    assert [(e["kind"], e["text"]) for e in got["medications"]] == [
        ("medicine", "Metformin 1,000 mg twice a day"), ("medicine", "Vitamin D 2,000 IU"),
        ("allergy", "penicillin")]
    # "No diabetes" is not a condition; the comma inside a name is the rules' limit,
    # which is why their entries start unticked
    assert [e["text"] for e in got["conditions"]] == ["high blood pressure", "Hand", "foot and mouth disease"]
    assert [e["text"] for e in got["history"]] == ["Knee surgery in 2019 and an MRI of my back"]
    for nothing in ("Nothing really", "Not that I know of", "None.", "nope", "I don't have any", "-"):
        assert rd.rule_items(nothing) == [], nothing
    assert rd.rule_items("penicillin allergy") == [("allergy", "penicillin")]


def test_there_is_no_cap_on_the_number_of_entries():
    meds = ", ".join(f"Testmed{i} {i} mg" for i in range(1, 41))
    drafts = ov.draft_entries({"medications": meds}, ["medications"], targets=ALL)
    assert [d["text"] for d in drafts] == [f"Testmed{i} {i} mg" for i in range(1, 41)]
    assert all(d["ticked"] is False and d["read_by"] == "rules" for d in drafts)


def test_one_date_goes_on_one_event_only_and_an_event_keeps_its_own_date():
    raw = {"history": "a fall", "history_date": "2024-03-12"}
    one = ov.draft_entries(raw, ["history", "history_date"], targets=ALL)
    assert [(d["text"], d["date"], d["year"]) for d in one] == [("a fall", "2024-03-12", "2024")]
    raw = {"history": "a fall; a scan", "history_date": "2024-03-12"}
    two = ov.draft_entries(raw, ["history", "history_date"], targets=ALL)
    assert [(d["text"], d["date"], d["year"]) for d in two] == [("a fall", None, None), ("a scan", None, None)]
    raw = {"history": "hip replacement 2/14/2021; stroke in 2023", "history_date": "2024-03-12"}
    own = ov.draft_entries(raw, ["history", "history_date"], targets=ALL)
    assert [(d["date"], d["year"]) for d in own] == [("2021-02-14", "2021"), (None, "2023")]


# ------------------------------------------------------------- the model read
class _AI:
    def __init__(self, reply):
        self.reply, self.calls = reply, []

    def chat(self, messages, **kw):
        self.calls.append({"messages": messages, **kw})
        from balm.core.ai import AIResult
        return AIResult(text=self.reply, model="chat-model", tokens_in=1, tokens_out=1)


def test_the_model_read_is_one_local_call_checked_against_the_persons_own_words():
    ai = _AI(MODEL_REPLY)
    entries, by = rd.model_read(ai, ANSWERS, list(ANSWERS), user_id="u_x")
    assert by == {"conditions": "model", "medications": "model", "history": "model"}
    assert [(e["kind"], e["text"]) for e in entries["medications"]] == [
        ("medicine", "Metformin 1,000 mg twice a day"), ("medicine", "Vitamin D 2,000 IU"),
        ("allergy", "penicillin")]
    assert [e["text"] for e in entries["conditions"]] == ["high blood pressure", "Hand, foot and mouth disease"]
    assert [(e["text"], e["said_date"]) for e in entries["history"]] == [
        ("Knee surgery", "2019"), ("an MRI of my back", None)]
    (call,) = ai.calls
    assert call["role"] == "chat" and call["json_mode"] is True and call["thinking"] is False
    assert call["purpose"] == rd.PURPOSE and call["timeout_s"] == rd.READ_TIMEOUT_S
    assert all(ANSWERS[q] in call["messages"][0]["content"] for q in ANSWERS)


def test_an_answer_with_any_entry_not_in_the_persons_words_is_read_by_the_rules():
    reply = json.loads(MODEL_REPLY)
    reply["medicines"][0]["text"] = "Metformin XR 1,000 mg"  # a word the person never wrote
    entries, by = rd.model_read(_AI(json.dumps(reply)), ANSWERS, list(ANSWERS), user_id="u_x")
    assert by["medications"] == "rules" and by["conditions"] == "model"
    assert "Metformin XR 1,000 mg" not in json.dumps(entries)
    with pytest.raises(rd.AIUnavailable):
        rd.model_read(_AI("I could not do that."), ANSWERS, list(ANSWERS), user_id="u_x")


# ------------------------------------------------------------- the routes
def test_review_entries_come_from_the_local_model_once_and_start_ticked(h):
    ac = h.login("member")  # every consent, ai_processing included
    h.fake_ai.add_script(MODEL_REPLY, purpose=rd.PURPOSE)
    walk(ac, ANSWERS)
    got = progress(ac)
    assert got["ai"] is True
    drafts = got["drafts"]
    assert [(d["kind"], d["text"], d["ticked"]) for d in drafts] == [
        ("medicine", "Metformin 1,000 mg twice a day", True), ("medicine", "Vitamin D 2,000 IU", True),
        ("allergy", "penicillin", True), ("problem", "high blood pressure", True),
        ("problem", "Hand, foot and mouth disease", True), ("visit", "Knee surgery", True),
        ("visit", "an MRI of my back", True)]
    assert [(d["year"], d["date"]) for d in drafts if d["kind"] == "visit"] == [("2019", None), (None, None)]
    # the read is kept: a reload (or a second window) gets the same entries, no second call
    assert progress(ac)["drafts"] == drafts
    assert len(reads(h)) == 1
    # an allergy saves to Records as an allergy
    r = ac.post("/api/records/items", json={"kind": "allergy", "display": "penicillin"})
    assert r.status_code == 200, r.text


def test_without_ai_processing_no_model_is_asked_and_the_page_is_told(h):
    ac = h.login("member", consents=("store",))
    walk(ac, ANSWERS)
    got = progress(ac)
    assert got["ai"] is False and reads(h) == []
    assert got["drafts"] and all(d["ticked"] is False and d["read_by"] == "rules" for d in got["drafts"])
    assert "Metformin 1,000 mg twice a day" in [d["text"] for d in got["drafts"]]


def test_a_failed_model_read_falls_back_and_is_tried_again_until_something_is_decided(h):
    ac = h.login("member")
    h.fake_ai.add_script("", fail=True, purpose=rd.PURPOSE)
    walk(ac, ANSWERS)
    first = progress(ac)["drafts"]
    assert all(d["read_by"] == "rules" for d in first)
    h.fake_ai.add_script(MODEL_REPLY, purpose=rd.PURPOSE)
    second = progress(ac)["drafts"]
    assert all(d["read_by"] == "model" for d in second) and len(reads(h)) == 2
    # once an entry is kept, the read stays as it is
    r = ac.post("/api/onboard/drafts", json={"claim": [second[0]["id"]]})
    assert r.json()["data"]["claimed"] == [second[0]["id"]]
    assert progress(ac)["drafts"][0]["decision"] == "kept" and len(reads(h)) == 2


def test_two_windows_never_save_one_entry_twice(h):
    ac = h.login("member")
    h.fake_ai.add_script(MODEL_REPLY, purpose=rd.PURPOSE)
    walk(ac, ANSWERS)
    tab1 = progress(ac)["drafts"]
    tab2 = progress(ac)["drafts"]
    ids = [d["id"] for d in tab1]
    r1 = ac.post("/api/onboard/drafts", json={"claim": ids}).json()["data"]
    assert r1["claimed"] == ids and r1["already"] == [] and r1["stale"] == []
    r2 = ac.post("/api/onboard/drafts", json={"claim": [d["id"] for d in tab2]}).json()["data"]
    assert r2["claimed"] == [] and r2["already"] == ids
    # a card save that failed gives its claim back, so it is offered again
    r3 = ac.post("/api/onboard/drafts", json={"release": [ids[0]]}).json()["data"]
    assert r3["released"] == [ids[0]]
    assert progress(ac)["drafts"][0]["decision"] is None
    # an id that is not in the current list is not claimed
    r4 = ac.post("/api/onboard/drafts", json={"claim": ["medicine-000000000000"]}).json()["data"]
    assert r4["stale"] == ["medicine-000000000000"] and r4["claimed"] == []
    for bad in ({"claim": []}, {"claim": ["x"]}, {"claim": "x"}, {"claim": [1]}, {"release": []}):
        assert ac.post("/api/onboard/drafts", json=bad).status_code == 400, bad


def test_a_long_answer_is_kept_whole(h):
    ac = h.login("member", consents=("store",))
    long = ", ".join(f"Testmed{i} {i} mg taken with food in the morning" for i in range(1, 80))
    assert len(long) > 3000
    walk(ac, {"medications": long})
    got = progress(ac)
    assert got["said"]["medications"] == long
    assert len([d for d in got["drafts"] if d["kind"] == "medicine"]) == 79


def test_every_decision_is_remembered():
    assert ov.MAX_DECISIONS >= 1000
