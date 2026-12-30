"""balm.lanes.advocacy.letters — the letters, as fixed text with filled fields.

No model writes any of this. Every sentence that states what the law requires
was written against the text of the rule it cites and is covered by a test:

  45 CFR 164.524   access of individuals to protected health information
      (b)(2)(i)    act on a request no later than 30 days after receipt
      (b)(2)(ii)   one extension of no more than 30 days, with a written
                   statement of the reason and the date, given within the 30 days
      (c)(2)       the form and format requested, if readily producible;
                   an electronic copy of records kept electronically
      (c)(4)       a reasonable, cost-based fee: only labor for copying,
                   supplies for paper or portable media, and postage
      (d)          denial: the rest is still provided; written, plain-language
                   denial with the basis, review rights, and how to complain
  45 CFR 164.526   amendment of protected health information
      (b)(2)       act no later than 60 days after receipt; one extension of
                   no more than 30 days, on the same written terms
      (c)          accepting: make the amendment by appending or linking,
                   inform the individual, tell the persons named and others
                   known to hold and rely on the information
      (d)(1)       denying: written, with the basis, the right to file a
                   statement of disagreement, the right to have the request
                   and denial sent with future disclosures, how to complain
      (d)(2)-(5)   statement of disagreement, rebuttal copy, linking, and
                   inclusion in future disclosures
  45 CFR 160.306   complaints to the Secretary (handled by the HHS Office
                   for Civil Rights): in writing, naming the organisation and
                   what it did or failed to do, within 180 days
  45 CFR Part 171  information blocking (one sentence in the access letter)

United States federal rules only. Not legal advice. A field the person has
not filled in is left as a bracketed prompt, never invented.
"""
from __future__ import annotations

import html
import re

from .gaps import long_date

KINDS = ("request", "second", "complaint", "amendment", "disagreement")
KINDS_FOR = {
    "access": ("request", "second", "complaint"),
    "amendment": ("amendment", "second", "complaint", "disagreement"),
}
TITLES = {
    "request": "Records request",
    "second": "Second request",
    "complaint": "Complaint to the Office for Civil Rights",
    "amendment": "Request to amend my record",
    "disagreement": "Statement of disagreement",
}
RESPONSE_DAYS = {"access": 30, "amendment": 60}
EXTENSION_DAYS = 30
COMPLAINT_DAYS = 180
SECOND_REQUEST_REPLY_DAYS = 10

SENT_HOW_WORDS = {
    "mail": " by mail", "certified_mail": " by certified mail",
    "portal": " through your patient portal", "email": " by email",
    "fax": " by fax", "in_person": " in person", "other": "",
}

ASK = {  # prompts left in a letter for a field the person has not filled in
    "full_name": "[Your full name]",
    "address": "[Your mailing address]",
    "contact": "[Your phone number or email address]",
    "date_of_birth": "[Your date of birth]",
    "holder_name": "[Name of the clinic, hospital or office that holds the records]",
    "holder_address": "[Address of its medical records office]",
    "record": "[Which record: what it is and its date]",
    "current": "[Quote or describe the entry that is wrong]",
    "proposed_correction": "[Write what the record should say]",
    "proposed_statement": "[Write the statement you want added]",
    "reason": "[Say briefly why the record is wrong or incomplete]",
    "disagree": "[Say why you disagree with the denial]",
    "lines": "[List the records you are asking for]",
    "date": "[date]",
    "second_check": "[Check this date, or delete this sentence if you did not send a "
                    "second request]",
    "grounds": "[Say what they did or failed to do that breaks the rule]",
}
SIGNATURE = "______________________________"


def _clean(value) -> str:
    return str(value or "").strip()


def _name(ctx) -> str:
    return _clean((ctx.get("sender") or {}).get("full_name")) or ASK["full_name"]


def _holder(ctx) -> str:
    return _clean((ctx.get("holder") or {}).get("name")) or ASK["holder_name"]


def _date_or_ask(iso) -> str:
    return long_date(iso) or ASK["date"]


def _birth(value) -> str:
    text = _clean(value)
    return long_date(text) or text or ASK["date_of_birth"]


def sender_block(ctx) -> str:
    s = ctx.get("sender") or {}
    lines = [_name(ctx)]
    lines += (_clean(s.get("address")) or ASK["address"]).splitlines()
    contact = [c for c in (_clean(s.get("phone")), _clean(s.get("email"))) if c]
    lines.append(" | ".join(contact) if contact else ASK["contact"])
    return "\n".join(line.rstrip() for line in lines)


def holder_block(ctx) -> str:
    h = ctx.get("holder") or {}
    lines = ["Medical Records (Health Information Management)", _holder(ctx)]
    lines += (_clean(h.get("address")) or ASK["holder_address"]).splitlines()
    return "\n".join(line.rstrip() for line in lines)


def subject_block(ctx, subject: str) -> str:
    s = ctx.get("sender") or {}
    lines = [f"Re: {subject}", f"Patient: {_name(ctx)}",
             f"Date of birth: {_birth(s.get('date_of_birth'))}"]
    if _clean(s.get("record_number")):
        lines.append(f"Record number: {_clean(s.get('record_number'))}")
    return "\n".join(lines)


def numbered(lines) -> str:
    items = [_clean(x) for x in lines or [] if _clean(x)]
    if not items:
        return f"  1. {ASK['lines']}"
    return "\n".join(f"  {i}. {text}" for i, text in enumerate(items, 1))


def delivery_sentence(ctx) -> str:
    """How the person wants the copy sent, and the rule on form and format."""
    how = ctx.get("delivery") or "email"
    email = _clean((ctx.get("sender") or {}).get("email"))
    electronic = (" If you keep these records electronically, the rule requires you to "
                  "give me an electronic copy in the form and format I ask for if you can "
                  "readily produce it, and otherwise in a readable electronic form that we "
                  "agree on (45 CFR 164.524(c)(2)).")
    if how == "paper":
        return ("Please send paper copies by mail to my address above. The rule requires "
                "you to give me the copy in the form and format I ask for if you can "
                "readily produce it (45 CFR 164.524(c)(2)).")
    if how == "portal":
        return ("Please send them to me in electronic form: through your patient portal, "
                "or by secure email." + electronic)
    if how == "media":
        return ("Please send them to me in electronic form on a disc or USB drive, mailed "
                "to my address above." + electronic)
    to = f"to {email}" if email else "to my email address above"
    return (f"Please send them to me in electronic form by email {to}. I understand that "
            "ordinary email may not be encrypted, and I accept that." + electronic)


def _head(ctx, subject: str) -> list[str]:
    return [sender_block(ctx), "", long_date(ctx.get("today")), "", holder_block(ctx), "",
            subject_block(ctx, subject), "", "To the medical records office:", ""]


def _close(ctx) -> list[str]:
    return ["Sincerely,", "", "", "", SIGNATURE, _name(ctx), "", "Date signed: ____________"]


# --------------------------------------------------------- 164.524 request
def access_request(ctx) -> str:
    parts = _head(ctx, "Request for copies of my health records")
    parts += [
        "I am asking for copies of my own health records. I make this request under my "
        "right of access in the HIPAA Privacy Rule, 45 CFR 164.524.",
        "",
        "Please send me:",
        "",
        numbered(ctx.get("lines")),
        "",
        "How to send them. " + delivery_sentence(ctx),
        "",
        "When. The rule requires you to act on this request no later than 30 days after "
        "you receive it (45 CFR 164.524(b)(2)). If you cannot, you may take one extension "
        "of no more than 30 days, and only if you tell me in writing, within the first 30 "
        "days, the reason for the delay and the date by which you will act.",
        "",
        "Fees. Any fee must be reasonable and based on your cost. Under 45 CFR "
        "164.524(c)(4) it may include only the labor for copying, the supplies for a paper "
        "copy or for portable media if I ask for it, and postage if I ask you to mail the "
        "copy. Please tell me the amount before you charge it.",
        "",
        "If you deny any part of this request, please send me everything else I asked "
        "for, and tell me in writing the reason for the denial, whether I can have the "
        "denial reviewed, and how to file a complaint (45 CFR 164.524(d)).",
        "",
        "These records are also electronic health information. The federal information "
        "blocking rules (45 CFR Part 171) bar health care providers from practices that "
        "unreasonably interfere with a patient's access to it.",
        "",
        "If the law of my state gives me faster access or lower fees, I ask for those as "
        "well. If you need to confirm who I am, please contact me at the phone number or "
        "email address above.",
        "",
        "Thank you.",
        "",
    ]
    return "\n".join(parts + _close(ctx)) + "\n"


# ---------------------------------------------------------- second request
def _basis(kind: str) -> tuple[str, str, str, int]:
    """(what was asked, the rule, the paragraph with the time limit, days)."""
    if kind == "amendment":
        return ("to amend my health record", "45 CFR 164.526",
                "45 CFR 164.526(b)(2)", RESPONSE_DAYS["amendment"])
    return ("for copies of my own health records, under my right of access in the "
            "HIPAA Privacy Rule", "45 CFR 164.524", "45 CFR 164.524(b)(2)",
            RESPONSE_DAYS["access"])


def _sent_how(req) -> str:
    return SENT_HOW_WORDS.get(req.get("sent_how") or "", "")


def _days_since(req, today) -> int | None:
    from .gaps import _days_between  # same date arithmetic as the gap rules
    return _days_between(req.get("sent_on"), today)


def second_request(ctx) -> str:
    req = ctx.get("request") or {}
    kind = req.get("kind") or "access"
    asked, rule, limit, days = _basis(kind)
    today = ctx.get("today") or ""
    due = req.get("due_on") or ""
    overdue = bool(due and today and today > due)
    since = _days_since(req, today)
    subject = ("SECOND REQUEST to amend my health record" if kind == "amendment"
               else "SECOND REQUEST for copies of my health records")
    parts = _head(ctx, subject)
    if kind == "amendment":
        first = (f"This is my second request. On {_date_or_ask(req.get('sent_on'))} I sent "
                 f"you a written request{_sent_how(req)} {asked}, under the HIPAA Privacy "
                 f"Rule, {rule}.")
        waiting = "your answer"
        nothing = "an answer, a written denial, or a written notice that you need more time"
    else:
        first = (f"This is my second request. On {_date_or_ask(req.get('sent_on'))} I sent "
                 f"you a written request{_sent_how(req)} {asked}, {rule}.")
        waiting = "the records"
        nothing = ("the records, a written denial, or a written notice that you need "
                   "more time")
    refused = req.get("status") == "refused"
    if refused:
        # they answered: the letter cites their refusal and never says none came
        when = long_date(req.get("closed_on"))
        state = (f"You {'denied' if kind == 'amendment' else 'refused'} it"
                 + (f" on {when}." if when else "."))
    elif req.get("status") == "partial":
        state = "I have received only part of what I asked for."
    elif overdue and since is not None:
        state = f"It is now {since} days later and I have not received {nothing}."
    else:
        state = f"I have not yet received {waiting}."
    parts += [f"{first} {state}", ""]
    if refused and kind == "amendment":
        parts += [
            "If you still deny any part of my request, please tell me in writing the reason, "
            "how I can file a statement of disagreement, and how I can file a complaint (45 "
            "CFR 164.526(d)(1)).", ""]
    elif refused:
        parts += [
            "If you still deny any part of my request, please send me everything else I "
            "asked for, and tell me in writing the reason for the denial, whether I can have "
            "the denial reviewed, and how to file a complaint (45 CFR 164.524(d)).", ""]
    else:
        if req.get("extended"):
            parts += [
                "You told me you needed more time. The rule allows one extension of no more "
                f"than {EXTENSION_DAYS} days ({limit}).", ""]
        ends = "ended" if overdue else "ends"
        parts += [
            f"The rule requires you to act on a request no later than {days} days after you "
            f"receive it ({limit})."
            + (f" By my count that time {ends} on {long_date(due)}." if long_date(due) else ""),
            "",
        ]
    if kind == "amendment":
        parts += ["I am still asking you to make the amendment described in my first "
                  "request, a copy of which is enclosed.", ""]
    else:
        parts += ["I am still asking for:", "", numbered(ctx.get("lines")), "",
                  delivery_sentence(ctx), ""]
    parts += [
        f"Please answer within {SECOND_REQUEST_REPLY_DAYS} days of the date of this letter. "
        "If I do not hear from you, I intend to file a complaint with the Office for Civil "
        "Rights at the U.S. Department of Health and Human Services (45 CFR 160.306).",
        "",
    ]
    if kind != "amendment":
        parts += ["A copy of my first request is enclosed.", ""]
    return "\n".join(parts + _close(ctx)) + "\n"


# ------------------------------------------------- complaint to the regulator
def complaint(ctx) -> str:
    req = ctx.get("request") or {}
    kind = req.get("kind") or "access"
    today = ctx.get("today") or ""
    holder = _holder(ctx)
    s = ctx.get("sender") or {}
    h = ctx.get("holder") or {}
    since = _days_since(req, today)
    days = RESPONSE_DAYS["amendment" if kind == "amendment" else "access"]
    due = req.get("due_on") or ""
    # while the time limit still runs (the due day itself is in time) there is
    # no late answer to complain of: the letter alleges no breach, says when
    # the limit ends, and leaves the grounds for the person to write
    early = req.get("status") in ("requested", "partial") and bool(due and today) and today <= due
    # an answered request (the records came, the correction was accepted): the
    # letter says so, never says that nothing came, alleges no breach and
    # leaves the grounds for the person to write
    answered = req.get("status") == "received"
    plain = early or answered
    contact = [c for c in (_clean(s.get("phone")), _clean(s.get("email"))) if c]
    parts = [
        "Complaint to the Office for Civil Rights",
        "U.S. Department of Health and Human Services",
        "",
        long_date(today),
        "",
        f"From: {_name(ctx)}",
        *(_clean(s.get("address")) or ASK["address"]).splitlines(),
        " | ".join(contact) if contact else ASK["contact"],
        "",
        f"About: {holder}",
        *(_clean(h.get("address")) or ASK["holder_address"]).splitlines(),
        "",
    ]
    if kind == "amendment":
        parts += [
            (f"I am filing this complaint under 45 CFR 160.306 about my request to {holder} "
             "to amend my health record under the HIPAA Privacy Rule, 45 CFR 164.526."
             if plain else
             f"I am filing this complaint under 45 CFR 160.306. I believe {holder} has not "
             "followed the HIPAA Privacy Rule's requirements for a request to amend a "
             "health record, 45 CFR 164.526."),
            "", "What happened", "",
            f"On {_date_or_ask(req.get('sent_on'))} I sent {holder} a written "
            f"request{_sent_how(req)} to amend the health record it keeps about me.",
        ]
    else:
        parts += [
            (f"I am filing this complaint under 45 CFR 160.306 about my request to {holder} "
             "under the HIPAA Privacy Rule's right of access, 45 CFR 164.524."
             if plain else
             f"I am filing this complaint under 45 CFR 160.306. I believe {holder} has not "
             "followed the HIPAA Privacy Rule's right of access, 45 CFR 164.524."),
            "", "What happened", "",
            f"On {_date_or_ask(req.get('sent_on'))} I sent {holder} a written "
            f"request{_sent_how(req)} for copies of my own health records. I asked for:",
            "", numbered(ctx.get("lines")),
        ]
    parts.append("")
    if long_date(req.get("second_on")):
        # BALM knows when the second letter was written, not whether it went out
        parts += [f"On {long_date(req.get('second_on'))} I sent a second written request. "
                  f"{ASK['second_check']}", ""]
    if req.get("extended"):
        when = long_date(req.get("extension_noted_on"))
        parts += [f"{holder} told me it needed more time" + (f" on {when}." if when else "."), ""]
    if req.get("status") == "refused":
        when = long_date(req.get("closed_on"))
        parts += [f"{holder} refused my request" + (f" on {when}." if when else "."), ""]
    elif answered:
        when = long_date(req.get("closed_on"))
        if kind == "amendment":
            parts += [f"{holder} accepted my request" + (f" on {when}." if when else "."), ""]
        else:
            parts += [(f"By {when} I had received" if when else "I have received")
                      + " the records I asked for.", ""]
    else:
        what = ("an answer" if kind == "amendment"
                else "all of the records" if req.get("status") == "partial"
                else "the records")
        after = f", {since} days after my request," if since is not None and since > 0 else ""
        parts += [f"As of {long_date(today)}{after} I have not received {what}, and I "
                  "have not received a written denial."
                  + (f" By my count the time limit for an answer ends on {long_date(due)}, so "
                     "it has not passed yet." if early else ""), ""]
    parts += ["Why I believe this breaks the rule", ""]
    if plain:
        parts += [ASK["grounds"]]
    elif req.get("status") == "refused" and kind == "amendment":
        parts += [
            "45 CFR 164.526(d)(1) requires a denial of a request for amendment to be in "
            "writing and in plain language, and to give the reason for it, how to file a "
            "statement of disagreement, and how to file a complaint."]
    elif req.get("status") == "refused":
        parts += [
            "45 CFR 164.524 gives a person the right to copies of their own health "
            "records, with narrow exceptions. 45 CFR 164.524(d) requires a covered entity "
            "that denies a request to give the person everything else that was asked "
            "for, and to give a written denial in plain language with the reason for it."]
    elif kind == "amendment":
        parts += [
            f"45 CFR 164.526(b)(2) requires a covered entity to act on a request for "
            f"amendment no later than {days} days after it receives the request. It may "
            f"take one extension of no more than {EXTENSION_DAYS} days, and only if, "
            f"within the first {days} days, it gives the person a written statement of "
            "the reason for the delay and the date by which it will act."]
    else:
        parts += [
            f"45 CFR 164.524(b)(2) requires a covered entity to act on a request for "
            f"access no later than {days} days after it receives the request. It may take "
            f"one extension of no more than {EXTENSION_DAYS} days, and only if, within "
            f"the first {days} days, it gives the person a written statement of the "
            "reason for the delay and the date by which it will act."]
    wanted = ("act on my request to amend my record" if kind == "amendment"
              else "give me the records I asked for")
    parts += [
        "", "What I am asking for", "",
        "I ask the Office for Civil Rights to review this"
        + ("." if answered else f" and to have {holder} {wanted}."),
        "",
        f"I have copies of what I sent and a dated log of my contacts with {holder}. I "
        "can send them.",
        "", "", SIGNATURE, _name(ctx), "", "Date signed: ____________",
    ]
    return "\n".join(parts) + "\n"


# ------------------------------------------------------- 164.526 amendment
def _record_line(am) -> str:
    record = _clean(am.get("record")) or ASK["record"]
    when = long_date(am.get("record_date"))
    return f"{record} (dated {when})" if when else record


def amendment_request(ctx) -> str:
    am = ctx.get("amendment") or {}
    parts = _head(ctx, "Request to amend my health record")
    parts += [
        "I am asking you to amend the health record you keep about me. I make this "
        "request under the HIPAA Privacy Rule, 45 CFR 164.526.",
        "",
        f"The record: {_record_line(am)}",
    ]
    if am.get("mode") == "statement":
        parts += [
            "",
            "Please add this statement to my record, with the entry named above:",
            "",
            f'"{_clean(am.get("proposed")) or ASK["proposed_statement"]}"',
        ]
    else:
        parts += [
            f"What it says now: {_clean(am.get('current')) or ASK['current']}",
            f"What it should say: {_clean(am.get('proposed')) or ASK['proposed_correction']}",
        ]
    parts += [
        "",
        f"Why: {_clean(am.get('reason')) or ASK['reason']}",
        "",
        "When. The rule requires you to act on this request no later than 60 days after "
        "you receive it (45 CFR 164.526(b)(2)). If you cannot, you may take one extension "
        "of no more than 30 days, and only if you tell me in writing, within the first 60 "
        "days, the reason for the delay and the date by which you will act.",
        "",
        "If you accept this request, please tell me, and make the amendment by adding it "
        "to the records it affects or linking it to them (45 CFR 164.526(c)(1)). Please "
        "also send the amendment to the people I name who have received this "
        "information, and to others, including your business associates, who you know "
        "have it and may rely on it (45 CFR 164.526(c)(3))."
        + (f" The people I ask you to tell: {_clean(am.get('tell'))}." if _clean(am.get("tell")) else ""),
        "",
        "If you deny any part of this request, please tell me in writing the reason, how "
        "I can file a statement of disagreement, and how I can file a complaint (45 CFR "
        "164.526(d)(1)). If you deny it and I do not file a statement of disagreement, I "
        "ask you to include this request and your denial with any future disclosure of "
        "the information it concerns (45 CFR 164.526(d)(1)(iii)).",
        "",
    ]
    return "\n".join(parts + _close(ctx)) + "\n"


def disagreement(ctx) -> str:
    am = ctx.get("amendment") or {}
    req = ctx.get("request") or {}
    denied = long_date(req.get("closed_on"))
    parts = _head(ctx, "Statement of disagreement")
    parts += [
        "I disagree with your decision to deny my request to amend my health record. This "
        "is my written statement of disagreement under the HIPAA Privacy Rule, 45 CFR "
        "164.526(d)(2).",
        "",
        f"My request: on {_date_or_ask(req.get('sent_on'))} I asked you to amend this "
        f"record: {_record_line(am)}.",
        "Your decision: you denied it" + (f" on {denied}." if denied else "."),
        "",
        f"Why I disagree: {_clean(ctx.get('disagree')) or ASK['disagree']}",
        "",
        "The rule requires you to attach or link this statement, with my request and your "
        "denial, to the record it concerns (45 CFR 164.526(d)(4)), and to include them, or "
        "an accurate summary of them, with any later disclosure of that information (45 "
        "CFR 164.526(d)(5)).",
        "",
        "If you write a rebuttal to this statement, please send me a copy, as 45 CFR "
        "164.526(d)(3) requires.",
        "",
    ]
    return "\n".join(parts + _close(ctx)) + "\n"


_BUILDERS = {
    "request": access_request, "second": second_request, "complaint": complaint,
    "amendment": amendment_request, "disagreement": disagreement,
}


def build(kind: str, ctx: dict) -> dict:
    """{kind, title, text} for one letter. `ctx`: today, sender, holder, lines,
    delivery, request (kind, status, sent_on, sent_how, extended, due_on,
    closed_on, second_on, extension_noted_on), amendment, disagree."""
    if kind not in _BUILDERS:
        raise ValueError("unknown letter")
    return {"kind": kind, "title": TITLES[kind], "text": _BUILDERS[kind](ctx)}


def open_prompts(text: str) -> list[str]:
    """The bracketed prompts still in a letter (fields left to fill in)."""
    known = set(ASK.values())
    return [m for m in re.findall(r"\[[^\[\]\n]{3,120}\]", text or "") if m in known]


# ------------------------------------------------------------ printable page
_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
body {{ font: 12pt/1.45 Georgia, "Times New Roman", serif; color: #111; background: #fff;
  max-width: 7in; margin: 0.75in auto; padding: 0 0.25in; }}
pre {{ white-space: pre-wrap; overflow-wrap: anywhere; font: inherit; margin: 0; }}
.note {{ font: 10pt/1.4 system-ui, sans-serif; color: #444; border: 1px solid #bbb;
  border-radius: 6px; padding: 8px 12px; margin: 0 0 24px; }}
@page {{ margin: 1in; }}
@media print {{ .note {{ display: none; }} body {{ margin: 0; max-width: none; padding: 0; }} }}
</style></head>
<body>
<p class="note">Prepared with BALM. This is a template, not legal advice. It uses United
States federal rules; your state may give you more. Read it through, print it, then sign
and date it. This note does not print.</p>
<pre>{body}</pre>
</body></html>
"""


def printable_html(title: str, text: str) -> bytes:
    """A page that prints as the letter: the text exactly as written."""
    return _PAGE.format(title=html.escape(title or "Letter"),
                        body=html.escape(text or "")).encode("utf-8")
