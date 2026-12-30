"""balm.lanes.case.wording — the one optional model pass over the doctor sheet.

The sheet is assembled without a model (sheet.assemble). When the person asks
for it, and has given the `ai_processing` and `swarm` consents, one call to
the chat model may shorten the wording of the lines that were read from their
records. Nothing else is sent: not the person's own words, not AI text they
released, not lines they edited or removed.

The model's reply is never trusted. Every rewritten line goes through
sheet.trace_guard: a sentence with a word or a number that is not in the line
it rewrites is dropped; a rewrite that loses a number or a word that carries
meaning, adds or loses a "no", or grows longer is refused whole and the line
keeps the wording the records gave it. What is left for the model to do is
small on purpose: drop filler, reorder. A line that was shortened is marked as
such, keeps its original, and can be put back by the person with one tap.
"""
from __future__ import annotations

import re

from . import sheet as sheet_mod

PURPOSE = "case_sheet_wording"
MAX_LINES = 60            # lines sent in the one call
MAX_LINE_CHARS = 600      # a longer line is left as it is
MAX_OUTPUT_TOKENS = 6000  # room for the model's thinking and at most MAX_LINES short lines

SYSTEM = (
    "You shorten lines on a one-page sheet a patient takes to a doctor's visit. "
    "Every line was read from the patient's own medical records. "
    "Rules, all of them strict:\n"
    "1. Use only words and numbers that are already in the line. Add nothing: no new fact, "
    "no explanation, no meaning of a result, no advice, no diagnosis.\n"
    "2. Keep every word that carries meaning: every name, number, unit, date, route, place, "
    "and small words such as \"with\", \"by\", \"at\", \"since\", \"no\" and \"not\". "
    "Never turn a finding around.\n"
    "3. You may leave out only filler (\"the\", \"a\", \"is\", \"are\", \"usual\", \"marked\", "
    "\"their\") and you may change the order of the words.\n"
    "4. The result must still read as a natural phrase a patient can say aloud, not as a "
    "telegram. It may never get longer.\n"
    "5. A line that is already short and plain comes back unchanged. Most lines are."
)
OUTPUT_CONTRACT = (
    "Answer with the lines only, one per line. Start each with the tag of the line it "
    "replaces and a colon, in the form  <tag>: <the line, shortened>  . Give every tag "
    "once. No other text."
)
_TAGGED = re.compile(r"^\s*[*`\[(]*L(\d+)[\])*`]*\s*[:.)\-–—]\s*(.+?)\s*$")


class Unreadable(Exception):
    """The model answered, but no line of its answer could be matched to a line sent."""


def pick(model: dict) -> list[dict]:
    """The lines one pass sends: those sheet.tightenable allows, short enough,
    at most MAX_LINES. A line already shortened is sent in its original wording."""
    out = []
    for line in sheet_mod.tightenable(model):
        base = line.get("original", line["text"]) if line.get("tightened") else line["text"]
        if len(base) <= MAX_LINE_CHARS:
            out.append({"id": line["id"], "text": base})
    return out[:MAX_LINES]


def build_messages(lines: list[dict]) -> tuple[list[dict], dict]:
    """(chat messages, {tag: line id})."""
    tags = {f"L{i}": line["id"] for i, line in enumerate(lines, 1)}
    body = "\n".join(f"L{i}: {line['text']}" for i, line in enumerate(lines, 1))
    return ([{"role": "system", "content": SYSTEM},
             {"role": "user", "content": f"Lines:\n{body}\n\n{OUTPUT_CONTRACT}"}], tags)


def parse_reply(text: str, tags: dict) -> dict:
    """{line id: rewritten text} for every tagged line of the reply that names
    a tag that was sent. Anything else in the reply is ignored."""
    out: dict = {}
    for raw in str(text or "").splitlines():
        m = _TAGGED.match(raw)
        if not m:
            continue
        lid = tags.get(f"L{int(m.group(1))}")
        if lid and lid not in out:
            out[lid] = m.group(2).strip().strip("`*").strip()
    return out


NOTHING_TO_DO = {"status": "nothing_to_do", "lines": 0, "tightened": 0, "unchanged": 0,
                 "kept_original": 0, "dropped": [], "model": ""}


def propose(ai, model: dict, *, user_id: str) -> dict | None:
    """The one model call, over the lines `pick` chooses from a sheet's
    content; `model` is not changed. Returns {rewrites: {line id: text},
    sent: {line id: the text sent}, model}, or None when no line qualifies
    (no call is made). Raises Unreadable when the answer held no line that
    could be matched; the AI client's own errors pass through."""
    lines = pick(model)
    if not lines:
        return None
    messages, tags = build_messages(lines)
    result = ai.chat(messages, role="chat", max_tokens=MAX_OUTPUT_TOKENS, temperature=0.1,
                     purpose=PURPOSE, user_id=user_id)
    rewrites = parse_reply(result.text, tags)
    if not rewrites:
        raise Unreadable("no tagged line in the model's answer")
    return {"rewrites": rewrites, "sent": {line["id"]: line["text"] for line in lines},
            "model": str(getattr(result, "model", "") or "")}


def apply(model: dict, proposal: dict) -> dict:
    """Put a proposal through the guard on a sheet's content (updated in
    place) and return the report. Only a line still worded as it was sent is
    touched: one the person rewrote, took off or put back while the model was
    answering stays as they left it (ERRATA E41)."""
    still = {line["id"]: line["text"] for line in pick(model)}
    sent = proposal.get("sent") or {}
    rewrites = {lid: text for lid, text in (proposal.get("rewrites") or {}).items()
                if lid in still and still[lid] == sent.get(lid)}
    report = sheet_mod.apply_wording(model, rewrites)
    report["status"] = "tightened" if report["tightened"] else "unchanged"
    report["model"] = str(proposal.get("model") or "")
    report["answered"] = len(proposal.get("rewrites") or {})
    return report


def tighten(ai, model: dict, *, user_id: str) -> dict:
    """Run the pass on a sheet's content (updated in place) and return the
    report: {status, lines, tightened, unchanged, kept_original, dropped,
    model}. status "tightened": at least one line is shorter now; "unchanged":
    the model's answer was read and nothing of it was kept; "nothing_to_do":
    no line qualifies, and no call was made. Raises Unreadable when the answer
    held no line that could be matched; the AI client's own errors pass through."""
    proposal = propose(ai, model, user_id=user_id)
    if proposal is None:
        return dict(NOTHING_TO_DO, dropped=[])
    return apply(model, proposal)
