"""balm.lanes.records.engine — Clinical Record registry (CONTRACT §8, ERRATA E11).

Pure library: validators (shape-only code checks, never from-memory code
lists), the encrypted records store, a minimal FHIR R4 bundle parser
(Patient / Condition / AllergyIntolerance / Immunization / Procedure only)
and the export builders. No Starlette, no network, no clock reads beyond
db.now_iso().

Privacy model: only bookkeeping is plaintext — ids, the kind of entry (one
of five; which list a row is in), where it came from (source), document_id,
entered_by (a user id), timestamps. Every clinical value (display text,
value JSON, document filenames, custody labels, the entering user's display
name) lives in an AES-GCM JSON blob sealed with the owner's UDK and an AAD
binding row id + user id. An entry's code, code system, clinical status and
date are sealed too (`facts_enc`, security review H5, 2026-11-10): the old
`code`, `code_system`, `status` and `effective_dt` columns stay in the
schema, always empty, and the database refuses a write that fills them.
Filtering by status and ordering by date happen after opening, which is fine
at the size of one person's record. Ownership is enforced in every WHERE
clause: another member's row is a miss (NotFound -> 404), never a 403.

Reading documents (2026-11-10). A stored document can be read. What was
understood about it (its kind, its date, how it was read), the entries BALM
proposes from it and the id of the blob that holds its extracted text all live
in the document's own sealed meta (`read`, `proposals`, `text_blob`): no new
table, nothing in plain text, and all of it goes when the document is deleted.
A proposal is not a record: it becomes one only when the person confirms it.
`links` names records in other cards that were made from the document.

Where a document's text stands (2026-11-10, second change). Every document is
read once when it is stored, without a model (balm.lanes.records.textread).
`text_state` is the one plain column for it: a fixed code of the work queue
('' not looked at yet, queued, held, text_read, no_text, could_not_read) and
nothing about the document. How it was read, how much, and why not, are in
the sealed meta (`textread`). `read_state` is what everything outside this
module is told: text_read | reading | no_text | could_not_read.
"""
from __future__ import annotations

import json
import re
import secrets
import sqlite3
import time
from datetime import date, datetime

from balm.core import db as db_mod
from balm.core.crypto import require_active_user
from balm.lanes import atrest

# --------------------------------------------------------------- constants
KINDS = ("problem", "allergy", "medication", "immunization", "procedure")
SOURCES = ("manual", "fhir_import", "upload")

# FHIR-ish status vocabularies (subset of R4 value sets; shapes not clinical
# claims). First entry is the kind's default.
STATUSES = {
    "problem": ("active", "recurrence", "relapse", "inactive", "remission",
                "resolved"),
    "allergy": ("active", "inactive", "resolved"),
    "medication": ("active", "completed", "not-taken", "on-hold", "stopped",
                   "unknown"),
    "immunization": ("completed", "entered-in-error", "not-done"),
    "procedure": ("preparation", "in-progress", "completed", "not-done",
                  "aborted", "entered-in-error"),
}

# Code systems validated BY SHAPE ONLY (CONTRACT rail: never from-memory
# code lists). None means "display-only item, no code".
CODE_SYSTEMS = {
    "snomed": re.compile(r"^[0-9]{6,18}$"),
    "loinc": re.compile(r"^[0-9]{2,5}(-[0-9]{1,4})?$"),
    "rxnorm": re.compile(r"^[0-9]{1,8}$"),
    "cvx": re.compile(r"^[0-9]{1,5}$"),
    "local": re.compile(r"^[A-Za-z0-9._-]{1,32}$"),
    "none": None,
}

# Stored document kinds (the families balm.core.docread tells from a file's
# bytes, never from its name): a PDF, a picture, an imported FHIR bundle, plain
# text, an office document, a spreadsheet or table, a web page, an e-mail, a
# health-record exchange file (C-CDA), and "file" for anything kept as it is
# because BALM cannot open it.
DOC_KINDS = ("pdf", "image", "fhir", "text", "office", "sheet", "web", "email",
             "health", "archive", "file")
# How a proposed entry stands, and where a confirmed one goes.
PROPOSAL_STATES = ("pending", "confirmed", "dismissed")
PROPOSAL_TARGETS = ("item", "visit", "labs", "imaging_report")
PROPOSAL_KINDS = ("problem", "allergy", "medication", "immunization",
                  "procedure", "visit", "labs", "imaging_report")
PROPOSALS_PER_DOC = 200
# A confirm claims its entry first ("confirming"), so that a second confirm or a
# new reading of the document cannot take it while its record is made. A claim
# a confirm never finished gives the entry back after this many seconds.
CLAIM_STALE_S = 600
TEXT_MAX_CHARS = 2_000_000
# Where a document's text stands, as everything outside this module is told.
READ_STATES = ("text_read", "reading", "no_text", "could_not_read")
# The plain work-queue column: '' is a document stored before text was read at
# storing; `held` waits for the person's consent to store.
TEXT_STATES = ("", "queued", "held", "text_read", "no_text", "could_not_read")
TEXT_WAITING = ("", "queued", "held")
TEXT_METHODS = ("text", "ocr", "vision")
# Why a document has no text (fixed codes; the words are in READ_REASON_WORDS).
READ_REASONS = (
    "no_words", "pictures_not_read", "storing_off", "too_large", "file_missing", "failed",
    "text_unavailable",
    # balm.core.docread's own reasons for a file it cannot open
    "ole", "heic", "dicom", "media", "packed", "iwork", "epub", "unknown", "pdf_locked",
    "pdf_damaged", "image_damaged", "image_huge", "hostile", "too_big", "locked", "damaged",
    "nested")
# In the export, on a row that carries no text: said once, in fixed words, so
# that nothing reading the row takes its file details for what the file says.
FILE_DETAILS_ONLY = ("This row holds the file's details only (its name, label, dates and status). "
                     "The text of the document is not in BALM, so nothing here says what the "
                     "document contains.")
EXPORT_PART_CHARS = 3800   # one part of a document's text in the lane export
SEARCH_MIN, SEARCH_MAX = 2, 200
SEARCH_HITS_PER_DOC = 3
UPLOAD_MAGIC = (
    (b"%PDF", "pdf", "application/pdf"),
    (b"\x89PNG\r\n\x1a\n", "image", "image/png"),
    (b"\xff\xd8\xff", "image", "image/jpeg"),
)

DISPLAY_MAX = 512
VALUE_MAX_BYTES = 8192
VALUE_MAX_DEPTH = 6
LIST_CAP = 5000          # personal-registry scan ceiling
FHIR_MAX_ENTRIES = 500   # bundle entry cap
FHIR_MAX_CODES = 3       # codings considered per element
DT_RE = re.compile(r"^\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?"
                   r"(Z|[+-]\d{2}:?\d{2})?)?$")


_LONE_SURROGATE = re.compile(r"[\ud800-\udfff]")


def no_lone_surrogates(obj):
    """Text, or JSON read from a file, with every lone surrogate (half of a
    character, which JSON text cut in the middle of an emoji carries as
    "\\ud83d") replaced by U+FFFD. Such a character cannot be written as
    UTF-8, so one of them would break the reply of every list that holds it."""
    if isinstance(obj, str):
        return _LONE_SURROGATE.sub("\ufffd", obj) if _LONE_SURROGATE.search(obj) else obj
    if isinstance(obj, list):
        return [no_lone_surrogates(v) for v in obj]
    if isinstance(obj, dict):
        return {no_lone_surrogates(k): no_lone_surrogates(v) for k, v in obj.items()}
    return obj


class BadParam(ValueError):
    """Input rejected before any storage call (-> 400)."""


class NotFound(Exception):
    """Row miss: unknown id OR another member's row (-> 404, never 403)."""


# -------------------------------------------------------------- validators
def sniff_upload(data: bytes) -> tuple[str, str] | None:
    """(doc_kind, mime) for an uploadable document, by magic bytes; None
    when the bytes are not a PDF, PNG or JPEG."""
    for magic, kind, mime in UPLOAD_MAGIC:
        if data.startswith(magic):
            return kind, mime
    return None


def item_key(item: dict) -> tuple:
    """Identity of an item for duplicate detection on import: same kind,
    code, date and name is the same entry."""
    return (item.get("kind"), item.get("code") or "",
            item.get("effective_dt") or "", item.get("display") or "")


def check_kind(v) -> str:
    if v not in KINDS:
        raise BadParam(f"kind must be one of {', '.join(KINDS)}")
    return v


def check_source(v) -> str:
    if v not in SOURCES:
        raise BadParam(f"source must be one of {', '.join(SOURCES)}")
    return v


def check_code(code, system) -> tuple[str, str]:
    """Shape-validate a code against its system. Returns (code, system).

    An empty/absent code is only legal with system "none"; a code with
    system "none" is rejected.
    """
    sysname = (system or "none").strip().lower()
    if sysname not in CODE_SYSTEMS:
        raise BadParam("code_system must be one of "
                       + ", ".join(CODE_SYSTEMS))
    c = (code or "").strip()
    rx = CODE_SYSTEMS[sysname]
    if sysname == "none":
        if c:
            raise BadParam("code_system none cannot carry a code")
        return "", "none"
    if not c:
        raise BadParam(f"{sysname} code required")
    if not rx.fullmatch(c):
        raise BadParam(f"code is not a valid {sysname} identifier by shape")
    return c, sysname


def check_display(v) -> str:
    if not isinstance(v, str):
        raise BadParam("display must be a string")
    d = v.strip()
    if not (1 <= len(d) <= DISPLAY_MAX):
        raise BadParam(f"display must be 1..{DISPLAY_MAX} chars")
    return d


def check_dt(v, *, field: str = "effective_dt", optional: bool = True) -> str | None:
    """ISO date or datetime (FHIR-ish precision), stored as given."""
    if v in (None, ""):
        if optional:
            return None
        raise BadParam(f"{field} is required")
    if not isinstance(v, str):
        raise BadParam(f"{field} must be an ISO date/datetime string")
    s = v.strip()
    if not DT_RE.fullmatch(s):
        raise BadParam(f"{field} must be YYYY-MM-DD or ISO datetime")
    norm = s.replace(" ", "T", 1) if "T" not in s and " " in s else s
    try:
        if "T" in norm:
            datetime.fromisoformat(norm.replace("Z", "+00:00"))
        else:
            date.fromisoformat(norm)
    except ValueError:
        raise BadParam(f"{field} is not a real calendar date") from None
    return norm[:10] if "T" not in norm else norm


def check_status(status, kind) -> str:
    allowed = STATUSES[kind]
    s = (status or allowed[0]).strip().lower()
    if s not in allowed:
        raise BadParam(f"status must be one of {', '.join(allowed)} "
                       f"for {kind}")
    return s


def _value_size_ok(obj, depth: int = 0) -> bool:
    if depth > VALUE_MAX_DEPTH:
        return False
    if isinstance(obj, dict):
        return all(isinstance(k, str) and len(k) <= 64
                   and _value_size_ok(v, depth + 1)
                   for k, v in obj.items())
    if isinstance(obj, list):
        return all(_value_size_ok(v, depth + 1) for v in obj)
    if isinstance(obj, str):
        return len(obj) <= 2048
    return obj is None or isinstance(obj, (int, float, bool))


def check_value(v) -> dict | None:
    """Clinical detail JSON (dosage, reaction, severity, notes...)."""
    if v is None or v == {}:
        return None
    if not isinstance(v, dict):
        raise BadParam("value must be a JSON object")
    try:
        enc = json.dumps(v, ensure_ascii=True)
    except (TypeError, ValueError):
        raise BadParam("value must be JSON-serializable") from None
    if len(enc.encode("utf-8")) > VALUE_MAX_BYTES:
        raise BadParam(f"value must be <= {VALUE_MAX_BYTES} bytes of JSON")
    if not _value_size_ok(v):
        raise BadParam("value too deep, key too long, or unserializable type")
    return v


def check_label(v) -> str:
    """Free-text custody label for a document (encrypted at rest)."""
    if v is None:
        return ""
    if not isinstance(v, str):
        raise BadParam("label must be a string")
    return v.strip()[:DISPLAY_MAX]


_READ_KEYS = ("status", "kind", "kind_name", "doc_class", "doc_class_words",
              "doc_date", "title", "methods",
              "pages", "chars", "notes", "why_not", "suggestion", "reason",
              "model", "job_id", "read_at", "summary", "counts", "label_auto",
              "truncated", "archive")


def check_read(v) -> dict | None:
    """What was understood about a document: known keys only, bounded."""
    if v is None:
        return None
    if not isinstance(v, dict):
        raise BadParam("read must be an object")
    out = {k: v[k] for k in _READ_KEYS if k in v}
    if len(json.dumps(out, ensure_ascii=True)) > 16384:
        raise BadParam("read is too large")
    return out or None


_TEXT_INFO_KEYS = ("state", "by", "methods", "chars", "pages", "pages_read", "in_part",
                   "left_pages", "left_pictures", "left_chars", "reason", "at", "tries")


def check_text_info(v) -> dict:
    """How a document's text was read: fixed codes, counts and yes/no only."""
    v = v if isinstance(v, dict) else {}
    out: dict = {}
    if v.get("state") in READ_STATES:
        out["state"] = v["state"]
    if v.get("by") in ("store", "read"):
        out["by"] = v["by"]
    out["methods"] = [m for m in (v.get("methods") or []) if m in TEXT_METHODS][:3]
    for k in ("chars", "pages", "pages_read", "left_pages", "left_pictures", "tries"):
        try:
            out[k] = max(0, int(v.get(k) or 0))
        except (TypeError, ValueError):
            out[k] = 0
    out["in_part"] = bool(v.get("in_part"))
    out["left_chars"] = bool(v.get("left_chars"))
    out["reason"] = v["reason"] if v.get("reason") in READ_REASONS else ""
    out["at"] = str(v.get("at") or "")[:40]
    return out


def read_state_code(text_state: str, text_blob: str, text_chars: int) -> str:
    """The one state of a document's text. Text that is there wins over the
    queue column, so a document read before the column existed says so."""
    if text_blob and int(text_chars or 0) > 0:
        return "text_read"
    if text_state in ("", "queued"):
        return "reading"
    if text_state == "no_text":
        return "no_text"
    return "could_not_read"     # could_not_read, held, and text_read whose text is gone


def _method_words(methods) -> str:
    words = {"text": "the file's own text", "ocr": "text recognition on this server",
             "vision": "the AI vision model"}
    got = [words[m] for m in methods or [] if m in words]
    if len(got) > 1:
        return ", ".join(got[:-1]) + " and " + got[-1]
    return got[0] if got else ""


def _in_part_words(info: dict) -> str:
    bits = []
    pages, read = int(info.get("pages") or 0), int(info.get("pages_read") or 0)
    if info.get("left_pages") and pages > read > 0:
        bits.append(f"the first {read:,} of its {pages:,} pages were read")
    n = int(info.get("left_pictures") or 0)
    if n:
        bits.append(f"{n:,} page{' that is a picture was' if n == 1 else 's that are pictures were'} not read")
    if info.get("left_chars"):
        bits.append("its text was longer than BALM keeps, so the end of it is missing")
    if not bits:
        return "BALM read part of this document, not all of it."
    line = "; ".join(bits)
    return "BALM read part of this document: " + line + "."


_PICTURE_KINDS = ("pdf", "image")
_ASK_AI = ("If it is a scan or a photo, press \"Read the pictures with the AI model\" to let the AI "
           "read it. That needs AI processing switched on under Account, then Consents.")
READ_REASON_WORDS: dict[str, tuple[str, str]] = {
    "no_words": ("BALM found no text in this file.", ""),
    "pictures_not_read": ("This file is made of pictures, and BALM could not read the words in them "
                          "on its own.", _ASK_AI),
    "storing_off": ("BALM has not read this document, because storing is switched off for your account.",
                    "Turn on \"Keep my records in BALM\" under Account, then Consents, and it will be read."),
    "too_large": ("This file is too large for BALM to read on its own.",
                  "Press \"Read this document\" to have it read anyway, or add it in smaller parts."),
    "file_missing": ("The stored file could not be opened, so BALM could not read it.",
                     "Add the document again."),
    "failed": ("BALM tried to read this document and could not finish.",
               "Press \"Read this document\" to try again."),
    "text_unavailable": ("The text BALM read from this document could not be opened just now.",
                         "Press \"Read this document\" to read it again."),
}


def describe_read_state(doc: dict, *, has_text: bool | None = None) -> dict:
    """Where one document's text stands, for the page and for the export:
    {read_state, read_how, text_chars, read_in_part, read_in_part_note,
    read_reason, read_state_words, read_can_do}. `has_text` is given by the
    export when it knows whether the text itself could be loaded."""
    info = doc.get("text_info") or {}
    code = doc.get("read_state") or read_state_code(
        doc.get("text_state") or "", doc.get("text_blob") or "", doc.get("text_chars") or 0)
    reason = info.get("reason") or ""
    if has_text is True:
        code = "text_read"
    elif has_text is False and code == "text_read":
        code, reason = "could_not_read", "text_unavailable"
    out = {"read_state": code, "read_how": [], "text_chars": 0, "read_in_part": False,
           "read_in_part_note": "", "read_reason": "", "read_state_words": "", "read_can_do": ""}
    if code == "text_read":
        methods = [m for m in info.get("methods") or [] if m in TEXT_METHODS]
        if not methods:
            methods = [m for m in (doc.get("read") or {}).get("methods") or [] if m in TEXT_METHODS]
        chars = int(doc.get("text_chars") or 0)
        how = _method_words(methods)
        out.update(read_how=methods, text_chars=chars, read_in_part=bool(info.get("in_part")),
                   read_state_words=f"BALM has read the text of this document ({chars:,} characters"
                                    + (f", from {how}" if how else "") + ").")
        if out["read_in_part"]:
            out["read_in_part_note"] = _in_part_words(info)
            out["read_can_do"] = "Press \"Read this document\" to have more of it read."
        return out
    if code == "reading":
        out["read_state_words"] = ("BALM is reading the text of this document. It usually takes less "
                                   "than a minute; a long scan takes a few minutes.")
        return out
    if code == "no_text":
        reason = reason if reason in ("no_words", "pictures_not_read") else "no_words"
        words, can_do = READ_REASON_WORDS[reason]
        if reason == "no_words" and doc.get("doc_kind") in _PICTURE_KINDS:
            can_do = _ASK_AI
        out.update(read_reason=reason, read_state_words=words, read_can_do=can_do)
        return out
    if doc.get("text_state") == "held":
        reason = "storing_off"
    if reason not in READ_REASONS or reason in ("no_words", "pictures_not_read"):
        reason = "failed"
    if reason in READ_REASON_WORDS:
        words, can_do = READ_REASON_WORDS[reason]
    else:
        from balm.core import docread  # noqa: PLC0415 - its plain sentences for a file it cannot open
        words, can_do = docread.STORED_ONLY[reason]
    out.update(read_reason=reason, read_state_words=words, read_can_do=can_do)
    return out


def check_links(v) -> list:
    """[{card, id, kind}]: records in other cards made from this document."""
    if not isinstance(v, list):
        raise BadParam("links must be a list")
    out = []
    for link in v[:50]:
        if not isinstance(link, dict):
            raise BadParam("link must be an object")
        out.append({"card": str(link.get("card") or "")[:32],
                    "id": str(link.get("id") or "")[:64],
                    "kind": str(link.get("kind") or "")[:32]})
    return out


def proposal_state(p: dict) -> str:
    """A proposal's status as the page and the reader see it: a claim
    ("confirming") older than CLAIM_STALE_S is pending again."""
    state = str(p.get("status") or "")
    if state == "confirming":
        try:
            fresh = time.time() - float(p.get("claimed_at") or 0) < CLAIM_STALE_S
        except (TypeError, ValueError):
            fresh = False
        return "confirming" if fresh else "pending"
    return state


def check_proposal(p) -> dict:
    """A proposed entry as (target, kind, sealed payload). The payload is
    validated again, as a real entry, at the moment the person confirms it."""
    if not isinstance(p, dict):
        raise BadParam("proposal must be an object")
    target, kind = p.get("target"), p.get("kind")
    if target not in PROPOSAL_TARGETS or kind not in PROPOSAL_KINDS:
        raise BadParam("unknown kind of proposal")
    if (target == "item") != (kind in KINDS) or (target != "item" and kind != target):
        raise BadParam("proposal kind does not fit its target")
    quote = " ".join(str(p.get("quote") or "").split())[:600]
    if not quote:
        raise BadParam("a proposal needs the words it came from")
    display = check_display(p.get("display"))
    eff = p.get("effective_dt")
    try:
        eff = check_dt(eff)
    except BadParam:
        eff = None
    value = p.get("value")
    try:
        value = check_value(value)
    except BadParam:
        value = None
    code, system = "", "none"
    if target == "item":
        try:
            code, system = check_code(p.get("code"), p.get("code_system") or "none")
        except BadParam:
            code, system = "", "none"
    status = p.get("status")
    if target == "item":
        try:
            status = check_status(status, kind)
        except BadParam:
            status = STATUSES[kind][0]
    else:
        status = None
    extra = p.get("extra")
    try:
        extra = check_value(extra)
    except BadParam:
        extra = None
    page = p.get("page")
    return {"target": target, "kind": kind, "payload": {
        "display": display, "item_status": status, "effective_dt": eff,
        "value": value, "code": code, "code_system": system, "quote": quote,
        "page": page if isinstance(page, int) and 0 < page < 100000 else None,
        "source": p.get("source") if p.get("source") in ("rule", "file", "model") else "rule",
        "where": " ".join(str(p.get("where") or "").split())[:120],
        "extra": extra}}


# ------------------------------------------------------------ FHIR parsing
_FHIR_KIND = {
    "Condition": "problem",
    "AllergyIntolerance": "allergy",
    "Immunization": "immunization",
    "Procedure": "procedure",
}
# FHIR code system URIs -> our system ids (by prefix, no code lists)
_FHIR_SYS = (
    ("http://snomed.info/sct", "snomed"),
    ("http://loinc.org", "loinc"),
    ("http://www.nlm.nih.gov/research/umls/rxnorm", "rxnorm"),
    ("http://hl7.org/fhir/sid/cvx", "cvx"),
)


def _fhir_pick_code(coded) -> tuple[str, str, str]:
    """-> (code, system, display) from a FHIR CodeableConcept, by shape."""
    if not isinstance(coded, dict):
        return "", "none", ""
    codings = coded.get("coding") or []
    if not isinstance(codings, list):
        codings = []
    for c in codings[:FHIR_MAX_CODES]:
        if not isinstance(c, dict):
            continue
        code = str(c.get("code") or "").strip()
        uri = str(c.get("system") or "").strip()
        sysname = "local"
        for prefix, name in _FHIR_SYS:
            if uri.startswith(prefix):
                sysname = name
                break
        try:
            good, sysname = check_code(code, sysname)
        except BadParam:
            continue
        # A coding without its own display falls back to the concept's
        # plain text, so a coded vaccine reads "Flu shot", not "140".
        disp = str(c.get("display") or coded.get("text") or "").strip()
        return good, sysname, disp[:DISPLAY_MAX]
    text = str(coded.get("text") or "").strip()[:DISPLAY_MAX]
    return "", "none", text


def _fhir_text(res: dict, *paths: str) -> str:
    for p in paths:
        node = res
        ok = True
        for part in p.split("."):
            if isinstance(node, list):  # FHIR repeats (name, reaction, ...)
                node = node[0] if node else None
            if not isinstance(node, dict):
                ok = False
                break
            node = node.get(part)
        if ok and isinstance(node, list):
            node = node[0] if node else None
        if isinstance(node, str) and node.strip():
            return node.strip()[:DISPLAY_MAX]
        if isinstance(node, list) and node and isinstance(node[0], str):
            return node[0].strip()[:DISPLAY_MAX]
    return ""


def _fhir_first_coding_status(res: dict, *fields: str) -> str:
    for f in fields:
        node = res.get(f)
        if not isinstance(node, dict):
            continue
        cod = node.get("coding")
        if isinstance(cod, list) and cod and isinstance(cod[0], dict):
            s = str(cod[0].get("code") or "").strip().lower()
            if s:
                return s
        s = str(node.get("text") or "").strip().lower()
        if s:
            return s
    return ""


def _fhir_excluded_status(status) -> bool:
    """A negative verification is not a clinical status, even with an active code."""
    if isinstance(status, dict):
        values = [status.get('text'), status.get('code')]
        codings = status.get('coding')
        if isinstance(codings, list):
            values.extend(c.get('code') for c in codings if isinstance(c, dict))
    else:
        values = [status]
    return any(isinstance(v, str) and re.sub(r'[\s_-]+', '-', v.strip().lower()) in
               {'entered-in-error', 'erroneous', 'refuted'} for v in values)


def parse_fhir_entry(res: dict, *, report: dict | None = None) -> dict | None:
    """One FHIR resource -> item dict, or None (not a supported type)."""
    rtype = res.get("resourceType")
    kind = _FHIR_KIND.get(rtype)
    if kind is None:
        return None

    # The original stays in custody. parse_fhir_bundle counts excluded rows
    # as skipped, before deduplication, so a valid counterpart survives.
    if kind in ("problem", "allergy") and any(
        _fhir_excluded_status(res.get(field))
        for field in ("verificationStatus", "clinicalStatus")
    ):
        if report is not None:
            report["excluded_verification"] = report.get("excluded_verification", 0) + 1
        return None

    if kind == "problem":  # Condition
        code, system, display = _fhir_pick_code(res.get("code"))
        status = _fhir_status_norm(
            kind, _fhir_first_coding_status(res, "clinicalStatus")
            or _fhir_text(res, "verificationStatus.text").lower())
        eff = (res.get("onsetDateTime") or res.get("onsetPeriod.start")
               or res.get("recordedDate"))
        extra = {
            k: v for k, v in {
                "category": _fhir_text(res, "category.text"),
                "severity": _fhir_text(res, "severity.text"),
                "note": _fhir_text(res, "note.text"),
            }.items() if v
        }
    elif kind == "allergy":  # AllergyIntolerance
        code, system, display = _fhir_pick_code(res.get("code")
                                                or res.get("substance"))
        status = _fhir_status_norm(
            kind, _fhir_first_coding_status(res, "clinicalStatus")
            or _fhir_text(res, "verificationStatus.text").lower())
        eff = res.get("onsetDateTime") or res.get("recordedDate")
        extra = {
            k: v for k, v in {
                "criticality": str(res.get("criticality") or ""),
                "category": ",".join(res.get("category"))
                if isinstance(res.get("category"), list) else "",
                "reaction": _fhir_text(res, "reaction.manifestation.text"),
            }.items() if v
        }
    elif kind == "immunization":  # Immunization
        code, system, display = _fhir_pick_code(res.get("vaccineCode"))
        status = _fhir_status_norm(
            kind, str(res.get("status") or "").strip().lower())
        eff = res.get("occurrenceDateTime")
        extra = {
            k: v for k, v in {
                "lot": str(res.get("lotNumber") or ""),
                "manufacturer": _fhir_text(res, "manufacturer.display"),
                "site": _fhir_text(res, "site.text"),
                "route": _fhir_text(res, "route.text"),
            }.items() if v
        }
    else:  # Procedure
        code, system, display = _fhir_pick_code(res.get("code"))
        status = _fhir_status_norm(
            kind, str(res.get("status") or "").strip().lower())
        eff = res.get("performedDateTime") or res.get("performedPeriod.start")
        extra = {
            k: v for k, v in {
                "body_site": _fhir_text(res, "bodySite.text"),
                "note": _fhir_text(res, "note.text"),
            }.items() if v
        }

    if not display and not code:
        return None  # nothing identifiable to register
    raw_eff = eff
    try:
        eff = check_dt(eff, field="effective_dt")
    except BadParam:
        # keep the item; drop the malformed date, keep the raw text encrypted
        extra["raw_effective_dt"] = str(raw_eff or "")[:64]
        eff = None
    value = extra or None
    if value is not None:
        try:
            value = check_value(value)
        except BadParam:
            value = None
    return {
        "kind": kind,
        "code": code,
        "code_system": system,
        "display": display or code,
        "status": status,
        "effective_dt": eff,
        "value": value,
        "source": "fhir_import",
    }


def _fhir_status_norm(kind: str, raw: str) -> str:
    allowed = STATUSES[kind]
    s = (raw or "").strip().lower().replace("_", "-")
    if s in allowed:
        return s
    aliases = {"refuted": "resolved", "erroneous": "entered-in-error",
               "in-progress": "in-progress", "finished": "completed",
               "aborted": "aborted"}
    s = aliases.get(s, allowed[0])
    return s if s in allowed else allowed[0]


def parse_fhir_bundle(bundle) -> tuple[list[dict], dict]:
    """Parse a FHIR-ish bundle -> (items, report).

    Only Patient/Condition/AllergyIntolerance/Immunization/Procedure
    resources are read; Patient is used solely to fingerprint the subject
    (stored encrypted in the document custody record). Every unsupported,
    malformed or duplicate entry is skipped and counted — parse never
    throws on bad entries.
    """
    if not isinstance(bundle, dict):
        raise BadParam("bundle must be a JSON object")
    entries = bundle.get("entry")
    if entries is None and isinstance(bundle.get("resourceType"), str):
        # a single resource was pasted — wrap it
        entries = [{"resource": bundle}]
    if not isinstance(entries, list):
        raise BadParam("bundle.entry must be a list")
    if len(entries) > FHIR_MAX_ENTRIES:
        raise BadParam(f"bundle has > {FHIR_MAX_ENTRIES} entries")
    items: list[dict] = []
    seen: set[tuple] = set()
    report = {"entries": len(entries), "created": 0, "skipped": 0,
              "excluded_verification": 0, "skipped_kinds": {}, "patient": None, "supported": 0,
              "duplicates": 0}
    for ent in entries:
        res = ent.get("resource") if isinstance(ent, dict) else None
        if not isinstance(res, dict):
            report["skipped"] += 1
            continue
        rtype = res.get("resourceType")
        if rtype == "Patient":
            report["patient"] = {
                "id": str(res.get("id") or "")[:64],
                "name": _fhir_text(res, "name.text")
                or _fhir_text(res, "name.family"),
                "birth_date": str(res.get("birthDate") or "")[:10],
            }
            continue
        if rtype not in _FHIR_KIND:
            report["skipped"] += 1
            report["skipped_kinds"][rtype] = (
                report["skipped_kinds"].get(rtype, 0) + 1)
            continue
        try:
            item = parse_fhir_entry(res, report=report)
        except Exception:  # noqa: BLE001 — parse never throws on entries
            item = None
        if item is None:
            report["skipped"] += 1
            report["skipped_kinds"][rtype] = (
                report["skipped_kinds"].get(rtype, 0) + 1)
            continue
        report["supported"] += 1
        key = item_key(item)
        if key in seen:
            report["duplicates"] += 1
            continue
        seen.add(key)
        items.append(item)
    report["created"] = len(items)
    return items, report


def fhir_bundle_for(items: list[dict], patient_ref: str = "synthetic") -> dict:
    """Minimal FHIR-ish R4 bundle for export (round-trip of what we store)."""
    out = []
    for it in items:
        base = {
            "problem": ("Condition", "code"),
            "allergy": ("AllergyIntolerance", "code"),
            "immunization": ("Immunization", "vaccineCode"),
            "procedure": ("Procedure", "code"),
        }[it["kind"]]
        res: dict = {"resourceType": base[0],
                     "id": it["id"]}
        if it["kind"] not in ("problem", "allergy"):
            # A Condition and an AllergyIntolerance have no `status` in FHIR:
            # theirs is clinicalStatus (below), which BALM's import reads.
            res["status"] = it["status"]
        if it["code"]:
            res[base[1]] = {"coding": [{
                "system": {"snomed": "http://snomed.info/sct",
                           "loinc": "http://loinc.org",
                           "rxnorm": ("http://www.nlm.nih.gov/research/"
                                      "umls/rxnorm"),
                           "cvx": "http://hl7.org/fhir/sid/cvx",
                           }.get(it["code_system"], "urn:balm:local"),
                "code": it["code"],
                "display": it["display"]}]}
        else:
            res[base[1]] = {"text": it["display"]}
        if it["kind"] == "problem":
            res["clinicalStatus"] = {"coding": [{
                "system": "http://terminology.hl7.org/CodeSystem/"
                          "condition-clinical",
                "code": it["status"]}]}
            field = "onsetDateTime"
        elif it["kind"] == "allergy":
            res["clinicalStatus"] = {"coding": [{
                "system": "http://terminology.hl7.org/CodeSystem/"
                          "allergyintolerance-clinical",
                "code": it["status"]}]}
            field = "onsetDateTime"
        elif it["kind"] == "immunization":
            field = "occurrenceDateTime"
        else:
            field = "performedDateTime"
        if it["effective_dt"]:
            res[field] = it["effective_dt"]
        if it.get("value"):
            res["note"] = [{"text": json.dumps(it["value"],
                                                ensure_ascii=True)}]
        out.append({"resource": res})
    return {"resourceType": "Bundle", "type": "collection",
            "entry": out, "patient_ref": patient_ref}


# ------------------------------------------------------------------ store
def _new_id() -> str:
    return secrets.token_hex(8)


class Store:
    """All records storage for ONE member (user_id binds ownership)."""

    def __init__(self, user_id: str, con, ukey):
        self.uid = user_id
        self.con = con
        self.ukey = ukey

    # ---- AADs bind each row to its owner
    def _aad_item(self, iid: str) -> str:
        return f"records_item:{iid}:{self.uid}"

    def _aad_doc(self, did: str) -> str:
        return f"records_doc:{did}:{self.uid}"

    # ---- documents (custody)
    def add_document(self, *, blob_id: str, doc_kind: str, mime: str,
                     size: int, sha256: str, filename: str, label: str = "",
                     entered_by: str = "", import_report: dict | None = None,
                     read: dict | None = None, text_state: str = "queued",
                     text_reason: str = "") -> dict:
        """`text_state`: "queued" (its text is read next, without a model) or
        "could_not_read" with `text_reason` for a file nothing here can open."""
        if doc_kind not in DOC_KINDS:
            raise BadParam("doc_kind must be one of " + ", ".join(DOC_KINDS))
        if text_state not in ("queued", "could_not_read"):
            raise BadParam("text_state must be queued or could_not_read")
        did = _new_id()
        now = db_mod.now_iso()
        meta = {"filename": (filename or "")[:256], "label": check_label(label),
                "sha256": (sha256 or "")[:64], "ocr_status": "none",
                "ocr_job_id": "", "entered_by_name": (entered_by or "")[:120],
                "import_report": import_report or None,
                "read": check_read(read), "links": [], "proposals": [],
                "text_blob": "", "text_chars": 0,
                "textread": (check_text_info({"state": "could_not_read", "reason": text_reason,
                                              "by": "store", "at": now})
                             if text_state == "could_not_read" else {})}
        blob = self.ukey.seal_json(meta, self._aad_doc(did))
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            self.con.execute(
                "INSERT INTO records_documents(id, user_id, blob_id,"
                " doc_kind, mime, size, meta_enc, created, updated, text_state)"
                " VALUES(?,?,?,?,?,?,?,?,?,?)",
                (did, self.uid, blob_id, doc_kind, (mime or "")[:128],
                 int(size), blob, now, now, text_state),
            )
        return self.get_document(did)

    def _doc_row(self, did: str):
        return self.con.execute(
            "SELECT * FROM records_documents WHERE id=? AND user_id=?",
            (did, self.uid),
        ).fetchone()

    def _open_meta(self, row) -> dict:
        return self.ukey.open_json(row["meta_enc"], self._aad_doc(row["id"]))

    def _mutate_doc(self, did: str, change) -> None:
        """Re-read one document's sealed meta inside a write transaction, let
        `change(meta)` edit it, and seal it again: two requests changing the
        same document never lose each other's work. When `change` returns a
        text_state, the plain queue column is set to it in the same write."""
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            row = self._doc_row(did)
            if row is None:
                raise NotFound("no such document")
            meta = self._open_meta(row)
            state = change(meta)
            if state is None:
                state = row["text_state"]
            elif state not in TEXT_STATES:
                raise BadParam("unknown text_state")
            c = self.con.execute(
                "UPDATE records_documents SET meta_enc=?, updated=?, text_state=?"
                " WHERE id=? AND user_id=?",
                (self.ukey.seal_json(meta, self._aad_doc(did)),
                 db_mod.now_iso(), state, did, self.uid),
            )
            if c.rowcount != 1:
                raise NotFound("no such document")

    def _decrypt_doc(self, row) -> dict:
        obj = self._open_meta(row)
        text_blob = obj.get("text_blob") or ""
        text_chars = int(obj.get("text_chars") or 0)
        return {
            "text_state": row["text_state"],
            "text_info": check_text_info(obj.get("textread")),
            "read_state": read_state_code(row["text_state"], text_blob, text_chars),
            "id": row["id"], "blob_id": row["blob_id"],
            "doc_kind": row["doc_kind"], "mime": row["mime"],
            "size": row["size"], "received_at": row["created"],
            "created": row["created"], "updated": row["updated"],
            "filename": obj.get("filename", ""),
            "label": obj.get("label", ""),
            "sha256": obj.get("sha256", ""),
            "ocr_status": obj.get("ocr_status", "none"),
            "ocr_job_id": obj.get("ocr_job_id", ""),
            "entered_by_name": obj.get("entered_by_name", ""),
            "import_report": obj.get("import_report"),
            "read": obj.get("read") or None,
            "links": obj.get("links") or [],
            "text_blob": obj.get("text_blob") or "",
            "text_chars": int(obj.get("text_chars") or 0),
            "to_check": sum(1 for p in obj.get("proposals") or []
                            if p.get("status") == "pending"),
        }

    def get_document(self, did: str) -> dict:
        row = self._doc_row(did)
        if row is None:
            raise NotFound("no such document")
        return self._decrypt_doc(row)

    def list_documents(self) -> list[dict]:
        rows = self.con.execute(
            "SELECT * FROM records_documents WHERE user_id=?"
            " ORDER BY created DESC, id DESC LIMIT ?",
            (self.uid, LIST_CAP),
        ).fetchall()
        return [self._decrypt_doc(r) for r in rows]

    def update_document_meta(self, did: str, **changes) -> dict:
        """Change the sealed meta: label, ocr_status, ocr_job_id, read (what
        was understood: merged key by key), links (replaced), text_blob and
        text_chars (where the extracted text is kept)."""
        if "label" in changes:
            changes["label"] = check_label(changes["label"])
        links = check_links(changes["links"]) if changes.get("links") is not None else None

        def change(meta: dict) -> None:
            for k in ("label", "ocr_status", "ocr_job_id"):
                if k in changes and changes[k] is not None:
                    meta[k] = changes[k]
            if changes.get("read") is not None:
                meta["read"] = check_read({**(meta.get("read") or {}), **changes["read"]})
            if links is not None:
                meta["links"] = links
            if "text_blob" in changes:
                meta["text_blob"] = str(changes["text_blob"] or "")[:64]
                meta["text_chars"] = int(changes.get("text_chars") or 0)
                return "text_read" if meta["text_blob"] and meta["text_chars"] > 0 else "no_text"
            return None

        self._mutate_doc(did, change)
        return self.get_document(did)

    def swap_text_blob(self, did: str, blob_id: str, chars: int, *,
                       info: dict | None = None) -> str:
        """Point the document at the blob that holds its extracted text and
        return the id of the one it pointed at before ("" when none), in one
        transaction, so two readings of one document never orphan a blob.
        The document's text state follows in the same write: text_read when
        there is text; otherwise `info["state"]` (no_text or could_not_read,
        no_text when not given). `info` is how it was read (check_text_info)."""
        before = [""]

        def change(meta: dict) -> str:
            before[0] = str(meta.get("text_blob") or "")
            meta["text_blob"] = str(blob_id or "")[:64]
            meta["text_chars"] = int(chars or 0)
            given = dict(info or {})
            if meta["text_blob"] and meta["text_chars"] > 0:
                state = "text_read"
            else:
                state = given.get("state") if given.get("state") in ("no_text", "could_not_read") else "no_text"
            meta["textread"] = check_text_info({**given, "state": state, "chars": meta["text_chars"],
                                                "at": given.get("at") or db_mod.now_iso()})
            return state

        self._mutate_doc(did, change)
        return before[0]

    # ---- the text queue (balm.lanes.records.textread)
    def set_text_state(self, did: str, state: str, info: dict | None = None) -> None:
        """Set where a document's text stands without touching its text:
        queued, held, no_text or could_not_read (text_read is set only by
        swap_text_blob, together with the text)."""
        if state not in ("queued", "held", "no_text", "could_not_read"):
            raise BadParam("unknown text_state")

        def change(meta: dict) -> str:
            if meta.get("text_blob") and int(meta.get("text_chars") or 0) > 0:
                return "text_read"  # it has text: nothing here takes that away
            if info is not None:
                final = state if state in READ_STATES else "reading"
                meta["textread"] = check_text_info({**info, "state": final,
                                                    "at": info.get("at") or db_mod.now_iso()})
            return state

        self._mutate_doc(did, change)

    def adopt_text(self, did: str, info: dict) -> bool:
        """A document that already has text (it was read before text states
        existed): record how it was read and mark it text_read. False, and
        nothing written, when it has no text."""
        had = [False]

        def change(meta: dict):
            if not (meta.get("text_blob") and int(meta.get("text_chars") or 0) > 0):
                return None
            had[0] = True
            meta["textread"] = check_text_info({**info, "state": "text_read",
                                                "chars": int(meta.get("text_chars") or 0),
                                                "at": info.get("at") or db_mod.now_iso()})
            return "text_read"

        self._mutate_doc(did, change)
        return had[0]

    def note_text_try(self, did: str) -> int:
        """Count one attempt to read a document's text, before it is opened,
        and return how many there have been: a file that stops the server
        while it is being read is not opened a third time."""
        tries = [0]

        def change(meta: dict) -> None:
            info = check_text_info(meta.get("textread"))
            info["tries"] += 1
            tries[0] = info["tries"]
            meta["textread"] = info

        self._mutate_doc(did, change)
        return tries[0]

    def next_unread(self, skip=()) -> str | None:
        """The oldest document of this person whose text is waiting to be read."""
        rows = self.con.execute(
            "SELECT id FROM records_documents WHERE user_id=? AND text_state IN ('', 'queued')"
            " ORDER BY created, id LIMIT ?", (self.uid, len(tuple(skip)) + 1)).fetchall()
        for row in rows:
            if row["id"] not in skip:
                return row["id"]
        return None

    def release_waiting(self, *, hold: bool = False) -> int:
        """Queue every document that was never looked at (and, unless `hold`,
        every held one); with `hold`, park the waiting ones instead (the person
        has storing switched off). Returns how many are waiting afterwards."""
        with db_mod.tx(self.con):
            if hold:
                self.con.execute(
                    "UPDATE records_documents SET text_state='held' WHERE user_id=?"
                    " AND text_state IN ('', 'queued')", (self.uid,))
            else:
                self.con.execute(
                    "UPDATE records_documents SET text_state='queued' WHERE user_id=?"
                    " AND text_state IN ('', 'held')", (self.uid,))
        return self.con.execute(
            "SELECT COUNT(*) AS n FROM records_documents WHERE user_id=?"
            " AND text_state IN ('', 'queued', 'held')", (self.uid,)).fetchone()["n"]

    def delete_document(self, did: str) -> list[str]:
        """Delete one document row. -> the ids of the stored files it pointed
        at (the file and the text read from it), read in the same write as the
        delete: a text reading that finished a moment before is not missed."""
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            row = self._doc_row(did)
            if row is None:
                raise NotFound("no such document")
            meta = self._open_meta(row)
            blobs = [b for b in (str(row["blob_id"] or ""), str(meta.get("text_blob") or "")) if b]
            cur = self.con.execute(
                "UPDATE records_items SET document_id=NULL"
                " WHERE document_id=? AND user_id=?",
                (did, self.uid),
            )
            # what was understood and proposed from the document lives in its
            # sealed meta and goes with the row; entries the person already
            # confirmed stay in the list (unlinked above)
            del_ = self.con.execute(
                "DELETE FROM records_documents WHERE id=? AND user_id=?",
                (did, self.uid),
            )
            if del_.rowcount != 1:
                raise NotFound("no such document")
            assert cur is not None  # items unlinked above
        return blobs

    # ---- items
    def create_item(self, spec: dict, *, document_id: str | None = None,
                    entered_by: str = "",
                    entered_by_name: str = "",
                    read_from_document: bool = False) -> dict:
        """`read_from_document`: the entry was read from `document_id` by BALM
        and confirmed by the person; it is stored with source "upload"."""
        kind = check_kind(spec.get("kind"))
        code, system = check_code(spec.get("code"),
                                  spec.get("code_system") or "none")
        display = check_display(spec.get("display"))
        status = check_status(spec.get("status"), kind)
        eff = check_dt(spec.get("effective_dt"))
        value = check_value(spec.get("value"))
        source = check_source(spec.get("source") or "manual")
        if source == "upload" and not (read_from_document and document_id):
            source = "manual"  # uploads create documents; items stay manual
        if document_id is not None and self._doc_row(document_id) is None:
            raise NotFound("no such document")
        iid = _new_id()
        now = db_mod.now_iso()
        payload = {"display": display, "value": value,
                   "entered_by_name": (entered_by_name
                                       or entered_by or "")[:120]}
        blob = self.ukey.seal_json(payload, self._aad_item(iid))
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            self.con.execute(
                "INSERT INTO records_items(id, user_id, kind, code,"
                " code_system, status, effective_dt, source, document_id,"
                " entered_by, payload_enc, facts_enc, created, updated)"
                " VALUES(?,?,?,'','none','',NULL,?,?,?,?,?,?,?)",
                (iid, self.uid, kind, source, document_id,
                 (entered_by or self.uid)[:64], blob,
                 self._seal_facts(iid, code, system, status, eff), now, now),
            )
        return self.get(iid)

    # ---- sealed facts (code / code_system / status / effective_dt columns
    # stay empty: security review H5)
    def _seal_facts(self, iid: str, code: str, system: str, status: str,
                    eff) -> bytes:
        return atrest.seal(self.ukey, "records", "items", self.uid, iid,
                           {"code": code, "code_system": system,
                            "status": status, "effective_dt": eff})

    def _decrypt_item(self, row) -> dict:
        obj = self.ukey.open_json(row["payload_enc"],
                                  self._aad_item(row["id"]))
        facts = atrest.open_facts(self.ukey, "records", "items", self.uid,
                                  row["id"], row["facts_enc"])
        return {
            "id": row["id"], "kind": row["kind"], "code": facts["code"],
            "code_system": facts["code_system"], "status": facts["status"],
            "effective_dt": facts["effective_dt"], "source": row["source"],
            "document_id": row["document_id"], "entered_by": row["entered_by"],
            "display": obj.get("display", ""),
            "value": obj.get("value"),
            "entered_by_name": obj.get("entered_by_name", ""),
            "created": row["created"], "updated": row["updated"],
        }

    def _get_row(self, iid: str):
        return self.con.execute(
            "SELECT * FROM records_items WHERE id=? AND user_id=?",
            (iid, self.uid),
        ).fetchone()

    def get(self, iid: str) -> dict:
        row = self._get_row(iid)
        if row is None:
            raise NotFound("no such record item")
        return self._decrypt_item(row)

    def list(self, *, kind: str | None = None, status: str | None = None,
             document_id: str | None = None, q: str | None = None) -> list[dict]:
        if kind is not None:
            check_kind(kind)
        sql = "SELECT * FROM records_items WHERE user_id=?"
        args: list = [self.uid]
        if kind:
            sql += " AND kind=?"
            args.append(kind)
        if document_id:
            sql += " AND document_id=?"
            args.append(document_id)
        rows = self.con.execute(sql, args).fetchall()
        items = [self._decrypt_item(r) for r in rows]
        # status and date are sealed: filter and order after opening, as
        #   AND status=? ORDER BY COALESCE(effective_dt, created) DESC, id DESC
        # LIMIT did when they were plain columns
        if status:
            items = [it for it in items if it["status"] == status]
        items = atrest.ordered(
            items,
            (lambda it: it["effective_dt"] if it["effective_dt"] is not None
             else it["created"], "desc"),
            (lambda it: it["id"], "desc"))[:LIST_CAP]
        needle = (q or "").strip().lower()
        if needle:
            if len(needle) > 300:
                raise BadParam("filter too long")
            out = []
            for it in items:
                hay = " ".join([it["display"], it["code"],
                                json.dumps(it.get("value") or {},
                                           ensure_ascii=True)]).lower()
                if needle in hay:
                    out.append(it)
            items = out
        return items

    def update(self, iid: str, changes: dict) -> dict:
        cur = self.get(iid)  # ownership + 404
        spec = {"kind": cur["kind"], "code": cur["code"],
                "code_system": cur["code_system"],
                "display": cur["display"], "status": cur["status"],
                "effective_dt": cur["effective_dt"], "value": cur["value"]}
        for k in ("code", "code_system", "display", "status",
                  "effective_dt", "value"):
            if k in changes:
                spec[k] = changes[k]
        kind = check_kind(spec["kind"])
        code, system = check_code(spec["code"], spec["code_system"])
        display = check_display(spec["display"])
        status = check_status(spec["status"], kind)
        eff = check_dt(spec["effective_dt"])
        value = check_value(spec["value"])
        document_id = cur["document_id"]
        if "document_id" in changes:
            document_id = changes["document_id"]
            if document_id is not None and self._doc_row(document_id) is None:
                raise NotFound("no such document")
        payload = {"display": display, "value": value,
                   "entered_by_name": cur["entered_by_name"]}
        blob = self.ukey.seal_json(payload, self._aad_item(iid))
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            c = self.con.execute(
                "UPDATE records_items SET facts_enc=?, document_id=?,"
                " payload_enc=?, updated=? WHERE id=? AND user_id=?",
                (self._seal_facts(iid, code, system, status, eff),
                 document_id, blob, db_mod.now_iso(), iid, self.uid),
            )
            if c.rowcount != 1:
                raise NotFound("no such record item")
        return self.get(iid)

    def delete(self, iid: str) -> None:
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            cur = self.con.execute(
                "DELETE FROM records_items WHERE id=? AND user_id=?",
                (iid, self.uid),
            )
            if cur.rowcount != 1:
                raise NotFound("no such record item")

    # ---- proposals: entries BALM read from a document, for the person to check
    def add_proposals(self, did: str, proposals: list[dict]) -> list[dict]:
        """Queue proposed entries on one document. Never creates a record."""
        specs = [check_proposal(p) for p in proposals]
        now = db_mod.now_iso()
        added: list[str] = []

        def change(meta: dict) -> None:
            have = meta.get("proposals") or []
            for spec in specs:
                if len(have) >= PROPOSALS_PER_DOC:
                    break
                pid = f"{did}p{secrets.token_hex(4)}"
                have.append({"id": pid, "target": spec["target"],
                             "kind": spec["kind"], "status": "pending",
                             "created": now, "updated": now,
                             **spec["payload"], "result": None})
                added.append(pid)
            meta["proposals"] = have

        self._mutate_doc(did, change)
        return [self.get_proposal(pid) for pid in added]

    @staticmethod
    def _proposal_view(did: str, p: dict) -> dict:
        return {
            "id": p.get("id"), "document_id": did,
            "target": p.get("target"), "kind": p.get("kind"),
            "status": proposal_state(p), "created": p.get("created"),
            "updated": p.get("updated"),
            "display": p.get("display", ""),
            "item_status": p.get("item_status"),
            "effective_dt": p.get("effective_dt"),
            "value": p.get("value"),
            "code": p.get("code", ""),
            "code_system": p.get("code_system", "none"),
            "quote": p.get("quote", ""),
            "page": p.get("page"),
            "source": p.get("source", "rule"),
            "where": p.get("where", ""),
            "extra": p.get("extra") or None,
            "result": p.get("result") or None,
        }

    def get_proposal(self, pid: str) -> dict:
        """A proposal's id starts with its document's id, so the document row
        (and with it the ownership check) is found without a scan."""
        did = str(pid or "").split("p", 1)[0]
        row = self._doc_row(did) if did else None
        if row is None:
            raise NotFound("no such proposal")
        for p in self._open_meta(row).get("proposals") or []:
            if p.get("id") == pid:
                return self._proposal_view(did, p)
        raise NotFound("no such proposal")

    def list_proposals(self, *, document_id: str | None = None,
                       status: str | None = None) -> list[dict]:
        if status is not None and status not in PROPOSAL_STATES:
            raise BadParam("status must be one of " + ", ".join(PROPOSAL_STATES))
        if document_id:
            row = self._doc_row(document_id)
            rows = [row] if row is not None else []
        else:
            rows = self.con.execute(
                "SELECT * FROM records_documents WHERE user_id=?"
                " ORDER BY created, id LIMIT ?", (self.uid, LIST_CAP),
            ).fetchall()
        out = []
        for row in rows:
            for p in self._open_meta(row).get("proposals") or []:
                if status is None or proposal_state(p) == status:
                    out.append(self._proposal_view(row["id"], p))
        return out

    def pending_count(self) -> int:
        return len(self.list_proposals(status="pending"))

    def answered_entries(self, did: str) -> list[tuple[str, str, str]]:
        """(kind, name, date) of each entry of one document the person has
        answered: as they left it, and as BALM read it when they changed it
        ("Change it first")."""
        row = self._doc_row(did)
        out: list[tuple[str, str, str]] = []
        for p in (self._open_meta(row).get("proposals") or []) if row is not None else []:
            if proposal_state(p) == "pending":
                continue
            out.append((str(p.get("kind") or ""), str(p.get("display") or ""), str(p.get("effective_dt") or "")))
            was = p.get("read_as")
            if isinstance(was, dict):
                out.append((str(p.get("kind") or ""), str(was.get("display") or ""),
                            str(was.get("effective_dt") or "")))
        return out

    def claim_proposal(self, pid: str) -> None:
        """Mark a pending proposal as being confirmed, in one write, before
        its record is made: a second confirm is refused, and a new reading of
        the document leaves it in place (clear_pending_proposals)."""
        cur = self.get_proposal(pid)  # ownership + 404

        def change(meta: dict) -> None:
            for p in meta.get("proposals") or []:
                if p.get("id") != pid:
                    continue
                state = proposal_state(p)
                if state == "confirming":
                    raise BadParam("this entry is being added already")
                if state != "pending":
                    raise BadParam("this entry was already " + state)
                p["status"] = "confirming"
                p["claimed_at"] = time.time()
                return
            raise NotFound("no such proposal")

        self._mutate_doc(cur["document_id"], change)

    def release_proposal(self, pid: str) -> None:
        """Give an entry back to the queue when its record could not be made."""
        did = str(pid or "").split("p", 1)[0]

        def change(meta: dict) -> None:
            for p in meta.get("proposals") or []:
                if p.get("id") == pid and p.get("status") == "confirming":
                    p["status"] = "pending"
                    p.pop("claimed_at", None)

        try:
            self._mutate_doc(did, change)
        except NotFound:
            pass  # the document is gone, and its entries with it

    def resolve_proposal(self, pid: str, status: str, *,
                         result: dict | None = None,
                         changes: dict | None = None) -> dict:
        """Mark a pending proposal confirmed or dismissed (one this request
        claimed, confirmed). `changes` are the person's edits (kept with it);
        `result` says which record was made."""
        if status not in ("confirmed", "dismissed"):
            raise BadParam("status must be confirmed or dismissed")
        cur = self.get_proposal(pid)  # ownership + 404

        def change(meta: dict) -> None:
            for p in meta.get("proposals") or []:
                if p.get("id") != pid:
                    continue
                state = proposal_state(p)
                if state == "confirming" and status == "dismissed":
                    raise BadParam("this entry is being added")
                if state not in ("pending", "confirming"):
                    raise BadParam("this entry was already " + state)
                was = {k: p.get(k) for k in ("display", "effective_dt")}
                for k in ("display", "item_status", "effective_dt", "value"):
                    if changes and k in changes:
                        p[k] = changes[k]
                if any(p.get(k) != v for k, v in was.items()):
                    # what BALM read, kept beside the person's correction: the
                    # next reading knows this entry was answered
                    p["read_as"] = was
                p["status"] = status
                p.pop("claimed_at", None)
                p["result"] = result or None
                p["updated"] = db_mod.now_iso()
                return
            raise NotFound("no such proposal")

        self._mutate_doc(cur["document_id"], change)
        return self.get_proposal(pid)

    def clear_pending_proposals(self, did: str) -> int:
        """Drop a document's unanswered proposals (it is being read again).
        Confirmed and dismissed ones stay: they are the person's answers."""
        gone = [0]

        def change(meta: dict) -> None:
            have = meta.get("proposals") or []
            keep = [p for p in have if proposal_state(p) != "pending"]
            gone[0] = len(have) - len(keep)
            meta["proposals"] = keep

        self._mutate_doc(did, change)
        return gone[0]

    def counts(self) -> dict:
        rows = self.con.execute(
            "SELECT kind, COUNT(*) AS n FROM records_items WHERE user_id=?"
            " GROUP BY kind", (self.uid,),
        ).fetchall()
        by_kind = {k: 0 for k in KINDS}
    # plaintext structural aggregates only; last_added needs one decrypt-free
    # pass over created column
        last_added = self.con.execute(
            "SELECT MAX(created) AS m FROM records_items WHERE user_id=?",
            (self.uid,),
        ).fetchone()["m"]
        for r in rows:
            by_kind[r["kind"]] = r["n"]
        docs = self.con.execute(
            "SELECT COUNT(*) AS n FROM records_documents WHERE user_id=?",
            (self.uid,),
        ).fetchone()["n"]
        return {"total": sum(by_kind.values()), "by_kind": by_kind,
                "documents": docs, "last_added": last_added}


# --------------------------------------------------------- export builders
def build_items_json(items: list[dict]) -> bytes:
    """E1 export: deterministic, network-free decrypted dump."""
    out = [{k: it.get(k) for k in
            ("id", "kind", "code", "code_system", "display", "status",
             "effective_dt", "value", "source", "document_id",
             "entered_by", "entered_by_name", "created", "updated")}
           for it in items]
    return json.dumps(out, indent=2, ensure_ascii=True).encode("utf-8")


def text_parts(did: str, text: str) -> list[dict]:
    """A document's text as parts of at most EXPORT_PART_CHARS, cut at line
    ends, each carrying the document id. The swarm's content source and the
    image read take lane exports apart item by item and bound each field, so a
    long text is handed over in parts they can each hold."""
    parts = []
    rest = text.strip()
    while rest:
        if len(rest) <= EXPORT_PART_CHARS:
            piece, rest = rest, ""
        else:
            cut = rest.rfind("\n", EXPORT_PART_CHARS // 2, EXPORT_PART_CHARS)
            if cut < 0:
                cut = rest.rfind(" ", EXPORT_PART_CHARS // 2, EXPORT_PART_CHARS)
            if cut < 0:
                cut = EXPORT_PART_CHARS
            piece, rest = rest[:cut], rest[cut:].lstrip()
        parts.append(piece)
    return [{"document_id": did, "part": f"{n} of {len(parts)}", "text": piece}
            for n, piece in enumerate(parts, 1)]


def build_documents_json(docs: list[dict], texts: dict | None = None) -> bytes:
    """Custody rows; for a document that was read, also what kind of document
    it is, its date, how it was read, its text (`text_parts`) and the entries
    BALM proposed from it with the person's answer to each (`entries_read`,
    whose rows carry no id keys: a proposal is not a record, and the readers
    of this export take anything with an id for one).

    Every row says where the document's text stands: `read_state` (text_read,
    reading, no_text or could_not_read) and `has_text`, which is true exactly
    when the row carries `text_parts`.

      with text     read_how ("text", "ocr", "vision", joined by ", "),
                    text_chars, and read_in_part + read_in_part_note when only
                    part of the document was read;
      without text  read_reason (a fixed code, when there is one),
                    read_state_words (where it stands and what the person can
                    do) and file_details_only (FILE_DETAILS_ONLY). Such a row
                    carries nothing taken from the document's text: no kind of
                    document, no document date, no "read by"."""
    out = []
    for d in docs:
        row = {k: d.get(k) for k in
               ("id", "doc_kind", "mime", "size", "sha256", "received_at",
                "filename", "label", "ocr_status", "ocr_job_id",
                "entered_by_name")}
        read = d.get("read") or {}
        text = (texts or {}).get(d.get("id"))
        state = describe_read_state(d, has_text=bool(text))
        if text and read.get("status") == "read":
            row["kind_of_document"] = read.get("doc_class_words") or read.get("doc_class") or ""
            row["document_date"] = read.get("doc_date") or ""
            row["read_by"] = ", ".join(read.get("methods") or [])
        elif not text:
            if read.get("why_not") and read.get("status") != "read":
                row["not_read_because"] = read["why_not"]
            elif state["read_state"] in ("no_text", "could_not_read"):
                row["not_read_because"] = state["read_state_words"]
        if d.get("links"):
            row["links"] = d["links"]
        row["read_state"] = state["read_state"]
        row["has_text"] = bool(text)
        if text:
            row["read_how"] = ", ".join(state["read_how"])
            row["text_chars"] = len(text)
            if state["read_in_part"]:
                row["read_in_part"] = True
                row["read_in_part_note"] = state["read_in_part_note"]
            row["text_parts"] = text_parts(d["id"], text)
        else:
            if state["read_reason"]:
                row["read_reason"] = state["read_reason"]
            row["read_state_words"] = " ".join(x for x in (state["read_state_words"], state["read_can_do"]) if x)
            row["file_details_only"] = FILE_DETAILS_ONLY
        if d.get("entries_read"):
            row["entries_read"] = d["entries_read"]
        out.append(row)
    return json.dumps(out, indent=2, ensure_ascii=True).encode("utf-8")


def search_texts(docs: list[dict], texts: dict, q: str) -> list[dict]:
    """Documents whose text holds the words asked for, each with up to
    SEARCH_HITS_PER_DOC snippets. Every word must be there; case and spacing
    do not matter. Nothing is indexed: the texts are read as they are, which
    is fine at the size of one person's records."""
    needle = " ".join(str(q or "").lower().split())
    if not (SEARCH_MIN <= len(needle) <= SEARCH_MAX):
        raise BadParam(f"search must be {SEARCH_MIN}..{SEARCH_MAX} characters")
    words = needle.split(" ")
    out = []
    for doc in docs:
        text = texts.get(doc["id"])
        if not text:
            continue
        low = text.lower()
        if not all(w in low for w in words):
            continue
        probe = needle if needle in low else max(words, key=len)
        spots = []
        at = low.find(probe)
        while at >= 0 and len(spots) < SEARCH_HITS_PER_DOC:
            start = max(0, at - 80)
            end = min(len(text), at + len(probe) + 120)
            spots.append({
                "before": " ".join(text[start:at].split()),
                "match": text[at:at + len(probe)],
                "after": " ".join(text[at + len(probe):end].split()),
                "offset": at,
            })
            at = low.find(probe, at + len(probe))
        out.append({"document_id": doc["id"], "filename": doc["filename"],
                    "label": doc["label"], "doc_kind": doc["doc_kind"],
                    "snippets": spots, "count": low.count(probe)})
    return out


def build_fhir_json(items: list[dict]) -> bytes:
    """Existing FHIR-ish collection, including manually entered medications.

    This is a minimal registry export, not a validated full FHIR record. The
    caller supplies no patient identity. Preserve the patient_ref field as null
    rather than inventing one; preserve entry order and exact value JSON.
    """
    bundle = {"resourceType": "Bundle", "type": "collection",
              "entry": [], "patient_ref": None}
    for it in items:
        if it["kind"] == "medication":
            concept = {"text": it["display"]}
            if it["code"]:
                system = {"snomed": "http://snomed.info/sct",
                          "loinc": "http://loinc.org",
                          "rxnorm": "http://www.nlm.nih.gov/research/umls/rxnorm",
                          "cvx": "http://hl7.org/fhir/sid/cvx"}.get(
                              it["code_system"], "urn:balm:local")
                concept = {"coding": [{"system": system, "code": it["code"],
                                       "display": it["display"]}]}
            res = {"resourceType": "MedicationStatement", "id": it["id"],
                   "status": it["status"], "medicationCodeableConcept": concept}
            if it["effective_dt"]:
                res["effectiveDateTime"] = it["effective_dt"]
            if it.get("value"):
                res["note"] = [{"text": json.dumps(it["value"], ensure_ascii=True)}]
        else:
            res = fhir_bundle_for([it])["entry"][0]["resource"]
        provenance = {key: it.get(key) for key in
                      ("source", "document_id", "entered_by", "entered_by_name",
                       "created", "updated")}
        res.setdefault("note", []).append({"text": json.dumps(provenance, ensure_ascii=True)})
        bundle["entry"].append({"resource": res})
    return json.dumps(bundle, indent=2, ensure_ascii=True).encode("utf-8")


MIGRATIONS: list[tuple[int, str]] = [
    (1, """
     CREATE TABLE records_documents(
       id TEXT PRIMARY KEY,
       user_id TEXT NOT NULL,
       blob_id TEXT NOT NULL,
       doc_kind TEXT NOT NULL,
       mime TEXT NOT NULL DEFAULT '',
       size INTEGER NOT NULL DEFAULT 0,
       meta_enc BLOB NOT NULL,
       created TEXT NOT NULL,
       updated TEXT NOT NULL)"""),
    (2, """
     CREATE TABLE records_items(
       id TEXT PRIMARY KEY,
       user_id TEXT NOT NULL,
       kind TEXT NOT NULL,
       code TEXT NOT NULL DEFAULT '',
       code_system TEXT NOT NULL DEFAULT 'none',
       status TEXT NOT NULL,
       effective_dt TEXT,
       source TEXT NOT NULL DEFAULT 'manual',
       document_id TEXT REFERENCES records_documents(id) ON DELETE SET NULL,
       entered_by TEXT NOT NULL DEFAULT '',
       payload_enc BLOB NOT NULL,
       created TEXT NOT NULL,
       updated TEXT NOT NULL,
       CHECK (kind IN ('problem','allergy','medication','immunization',
                       'procedure')),
       CHECK (source IN ('manual','fhir_import','upload')))"""),
    (3, """
     CREATE INDEX records_items_by_kind ON records_items(user_id, kind,
     effective_dt)"""),
    (4, """
     CREATE INDEX records_items_by_doc ON records_items(user_id, document_id)"""),
    (5, """
     CREATE INDEX records_documents_by_user ON records_documents(user_id,
     created)"""),
    # Security review H5 (2026-11-10): an entry's code, code system, clinical
    # status and date are sealed (facts_enc). The plain columns stay, always
    # empty; the triggers refuse a write that fills them or leaves the sealed
    # column out. Rows from before are converted at start-up
    # (migrate_at_rest), which is the one UPDATE these triggers let through
    # for an old row.
    (6, """
     ALTER TABLE records_items ADD COLUMN facts_enc BLOB;
     CREATE TRIGGER records_sealed_items_insert BEFORE INSERT ON records_items
     WHEN NEW.facts_enc IS NULL OR NEW.code<>'' OR NEW.code_system<>'none'
       OR NEW.status<>'' OR NEW.effective_dt IS NOT NULL
     BEGIN SELECT RAISE(ABORT, 'records_sealed_required'); END;
     CREATE TRIGGER records_sealed_items_update BEFORE UPDATE ON records_items
     WHEN NEW.facts_enc IS NULL OR NEW.code<>'' OR NEW.code_system<>'none'
       OR NEW.status<>'' OR NEW.effective_dt IS NOT NULL
     BEGIN SELECT RAISE(ABORT, 'records_sealed_required'); END;
     """),
    # Text is read when a document is stored (2026-11-10). text_state is the
    # work queue for it: a fixed code and nothing about the document. Rows
    # from before get '' (not looked at yet) and are queued at start-up.
    (7, """
     ALTER TABLE records_documents ADD COLUMN text_state TEXT NOT NULL DEFAULT '';
     CREATE INDEX records_documents_by_text_state ON records_documents(text_state, user_id);
     """),
    (8, "CREATE TABLE records_atlas(user_id TEXT PRIMARY KEY, body_enc BLOB NOT NULL)"),
    (9, """
     CREATE TABLE records_atlas_vectors(
        user_id TEXT NOT NULL, item_id TEXT NOT NULL,
        prefix_enc BLOB NOT NULL, full_enc BLOB NOT NULL,
        PRIMARY KEY(user_id,item_id));
     CREATE TRIGGER records_atlas_on_doc_change AFTER UPDATE OF meta_enc ON records_documents
     BEGIN DELETE FROM records_atlas_vectors WHERE user_id=OLD.user_id AND item_id=OLD.id; END;
     CREATE TRIGGER records_atlas_on_doc_delete AFTER DELETE ON records_documents
     BEGIN DELETE FROM records_atlas_vectors WHERE user_id=OLD.user_id AND item_id=OLD.id; END;
     """),
]


# ------------------------------------------------- start-up backfill (H5)
def _convert_item(con, row, ukey) -> None:
    con.execute(
        "UPDATE records_items SET facts_enc=?, code='', code_system='none',"
        " status='', effective_dt=NULL WHERE id=? AND user_id=?",
        (atrest.seal(ukey, "records", "items", row["user_id"], row["id"],
                     {"code": row["code"], "code_system": row["code_system"],
                      "status": row["status"],
                      "effective_dt": row["effective_dt"]}),
         row["id"], row["user_id"]))


AT_REST_STEPS = (
    atrest.Step("records_items", "facts_enc IS NULL", _convert_item),
)


def migrate_at_rest() -> int:
    """Lane start-up hook: seal the facts of entries written before version
    6. Returns how many rows were converted (0 on every later start)."""
    return atrest.backfill("records", AT_REST_STEPS)
