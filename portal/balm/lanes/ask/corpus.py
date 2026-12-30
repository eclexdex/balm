"""balm.lanes.ask.corpus — a person's records as dated, searchable excerpts.

Ask reads the other cards the way the Swarm does: through each lane's
ERRATA E1 export hook, reached with the Swarm's content source
(`balm.lanes.swarm.engine.sources.LaneContentSource`), as this person. No
lane's tables are touched and no lane is imported. Each exported item becomes
a Record (what it is, its title, its date, its text, the card that opens it)
and each record is cut into Excerpts short enough to hand to a model.

Cards read: visits, the records list (problems, allergies, procedures,
immunizations, medications) and stored documents with whatever text the
Records card has extracted from them, lab reports with their values,
medicines, imaging studies with the person's notes, a radiologist's report
pasted for a report check (the whole text; for a check made before the whole
text was kept, the part that was kept) and AI image reads the person has
marked as reviewed, cases with their notes, and Swarm reviews the person
released.

Two kinds of text are AI-written and are marked so on the record: a reviewed
AI image read and a released Swarm review. An unreviewed AI image read is
never used.

A card's shape may change (other cards evolve on their own). Every adapter
reads with `.get`, and a card whose known files yield nothing is read by the
Swarm's own generic walker instead, so its items still become records.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from balm.lanes.swarm.engine import sources as swarm_sources

# card -> the name the page shows for it
CARDS = (
    ("visit", "Visits"),
    ("records", "Records"),
    ("labs", "Labs"),
    ("meds", "Medications"),
    ("imaging", "Imaging"),
    ("case", "Cases"),
    ("swarm", "Swarm reviews you released"),
)
CARD_TITLES = dict(CARDS)

SEARCHED, EMPTY, UNAVAILABLE, NOT_INSTALLED, CONSENT_OFF = (
    "searched", "empty", "unavailable", "not_installed", "consent_off")

EXCERPT_CHARS = 900          # one excerpt's body
RECORD_CHARS = 120_000       # one record's text (a long document)
MAX_EXCERPTS_PER_RECORD = 160
MAX_RECORDS = 6000
TITLE_CHARS = 140
FIELD_CHARS = 4000

_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_DAY8 = re.compile(r"(\d{4})(\d{2})(\d{2})")
_OPENS, _CLOSES = re.compile(r"<{2,}"), re.compile(r">{2,}")   # a run that could start a prompt block's mark
_ID = re.compile(r"[A-Za-z0-9_.:\-]{1,80}")
_MODALITY = {"MR": "MRI", "CT": "CT scan", "CR": "X-ray", "DX": "X-ray", "XR": "X-ray", "RF": "X-ray",
             "US": "Ultrasound", "MG": "Mammogram", "NM": "Nuclear medicine scan", "PT": "PET scan",
             "XA": "Angiogram", "ECG": "ECG"}
_FLAG = {"H": "flagged high", "L": "flagged low", "HH": "flagged critically high",
         "LL": "flagged critically low", "A": "flagged abnormal"}
_ITEM_KIND = {"problem": "Problem", "allergy": "Allergy", "medication": "Medication on your records list",
              "immunization": "Immunization", "procedure": "Procedure"}
# Keys under which a stored document may carry its extracted text. The Records
# card exports it as `text_parts`: [{"part": "1 of 3", "text": ...}]; the other
# names are read too, so a changed export still brings its text.
_TEXT_KEYS = ("text", "extracted_text", "ocr_text", "full_text", "content", "body", "transcript",
              "summary", "excerpt")
_PART_KEYS = ("text_parts", "parts", "chunks", "passages", "blocks")   # pieces of one running text
_PAGE_KEYS = ("pages", "sections")                                     # pieces worth a "[page n]" mark


@dataclass
class Record:
    ref: str                 # "<card>:<type>:<id>", stable for a stored item
    card: str
    kind: str                # what it is, in words ("Visit", "Lab results")
    title: str
    date: str                # YYYY-MM-DD, or "" when the item carries none
    text: str
    ai: bool = False         # the text was written by an AI, not entered or uploaded
    open_type: str = ""
    open_id: str = ""
    # Internal evidence only. These fields never enter the prompt or public source.
    lab_rows: tuple[tuple[str, str, str, str], ...] = ()

    @property
    def href(self) -> str:
        """The card that opens it. The fragment names the record for a card
        that can jump to it; a card that cannot simply opens."""
        if self.open_type and self.open_id:
            return f"/app/{self.card}#open={self.open_type}:{self.open_id}"
        return f"/app/{self.card}"

    def head(self) -> str:
        when = self.date or "no date recorded"
        mark = " (AI-written)" if self.ai else ""
        return f"{self.kind}{mark} | {when} | {self.title}"


@dataclass
class Excerpt:
    record: Record
    part: int                # 1-based
    parts: int
    text: str
    key: str = ""            # "S1"…, given when it is retrieved for a question

    def searchable(self) -> str:
        r = self.record
        return f"{r.kind} {r.title} {r.date} {self.text}"

    def as_source(self) -> dict:
        r = self.record
        return {"key": self.key, "ref": r.ref, "card": r.card,
                "card_title": CARD_TITLES.get(r.card, r.card), "kind": r.kind, "title": r.title,
                "date": r.date, "href": r.href, "ai": r.ai, "part": self.part, "parts": self.parts,
                "excerpt": self.text}


@dataclass
class Corpus:
    records: list[Record] = field(default_factory=list)
    excerpts: list[Excerpt] = field(default_factory=list)
    state: dict = field(default_factory=dict)   # card -> {"state", "records"}
    # Private read-set metadata, never exported or offered to a model.
    atlas_rev: str | None = field(default=None, repr=False)

    def searched(self) -> list[dict]:
        """Which cards were searched and which were not available, for the page."""
        return [{"card": card, "title": title, **self.state.get(card, {"state": NOT_INSTALLED, "records": 0})}
                for card, title in CARDS]

    def by_ref(self) -> dict[str, list[Excerpt]]:
        out: dict[str, list[Excerpt]] = {}
        for e in self.excerpts:
            out.setdefault(e.record.ref, []).append(e)
        return out


# ------------------------------------------------------------------ helpers
def clean(value, cap: int = FIELD_CHARS) -> str:
    """Printable, single-spaced, bounded; never able to close a prompt block."""
    text = "".join(ch if ch.isprintable() or ch in "\n\t" else " " for ch in str(value if value is not None else ""))
    # every run of two or more is one: "<<<<<" in one pass of "<<<" -> "<" left "<<<"
    text = _CLOSES.sub(">", _OPENS.sub("<", text))
    lines = [" ".join(line.split()) for line in text.split("\n")]
    text = "\n".join(line for line in lines if line)
    return text[:cap] + ("…" if len(text) > cap else "")


def one_line(value, cap: int = TITLE_CHARS) -> str:
    return clean(value, cap).replace("\n", " ")


def day(value) -> str:
    """YYYY-MM-DD from an ISO date or datetime (or a DICOM YYYYMMDD), else ''."""
    s = str(value or "").strip()
    m = _DAY.match(s)
    if m:
        return m.group(0)
    m = _DAY8.fullmatch(s[:8]) if len(s) >= 8 and s[:8].isdigit() else None
    if m and 1 <= int(m.group(2)) <= 12 and 1 <= int(m.group(3)) <= 31:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    return ""


def _id(value) -> str:
    s = str(value or "")
    return s if _ID.fullmatch(s) else ""


def _line(label: str, value, cap: int = FIELD_CHARS) -> str:
    text = clean(value, cap)
    return f"{label}: {text}" if text else ""


def _join(*lines: str) -> str:
    return "\n".join(line for line in lines if line)


def _texts(node, depth: int = 0) -> list[str]:
    """Free text a stored document carries: its text fields and its pages."""
    out: list[str] = []
    if depth > 4:
        return out
    if isinstance(node, dict):
        for key in _TEXT_KEYS:
            value = node.get(key)
            if isinstance(value, str) and value.strip():
                out.append(value)
            elif isinstance(value, (dict, list)):
                out.extend(_texts(value, depth + 1))
        for key in _PART_KEYS:
            value = node.get(key)
            for part in value if isinstance(value, list) else []:
                if isinstance(part, str) and part.strip():
                    out.append(part)
                elif isinstance(part, dict):
                    out.extend(_texts(part, depth + 1))
        for key in _PAGE_KEYS:
            value = node.get(key)
            if isinstance(value, list):
                for n, page in enumerate(value, 1):
                    if isinstance(page, str) and page.strip():
                        out.append(f"[page {n}] {page}")
                    elif isinstance(page, dict):
                        inner = _texts(page, depth + 1)
                        label = page.get("page") or page.get("n") or n
                        out.extend(f"[page {label}] {t}" for t in inner)
    elif isinstance(node, list):
        for item in node:
            if isinstance(item, str) and item.strip():
                out.append(item)
            else:
                out.extend(_texts(item, depth + 1))
    seen, unique = set(), []
    for t in out:
        if t not in seen:
            seen.add(t)
            unique.append(t)
    return unique


def split_excerpts(text: str, cap: int = EXCERPT_CHARS) -> list[str]:
    """Cut a record's text into pieces of at most `cap` characters, on line
    ends first, then sentence ends, then spaces. Nothing is dropped."""
    text = text.strip()
    if len(text) <= cap:
        return [text] if text else []
    units: list[str] = []
    for line in text.split("\n"):
        if len(line) <= cap:
            units.append(line)
            continue
        for sentence in re.split(r"(?<=[.!?;])\s+", line):
            while len(sentence) > cap:
                cut = sentence.rfind(" ", 0, cap)
                cut = cut if cut > cap // 2 else cap
                units.append(sentence[:cut])
                sentence = sentence[cut:].lstrip()
            if sentence:
                units.append(sentence)
    out, cur = [], ""
    for unit in units:
        if cur and len(cur) + 1 + len(unit) > cap:
            out.append(cur)
            cur = unit
        else:
            cur = f"{cur}\n{unit}" if cur else unit
    if cur:
        out.append(cur)
    return out


# ------------------------------------------------------------------ loading
def load(source, card: str) -> tuple[dict, str]:
    """({export path: parsed JSON}, why not): one card's export, through the
    Swarm content source's lanes and export context. `why` is NOT_INSTALLED
    (no such card on this server) or UNAVAILABLE (no export hook, or it failed;
    the failure is logged the way the Swarm logs it, never with its text)."""
    lane = getattr(source, "lanes", {}).get(card) if source is not None else None
    if lane is None:
        return {}, NOT_INSTALLED
    export = getattr(lane, "export", None)
    if export is None:
        return {}, UNAVAILABLE
    try:
        files = export(source.ctx_factory(card)) or {}
    except Exception as exc:  # noqa: BLE001 — one card that cannot be read never fails a question
        swarm_sources.log_content_failure(f"ask:{card}", exc)
        return {}, UNAVAILABLE
    docs: dict = {}
    for path, data in files.items():
        if not str(path).endswith(".json"):
            continue
        try:
            docs[str(path)] = json.loads(data.decode("utf-8") if isinstance(data, (bytes, bytearray)) else data)
        except (ValueError, UnicodeDecodeError, AttributeError):
            continue
    return docs, ""


def _doc(docs: dict, name: str):
    for path, node in docs.items():
        if path == name or path.endswith("/" + name):
            return node
    return None


def _dicts(node) -> list[dict]:
    return [x for x in node if isinstance(x, dict)] if isinstance(node, list) else []


# ----------------------------------------------------------------- adapters
def _visits(docs: dict) -> list[Record]:
    out = []
    for v in _dicts(_doc(docs, "visits.json")):
        vid = _id(v.get("id"))
        if not vid:
            continue
        when = day(v.get("visit_date"))
        place, who = one_line(v.get("facility")), one_line(v.get("provider"))
        follow = []
        for f in _dicts(v.get("followups")):
            text = clean(f.get("text"), 600)
            if text:
                due = day(f.get("due"))
                follow.append("Follow-up" + (f" due {due}" if due else "") + f": {text}"
                              + (" (marked done)" if f.get("done") else " (not marked done)"))
        title = "Visit" + (f" at {place}" if place else "") + (f" with {who}" if who else "")
        out.append(Record(
            ref=f"visit:visit:{vid}", card="visit", kind="Visit", title=title, date=when,
            text=_join(_line("Reason for the visit", v.get("reason")), _line("Summary", v.get("summary")),
                       _line("Place", place), _line("Clinician", who), *follow),
            open_type="visit", open_id=vid))
    return out


def _records(docs: dict) -> list[Record]:
    out = []
    for it in _dicts(_doc(docs, "items.json")):
        iid = _id(it.get("id"))
        name = one_line(it.get("display"))
        if not iid or not name:
            continue
        kind = _ITEM_KIND.get(str(it.get("kind") or ""), "Record item")
        when = day(it.get("effective_dt"))
        value = it.get("value")
        value = json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else value
        out.append(Record(
            ref=f"records:item:{iid}", card="records", kind=kind, title=name, date=when,
            text=_join(f"{kind}: {name}", _line("Status", it.get("status")),
                       _line("Date", when), _line("Detail", value, 600)),
            open_type="item", open_id=iid))
    for d in _dicts(_doc(docs, "documents.json")):
        did = _id(d.get("id"))
        if not did:
            continue
        name = one_line(d.get("label") or d.get("title") or d.get("filename") or "Stored document")
        # A document's date is the one written on it. The day it was added to
        # BALM is said as that, never passed off as the document's date.
        when = day(d.get("document_date") or d.get("doc_date"))
        added = day(d.get("received_at") or d.get("created"))
        body = "\n".join(clean(t, RECORD_CHARS) for t in _texts(d))
        why = one_line(d.get("not_read_because"), 200)
        note = "" if body else ("The text of this document has not been read into BALM"
                                + (f" ({why})." if why else "."))
        out.append(Record(
            ref=f"records:document:{did}", card="records", kind="Document", title=name, date=when,
            text=_join(_line("Document", name), _line("Kind of document", d.get("kind_of_document"), 120),
                       _line("File", d.get("filename"), 200), _line("Date on the document", when),
                       f"Added to BALM: {added}" if added else "", body, note),
            open_type="document", open_id=did))
    return out


def _fact_line(f: dict) -> str:
    name = one_line(f.get("name_raw") or f.get("name"), 120)   # the report's own name for the test
    value = one_line(f.get("value_raw"), 80)
    if not name or not value:
        return ""
    unit = one_line(f.get("unit_raw") or f.get("unit_ucum"), 30)
    rng = one_line(f.get("range_raw") or f.get("range_text"), 60)
    parts = [f"{name}: {value}" + (f" {unit}" if unit else "")]
    if rng:
        parts.append(f"reference range {rng}")
    if f.get("flag") in _FLAG:
        parts.append(_FLAG[f["flag"]])
    if f.get("needs_confirm"):
        parts.append("reading not yet confirmed")
    note = one_line(f.get("note"), 200)
    if note:
        parts.append(f"note: {note}")
    return "; ".join(parts)


def _labs(docs: dict) -> list[Record]:
    doc = _doc(docs, "labs.json")
    if not isinstance(doc, dict):
        return []
    facts: dict[str, list[dict]] = {}
    for f in _dicts(doc.get("facts")):
        facts.setdefault(str(f.get("report_id") or ""), []).append(f)
    out = []
    for r in _dicts(doc.get("reports")):
        rid = _id(r.get("id"))
        rows = facts.pop(str(r.get("id") or ""), [])
        if not rid:
            continue
        panel = one_line(r.get("panel") or next((f.get("panel") for f in rows if f.get("panel")), ""), 80)
        # Each value is dated by its own draw. A cumulative report (one column
        # per date, ERRATA E36) holds several days: each day is its own record,
        # so no value reaches the model or the page under another day's date.
        # A value with no date of its own belongs to the report's day.
        report_day = day(r.get("collected_at"))
        by_day: dict[str, list[dict]] = {}
        for f in rows:
            by_day.setdefault(day(f.get("collected")) or report_day, []).append(f)
        for when in sorted(by_day):
            lines = [line for line in (_fact_line(f) for f in by_day[when]) if line]
            if not lines:
                continue
            ref = f"labs:report:{rid}" if len(by_day) == 1 else f"labs:report:{rid}:{when or 'undated'}"
            out.append(Record(
                ref=ref, card="labs", kind="Lab results", title=panel or "Lab report", date=when,
                text=_join(_line("Collected", when), *lines), open_type="report", open_id=rid,
                lab_rows=tuple((one_line(f.get("name_raw") or f.get("name"), 120),
                                one_line(f.get("value_raw"), 80),
                                one_line(f.get("unit_raw") or f.get("unit_ucum"), 30), _fact_line(f))
                               for f in by_day[when] if _fact_line(f))))
    return out


def _meds(docs: dict) -> list[Record]:
    out = []
    for m in _dicts(_doc(docs, "medications.json")):
        mid = _id(m.get("id"))
        name = one_line(m.get("name"), 120)
        if not mid or not name:
            continue
        start, end = day(m.get("start_day")), day(m.get("end_day"))
        # `current` is the Medications card's own reading on the person's day
        # (a course whose planned last day has passed is history there); an
        # export without it says only whether Stop was pressed
        current = bool(m.get("active")) and m.get("current") is not False
        status = "current" if current else ("course finished" if m.get("active") else "stopped")
        # the periods before a restart, each with its own days (ERRATA E41)
        earlier = []
        for e in _dicts(m.get("earlier_periods")):
            was_from, was_to = day(e.get("start_day")), day(e.get("end_day"))
            earlier.append("Taken earlier: " + (f"from {was_from}" if was_from else "start date not recorded")
                           + (f" to {was_to}" if was_to else ""))
        out.append(Record(
            ref=f"meds:med:{mid}", card="meds", kind="Medicine", title=name, date=start,
            text=_join(f"Medicine: {name}", _line("Dose", m.get("dose"), 120), _line("Route", m.get("route"), 60),
                       _line("Schedule", m.get("schedule"), 200),
                       f"Started: {start}" if start else "Start date: not recorded",
                       f"Stopped: {end}" if end else "", f"Status: {status}", *earlier,
                       _line("Notes", m.get("notes"))),
            open_type="med", open_id=mid))
    return out


def _imaging(docs: dict) -> list[Record]:
    out = []
    for path, study in docs.items():
        if not path.endswith("/study.json") or not isinstance(study, dict):
            continue
        sid = _id(study.get("id"))
        if not sid:
            continue
        when = day(study.get("study_date"))
        desc = one_line(swarm_sources.expand_imaging_shorthand(study.get("desc") or ""), 160)
        kinds = [_MODALITY.get(str(m).upper(), str(m)) for m in study.get("modalities") or [] if m]
        kinds = list(dict.fromkeys(kinds))
        title = desc or (", ".join(kinds) + " study" if kinds else "Imaging study")
        lines = [_line("Imaging study", desc), _line("Kind of scan", ", ".join(kinds), 120),
                 _line("Body part", str(study.get("body_part") or "").replace("_", " ").lower(), 80),
                 _line("Study date", when)]
        for n in _dicts(study.get("notes")):
            text = clean(n.get("text"))
            if text:
                noted = day(n.get("created"))
                lines.append("Your note on this study" + (f" ({noted})" if noted else "") + f": {text}")
        for c in _dicts(study.get("concordances")):
            result = c.get("result") if isinstance(c.get("result"), dict) else {}
            checked = f" on {day(c.get('created'))}" if day(c.get("created")) else ""
            # Imaging's export carries the whole pasted report on the check's own
            # row; a check stored before that has only the opening, in its result.
            whole = c.get("report_text") if isinstance(c.get("report_text"), str) else ""
            whole = clean(whole or result.get("report_text"), RECORD_CHARS)
            excerpt = clean(result.get("report_excerpt"), 1200)
            if whole:
                lines.append(f"Radiologist's report, as you pasted it for a report check{checked}: {whole}")
            elif excerpt:
                lines.append("Radiologist's report, the part kept when you pasted it for a report check"
                             + f"{checked}: {excerpt}")
        out.append(Record(ref=f"imaging:study:{sid}", card="imaging", kind="Imaging study", title=title,
                          date=when, text=_join(*lines), open_type="study", open_id=sid))
        for d in _dicts(study.get("ai_drafts")):
            did = _id(d.get("id"))
            if not did or d.get("reviewed") is not True or not swarm_sources._is_ai_draft(d):  # noqa: SLF001
                continue  # an AI image read the person has not reviewed is never used
            out.append(Record(
                ref=f"imaging:draft:{did}", card="imaging",
                kind="AI image read you marked as reviewed (not a radiologist's report)",
                title=title, date=when, text=clean(swarm_sources.render_ai_draft(d), RECORD_CHARS),
                ai=True, open_type="study", open_id=sid))
    return out


def _cases(docs: dict) -> list[Record]:
    doc = _doc(docs, "cases.json")
    if not isinstance(doc, dict):
        return []
    out = []
    steps = doc.get("steps") if isinstance(doc.get("steps"), dict) else {}
    notes = doc.get("notes") if isinstance(doc.get("notes"), dict) else {}
    for c in _dicts(doc.get("cases")):
        cid = _id(c.get("id"))
        if not cid:
            continue
        title = one_line(c.get("title") or "Case")
        lines = [_line("Case", title), _line("Condition", c.get("condition"), 300), _line("Status", c.get("status"), 40)]
        for s in _dicts(steps.get(c.get("id"))):
            note = clean(s.get("note"), 1500)
            if note:
                lines.append(f"Your note on step {s.get('n')}: {note}")
        out.append(Record(ref=f"case:case:{cid}", card="case", kind="Case", title=title,
                          date=day(c.get("created")), text=_join(*lines), open_type="case", open_id=cid))
        for n in _dicts(notes.get(c.get("id"))):
            nid = _id(n.get("id"))
            body = clean(n.get("body"))
            if nid and body:
                out.append(Record(ref=f"case:note:{nid}", card="case", kind="Case note", title=title,
                                  date=day(n.get("created")), text=body, open_type="case", open_id=cid))
    return out


def _swarm(docs: dict) -> list[Record]:
    doc = _doc(docs, "swarm.json")
    out = []
    for r in _dicts(doc.get("runs")) if isinstance(doc, dict) else []:
        rid = _id(r.get("id"))
        syn = r.get("synthesis") if isinstance(r.get("synthesis"), dict) else {}
        text = clean(syn.get("text"), 6000)
        if not rid or not text:
            continue
        lines = [_line("Question asked of the review team", r.get("question"), 600), _line("The team's summary", text, 6000)]
        # the stored synthesis keeps the referee's open questions under "questions"
        # (swarm run.py); "open_questions" is the model's reply key and never stored
        for label, key in (("Point", "points"), ("Open question", "questions"),
                           ("What would change this answer", "gaps")):
            for item in syn.get(key) if isinstance(syn.get(key), list) else []:
                item = item.get("text") if isinstance(item, dict) else item
                if isinstance(item, str) and item.strip():
                    lines.append(_line(label, item, 600))
        out.append(Record(ref=f"swarm:run:{rid}", card="swarm", kind="Swarm review you released",
                          title=one_line(r.get("question") or "Swarm review"),
                          date=day(r.get("released_at") or r.get("created")), text=_join(*lines),
                          ai=True, open_type="run", open_id=rid))
    return out


_GENERIC_DATES = ("date", "visit_date", "study_date", "effective_dt", "collected_at", "collected",
                  "start_day", "received_at", "released_at", "occurred_at", "created", "created_day")
_GENERIC_TITLES = ("title", "display", "name", "label", "question", "filename", "desc", "panel")


def _generic(card: str, docs: dict) -> list[Record]:
    """A card whose files this module does not know: every exported item that
    carries an id, rendered by the Swarm's own renderer (scalar fields only,
    ids and hashes left out). AI drafts are left out entirely."""
    items: list = []
    for path, node in docs.items():
        swarm_sources._walk(node, path, items)  # noqa: SLF001 — the Swarm's walker of lane exports
    out, seen = [], set()
    for _path, it in items:
        if swarm_sources._is_ai_draft(it):  # noqa: SLF001
            continue
        iid = next((_id(it.get(k)) for k in ("id", "fact_id", "report_id", "item_id") if _id(it.get(k))), "")
        text = clean(swarm_sources.render_item(it, card), RECORD_CHARS)
        if not iid or not text or (iid, text) in seen:
            continue
        seen.add((iid, text))
        when = next((day(it.get(k)) for k in _GENERIC_DATES if day(it.get(k))), "")
        title = next((one_line(it.get(k)) for k in _GENERIC_TITLES if one_line(it.get(k))), "") or "Record"
        out.append(Record(ref=f"{card}:item:{iid}", card=card, kind=CARD_TITLES.get(card, card).rstrip("s"),
                          title=title, date=when, text=text, open_type="item", open_id=iid))
    return out


ADAPTERS = {"visit": _visits, "records": _records, "labs": _labs, "meds": _meds, "imaging": _imaging,
            "case": _cases, "swarm": _swarm}
# A card that may only ever be read by its own adapter: its other content is
# AI-written or held back, and the generic walker would let it through.
NO_FALLBACK = ("swarm", "imaging")


def records_of(card: str, docs: dict) -> list[Record]:
    try:
        found = ADAPTERS[card](docs)
    except Exception as exc:  # noqa: BLE001 — a changed shape falls through to the generic reader
        swarm_sources.log_content_failure(f"ask:{card}:adapter", exc)
        found = []
    if not found and docs and card not in NO_FALLBACK:
        try:
            found = _generic(card, docs)
        except Exception as exc:  # noqa: BLE001
            swarm_sources.log_content_failure(f"ask:{card}:generic", exc)
            found = []
    return found


def build(source, cards=None) -> Corpus:
    """Everything Ask may search for one person. `source` is the Swarm's
    content source over the installed lanes, with an export context for the
    person (routes.record_source). A card that is not installed or cannot be
    read is reported in `state` and adds nothing."""
    corpus = Corpus()
    for card, _title in CARDS:
        if cards is not None and card not in cards:
            continue
        docs, why = load(source, card)
        if why:
            corpus.state[card] = {"state": why, "records": 0}
            continue
        found = records_of(card, docs)[:max(0, MAX_RECORDS - len(corpus.records))]
        corpus.state[card] = {"state": SEARCHED if found else EMPTY, "records": len(found)}
        for record in found:
            record.text = record.text[:RECORD_CHARS]
            parts = split_excerpts(record.text)[:MAX_EXCERPTS_PER_RECORD] or [""]
            corpus.records.append(record)
            corpus.excerpts.extend(Excerpt(record, n, len(parts), part) for n, part in enumerate(parts, 1))
    return corpus


def consent_off_state() -> list[dict]:
    """What the page shows for every card while reading across cards is not allowed."""
    return [{"card": card, "title": title, "state": CONSENT_OFF, "records": 0} for card, title in CARDS]
