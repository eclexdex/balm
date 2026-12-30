"""balm.lanes.ask.reconcile — where the person's own records disagree.

Reconcile reads the records the Ask corpus already built for this person
(machine-owned, never rewritten here) and looks, conservatively, for places
where two of them say different things about the same subject:

  * allergy entries for the same allergen that do not agree;
  * an allergy recorded against a medicine the person is still taking;
  * two current (or overlapping) medicine records with different doses or
    schedules — a finished course followed by a new one is NOT a conflict;
  * a problem on the records list that another record denies ("no asthma",
    "denies a diagnosis of X", "X ruled out") — family history never counts;
  * the same body part described as left in one record and right in another;
  * the same lab test recorded with different units, or with different
    values on the same day;
  * a blanket "no known drug allergies" beside listed allergies (qualified
    as an absence statement, not a contradiction).

Detection is deliberately narrow: only exact same-subject matches count, an
undated side is qualified rather than guessed at, and everything shown is a
dated, attributable pair of the records' own words with a link back to the
original record. Nothing here is medical advice and nothing is diagnosed.

The patient's side of the lane is a decision, never an edit: `clarify`,
`adjudicate` (record A / record B / unclear) and `reopen` store only the
patient's own note or choice against a version hash of the two source
records. If either source record has changed since, the stored decision is
refused as stale (BadRequest) and the panel shows it as stale until the
patient decides again. `question` drafts a plain question to ask a clinician
and keeps nothing. The original records are never rewritten: this module
holds no write path to any card.

`handle(rc, body, records, space)` follows the Ask desk contract: the parent
authenticates and builds `records` (list of corpus.Record) and scopes
`space`; view never mutates space; every other op mutates it and the parent
persists it under the account key.
"""
from __future__ import annotations

import hashlib
import re

from balm.core.web import BadRequest, NotFoundE

from .corpus import Record, clean

MAX_CONFLICTS = 40          # the panel stays bounded; more is never hidden silently
MAX_SCAN_RECORDS = 600      # detection cost stays linear-ish and bounded
MAX_PAIRS_PER_GROUP = 200   # pairwise explosion guard inside one subject group
NOTE_MAX = 2000             # the patient's own note, bounded
QUESTION_MAX = 600          # the drafted question, bounded
EXCERPT_CHARS = 400         # one side of a conflict, the record's own words

OPS = ("view", "clarify", "adjudicate", "reopen", "question")
DECISIONS = ("a", "b", "unclear")

# Words that make a statement about somebody's family rather than the patient.
_FAMILY = re.compile(
    r"\b(family|mother|father|mom|dad|parent|sibling|brother|sister|son|daughter|"
    r"grandmother|grandfather|grandparent|aunt|uncle|cousin|twin)\b", re.I)
# Words that deny what they govern.
_DENIAL = re.compile(
    r"\b(no|not|denies|denied|deny|ruled\s+out|negative|absent|never|without)\b", re.I)
_ABSENCE_ALLERGY = re.compile(
    r"\b(?:no|denies|denied|deny\s+any|without)\s+(?:known\s+)?(?:drug\s+|food\s+|seasonal\s+)?"
    r"allerg(?:y|ies)\b|\bNKDA\b|\ballerg(?:y|ies)?\s*[:=-]\s*none\b", re.I)
_SIDE = re.compile(
    r"\b(left|right)\b(?:\s+(?:the|my|your|his|her|their|of|with|in|on|at|pain|ache|swelling|"
    r"x-?ray|scan|study|report|region|area|joint|side))?\s+"
    r"(knee|shoulder|hip|elbow|ankle|hand|arm|leg|foot|ankle|eye|ear|kidney|lung|breast|"
    r"thumb|finger|toe|groin|thigh|calf|heel|rib)\b", re.I)
_CLAUSE = re.compile(r"[^.;\n]+")
_DETAIL = re.compile(r"^Detail:\s*(.+)$", re.M)
_DOSE = re.compile(r"^Dose:\s*(.+)$", re.M)
_SCHEDULE = re.compile(r"^Schedule:\s*(.+)$", re.M)
_STOPPED = re.compile(r"^Stopped:\s*(\d{4}-\d{2}-\d{2})", re.M)
_LAB_LINE = re.compile(r"^([A-Za-z][A-Za-z0-9 \-]{0,60}?):\s*([-+]?[\d.,]+)\s*([A-Za-zμµ%][A-Za-zμµ%0-9.^/-]*)?\s*$", re.M)
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")

CATEGORY_TITLES = {
    "allergy_conflict": "Allergy entries disagree",
    "allergy_medication": "Allergy against a current medicine",
    "medication_conflict": "Medicine records disagree",
    "problem_denied": "Problem listed, then denied",
    "side_conflict": "Left and right for the same body part",
    "unit_conflict": "The same test in different units",
    "value_conflict": "The same test, different values the same day",
    "absence_allergy": "A blanket 'no allergies' beside listed allergies",
}


def _hash(record: Record) -> str:
    return hashlib.sha256(f"{record.ref}|{record.date}|{record.text}".encode("utf-8")).hexdigest()[:16]


def _cid(category: str, ref_a: str, ref_b: str) -> str:
    pair = tuple(sorted((ref_a, ref_b)))
    return hashlib.sha256(f"{category}|{pair[0]}|{pair[1]}".encode("utf-8")).hexdigest()[:16]


def _norm(value) -> str:
    return " ".join(str(value or "").lower().split())


def _clauses(text: str):
    """[(start, end, clause_text)] — the record's own punctuation boundaries."""
    return [(m.start(), m.end(), m.group(0)) for m in _CLAUSE.finditer(text or "")]


def _family_near(text: str, start: int, end: int) -> bool:
    """A family word inside the clause that holds this match: the statement is
    about somebody's family, never counted as the patient's."""
    for _s, _e, clause in _clauses(text):
        if _s <= start and end <= _e:
            return bool(_FAMILY.search(clause))
    return bool(_FAMILY.search(text[max(0, start - 80):end + 80]))


# ------------------------------------------------------------------ detection
def _allergy_detail(record: Record) -> str:
    m = _DETAIL.search(record.text or "")
    return _norm(m.group(1) if m else record.text)


def _detect_allergies(allergies: list[Record], out: list) -> None:
    groups: dict[str, list[Record]] = {}
    for r in allergies:
        groups.setdefault(_norm(r.title), []).append(r)
    for name, group in groups.items():
        if len(group) < 2:
            continue
        pairs = 0
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                a, b = group[i], group[j]
                if _allergy_detail(a) == _allergy_detail(b):
                    continue
                out.append(_pair("allergy_conflict", name, a, b))
                pairs += 1
                if pairs >= MAX_PAIRS_PER_GROUP:
                    break
            if pairs >= MAX_PAIRS_PER_GROUP:
                break


def _detect_allergy_meds(allergies: list[Record], meds: list[Record], out: list) -> None:
    current = [m for m in meds if "Status: current" in (m.text or "") or (m.text or "").rstrip().endswith("Status: current")]
    for a in allergies:
        aname = _norm(a.title)
        for m in current:
            if _norm(m.title) == aname and aname:
                out.append(_pair("allergy_medication", aname, a, m))


def _med_dates(record: Record) -> tuple[str, str]:
    text = record.text or ""
    start = record.date if _DAY.match(record.date or "") else ""
    if not start:
        m = re.search(r"^Started:\s*(\d{4}-\d{2}-\d{2})", text, re.M)
        start = m.group(1) if m else ""
    stopped = _STOPPED.search(text)
    return start, (stopped.group(1) if stopped else "")


def _detect_meds(meds: list[Record], out: list) -> None:
    groups: dict[str, list[Record]] = {}
    for m in meds:
        if _norm(m.title):
            groups.setdefault(_norm(m.title), []).append(m)
    for _name, group in groups.items():
        if len(group) < 2:
            continue
        pairs = 0
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                a, b = group[i], group[j]
                ta, tb = a.text or "", b.text or ""
                ma, mb = _DOSE.search(ta), _DOSE.search(tb)
                da = _norm(ma.group(1) if ma else "")
                db = _norm(mb.group(1) if mb else "")
                na, nb = _SCHEDULE.search(ta), _SCHEDULE.search(tb)
                sa = _norm(na.group(1) if na else "")
                sb = _norm(nb.group(1) if nb else "")
                if da == db and sa == sb:
                    continue
                # A course that finished, then a new one much later: history, not conflict.
                a_start, a_stop = _med_dates(a)
                b_start, b_stop = _med_dates(b)
                a_cur, b_cur = "Status: current" in (a.text or ""), "Status: current" in (b.text or "")
                separated = ((a_stop and b_start and a_stop < b_start) or (b_stop and a_start and b_stop < a_start))
                if separated and not (a_cur and b_cur):
                    continue
                out.append(_pair("medication_conflict", _name, a, b))
                pairs += 1
                if pairs >= MAX_PAIRS_PER_GROUP:
                    break
            if pairs >= MAX_PAIRS_PER_GROUP:
                break


def _detect_problems(problems: list[Record], others: list[Record], out: list) -> None:
    for p in problems:
        name = _norm(p.title)
        if not name or len(name) < 3:
            continue
        pattern = re.compile(r"\b" + re.escape(name) + r"\b", re.I)
        seen = set()
        for r in others:
            if r.ref == p.ref or r.ref in seen:
                continue
            for _s, _e, clause in _clauses(r.text):
                if not pattern.search(clause) or not _DENIAL.search(clause):
                    continue
                if _FAMILY.search(clause):
                    continue
                out.append(_pair("problem_denied", name, p, r))
                seen.add(r.ref)
                break


def _detect_sides(records: list[Record], out: list) -> None:
    sides: dict[str, dict[str, list[Record]]] = {}
    for r in records:
        for m in _SIDE.finditer(r.text or ""):
            if _family_near(r.text, m.start(), m.end()):
                continue
            part = m.group(2).lower()
            sides.setdefault(part, {}).setdefault(m.group(1).lower(), []).append(r)
    for part, by_side in sides.items():
        if "left" not in by_side or "right" not in by_side:
            continue
        a, b = by_side["left"][0], by_side["right"][0]
        if a.ref != b.ref:
            out.append(_pair("side_conflict", part, a, b))


def _lab_facts(record: Record) -> list[tuple[str, str, str]]:
    """(test name, value, unit) — the record's own rows, or its own lines."""
    out = []
    rows = getattr(record, "lab_rows", ()) or ()
    for row in rows:
        try:
            name, value, unit = row[0], row[1], row[2]
        except (TypeError, IndexError):
            continue
        if name and value:
            out.append((_norm(name), _norm(value), _norm(unit)))
    if out:
        return out
    for m in _LAB_LINE.finditer(record.text or ""):
        name = _norm(m.group(1))
        if name and name != "collected":
            out.append((name, _norm(m.group(2)), _norm(m.group(3) or "")))
    return out


def _detect_labs(labs: list[Record], out: list) -> None:
    by_test: dict[str, list[tuple[Record, str, str]]] = {}
    for r in labs:
        for name, value, unit in _lab_facts(r):
            by_test.setdefault(name, []).append((r, value, unit))
    for name, facts in by_test.items():
        units = {u for _r, _v, u in facts if u}
        if len(units) > 1:
            # the same test recorded in two different units: show the first pair found
            seen_units = set()
            for r, _v, u in facts:
                if not u or u in seen_units:
                    continue
                seen_units.add(u)
                if len(seen_units) == 2:
                    break
            pair = [ (r, u) for r, _v, u in facts if u and u in seen_units ]
            if len(pair) >= 2:
                out.append(_pair("unit_conflict", name, pair[0][0], pair[1][0]))
        same_day: dict[str, list[tuple[Record, str]]] = {}
        for r, value, unit in facts:
            if r.date and _DAY.match(r.date):
                same_day.setdefault((r.date, unit), []).append((r, value))
        for (_day, _unit), group in same_day.items():
            values = {_norm(v) for _r, v in group}
            if len(values) > 1 and len(group) >= 2:
                out.append(_pair("value_conflict", f"{name} {_day}", group[0][0], group[1][0]))


def _detect_absence(records: list[Record], allergies: list[Record], out: list) -> None:
    if not allergies:
        return
    for r in records:
        if r.card == "records" and r.kind == "Allergy":
            continue
        if _ABSENCE_ALLERGY.search(r.text or ""):
            out.append(_pair("absence_allergy", "allergies", r, allergies[0],
                             qualifiers=("absence_statement",)))


def _pair(category: str, subject: str, a: Record, b: Record, qualifiers: tuple = ()) -> dict:
    sources = [a, b]
    quals: list[str] = list(qualifiers)
    if not (a.date and b.date):
        quals.append("temporality_unknown")
    return {
        "id": _cid(category, a.ref, b.ref),
        "category": category,
        "title": CATEGORY_TITLES[category],
        "subject": subject,
        "qualifiers": quals,
        "sources": [{"ref": r.ref, "card": r.card, "kind": r.kind, "title": r.title,
                     "date": r.date, "href": r.href, "excerpt": clean(r.text, EXCERPT_CHARS),
                     "hash": _hash(r)} for r in sources],
    }


def detect(records: list[Record]) -> list[dict]:
    """The conservative conflict list. Read-only: nothing here is written."""
    scanned = records[:MAX_SCAN_RECORDS]
    allergies = [r for r in scanned if r.card == "records" and r.kind == "Allergy"]
    problems = [r for r in scanned if r.card == "records" and r.kind == "Problem"]
    meds = [r for r in scanned if r.card == "meds" and r.kind.startswith("Medicine")]
    labs = [r for r in scanned if r.card == "labs"]
    others = [r for r in scanned if r not in problems]
    out: list[dict] = []
    _detect_allergies(allergies, out)
    _detect_allergy_meds(allergies, meds, out)
    _detect_meds(meds, out)
    _detect_problems(problems, others, out)
    _detect_sides(scanned, out)
    _detect_labs(labs, out)
    _detect_absence(scanned, allergies, out)
    seen, unique = set(), []
    for c in out:
        if c["id"] in seen:
            continue
        seen.add(c["id"])
        unique.append(c)
    unique.sort(key=lambda c: (c["category"], c["id"]))
    return unique[:MAX_CONFLICTS]


# --------------------------------------------------------------------- questions
def _draft_question(conflict: dict) -> str:
    a, b = conflict["sources"]
    when_a = f"dated {a['date']}" if a["date"] else "undated"
    when_b = f"dated {b['date']}" if b["date"] else "undated"
    subject = conflict.get("subject") or "this"
    text = (f"My records disagree about {subject}. "
            f"One entry ({a['kind']}, {when_a}: {a['title']}) says: {a['excerpt'][:200]} "
            f"Another ({b['kind']}, {when_b}: {b['title']}) says: {b['excerpt'][:200]} "
            f"Which one is current, and what should I do about the other?")
    return clean(text, QUESTION_MAX)


# ------------------------------------------------------------------------ handle
def _check_body(body) -> str:
    if not isinstance(body, dict):
        raise BadRequest("This desk works with a plain request body.")
    op = body.get("op")
    if op not in OPS:
        raise BadRequest("That is not something this desk does. Choose one of: clarify, adjudicate, reopen, ask a question.")
    return op


def _check_records(records) -> list[Record]:
    if not isinstance(records, list) or not all(isinstance(r, Record) for r in records):
        raise BadRequest("The records for this desk could not be read. Please try again.")
    return records


def _find(conflicts: list[dict], body) -> dict:
    cid = body.get("conflict_id")
    if not isinstance(cid, str) or not cid:
        raise BadRequest("Which disagreement is this about? Pick one from the list.")
    for c in conflicts:
        if c["id"] == cid:
            return c
    raise NotFoundE("That disagreement is no longer in your records. It may have been resolved or the records changed.")


def _check_fresh(conflict: dict, body) -> list[str]:
    hashes = body.get("hashes")
    current = [s["hash"] for s in conflict["sources"]]
    if not isinstance(hashes, list) or len(hashes) != 2 or any(not isinstance(h, str) for h in hashes):
        raise BadRequest("This decision needs the two source records as they are now. Please review the disagreement again.")
    if hashes != current:
        raise BadRequest("These records have changed since this decision was made. Please review the disagreement again — your earlier note is kept as stale until you decide once more.")
    return current


def _note(body) -> str:
    note = body.get("note")
    if note is None:
        return ""
    if not isinstance(note, str):
        raise BadRequest("Your note must be text.")
    note = clean(note, NOTE_MAX)
    return note


def _status(conflict: dict, space: dict) -> dict:
    decisions = space.get("decisions") if isinstance(space.get("decisions"), dict) else {}
    stored = decisions.get(conflict["id"])
    out = {"status": "open", "note": "", "decision": ""}
    if isinstance(stored, dict):
        current = [s["hash"] for s in conflict["sources"]]
        if stored.get("hashes") == current:
            out = {"status": stored.get("state", "open"),
                   "note": stored.get("note", "") if isinstance(stored.get("note"), str) else "",
                   "decision": stored.get("decision", "") if isinstance(stored.get("decision"), str) else ""}
        else:
            out["status"] = "stale"
    return out


def handle(rc, body, records, space) -> dict:
    """The Reconcile desk. See the module docstring for what each op keeps."""
    op = _check_body(body)
    records = _check_records(records)
    if not isinstance(space, dict):
        raise BadRequest("This desk needs its workspace. Please try again.")
    conflicts = detect(records)
    if op == "view":
        return {
            "conflicts": [{**c, **_status(c, space)} for c in conflicts],
            "counts": {cat: sum(1 for c in conflicts if c["category"] == cat) for cat in CATEGORY_TITLES},
            "limits": {"max_conflicts": MAX_CONFLICTS, "note_max": NOTE_MAX},
            "notes": "This desk only points at disagreements in your own records. "
                     "It does not diagnose, advise, or change any record. "
                     "The decision you save is yours, kept against these exact records.",
        }
    conflict = _find(conflicts, body)
    hashes = _check_fresh(conflict, body)
    if op == "question":
        return {"conflict_id": conflict["id"], "question": _draft_question(conflict)}
    space: dict = space if isinstance(space, dict) else {}
    decisions = space.get("decisions")
    if not isinstance(decisions, dict):
        decisions = {}
        space["decisions"] = decisions
    entry = {"hashes": hashes}
    if op == "clarify":
        note = _note(body)
        if not note:
            raise BadRequest("A clarification needs your own words. Write a sentence or two about which entry is right, or what actually happened.")
        entry.update({"state": "clarified", "note": note, "decision": ""})
    elif op == "adjudicate":
        decision = body.get("decision")
        if decision not in DECISIONS:
            raise BadRequest("Please choose what you think is right: record A, record B, or that it is unclear.")
        entry.update({"state": "adjudicated", "note": _note(body), "decision": decision})
    elif op == "reopen":
        entry.update({"state": "reopened", "note": "", "decision": ""})
    decisions[conflict["id"]] = entry
    return {"conflict_id": conflict["id"], "saved": True, **_status(conflict, space)}