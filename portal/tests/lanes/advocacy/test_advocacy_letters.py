"""The letters are fixed text with filled-in fields. These tests pin what each
one must say about the rule it cites (45 CFR 164.524, 164.526, 160.306), the
dates it carries, and that a field nobody filled in is left as a prompt and
never invented. Synthetic people and places only."""
from __future__ import annotations

import re

from balm.lanes.advocacy import letters

SENDER = {"full_name": "Sam Q. Example", "date_of_birth": "1970-01-02",
          "address": "9 Test Lane\nExampletown, ST 00000", "phone": "555-0100",
          "email": "sam@example.test", "record_number": "SYN-0042"}
HOLDER = {"name": "Example Valley Clinic", "address": "1 Sample Road\nExampletown, ST 00000"}
LINES = ["The visit note and after-visit summary for my visit on March 3, 2026.",
         "All laboratory results from my visit on March 3, 2026."]
SENT = {"kind": "access", "status": "requested", "sent_on": "2026-03-10",
        "sent_how": "certified_mail", "extended": False, "due_on": "2026-04-09",
        "closed_on": "", "second_on": "", "extension_noted_on": ""}


def ctx(**kw):
    base = {"today": "2026-04-20", "sender": dict(SENDER), "holder": dict(HOLDER),
            "lines": list(LINES), "delivery": "email", "amendment": {}, "disagree": "",
            "request": dict(SENT)}
    base.update(kw)
    return base


def text(kind, **kw):
    out = letters.build(kind, ctx(**kw))
    assert out["kind"] == kind and out["title"] == letters.TITLES[kind]
    return out["text"]


def flat(s):
    return re.sub(r"\s+", " ", s)


# ----------------------------------------------------------------- access
def test_the_request_letter_states_the_right_the_time_limit_and_the_fee_limit():
    t = flat(text("request"))
    assert ("I am asking for copies of my own health records. I make this request under my "
            "right of access in the HIPAA Privacy Rule, 45 CFR 164.524.") in t
    # (b)(2): 30 days from receipt, one extension of no more than 30, written reason + date
    assert "no later than 30 days after you receive it (45 CFR 164.524(b)(2))" in t
    assert "one extension of no more than 30 days" in t
    assert "tell me in writing, within the first 30 days, the reason for the delay and the date" in t
    # (c)(4): reasonable, cost-based; labor for copying, supplies, postage
    assert "Any fee must be reasonable and based on your cost" in t and "45 CFR 164.524(c)(4)" in t
    assert "only the labor for copying, the supplies for a paper copy or for portable media" in t
    assert "postage if I ask you to mail the copy" in t
    # (c)(2): electronic copy in the form and format asked for, if readily producible
    assert "electronic copy in the form and format I ask for if you can readily produce it" in t
    assert "45 CFR 164.524(c)(2)" in t
    # (d): the rest is still sent; written denial with the reason, review, complaint
    assert "please send me everything else I asked for" in t and "45 CFR 164.524(d)" in t
    assert "the reason for the denial, whether I can have the denial reviewed, and how to file a complaint" in t
    assert "45 CFR Part 171" in t
    assert "If the law of my state gives me faster access or lower fees" in t


def test_the_request_letter_carries_the_date_the_people_and_the_records():
    t = text("request")
    lines = t.splitlines()
    assert lines[:4] == ["Sam Q. Example", "9 Test Lane", "Exampletown, ST 00000",
                         "555-0100 | sam@example.test"]
    assert "April 20, 2026" in lines
    for want in ("Medical Records (Health Information Management)", "Example Valley Clinic",
                 "1 Sample Road", "Re: Request for copies of my health records",
                 "Patient: Sam Q. Example", "Date of birth: January 2, 1970",
                 "Record number: SYN-0042", "To the medical records office:",
                 "  1. " + LINES[0], "  2. " + LINES[1], "Sincerely,", letters.SIGNATURE,
                 "Date signed: ____________"):
        assert want in lines, want
    assert "by email to sam@example.test" in t
    assert letters.open_prompts(t) == []
    assert t.endswith("\n") and "\r" not in t


def test_each_way_of_sending_the_copy_is_asked_for_in_plain_words():
    assert "ordinary email may not be encrypted, and I accept that" in flat(text("request"))
    assert "through your patient portal, or by secure email" in flat(text("request", delivery="portal"))
    assert "on a disc or USB drive, mailed to my address above" in flat(text("request", delivery="media"))
    paper = flat(text("request", delivery="paper"))
    assert "Please send paper copies by mail to my address above." in paper
    assert "electronic copy" not in paper and "45 CFR 164.524(c)(2)" in paper
    no_email = flat(text("request", sender={**SENDER, "email": ""}))
    assert "by email to my email address above" in no_email


def test_nothing_is_invented_for_a_field_left_empty():
    t = text("request", sender={}, holder={"name": "", "address": ""}, lines=[])
    for prompt in ("[Your full name]", "[Your mailing address]", "[Your phone number or email address]",
                   "[Your date of birth]", "[Name of the clinic, hospital or office that holds the records]",
                   "[Address of its medical records office]", "[List the records you are asking for]"):
        assert prompt in t, prompt
    assert set(letters.open_prompts(t)) >= {"[Your full name]", "[Address of its medical records office]"}
    assert "Record number" not in t
    # a date of birth typed in words is used as typed
    assert "Date of birth: 2 Jan 1970" in text("request", sender={**SENDER, "date_of_birth": "2 Jan 1970"})


# ---------------------------------------------------------- second request
def test_the_second_request_cites_the_first_and_its_date():
    t = flat(text("second"))
    assert ("This is my second request. On March 10, 2026 I sent you a written request by "
            "certified mail for copies of my own health records, under my right of access in "
            "the HIPAA Privacy Rule, 45 CFR 164.524.") in t
    assert "It is now 41 days later and I have not received the records, a written denial, or a written notice" in t
    assert "no later than 30 days after you receive it (45 CFR 164.524(b)(2))" in t
    assert "By my count that time ended on April 9, 2026." in t
    assert "I am still asking for:" in t and LINES[0] in t
    assert "Please answer within 10 days of the date of this letter." in t
    assert "Office for Civil Rights at the U.S. Department of Health and Human Services (45 CFR 160.306)" in t
    assert "A copy of my first request is enclosed." in t
    assert "Re: SECOND REQUEST for copies of my health records" in t


def test_the_second_request_follows_the_state_of_the_first():
    early = flat(text("second", today="2026-03-25"))
    assert "I have not yet received the records." in early and "days later" not in early
    assert "By my count that time ends on April 9, 2026." in early
    on_the_day = flat(text("second", today="2026-04-09"))
    assert "that time ends on April 9, 2026" in on_the_day, "the due day itself is still in time"
    partial = flat(text("second", request={**SENT, "status": "partial"}))
    assert "I have received only part of what I asked for." in partial
    extended = flat(text("second", today="2026-05-20",
                         request={**SENT, "extended": True, "due_on": "2026-05-09"}))
    assert "You told me you needed more time. The rule allows one extension of no more than 30 days" in extended
    assert "ended on May 9, 2026" in extended
    by_mail = flat(text("second", request={**SENT, "sent_how": "other"}))
    assert "I sent you a written request for copies" in by_mail


# ------------------------------------------------------------- complaint
def test_the_complaint_is_for_the_office_for_civil_rights_and_says_what_happened():
    t = text("complaint")
    assert t.splitlines()[:2] == ["Complaint to the Office for Civil Rights",
                                  "U.S. Department of Health and Human Services"]
    f = flat(t)
    assert ("I am filing this complaint under 45 CFR 160.306. I believe Example Valley Clinic has "
            "not followed the HIPAA Privacy Rule's right of access, 45 CFR 164.524.") in f
    assert "From: Sam Q. Example" in t and "About: Example Valley Clinic" in t
    assert "On March 10, 2026 I sent Example Valley Clinic a written request by certified mail" in f
    assert "As of April 20, 2026, 41 days after my request, I have not received the records" in f
    assert "45 CFR 164.524(b)(2) requires a covered entity to act on a request for access no later than 30 days" in f
    assert "one extension of no more than 30 days" in f
    assert "give me the records I asked for" in f and LINES[1] in f
    assert "second written request" not in f and letters.open_prompts(t) == []


def test_the_complaint_never_asserts_a_second_request_was_sent():
    t = text("complaint", request={**SENT, "second_on": "2026-04-12"})
    assert "On April 12, 2026 I sent a second written request." in flat(t)
    assert letters.ASK["second_check"] in letters.open_prompts(t), "the person must confirm it"


def test_the_complaint_follows_a_refusal_a_part_answer_and_an_extension():
    refused = flat(text("complaint", request={**SENT, "status": "refused", "closed_on": "2026-04-01"}))
    assert "Example Valley Clinic refused my request on April 1, 2026." in refused
    assert "45 CFR 164.524(d) requires a covered entity that denies a request" in refused
    assert "I have not received the records" not in refused
    partial = flat(text("complaint", request={**SENT, "status": "partial"}))
    assert "I have not received all of the records" in partial
    ext = flat(text("complaint", request={**SENT, "extended": True, "extension_noted_on": "2026-04-02"}))
    assert "Example Valley Clinic told me it needed more time on April 2, 2026." in ext


# -------------------------------------------------------------- amendment
AMEND = {"mode": "correction", "record": "Problem list", "record_date": "2026-03-03",
         "current": "Allergy to examplicillin", "proposed": "No known drug allergies",
         "reason": "I have taken it without a reaction.", "tell": ""}
AMEND_REQ = {**SENT, "kind": "amendment", "due_on": "2026-05-09"}


def test_the_amendment_letter_states_the_right_and_the_sixty_days():
    t = flat(text("amendment", amendment=AMEND, request=AMEND_REQ))
    assert ("I am asking you to amend the health record you keep about me. I make this request "
            "under the HIPAA Privacy Rule, 45 CFR 164.526.") in t
    assert "The record: Problem list (dated March 3, 2026)" in t
    assert "What it says now: Allergy to examplicillin" in t
    assert "What it should say: No known drug allergies" in t
    assert "Why: I have taken it without a reaction." in t
    assert "no later than 60 days after you receive it (45 CFR 164.526(b)(2))" in t
    assert "one extension of no more than 30 days" in t and "within the first 60 days" in t
    assert "by adding it to the records it affects or linking it to them (45 CFR 164.526(c)(1))" in t
    assert "including your business associates, who you know have it and may rely on it (45 CFR 164.526(c)(3))" in t
    assert "how I can file a statement of disagreement, and how I can file a complaint (45 CFR 164.526(d)(1))" in t
    assert "include this request and your denial with any future disclosure" in t
    assert "45 CFR 164.526(d)(1)(iii)" in t
    assert "Re: Request to amend my health record" in t and "164.524" not in t


def test_a_statement_is_asked_for_as_an_addition_and_blanks_stay_blank():
    st = text("amendment", amendment={**AMEND, "mode": "statement", "current": "",
                                      "proposed": "I did not miss the appointment; it was cancelled.",
                                      "tell": "Example Insurance Plan"}, request=AMEND_REQ)
    assert "Please add this statement to my record, with the entry named above:" in st
    assert '"I did not miss the appointment; it was cancelled."' in st
    assert "What it says now" not in st
    assert "The people I ask you to tell: Example Insurance Plan." in flat(st)
    blank = text("amendment", amendment={"mode": "correction"}, request=AMEND_REQ)
    assert set(letters.open_prompts(blank)) == {
        "[Which record: what it is and its date]", "[Quote or describe the entry that is wrong]",
        "[Write what the record should say]", "[Say briefly why the record is wrong or incomplete]"}


def test_the_statement_of_disagreement_cites_what_they_must_do_with_it():
    req = {**AMEND_REQ, "status": "refused", "closed_on": "2026-04-15"}
    t = flat(text("disagreement", amendment=AMEND, request=req, disagree="The entry is from another patient."))
    assert ("I disagree with your decision to deny my request to amend my health record. This is my "
            "written statement of disagreement under the HIPAA Privacy Rule, 45 CFR 164.526(d)(2).") in t
    assert "on March 10, 2026 I asked you to amend this record: Problem list (dated March 3, 2026)." in t
    assert "Your decision: you denied it on April 15, 2026." in t
    assert "Why I disagree: The entry is from another patient." in t
    assert "attach or link this statement, with my request and your denial, to the record it concerns (45 CFR 164.526(d)(4))" in t
    assert "or an accurate summary of them, with any later disclosure of that information (45 CFR 164.526(d)(5))" in t
    assert "please send me a copy, as 45 CFR 164.526(d)(3) requires" in t
    empty = text("disagreement", amendment=AMEND, request=req)
    assert "[Say why you disagree with the denial]" in letters.open_prompts(empty)


def test_second_request_and_complaint_for_a_correction_use_its_own_rule_and_limit():
    second = flat(text("second", amendment=AMEND, request=AMEND_REQ, today="2026-06-01"))
    assert "I sent you a written request by certified mail to amend my health record, under the HIPAA Privacy Rule, 45 CFR 164.526." in second
    assert "no later than 60 days after you receive it (45 CFR 164.526(b)(2))" in second
    assert "ended on May 9, 2026" in second and "164.524" not in second
    assert "Re: SECOND REQUEST to amend my health record" in second
    comp = flat(text("complaint", amendment=AMEND, request=AMEND_REQ, today="2026-06-01"))
    assert "requirements for a request to amend a health record, 45 CFR 164.526" in comp
    assert "no later than 60 days after it receives the request" in comp and "164.524" not in comp
    denied = flat(text("complaint", amendment=AMEND, today="2026-06-01",
                       request={**AMEND_REQ, "status": "refused", "closed_on": "2026-04-15"}))
    assert "45 CFR 164.526(d)(1) requires a denial of a request for amendment to be in writing" in denied


# ------------------------------------------------------------ whole set
def test_every_letter_is_signed_by_hand_dated_and_free_of_tool_talk():
    made = {
        "request": text("request"), "second": text("second"), "complaint": text("complaint"),
        "amendment": text("amendment", amendment=AMEND, request=AMEND_REQ),
        "disagreement": text("disagreement", amendment=AMEND, request=AMEND_REQ),
    }
    assert set(made) == set(letters.KINDS) == set(letters.TITLES)
    for kind, t in made.items():
        assert "April 20, 2026" in t, kind
        assert letters.SIGNATURE in t and "Date signed: ____________" in t, kind
        assert "Sam Q. Example" in t and "Example Valley Clinic" in t, kind
        assert not re.search(r"\bBALM\b|\bAI\b|legal advice", t), kind
        assert max(len(line) for line in t.splitlines()) < 700, kind
    assert letters.KINDS_FOR == {"access": ("request", "second", "complaint"),
                                 "amendment": ("amendment", "second", "complaint", "disagreement")}
    assert letters.RESPONSE_DAYS == {"access": 30, "amendment": 60} and letters.EXTENSION_DAYS == 30
    assert letters.COMPLAINT_DAYS == 180


def test_an_unknown_letter_is_refused():
    import pytest
    with pytest.raises(ValueError):
        letters.build("subpoena", ctx())


def test_the_printable_page_is_the_letter_escaped_with_a_note_that_does_not_print():
    page = letters.printable_html("Records <request>", "Line 1 <b>&</b>\n[Your full name]").decode("utf-8")
    assert page.startswith("<!doctype html>") and '<meta charset="utf-8">' in page
    assert "<title>Records &lt;request&gt;</title>" in page
    assert "<pre>Line 1 &lt;b&gt;&amp;&lt;/b&gt;\n[Your full name]</pre>" in page
    assert "<b>" not in page and "<script" not in page
    assert "not legal advice" in page and "United\nStates federal rules; your state may give you more" in page
    assert "@media print { .note { display: none; }" in page
