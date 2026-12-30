"""The chat helper, fix round E41 (bug hunt of 24 November 2026): the record
check, the tools, saved chats and support. Every value here is invented."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from balm import lanes
from balm.core import crypto, db
from balm.lanes.helper import check, engine, store
from balm.testing import make_harness


@pytest.fixture()
def h():
    harness = make_harness(lanes=lanes.load_lanes())
    yield harness
    harness.close()


def script(h, *steps):
    for s in steps:
        h.fake_ai.add_script(s if isinstance(s, str) else json.dumps(s, ensure_ascii=False), purpose=engine.PURPOSE)


def chat(ac, text, history=(), thread_id=None, stream=False, headers=None):
    body = {"messages": list(history) + [{"role": "user", "content": text}]}
    if thread_id:
        body["thread_id"] = thread_id
    hdrs = dict(headers or {})
    if stream:
        hdrs["Accept"] = "application/x-ndjson"
    return ac.post("/api/helper/chat", json=body, headers=hdrs)


def helper_calls(h):
    return [c for c in h.fake_ai.calls if c.get("method") == "chat" and c.get("purpose") == engine.PURPOSE]


def add_lab(ac, rid, name, value, unit, rng, day, flag="H", filename=None):
    """An invented lab value straight into the person's Labs, one report (its
    payload as the pipeline writes it)."""
    from balm.lanes.labs.engine import store as labs
    from balm.lanes.labs.engine.agree import single_voter_rows
    from balm.lanes.labs.engine.rows import Row
    uid = ac.user["id"]
    uk = crypto.keyring.for_user(uid)
    con = db.get_db()
    labs.save_report(con, uk, uid, rid, source_kind="pdf", status="done", job_id=None,
                     payload={"filename": filename or f"{rid}.pdf", "n_facts": 1, "n_needs_confirm": 0})
    labs.save_facts(con, uk, uid, rid, single_voter_rows(
        [Row(name_raw=name, value_raw=value, unit_raw=unit, range_raw=rng, flag_raw=flag, collected=day)],
        sex=None, age_years=None))


def add_series(ac, rid, name, unit, rng, values):
    from balm.lanes.labs.engine import store as labs
    from balm.lanes.labs.engine.agree import single_voter_rows
    from balm.lanes.labs.engine.rows import Row
    uid = ac.user["id"]
    uk = crypto.keyring.for_user(uid)
    con = db.get_db()
    labs.save_report(con, uk, uid, rid, source_kind="csv", status="done", job_id=None, payload={"filename": "meter.csv"})
    rows = [Row(name_raw=name, value_raw=v, unit_raw=unit, range_raw=rng, flag_raw=None, collected=d) for d, v in values]
    labs.save_facts(con, uk, uid, rid, single_voter_rows(rows, sex=None, age_years=None))


def rc_for(h, ac):
    from balm.core.web import RequestContext
    return RequestContext(None, settings=h.settings, app=h.app,
                          user=SimpleNamespace(id=ac.user["id"], email="", display_name="", role="member"))


def book_of(text, title="Hemoglobin A1c", date="2026-10-01"):
    b = check.SourceBook()
    b.add(card="labs", title=title, date=date, text=text, href="/app/labs")
    return b


A1C = "Hemoglobin A1c 7.4 % range 4.0-5.6 H 2026-10-01"
LDL = "Cholesterol in LDL 172 mg/dL range <100 H 2026-10-14"


# ------------------------------------------------------- 1. the sentences checked
def test_a_key_written_after_the_full_stop_checks_the_sentence_before_it():
    b = book_of(A1C)
    for reply, kept in (("Your A1c was 9.9% on Oct 1, 2026. [S1] That is well above target.", "That is well above target."),
                        ("Your A1c was 9.9% on March 3, 2025. [S1] Keep walking.", "Keep walking."),
                        ("- Your A1c was 9.9%. [S1]", ""),
                        ("Your A1c was 9.9%. [S1, S1] Keep walking.", "Keep walking.")):
        failures, keyed = check.verify(reply, b)
        assert keyed == 1 and len(failures) == 1, reply
        assert "9.9" in failures[0]["why"] and "9.9" in failures[0]["sentence"], reply
        assert check.drop(reply, failures) == kept, reply
    assert check.verify("Your A1c was 7.4% on Oct 1, 2026. [S1] Keep walking.", b) == ([], 1)


def test_a_key_on_a_line_of_its_own_belongs_to_the_sentence_before_it():
    b = book_of(A1C)
    reply = "Your A1c was 9.9%.\n[S1]\n\nKeep walking."
    failures, keyed = check.verify(reply, b)
    assert keyed == 1 and [f["sentence"] for f in failures] == ["Your A1c was 9.9%."]
    assert check.drop(reply, failures) == "Keep walking."


def test_an_abbreviation_does_not_cut_a_sentence_in_two():
    b = book_of("Cholesterol in LDL 130 mg/dL range <100 H 2026-10-03", title="LDL", date="2026-10-03")
    wrong = "Your LDL was 190 mg/dL on Oct. 3, 2026 [S1]."
    failures, keyed = check.verify(wrong, b)
    assert keyed == 1 and len(failures) == 1 and "190" in failures[0]["why"] and "the number 3 " not in failures[0]["why"]
    assert "190" not in check.drop(wrong, failures)
    assert check.verify("Your LDL was 130 mg/dL on Oct. 3, 2026 [S1].", b) == ([], 1)
    per_doctor = "Your A1c was 9.9% per Dr. Lee [S1]. Keep walking."
    failures, _ = check.verify(per_doctor, book_of(A1C))
    assert len(failures) == 1 and check.drop(per_doctor, failures) == "Keep walking."
    # an ordinary sentence end is still one
    assert check.verify("Your LDL was 130 mg/dL [S1]. Walk daily.", b) == ([], 1)


def test_a_wrong_value_with_the_key_after_the_stop_is_corrected_or_left_out_through_the_route(h):
    ac = h.login("member")
    add_lab(ac, "r_a1c", "Hemoglobin A1c", "7.4", "%", "4.0-5.6", "2026-10-01")
    wrong = {"reply": "Your A1c was 9.9% on Oct 1, 2026. [S1] That is well above target."}
    script(h, {"tool": "my_labs", "args": {"test": "A1c"}}, wrong, wrong)
    out = chat(ac, "How is my A1c?").json()["data"]
    assert "9.9" not in out["reply"] and "That is well above target." in out["reply"]
    assert out["checked"] == {"statements": 1, "corrected": True, "dropped": 1}


def test_earlier_keys_are_not_sent_back_to_the_model_and_the_prompt_says_keys_are_per_turn(h):
    ac = h.login("member")
    add_lab(ac, "r_a1c", "Hemoglobin A1c", "7.4", "%", "4.0-5.6", "2026-10-01")
    script(h, {"tool": "my_labs", "args": {"test": "A1c"}}, {"reply": "Your A1c was 7.4% on Oct 1, 2026 [S1]."})
    t1 = chat(ac, "How is my A1c?").json()["data"]
    assert t1["checked"]["dropped"] == 0 and "[S1]" in t1["reply"]
    script(h, {"reply": "Yes, a common target is under 7%."})
    hist = [{"role": "user", "content": "How is my A1c?"}, {"role": "assistant", "content": t1["reply"]}]
    chat(ac, "Is that high?", hist, thread_id=t1["thread_id"])
    sent = helper_calls(h)[-1]["messages"]
    assert [m["content"] for m in sent if m["role"] == "assistant"] == ["Your A1c was 7.4% on Oct 1, 2026."]
    assert "every turn" in sent[0]["content"]
    # the saved chat keeps the reply as it was shown, key and all
    saved = ac.get(f"/api/helper/threads/{t1['thread_id']}").json()["data"]["messages"]
    assert saved[1]["content"] == t1["reply"]


# ------------------------------------------------------- 5. other languages
@pytest.mark.parametrize("text", [
    "Tu LDL fue de 172 mg/dL el 14 de octubre de 2026 [S1].",
    "Tu último colesterol LDL fue de 172 mg/dL, el 14 de octubre de 2026 [S1].",
    "Tu LDL fue de 172 mg/dL el 14 de octubre [S1].",
    "Your LDL was 172 mg/dL on the 14th of October [S1].",
    "Votre LDL était de 172 mg/dL le 14 octobre 2026 [S1].",
    "Ihr LDL lag am 14. Oktober 2026 bei 172 mg/dL [S1].",
    "Il tuo LDL era 172 mg/dL il 14 ottobre 2026 [S1].",
    "O seu LDL foi de 172 mg/dL em 14 de outubro de 2026 [S1].",
    "Tu LDL fue de 172 mg/dL en octubre de 2026 [S1].",
    "Tu LDL fue de 172 mg/dL el 14/10/2026 [S1].",
    "Ihr LDL lag am 14.10.2026 bei 172 mg/dL [S1].",
])
def test_a_true_statement_in_another_language_or_date_form_passes(text):
    assert check.verify(text, book_of(LDL, title="Cholesterol in LDL", date="2026-10-14")) == ([], 1)


@pytest.mark.parametrize("text, why", [
    ("Tu LDL fue de 172 mg/dL el 15 de octubre de 2026 [S1].", "the date 2026-10-15"),
    ("Tu LDL fue de 172 mg/dL el 15 de octubre [S1].", "the date 10-15"),
    ("Votre LDL était de 172 mg/dL le 14 novembre 2026 [S1].", "the date 2026-11-14"),
    ("Tu LDL fue de 172 mg/dL el 15/10/2026 [S1].", "the date 2026-10-15"),
    ("Ihr LDL lag am 15. Oktober 2026 bei 172 mg/dL [S1].", "the date 2026-10-15"),
    ("Ihr LDL lag am 15.10.2026 bei 172 mg/dL [S1].", "the date 2026-10-15"),
    ("Tu LDL fue de 182 mg/dL el 14 de octubre de 2026 [S1].", "the number 182"),
])
def test_a_wrong_date_or_value_in_another_language_still_fails(text, why):
    failures, _ = check.verify(text, book_of(LDL, title="Cholesterol in LDL", date="2026-10-14"))
    assert len(failures) == 1 and why in failures[0]["why"], failures


def test_a_sentence_that_opens_with_an_inverted_mark_or_an_accented_capital_is_its_own():
    b = book_of(LDL, title="Cholesterol in LDL", date="2026-10-14")
    glued = "Tu LDL fue de 172 mg/dL [S1]. ¿Sabías que caminar 30 minutos al día ayuda? Come más avena."
    assert check.verify(glued, b) == ([], 1)
    wrong = "Tu LDL fue de 182 mg/dL [S1]. ¡Camina 30 minutos al día! Él te ayudará."
    failures, _ = check.verify(wrong, b)
    assert check.drop(wrong, failures) == "¡Camina 30 minutos al día! Él te ayudará."
    accented = "Ihr LDL lag bei 182 mg/dL [S1]. Übung hilft 30 Minuten am Tag."
    failures, _ = check.verify(accented, b)
    assert check.drop(accented, failures) == "Übung hilft 30 Minuten am Tag."


def test_a_correct_spanish_answer_keeps_its_record_statement_through_the_route(h):
    ac = h.login("member")
    add_lab(ac, "r_ldl", "LDL Cholesterol", "172", "mg/dL", "<100", "2026-10-14")
    spanish = {"reply": "Tu último colesterol LDL fue de 172 mg/dL, el 14 de octubre de 2026 [S1]. "
                        "Para bajarlo, come avena y legumbres."}
    script(h, {"tool": "my_labs", "args": {"test": "LDL"}}, spanish)
    out = chat(ac, "¿Cuál fue mi último resultado de colesterol LDL?").json()["data"]
    assert out["reply"] == spanish["reply"]
    assert out["checked"] == {"statements": 1, "corrected": False, "dropped": 0}
    assert [s["key"] for s in out["sources"] if s["type"] == "record"] == ["S1"]


# ------------------------------------------------------- 6. decimal commas
@pytest.mark.parametrize("text", [
    "Votre dernière HbA1c était de 7,2 % [S1].",
    "Tu HbA1c fue de 7,2 % [S1].",
    "Ihr HbA1c lag bei 7,2 % [S1].",
    "La sua HbA1c era 7,2 % [S1].",
    "Sua HbA1c foi de 7,2% [S1].",
    "Your A1c was 7.2% [S1].",
])
def test_a_decimal_comma_is_read_as_one_number(text):
    assert check.verify(text, book_of("Hemoglobin A1c 7.2 % range 4.0-5.6 H 2026-10-14")) == ([], 1)


def test_a_decimal_comma_does_not_let_a_wrong_value_or_a_thousands_group_through():
    b = book_of("Hemoglobin A1c 7.2 % range 4.0-5.6 H 2026-10-14")
    failures, _ = check.verify("Votre HbA1c était de 7,9 % [S1].", b)
    assert [f["why"] for f in failures] == ["the number 7.9 is not in S1"]
    platelets = book_of("Platelets 1,250 x10^3/uL 2026-10-14", title="Platelets")
    assert check.verify("Your platelets were 1,250 [S1].", platelets) == ([], 1)
    assert check.verify("Your platelets were 1,25 [S1].", platelets)[0]
    # a source written with a decimal comma reads the same way
    assert check.verify("Your A1c was 7.2% [S1].", book_of("Hemoglobin A1c 7,2 % 2026-10-14")) == ([], 1)


def test_a_correct_french_answer_keeps_its_record_statement_through_the_route(h):
    ac = h.login("member")
    add_lab(ac, "r_a1c", "Hemoglobin A1c", "7.2", "%", "4.0-5.6", "2026-10-14")
    french = {"reply": "Votre dernière HbA1c était de 7,2 % [S1]. Elle est au-dessus de l'objectif habituel."}
    script(h, {"tool": "my_labs", "args": {"test": "HbA1c"}}, french)
    out = chat(ac, "Quelle était ma dernière HbA1c ?").json()["data"]
    assert out["reply"] == french["reply"] and out["checked"]["dropped"] == 0
    assert [s["key"] for s in out["sources"] if s["type"] == "record"] == ["S1"]


# ------------------------------------------------------- 2. someone else's records
def test_a_keyed_sentence_about_someone_else_fails_unless_its_source_names_them():
    b = book_of(A1C)
    failures, _ = check.verify("Your wife's A1c was 7.4% on Oct 1, 2026 [S1].", b)
    assert len(failures) == 1 and "someone else (wife)" in failures[0]["why"]
    # what the person said about someone else is not carried by their own records
    others = check.others_in([{"role": "user", "content": "What were my wife's latest labs?"}])
    failures, _ = check.verify("Her A1c was 7.4% on Oct 1, 2026 [S1].", b, others=others)
    assert len(failures) == 1 and "someone else (her)" in failures[0]["why"]
    others = check.others_in([{"role": "user", "content": "How is Maria's A1c doing?"}])
    failures, _ = check.verify("Maria's A1c was 7.4% [S1].", b, others=others)
    assert len(failures) == 1 and "someone else (Maria)" in failures[0]["why"]
    # the person's own statements are untouched, and so is a family history entry
    assert check.verify("Your A1c was 7.4% on Oct 1, 2026 [S1].", b, others=others) == ([], 1)
    family = book_of("Family history: mother, type 2 diabetes", title="Family history", date="")
    mine = check.others_in([{"role": "user", "content": "My mother had diabetes. Does that matter for me?"}])
    assert check.verify("Your mother had type 2 diabetes [S1].", family, others=mine) == ([], 1)
    assert check.verify("She had type 2 diabetes [S1].", family, others=mine) == ([], 1)
    assert check.verify("Her A1c was 7.4% [S1].", b) == ([], 1), "no one else was named: a pronoun is not read"
    assert "someone else" in check.correction(check.verify("Your wife's A1c was 7.4% [S1].", b)[0])


def test_asked_about_someone_else_the_helper_never_passes_off_the_persons_own_records(h):
    ac = h.login("member")
    add_lab(ac, "r_a1c", "Hemoglobin A1c", "7.4", "%", "4.0-5.6", "2026-10-01")
    theirs = {"reply": "Her latest A1c was 7.4% on Oct 1, 2026 [S1]. That is above target."}
    script(h, {"tool": "my_labs", "args": {"test": "A1c"}}, theirs, theirs)
    out = chat(ac, "What were my wife's latest labs?").json()["data"]
    assert "7.4" not in out["reply"] and out["checked"]["dropped"] == 1
    system = helper_calls(h)[0]["messages"][0]["content"]
    assert "I can only see your own account" in system and "Care team" in system
    assert "someone else" in helper_calls(h)[-1]["messages"][-1]["content"]


# ------------------------------------------------------- 3. the literature query
def test_the_literature_query_carries_only_fixed_medical_topic_words(h):
    from balm.lanes.litteam import privacy
    ac = h.login("member")
    q = "Test Member One born 1961-04-02 MRN 0042-7781 A1c 7.4 on metformin 1000 mg, 12 Example Street"
    script(h, {"tool": "search_literature", "args": {"query": q}}, {"reply": "Papers say walking helps."})
    out = chat(ac, "What helps my sugar?").json()["data"]
    sent = h.fake_lit.calls[-1]["query"]
    for bit in ("Member", "1961", "0042", "7781", "Example", "Street", "1000", "7.4"):
        assert bit not in sent, sent
    assert sent and all(t in privacy.vocabulary() for t in sent.split("; ")), sent
    assert out["steps"][0]["summary"] == f"searched the medical literature for “{sent}”"
    told = helper_calls(h)[1]["messages"][-1]["content"]
    assert sent in told and "Member" not in told


def test_a_literature_query_that_names_no_medical_topic_is_not_searched(h):
    ac = h.login("member")
    script(h, {"tool": "search_literature", "args": {"query": "my name is Test Member One, 12 Example Street"}},
           {"reply": "I could not search for that."})
    out = chat(ac, "Find papers about me").json()["data"]
    assert h.fake_lit.calls == []
    told = helper_calls(h)[1]["messages"][-1]["content"]
    assert "not searched" in told and "Example Street" not in told
    assert [s["type"] for s in out["sources"]] == []


# ------------------------------------------------------- 4. one connection per turn thread
def test_streamed_turns_do_not_leave_a_database_connection_each(h):
    import os
    ac = h.login("member")
    script(h, {"reply": "Hi."})
    assert '"type": "done"' in chat(ac, "Hello", stream=True).text
    conns0, fds0 = len(db._ALL), len(os.listdir("/dev/fd"))
    for i in range(30):
        script(h, {"reply": f"Answer {i}."})
        r = chat(ac, f"Question {i}", stream=True)
        assert r.status_code == 200 and '"type": "done"' in r.text
    conns1, fds1 = len(db._ALL), len(os.listdir("/dev/fd"))
    assert conns1 - conns0 <= 2, (conns0, conns1)
    assert fds1 - fds0 <= 4, (fds0, fds1)
    # and a streamed turn still frees the person's slot, ends with the answer and is saved
    script(h, {"tool": "my_status", "args": {}}, {"reply": "All fine."})
    events = [json.loads(x) for x in chat(ac, "Is all fine?", stream=True).text.strip().split("\n")]
    assert events[-1]["type"] == "done" and events[-1]["saved"] is True


# ------------------------------------------------------- 8. a long lab series
def test_a_long_lab_series_goes_to_the_model_newest_first_whole_and_says_what_was_left_out(h):
    import datetime as dt
    ac = h.login("member")
    start = dt.date(2025, 1, 1)
    values = [((start + dt.timedelta(days=i)).isoformat(), str(90 + i % 40)) for i in range(330)]
    values[-1] = (values[-1][0], "212")
    add_series(ac, "r_glu", "Glucose", "mg/dL", "70-99", values)
    script(h, {"tool": "my_labs", "args": {"test": "glucose"}}, {"reply": "Your newest glucose was 212 mg/dL [S1]."})
    out = chat(ac, "What was my latest glucose?").json()["data"]
    tool_msg = helper_calls(h)[1]["messages"][-1]["content"]
    payload = json.loads(tool_msg.split("\n", 1)[1])
    assert len(tool_msg) <= engine.TOOL_RESULT_CHARS + 100
    rows = payload["values"]
    assert rows[0]["date"] == "2025-11-26" and rows[0]["value"] == "212" and rows[0]["key"] == "S1"
    assert [r["date"] for r in rows] == sorted((r["date"] for r in rows), reverse=True)
    assert payload["order"] == "newest first" and payload["left_out"] == 330 - len(rows) > 0
    assert out["checked"] == {"statements": 1, "corrected": False, "dropped": 0}
    # a key is handed out only for a value the model was shown
    assert "S1" in out["reply"] and [s["key"] for s in out["sources"] if s["type"] == "record"] == ["S1"]


def test_a_short_lab_series_is_sent_whole_with_nothing_left_out(h):
    ac = h.login("member")
    add_series(ac, "r_glu", "Glucose", "mg/dL", "70-99", [("2026-01-02", "95"), ("2026-03-04", "101")])
    script(h, {"tool": "my_labs", "args": {"test": "glucose"}}, {"reply": "ok"})
    chat(ac, "My glucose?")
    payload = json.loads(helper_calls(h)[1]["messages"][-1]["content"].split("\n", 1)[1])
    assert [r["value"] for r in payload["values"]] == ["101", "95"] and payload["left_out"] == 0


# ------------------------------------------------------- 9/11. reading across the cards needs swarm
def test_reading_across_the_cards_needs_the_swarm_permission_as_ask_does(h):
    ac = h.login("member", consents=("store", "ai_processing", "literature"))
    assert ac.post("/api/meds/meds", json={"name": "Synthetimab 40 mg"}).status_code == 200
    assert ac.post("/api/ask/questions", json={"question": "What medicines do I take?"}).status_code == 409
    script(h, {"tool": "search_my_records", "args": {"query": "medicines"}}, {"reply": "I cannot look across your cards."})
    out = chat(ac, "What medicines do I take?").json()["data"]
    told = helper_calls(h)[1]["messages"][-1]["content"]
    assert "Synthetimab" not in told and "Swarm" in told
    assert out["steps"][0]["tool"] == "search_my_records"
    # with the permission, it reads them
    assert ac.put("/api/account/consents", json={"consents": {"swarm": True}}).status_code == 200
    script(h, {"tool": "search_my_records", "args": {"query": "Synthetimab"}}, {"reply": "You take it."})
    chat(ac, "What medicines do I take?")
    assert "Synthetimab 40 mg" in helper_calls(h)[-1]["messages"][-1]["content"]


# ------------------------------------------------------- 7/16/25. what the prompt says
def test_the_prompt_says_how_each_card_works_and_what_the_helper_cannot_do(h):
    ac = h.login("member")
    script(h, {"reply": "Open Medications and press Add medication."})
    chat(ac, "How do I add a medicine?")
    system = helper_calls(h)[0]["messages"][0]["content"]
    for words in ("Add medication", "Stop taking", "Upload a lab report", "Save correction", "Try again",
                  "Add an item", "Not right", "Add visit", "Export my data"):
        assert words in system, words
    assert "a single value cannot be deleted" in system
    for words in ("cannot search the web", "Talk to a person", "only the six tools"):
        assert words in system, words
    assert "shows them a button that opens that page" in system
    assert "newest first" in system and "Swarm" in system


def test_a_card_this_server_does_not_have_gets_no_how_to():
    pages = {"/home": "home", "/app/labs": "Labs: lab results"}
    system = engine.system_prompt(pages, {}, "2026-11-24", "UTC")
    assert "Upload a lab report" in system and "Add medication" not in system


# ------------------------------------------------------- 19. the person's time zone
def test_upload_times_are_given_in_the_persons_own_time_zone(h):
    ac = h.login("member")
    add_lab(ac, "r_tz", "Hemoglobin A1c", "7.4", "%", "4.0-5.6", "2026-11-24")
    con = db.get_db()
    with db.tx(con):
        con.execute("UPDATE labs_reports SET created=? WHERE id=?", ("2026-11-25T02:15:00+00:00", "r_tz"))
    script(h, {"tool": "my_status", "args": {}}, {"reply": "You uploaded it on the evening of Nov 24."})
    chat(ac, "When did I upload my labs?", headers={"X-BALM-TZ": "America/New_York"})
    calls = helper_calls(h)
    assert "America/New_York" in calls[0]["messages"][0]["content"]
    status = json.loads(calls[1]["messages"][-1]["content"].split("\n", 1)[1])
    rep = [r for r in status["lab_reports"] if r["id"] == "r_tz"][0]
    assert rep["uploaded"] == "2026-11-24 21:15"


# ------------------------------------------------------- 10. a long chat keeps its start
PAGE_HISTORY = 40   # static/shell/helper.js MAX_HISTORY: what the page sends back


def page_send(ac, msgs, tid, text):
    """What helper.js send() does: push the message, send the last 40, keep the reply."""
    msgs.append({"role": "user", "content": text})
    body = {"messages": msgs[-PAGE_HISTORY:]}
    if tid:
        body["thread_id"] = tid
    d = ac.post("/api/helper/chat", json=body).json()["data"]
    msgs.append({"role": "assistant", "content": d["reply"]})
    return d


def test_a_long_chat_keeps_its_start_and_its_links_when_saved(h):
    ac = h.login("member")
    msgs = []
    script(h, {"tool": "my_status", "args": {}}, {"reply": "Your uploads look fine."})
    tid = page_send(ac, msgs, None, "Question 1: is everything ok?")["thread_id"]
    for i in range(2, 26):
        script(h, {"reply": f"Answer {i}."})
        assert page_send(ac, msgs, tid, f"Question {i}?")["thread_id"] == tid
    saved = ac.get(f"/api/helper/threads/{tid}").json()["data"]["messages"]
    assert len(saved) == 50 and [m["content"] for m in saved] == [m["content"] for m in msgs]
    assert saved[1]["steps"] and saved[1]["steps"][0]["tool"] == "my_status", "an early reply keeps its steps"


def test_a_page_that_missed_a_save_is_merged_where_the_saved_chat_ends(h):
    ac = h.login("member")
    msgs = []
    script(h, {"reply": "One."})
    tid = page_send(ac, msgs, None, "First")["thread_id"]
    # an exchange the server did not save (store was off for that turn)
    assert ac.put("/api/account/consents", json={"consents": {"store": False}}).status_code == 200
    script(h, {"reply": "Two."})
    page_send(ac, msgs, tid, "Second")
    assert ac.put("/api/account/consents", json={"consents": {"store": True}}).status_code == 200
    script(h, {"reply": "Three."})
    page_send(ac, msgs, tid, "Third")
    saved = ac.get(f"/api/helper/threads/{tid}").json()["data"]["messages"]
    assert [m["content"] for m in saved] == ["First", "One.", "Second", "Two.", "Third", "Three."]


def test_words_from_another_chat_never_replace_a_saved_chat(h):
    ac = h.login("member")
    script(h, {"reply": "ok"}, {"reply": "ok"}, {"reply": "ok"})
    a = chat(ac, "A: about my knee").json()["data"]["thread_id"]
    chat(ac, "B: about my sleep")
    out = chat(ac, "B: what about naps?", [{"role": "user", "content": "B: about my sleep"},
                                           {"role": "assistant", "content": "ok"}], thread_id=a).json()["data"]
    got = ac.get(f"/api/helper/threads/{a}").json()["data"]
    assert [m["content"] for m in got["messages"]] == ["A: about my knee", "ok"]
    assert out["saved"] is True and out["thread_id"] not in (a, None)


# ------------------------------------------------------- 12. store withdrawn
def test_saved_chats_stay_listed_open_deletable_and_exported_with_store_withdrawn(h):
    from balm.lanes.helper.routes import account_export
    ac = h.login("member")
    script(h, {"reply": "Hello."})
    tid = chat(ac, "Words I typed").json()["data"]["thread_id"]
    assert ac.put("/api/account/consents", json={"consents": {"store": False}}).status_code == 200
    listed = ac.get("/api/helper/threads").json()["data"]
    assert listed["saving"] is False and [t["id"] for t in listed["threads"]] == [tid]
    assert ac.get(f"/api/helper/threads/{tid}").status_code == 200
    text = account_export(rc_for(h, ac))["chats.txt"].decode()
    assert "You: Words I typed" in text and "No chats saved." not in text
    # nothing new is saved meanwhile
    script(h, {"reply": "Not kept."})
    assert chat(ac, "Another question").json()["data"]["saved"] is False
    assert ac.delete(f"/api/helper/threads/{tid}").status_code == 200
    assert ac.get("/api/helper/threads").json()["data"]["threads"] == []


# ------------------------------------------------------- 13. a chat deleted while it is answered
def test_a_chat_deleted_while_its_answer_is_on_the_way_does_not_come_back(h):
    import threading
    ac = h.login("member")
    script(h, {"reply": "Hello."})
    first = chat(ac, "My private question").json()["data"]
    tid = first["thread_id"]
    gate, entered = threading.Event(), threading.Event()
    real_chat = h.fake_ai.chat

    def slow_chat(messages, **kw):
        entered.set()
        gate.wait(10)
        return real_chat(messages, **kw)
    h.fake_ai.chat = slow_chat
    script(h, {"reply": "Second answer."})
    out = {}
    hist = [{"role": "user", "content": "My private question"}, {"role": "assistant", "content": first["reply"]}]
    t = threading.Thread(target=lambda: out.setdefault("r", chat(ac, "And a follow-up", hist, thread_id=tid)))
    t.start()
    assert entered.wait(10)
    assert ac.delete(f"/api/helper/threads/{tid}").status_code == 200
    gate.set()
    t.join(10)
    d = out["r"].json()["data"]
    assert d["reply"] == "Second answer." and d["saved"] is False and d["thread_id"] is None
    assert ac.get("/api/helper/threads").json()["data"]["threads"] == []
    assert db.get_db().execute("SELECT COUNT(*) FROM helper_threads WHERE user_id=?",
                               (ac.user["id"],)).fetchone()[0] == 0


def test_a_save_to_a_chat_that_is_gone_is_refused_by_the_store(h):
    ac = h.login("member")
    uid = ac.user["id"]
    t = store.Threads(uid, db.get_db(), crypto.keyring.for_user(uid))
    tid = t.save(None, [{"role": "user", "content": "x"}, {"role": "assistant", "content": "y"}])
    t.delete(tid)
    with pytest.raises(store.NotFound):
        t.save(tid, [{"role": "user", "content": "x"}, {"role": "assistant", "content": "y"}])
    assert t.list() == []


# ------------------------------------------------------- 21. more than 200 chats
def test_every_saved_chat_is_exported_and_the_list_pages_past_200(h):
    from balm.lanes.helper.routes import account_export
    ac = h.login("member")
    uid = ac.user["id"]
    t = store.Threads(uid, db.get_db(), crypto.keyring.for_user(uid))
    for i in range(205):
        t.save(None, [{"role": "user", "content": f"Chat number {i}"}, {"role": "assistant", "content": "ok"}])
    first = ac.get("/api/helper/threads").json()["data"]
    assert len(first["threads"]) == store.LIST_CAP and first["more"] is True
    rest = ac.get(f"/api/helper/threads?offset={store.LIST_CAP}").json()["data"]
    assert len(rest["threads"]) == 5 and rest["more"] is False
    assert not {x["id"] for x in first["threads"]} & {x["id"] for x in rest["threads"]}
    text = account_export(rc_for(h, ac))["chats.txt"].decode()
    assert sum(1 for i in range(205) if f"You: Chat number {i}\n" in text) == 205
    assert ac.get("/api/helper/threads?offset=x").status_code == 400


# ------------------------------------------------------- 20. support in the member's own history
def test_an_admin_reading_and_answering_a_request_is_in_the_members_access_history(h):
    m = h.login("member")
    sid = m.post("/api/helper/support", json={"text": "SYNTHETIC help please", "include_chat": True,
                                              "messages": [{"role": "user", "content": "SYNTHETIC my A1c is 7.4"}]}
                 ).json()["data"]["id"]
    admin = h.admin()
    assert admin.get("/api/helper/support/inbox").status_code == 200
    assert admin.post(f"/api/helper/support/{sid}/reply", json={"text": "SYNTHETIC answer"}).status_code == 200
    rows = db.get_db().execute("SELECT action, actor_id, subject_user_id FROM audit_log WHERE action IN"
                               " ('helper.support_inbox', 'helper.support_reply') ORDER BY seq").fetchall()
    assert [(r["action"], r["actor_id"], r["subject_user_id"]) for r in rows] == [
        ("helper.support_inbox", admin.user["id"], m.user["id"]),
        ("helper.support_reply", admin.user["id"], m.user["id"])]
    mine = m.get("/api/account/history?limit=200").json()["data"]
    actions = [it["action"] for e in mine["events"] for it in (e["items"] if e["type"] == "group" else [e])]
    assert "helper.support_inbox" in actions and "helper.support_reply" in actions
    # an empty inbox is still a read the admin made
    h2 = h.admin()
    db.get_db().execute("DELETE FROM helper_support")
    assert h2.get("/api/helper/support/inbox").status_code == 200
    last = db.get_db().execute("SELECT actor_id, subject_user_id FROM audit_log WHERE action='helper.support_inbox'"
                               " ORDER BY seq DESC LIMIT 1").fetchone()
    assert (last["actor_id"], last["subject_user_id"]) == (h2.user["id"], h2.user["id"])


# ------------------------------------------------------- 15. every support answer, and withdrawing a request
def test_every_support_answer_counts_until_it_has_been_shown(h):
    m = h.login("member")
    admin = h.admin()
    sid = m.post("/api/helper/support", json={"text": "SYNTHETIC my upload fails"}).json()["data"]["id"]
    admin.post(f"/api/helper/support/{sid}/reply", json={"text": "SYNTHETIC first answer"})
    admin.post(f"/api/helper/support/{sid}/reply", json={"text": "SYNTHETIC second answer"})
    mine = m.get("/api/helper/support").json()["data"]
    req = mine["requests"][0]
    assert mine["unread"] == 1 and req["unread"] is True and req["unseen"] == 2 and len(req["replies"]) == 2
    # the page showed the two replies it had; a third came meanwhile and stays unseen
    admin.post(f"/api/helper/support/{sid}/reply", json={"text": "SYNTHETIC third answer"})
    assert m.post("/api/helper/support/seen", json={"seen": {sid: 2}}).json()["data"]["marked"] == 1
    req = m.get("/api/helper/support").json()["data"]["requests"][0]
    assert req["unseen"] == 1 and req["unread"] is True
    assert m.post("/api/helper/support/seen", json={"seen": {sid: 3}}).status_code == 200
    req = m.get("/api/helper/support").json()["data"]["requests"][0]
    assert req["unseen"] == 0 and req["unread"] is False and len(req["replies"]) == 3, "the answers stay listed"
    for bad in ({"seen": "all"}, {"seen": {sid: -1}}, {"seen": {sid: "2"}}, {"other": 1}):
        assert m.post("/api/helper/support/seen", json=bad).status_code == 400, bad
    # someone else's request is not theirs to mark
    other = h.login("member")
    assert other.post("/api/helper/support/seen", json={"seen": {sid: 0}}).json()["data"]["marked"] == 0


def test_a_person_can_withdraw_their_own_support_request(h):
    m = h.login("member")
    admin = h.admin()
    sid = m.post("/api/helper/support", json={"text": "SYNTHETIC help", "include_chat": True,
                                              "messages": [{"role": "user", "content": "SYNTHETIC my words"}]}
                 ).json()["data"]["id"]
    other = h.login("member")
    assert other.delete(f"/api/helper/support/{sid}").status_code == 404
    assert m.delete(f"/api/helper/support/{sid}").status_code == 200
    assert m.get("/api/helper/support").json()["data"]["requests"] == []
    assert admin.get("/api/helper/support/inbox").json()["data"]["requests"] == []
    assert m.delete(f"/api/helper/support/{sid}").status_code == 404
    row = db.get_db().execute("SELECT actor_id, subject_user_id, target_id FROM audit_log"
                              " WHERE action='helper.support_delete'").fetchone()
    assert (row["actor_id"], row["subject_user_id"], row["target_id"]) == (m.user["id"], m.user["id"], sid)
    # no consent is needed to withdraw (ERRATA E29)
    m2 = h.login("member", consents=())
    sid2 = store.support_add(db.get_db(), m2.user["id"], text="x", page={}, chat=None)
    assert m2.delete(f"/api/helper/support/{sid2}").status_code == 200


# ------------------------------------------------------- 18. upload states in plain words, with keys
def test_my_status_says_what_happened_in_plain_words_and_its_statements_can_be_cited(h):
    from balm.lanes.labs.engine import store as labs
    ac = h.login("member")
    uid = ac.user["id"]
    labs.save_report(db.get_db(), crypto.keyring.for_user(uid), uid, "r_trend", source_kind="pdf",
                     status="needs_review", job_id=None,
                     payload={"error": "not_a_lab_report", "filename": "trend.pdf", "blob_id": "b"})
    add_lab(ac, "r_a1c", "Hemoglobin A1c", "7.4", "%", "4.0-5.6", "2026-10-01", filename="a1c.pdf")
    con = db.get_db()
    with db.tx(con):  # newest first: trend.pdf, then a1c.pdf
        con.execute("UPDATE labs_reports SET created='2026-11-24T10:00:00+00:00' WHERE id='r_trend'")
        con.execute("UPDATE labs_reports SET created='2026-11-20T10:00:00+00:00' WHERE id='r_a1c'")
    script(h, {"tool": "my_status", "args": {}},
           {"reply": "No lab results were found in trend.pdf, so nothing was added [S1]. "
                     "Your a1c.pdf was read: 1 result added [S2]. You can read trend.pdf again with the button."})
    out = chat(ac, "Why did my lab upload not work?").json()["data"]
    told = helper_calls(h)[1]["messages"][-1]["content"]
    status = json.loads(told.split("\n", 1)[1])
    by_file = {r["file"]: r for r in status["lab_reports"]}
    assert by_file["trend.pdf"]["what_happened"].startswith("No lab results were found in this file")
    assert by_file["trend.pdf"]["can_read_again"] is True and by_file["a1c.pdf"]["can_read_again"] is False
    assert by_file["a1c.pdf"]["what_happened"] == "Read: 1 result added."
    assert "not_a_lab_report" not in told and "needs_review" not in told
    assert {r["key"] for r in status["lab_reports"]} == {"S1", "S2"}
    assert out["checked"] == {"statements": 2, "corrected": False, "dropped": 0}
    assert [s["title"] for s in out["sources"] if s["type"] == "record"] == ["trend.pdf", "a1c.pdf"]


# ------------------------------------------------------- 4/11 (merged): a page gone before the stream starts
def _call_and_leave(app, ac, body: bytes):
    """A streamed request whose browser is gone before the body starts (uvicorn's
    ASGI spec 2.3: Starlette races the body against http.disconnect)."""
    import asyncio
    headers = [(b"host", b"testserver"), (b"cookie", f"__Host-balm_s={ac.sid}".encode()),
               (b"x-balm-csrf", ac.csrf.encode()), (b"origin", b"http://testserver"),
               (b"content-type", b"application/json"), (b"accept", b"application/x-ndjson"),
               (b"content-length", str(len(body)).encode())]
    scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"}, "http_version": "1.1",
             "method": "POST", "scheme": "http", "path": "/api/helper/chat", "raw_path": b"/api/helper/chat",
             "query_string": b"", "root_path": "", "headers": headers,
             "client": ("127.0.0.1", 50000), "server": ("testserver", 80), "state": {}}
    first = {"done": False}

    async def receive():
        if not first["done"]:
            first["done"] = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    async def send(message):
        pass

    asyncio.run(app(scope, receive, send))


def test_a_page_gone_before_the_stream_starts_does_not_leave_the_person_busy(h):
    import time
    from balm.lanes.helper import routes as helper_routes
    ac = h.login("member")
    uid = ac.user["id"]
    script(h, {"reply": "Saved for later."})
    _call_and_leave(h.app, ac, json.dumps({"messages": [{"role": "user", "content": "Hello"}]}).encode())
    deadline = time.time() + 5
    while uid in helper_routes._BUSY and time.time() < deadline:
        time.sleep(0.02)
    assert uid not in helper_routes._BUSY
    script(h, {"reply": "Here again."})
    assert chat(ac, "Are you there?").status_code == 200
    # the turn ran and was saved, as E40 says ("even if the page went away")
    titles = [t["title"] for t in ac.get("/api/helper/threads").json()["data"]["threads"]]
    assert "Hello" in titles


# ------------------------------------------------------- 8 (merged): the literature service down or slow
def test_the_literature_service_down_is_told_to_the_model_and_the_turn_still_answers(h):
    ac = h.login("member")
    h.fake_lit.fail_next = True
    script(h, {"tool": "search_literature", "args": {"query": "walking and blood sugar"}},
           {"reply": "Walking after meals helps many people lower their blood sugar."})
    r = chat(ac, "Does walking help my sugar?")
    assert r.status_code == 200, r.text
    out = r.json()["data"]
    assert out["reply"].startswith("Walking after meals")
    assert "unavailable" in helper_calls(h)[1]["messages"][-1]["content"]
    assert out["steps"][0]["summary"] == "the medical literature could not be searched just now"


def test_a_literature_search_is_bounded_by_the_time_left_in_the_turn(h):
    from balm.core import ai as ai_mod
    from balm.lanes.helper import routes as helper_routes
    seen = {}

    class SlowLit:
        def search(self, query, *, k=10, user_id, purpose, timeout=ai_mod.LIT_TIMEOUT_S):
            seen["timeout"] = timeout
            raise ai_mod.AITimeout("literature too slow")
    h.app.state.lit = SlowLit()
    ac = h.login("member")
    script(h, {"tool": "search_literature", "args": {"query": "metformin diet"}}, {"reply": "Without papers: eat regular meals."})
    out = chat(ac, "What should I eat with metformin?").json()["data"]
    assert out["reply"].startswith("Without papers")
    assert 0 < seen["timeout"] <= engine.TURN_DEADLINE_S - helper_routes.ANSWER_RESERVE_S


# ------------------------------------------------------- 17. a reply that holds a code block
CSV_REPLY = json.dumps({"reply": "Your file can look like this:\n```\ndate,test,value,unit\n2026-10-01,Glucose,98,mg/dL\n```\n"
                                 "Then upload it in Labs."})


def test_a_json_reply_that_holds_a_code_block_is_read_as_the_reply():
    assert engine.parse_step(CSV_REPLY) == json.loads(CSV_REPLY)
    quoted = json.dumps({"reply": "Here:\n```json\n{\"tool\": \"open_page\", \"args\": {\"path\": \"/app/account\"}}\n```"})
    assert engine.parse_step(quoted) == json.loads(quoted), "a tool call quoted in a reply is not a tool call"
    # a step written inside a fence, or after a few words, still reads
    assert engine.parse_step('```json\n{"tool": "my_status", "args": {}}\n```') == {"tool": "my_status", "args": {}}
    assert engine.parse_step('Sure.\n```json\n{"reply": "Hi"}\n```') == {"reply": "Hi"}
    assert engine.parse_step('{"reply": "Hi"} trailing') == {"reply": "Hi"}
    assert engine.parse_step("Just words") is None


def test_the_person_sees_the_reply_with_its_code_block_not_raw_json(h):
    ac = h.login("member")
    script(h, CSV_REPLY)
    done = json.loads(chat(ac, "What should a lab CSV look like?", stream=True).text.strip().splitlines()[-1])
    assert done["reply"] == json.loads(CSV_REPLY)["reply"]


def test_offering_a_page_is_said_as_an_offer_and_the_correction_asks_for_the_sources_own_writing(h):
    ac = h.login("member")
    script(h, {"tool": "open_page", "args": {"path": "/app/labs"}}, {"reply": "The button below opens Labs."})
    out = chat(ac, "Take me to my labs").json()["data"]
    assert out["actions"] == [{"type": "open", "path": "/app/labs", "label": "Open Labs"}]
    assert out["steps"][0]["summary"] == "offered a button to open Labs"
    assert '"offered": "/app/labs"' in helper_calls(h)[1]["messages"][-1]["content"]
    failures, _ = check.verify("Votre HbA1c était de 7,9 % [S1].", book_of(A1C))
    assert "the way the source writes" in check.correction(failures)


def test_more_month_forms_and_names_are_read_and_baby_aspirin_is_not_a_person():
    jan = book_of("Hemoglobin A1c 7.4 % 2026-01-14", date="2026-01-14")
    assert check.verify("Ihr HbA1c lag im Januar 2026 bei 7,4 % [S1].", jan) == ([], 1)
    assert check.verify("Ihr HbA1c lag im Februar 2026 bei 7,4 % [S1].", jan)[0], "February is not January"
    others = check.others_in([{"role": "user", "content": "My wife Maria had labs done. What did they show?"}])
    assert "Maria" in others
    failures, _ = check.verify("Maria's A1c was 7.4% [S1].", jan, others=others)
    assert failures and "someone else (Maria)" in failures[0]["why"]
    meds = book_of("Medicine: Aspirin 81 mg\nStatus: current", title="Aspirin 81 mg", date="")
    assert check.verify("You take baby aspirin, 81 mg [S1].", meds) == ([], 1)


def test_a_disease_named_after_someone_is_not_taken_for_another_person():
    others = check.others_in([{"role": "user", "content": "Does my Hashimoto's change my TSH? And my Crohn's?"}])
    assert others == frozenset()
    tsh = book_of("Thyrotropin 5.2 mIU/L 2026-10-01 Hashimoto thyroiditis", title="TSH")
    assert check.verify("She noted Hashimoto's thyroiditis and a TSH of 5.2 [S1].", tsh, others=others) == ([], 1)
