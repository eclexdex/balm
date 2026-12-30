"""The parts of a swarm run that make the whole more than its seats (ERRATA E26).

No model is called here. This module reads what the models returned and keeps
the run's shared state honest in code:

  memo        a seat's reasoning beside its claims, and what it could not determine
  quote check whether the words a seat says it copied from a record are in that record
  responses   a seat's answers to specific claims of other seats (they become claims)
  issues      named disagreements, worked until resolved or explicitly left open
  table       the differential: explanation, evidence for and against, what would
              confirm or exclude it, urgency if true; later rounds UPDATE it, and
              what changed is worked out here, not taken from the model's word
  checks      the skeptic's verdict on each claim against the record text
  write-ups   the referee's independent drafts, compared on the fixed points
  answer      what the person reads: never an instruction about a medicine, and
              always a sentence on when to seek care
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from . import claims as claims_mod
from . import litquery as litquery_mod
from .claims import Claim, _extract_json, _line

URGENCY = ("emergency", "urgent", "soon", "routine")
STANDINGS = ("leading", "possible", "unlikely", "excluded")
ISSUE_STATUS = ("open", "resolved", "left_open")
MAX_ROWS = 10
MAX_ISSUES = 16
MAX_MEMO_CHARS = 2000
ROW_FIELDS = ("explanation", "standing", "for", "for_claims", "against", "against_claims",
              "confirm_or_exclude", "urgency_if_true")
REFERENCE_FIELDS = frozenset(("for_claims", "against_claims"))  # which claims a row points at
LEFT_OPEN_WORDS = "Not settled in the rounds this review ran."


def _strs(value, cap: int, limit: int) -> list[str]:
    if not isinstance(value, list):
        return []
    return [_line(v, cap) for v in value if isinstance(v, (str, int, float)) and str(v).strip()][:limit]


def _indexes(value, n_claims: int, limit: int = 40) -> list[int]:
    if not isinstance(value, list):
        return []
    out: list[int] = []
    for v in value:
        if type(v) is int and 0 <= v < n_claims and v not in out:
            out.append(v)
    return out[:limit]


# ------------------------------------------------------------------ replies
@dataclass
class Reply:
    """One seat's reply to one call, read tolerantly: anything missing is empty."""
    claims: list[Claim] = field(default_factory=list)
    memo: str = ""
    could_not_determine: list[str] = field(default_factory=list)
    responses: list[Claim] = field(default_factory=list)
    issue_positions: list[dict] = field(default_factory=list)   # {id, position, cites}
    changed_mind: list[dict] = field(default_factory=list)      # {claim, now, because}
    questions: list[dict] = field(default_factory=list)         # asked of another seat: {to, question, about}
    answers: list[tuple] = field(default_factory=list)          # (question id, claim, cannot_tell)
    obj: dict = field(default_factory=dict)                     # the reply as parsed (round-specific fields)


def parse_reply(raw_text: str, agent: str, round: str, roles: tuple | list = (),
                kept: list[Claim] | None = None) -> Reply:
    """A seat's reply -> its claims, memo and (in a deliberation round) its
    responses, issue positions and changes of mind. `kept` are the claims on
    the board: a response may answer only one of them, and never the seat's own."""
    obj = _extract_json(raw_text or "")
    if not isinstance(obj, dict):
        return Reply()
    out = Reply(obj=obj)
    out.claims = claims_mod.parse_agent_output(raw_text, agent, round=round, roles=roles)
    for c in out.claims:  # a plain claim answers nobody by index
        c.to, c.position = None, ""
    out.memo = " ".join(str(obj.get("memo") or "").split())[:MAX_MEMO_CHARS] if isinstance(obj.get("memo"), str) else ""
    out.could_not_determine = _strs(obj.get("could_not_determine"), 300, 12)
    kept = kept or []
    for item in (obj.get("responses") if isinstance(obj.get("responses"), list) else [])[:claims_mod.MAX_CLAIMS_PER_REPLY]:
        if not isinstance(item, dict):
            continue
        to = item.get("to")
        position = str(item.get("position", "")).strip().lower()
        if type(to) is not int or not 0 <= to < len(kept) or kept[to].agent == agent or position not in claims_mod.POSITIONS:
            continue
        claim = Claim.from_dict({
            "text": item.get("text") or item.get("reason"), "cites": item.get("cites"),
            "quote": item.get("quote"), "confidence": item.get("confidence", 0.6),
            "stance": "dissent" if position == "disagree" else "support",
            "kind": "inference", "to": to, "position": position}, agent=agent, round=round, roles=roles)
        if claim is not None:
            claim.about = kept[to].agent if kept[to].agent in set(roles or ()) else ""
            out.responses.append(claim)
    for item in (obj.get("issues") if isinstance(obj.get("issues"), list) else [])[:MAX_ISSUES]:
        if isinstance(item, dict) and str(item.get("id", "")).strip() and str(item.get("position", "")).strip():
            cites = [c for c in item.get("cites", []) if isinstance(c, str)][:claims_mod.MAX_CITES] \
                if isinstance(item.get("cites"), list) else []
            out.issue_positions.append({"id": _line(item.get("id"), 12).upper(),
                                        "position": _line(item.get("position"), 400), "cites": cites})
    for item in (obj.get("changed_mind") if isinstance(obj.get("changed_mind"), list) else [])[:12]:
        if not isinstance(item, dict) or not str(item.get("now", "")).strip():
            continue
        idx = item.get("claim")
        if type(idx) is int and 0 <= idx < len(kept) and kept[idx].agent == agent:
            out.changed_mind.append({"claim": idx, "now": _line(item.get("now"), 300),
                                     "because": _line(item.get("because"), 300)})
    for item in (obj.get("questions") if isinstance(obj.get("questions"), list) else [])[:8]:
        # a few past the limit are read so that the ledger can count them as dropped
        if not isinstance(item, dict) or not str(item.get("question", "")).strip() or not str(item.get("to", "")).strip():
            continue
        about = item.get("about")
        if type(about) is not int:
            about = _line(about, 12).upper() if isinstance(about, str) and about.strip() else None
        out.questions.append({"to": str(item["to"]).strip().lower()[:40], "question": _line(item["question"], 400),
                              "about": about})
    for item in (obj.get("answers") if isinstance(obj.get("answers"), list) else [])[:12]:
        if not isinstance(item, dict) or not str(item.get("id", "")).strip():
            continue
        cannot = item.get("cannot_tell") is True
        text = " ".join(str(item.get("text") or item.get("answer") or "").split())
        would = _line(item.get("would_tell"), 300)
        if cannot and would and would.lower() not in text.lower():
            text = (text.rstrip(".") + ". " if text else "The records cannot tell. ") + "What would tell: " + would
        claim = Claim.from_dict({"text": text, "cites": item.get("cites"), "quote": item.get("quote"),
                                 "confidence": item.get("confidence", 0.6), "kind": "inference"},
                                agent=agent, round=round, roles=roles)
        if claim is not None and claim.text:
            claim.answers = _line(item.get("id"), 8).upper()
            out.answers.append((claim.answers, claim, cannot))
    return out


# ------------------------------------------------- questions between seats
# A seat may put a question to another seat by name (at most two a turn). The
# ledger is kept in code: who asked whom what, and what became of it. A
# question is closed only by an answer that survives the citation guard and
# whose quoted words are in the record ("the records cannot tell, and this is
# what would" is such an answer). A question to a seat that is not there is
# dropped and counted: it is never sent to somebody else.
MAX_QUESTIONS_PER_TURN = 2
MAX_QUESTIONS = 40
QUESTION_STATUS = ("open", "answered", "cannot_tell", "left_open")
DROP_REASONS = ("unknown_seat", "not_answering", "self", "over_limit", "repeat", "no_round")


def ask_questions(ledger: list[dict], dropped: dict, asked: list[dict], asker: str, pass_n: int,
                  known: set[str], answering: set[str], open_to_new: bool = True) -> int:
    """Put a seat's questions on the ledger. `known` are the names of every
    seat there is, `answering` the seats that take a turn in deliberation. ->
    how many were added; every other one is counted in `dropped` by reason."""
    added = 0

    def drop(reason: str) -> None:
        dropped[reason] = dropped.get(reason, 0) + 1

    for item in asked:
        to = item["to"]
        if not open_to_new:
            drop("no_round")       # no round is left in which it could be answered
        elif to == asker:
            drop("self")
        elif to not in known:
            drop("unknown_seat")
        elif to not in answering:
            drop("not_answering")  # sits out, did not report, or does not speak in deliberation
        elif added >= MAX_QUESTIONS_PER_TURN or len(ledger) >= MAX_QUESTIONS:
            drop("over_limit")
        elif any(q["to"] == to and q["question"].lower() == item["question"].lower() for q in ledger):
            drop("repeat")
        else:
            ledger.append({"id": _next_id("Q", {q["id"] for q in ledger}), "from": asker, "to": to,
                           "question": item["question"], "about": item.get("about"), "asked_pass": pass_n,
                           "status": "open", "answered_pass": None, "answer": None, "tries": 0})
            added += 1
    return added


def open_questions(ledger: list[dict], to: str | None = None) -> list[dict]:
    return [q for q in ledger if q["status"] == "open" and (to is None or q["to"] == to)]


def close_question(ledger: list[dict], qid: str, seat: str, claim_index: int, cannot_tell: bool, pass_n: int) -> bool:
    """Close the open question `qid` with the kept claim that answers it. Only
    the seat it was put to can close it."""
    for q in ledger:
        if q["id"] == qid and q["status"] == "open" and q["to"] == seat:
            q.update(status="cannot_tell" if cannot_tell else "answered", answered_pass=pass_n, answer=claim_index)
            return True
    return False


def leave_questions_open(ledger: list[dict]) -> int:
    left = open_questions(ledger)
    for q in left:
        q["status"] = "left_open"
    return len(left)


def add_issue(issues: list[dict], title: str, question: str, status: str, resolution: str, pass_n: int) -> dict | None:
    """An issue the run itself records (the comparison of the explanations did
    not single one out). None when the list is full."""
    if len(issues) >= MAX_ISSUES:
        return None
    issue = {"id": _next_id("I", {i["id"] for i in issues}), "title": _line(title, 120),
             "question": _line(question, 300), "claims": [], "seats": [], "status": status,
             "resolution": _line(resolution, 400), "positions": [], "opened_pass": pass_n,
             "closed_pass": pass_n if status != "open" else None}
    issues.append(issue)
    return issue


# -------------------------------------------------------------- quote check
_TOKEN = re.compile(r"[a-z]+|\d+(?:[.,/:-]\d+)*")
_JOINING = frozenset("a an and are as at by for from in is of on or the to was were with".split())


def _tokens(text: str) -> list[str]:
    return _TOKEN.findall(str(text or "").lower())


def _window_has(need: Counter, hay: list[str], width: int) -> bool:
    """True when some run of at most `width` tokens of `hay` holds every token
    of `need`, as often as `need` has it."""
    missing = sum(need.values())
    have: Counter = Counter()
    left = 0
    for right, tok in enumerate(hay):
        if tok in need:
            have[tok] += 1
            if have[tok] <= need[tok]:
                missing -= 1
        while right - left + 1 > width:
            gone = hay[left]
            if gone in need:
                if have[gone] <= need[gone]:
                    missing += 1
                have[gone] -= 1
            left += 1
        if missing == 0:
            return True
    return False


def quote_check(quote: str, cites: list[str], texts: dict[str, list[str]]) -> str:
    """Are the words a seat says it copied from a record in that record?

    `texts` maps a cite ("record:<id>" / "pmid:<n>") to the tokens of what the
    run read of it. "found": the quote's words and numbers stand together in a
    cited source (a record renders "name: X; value: 9" where the seat writes
    "X 9", so they need not be adjacent, only close). "partly": every number of
    the quote and most of its words are somewhere in a cited source.
    "not_found": neither. "" when there is no quote, or none of the cited
    sources was readable (nothing to check against)."""
    # the facts of the quote: its words and numbers without the small joining
    # words, so "nodule of 6 mm" and "6 mm nodule" are the same quote
    need_tokens = [t for t in _tokens(quote) if t not in _JOINING]
    if not need_tokens:
        return ""
    sources = [texts[c] for c in cites if texts.get(c)]
    if not sources:
        return ""
    need = Counter(need_tokens)
    width = 3 * len(need_tokens) + 12
    if any(_window_has(need, hay, width) for hay in sources):
        return "found"
    numbers = {t for t in need if t[0].isdigit()}
    words = {t for t in need if not t[0].isdigit() and len(t) > 2}
    for hay in sources:
        have = set(hay)
        if numbers <= have and (not words or len(words & have) / len(words) >= 0.6) and (numbers or words):
            return "partly"
    return "not_found"


def source_tokens(blocks: dict[str, str], papers: list[dict] | None = None) -> dict[str, list[str]]:
    out = {f"record:{rid}": _tokens(block) for rid, block in blocks.items()}
    for paper in papers or []:
        if paper.get("passage"):
            out[f"pmid:{paper['pmid']}"] = _tokens(f"{paper.get('title', '')} {paper['passage']}")
    return out


# ------------------------------------------------------------------- issues
def _next_id(prefix: str, taken: set[str]) -> str:
    n = 1
    while f"{prefix}{n}" in taken:
        n += 1
    return f"{prefix}{n}"


def update_issues(issues: list[dict], raw, n_claims: int, roles: tuple | list, pass_n: int,
                  may_close: bool = True) -> bool:
    """Merge the integrator's issue list into the run's. An issue it does not
    mention stays as it was; an id it invents is replaced by the next free one.
    With `may_close` False (the first table, before any seat has answered) an
    issue can only be opened: the integrator does not settle on its own a point
    it has just put to the seats. -> True when an issue was added or changed status."""
    changed = False
    by_id = {i["id"]: i for i in issues}
    seats = set(roles or ())
    for item in (raw if isinstance(raw, list) else [])[:MAX_ISSUES]:
        if not isinstance(item, dict):
            continue
        iid = _line(item.get("id"), 12).upper()
        status = str(item.get("status", "open")).strip().lower()
        status = status if status in ISSUE_STATUS and may_close else "open"
        resolution = _line(item.get("resolution"), 400) if may_close else ""
        if iid in by_id:
            issue = by_id[iid]
            if item.get("question"):
                issue["question"] = _line(item.get("question"), 300)
            extra = [i for i in _indexes(item.get("claims"), n_claims) if i not in issue["claims"]]
            issue["claims"] += extra
            if resolution:
                issue["resolution"] = resolution
            if status != issue["status"]:
                issue["status"] = status
                issue["closed_pass"] = pass_n if status != "open" else None
                changed = True
            continue
        title = _line(item.get("title"), 120)
        if not title or len(issues) >= MAX_ISSUES:
            continue
        iid = _next_id("I", set(by_id))
        issue = {"id": iid, "title": title, "question": _line(item.get("question"), 300),
                 "claims": _indexes(item.get("claims"), n_claims),
                 "seats": [s for s in _strs(item.get("seats"), 40, 12) if s in seats],
                 "status": status, "resolution": resolution, "positions": [],
                 "opened_pass": pass_n, "closed_pass": pass_n if status != "open" else None}
        issues.append(issue)
        by_id[iid] = issue
        changed = True
    return changed


def add_positions(issues: list[dict], seat: str, positions: list[dict], pass_n: int,
                  valid_cites) -> int:
    """A seat's answers to issues, each with the cites that passed the citation
    guard (`valid_cites(cites) -> cites`). -> how many were recorded."""
    by_id = {i["id"]: i for i in issues}
    n = 0
    for pos in positions:
        issue = by_id.get(pos["id"])
        if issue is None:
            continue
        issue["positions"].append({"seat": seat, "position": pos["position"],
                                   "cites": valid_cites(pos.get("cites") or []), "pass": pass_n})
        n += 1
    return n


def close_issues(issues: list[dict], pass_n: int) -> int:
    """After the last round nothing stays "open": what was not settled is said
    to be left open. -> how many were closed this way."""
    n = 0
    for issue in issues:
        if issue["status"] == "open":
            issue.update(status="left_open", closed_pass=pass_n,
                         resolution=issue.get("resolution") or LEFT_OPEN_WORDS)
            n += 1
    return n


# -------------------------------------------------------------------- table
def _row(item: dict, n_claims: int) -> dict:
    standing = str(item.get("standing", "possible")).strip().lower()
    urgency = str(item.get("urgency_if_true", "")).strip().lower()
    return {
        "explanation": _line(item.get("explanation"), 240),
        "standing": standing if standing in STANDINGS else "possible",
        "for": _line(item.get("for"), 500), "for_claims": _indexes(item.get("for_claims"), n_claims),
        "against": _line(item.get("against"), 500), "against_claims": _indexes(item.get("against_claims"), n_claims),
        "confirm_or_exclude": _line(item.get("confirm_or_exclude"), 300),
        "urgency_if_true": urgency if urgency in URGENCY else "",
    }


def update_table(rows: list[dict], raw, n_claims: int, pass_n: int) -> list[dict]:
    """Merge the integrator's table into the run's and say what changed.

    A row it returns under an existing id replaces that row's fields; a row
    with no id, or an unknown one, is new and gets the next id. A row it does
    not return stays exactly as it was: the table is updated, never restated,
    and a reply that was cut short cannot lose a row. What changed is worked
    out here by comparing fields. -> the changes of this pass:
    [{pass, row, change: "new" | "updated", fields, why}]."""
    changes: list[dict] = []
    by_id = {r["id"]: r for r in rows}
    leading_before = [r["id"] for r in rows if r["standing"] == "leading"]
    for item in (raw if isinstance(raw, list) else [])[:MAX_ROWS]:
        if not isinstance(item, dict):
            continue
        new = _row(item, n_claims)
        if not new["explanation"]:
            continue
        why = _line(item.get("why"), 300)
        rid = _line(item.get("id"), 12).upper()
        said = _line(item.get("plain"), 240)  # the explanation as it is said to the person; kept when given
        if rid in by_id:
            row = by_id[rid]
            if said:
                row["plain"] = said
            # only what the reply actually carries: a field it leaves out keeps its value
            fields = [k for k in ROW_FIELDS if k in item and row.get(k) != new[k]]
            if fields:
                row.update({k: new[k] for k in fields})
                # a row that only gained or lost claim references still says what it said: the
                # change is recorded, the row is not shown as changed
                told = bool(set(fields) - REFERENCE_FIELDS)
                row.update(change="updated" if told else "unchanged", changed_pass=pass_n)
                if told:
                    row["why"] = why
                changes.append({"pass": pass_n, "row": rid, "change": "updated", "fields": fields, "why": why})
            elif row.get("changed_pass") != pass_n:
                row["change"] = "unchanged"
            continue
        if len(rows) >= MAX_ROWS:
            continue
        rid = _next_id("D", set(by_id))
        row = {"id": rid, **new, "change": "new", "why": why, "added_pass": pass_n, "changed_pass": pass_n}
        if said:
            row["plain"] = said
        rows.append(row)
        by_id[rid] = row
        changes.append({"pass": pass_n, "row": rid, "change": "new", "fields": list(ROW_FIELDS), "why": why})
    for row in rows:  # a row the integrator left out this time did not change
        if row.get("changed_pass") != pass_n:
            row["change"] = "unchanged"
    # one leading row at most: a newly leading row takes the place of the old one
    leading = [r for r in rows if r["standing"] == "leading"]
    if len(leading) > 1:
        fresh = [r for r in leading if r["id"] not in leading_before] or leading[-1:]
        for r in leading:
            if r is not fresh[-1]:
                r["standing"] = "possible"
    return changes


def leading_row(rows: list[dict]) -> dict | None:
    return next((r for r in rows if r.get("standing") == "leading"), None)


def warning_sign_stands(c: Claim) -> bool:
    """A claim raised as urgent that the record check did not refute and whose
    quoted words, where it gave any, are in the record."""
    if not c.red_flag or c.check in ("not_supported", "contradicted"):
        return False
    if c.quote_check == "not_found":
        # the words the seat said it copied are not in the record: on a first full run a
        # sentence about what MIGHT happen ("if the breathlessness gets worse ...") was
        # marked as a warning sign and moved a routine case to "within days"
        return False
    return c.check in ("supported", "partly") or c.quote_check in ("found", "partly")


# With no table of explanations at all (the integrator did not report), nothing says how urgent the
# explanation a warning sign points to would be. A warning sign that stands then sets the latest time
# by itself, at this level: within a day or two, and at once if things get worse (SEEK_CARE["urgent"]).
NO_TABLE_FLOOR = "urgent"


def flag_floor(kept: list[Claim]) -> dict | None:
    """urgency_floor for a run with no table: the first warning sign that
    stands sets NO_TABLE_FLOOR. -> {urgency, row: None, explanation} or None."""
    for c in kept:
        if warning_sign_stands(c):
            return {"urgency": NO_TABLE_FLOOR, "row": None, "explanation": _line(c.text, 240)}
    return None


def urgency_floor(rows: list[dict], kept: list[Claim]) -> dict | None:
    """The earliest time a warning sign in the records calls for, whatever the
    write-ups concluded: the most urgent row of the table that is still open
    (leading or possible) and rests on a red-flag claim that the check against
    the record did not refute. -> {urgency, row, explanation} or None.

    Triage goes by the worst thing that has not been ruled out. This is not a
    judgement by code about the case: the reviewers raised the flag, the record
    check found it in the record, and the integrator said how urgent the
    explanation it supports would be if true."""
    def stands(i: int) -> bool:
        return warning_sign_stands(kept[i])

    best = None
    for row in rows:
        if row.get("standing") not in ("leading", "possible") or row.get("urgency_if_true") not in URGENCY:
            continue
        if not any(0 <= i < len(kept) and stands(i) for i in row.get("for_claims") or []):
            continue
        if best is None or URGENCY.index(row["urgency_if_true"]) < URGENCY.index(best["urgency"]):
            best = {"urgency": row["urgency_if_true"], "row": row["id"], "explanation": row["explanation"]}
    return best


# ------------------------------------------------------------------ checks
def parse_checks(raw_text: str, wanted: list[int]) -> dict[int, tuple[str, str, str]]:
    """The skeptic's reply -> {claim index: (verdict, record_says, note)} for
    the claims it was asked to check; anything else is dropped."""
    obj = _extract_json(raw_text or "")
    rows = obj.get("checks") if isinstance(obj, dict) else None
    if not isinstance(rows, list):
        return {}
    allowed = set(wanted)
    out: dict[int, tuple[str, str, str]] = {}
    for item in rows[:1000]:
        if not isinstance(item, dict):
            continue
        idx = item.get("claim")
        verdict = str(item.get("verdict", "")).strip().lower().replace(" ", "_").replace("-", "_")
        if verdict == "partly_supported":
            verdict = "partly"
        if type(idx) is not int or idx not in allowed or verdict not in claims_mod.CHECKS:
            continue
        out[idx] = (verdict, _line(item.get("record_says"), 300), _line(item.get("note"), 200))
    return out


def parse_advocate(obj: dict) -> dict:
    verdict = str(obj.get("verdict", "")).strip().lower().replace(" ", "_")
    return {"alternative": _line(obj.get("alternative"), 240),
            "case": " ".join(str(obj.get("case") or "").split())[:2000] if isinstance(obj.get("case"), str) else "",
            "unexplained": _strs(obj.get("unexplained"), 300, 12),
            "decider": _line(obj.get("decider"), 300),
            "verdict": verdict if verdict in ("stands", "weak", "nothing_for_it") else ""}


# ---------------------------------------------------------------- write-ups
def read_fixed_points(obj: dict, row_ids: set[str]) -> dict:
    """The points of a write-up that code can compare: which row of the table
    leads ("none" = the records cannot settle it; "" = not stated), the
    urgency (URGENCY; "" = not stated) and the seek-care sentence."""
    leading = _line(obj.get("leading"), 24)
    lead = leading.upper()
    if lead in row_ids:
        leading = lead
    elif leading.lower() in ("none", "null", "no", "cannot tell", "cannot_tell"):
        leading = "none"
    else:
        found = re.search(r"\bD\d+\b", lead)
        leading = found.group(0) if found and found.group(0) in row_ids else ""
    urgency = str(obj.get("urgency", "")).strip().lower()
    return {"leading": leading, "urgency": urgency if urgency in URGENCY else "",
            "seek_care": _line(obj.get("seek_care"), 400)}


def compare_drafts(drafts: list[dict], rows: list[dict]) -> dict:
    """Agreement between the independent write-ups on the fixed points.

    A point is agreed only when every write-up states it and all state the
    same. Agreement shows the result did not vary by chance; it cannot show a
    mistake all the write-ups share (the check against the record does that)."""
    names = {r["id"]: plain_row(r) for r in rows}
    # Two write-ups that both say the records cannot settle it agree, whether one names the table's
    # row that says so and the other answers "none": that is a difference of label, not of substance
    # (on a real review the answer reported it as a disagreement, twice).
    unsettled = {r["id"] for r in rows if _CANNOT_SETTLE.search(str(r.get("explanation") or ""))}

    def point(key: str, words) -> dict:
        values = [d.get(key) or "" for d in drafts]
        if key == "leading":
            values = ["none" if v in unsettled else v for v in values]
        counts = Counter(values)
        stated = [v for v in values if v]
        return {"agreed": len(drafts) > 1 and len(stated) == len(drafts) and len(set(stated)) == 1,
                "values": [{"value": v, "words": words(v), "count": n} for v, n in counts.most_common()]}

    return {
        "runs": len(drafts),
        "leading": point("leading", lambda v: names.get(v) or ("the records cannot settle it" if v == "none" else
                                                              "not stated")),
        "urgency": point("urgency", lambda v: URGENCY_PLAIN.get(v, "not stated")),
    }


URGENCY_PLAIN = {
    "emergency": "today, as an emergency",
    "urgent": "within a day or a few days",
    "soon": "within about two weeks",
    "routine": "at the next planned appointment",
}


_CANNOT_SETTLE = re.compile(r"\b(?:cannot|can ?not|can't|do(?:es)? not|not possible to|unable to)\s+"
                            r"(?:settle|tell|say|determine|answer|decide|show|establish)\b|\bcannot be (?:settled|told|"
                            r"determined|answered|decided)\b", re.I)


def plain_row(row: dict) -> str:
    """A row of the table in the words meant for the person: its plain wording
    when the integrator gave one, else its explanation."""
    return str(row.get("plain") or row.get("explanation") or "")


def most_urgent(values: list[str]) -> str:
    stated = [v for v in values if v in URGENCY]
    return min(stated, key=URGENCY.index) if stated else ""


SETTLED_WORDS = {
    "agreed": "every write-up gave this time",
    "most": "most of the write-ups gave this time",
    "tie": "the write-ups were evenly split, so the earlier time is given",
}


# said to the person when the write-ups gave different times
SETTLED_SAID = {
    "most": "This answer gives the time most of them gave.",
    "tie": "They were evenly split, so this answer gives the earlier time.",
}


def settle_urgency(values: list[str]) -> tuple[str, str]:
    """How soon the answer says, from independent write-ups that may differ.
    -> (urgency, how): "agreed" when every write-up that gave a time gave the
    same one; "most" when most gave it; "tie" on an even split (the earlier
    time). ("", "") when none gave a time.

    The first full run took the earliest time any write-up gave. Three
    write-ups of a plain case said within two weeks, within two weeks and
    within days, and the answer said within days: one write-up's variation
    became the answer. Most write-ups is the better estimate, and it holds for
    "emergency" too: a rule that one write-up saying "today" is never out-voted
    was tried, and on the next run one write-up of three made a plain anaemia an
    emergency. What guards the dangerous side is the warning-sign floor
    (urgency_floor: a red flag the record check found, on an explanation still
    open, sets the latest time whatever the write-ups say), and the answer
    always says that the write-ups differed and what each said."""
    stated = [v for v in values if v in URGENCY]
    if not stated:
        return "", ""
    if len(set(stated)) == 1:
        return stated[0], "agreed"
    top = Counter(stated).most_common()
    if top[0][1] > top[1][1]:
        return top[0][0], "most"
    return most_urgent([v for v, n in top if n == top[0][1]]), "tie"


def majority(values: list[str]) -> str:
    stated = [v for v in values if v]
    if not stated:
        return ""
    top = Counter(stated).most_common()
    return top[0][0] if len(top) == 1 or top[0][1] > top[1][1] else ""


# ------------------------------------------------------------- answer rules
SEEK_CARE = {
    "emergency": "From what these records show, this may need emergency care today: go to an emergency "
                 "department or call your local emergency number, and do not wait for a routine appointment.",
    "urgent": "From what these records show, contact your care team within the next day or two. Seek "
              "emergency care straight away if you suddenly get worse.",
    "soon": "From what these records show, arrange to be seen within about two weeks. Seek care sooner if "
            "your symptoms get worse or new ones appear.",
    "routine": "From what these records show, this can be raised at your next planned appointment. Seek care "
               "sooner if your symptoms get worse or new ones appear.",
    "": "These records do not show how soon you should be seen. If you have symptoms that are new, severe or "
        "getting worse, contact your care team, and seek emergency care if you suddenly feel very unwell.",
}
DIRECTIVE_REMOVED = ("A sentence that told you what to do about a medicine was taken out of this answer: that "
                     "decision is for you and the clinician who prescribes it.")
_MED_VERB = (r"(?:take|stop|start|restart|resume|continue|keep taking|keep on taking|carry on taking|increase|"
             r"decrease|reduce|double|skip|discontinue|halve|cut down|come off|go back on|go back to taking|avoid|"
             r"hold|switch|lower)")
_MED_NOUN = (r"medicine|medication|medicines|medications|tablet|tablets|pill|pills|capsule|capsules|dose|doses|"
             r"drug|drugs|blood thinner|blood thinners|injection|injections|inhaler|insulin|antibiotic|antibiotics|"
             r"painkiller|painkillers|anti-inflammator\w+|supplement|supplements")
# Every medicine of the literature vocabulary, the words of several too ("birth control"); one-word
# generic names are also known by their stem (litquery.is_medicine). The bug hunt of 24 November: the
# rule knew a medicine only by a Medications entry picked for the review, so "You should stop taking
# metformin" about a medicine in a visit note stayed in the answer.
_KNOWN_MEDICINE = re.compile(r"\b(?:" + "|".join(re.escape(m) for m in sorted(litquery_mod.MEDICINES, key=len,
                                                                                reverse=True))
                             + r")s?\b", re.I)
_WORD = re.compile(r"[A-Za-z]+")

# ---- the rule as it was released
# The rule of the release of 24 November 2026 (a2a8009), word for word, read on the whole sentence
# with its lines: a way of opening an instruction, one of its verbs, and after them a word for a
# medicine or the name of a Medications entry picked for the review. Whatever it took out is still
# taken out, and whole (ERRATA E41): the wider rule below only adds to it. It is left as it was on
# purpose, its mistakes too ("Stop date for the antibiotic course is not recorded" goes).
_RELEASED = re.compile(
    r"(?:\byou (?:should|must|need to|have to|ought to|can|could|may)(?: not| now| safely| also| still)*"
    r"|\b(?:please|make sure (?:you|to)|be sure to|it is (?:safe|fine|best|advisable|recommended) (?:for you )?to"
    r"|(?:i|we) (?:recommend|advise|suggest)(?: that)?(?: you)?)"
    r"|(?:^|[;:]\s+)(?:do not|don't|never|always)"
    r"|(?:^|[;:]\s+))"
    r"\s*(?:to )?\b(?:take|stop|start|restart|resume|continue|keep taking|keep on taking|carry on taking|increase|"
    r"decrease|reduce|double|skip|discontinue|halve|cut down|come off|go back on)\b", re.I)

# ---- the wider rule (ERRATA E41)
# It knows every medicine of the vocabulary and every medicine on the person's card, four more verbs,
# one more way of opening, and a list's lines. Because it knows so much more, it asks for more than
# the released rule did: the medicine has to be WHAT THE VERB IS DONE TO, the words right after it.
# "You should avoid ibuprofen" is an instruction about a medicine. "You should continue to have your
# kidney test while on metformin", "Reduce your alcohol intake; the liver tests were raised while on
# atorvastatin" and "Increase in creatinine after lisinopril was started" are not, and the first fix
# of this rule took all three out of an answer.
_DIRECTIVE = re.compile(
    r"(?:\byou (?:should|must|need to|have to|ought to|can|could|may)(?: not| now| safely| also| still)*"
    r"|\b(?:please|make sure (?:you|to)|be sure to|it is (?:safe|fine|best|advisable|recommended) (?:for you )?to"
    r"|(?:i|we) (?:recommend|advise|suggest)(?: that)?(?: you)?)"
    # "It is important that you stop …", "it may be better for you to stop …"; a record's "the note says
    # that you take …" is not one
    r"|\b(?:important|essential|vital|crucial|best|better|wise|advisable|necessary|sensible|safest|safer"
    r"|(?:is|are|be) recommended) (?:that|for) you(?: not| now| also| still)*(?: to)?"
    r"|(?:^|[;:]\s+)(?:do not|don't|never|always)"
    # nothing before the verb but the start of the sentence: "Stop the naproxen."
    r"|(?P<bare>^|[;:]\s+))"
    r"\s*(?:to )?\b(?P<verb>" + _MED_VERB + r")\b(?!-)", re.I)   # "Take-home message" is not "take"
# A verb that opens a sentence may be a noun or an adjective there: "Lower GI bleeding", "Hold orders",
# "Switch from warfarin to apixaban was made in March", "Double vision", "Increase in creatinine",
# "Start date", "Stop was planned". With nothing before it, such a verb opens an instruction only in
# an instruction's shape. For these two, which describe: before the, your, this, it and the like.
_DESCRIBES = frozenset({"lower", "double"})
# For these, which name a thing: before such a word, or before the medicine itself ("Stop naproxen",
# "Hold metformin"). For every other verb a number or a linking word will do as well ("Take 2
# tablets", "Continue on warfarin").
_NAMES_A_THING = frozenset({"increase", "decrease", "start", "stop", "restart", "hold", "switch"})
# And never when what follows the verb and its words is "was", "is", "has": the verb is then what the
# sentence is about ("Switch to apixaban was made in March", "Hold warfarin was advised before the operation").
_IS_ABOUT_IT = frozenset({"is", "are", "was", "were", "has", "have", "had", "will"})
_POINTS_AT = re.compile(r"(?:the|your|this|that|these|those|it|them|all|any|both|each|every|some|no|a|an|half)$",
                        re.I)
_COUNTS = re.compile(r"(?:one|two|three|four|\d+)$", re.I)   # "Take two tablets": for the other verbs only
# The words between a verb and what it is done to: "continue ON warfarin", "switch TO paracetamol"
# ("to" only after a verb that moves to something: "continue to watch for swelling" has no medicine to it).
_LINK = r"(?:to take|to use|taking|using|back on|back to|over to|up on|down on|on|with|to|off)"
_MOVES_TO = frozenset({"switch", "increase", "decrease", "reduce", "lower", "cut down"})
# What the verb is done to: at most six words, none past a comma, a colon or a full stop …
_OBJECT = re.compile(r"(?P<link>\s+" + _LINK + r"\b)?(?P<words>(?:\s+[(\"'“‘*_]{0,2}[A-Za-z0-9][\w'’/-]*){0,6})",
                     re.I)
# … and none from the first word that starts another part of the sentence ("that" does when it is not
# the first word; "of" does unless it follows a measure: "the dose of", "any more of", "the course of").
_ANOTHER_PART = frozenset(
    "to while when whenever once after before until unless since because if as so but then which who where whether "
    "how why what in on at for from with without by about into over under during through per than is are was were be "
    "been has have had will would can could may might should must says said shows showed lists listed records "
    "recorded reports reported states stated".split())
_MEASURES = frozenset(
    "dose doses dosage course courses amount half all any both some each more most rest one two three four tablet "
    "tablets capsule capsules puff puffs unit units mg mcg g ml number lot lots plenty use combination mix "
    "mixture".split())
# "You should stop TAKING sertraline", "… taking it", "… taking the following": after a way of opening
# an instruction, a verb and "taking" are about a medicine whatever follows, known to any list or
# not (the review of the first fix: an instruction about sertraline, clopidogrel, a brand name or
# "it" stayed). Not when what is taken is plainly something else.
_TAKING = re.compile(r"\s+taking\b", re.I)
_NOT_A_MEDICINE = re.compile(
    r"(?:\s+(?:your|the|a|an|any|some|more|less|regular|daily|long|short|hot|cold|deep|extra|frequent|plenty of|"
    r"lots of))*\s+(?:(?:temperature|blood pressure|blood sugar|pulse|weight|readings?|measurements?|notes?|photos?|"
    r"pictures?|care|breaks?|walks?|time|steps|stairs|it (?:easy|slowly|steady|gently)|things|exercise|naps?|baths?|"
    r"showers?|flights?|trips?|journeys?|breaths?|risks?|chances|turns|stock|advice|action)\b"
    # "taking part in", "taking a rest", "taking on too much"; not "the rest of the tablets", "over-the-counter …"
    r"|(?:part|rest)\b(?!\s+of\b)|(?:on|up|over)\b(?!-))", re.I)
# A list under an instruction: "You should stop the following:" or "Do not take:" and then its lines
# ("•" stands for the start of a list's line when a sentence of several lines is read as one).
_ITS_LIST = re.compile(r"\s+the following\s*:\s*(?:•\s*)?|\s*:\s*•\s*", re.I)
_COLON = re.compile(r"(?:\s+the following)?\s*:\s*(?:•\s*)?", re.I)
# A line of a list starts a sentence of its own: "- Stop taking your tablets" under a heading.
_BULLET = re.compile(r"^\s*(?:[-*•‣·–—]+|\(?\d{1,2}[.)])\s*")
# A line that breaks off in the middle of what it says: the next line carries it on ("You should stop taking" /
# "Eliquis before the procedure.").
_BREAKS_OFF = re.compile(r"\b(?:taking|the|your|this|these|those|a|an|of|to|and|or|with|on|not|should|must|"
                         + _MED_VERB + r")\s*$", re.I)
# "Ask your prescriber whether to keep taking it" sends the person to a clinician;
# it counts only when the asking comes BEFORE the verb ("Do not stop it without
# talking to your doctor" still tells the person what to do).
_ASKING = re.compile(r"\b(?:ask|asking|whether|check with|checking with|talk to|talking to|speak (?:to|with)|"
                     r"speaking (?:to|with)|discuss|confirm with|find out)\b", re.I)
# "Do you need to keep taking it?", "Will you have to stop metformin before the scan?", "Does the fall mean
# you should come off metformin?": a question for the clinician, not an instruction (for the wider rule; the
# released one took the first two for instructions about a medicine it knew). "Stop the naproxen?" is not one.
_ASKS = r"(?:do|does|did|will|would|should|could|can|might|may|must|shall)"
_QUESTION = re.compile(r"\b" + _ASKS + r"\s+$", re.I)
_A_QUESTION = re.compile(r"\W*(?:" + _ASKS + r"|is|are|was|were|has|have|had|why|what|when|where|which|who|how)\b"
                         r"(?!\s+not\b).*\?[\s\"')\]”’]*$", re.I | re.S)
# "Take this list to your appointment" is about paper, not a medicine.
_CARRY = re.compile(r"\btake\b[^.?!]{0,60}\b(?:list|record|records|summary|sheet|note|notes|letter|results?|"
                    r"questions?|answer|copy)\b[^.?!]{0,40}\b(?:to|with|along)\b", re.I)
# For the wider rule, which knows "anticoagulant" as a medicine: "Take your anticoagulant book to every appointment".
_CARRY_TOO = re.compile(r"\btake\b[^.?!]{0,60}\b(?:book|booklet|card|box|boxes|packets?|bottles?)\b[^.?!]{0,40}"
                        r"\b(?:to|with|along)\b", re.I)
_SENTENCES = re.compile(r"(?<=[.!?])\s+")


# ---- records are named, not numbered
# The referee is told to name a record by what it is and its date. It mostly
# does, and then adds the number anyway ("your clinic note of 4 May 2026
# (record:12)"): 9 to 17 times an answer in half the evaluation runs. A person
# has no use for the number, so the answer is cleaned in code: a bracket that
# holds nothing but record numbers goes, and a number left standing on its own
# is replaced by the record's title and date.
_REF = r"records?\s*[:#]?\s*\d+"
_REF_BRACKET = re.compile(r"\s*[\(\[]\s*(?:see\s+)?" + _REF + r"(?:\s*(?:,|;|and|&)\s*(?:" + _REF + r"|\d+))*\s*[\)\]]",
                          re.I)
_REF_BARE = re.compile(r"\brecords?\s*[:#]\s*(\d+)\b|\brecord\s+(\d+)\b", re.I)
_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
           "November", "December")


def plain_date(value: str) -> str:
    """"2026-06-17T09:00:00Z" -> "17 June 2026"; anything else as it is."""
    found = re.match(r"(\d{4})-(\d{2})-(\d{2})", str(value or ""))
    if not found or not 1 <= int(found.group(2)) <= 12:
        return str(value or "")[:10]
    return f"{int(found.group(3))} {_MONTHS[int(found.group(2)) - 1]} {found.group(1)}"


def record_names(records) -> dict[str, str]:
    """record id -> the words that stand for it in the answer."""
    names = {}
    for r in records:
        title = " ".join(str(r.title).split())[:100]
        when = plain_date(r.occurred_at)
        names[str(r.id)] = f'the record "{title}"' + (f" of {when}" if when else "")
    return names


def name_records(text: str, names: dict[str, str]) -> str:
    """The text with no record numbers in it (see above). Numbers that are not
    this run's records are left as written."""
    text = _REF_BRACKET.sub("", str(text or ""))

    def bare(match) -> str:
        return names.get(match.group(1) or match.group(2), match.group(0))

    return _REF_BARE.sub(bare, text)


class Medicines(tuple):
    """The names of the medicines an answer may give no instruction about, with
    `picked`: those of them that are Medications entries picked for the review,
    the names the released rule went by. A plain tuple of names is all of them
    picked (as the rule's tests give them)."""

    def __new__(cls, names=(), picked=None):
        self = super().__new__(cls, names)
        self.picked = tuple(names if picked is None else picked)
        return self


def _medicine_words(names: tuple[str, ...]) -> re.Pattern:
    """A word for a medicine ("tablets"), or one of these names."""
    known = "|".join(re.escape(m.lower()) for m in names if m and len(m) > 2)
    return re.compile(r"\b(?:" + _MED_NOUN + ("|" + known if known else "") + r")\b", re.I)


def _released_rule(sentence: str, medicines: tuple[str, ...] = ()) -> bool:
    """The released rule on a whole sentence (see _RELEASED)."""
    match = _RELEASED.search(sentence)
    if not match:
        return False
    asked = _ASKING.search(sentence)
    if asked and asked.start() < match.end():
        return False
    tail = sentence[match.start():]
    if _CARRY.search(tail):
        return False
    return bool(_medicine_words(tuple(getattr(medicines, "picked", medicines))).search(tail))


def _names_a_medicine(words: str, medicines: tuple[str, ...]) -> bool:
    return bool(_medicine_words(tuple(medicines)).search(words) or _KNOWN_MEDICINE.search(words)
                or any(litquery_mod.is_medicine(word) for word in _WORD.findall(words)))


def _done_to(words: str) -> tuple[str, str]:
    """Of the words after a verb, the ones it is done to, and the word that
    ended them ("" when none did; see _ANOTHER_PART)."""
    out: list[str] = []
    for word in words.split():
        w = word.lstrip("(\"'“‘*_").lower()
        if w in _ANOTHER_PART or (w == "that" and out) or (
                w == "of" and not (out and (out[-1].lower() in _MEASURES or out[-1].isdigit()))):
            return " ".join(out), w
        out.append(word)
    return " ".join(out), ""


def _in_shape(verb: str, linked: bool, words: str, medicines: tuple[str, ...]) -> bool:
    """Is a verb with nothing before it followed as an instruction is (see _DESCRIBES)?"""
    first = words.split()[:2]
    if first and _POINTS_AT.match(first[0]):
        return True
    if verb in _DESCRIBES:
        return False
    if linked:
        return verb not in _NAMES_A_THING
    if first and _COUNTS.match(first[0]) and verb not in _NAMES_A_THING:
        return True
    # the medicine itself: its first word, or a name of two words ("birth control")
    return bool(first) and (_names_a_medicine(first[0], medicines) or (
        len(first) == 2 and _names_a_medicine(" ".join(first), medicines)
        and not _names_a_medicine(first[1], medicines)))


def _wider_rule(line: str, medicines: tuple[str, ...] = (), within: int | None = None) -> bool:
    """The wider rule on one line, or on several lines read as one (see
    _DIRECTIVE). With `within`, only an instruction that opens in the first
    `within` characters counts (a heading, read with the list under it)."""
    if _A_QUESTION.match(line):
        return False
    asked = _ASKING.search(line)
    for match in _DIRECTIVE.finditer(line):
        if within is not None and match.end() > within:
            break
        if asked and asked.start() < match.end():
            return False
        if _CARRY.search(line[match.start():]) or _CARRY_TOO.search(line[match.start():]):
            continue
        if match.group(0)[:4].lower() == "you " and _QUESTION.search(line[:match.start()]):
            continue
        verb, rest = match.group("verb").lower(), line[match.end():]
        taking = None if verb.endswith("taking") else _TAKING.match(rest)
        if taking or verb.endswith("taking"):
            taken = rest[taking.end():] if taking else rest
            colon = _COLON.match(taken)   # "Keep taking: your temperature …", "Stop taking the following:" and a list
            if colon:
                taken = " " + taken[colon.end():]
            # a heading that ends at its colon says nothing yet: it is read again with the list under it
            if (taken.strip() or not colon) and not _NOT_A_MEDICINE.match(taken):
                return True
        its_list = _ITS_LIST.match(rest)
        found = _OBJECT.match(" " + rest[its_list.end():] if its_list else rest)
        link = (found.group("link") or "").strip().lower()
        if link == "to" and verb not in _MOVES_TO:
            continue
        words, ended_by = _done_to(found.group("words"))
        if match.group("bare") is not None and not its_list and (
                ended_by in _IS_ABOUT_IT or not _in_shape(verb, bool(link), words, medicines)):
            continue
        if _names_a_medicine(words, medicines):
            return True
    return False


def _as_one(lines: list[str]) -> str:
    """Several lines as one: a wrapped line joins the one before it, the start
    of a list's line is marked "•" (see _ITS_LIST), a bullet or number goes."""
    out = []
    lines = [line for line in lines if line.strip()]
    for i, line in enumerate(lines):
        listed = i > 0 and (bool(_BULLET.match(line)) or lines[i - 1].rstrip().endswith(":"))
        out.append(("• " if listed else "") + _BULLET.sub("", line, count=1).strip())
    return " ".join(out)


def _pieces(lines: list[str], medicines: tuple[str, ...]) -> list[tuple[list[str], bool, bool]]:
    """The lines of a sentence in the pieces that are read on their own:
    [(lines, instructs, starts a list's line)]. A line of a list is a piece
    ("- Stop taking your tablets" under a heading), and so is a line that
    starts a new statement; a line that carries on the one before it (it starts
    in small letters, or the one before it breaks off) belongs to that one. A
    piece that ends in a colon is read with the list under it too."""
    groups: list[list[str]] = []   # an empty line is a group of its own
    for i, line in enumerate(lines):
        carries_on = line.lstrip()[:1].islower() or (i > 0 and bool(_BREAKS_OFF.search(lines[i - 1])))
        if groups and groups[-1][0].strip() and line.strip() and not _BULLET.match(line) and carries_on:
            groups[-1].append(line)
        else:
            groups.append([line])
    pieces = []
    for n, group in enumerate(groups):
        heading = _as_one(group)
        instructs = _wider_rule(heading, medicines)
        if not instructs and heading.endswith(":"):
            listed = []
            for later in groups[n + 1:]:
                if later[0].strip() and not _BULLET.match(later[0]):
                    break
                listed.extend(later)
            # "Do not take:" and the medicines on the lines under it; an instruction on one of those
            # lines is that line's own
            instructs = _wider_rule(_as_one(group + listed), medicines, within=len(heading))
        pieces.append((group, bool(instructs), bool(_BULLET.match(group[0]))))
    return pieces


def is_directive(sentence: str, medicines: tuple[str, ...] = ()) -> bool:
    """Does this sentence tell the person what to do about a medicine? A
    sentence that sends the person to ask a clinician is not one, and neither
    is one about carrying a list to an appointment. `medicines` are the names
    of the person's medicines (Medicines, or a plain tuple).

    Two rules, either is enough: the released rule on the whole sentence, and
    the wider rule on each piece of it (_pieces: a list's line is a sentence
    of its own, an instruction may run over several lines)."""
    text = str(sentence or "")
    return _released_rule(text, medicines) or any(
        instructs for _, instructs, _ in _pieces(text.split("\n"), medicines))


def strip_directives(text: str, medicines: tuple[str, ...] = (), notice: bool = True,
                     whole: bool = False) -> tuple[str, int]:
    """Remove sentences that tell the person what to take, stop or change.
    -> (text, how many were removed). The first removal leaves a sentence
    saying that one was removed and why (not with `notice` False: a short
    piece of an answer, such as one point or one version of a difference).
    `whole`: the text is a short piece that the release read as one sentence
    (a point, a question, a gap, the seek-care line). The released rule still
    reads it so, and when it finds an instruction all of it goes, as it did;
    the wider rule alone reads each of its sentences.

    A sentence goes whole, as it always did, and one of several lines too
    when the released rule finds it. Otherwise only the pieces of it that
    instruct go (_pieces: a line of a list under a heading, an instruction
    with the lines it is wrapped over), and with a piece that ends in a colon
    the list under it."""
    if whole and _released_rule(str(text or ""), medicines):
        return (DIRECTIVE_REMOVED if notice else ""), 1
    kept: list[str] = []
    removed = 0

    def gone() -> list[str]:
        nonlocal removed
        removed += 1
        return [DIRECTIVE_REMOVED] if removed == 1 and notice else []

    for sentence in _SENTENCES.split(str(text or "").strip()):
        if sentence and is_directive(sentence, medicines):
            pieces = _pieces(sentence.split("\n"), medicines)
            if whole and not any(instructs for _, instructs, _ in pieces):
                kept.append(sentence)   # only the released rule finds it, and that one read the piece whole
                continue
            if len(pieces) == 1 or (_released_rule(sentence, medicines) and not whole):
                kept.extend(gone())
                continue
            left: list[str] = []
            its_list = False   # under a piece that went and ended in a colon: the lines of its list go with it
            for lines, instructs, listed in pieces:
                if instructs:
                    left.extend(gone())
                    its_list = its_list or lines[-1].rstrip().endswith(":")
                elif not lines[0].strip():
                    continue
                elif not (its_list and listed):
                    left.extend(lines)
                    its_list = False
            kept.append("\n".join(line for line in left if line.strip()))
            continue
        kept.append(sentence)
    return " ".join(s for s in kept if s), removed
