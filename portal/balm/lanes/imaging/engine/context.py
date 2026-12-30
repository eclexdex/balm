"""The person's own record, as the image read sees it (ERRATA E18, E19).

BALM's point is that the pieces usually scattered across departments sit in one
place. Once the read has given its verdict from the pictures alone and that
verdict is stored (ERRATA E19), it is shown a compact, plain-text block built
from the person's record: what the study was for, visits near its date, active
problems, current medicines, past procedures and their own notes on this and
earlier imaging. (Under E18 the block went to a second read of every series.)

Documents the Records card has read are part of the record too (ERRATA E22:
its export's `documents.json` carries what kind of document each is, its date
and its text in parts). A document linked to this study as its report is
quoted first; then imaging reports, and visit notes, letters, discharge
summaries and pathology reports dated near the study. They follow the block
under their own bound (MAX_DOCUMENTS, MAX_DOCUMENTS_CHARS), so a long report
never pushes the visits and problems out.

Other cards are read the way the swarm reads them: its content source
(`LaneContentSource`) over each lane's ERRATA E1 export hook, as this person.
Because this reads across cards it needs the consent that lets the swarm do so
(`swarm`); without it nothing here is read and the study gets the read from the
pictures alone. Each card read is audited as `imaging.context_read`.

The block is bounded (MAX_CONTEXT_CHARS) and carries no ids, account details or
provider names: chosen fields only, never a whole exported item. A stored
document is quoted in its own words (that is what a report is: it may name the
people who wrote it); its file name, label, hash and ids are never included.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from balm.core import audit as audit_mod
from balm.core import consent as consent_mod

from . import airead, store

MAX_CONTEXT_CHARS = 4000
CONSENT_SCOPE = "swarm"            # the consent under which the swarm reads across cards
VISIT_DAYS_BEFORE = 180            # a visit this long before the study is "near" it
VISIT_DAYS_AFTER = 30
MAX_VISITS = 4
MAX_DOCUMENTS = 3                  # stored documents quoted after the block
MAX_DOCUMENT_CHARS = 2400          # of one document's text (its start and its end when it is longer)
MAX_DOCUMENTS_CHARS = 6000         # of the whole documents part, on top of MAX_CONTEXT_CHARS
CARDS = ("visit", "records", "meds")
REPORT_HEADING = "Report stored in Records for this study (a document linked to it):"
OTHER_DOCUMENT = "Other document in Records"   # starts each such line; airead.location_check skips them
_CUT = " … [part of this document is not shown here] … "
# Kinds of document worth quoting when they are not linked to the study (the
# words Records gives a document it has read, or its class id).
_IMAGING_REPORT = ("imaging report", "imaging_report")
_NARRATIVE = ("pathology", "visit note", "visit_note", "discharge", "letter", "referral")

_ACTIVE_PROBLEM = ("active", "recurrence", "relapse")
_PAST_PROBLEM = ("inactive", "remission", "resolved")
_DONE_PROCEDURE = ("completed", "in-progress")


@dataclass
class History:
    attached: bool
    # "consent" | "nothing"; the threaded read adds "consent_withdrawn" | "no_verdict"
    why_not: str = ""
    text: str = ""
    sections: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"attached": self.attached, "why_not": self.why_not,
                "sections": list(self.sections), "chars": len(self.text), "text": self.text}


def _clean(value, cap: int) -> str:
    """Printable, one line, bounded; never able to close the prompt's record block."""
    text = "".join(ch if ch.isprintable() else " " for ch in str(value or ""))
    text = " ".join(text.replace("<<<", "<").replace(">>>", ">").split())
    return text[:cap].rstrip() + ("…" if len(text) > cap else "")


def _day(value) -> date | None:
    try:
        return date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


def record_source(user_id: str):
    """The swarm's content source over the lanes' export hooks, as this person,
    off the request path (the job worker). None when there is no app or the
    swarm lane is not installed: the read then has the study's own facts only."""
    try:
        from balm.lanes.swarm.engine.sources import LaneContentSource  # noqa: PLC0415
    except Exception:  # noqa: BLE001
        return None
    from balm.core import db as db_mod  # noqa: PLC0415
    from balm.core import jobs as jobs_mod  # noqa: PLC0415
    from balm.core.web import RequestContext, User  # noqa: PLC0415

    app = getattr(jobs_mod, "_APP", None)
    lanes = getattr(getattr(app, "state", None), "lanes", None)
    if not app or not lanes:
        return None
    row = db_mod.get_db().execute(
        "SELECT id, email, display_name, role FROM users WHERE id=?", (user_id,)).fetchone()
    if row is None:
        return None
    user = User(row["id"], row["email"], row["display_name"], row["role"])

    class _ReadContext(RequestContext):
        """What an export hook needs, as this person. A hook's own audit call is
        dropped: gather() writes one imaging.context_read row per card instead,
        so the person sees the image read took it, not a phantom export."""

        def audit(self, action, *, target_type=None, target_id=None, meta=None):
            return None

    def factory(_lane_id: str):
        return _ReadContext(None, settings=app.state.settings, app=app, user=user)

    return LaneContentSource([lane for lane in lanes if getattr(lane, "id", None) in CARDS], factory)


def _card_files(source, user_id: str, card: str, filenames: tuple[str, ...]) -> dict[str, list[dict]]:
    """The items of one card's export files, through the swarm's content
    source: {filename: [item, ...]}. The card is exported once and audited
    once, however many of its files are read."""
    out: dict[str, list[dict]] = {name: [] for name in filenames}
    if source is None or card not in getattr(source, "lanes", {}):
        return out
    try:
        pairs = source._items(card)  # noqa: SLF001 — the swarm's reader of lane exports
    except Exception:  # noqa: BLE001 — a card that cannot be read adds nothing
        return out
    for path, it in pairs:
        if not isinstance(it, dict):
            continue
        for name in filenames:
            if str(path).endswith(name):
                out[name].append(it)
                break
    try:
        audit_mod.record(user_id, "imaging.context_read", subject_user_id=user_id,
                         target_type="lane", target_id=card,
                         meta={"items": sum(len(items) for items in out.values())}, ip="")
    except Exception:  # noqa: BLE001 — the audit must not fail the read
        pass
    return out


def _card_items(source, user_id: str, card: str, filename: str) -> list[dict]:
    """The items of one export file of one card."""
    return _card_files(source, user_id, card, (filename,))[filename]


# ------------------------------------------------------------------ sections
def _study_lines(user_id: str, blobs, detail: dict) -> tuple[list[str], bool]:
    """(lines, has_substance): the study's description and what was asked for."""
    desc = _clean(airead.expand_shorthand(detail.get("desc")), 200)
    kind = ", ".join(airead.modality_name(m) for m in detail.get("modalities") or [])
    part = airead.body_part_words(detail.get("body_part"))
    about = "; ".join(x for x in (kind, part) if x)
    when = str(detail.get("study_date") or "")[:10]
    head = "This study: " + (desc or "no description recorded")
    if about:
        head += f" ({about})"
    if when:
        head += f", dated {when}"
    lines = [head + "."]
    facts: dict = {}
    for s in detail.get("series") or []:
        if s.get("instances"):
            try:
                facts = store.instance_header_facts(user_id, blobs, s["instances"][0]["id"])
            except Exception:  # noqa: BLE001
                facts = {}
            break
    for key, label in (("reason", "Reason given with the scan"),
                       ("history", "History given with the scan"),
                       ("diagnosis", "Diagnosis recorded with the scan"),
                       ("requested", "Procedure requested")):
        if facts.get(key):
            lines.append(f"{label}: {_clean(facts[key], 400)}")
    return lines, bool(desc) or len(lines) > 1


def _visit_lines(items: list[dict], study_day: date | None) -> list[str]:
    dated = []
    for v in items:
        day = _day(v.get("visit_date"))
        if day is None or not (v.get("reason") or v.get("summary")):
            continue
        gap = (day - study_day).days if study_day else 0
        if study_day and not (-VISIT_DAYS_BEFORE <= gap <= VISIT_DAYS_AFTER):
            continue
        dated.append((abs(gap) if study_day else -day.toordinal(), gap, day, v))
    dated.sort(key=lambda t: t[0])
    lines = []
    for _rank, gap, day, v in sorted(dated[:MAX_VISITS], key=lambda t: t[2]):
        if not study_day:
            rel = ""
        elif gap == 0:
            rel = " (the day of the study)"
        else:
            rel = f" ({abs(gap)} day{'' if abs(gap) == 1 else 's'} {'before' if gap < 0 else 'after'} the study)"
        parts = [f"reason: {_clean(v.get('reason'), 240)}" if v.get("reason") else "",
                 _clean(v.get("summary"), 420) if v.get("summary") else ""]
        lines.append(f"- {day.isoformat()}{rel}: " + ". ".join(p for p in parts if p))
    return lines


def _named(items: list[dict], kind: str, statuses: tuple[str, ...], cap: int,
           dated: str = "") -> list[str]:
    """Record items of one kind and status as "name, <dated> YYYY-MM-DD"."""
    out = []
    for it in items:
        if it.get("kind") != kind or str(it.get("status") or "").lower() not in statuses:
            continue
        name = _clean(it.get("display"), 100)
        if not name:
            continue
        when = str(it.get("effective_dt") or "")[:10]
        out.append(f"{name}, {dated} {when}".replace("  ", " ") if when else name)
        if len(out) >= cap:
            break
    return out


def _medicine_lines(meds: list[dict], record_items: list[dict], study_day: date | None) -> list[str]:
    out, seen = [], set()
    for m in meds:
        start, end = _day(m.get("start_day")), _day(m.get("end_day"))
        # the Medications card's own reading (ERRATA E41): a course whose planned
        # last day has passed is not taken now, though Stop was never pressed
        current = bool(m.get("active")) and m.get("current") is not False
        # a stopped medicine is placed at the study date only by a start day the person gave;
        # one restarted after a stop was taken in periods, each with its own days (ERRATA E41)
        periods = [(start, end)] + [(_day(e.get("start_day")), _day(e.get("end_day")))
                                    for e in m.get("earlier_periods") or [] if isinstance(e, dict)]
        at_study = bool(study_day and any(s is not None and s <= study_day and e and e >= study_day
                                          for s, e in periods))
        name = _clean(m.get("name"), 80)
        if not name or not (current or at_study) or name.lower() in seen:
            continue
        seen.add(name.lower())
        detail = " ".join(x for x in (_clean(m.get("dose"), 40), _clean(m.get("schedule"), 60)) if x)
        out.append(f"{name} {detail}".strip() + ("" if current else " (stopped since)"))
    for it in record_items:
        name = _clean(it.get("display"), 80)
        if (it.get("kind") == "medication" and str(it.get("status") or "").lower() == "active"
                and name and name.lower() not in seen):
            seen.add(name.lower())
            out.append(name)
    return out[:25]


# When the person confirms a report Records read, Records adds its text to the
# study as a note headed 'Radiologist's report (from the document "<file name>"
# in Records):'. The note is the person's record; the file name is not handed on.
_FROM_RECORDS = re.compile(r"\A(Radiologist's report) \(from the document \".{0,300}?\" in Records\):", re.S)


def _note_lines(notes: list[dict]) -> list[str]:
    lines = []
    for n in notes[:6]:
        if n.get("this_study"):
            where = "On this study"
        else:
            desc = _clean(airead.expand_shorthand(n.get("desc")), 80)
            where = ", ".join(x for x in (str(n.get("study_date") or "")[:10], desc) if x) or "An earlier study"
        text = _FROM_RECORDS.sub(r"\1:", str(n.get("text") or ""))
        lines.append(f"- {where}: {_clean(text, 400)}")
    return lines


def _document_text(row: dict) -> str:
    """The text Records read out of a stored document: its parts, in order."""
    parts = row.get("text_parts")
    if not isinstance(parts, list):
        return ""
    return " ".join(str(p.get("text") or "") for p in parts if isinstance(p, dict) and p.get("text"))


def _quoted(text: str, cap: int) -> str:
    """One line of at most about `cap` characters. A longer document keeps its
    start and its end (a report's conclusion is at the end) and says what is
    between them is not shown."""
    raw = str(text or "")
    half = max(1, (cap - len(_CUT)) // 2)
    if len(raw) > 8 * cap:                # a long document: only its two ends are looked at
        head, tail = _clean(raw[:4 * cap], 10 ** 9), _clean(raw[-4 * cap:], 10 ** 9)
        return head[:half].rstrip() + _CUT + tail[-half:].lstrip()
    whole = _clean(raw, 10 ** 9)
    if len(whole) <= cap:
        return whole
    return whole[:half].rstrip() + _CUT + whole[-half:].lstrip()


def _kind_words(row: dict) -> str:
    return _clean(str(row.get("kind_of_document") or "").replace("_", " "), 60) or "a document"


def _document_lines(items: list[dict], study_id: str, study_day: date | None) -> tuple[list[str], list[str]]:
    """(the report linked to this study, other documents worth reading): one
    line each, the linked ones first and the rest nearest the study first.

    Only documents Records has read (they carry text). Not linked to the
    study: an imaging report up to VISIT_DAYS_AFTER after it (earlier ones are
    what it is compared with), or a visit note, letter, discharge summary or
    pathology report dated like a visit near it. Lab reports, medicine lists,
    vaccine records, bills and unclassified documents are left out."""
    linked, others = [], []
    for row in items:
        if "text_parts" not in row:
            continue                      # a link or a text part inside a document, or one never read
        text = _document_text(row)
        if not text.strip():
            continue
        kind = _kind_words(row)
        day = _day(row.get("document_date"))
        gap = (day - study_day).days if day and study_day else None
        if gap is None:
            rel = ""
        elif gap == 0:
            rel = "the day of the study"
        else:
            rel = f"{abs(gap)} day{'' if abs(gap) == 1 else 's'} {'before' if gap < 0 else 'after'} the study"
        dated = f", dated {day.isoformat()}" if day else ", no date found in it"
        links = row.get("links") if isinstance(row.get("links"), list) else []
        if study_id and any(isinstance(k, dict) and k.get("card") == "imaging"
                            and str(k.get("id") or "") == study_id for k in links):
            linked.append((0 if gap is None else abs(gap), kind + dated + (f" ({rel})" if rel else ""), text))
            continue
        about = kind + dated + (f", {rel}" if rel else "")
        low = kind.lower()
        if any(w in low for w in _IMAGING_REPORT):
            if gap is not None and gap > VISIT_DAYS_AFTER:
                continue                  # a report on a later study says nothing about this one
            rank = (0, abs(gap) if gap is not None else 10 ** 6)
        elif any(w in low for w in _NARRATIVE):
            if day is None or (gap is not None and not (-VISIT_DAYS_BEFORE <= gap <= VISIT_DAYS_AFTER)):
                continue
            rank = (1, abs(gap) if gap is not None else -day.toordinal())
        else:
            continue
        others.append((rank, about, text))
    linked.sort(key=lambda t: t[0])
    others.sort(key=lambda t: t[0])
    room = max(0, MAX_DOCUMENTS - len(linked[:MAX_DOCUMENTS]))
    return ([f"- {about[0].upper()}{about[1:]}: {_quoted(text, MAX_DOCUMENT_CHARS)}"
             for _rank, about, text in linked[:MAX_DOCUMENTS]],
            [f"{OTHER_DOCUMENT} ({about}): {_quoted(text, MAX_DOCUMENT_CHARS)}"
             for _rank, about, text in others[:room]])


def _documents_part(linked: list[str], others: list[str]) -> tuple[str, list[str]]:
    """The documents part of the record: whole lines only, at most
    MAX_DOCUMENTS_CHARS, and a line saying so when a document did not fit."""
    out: list[str] = []
    names: list[str] = []
    used = left_out = 0
    for name, heading, lines in (("report for this study", REPORT_HEADING, linked),
                                 ("other documents", "", others)):
        kept = []
        for line in lines:
            cost = len(line) + 1 + (len(heading) + 1 if heading and not kept else 0)
            if used + cost > MAX_DOCUMENTS_CHARS - 80:
                left_out += 1
                continue
            kept.append(line)
            used += cost
        if kept:
            out.extend(([heading] if heading else []) + kept)
            names.append(name)
    if left_out and out:
        out.append(f"({left_out} more document{'' if left_out == 1 else 's'} in Records not shown here.)")
    return "\n".join(out), names


def _assemble(sections: list[tuple[str, str, list[str], bool]]) -> tuple[str, list[str]]:
    """Sections in priority order into one block of at most MAX_CONTEXT_CHARS.
    (name, heading, lines, inline): inline lines are joined on one line."""
    out: list[str] = []
    used = 0
    names: list[str] = []
    for name, heading, lines, inline in sections:
        if not lines:
            continue
        if inline:
            body, kept = heading + " ", []
            for item in lines:
                if used + len(body) + len("; ".join(kept + [item])) + 1 > MAX_CONTEXT_CHARS:
                    break
                kept.append(item)
            if not kept:
                continue
            more = "; more not shown" if len(kept) < len(lines) else ""
            chunk = [body + "; ".join(kept) + more]
        else:
            chunk = [heading] if heading else []
            size = used + sum(len(c) + 1 for c in chunk)
            for line in lines:
                if size + len(line) + 1 > MAX_CONTEXT_CHARS:
                    break
                chunk.append(line)
                size += len(line) + 1
            if len(chunk) == (1 if heading else 0):
                continue
        out.extend(chunk)
        used += sum(len(c) + 1 for c in chunk)
        names.append(name)
    return "\n".join(out)[:MAX_CONTEXT_CHARS], names


_UNSET = object()


def gather(user_id: str, ukey, blobs, detail: dict, *, source=_UNSET, allowed: bool | None = None) -> History:
    """The record block for one study, or why there is none.

    `allowed`: whether the cross-card consent is on (looked up when None).
    `source`: the content source to read other cards through (built for the job
    worker when not given; tests pass one over fake lanes)."""
    if allowed is None:
        allowed = consent_mod.is_allowed(user_id, CONSENT_SCOPE)
    if not allowed:
        return History(False, "consent")
    if source is _UNSET:
        source = record_source(user_id)
    study_day = _day(detail.get("study_date"))
    study, substance = _study_lines(user_id, blobs, detail)
    visits = _visit_lines(_card_items(source, user_id, "visit", "visits.json"), study_day)
    records = _card_files(source, user_id, "records", ("items.json", "documents.json"))
    record_items = records["items.json"]
    documents, documents_in = _documents_part(*_document_lines(
        records["documents.json"], str(detail.get("id") or ""), study_day))
    medicines = _medicine_lines(_card_items(source, user_id, "meds", "medications.json"),
                                record_items, study_day)
    try:
        notes = _note_lines(store.notes_through(user_id, ukey, detail["id"]))
    except Exception:  # noqa: BLE001 — notes that cannot be opened are left out
        notes = []
    sections = [
        ("this study", "", study, False),
        ("visits", "Visits near the study date:" if study_day else "Most recent visits:", visits, False),
        ("problems", "Active problems:",
         _named(record_items, "problem", _ACTIVE_PROBLEM, 20, "since"), True),
        ("medicines", "Current medicines:", medicines, True),
        ("imaging notes", "The person's own notes on this and earlier imaging:", notes, False),
        ("procedures", "Past procedures:",
         _named(record_items, "procedure", _DONE_PROCEDURE, 10, "on"), True),
        ("past problems", "Past problems (resolved or in remission):",
         _named(record_items, "problem", _PAST_PROBLEM, 10, "from"), True),
    ]
    if not documents and not substance and not any(
            lines for name, _h, lines, _i in sections if name != "this study"):
        return History(False, "nothing")
    text, names = _assemble(sections)
    if documents:
        text = f"{text}\n{documents}" if text else documents
    return History(True, "", text, names + documents_in)
