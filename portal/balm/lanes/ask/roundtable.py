"""balm.lanes.ask.roundtable — the Round Table: one table before, during and
after a visit.

The person brings the same four things to every appointment and BALM keeps
them in one place, in this card's own encrypted space (the parent persists
the dict `space` under the account key; nothing here touches another table):

  - an agenda the person ordered (add, edit, tick, move up/down, delete);
  - a concise brief, built from the person's own items and the links to the
    records that carry them, which the person may rewrite in their own words
    (printable; BALM never interprets anything — it quotes and links only);
  - an interactive checklist;
  - notes taken in the session, kept only because the person added them
    (manual first, transcription only as an explicit opt-in the panel drives),
    deletable one by one or whole.

Plus: an encounter-note comparison (the person pastes the provider's note;
BALM says which agenda items and questions it speaks of and which it does
not, and rewrites nothing), open questions with an asked/answered lifecycle,
reviewable action proposals (nothing is confirmed without the person's own
decision — the panel then asks the parent to hand it to the Guardian), and a
draft clarification message that stays a draft: this lane never sends or
shares anything.

`handle(rc, body, records, space)` is the whole backend. It reads no database
and calls no model: `records` are the Ask corpus' Record objects the parent
already built, `space` is the owner/feature/revision-scoped dict, and every
op is validated here (closed sets, caps, membership, explicit patient
decisions, idempotent re-runs). `op:"view"` reads and changes nothing; every
other op mutates `space` in place and returns the fresh workspace, so the
panel can always refetch.
"""
from __future__ import annotations

import re

from balm.core.web import BadRequest, NotFoundE

from . import corpus

PHASES = ("before", "during", "after")
NOTE_SOURCES = ("manual", "transcription")
QUESTION_STATES = ("open", "asked", "answered")
PROPOSAL_STATES = ("proposed", "confirmed", "dismissed")

AGENDA_MAX, AGENDA_CHARS = 60, 300
CHECKLIST_MAX, CHECKLIST_CHARS = 60, 200
NOTES_MAX, NOTE_CHARS = 100, 4000
QUESTIONS_MAX, QUESTION_CHARS, ANSWER_CHARS = 60, 300, 2000
PROPOSALS_MAX, PROPOSAL_TITLE_CHARS = 40, 200
CLARIFY_CHARS, CLARIFY_TO_CHARS = 4000, 120
ENCOUNTER_CHARS = 20000
BRIEF_CHARS = 12000
EVIDENCE_MAX = 3
TOKEN_MIN = 4            # a word must be this long to speak for an item
STRONG_TOKEN = 6         # one word this long carries an item on its own

_KEY = re.compile(r"[a-z0-9]+")
_DAY = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
_HREF = re.compile(r"^/app/[a-z][a-z0-9-]*(?:#[A-Za-z0-9_.:=\-]{1,160})?$")

LIMITS = {
    "agenda": AGENDA_MAX, "checklist": CHECKLIST_MAX, "notes": NOTES_MAX,
    "questions": QUESTIONS_MAX, "proposals": PROPOSALS_MAX,
    "agenda_chars": AGENDA_CHARS, "checklist_chars": CHECKLIST_CHARS,
    "note_chars": NOTE_CHARS, "question_chars": QUESTION_CHARS,
    "answer_chars": ANSWER_CHARS, "proposal_title_chars": PROPOSAL_TITLE_CHARS,
    "clarify_chars": CLARIFY_CHARS, "encounter_chars": ENCOUNTER_CHARS,
    "brief_chars": BRIEF_CHARS,
}
_LISTS = ("agenda", "checklist", "notes", "questions", "proposals")
_EMPTY = {"phase": "before", "seq": 0, "agenda": [], "checklist": [], "notes": [],
          "questions": [], "proposals": [], "clarify": {"to": "", "text": ""},
          "encounter_note": "", "brief_text": ""}

# ------------------------------------------------------------------ reading
def _want_dict(body) -> dict:
    if not isinstance(body, dict):
        raise BadRequest("Send the action as an object.")
    return body


def _text(body: dict, key: str, cap: int, label: str, *, multiline: bool = False,
          default: str | None = None) -> str:
    value = body.get(key)
    if value is None and default is not None:
        return default
    if not isinstance(value, str):
        raise BadRequest(f"The {label} must be text.")
    if len(value.strip()) > cap:
        raise BadRequest(f"The {label} is too long (at most {cap} characters).")
    text = corpus.clean(value, cap) if multiline else corpus.one_line(value, cap)
    if not text:
        raise BadRequest(f"Write something for the {label} first.")
    return text


def _optional_text(body: dict, key: str, cap: int, label: str, *, multiline: bool = False) -> str:
    value = body.get(key)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise BadRequest(f"The {label} must be text.")
    if len(value.strip()) > cap:
        raise BadRequest(f"The {label} is too long (at most {cap} characters).")
    return corpus.clean(value, cap) if multiline else corpus.one_line(value, cap)


def _one_of(value, allowed: tuple[str, ...], label: str) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise BadRequest(f"The {label} must be one of: {', '.join(allowed)}.")
    return value


def _bool(body: dict, key: str, label: str) -> bool:
    value = body.get(key)
    if not isinstance(value, bool):
        raise BadRequest(f"The {label} must be yes or no.")
    return value


def _day_ok(value) -> str:
    """'' (no day) or a real YYYY-MM-DD day — a proposal's due date only."""
    if not isinstance(value, str):
        raise BadRequest("The due date must be text, or empty for none.")
    s = value.strip()
    if not s:
        return ""
    m = _DAY.fullmatch(s)
    if not m or not (1 <= int(m.group(2)) <= 12 and 1 <= int(m.group(3)) <= 31):
        raise BadRequest("The due date must be empty or a day written YYYY-MM-DD.")
    return s


def _item_id(body: dict, space: dict, key: str, prefix: str) -> dict:
    """The one item with this id, or NotFoundE — nothing else is touched."""
    rid = body.get("id")
    if not isinstance(rid, str) or not rid:
        raise BadRequest("Name which item this is about.")
    for item in space.get(key) or []:
        if item.get("id") == rid:
            return item
    raise NotFoundE("That item is not on the list — it may have been deleted.")


def _same_words(a: str, b: str) -> bool:
    return " ".join(str(a).lower().split()) == " ".join(str(b).lower().split())


def _add(space: dict, prefix: str, key: str, item: dict, cap: int, label: str,
         dup_field: str | None = "text") -> dict:
    items = space[key]
    if len(items) >= cap:
        raise BadRequest(f"This list is full ({cap} {label}s). Remove one first.")
    if dup_field and any(_same_words(old.get(dup_field, ""), item[dup_field]) for old in items):
        raise BadRequest(f"That {label} is already on the list.")
    space["seq"] = int(space.get("seq", 0)) + 1
    item["id"] = f"{prefix}{space['seq']}"
    items.append(item)
    return item


# ------------------------------------------------------------- evidence
def _tokens(text) -> set[str]:
    return {w for w in _KEY.findall(str(text or "").lower()) if len(w) >= TOKEN_MIN}


def _carries(item_tokens: set[str], record_tokens: set[str]) -> bool:
    shared = item_tokens & record_tokens
    return len(shared) >= 2 or any(len(w) >= STRONG_TOKEN for w in shared)


def _evidence(text: str, records) -> list[dict]:
    """Links to the records that actually carry these words — only from the
    records handed to this call, never an invented reference."""
    wanted = _tokens(text)
    if not wanted:
        return []
    scored: list[tuple[int, int, dict]] = []
    for order, record in enumerate(records or []):
        if not isinstance(record, dict) and not hasattr(record, "ref"):
            continue
        try:
            body_tokens = _tokens(f"{record.head()} {record.text}")
        except Exception:  # noqa: BLE001 — a malformed record simply links nothing
            continue
        shared = wanted & body_tokens
        if not (len(shared) >= 2 or any(len(w) >= STRONG_TOKEN for w in shared)):
            continue
        href = str(getattr(record, "href", "") or "")
        if not _HREF.match(href):
            card = str(getattr(record, "card", "") or "")
            href = f"/app/{card}" if re.fullmatch(r"[a-z][a-z0-9-]*", card) else ""
            if not _HREF.match(href):
                continue
        scored.append((-len(shared), order, {
            "ref": str(getattr(record, "ref", "")),
            "title": str(getattr(record, "title", "")),
            "date": str(getattr(record, "date", "")),
            "kind": str(getattr(record, "kind", "")),
            "card_title": corpus.CARD_TITLES.get(str(getattr(record, "card", "")),
                                                 str(getattr(record, "card", ""))),
            "href": href,
        }))
    scored.sort(key=lambda t: (t[0], t[1]))
    return [link for _score, _order, link in scored[:EVIDENCE_MAX]]


# ------------------------------------------------------------- rendering
def _brief_blocks(space: dict, records) -> list[dict]:
    blocks: list[dict] = []
    for item in space.get("agenda") or []:
        blocks.append({"kind": "agenda", "text": item.get("text", ""),
                       "done": bool(item.get("done")), "evidence": _evidence(item.get("text", ""), records)})
    for item in space.get("questions") or []:
        if item.get("status") in ("open", "asked"):
            blocks.append({"kind": "question", "text": item.get("text", ""), "status": item.get("status")})
    for item in space.get("proposals") or []:
        if item.get("state") == "confirmed":
            blocks.append({"kind": "action", "text": item.get("title", ""), "due": item.get("due", ""),
                           "evidence": _evidence(item.get("title", ""), records)})
    return blocks


def _comparison(space: dict, records) -> dict:
    note = space.get("encounter_note") or ""
    note_tokens = _tokens(note)
    out = {"note_present": bool(note), "covered": [], "missing": [],
           "asked_covered": [], "asked_missing": 0}
    if not note:
        return out
    for item in space.get("agenda") or []:
        (out["covered"] if _carries(_tokens(item.get("text", "")), note_tokens) else out["missing"]).append(
            {"id": item.get("id"), "text": item.get("text", ""), "done": bool(item.get("done"))})
    for item in space.get("questions") or []:
        if item.get("status") == "answered":
            continue
        if _carries(_tokens(item.get("text", "")), note_tokens):
            out["asked_covered"].append({"id": item.get("id"), "text": item.get("text", "")})
        else:
            out["asked_missing"] += 1
    return out


def _view(space: dict, records) -> dict:
    agenda = [{"id": i.get("id"), "text": i.get("text", ""), "done": bool(i.get("done")),
               "evidence": _evidence(i.get("text", ""), records)} for i in space.get("agenda") or []]
    checklist = [{"id": i.get("id"), "text": i.get("text", ""), "done": bool(i.get("done")),
                  "evidence": _evidence(i.get("text", ""), records)} for i in space.get("checklist") or []]
    notes = [{"id": i.get("id"), "text": i.get("text", ""),
              "source": i.get("source", "manual")} for i in space.get("notes") or []]
    questions = [{"id": i.get("id"), "text": i.get("text", ""),
                  "status": i.get("status", "open"), "answer": i.get("answer", "")}
                 for i in space.get("questions") or []]
    proposals = [{"id": i.get("id"), "title": i.get("title", ""), "due": i.get("due", ""),
                  "state": i.get("state", "proposed"), "handed": bool(i.get("handed"))}
                 for i in space.get("proposals") or []]
    clarify = space.get("clarify") or {"to": "", "text": ""}
    brief_text = space.get("brief_text") or ""
    return {
        "phase": space.get("phase") if space.get("phase") in PHASES else "before",
        "agenda": agenda, "checklist": checklist, "notes": notes,
        "questions": questions, "proposals": proposals,
        "clarify": {"to": clarify.get("to", ""), "text": clarify.get("text", "")},
        "encounter_note": space.get("encounter_note") or "",
        "comparison": _comparison(space, records),
        "brief": {"text": brief_text, "edited": bool(brief_text),
                  "blocks": _brief_blocks(space, records)},
        "counts": {key: len(space.get(key) or []) for key in _LISTS},
        "limits": dict(LIMITS),
    }


# ------------------------------------------------------------------ ops
def _normalize(space: dict) -> None:
    for key, value in _EMPTY.items():
        if key not in space or (key in _LISTS and not isinstance(space.get(key), list)):
            space[key] = list(value) if isinstance(value, list) else (dict(value) if isinstance(value, dict) else value)
    if space.get("phase") not in PHASES:
        space["phase"] = "before"
    if not isinstance(space.get("seq"), int):
        space["seq"] = 0


def handle(rc, body, records, space) -> dict:
    """One Round Table op. `op` missing or "view" reads without touching the
    space; anything else validates, mutates `space` in place and answers with
    the fresh workspace. No model, no database, no sending."""
    if not isinstance(space, dict):
        raise BadRequest("The workspace must be an object.")
    body = _want_dict(body)
    op = body.get("op", "view")
    if op is None:
        op = "view"
    if not isinstance(op, str):
        raise BadRequest("The action must be text.")
    if op == "view":
        return _view(space, records)

    _normalize(space)
    records = list(records) if isinstance(records, (list, tuple)) else []

    if op == "agenda_add":
        _add(space, "a", "agenda", {"text": _text(body, "text", AGENDA_CHARS, "agenda item"),
                                    "done": False}, AGENDA_MAX, "agenda")
    elif op == "agenda_edit":
        item = _item_id(body, space, "agenda", "a")
        item["text"] = _text(body, "text", AGENDA_CHARS, "agenda item")
    elif op == "agenda_done":
        item = _item_id(body, space, "agenda", "a")
        item["done"] = _bool(body, "done", "ticked state")
    elif op == "agenda_delete":
        item = _item_id(body, space, "agenda", "a")
        space["agenda"].remove(item)
    elif op == "agenda_move":
        item = _item_id(body, space, "agenda", "a")
        direction = _one_of(body.get("dir"), ("up", "down"), "direction")
        items = space["agenda"]
        at = items.index(item)
        to = at - 1 if direction == "up" else at + 1
        if to < 0:
            raise BadRequest("That item is already first.")
        if to >= len(items):
            raise BadRequest("That item is already last.")
        items[at], items[to] = items[to], items[at]
    elif op == "checklist_add":
        _add(space, "c", "checklist", {"text": _text(body, "text", CHECKLIST_CHARS, "checklist item"),
                                       "done": False}, CHECKLIST_MAX, "checklist", dup_field=None)
    elif op == "checklist_done":
        _item_id(body, space, "checklist", "c")["done"] = _bool(body, "done", "ticked state")
    elif op == "checklist_delete":
        space["checklist"].remove(_item_id(body, space, "checklist", "c"))
    elif op == "note_add":
        source = _one_of(body.get("source", "manual"), NOTE_SOURCES, "note source")
        _add(space, "n", "notes", {"text": _text(body, "text", NOTE_CHARS, "note", multiline=True),
                                   "source": source}, NOTES_MAX, "note", dup_field=None)
    elif op == "note_delete":
        space["notes"].remove(_item_id(body, space, "notes", "n"))
    elif op == "question_add":
        _add(space, "q", "questions", {"text": _text(body, "text", QUESTION_CHARS, "question"),
                                       "status": "open", "answer": ""}, QUESTIONS_MAX, "question")
    elif op == "question_update":
        item = _item_id(body, space, "questions", "q")
        status = _one_of(body.get("status"), QUESTION_STATES, "question state")
        if status == "answered":
            item["answer"] = _text(body, "answer", ANSWER_CHARS, "answer", multiline=True)
        elif body.get("answer") is not None and not isinstance(body.get("answer"), str):
            raise BadRequest("The answer must be text.")
        item["status"] = status
    elif op == "question_delete":
        space["questions"].remove(_item_id(body, space, "questions", "q"))
    elif op == "proposal_add":
        _add(space, "p", "proposals", {"title": _text(body, "title", PROPOSAL_TITLE_CHARS, "proposal title"),
                                       "due": _day_ok(body.get("due", "")),
                                       "state": "proposed", "handed": False},
             PROPOSALS_MAX, "proposal", dup_field="title")
    elif op == "proposal_confirm":
        item = _item_id(body, space, "proposals", "p")
        if body.get("decision") != "confirm":
            raise BadRequest("This is your decision: send your decision as 'confirm'.")
        item["state"] = "confirmed"          # idempotent: confirming again changes nothing
    elif op == "proposal_dismiss":
        item = _item_id(body, space, "proposals", "p")
        if body.get("decision") != "dismiss":
            raise BadRequest("This is your decision: send your decision as 'dismiss'.")
        item["state"] = "dismissed"
    elif op == "proposal_reopen":
        item = _item_id(body, space, "proposals", "p")
        item["state"] = "proposed"
        item["handed"] = False            # back for review: a re-send is a fresh explicit act
    elif op == "proposal_handoff":
        # The panel records here that its ctx.propose handoff to the Guardian SUCCEEDED.
        # Idempotent; only a confirmed step can ever be recorded as handed, so a failed
        # handoff leaves handed=False and the panel offers an explicit retry — never a
        # silent duplicate.
        item = _item_id(body, space, "proposals", "p")
        if item.get("state") != "confirmed":
            raise BadRequest("Only a step you confirmed can be recorded as sent to the Guardian.")
        item["handed"] = True
    elif op == "clarify_save":
        space["clarify"] = {"to": _optional_text(body, "to", CLARIFY_TO_CHARS, "recipient"),
                            "text": _text(body, "text", CLARIFY_CHARS, "message", multiline=True)}
    elif op == "clarify_clear":
        space["clarify"] = {"to": "", "text": ""}
    elif op == "encounter_note_set":
        space["encounter_note"] = _text(body, "text", ENCOUNTER_CHARS, "encounter note", multiline=True)
    elif op == "encounter_note_clear":
        space["encounter_note"] = ""
    elif op == "brief_edit":
        space["brief_text"] = _text(body, "text", BRIEF_CHARS, "brief", multiline=True)
    elif op == "brief_reset":
        space["brief_text"] = ""
    elif op == "phase_set":
        space["phase"] = _one_of(body.get("phase"), PHASES, "phase")
    elif op == "clear_all":
        if body.get("confirm") is not True:
            raise BadRequest("Clearing the whole table is your decision: confirm it first.")
        for key in _LISTS:
            space[key] = []
        space["clarify"] = {"to": "", "text": ""}
        space["encounter_note"] = ""
        space["brief_text"] = ""
        space["phase"] = "before"
    else:
        raise BadRequest("I don't know that action.")
    return _view(space, records)
