"""The chat helper, fix round E41, after the review of the first fix: a claim
written after its key, who counts as someone else, a month name written with
an unusual I, and a saved chat that is ahead of the page. Every value here is
invented."""
from __future__ import annotations

import json

import pytest

from balm import lanes
from balm.core import crypto, db
from balm.lanes.helper import check, engine
from balm.testing import make_harness


@pytest.fixture()
def h():
    harness = make_harness(lanes=lanes.load_lanes())
    yield harness
    harness.close()


def script(h, *steps):
    for s in steps:
        h.fake_ai.add_script(s if isinstance(s, str) else json.dumps(s, ensure_ascii=False), purpose=engine.PURPOSE)


def chat(ac, text, history=(), thread_id=None):
    body = {"messages": list(history) + [{"role": "user", "content": text}]}
    if thread_id:
        body["thread_id"] = thread_id
    return ac.post("/api/helper/chat", json=body)


def helper_calls(h):
    return [c for c in h.fake_ai.calls if c.get("method") == "chat" and c.get("purpose") == engine.PURPOSE]


def add_lab(ac, rid, name, value, unit, rng, day):
    """An invented lab value straight into the person's Labs, one report."""
    from balm.lanes.labs.engine import store as labs
    from balm.lanes.labs.engine.agree import single_voter_rows
    from balm.lanes.labs.engine.rows import Row
    uid = ac.user["id"]
    uk = crypto.keyring.for_user(uid)
    con = db.get_db()
    labs.save_report(con, uk, uid, rid, source_kind="pdf", status="done", job_id=None,
                     payload={"filename": f"{rid}.pdf", "n_facts": 1, "n_needs_confirm": 0})
    labs.save_facts(con, uk, uid, rid, single_voter_rows(
        [Row(name_raw=name, value_raw=value, unit_raw=unit, range_raw=rng, flag_raw="H", collected=day)],
        sex=None, age_years=None))


A1C = ("Hemoglobin A1c", "2026-10-01", "Hemoglobin A1c 7.4 % range 4.0-5.6 H 2026-10-01")
LDL = ("Cholesterol in LDL", "2026-10-14", "Cholesterol in LDL 172 mg/dL range <100 H 2026-10-14")


def book(*sources):
    """A turn's sources, S1, S2, ... in the order given: (title, date, text)."""
    b = check.SourceBook()
    for title, date, text in sources:
        b.add(card="labs", title=title, date=date, text=text, href="/app/labs")
    return b


def said(text):
    return check.others_in([{"role": "user", "content": text}])


LENT = "the key written just before this sentence"


# ------------------------------------------------------- 1. a claim written after its key
@pytest.mark.parametrize("reply, wrong, kept", [
    # the three cases of the review
    ("Here is what I found. [S1] Your A1c was 9.9% on Oct 1, 2026.",
     "Your A1c was 9.9% on Oct 1, 2026.", "Here is what I found. [S1]"),
    ("Your A1c was 7.4%. [S1] It was 9.9% before.",
     "It was 9.9% before.", "Your A1c was 7.4%. [S1]"),
    ("Your A1c was 7.4% [S1]. [S2] Your LDL was 190 mg/dL.",
     "Your LDL was 190 mg/dL.", "Your A1c was 7.4% [S1]. [S2]"),
    # the same on the lines of one paragraph, which the page shows as one run of text
    ("Here is what I found.\n[S1]\nYour A1c was 9.9% on Oct 1, 2026.",
     "Your A1c was 9.9% on Oct 1, 2026.", "Here is what I found.\n[S1]"),
    ("Here is what I found. [S1]\nYour A1c was 9.9% on Oct 1, 2026.",
     "Your A1c was 9.9% on Oct 1, 2026.", "Here is what I found. [S1]"),
    # a wrong date is a claim too
    ("Here is your latest result. [S1] It was taken on March 3, 2025.",
     "It was taken on March 3, 2025.", "Here is your latest result. [S1]"),
])
def test_a_claim_written_after_its_key_is_checked_against_that_key(reply, wrong, kept):
    failures, keyed = check.verify(reply, book(A1C, LDL))
    assert [f["sentence"] for f in failures] == [wrong], failures
    assert LENT in failures[0]["why"] and keyed == 2
    assert check.drop(reply, failures) == kept


@pytest.mark.parametrize("reply, keyed", [
    ("Here is what I found. [S1] Your A1c was 7.4% on Oct 1, 2026.", 2),   # after its key, and true
    ("Your A1c was 7.4% on Oct 1, 2026. [S1] Keep walking.", 1),           # no number or date: nothing to check
    ("Your A1c was 7.4%. [S1] Your LDL was 172 mg/dL. [S2]", 2),           # it has a key of its own
    ("Your A1c was 7.4% [S1]. A common target is under 7%.", 1),           # the key is before the full stop
    ("Your A1c was 7.4%. [S1]\n\nA common target is under 7%.", 1),        # a new paragraph
    ("- Your A1c was 7.4%. [S1]\n- Walk 30 minutes a day.", 1),            # a new list item
])
def test_a_true_or_unkeyed_sentence_after_a_key_is_left_alone(reply, keyed):
    assert check.verify(reply, book(A1C, LDL)) == ([], keyed)


def test_a_made_up_key_before_a_claim_fails_the_claim_too():
    failures, _ = check.verify("Here is what I found. [S9] Your A1c was 9.9%.", book(A1C))
    assert [f["sentence"] for f in failures] == ["Here is what I found.", "Your A1c was 9.9%."]
    assert all("S9" in f["why"] and "no tool gave you" in f["why"] for f in failures)


def test_the_model_is_told_to_write_the_key_before_the_full_stop():
    reply = "Your A1c was 7.4% on Oct 1, 2026. [S1] A common target is under 7%."
    failures, keyed = check.verify(reply, book(A1C))
    assert keyed == 2 and [f["sentence"] for f in failures] == ["A common target is under 7%."]
    assert "before the full stop" in check.correction(failures)
    # the form the prompt asks for needs no correction
    ok = "Your A1c was 7.4% on Oct 1, 2026 [S1]. A common target is under 7%."
    assert check.verify(ok, book(A1C)) == ([], 1)
    assert "before the full stop" not in check.correction(check.verify("Your A1c was 9.9% [S1].", book(A1C))[0])


def test_a_wrong_value_written_after_its_key_is_left_out_through_the_route(h):
    ac = h.login("member")
    add_lab(ac, "r_a1c", "Hemoglobin A1c", "7.4", "%", "4.0-5.6", "2026-10-01")
    wrong = {"reply": "Here is what I found. [S1] Your A1c was 9.9% on Oct 1, 2026."}
    script(h, {"tool": "my_labs", "args": {"test": "A1c"}}, wrong, wrong)
    out = chat(ac, "How is my A1c?").json()["data"]
    assert "9.9" not in out["reply"] and "left out 1 statement" in out["reply"]
    assert out["checked"] == {"statements": 2, "corrected": True, "dropped": 1}
    assert LENT in helper_calls(h)[-1]["messages"][-1]["content"]


def test_a_sentence_left_standing_right_after_a_key_is_checked_too_through_the_route(h):
    ac = h.login("member")
    add_lab(ac, "r_a1c", "Hemoglobin A1c", "7.4", "%", "4.0-5.6", "2026-10-01")
    wrong = {"reply": "Here is what I found. [S1] Your A1c was 9.9% on Oct 1, 2026. Your LDL was 190 mg/dL."}
    script(h, {"tool": "my_labs", "args": {"test": "A1c"}}, wrong, wrong)
    out = chat(ac, "How is my A1c?").json()["data"]
    # with the first claim gone, the second would stand right after the key
    assert "9.9" not in out["reply"] and "190" not in out["reply"]
    assert out["checked"]["dropped"] == 2 and "left out 2 statements" in out["reply"]


def test_a_reply_put_right_after_the_correction_is_shown_whole_through_the_route(h):
    ac = h.login("member")
    add_lab(ac, "r_a1c", "Hemoglobin A1c", "7.4", "%", "4.0-5.6", "2026-10-01")
    right = "Your A1c was 7.4% on Oct 1, 2026 [S1]. A common target is under 7%."
    script(h, {"tool": "my_labs", "args": {"test": "A1c"}},
           {"reply": "Your A1c was 7.4% on Oct 1, 2026. [S1] A common target is under 7%."}, {"reply": right})
    out = chat(ac, "How is my A1c?").json()["data"]
    assert out["reply"] == right
    assert out["checked"] == {"statements": 1, "corrected": True, "dropped": 0}


# ------------------------------------------------------- 2. who is someone else
MAMMOGRAM = ("Mammogram", "2026-10-14", "Mammogram, left breast: normal. 2026-10-14")


@pytest.mark.parametrize("text, source", [
    ("Tus resultados de colesterol LDL son 172 mg/dL, el 14 de octubre de 2026 [S1].", LDL),
    ("Los valores son 172 mg/dL [S1].", LDL),
    ("Votre LDL et son évolution : 172 mg/dL le 14 octobre 2026 [S1].", LDL),
    ("La mamografía de la mama izquierda fue normal el 14 de octubre de 2026 [S1].", MAMMOGRAM),
    ("A mamografia da mama esquerda foi normal em 14 de outubro de 2026 [S1].", MAMMOGRAM),
])
def test_son_and_mama_in_an_ordinary_sentence_are_not_someone_else(text, source):
    assert check.verify(text, book(source)) == ([], 1)


@pytest.mark.parametrize("text", [
    "¿Cuáles son mis resultados de colesterol?",
    "Mon LDL et son évolution ?",
    "¿Cómo salió la mamografía de la mama izquierda?",
    "Is this safe for children? What is my A1c?",
])
def test_a_relation_word_that_is_nobodys_does_not_turn_on_he_and_she(text):
    assert said(text) == frozenset()
    note = "Your doctor wrote in her note that your A1c was 7.4% [S1]."
    assert check.verify(note, book(A1C), others=said(text)) == ([], 1)


@pytest.mark.parametrize("text, who", [
    ("Your wife's A1c was 7.4% on Oct 1, 2026 [S1].", "wife"),
    ("Your wife had an A1c of 7.4% [S1].", "wife"),
    ("Your son had an A1c of 7.4% [S1].", "son"),
    ("His mother's A1c was 7.4% [S1].", "mother"),
    ("Mom's A1c was 7.4% [S1].", "mom"),
    ("Your late husband had an A1c of 7.4% [S1].", "husband"),
    ("Their older brother had an A1c of 7.4% [S1].", "brother"),
])
def test_a_relation_word_that_is_someones_still_fails(text, who):
    failures, _ = check.verify(text, book(A1C))
    assert len(failures) == 1 and f"someone else ({who})" in failures[0]["why"], failures


@pytest.mark.parametrize("text", [
    "What were my wife's latest labs?", "How is my son doing?", "Show me Mom's results.",
    "What about my late husband?", "And our daughter?",
])
def test_asking_about_a_relative_still_turns_on_he_and_she(text):
    failures, _ = check.verify("Her A1c was 7.4% [S1].", book(A1C), others=said(text))
    assert len(failures) == 1 and "someone else (her)" in failures[0]["why"]
    failures, _ = check.verify("His A1c was 7.4% [S1].", book(A1C), others=said(text))
    assert len(failures) == 1 and "someone else (his)" in failures[0]["why"]


@pytest.mark.parametrize("text", [
    "What did Dr. Patel's test show for my A1c?",
    "What did Dr Patel’s test show?",
    "What did Doctor Patel's test show?",
    "What did Dr. Anna Patel's test show?",
    "What did Dr. A. Patel's test show?",
    "What does Nurse Kim's note say?",
    "Is Prof. Lee's plan working?",
    "Is Professor Lee's plan working?",
])
def test_a_clinician_named_with_a_title_is_not_someone_else(text):
    assert said(text) == frozenset()
    true = "The result Dr. Patel ordered shows your A1c was 7.4% on Oct 1, 2026 [S1]."
    assert check.verify(true, book(A1C), others=said(text)) == ([], 1)


def test_a_name_without_a_clinicians_title_is_still_someone_else():
    assert "Maria" in said("Dr. Patel saw us both. How are Maria's labs?")
    assert "Maria" in said("I asked Dr. Patel. Maria's labs came back?")
    assert "Maria" in said("I asked the doctor. Maria's labs came back?")
    assert "Maria" in said("Ask Dr. Patel about Maria's labs.")
    assert "Smith" in said("What were Mrs. Smith's labs?")
    others = said("How is Maria's A1c doing?")
    for reply, who in (("Maria's A1c was 7.4% [S1].", "Maria"), ("Maria has an A1c of 7.4% [S1].", "Maria"),
                       ("Her A1c was 7.4% [S1].", "her")):
        failures, _ = check.verify(reply, book(A1C), others=others)
        assert len(failures) == 1 and f"someone else ({who})" in failures[0]["why"], reply
    assert check.verify("Your A1c was 7.4% [S1].", book(A1C), others=others) == ([], 1)


def test_a_name_in_the_title_of_a_source_handed_out_this_turn_is_not_someone_else():
    others = said("Is Metformin's dose working? What is my A1c?")
    medicine = ("Metformin 500 mg", "", "Medicine: Metformin 500 mg twice daily\nStatus: current")
    true = "Since starting Metformin, your A1c was 7.4% on Oct 1, 2026 [S1]."
    assert check.verify(true, book(A1C, medicine), others=others) == ([], 1)
    # ... and it does not make "her" someone else
    note = "Your doctor wrote in her note that your A1c was 7.4% [S1]."
    assert check.verify(note, book(A1C, medicine), others=others) == ([], 1)
    # a name no source of this turn holds is still someone else
    failures, _ = check.verify(true, book(A1C), others=others)
    assert len(failures) == 1 and "someone else (Metformin)" in failures[0]["why"]
    others = said("Could Gilbert's explain my bilirubin?")
    bilirubin = ("Bilirubin", "2026-10-01", "Bilirubin 1.8 mg/dL range 0.2-1.2 H 2026-10-01")
    condition = ("Gilbert syndrome", "", "Condition: Gilbert syndrome\nStatus: active")
    fits = "Your bilirubin was 1.8 mg/dL [S1], which fits Gilbert syndrome."
    assert check.verify(fits, book(bilirubin, condition), others=others) == ([], 1)
    # the words of a note or of "X-ray" do not make a name no one
    note = ("Visit note", "2026-09-12", "A1c 7.4 %. Will recheck in 3 months.")
    failures, _ = check.verify("Will's A1c was 7.4% [S1].", book(A1C, note), others=said("How are Will's labs?"))
    assert len(failures) == 1 and "someone else (Will)" in failures[0]["why"]
    xray = ("Chest X-ray", "2026-09-12", "Chest X-ray: no acute findings.")
    failures, _ = check.verify("Ray's A1c was 7.4% [S1].", book(A1C, xray), others=said("How are Ray's labs?"))
    assert len(failures) == 1 and "someone else (Ray)" in failures[0]["why"]


def test_a_condition_named_after_someone_is_not_someone_else():
    bilirubin = ("Bilirubin", "2026-10-01", "Bilirubin 1.8 mg/dL range 0.2-1.2 H 2026-10-01")
    for text in ("Is this my Gilbert's syndrome?", "Could it be Gilbert’s Syndrome?", "Is it Whipple's disease?"):
        assert said(text) == frozenset(), text
    fits = "Your bilirubin was 1.8 mg/dL [S1], which fits Gilbert's syndrome."
    assert check.verify(fits, book(bilirubin), others=said("Is this my Gilbert's syndrome?")) == ([], 1)
    assert "Gilbert" in said("How are Gilbert's labs?")


def test_a_true_spanish_answer_with_son_keeps_its_statement_through_the_route(h):
    ac = h.login("member")
    add_lab(ac, "r_ldl", "LDL Cholesterol", "172", "mg/dL", "<100", "2026-10-14")
    spanish = {"reply": "Tus resultados de colesterol LDL son 172 mg/dL, el 14 de octubre de 2026 [S1]. "
                        "Para bajarlo, come avena."}
    script(h, {"tool": "my_labs", "args": {"test": "LDL"}}, spanish)
    out = chat(ac, "¿Cuáles son mis resultados de colesterol?").json()["data"]
    assert out["reply"] == spanish["reply"]
    assert out["checked"] == {"statements": 1, "corrected": False, "dropped": 0}


def test_a_true_answer_about_a_test_a_doctor_ordered_is_kept_through_the_route(h):
    ac = h.login("member")
    add_lab(ac, "r_a1c", "Hemoglobin A1c", "7.4", "%", "4.0-5.6", "2026-10-01")
    true = {"reply": "The result Dr. Patel ordered shows your A1c was 7.4% on Oct 1, 2026 [S1]."}
    script(h, {"tool": "my_labs", "args": {"test": "A1c"}}, true)
    out = chat(ac, "What did Dr. Patel's test show for my A1c?").json()["data"]
    assert out["reply"] == true["reply"]
    assert out["checked"] == {"statements": 1, "corrected": False, "dropped": 0}


@pytest.mark.parametrize("asked, theirs", [
    ("What were my wife's latest labs?", "Your wife's latest A1c was 7.4% on Oct 1, 2026 [S1]."),
    ("What were my wife's latest labs?", "Her latest A1c was 7.4% on Oct 1, 2026 [S1]."),
    ("How is Maria's A1c doing?", "Maria's A1c was 7.4% on Oct 1, 2026 [S1]."),
    ("How is Maria's A1c doing?", "Her A1c was 7.4% on Oct 1, 2026 [S1]."),
])
def test_the_persons_own_result_is_never_shown_as_a_spouses_through_the_route(h, asked, theirs):
    ac = h.login("member")
    add_lab(ac, "r_a1c", "Hemoglobin A1c", "7.4", "%", "4.0-5.6", "2026-10-01")
    script(h, {"tool": "my_labs", "args": {"test": "A1c"}}, {"reply": theirs}, {"reply": theirs})
    out = chat(ac, asked).json()["data"]
    assert "7.4" not in out["reply"] and out["checked"]["dropped"] == 1
    assert "someone else" in helper_calls(h)[-1]["messages"][-1]["content"]


# ------------------------------------------------------- a month name with an unusual I
def test_a_month_written_with_a_dotless_or_dotted_i_is_read_and_never_stops_the_turn():
    october = book(LDL)
    for text in ("Your LDL was 172 mg/dL on 14 julı 2026 [S1].", "Your LDL was 172 mg/dL on 14 APRİL 2026 [S1].",
                 "Your LDL was 172 mg/dL in julı 2026 [S1].", "Your LDL was 172 mg/dL on 14 auguſt 2026 [S1]."):
        failures, keyed = check.verify(text, october)
        assert keyed == 1 and len(failures) == 1 and "the date 2026-" in failures[0]["why"], text
    april = book(("Cholesterol in LDL", "2026-04-14", "Cholesterol in LDL 172 mg/dL 2026-04-14"))
    assert check.verify("Your LDL was 172 mg/dL on 14 APRİL 2026 [S1].", april) == ([], 1)


# ------------------------------------------------------- a saved chat ahead of the page
def test_an_answer_that_never_reached_the_page_does_not_start_a_second_chat(h):
    ac = h.login("member")
    script(h, {"reply": "One."}, {"reply": "Two."}, {"reply": "Two again."}, {"reply": "Three."})
    t = chat(ac, "First").json()["data"]["thread_id"]
    seen = [{"role": "user", "content": "First"}, {"role": "assistant", "content": "One."}]
    chat(ac, "Second", seen, thread_id=t)                        # answered and saved; the page never got it
    out = chat(ac, "Second", seen, thread_id=t).json()["data"]   # so the person sends it again
    assert out["thread_id"] == t and out["saved"] is True

    def chats():
        return [x["id"] for x in ac.get("/api/helper/threads").json()["data"]["threads"]]

    def saved():
        return [m["content"] for m in ac.get(f"/api/helper/threads/{t}").json()["data"]["messages"]]

    assert chats() == [t]
    assert saved() == ["First", "One.", "Second", "Two.", "Second", "Two again."], "nothing saved is lost"
    # the page goes on from what it shows, and it is still the one chat
    seen += [{"role": "user", "content": "Second"}, {"role": "assistant", "content": "Two again."}]
    out = chat(ac, "Third", seen, thread_id=t).json()["data"]
    assert out["thread_id"] == t and chats() == [t]
    assert saved() == ["First", "One.", "Second", "Two.", "Second", "Two again.", "Third", "Three."]


def test_a_single_matching_word_from_another_chat_still_starts_a_chat_of_its_own(h):
    ac = h.login("member")
    script(h, {"reply": "ok"}, {"reply": "Sleep well."}, {"reply": "ok"}, {"reply": "ok"})
    a = chat(ac, "A: about my knee").json()["data"]["thread_id"]
    chat(ac, "A: and my hip?", [{"role": "user", "content": "A: about my knee"},
                                {"role": "assistant", "content": "ok"}], thread_id=a)
    out = chat(ac, "B: what about naps?", [{"role": "user", "content": "B: about my sleep"},
                                           {"role": "assistant", "content": "ok"}], thread_id=a).json()["data"]
    got = ac.get(f"/api/helper/threads/{a}").json()["data"]
    assert [m["content"] for m in got["messages"]] == ["A: about my knee", "ok", "A: and my hip?", "Sleep well."]
    assert out["saved"] is True and out["thread_id"] not in (a, None)
