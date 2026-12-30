"""SwarmSource — the small adapter interface the context builder pulls record
summaries through (CONTRACT §8 swarm: other lanes' DATA only via core APIs).

A source fetches DECRYPTED summaries for the record refs a run selected.
The shipped adapter is TimelineSource: record refs ARE this user's timeline
events (imaging studies, lab panels, variants, notes...) via balm.core.timeline.
Lanes whose rows hold richer summaries (imaging study, lab panel, variant)
can be added as further adapters without touching the runner — request an
export-style accessor in the receipt if a lane's shape is unknown.
"""
from __future__ import annotations

import json
import logging
import os
import re
import zoneinfo

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol


@dataclass
class RecordSummary:
    id: str          # timeline event id (the record ref the user picked)
    card: str        # lane card ("imaging", "labs", "genomics", ...)
    kind: str        # event kind
    title: str       # decrypted title
    occurred_at: str
    ref_type: str
    ref_id: str

    def as_dict(self) -> dict:
        return {
            "id": self.id, "card": self.card, "kind": self.kind,
            "title": self.title, "occurred_at": self.occurred_at,
            "ref_type": self.ref_type, "ref_id": self.ref_id,
        }

    def context_line(self) -> str:
        """One line for the agent prompt."""
        return (f"- record {self.id} [{self.card}/{self.kind}] "
                f"({self.occurred_at[:10]}): {self.title}")


_ONE_COUNT = re.compile(r"(^|[—–:,(]\s?)1 (frames|pictures|images|results|values|records|documents|findings|files|pages|"
                        r"items|notes|agreements|disagreements|studies|entries)\b")
_ONE_WORDS = {"studies": "study", "entries": "entry"}


def one_count(title) -> str:
    """A count of one in a title another card built with the plural ("MR study
    uploaded — 1 series, 1 frames"): "1 frame". Only a count that opens the
    title or follows a dash, a colon, a comma or a bracket: words the person
    typed ("Week 1 results") stay as they are."""
    return _ONE_COUNT.sub(lambda m: f"{m.group(1)}1 {_ONE_WORDS.get(m.group(2), m.group(2)[:-1])}", str(title or ""))


def person_day(occurred_at, tz: str | None) -> str:
    """A stored moment as the calendar day where the person is ("2026-11-25T01:05:00Z" in New York is
    "2026-11-24"), so that a review dates a record as the record picker does (bug hunt 2026-11-24: a note
    made at 20:05 was named by the next day). A bare day, a value that is not a moment, an unknown zone
    and no zone leave it as it is; a moment without an offset is UTC, as BALM stores them."""
    text = str(occurred_at or "")
    if not tz or len(text) <= 10:
        return text
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
        zone = zoneinfo.ZoneInfo(str(tz))
    except (ValueError, zoneinfo.ZoneInfoNotFoundError, OSError):
        return text
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(zone).date().isoformat()


class SwarmSource(Protocol):
    name: str

    def fetch(self, user_id: str, ids: list[str]) -> list[RecordSummary]:
        """Return summaries for the requested ids that exist FOR THIS USER.
        Unknown ids are simply absent from the result (never another user's)."""
        ...


class TimelineSource:
    """Record refs = this user's timeline events, read via timeline.list()
    (core API only). Titles arrive decrypted from core."""
    name = "timeline"

    def __init__(self, timeline_module=None):
        if timeline_module is None:
            from balm.core import timeline as timeline_module  # noqa: PLC0415
        self._timeline = timeline_module

    def fetch(self, user_id: str, ids: list[str]) -> list[RecordSummary]:
        wanted = [str(i) for i in ids]
        # resolved by id among every entry (ERRATA E41): the newest 500 by
        # date refused an old record the case's own offer had started with
        events = self._timeline.list(user_id, limit=-1)
        by_id = {str(e["id"]): e for e in events}
        out: list[RecordSummary] = []
        for rid in wanted:
            ev = by_id.get(rid)
            if ev is None:
                continue
            out.append(RecordSummary(
                id=str(ev["id"]), card=ev["card"], kind=ev["kind"],
                title=ev["title"], occurred_at=ev["occurred_at"],
                ref_type=ev["ref_type"], ref_id=ev["ref_id"],
            ))
        return out


def build_context(question: str, records: list[RecordSummary]) -> str:
    """The plain-text context block every agent sees (synthetic data only)."""
    lines = [f"Case question: {question}", "",
             f"Selected records ({len(records)}), all belonging to the person "
             f"asking:"]
    for r in records:
        lines.append(r.context_line())
    lines.append("")
    lines.append("Cite only the record ids listed above (as \"record:<id>\") "
                 "and, for the literature agent, PMIDs from your search "
                 "(as \"pmid:<n>\").")
    return "\n".join(lines)


# ----------------------------------------------------------- content (Phase B)
# Seats used to read one line per record (the title). Phase B (ERRATA E14)
# feeds them the record's decrypted content through each lane's ERRATA E1
# export hook — the core Lane API for lane data — keeping only what the run's
# records point at and rendering bounded plain-text blocks.
#
# ERRATA E17: the first caps (160 per field, 420 per item) cut every free-text
# field to its opening words, so seats answered from record titles. A field now
# carries up to 4,000 characters and the item, block and section caps scale with it.

MAX_FIELD_CHARS = 4000        # one field of one item
MAX_ITEM_CHARS = 10000        # one rendered item (a long free-text field plus its short ones)
MAX_ITEMS_PER_RECORD = 12     # export items rendered under one record
MAX_BLOCK_CHARS = 40000       # one record's block
MAX_CONTENT_CHARS = 200000    # the content section of one seat's prompt
MAX_DRAFT_FINDINGS = 24       # findings rendered from one imaging AI draft
MAX_UNCONFIRMED_FINDINGS = 8  # of them, findings that both reads of the draft did NOT report


@dataclass(frozen=True)
class ContentLimits:
    """How much of a record one content block carries. The defaults are the
    caps above; every caller that does not ask for more gets exactly them."""
    field: int = MAX_FIELD_CHARS
    item: int = MAX_ITEM_CHARS
    items: int = MAX_ITEMS_PER_RECORD
    block: int = MAX_BLOCK_CHARS
    say_cut: bool = False  # a record longer than `block` ends on whole items and a line that says so
    # a study's AI reads are kept apart: the one the person reviewed under its own heading, the
    # others in one line after it (REVIEWED_READ_MARK)
    reads_apart: bool = False


# ERRATA E26: what the swarm's own seats read. A field cut at 4,000 characters
# loses the second half of a long visit note or report, and a lab report with
# more than twelve results lost the rest, so a seat is given documents whole:
# every item of a record, each field up to 120,000 characters. A seat whose
# records are long reads them in pieces (content_pieces), never cut. The text
# the Records card reads out of a stored document reaches a seat this way too
# (its export carries the text in parts under the document, E22). One record
# past 240,000 characters (some sixty pages of a document) is read up to there,
# ends on a whole item and says how much of it was not read (CUT_WORDS): the
# seats, the referee and the page are all told, so "not read" is never taken
# for "not there".
WHOLE = ContentLimits(field=120_000, item=160_000, items=400, block=240_000, say_cut=True, reads_apart=True)
CUT_WORDS = "PART OF THIS RECORD WAS NOT READ"
PIECE_CHARS = 24_000            # one reading piece of a seat's content (about 6,000 tokens)
PIECE_OVERLAP_CHARS = 400       # repeated at the start of the next part of a split passage
PROMPT_CONTENT_CHARS = 400_000  # the content section of a seat's prompt after the first read

_ID_KEYS = ("id", "fact_id", "report_id", "study_id", "med_id", "visit_id",
            "item_id", "document_id")
_SKIP_KEYS = {"id", "fact_id", "report_id", "study_id", "job_id", "sha256",
              "blob_id", "user_id", "owner_id", "document_id", "prescriber_id",
              "provider_contact_id", "created", "updated", "created_day",
              "updated_day", "study_uid", "series_uid", "instances", "mime",
              "size", "entered_by"}


# Why a selected record has no content block. The run payload carries the code
# per record (`content.title_only`); the page and the referee turn it into words.
LANE_ERROR = "lane_error"  # the lane's export failed (the exception is logged, never stored)
NO_EXPORT = "no_export"    # no lane for the record's card on this server, or it has no export hook
NO_MATCH = "no_match"      # the export ran and holds nothing for this record (e.g. it was deleted)
EMPTY = "empty"            # the export holds the record, with nothing in it a seat can read
NOT_REVIEWED = "not_reviewed"  # all it holds is an AI image read the person has not reviewed
AI_OUTPUT = "ai_output"        # an earlier AI review (a Swarm run, a Literature-team answer): not a record
NOT_A_RECORD = "not_a_record"  # an account event: there is nothing in it for a reviewer to read
# A stored document whose text has not reached a reviewer (the Records card reads on request):
NOT_READ = "not_read"              # it has not been read yet
BEING_READ = "being_read"          # it is being read now
NO_TEXT = "no_text"                # it was read and no text was found in it
COULD_NOT_READ = "could_not_read"  # it is a kind of file that cannot be read, or reading it failed
NO_REPORT = "no_report"            # an imaging study with no report, note or reviewed AI read
NO_CONTENT_REASONS = (LANE_ERROR, NO_EXPORT, NO_MATCH, EMPTY, NOT_REVIEWED, AI_OUTPUT, NOT_A_RECORD,
                      NOT_READ, BEING_READ, NO_TEXT, COULD_NOT_READ, NO_REPORT)
# The reasons a person can do something about: the picker lists these entries with what to do.
ACTIONABLE_REASONS = (NOT_READ, BEING_READ, NO_TEXT, COULD_NOT_READ, NOT_REVIEWED, NO_REPORT)

# Timeline entries that are not records, by card. The Swarm's own source reads
# none of them, and its record picker offers none of them, by this one table
# (the first real use on production offered "Account created" and earlier
# Swarm runs, and a review of one of them failed at once). An earlier AI
# review is left out on purpose: it is a draft about the records, and a run
# that read it would cite one model's unverified conclusion as a record.
SWARM_NOT_RECORDS: dict[str, str] = {
    "account": NOT_A_RECORD, "swarm": AI_OUTPUT, "litteam": AI_OUTPUT, "lit_team": AI_OUTPUT,
    "case": NOT_A_RECORD,  # a case's own entries (opened, review due, sheet released) are its bookkeeping
    # One kind of a card's entries ("card/kind"): an Insights "AI trend note" is what BALM's own model wrote
    # about a series of results, and a review read it as a record and cited it (bug hunt 2026-11-24). The
    # card's other entries, the flags its rules compute from the results, are read as before.
    "insights/ai_note": AI_OUTPUT,
}


def not_record_reason(not_records: dict[str, str], record) -> str | None:
    """Why a timeline entry is not read at all (its card, or its card and kind,
    in `not_records`); None for an entry that may be a record."""
    return not_records.get(record.card) or not_records.get(f"{record.card}/{record.kind}")

# ---- what counts as content (the first real review, 2026-11-10)
# A stored document that had never been read was offered and counted "with
# content": its export row carried the file name, label, dates and status, and
# the reviewers read 2,668 characters of filing details. Filing details alone
# are never content. A row that stands for a stored file (it carries a custody
# field) counts only through text; a document counts only through the text
# read out of it (its `text_parts`); an imaging study counts only through a
# report, a note or a reviewed AI read, never through its description; and in
# any row, dates, states, counts and sources do not count on their own.
_FILE_MARKERS = ("sha256", "blob_id", "mime", "size", "filename", "doc_kind")
_TEXT_KEYS = frozenset(("text", "report_text", "report", "summary", "notes", "note", "findings", "impression",
                        "transcript", "body", "answer", "answered", "ocr_text", "extracted_text", "full_text"))
_BOOKKEEPING_KEYS = frozenset((
    "status", "state", "kind", "type", "source", "label", "filename", "doc_kind", "ocr_status", "ocr_job_id",
    "read_state", "read_by", "not_read_because", "kind_of_document", "entered_by_name", "error", "reviewed",
    "degraded_voter", "part", "date", "created", "updated", "as_of", "version"))
_DATE_ENDS = ("_at", "_date", "_day", "_dt", "_time", "_on")


def has_substance(item: dict, card: str = "") -> bool:
    """Does this exported row hold something a reviewer can read, beyond the
    filing details of the record it belongs to?"""
    if _is_ai_draft(item):
        return item.get("reviewed") is True  # an AI image read counts once the person has reviewed it
    only_text = card == "imaging" or any(k in item for k in _FILE_MARKERS)
    for k, v in item.items():
        if k in _SKIP_KEYS or not _scalar(v) or isinstance(v, bool) or not str(v).strip():
            continue
        if k in _TEXT_KEYS:
            return True
        if only_text or k in _BOOKKEEPING_KEYS or k.endswith(_DATE_ENDS) or k.startswith("n_"):
            continue
        return True
    return False


def _document_state(row: dict) -> str:
    """Why a stored document has no text for a reviewer. `read_state` is read
    when the Records card gives it; the decision that there IS no text was
    made from `text_parts` before this is asked."""
    state = " ".join(str(row.get("read_state") or "").lower().replace("_", " ").split())
    if "being" in state or state in ("reading", "queued", "running", "pending"):
        return BEING_READ
    if "no text" in state:
        return NO_TEXT
    if "could not" in state or "fail" in state or "error" in state or row.get("not_read_because"):
        return COULD_NOT_READ
    if state == "read" or row.get("kind_of_document") or row.get("read_by"):
        return NO_TEXT
    return NOT_READ


# ---- an item that exists, though nothing in it was read (the second real review, 2026-11-10)
# The rule above kept two imaging studies out of a review altogether (no report, AI read not
# reviewed). The reviewers were never told the scans existed, and the answer said the scan had
# not been done and advised arranging it. That a study was done, of what and when, is a clinical
# fact in its own right; so is that a document is stored. Such a record gets a block of its own
# that states those facts and nothing else, marked so that it cannot be taken for content.
EXISTS_MARK = "EXISTS, NOT READ"
STUDY_UNREAD = ("No reviewed reading or report of this study is in BALM, so nothing can be said from it about "
                "what it shows.")
DOCUMENT_UNREAD = {
    NOT_READ: "It has not been read yet, so nothing can be said from it about what it says.",
    BEING_READ: "It was still being read when this review started, so nothing can be said from it about what it says.",
    NO_TEXT: "No text was found in it, so nothing can be said from it about what it says.",
    COULD_NOT_READ: "It could not be read, so nothing can be said from it about what it says.",
}
# what the person is told of such an entry, in the picker and near the top of the answer
EXISTS_WORDS = {NO_REPORT: "done, but no reading on file", NOT_REVIEWED: "done, but no reading on file",
                NOT_READ: "stored, but not read yet", BEING_READ: "stored, and still being read",
                NO_TEXT: "stored, but no text was found in it", COULD_NOT_READ: "stored, but it could not be read"}
_MODALITY_WORDS = {"MR": "MRI", "CT": "CT", "CR": "X-ray", "DX": "X-ray", "XR": "X-ray", "US": "ultrasound",
                   "MG": "mammogram", "NM": "nuclear medicine scan", "PT": "PET scan", "XA": "angiogram",
                   "RF": "fluoroscopy", "OT": "imaging study"}


def _study_facts(rows: list[dict]) -> str:
    """What BALM knows of an imaging study without any reading of it: the kind
    of scan, the body part, its date, how many series and pictures, and the
    series descriptions when the export carries them."""
    merged: dict = {}
    for row in rows:
        for k, v in row.items():
            if v not in (None, "", []) and k not in merged:
                merged[k] = v
    series = [x for x in merged.get("series") or [] if isinstance(x, dict)]
    codes = [c for c in str(merged.get("modalities") or merged.get("modality") or "").replace(" ", "").split(",") if c]
    codes = codes or sorted({str(x.get("modality")) for x in series if x.get("modality")})
    kinds = list(dict.fromkeys(_MODALITY_WORDS.get(c.upper(), c) for c in codes)) or ["imaging study"]
    parts = [" and ".join(_clean(k, 40) for k in kinds[:3])]
    if merged.get("body_part"):
        parts[0] += f" of the {_clean(merged['body_part'], 80)}"
    if merged.get("study_date"):
        parts.append(f"dated {_clean(str(merged['study_date'])[:10], 10)}")
    n_series = merged.get("series_count") if type(merged.get("series_count")) is int else len(series)
    pictures = merged.get("instance_count") if type(merged.get("instance_count")) is int else sum(
        x.get("instances") for x in series if type(x.get("instances")) is int)
    if n_series:
        parts.append(f"{n_series} series")
    if pictures:
        parts.append(f"{pictures} picture{'' if pictures == 1 else 's'}")
    desc = merged.get("desc") or merged.get("description") or merged.get("study_description")
    if desc:
        parts.append(f"described as “{expand_imaging_shorthand(_clean(desc, 200))}”")
    named = [expand_imaging_shorthand(_clean(x.get("desc") or x.get("description") or x.get("series_description"), 80))
             for x in series if x.get("desc") or x.get("description") or x.get("series_description")]
    if named:
        parts.append("series: " + "; ".join(dict.fromkeys(named[:24])))
    return ", ".join(parts)


def _existence_block(record: RecordSummary, matched: list[dict], why: str) -> str:
    """The block of a record that exists but has nothing a reviewer can read:
    its facts and one fixed sentence, marked EXISTS, NOT READ. "" for a record
    whose existence says nothing (a lab report with no values, an empty entry)."""
    own = [it for it in matched if str(it.get("id")) == record.ref_id]
    head = _block_head(record)
    if record.card == "imaging" and record.kind not in ("note", "ai_draft") and own and why in (NO_REPORT, NOT_REVIEWED):
        return (f"{head}\n  · {EXISTS_MARK} (facts about the study only; not evidence of any finding): an imaging "
                f"study that has been done: {_study_facts(own)}.\n  · {STUDY_UNREAD}")
    if record.card == "records" and why in DOCUMENT_UNREAD and any(k in it for it in own for k in _FILE_MARKERS):
        row = own[0]
        name = _clean(row.get("filename") or row.get("label") or record.title, 160)
        when = _clean(str(row.get("received_at") or record.occurred_at)[:10], 10)
        return (f"{head}\n  · {EXISTS_MARK} (filing facts only; not evidence of what it says): a stored document "
                f"named “{name}”, received {when}, is in the person's Records.\n  · {DOCUMENT_UNREAD[why]}")
    return ""


def _why_no_content(record: RecordSummary, matched: list[dict]) -> str:
    """The reason code for a record whose rows hold nothing a reviewer can read."""
    if record.card == "records":
        for it in matched:
            if str(it.get("id")) == record.ref_id and any(k in it for k in _FILE_MARKERS):
                return _document_state(it)
    if record.card == "imaging":
        return NOT_REVIEWED if any(_is_ai_draft(it) for it in matched) else (NO_REPORT if matched else EMPTY)
    return EMPTY

_log = logging.getLogger("balm.error")


def log_content_failure(where: str, exc: BaseException) -> None:
    """Server-side trace of a content read that failed: which lane, the exception
    class and the code location that raised it. Never the exception's own text or
    a traceback: they quote clinical input, file names and SQL parameters (the
    core logging rule, balm/core/web.py)."""
    tb = exc.__traceback__
    while tb is not None and tb.tb_next is not None:
        tb = tb.tb_next
    at = "unknown"
    if tb is not None:
        code = tb.tb_frame.f_code
        at = f"{os.path.basename(code.co_filename)}:{tb.tb_lineno}:{code.co_name}"
    _log.error("swarm_content_read_failed lane=%s error=%s at=%s",
               _clean(where, 40), _clean(type(exc).__name__, 80), _clean(at, 160))


class ContentSource(Protocol):
    name: str

    def blocks(self, records: list[RecordSummary]) -> dict[str, str]:
        """record id -> plain-text content block, for the records that have
        readable content. Records without content are simply absent."""
        ...

    # Optional: read(records) -> (blocks, missing) where `missing` maps the id of
    # each record without a block to one of NO_CONTENT_REASONS. A source without
    # it is asked for blocks() and its absent records count as NO_MATCH.


def _clean(value, cap: int = MAX_ITEM_CHARS) -> str:
    text = "".join(ch if ch.isprintable() or ch == " " else " " for ch in str(value))
    text = " ".join(text.split())
    return text[:cap] + ("…" if len(text) > cap else "")


def _scalar(v) -> bool:
    return isinstance(v, (str, int, float, bool))


def _walk(node, path: str, out: list) -> None:
    if isinstance(node, dict):
        if any(k in node for k in _ID_KEYS):
            out.append((path, node))
            if _is_ai_draft(node):
                return  # an AI draft is rendered whole by render_ai_draft, never piece by piece
        for v in node.values():
            if isinstance(v, (dict, list)):
                _walk(v, path, out)
    elif isinstance(node, list):
        for item in node:
            _walk(item, path, out)


# ------------------------------------------------- imaging shorthand (E17)
# Study descriptions arrive in radiology shorthand. Seats read "W WO CONTRAST" as
# "without contrast" and the referee then asked for a contrast study that had
# already been done, so the shorthand is spelled out where descriptions render.
_DESCRIPTION_KEYS = {"desc", "description", "study_description", "series_description",
                     "protocol", "protocol_name"}
_EDGE = r"(?<![A-Za-z0-9/\-])"
_W_AND_WO = re.compile(_EDGE + r"W/?\s*(?:(?:&|AND|\+|,|/)\s*)?W/?O(?![A-Za-z0-9])", re.I)
_WO = re.compile(_EDGE + r"W/?O(?![A-Za-z0-9])", re.I)
_W_SLASH_WORD = re.compile(_EDGE + r"W/(?=[A-Za-z])(?!L\b)", re.I)
_W = re.compile(_EDGE + r"W/?(?![A-Za-z0-9/.\-])", re.I)


def expand_imaging_shorthand(text: str) -> str:
    """"W WO" / "W/WO" -> "with and without"; "WO" / "W/O" -> "without";
    "W" / "W/" -> "with". Only whole tokens: "T2W", "DWI", "W/L" stay as written."""
    text = _W_AND_WO.sub("with and without", str(text))
    text = _WO.sub("without", text)
    text = _W_SLASH_WORD.sub("with ", text)
    return _W.sub("with", text)


def render_item(item: dict, card: str = "", limits: ContentLimits | None = None) -> str:
    limits = limits or ContentLimits()
    parts = []
    for k, v in item.items():
        if k in _SKIP_KEYS or not _scalar(v) or v == "":
            continue
        text = _clean(v, limits.field)
        if card == "imaging" and k in _DESCRIPTION_KEYS:
            text = expand_imaging_shorthand(text)
        parts.append(f"{_clean(k, 40)}: {text}")
    return _clean("; ".join(parts), limits.item)


def _is_ai_draft(item: dict) -> bool:
    """An imaging AI read: {..., "draft": {"findings": [...]}} (imaging lane export)."""
    draft = item.get("draft")
    return isinstance(draft, dict) and isinstance(draft.get("findings"), list)


# ERRATA E18: the imaging read looks at every series twice with the same model,
# once from the pictures alone and once with the person's record attached, and
# stores on each finding which read reported it (its "basis"). Seats get that in
# plain words: a finding the model reported only once it had been told the
# history weighs very differently from one it reported without being told.
_BASIS_WORDS = {
    "both": "reported with and without the history attached",
    "history_only": "reported ONLY when the history was attached, not from the pictures alone",
    "pictures_only": "reported ONLY from the pictures alone, not when the history was attached",
    "not_compared": "one read, from the pictures alone; there was no second read to compare with",
}
_BASIS_LEGEND = ("The model read each series twice: from the pictures alone, and again with the "
                 "person's history attached. The bracket after each finding says which read reported "
                 "it. A finding reported only with the history attached may be the history repeated "
                 "back, not something seen in the pictures.")
_BASIS_UNKNOWN = ("how each finding was arrived at was not recorded (an earlier kind of draft: one "
                  "read of a few pictures, without the history)")
# On a real 13-series study the two reads agreed on 4 of 41 findings, and the 37
# they did not agree on were mostly inventions. Agreement is the useful signal, so
# a seat gets the agreed findings first and only a few of the rest, with a count.
_BASIS_LEGEND_ONCE = ("The model read each series once, from the pictures alone. The second read, "
                      "with the person's history attached, did not happen, so no finding was "
                      "confirmed by it.")
_COMPARED = ("both", "history_only", "pictures_only")
_UNCONFIRMED_WHY = "less reliable: the model often reports things that are not there"


def finding_basis(finding: dict) -> str:
    """Which read reported an AI-draft finding, in plain words; "" when the
    draft did not record it (drafts stored before ERRATA E18)."""
    words = _BASIS_WORDS.get(finding.get("basis"))
    if words is None:
        return ""
    parts = [words]
    if finding.get("with_history"):
        parts.append("with the history attached the model wrote: " + _clean(finding["with_history"], 400))
    if finding.get("other_read_said"):
        parts.append("about the same place the other read wrote: " + _clean(finding["other_read_said"], 400))
    elsewhere = finding.get("also_without_history")
    if isinstance(elsewhere, list) and elsewhere:
        parts.append("the same area was reported from the pictures alone in: "
                     + ", ".join(_clean(name, 80) for name in elsewhere[:4]))
    return "; ".join(parts)


# An AI image read reaches the seats only once the person has marked it reviewed
# (imaging: POST /drafts/{id}/reviewed; the export carries `reviewed`). On real
# cases the swarm's answer followed whatever image read it was given, and an
# unreviewed read made the answer worse than no imaging at all. An unreviewed
# draft is therefore this one line: no findings, no counts.
UNREVIEWED_DRAFT_LINE = ("An AI image read of this study exists but has not been reviewed, "
                         "so it was not used.")


# ERRATA E19: the threaded read. One conversation looks at lesion-centred batches
# of slices, gives a verdict from the pictures alone, and that verdict is frozen
# before the model is told anything about the person. Only then is it shown the
# record and asked what fits, what conflicts and how soon. On a real study the
# model's history-informed verdict copied the history's location, a false one
# included, so seats get the two parts apart and in this order, each labelled.
_FROM_PICTURES = "FROM THE PICTURES ALONE (fixed before the model was told anything about the person)"
_AGAINST_RECORD = ("AGAINST THE PERSON'S RECORD (the model's answer once it was shown the record; "
                   "it does not change the verdict above)")
_CHECKED_IN_CODE = "RECORD AND PICTURES COMPARED BY THE SOFTWARE, NOT THE MODEL"
# Arithmetic the imaging lane did itself on a before-and-after pair of series
# (ERRATA E19, the measuring layer): numbers, not the model's judgement.
_MEASURED = "MEASURED BY BALM, NOT THE AI (arithmetic on the lined-up pictures before and after contrast)"
_ABSENT_CAUTION = ("Said to be absent or normal (less reliable: the model saw only part of each series, "
                   "and it often says a structure is absent that it was not shown)")
_VARIED = ("Varied between reads (not agreed; disagreement between reads means the pictures were hard for "
           "the model to read on that point)")
_ONE_READ = "Only one read gave a verdict, so nothing was confirmed by a second read. It gave"
_SINGLE_READ = "One read was made, so nothing was confirmed by a second read. It gave"


# The third real review: a study had seven AI reads and the person had reviewed one. Its block
# carried that read's content and, for the six others, the line above. Eleven claim quotes cited
# that line, none the label of the reviewed read, and the answer said the computer read was not
# reviewed and not used while resting on it. For the swarm's seats (ContentLimits.reads_apart) a
# study's reads are therefore kept apart: the read the person reviewed under a heading that says
# what it is, then, in one line that cannot be taken to be about it, how many others there are.
REVIEWED_READ_MARK = "AI READ OF THIS STUDY THAT THE PERSON HAS LOOKED AT AND ACCEPTED"
DEFAULT_READ_LABEL = "AI draft (marked as looked at by the person; not a radiologist's report)"


def other_reads_line(n: int) -> str:
    """The one line about a study's AI reads the person has not reviewed, when
    one they did review is shown above it."""
    if n == 1:
        return "1 other AI read of this study has not been reviewed and is not included."
    return f"{n} other AI reads of this study have not been reviewed and are not included."


def _read_day(item: dict, key: str) -> str:
    day = str(item.get(key) or "")[:10]
    return day if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) else ""


def reviewed_read_label(item: dict, reviewed: int = 1) -> str:
    """The heading of the AI read the person reviewed: what it is, when it was
    made, when it was accepted (when the export says), and what it is not."""
    made, accepted = _read_day(item, "created"), _read_day(item, "reviewed_at")
    what = ["an AI read of the pictures" + (f", made on {made}" if made else ""),
            "the person looked at it and accepted it" + (f" on {accepted}" if accepted else ""),
            "it is not a radiologist's report"]
    label = f"{REVIEWED_READ_MARK} ({'; '.join(what)})"
    if reviewed > 1:
        others = reviewed - 1
        label += (f". It is the latest of the {reviewed} AI reads of this study that the person has accepted; the "
                  f"{'other one is' if others == 1 else f'other {others} are'} not shown")
    return label + ". What it says follows"


def _reads_apart(matched: list[dict]) -> tuple[dict | None, int, int]:
    """(the latest AI read the person reviewed, how many they reviewed, how many
    they did not) among one record's items; (None, 0, n) when none is reviewed."""
    reads: dict = {}
    for it in matched:
        if _is_ai_draft(it):
            reads.setdefault(_own_id(it) or id(it), it)
    reviewed = [d for d in reads.values() if d.get("reviewed") is True]
    if not reviewed:
        return None, 0, len(reads)
    # the newest: by the day it was accepted when the export says, else by when it was made; the
    # export lists reads newest first, and of equals the first stands
    latest = max(reviewed, key=lambda d: (str(d.get("reviewed_at") or ""), str(d.get("created") or "")))
    return latest, len(reviewed), len(reads) - len(reviewed)


def _listed(values, cap: int = 600, limit: int = MAX_DRAFT_FINDINGS) -> list[str]:
    out = []
    for v in values if isinstance(values, list) else []:
        text = _clean(v.get("feature") if isinstance(v, dict) else v, cap) if isinstance(v, (dict, str)) else ""
        if text:
            out.append(text)
    more = len(out) - limit
    return out[:limit] + ([f"and {more} more not shown"] if more > 0 else [])


def _render_threaded_draft(draft: dict, label: str) -> str:
    """A reviewed threaded draft (ERRATA E19): the frozen pictures-only verdict
    first, the reconciliation with the record second, each labelled."""
    verdict = draft.get("pictures_only") if isinstance(draft.get("pictures_only"), dict) else {}
    coverage = draft.get("coverage") if isinstance(draft.get("coverage"), dict) else {}
    reads, reads_ok = verdict.get("reads"), verdict.get("reads_ok")
    several = isinstance(reads, int) and reads > 1
    looked = ""
    if several:
        looked = (f" The model read the pictures {reads} times, each read a conversation of its own"
                  + (f"; {reads_ok} of them gave a verdict" if isinstance(reads_ok, int) and reads_ok < reads else "")
                  + ".")
    if isinstance(coverage.get("series_read"), int) and isinstance(coverage.get("series_total"), int):
        looked += (f" {'Between them the reads' if several else 'The model'} looked at {coverage['series_read']} "
                   f"of the study's {coverage['series_total']} series{'' if several else ' in one conversation'}; "
                   "of a series of slices it sees one batch, not every slice.")
    parts = [f"{label}.{looked}"]
    if verdict.get("status") != "ok":
        why = _clean(verdict.get("reason") or "", 200)
        parts.append(f"{_FROM_PICTURES}: the model gave no verdict" + (f" ({why})" if why else "")
                     + ", so there is nothing from this read to use.")
        return _clean(" ".join(parts), MAX_ITEM_CHARS)
    # The agreed values, each with how many reads gave it (built in code by the
    # imaging lane). A draft from one read without them says only what it saw.
    fields = [f for f in verdict.get("fields") or [] if isinstance(f, dict) and f.get("line")]
    by_software = [_clean(f["line"], 400) for f in fields if f.get("source") == "measured"]
    fields = [f for f in fields if f.get("source") != "measured"]
    agreed = [_clean(f["line"], 300) for f in fields if f.get("agreed") is True]
    varied = [_clean(f["line"], 300) for f in fields if f.get("agreed") is not True]
    said = []
    if not fields:
        said.append(f"Abnormal: {_clean(verdict.get('abnormal') or 'not stated', 40)}")
    elif reads_ok == 1:
        said.append((_ONE_READ if several else _SINGLE_READ) + ": " + " | ".join(varied))
        if several:
            said.append(f"The words that follow are those of read {verdict.get('chosen_read')}, the one read "
                        "that gave a verdict")
    else:
        said.append("Agreed by at least two reads: " + (" | ".join(agreed) if agreed else "nothing"))
        if varied:
            said.append(f"{_VARIED}: " + " | ".join(varied))
        said.append(f"The words that follow are those of read {verdict.get('chosen_read')}, the read that "
                    "matched the others on the most points")
    if by_software:
        said.insert(0, "Measured by the software, not judged by the model: " + " | ".join(by_software))
    if verdict.get("where"):
        said.append("Where: " + _clean(verdict["where"], 400))
    sure = _listed(verdict.get("features_sure"))
    said.append("Sure it saw: " + (" | ".join(sure) if sure else "nothing listed"))
    if verdict.get("most_likely"):
        said.append("Most likely: " + _clean(verdict["most_likely"], 300))
    others = _listed(verdict.get("alternatives"), 300, 2)
    if others:
        said.append("Alternatives: " + "; ".join(others))
    unsure = _listed(verdict.get("could_not_determine"), 300, 12)
    if unsure:
        said.append("Could not determine: " + "; ".join(unsure))
    absent = _listed(verdict.get("said_absent"))
    if absent:
        said.append(f"{_ABSENT_CAUTION}: " + " | ".join(absent))
    orientation = draft.get("orientation") if isinstance(draft.get("orientation"), dict) else {}
    if orientation.get("note"):
        said.append(_clean(orientation["note"], 400))
    words = _listed(verdict.get("direction_words"), 20, 12)
    if words:
        said.append("The model still used these side or direction words, which the pictures cannot support: "
                    + ", ".join(words))
    parts.append(f"{_FROM_PICTURES}: " + ". ".join(x.rstrip(".") for x in said) + ".")
    measured = draft.get("measured") if isinstance(draft.get("measured"), dict) else {}
    lines = _listed(measured.get("lines"), 700, 16)
    if lines:
        parts.append(f"{_MEASURED}: " + " ".join(lines)
                     + (" Limits: " + " ".join(_listed(measured.get("caveats"), 400, 4))
                        if measured.get("caveats") else ""))
    rec = draft.get("reconciliation") if isinstance(draft.get("reconciliation"), dict) else {}
    if rec.get("status") == "ok":
        told = []
        fits, conflicts = _listed(rec.get("fits"), 400, 12), _listed(rec.get("conflicts"), 400, 12)
        told.append("Fits: " + (" | ".join(fits) if fits else "nothing listed"))
        told.append("Conflicts or not shown by the pictures: " + (" | ".join(conflicts) if conflicts else "nothing listed"))
        if rec.get("how_soon"):
            told.append("How soon the model suggests being seen: " + _clean(rec["how_soon"], 60)
                        + (f" ({_clean(rec['why_that_soon'], 400).rstrip('.')})" if rec.get("why_that_soon") else ""))
        parts.append(f"{_AGAINST_RECORD}: " + ". ".join(x.rstrip(".") for x in told) + ".")
    else:
        why = _clean(rec.get("reason") or "it was not run", 300)
        parts.append(f"{_AGAINST_RECORD}: none. " + why.replace("Your record", "The person's record")
                     .replace("your record", "the person's record").rstrip(".") + ".")
    check = rec.get("location_check") if isinstance(rec.get("location_check"), dict) else {}
    notices = [n.replace("Your record", "The person's record") for n in _listed(check.get("notices"), 500, 6)]
    if notices:
        parts.append(f"{_CHECKED_IN_CODE}: " + " ".join(notices))
    return _clean(" ".join(parts), MAX_ITEM_CHARS)


def render_ai_draft(item: dict, label: str | None = None) -> str:
    """An imaging AI draft for the seats. Unreviewed: UNREVIEWED_DRAFT_LINE and
    nothing else. Reviewed by the person: what it holds, labelled for what it is
    (`label`: the heading to put on it instead of the usual one).
    The model's own confidence numbers are left out: they are not calibrated and
    read as evidence.

    A threaded draft (ERRATA E19) gives the frozen pictures-only verdict first
    and the reconciliation with the record second (`_render_threaded_draft`).

    A two-read draft (ERRATA E18) lists the findings both reads reported first,
    then at most MAX_UNCONFIRMED_FINDINGS of the others (in the draft's order),
    then how many more were left out, each with its basis in plain words. A
    draft from before the basis existed is listed whole, as it always was."""
    if item.get("reviewed") is not True:  # absent or anything but true: not reviewed
        return UNREVIEWED_DRAFT_LINE
    label = label or DEFAULT_READ_LABEL
    if isinstance(item["draft"].get("pictures_only"), dict):
        return _render_threaded_draft(item["draft"], label)
    rows = []
    for f in item["draft"]["findings"]:
        if not isinstance(f, dict):
            continue
        text = _clean(f.get("finding") or "", MAX_FIELD_CHARS)
        if not text:
            continue
        region = _clean(f.get("region") or "", 120)
        rows.append((f"{region}: {text}" if region and region.lower() != "unspecified" else text,
                     finding_basis(f), f.get("basis")))
    if not rows:
        return f"{label}: no findings recorded"
    if not any(words for _text, words, _basis in rows):
        findings = [text for text, _words, _basis in rows]
        shown = findings[:MAX_DRAFT_FINDINGS]
        more = f" | … {len(findings) - len(shown)} more findings not shown" if len(findings) > len(shown) else ""
        how = _BASIS_UNKNOWN[0].upper() + _BASIS_UNKNOWN[1:] + "."
        return _clean(f"{label}. {how} Findings: " + " | ".join(shown) + more, MAX_ITEM_CHARS)

    def line(text: str, words: str) -> str:
        return f"{text} [{words or 'basis not recorded'}]"

    def plural(n: int) -> str:
        return "" if n == 1 else "s"

    agreed = [line(text, words) for text, words, basis in rows if basis == "both"]
    others = [line(text, words) for text, words, basis in rows if basis != "both"]
    # False when no series of the draft got its second read (no consent, or it failed):
    # then nothing could agree, and saying "the two reads did not agree" would be untrue.
    coverage = item["draft"].get("coverage")
    series_compared = coverage.get("series_compared") if isinstance(coverage, dict) else 0
    compared = (any(basis in _COMPARED for _text, _words, basis in rows)
                or (isinstance(series_compared, int) and series_compared > 0))
    parts = []
    if agreed:
        shown = agreed[:MAX_DRAFT_FINDINGS]
        left = len(agreed) - len(shown)
        if left:
            shown.append(f"and {left} more finding{plural(left)} reported by both reads not shown")
        parts.append(f"Reported by both reads ({len(agreed)}): " + " | ".join(shown))
    elif compared:
        parts.append("The two reads did not agree on any finding")
    if others:
        shown = others[:MAX_UNCONFIRMED_FINDINGS]
        left = len(others) - len(shown)
        if left:
            shown.append(f"and {left} more unconfirmed finding{plural(left)} not shown")
        head = "Not confirmed between the two reads" if compared else "Not confirmed by a second read"
        parts.append(f"{head} ({len(others)}; {_UNCONFIRMED_WHY}): " + " | ".join(shown))
    how = _BASIS_LEGEND if compared else _BASIS_LEGEND_ONCE
    return _clean(f"{label}. {how} " + ". ".join(parts), MAX_ITEM_CHARS)


def _render_matched(item: dict, card: str, limits: ContentLimits | None = None) -> str:
    return render_ai_draft(item) if _is_ai_draft(item) else render_item(item, card, limits)


def _matches(path: str, item: dict, ref_id: str) -> bool:
    if not ref_id:
        return False
    if f"/{ref_id}/" in path or path.endswith(f"/{ref_id}.json"):
        return True
    return any(k in item and str(item.get(k)) == ref_id for k in _ID_KEYS)


def _block_head(record: RecordSummary) -> str:
    return (f"record {record.id} [{record.card}/{record.kind}] "
            f"({record.occurred_at[:10]}): {_clean(record.title, 200)}")


def render_block(record: RecordSummary, matched: list[dict],
                 seen: dict[str, str] | None = None, limits: ContentLimits | None = None) -> str:
    """One record's content, every item exactly once (ERRATA E17).

    A lane may export one item twice (an imaging note sits in study.json and in
    notes.json), and two selected records may point at the same item (a study and
    a note added to it). `seen` maps an item's rendered text to the record whose
    block already carries it; such an item is named, not repeated."""
    return _render_block(record, matched, seen, limits)[0]


def _own_id(item: dict) -> str | None:
    """The identity of one exported item ("id:n1", "fact_id:f2"); None for a row
    that has none of its own (a part of a document's text)."""
    for k in ("id", "fact_id", "med_id", "visit_id", "item_id"):
        if item.get(k) not in (None, ""):
            return f"{k}:{item[k]}"
    return None


def _render_block(record: RecordSummary, matched: list[dict], seen: dict | None = None,
                  limits: ContentLimits | None = None) -> tuple[str, dict | None]:
    """(block, cut): render_block's text, and for a record that did not fit
    under limits that say so (`say_cut`), how much of it the block carries:
    {"read": characters shown, "of": characters in all}. None otherwise."""
    limits = limits or ContentLimits()
    lines = [_block_head(record)]
    texts: list[str] = []
    keys: dict[str, tuple] = {}
    local: set[str] = set()
    repeated: dict[str, int] = {}
    rendered = [(it, None) for it in matched]
    latest, n_reviewed, n_unreviewed = _reads_apart(matched) if limits.reads_apart else (None, 0, 0)
    if latest is not None:
        # everything that is not an AI read, as it comes; then the read the person reviewed, under its
        # heading; then one line for the reads they did not review. No other AI read is rendered.
        rendered = [(it, None) for it in matched if not _is_ai_draft(it)]
        rendered.append((latest, render_ai_draft(latest, reviewed_read_label(latest, n_reviewed))))
        if n_unreviewed:
            rendered.append(({}, other_reads_line(n_unreviewed)))
    for it, ready in rendered:
        text = ready if ready is not None else _render_matched(it, record.card, limits)
        if not text or text in local:
            continue
        local.add(text)
        # Across records only the SAME stored item is named instead of repeated (a note picked
        # next to its study, a result next to its report). Two different items that happen to
        # render alike keep their own lines: two studies that each had an unreviewed AI read were
        # cross-referenced to each other, and reviewers took the note for a filing error.
        own = _own_id(it)
        key = (own, text) if own else None
        if seen is not None and key is not None and key in seen:
            repeated[seen[key]] = repeated.get(seen[key], 0) + 1
            continue
        texts.append(text)
        if key is not None:
            keys[text] = key
    shown = texts[:limits.items]
    cut = None
    if limits.say_cut:
        # whole items only, with room kept for the line that says what was left out
        room = limits.block - len(lines[0]) - 400
        fit, used = [], 0
        for text in shown:
            if used + len(text) + 5 > room:
                break
            fit.append(text)
            used += len(text) + 5
        if len(fit) < len(texts):
            shown = fit
            cut = {"read": sum(len(t) for t in fit), "of": sum(len(t) for t in texts)}
    for text in shown:
        lines.append("  · " + text)
        if seen is not None and text in keys:
            seen[keys[text]] = record.id
    if cut:
        lines.append(f"  · {CUT_WORDS}: it is longer than one review reads. The first {cut['read']:,} of its "
                     f"{cut['of']:,} characters are shown above ({len(shown)} of {len(texts)} parts). What the "
                     f"rest says is unknown to this review: do not take it for absent or for normal.")
    elif len(texts) > limits.items:
        lines.append(f"  · … {len(texts) - limits.items} more items not shown")
    for rid, n in repeated.items():
        lines.append(f"  · {n} item{'' if n == 1 else 's'} already listed under record {rid} "
                     f"(same content, not repeated here)")
    block = "\n".join(lines)
    return block[:limits.block] + ("…" if len(block) > limits.block else ""), cut


class LaneContentSource:
    """Content for selected records through each lane's export hook.

    `lanes` are core Lane objects (app.state.lanes); `ctx_factory(lane_id)`
    returns the request-context-like object the hook expects for THIS user.
    A lane without an export hook, or whose export raises, contributes nothing:
    read() says so per record (NO_CONTENT_REASONS) and the failure is logged,
    so a run never passes a record's title off as its content."""
    name = "lane-export"

    def __init__(self, lanes, ctx_factory, limits: ContentLimits | None = None,
                 not_records: dict[str, str] | None = None, strict: bool = False):
        self.lanes = {getattr(lane, "id", None): lane for lane in lanes}
        self.ctx_factory = ctx_factory
        self.limits = limits or ContentLimits()  # WHOLE for the swarm's own seats
        # card -> why its entries are not read at all (the Swarm passes SWARM_NOT_RECORDS; every
        # other caller reads every card it asks for, as before)
        self.not_records = dict(not_records or {})
        # strict (the Swarm): a record is content only when a row of it holds something a reviewer
        # can read (has_substance); filing details alone leave it title-only with the reason
        self.strict = bool(strict)
        self.cut: dict[str, dict] = {}  # after read(): record id -> {read, of} for a record read in part
        self.exists: dict[str, str] = {}  # after read(): record id -> why, for a block that only says the item exists
        # after read(): record id -> {made, accepted, reviewed, unreviewed} for a block that carries an AI
        # read the person reviewed (under REVIEWED_READ_MARK); only with limits.reads_apart
        self.reviewed_reads: dict[str, dict] = {}

    def _load(self, card: str) -> tuple[list, str | None]:
        """(items, why): the (path, item) pairs of one lane's export, and why
        there are none when the lane could not be read (NO_EXPORT | LANE_ERROR)."""
        lane = self.lanes.get(card)
        export = getattr(lane, "export", None) if lane is not None else None
        if export is None:
            return [], NO_EXPORT
        try:
            files = export(self.ctx_factory(card)) or {}
        except Exception as exc:  # noqa: BLE001 — logged; the records of this lane stay title-only
            log_content_failure(str(card), exc)
            return [], LANE_ERROR
        items: list = []
        for path, data in files.items():
            if not str(path).endswith(".json"):
                continue
            try:
                node = json.loads(data.decode("utf-8") if isinstance(data, (bytes, bytearray)) else data)
            except (ValueError, UnicodeDecodeError, AttributeError):
                continue
            _walk(node, str(path), items)
        return items, None

    def _items(self, card: str) -> list:
        return self._load(card)[0]

    def read(self, records: list[RecordSummary]) -> tuple[dict[str, str], dict[str, str]]:
        """(blocks, missing): record id -> content block for the records with
        readable content, and record id -> why not for every other record."""
        by_card: dict[str, list[RecordSummary]] = {}
        for r in records:
            by_card.setdefault(r.card, []).append(r)
        out: dict[str, str] = {}
        missing: dict[str, str] = {}
        self.cut = {}
        self.exists = {}
        self.reviewed_reads = {}
        for card, recs in by_card.items():
            if card in self.not_records:
                for r in recs:
                    missing[r.id] = self.not_records[card]
                continue
            for r in recs:  # one kind of this card's entries ("card/kind")
                if not_record_reason(self.not_records, r):
                    missing[r.id] = not_record_reason(self.not_records, r)
            recs = [r for r in recs if r.id not in missing]
            if not recs:
                continue
            items, why = self._load(card)
            seen: dict = {}  # (item identity, rendered text) -> the record whose block carries it
            for r in recs:
                if why:
                    missing[r.id] = why
                    continue
                matched = [(p, it) for p, it in items if _matches(p, it, r.ref_id)]
                if card == "imaging" and r.kind == "note":
                    # the entry of a note stands for that study's notes; when they have been
                    # deleted there is nothing behind it, whatever else the study holds
                    matched = [(p, it) for p, it in matched if p.endswith("/notes.json")]
                matched = [it for _p, it in matched]
                if not matched:
                    missing[r.id] = NO_MATCH
                    continue
                if self.strict:
                    if card == "records" and any(str(it.get("id")) == r.ref_id and any(k in it for k in _FILE_MARKERS)
                                                 for it in matched):
                        # a stored document: content only through the text read out of it
                        readable = any(str(it.get("document_id")) == r.ref_id and str(it.get("text") or "").strip()
                                       for it in matched)
                    else:
                        readable = any(has_substance(it, card) for it in matched)
                    if not readable:
                        why_not = _why_no_content(r, matched)
                        known = _existence_block(r, matched, why_not)
                        if known:  # it exists, and that is worth a reviewer's knowing: never content
                            out[r.id] = known
                            self.exists[r.id] = why_not
                        else:
                            missing[r.id] = why_not
                        continue
                block, cut = _render_block(r, matched, seen, self.limits)
                body = block.split("\n")[1:]
                why_not = (EMPTY if not body else  # the head line alone: the title again, not content
                           NOT_REVIEWED if all(line == "  · " + UNREVIEWED_DRAFT_LINE for line in body) else "")
                if why_not:
                    for key in [k for k, rid in seen.items() if rid == r.id]:
                        del seen[key]  # this record carries no block after all: nothing is "listed under" it
                    missing[r.id] = why_not
                    continue
                out[r.id] = block
                if cut:
                    self.cut[r.id] = cut
                if self.limits.reads_apart and REVIEWED_READ_MARK in block:
                    latest, n_reviewed, n_unreviewed = _reads_apart(matched)
                    if latest is not None:
                        self.reviewed_reads[r.id] = {"made": _read_day(latest, "created"),
                                                     "accepted": _read_day(latest, "reviewed_at"),
                                                     "reviewed": n_reviewed, "unreviewed": n_unreviewed}
        return out, missing

    def blocks(self, records: list[RecordSummary]) -> dict[str, str]:
        return self.read(records)[0]


CONTENT_HEAD = "Record content (decrypted for this run; cite the record id):"


def build_content(records: list[RecordSummary], blocks: dict[str, str],
                  cards: set[str] | None = None, max_chars: int = MAX_CONTENT_CHARS) -> str:
    """The content section of one seat's prompt: the blocks of the records
    the seat reads (all records when `cards` is None), bounded; empty string
    when nothing has content."""
    chosen = [r for r in records if r.id in blocks and (cards is None or r.card in cards)]
    if not chosen:
        return ""
    lines = [CONTENT_HEAD]
    used = len(lines[0])
    shown = 0
    for r in chosen:
        block = blocks[r.id]
        if used + len(block) + 1 > max_chars:
            break
        lines.append(block)
        used += len(block) + 1
        shown += 1
    if shown < len(chosen):
        lines.append(f"({len(chosen) - shown} more records with content were not shown: "
                     f"prompt budget)")
    return "\n".join(lines)


# ------------------------------------------------- reading pieces (ERRATA E26)
_SENTENCE_END = re.compile(r"(?<=[.!?;])\s+")


def _chunks(text: str, size: int) -> list[str]:
    """`text` in runs of whole sentences of at most `size` characters; a
    sentence longer than that is cut at a space."""
    out: list[str] = []
    cur = ""
    for sentence in _SENTENCE_END.split(text):
        while len(sentence) > size:
            cut = sentence.rfind(" ", 0, size)
            cut = cut if cut > size // 2 else size
            if cur:
                out.append(cur)
                cur = ""
            out.append(sentence[:cut])
            sentence = sentence[cut:].lstrip()
        if cur and len(cur) + 1 + len(sentence) > size:
            out.append(cur)
            cur = sentence
        else:
            cur = f"{cur} {sentence}" if cur else sentence
    if cur:
        out.append(cur)
    return out


def split_block(block: str, piece_chars: int = PIECE_CHARS) -> list[str]:
    """One record's block in parts of about `piece_chars`, nothing left out.
    Every part repeats the record's head line and says which part it is; a
    part that continues a passage starts with the last words of the one before
    it, so nothing is read only as two halves."""
    if len(block) <= piece_chars:
        return [block]
    head, _, body = block.partition("\n")
    room = max(1000, piece_chars - len(head) - 120)
    parts: list[list[str]] = [[]]
    used = 0
    for line in body.split("\n"):
        if len(line) <= room:
            if used and used + len(line) + 1 > room:
                parts.append([])
                used = 0
            parts[-1].append(line)
            used += len(line) + 1
            continue
        if used:
            parts.append([])
        chunks = _chunks(line, room - PIECE_OVERLAP_CHARS)
        for n, chunk in enumerate(chunks):
            if n:
                tail = chunks[n - 1][-PIECE_OVERLAP_CHARS:]
                chunk = "  · (this passage continues from the part before) …" + tail[tail.find(" ") + 1:] + " " + chunk
                parts.append([])
            parts[-1].append(chunk)
        used = len(parts[-1][-1]) + 1
    parts = [p for p in parts if p]
    total = len(parts)
    return [f"{head} (part {n} of {total} of this record)\n" + "\n".join(lines)
            for n, lines in enumerate(parts, 1)]


def content_pieces(records: list[RecordSummary], blocks: dict[str, str],
                   cards: set[str] | None = None, piece_chars: int = PIECE_CHARS) -> list[str]:
    """A seat's content as reading pieces of about `piece_chars` characters:
    whole records packed together, a record longer than one piece split with
    split_block. Every character of every block is in exactly one piece (the
    overlap between two parts of one passage aside). [] when nothing has
    content; one piece when it all fits."""
    chosen = [blocks[r.id] for r in records if r.id in blocks and (cards is None or r.card in cards)]
    if not chosen:
        return []
    pieces: list[list[str]] = [[]]
    used = 0
    for block in chosen:
        for part in split_block(block, piece_chars):
            if used and used + len(part) + 1 > piece_chars:
                pieces.append([])
                used = 0
            pieces[-1].append(part)
            used += len(part) + 1
    total = len(pieces)
    head = CONTENT_HEAD if total == 1 else CONTENT_HEAD[:-1]
    return [(head if total == 1 else f"{head} - reading piece {n} of {total}:") + "\n" + "\n".join(parts)
            for n, parts in enumerate(pieces, 1)]
