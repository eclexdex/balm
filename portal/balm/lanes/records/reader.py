"""balm.lanes.records.reader — read a stored document into text and proposals.

Job kind "records.read" (started by POST /api/records/documents/{id}/read;
storing a file never starts it: storing starts "records.text", which reads the
text without a model and proposes nothing, see textread.py):

    blob -> balm.core.docread (the text; pages that are pictures go to
    tesseract, and to the vision model only when the person's ai_processing
    consent is on) -> what kind of document it is and its date -> entries
    found by fixed rules -> entries proposed by the chat model (same consent),
    each kept only if its quote is text of the document -> the text, the
    proposals and what was understood are stored, sealed.

Nothing here creates a record: every entry waits in the confirm queue for the
person. The job never fails on a document it cannot open or a model that does
not answer: it stores what happened in plain words.

Model calls of one job run one after another. One document of one person is
opened at a time (person_lock), by this job or by the text job. Pictures
tesseract already read are not recognised again: what it read is kept with the
text, keyed by the picture's digest (`ocr`), and handed back to docread.
"""
from __future__ import annotations

import json
import re
import threading
from contextlib import contextmanager
from datetime import date

from balm.core import ai as ai_mod
from balm.core import audit as audit_mod
from balm.core import consent as consent_mod
from balm.core import db as db_mod
from balm.core import docread
from balm.core.blobs import BlobNotFound

from . import engine
from . import understand as U

JOB_KIND = "records.read"
TEXT_BLOB_KIND = "records_text"   # a document's extracted text, sealed like the document itself
VISION_PURPOSE = "records_read_picture"
VISION_PROMPT = (
    "Copy out all the text in this picture exactly as it is written, line by line, from top to bottom. "
    "Keep every number, unit, name and date exactly as shown, and keep each table row on one line. "
    "Do not add, summarise, correct, translate or explain anything. Where a word cannot be read, write "
    "[unreadable]. If the picture has no text at all, reply with exactly: NO TEXT"
)
# Kinds of document a model is not asked about: Labs reads lab reports with its
# own two readers, a bill records nothing BALM keeps, and an exchange file's
# coded sections are read by rule.
NO_MODEL_CLASSES = ("lab_report", "bill")
MIN_MODEL_CHARS = 40
OCR_KEPT = 80            # recognised pictures remembered with one document's text

# One reading at a time per person, whichever job does it.
_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def person_lock(user_id: str) -> threading.Lock:
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(user_id, threading.Lock())


def text_info(opened, text: str, by: str, *, cut: bool = False) -> dict:
    """How a document's text was read, as codes and counts (engine.check_text_info):
    which ways, how many pages of how many, and whether part was left out."""
    pages = int(opened.page_count or len(opened.pages))
    pages_read = len(opened.pages)
    left_pages = max(0, pages - pages_read)
    left_pictures = int(getattr(opened, "pictures_unread", 0) or 0)
    left_chars = bool(opened.truncated or cut)
    return {"by": by, "methods": list(opened.methods), "chars": len(text), "pages": pages,
            "pages_read": pages_read, "left_pages": left_pages, "left_pictures": left_pictures,
            "left_chars": left_chars,
            "in_part": bool(text.strip()) and bool(left_pages or left_pictures or left_chars)}

_MODALITY_WORDS = (
    (re.compile(r"\b(pet(?:[ /-]ct)?|positron)\b", re.I), ("PT",)),
    (re.compile(r"\b(ct|cat\s+scan|computed\s+tomography)\b", re.I), ("CT",)),
    (re.compile(r"\b(mri|mr|magnetic\s+resonance)\b", re.I), ("MR",)),
    (re.compile(r"\b(x-?rays?|radiographs?|plain\s+films?)\b", re.I), ("CR", "DX", "RF")),
    (re.compile(r"\b(ultrasound|sonogra\w*|echocardiogra\w*)\b", re.I), ("US",)),
    (re.compile(r"\bmammogra\w*\b", re.I), ("MG",)),
    (re.compile(r"\b(nuclear\s+medicine|bone\s+scan)\b", re.I), ("NM",)),
)


def vision_reader(ai, user_id: str):
    """PNG bytes -> the words in the picture, through the vision alias. Handed
    to docread only when the person allows a model to read their records."""
    def read(png: bytes) -> str:
        res = ai.vision(png, VISION_PROMPT, purpose=VISION_PURPOSE, user_id=user_id)
        text = str(res.text or "").strip()
        if text.startswith("```"):
            text = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", text).strip()
        return "" if text.upper().startswith("NO TEXT") else text
    return read


# ------------------------------------------------------------------ imaging
def report_modalities(text: str) -> set[str]:
    """DICOM modality codes named by a report's opening lines."""
    head = text[:800]
    out: set[str] = set()
    for rx, codes in _MODALITY_WORDS:
        if rx.search(head):
            out.update(codes)
    return out


def match_study(studies: list[dict], text: str, day: str | None) -> dict | None:
    """The one imaging study a report is about: the same day (give or take
    one) and the same kind of scan. None when there is no date, no study, or
    more than one study fits."""
    if not day:
        return None
    try:
        report_day = date.fromisoformat(day)
    except ValueError:
        return None
    kinds = report_modalities(text)
    if not kinds:
        return None
    fits = []
    for s in studies:
        try:
            gap = abs((date.fromisoformat(str(s.get("study_date") or "")[:10]) - report_day).days)
        except ValueError:
            continue
        if gap <= 1 and kinds & set(s.get("modalities") or []):
            fits.append((gap, s))
    if not fits:
        return None
    best = min(g for g, _s in fits)
    exact = [s for g, s in fits if g == best]
    return exact[0] if len(exact) == 1 else None


def installed_cards() -> set:
    """The cards this server runs, as the job worker sees them. An entry is
    only proposed for a card that exists to take it."""
    from balm.core import jobs as jobs_mod  # noqa: PLC0415

    lanes = getattr(getattr(getattr(jobs_mod, "_APP", None), "state", None), "lanes", None) or []
    return {getattr(lane, "id", None) for lane in lanes}


def _studies(user_id: str, ukey, cards: set) -> list[dict]:
    """The person's imaging studies, read the way the Imaging page lists them.
    Empty when the Imaging card is not on this server or cannot be read."""
    try:
        if "imaging" not in cards:
            return []
        from balm.lanes.imaging.engine import store as imaging  # noqa: PLC0415
        return list(imaging.list_studies(user_id, ukey))[:500]
    except Exception:  # noqa: BLE001 — no link is proposed; the report is still read
        return []


def study_label(study: dict) -> str:
    desc = " ".join(str(study.get("desc") or "").split())
    kinds = ", ".join(study.get("modalities") or [])
    return (desc or kinds or "imaging study")[:120]


# ------------------------------------------------------------------ the text, kept with the document
class StorageWithdrawn(ValueError):
    """Storage was withdrawn after the request started."""


@contextmanager
def storage_write(store: engine.Store):
    # Same BEGIN IMMEDIATE as set_consent, not a time-of-check-only preflight.
    with db_mod.tx(store.con):
        if not consent_mod.is_allowed(store.uid, "store"):
            raise StorageWithdrawn("consent_required")
        yield


def save_text(store: engine.Store, blobs, user_id: str, doc: dict, text: str, pages: list, *,
              info: dict | None = None, recognised: dict | None = None, publish=None) -> None:
    """Keep the text read from a document as a sealed blob of its own and note
    its id in the document's sealed meta. An earlier reading is replaced, and
    a document deleted while it was being read leaves no text behind.
    `info`: how it was read, and for a document with no text why not
    (engine.check_text_info); the document's text state is set with it.
    `recognised`: what tesseract read of each picture (docread), kept sealed
    with the text so that the next reading does not recognise them again."""
    new_id = ""
    text = engine.no_lone_surrogates(text)  # a character cut in half cannot be stored, nor fail the text
    if text:
        ocr = {k: v for k, v in list((recognised or {}).items())[:OCR_KEPT]
               if isinstance(k, str) and len(k) == 64}
        body = json.dumps({"text": text[:engine.TEXT_MAX_CHARS], "pages": pages[:2000], "ocr": ocr},
                          ensure_ascii=False).encode("utf-8")
    # Reading, extraction and serialization stay outside the writer lock.
    # Publish the file reference, proposals and metadata as one decision.
    with storage_write(store):
        if text:
            new_id = blobs.put(user_id, TEXT_BLOB_KIND, body, mime="application/json").id
        old = store.swap_text_blob(doc["id"], new_id, len(text), info=info)
        if publish is not None:
            publish()
        if old and old != new_id:
            blobs.retire(user_id, old)
    if old and old != new_id:
        blobs.sweep_retired([old])


def load_text(blobs, user_id: str, doc: dict) -> dict | None:
    """{"text", "pages"} read from a document; None when it was not read."""
    if not doc.get("text_blob"):
        return None
    try:
        obj = json.loads(blobs.get(user_id, doc["text_blob"]).decode("utf-8"))
    except (BlobNotFound, ValueError, UnicodeDecodeError):
        return None
    if not isinstance(obj, dict):
        return None
    return {"text": str(obj.get("text") or ""), "pages": obj.get("pages") or [],
            "ocr": obj.get("ocr") if isinstance(obj.get("ocr"), dict) else {}}


def all_texts(blobs, user_id: str, docs: list[dict]) -> dict[str, str]:
    """document id -> its text, for every document that was read."""
    out = {}
    for doc in docs:
        got = load_text(blobs, user_id, doc)
        if got and got["text"]:
            out[doc["id"]] = got["text"]
    return out


# ------------------------------------------------------------------ the read
def _page_of(pages: list, text: str, quote: str) -> int | None:
    """The page a quote sits on (when the document has more than one)."""
    if len(pages) < 2 or not quote:
        return None
    at = text.find(quote)
    if at < 0:
        probe = quote[:40]
        at = text.lower().find(probe.lower())
    if at < 0:
        return None
    for p in pages:
        if p.start <= at <= p.end:
            return p.number
    return None


def _already(store: engine.Store, did: str) -> tuple[set, set]:
    """(entries already on the person's list, entries of this document the
    person already answered), as comparable keys."""
    have = {(it["kind"], U.norm(it["display"])) for it in store.list()}
    answered = {(kind, U.norm(display), day) for kind, display, day in store.answered_entries(did)}
    return have, answered


def _model_pass(ai, user_id: str, text: str, progress) -> dict:
    """Ask the chat model for entries, one part of the document at a time.
    -> {"status": ok | unreadable | failed, "code", "proposals", "dropped",
    "kind", "date", "calls", "parts", "parts_sent"}."""
    parts = U.chunks(text)
    out = {"status": "ok", "code": "", "proposals": [], "dropped": {}, "kind": "", "date": None,
           "calls": 0, "parts": len(parts), "sent_chars": sum(len(p) for p in parts),
           "all_chars": len(text)}
    read_any = False
    for n, part in enumerate(parts, 1):
        progress(55 + int(35 * (n - 1) / max(1, len(parts))),
                 "asking the model" + (f" (part {n} of {len(parts)})" if len(parts) > 1 else ""))
        try:
            res = ai.chat(U.model_messages(part, part=n, parts=len(parts)), role="chat", temperature=0.1,
                          json_mode=True, purpose=U.PURPOSE, user_id=user_id)
        except ai_mod.AIUnavailable as exc:
            out["status"] = "failed" if not read_any else out["status"]
            out["code"] = getattr(exc, "code", "") or "ai_unavailable"
            break
        out["calls"] += 1
        got = U.model_proposals(res.text, part)
        if not got["ok"]:
            if not read_any:
                out["status"] = "unreadable"
            continue
        read_any = True
        out["status"] = "ok"
        out["proposals"] += [{**p, "part": n} for p in got["proposals"]]
        for why, count in got["dropped"].items():
            out["dropped"][why] = out["dropped"].get(why, 0) + count
        if n == 1:
            out["kind"], out["date"] = got["kind"], got["date"]
    out["proposals"] = _one_per_medicine(out["proposals"])
    return out


def _one_per_medicine(proposals: list[dict]) -> list[dict]:
    """A medicine named alike, with the same status, in two parts of one long
    document is one entry, with the earliest date either part gives it (a
    later part that starts mid-story may date a repeated line by its own
    first page)."""
    out: list[dict] = []
    first: dict[tuple, dict] = {}
    for p in proposals:
        key = (U.norm(p["display"]), p.get("status")) if p.get("kind") == "medication" else None
        had = first.get(key) if key else None
        if had is not None and had.get("part") != p.get("part"):
            days = sorted(d for d in (had.get("effective_dt"), p.get("effective_dt")) if d)
            had["effective_dt"] = days[0] if days else None
            continue
        if key:
            first.setdefault(key, p)
        out.append(p)
    for p in out:
        p.pop("part", None)
    return out


def _keep_pages_read_before(opened, kept: dict | None) -> int:
    """A page this reading found no words on keeps the words an earlier
    reading of the same file found there (a page past the vision model's
    page cap, a picture the model failed on): a new reading never leaves the
    stored text with fewer pages that have words. -> how many pages kept
    their earlier words."""
    if not kept or not kept.get("text") or opened.truncated or not opened.pages:
        return 0
    before: dict[int, tuple[str, str]] = {}
    for p in kept.get("pages") or []:
        if not isinstance(p, dict):
            continue
        try:
            n, s, e = int(p.get("n") or 0), int(p.get("start") or 0), int(p.get("end") or 0)
        except (TypeError, ValueError):
            continue
        words = kept["text"][s:e]
        if n > 0 and 0 <= s < e and words.strip():
            before[n] = (words, str(p.get("method") or "text"))
    texts, filled = [], 0
    for page in opened.pages:
        words, method = opened.text[page.start:page.end], page.method
        if not words.strip() and page.number in before:
            (words, method), filled = before[page.number], filled + 1
        texts.append((words.strip(), method if words.strip() else "none"))
    if not filled:
        return 0
    parts, pages, at = [], [], 0
    for n, (words, method) in enumerate(texts, 1):
        start = at + (2 if parts else 0)
        parts.append(words)
        pages.append(docread.Page(n, method, start, start + len(words)))
        at = start + len(words)
    opened.text, opened.pages = "\n\n".join(parts), pages
    opened.pictures_unread = max(0, int(getattr(opened, "pictures_unread", 0) or 0) - filled)
    opened.notes = [f"{filled} page{'s' if filled != 1 else ''} that this reading found no words on kept the text "
                    "BALM had read before."] + opened.notes
    return filled


def read_document(store: engine.Store, blobs, ai, user_id: str, did: str, *, use_ai: bool,
                  progress=lambda _pct, _stage: None, studies: list[dict] | None = None,
                  job_id: str = "", cards: set | None = None, pictures_by_model: bool = False) -> dict:
    """Open one stored document, keep its text, queue what it proposes and
    record what was understood. Returns the job result (no clinical text).
    `cards`: the cards on this server (looked up when None).
    `pictures_by_model`: the person asked for pages that are pictures to be
    read by the vision model, not by tesseract (needs `use_ai`)."""
    cards = installed_cards() if cards is None else cards
    vision = vision_reader(ai, user_id) if use_ai and ai is not None else None
    with person_lock(user_id):  # one document of one person is opened at a time
        doc = store.get_document(did)
        progress(5, "opening the file")
        data = blobs.get(user_id, doc["blob_id"])
        kept = load_text(blobs, user_id, doc)  # the text read when it was stored, or by an earlier reading
        progress(15, "reading the text")
        opened = docread.open_document(data, ocr=docread.Ocr(
            tesseract=not (pictures_by_model and vision is not None), vision=vision,
            known=(kept or {}).get("ocr") or None))
    del data
    if opened.readable and not opened.text.strip() and kept and kept["text"].strip():
        # This reading found no words (a model that did not answer, say). The
        # text BALM already holds is kept and read on, never thrown away.
        opened.text = kept["text"]
        opened.pages = [docread.Page(int(p.get("n") or n), str(p.get("method") or "text"),
                                     int(p.get("start") or 0), int(p.get("end") or 0))
                        for n, p in enumerate(kept["pages"], 1) if isinstance(p, dict)]
        opened.notes = ["This reading found no words, so BALM kept the text it had read before."] + opened.notes
        opened.recognised = dict(kept["ocr"])
    elif opened.readable and opened.text.strip():
        _keep_pages_read_before(opened, kept)
    if opened.readable:  # a character cut in half (a lone surrogate) cannot be stored or sent
        opened.text = engine.no_lone_surrogates(opened.text)
        opened.data = engine.no_lone_surrogates(opened.data)
    sniffed = docread.KINDS.get(opened.kind, docread.KINDS["unknown"])
    base = {"kind": opened.kind, "kind_name": sniffed[2], "job_id": job_id, "read_at": db_mod.now_iso(),
            "methods": opened.methods, "pages": opened.page_count or len(opened.pages),
            "notes": opened.notes[:8], "truncated": opened.truncated}
    text = opened.text if opened.readable else ""
    if not opened.readable or not text.strip():
        if opened.readable:
            why = ("BALM found no words in this file."
                   if not opened.notes else "BALM could not read any words in this file. " + opened.notes[0])
            hint = ("" if vision is not None or not any("picture" in n for n in opened.notes) else
                    "To let the AI vision model read pictures, turn on AI processing under Account, then "
                    "Consents, and read this document again.")
            read = {**base, "status": "no_text", "why_not": why, "suggestion": hint, "reason": "no_text",
                    "chars": 0}
        else:
            read = {**base, "status": "stored_only", "why_not": opened.why_not,
                    "suggestion": opened.suggestion, "reason": opened.reason, "chars": 0}
        read["summary"] = (read["why_not"] + " It is stored exactly as you gave it."
                           + (" " + read["suggestion"] if read["suggestion"] else ""))
        if opened.readable:
            why = {"state": "no_text", "reason": "pictures_not_read" if opened.pictures_unread else "no_words"}
        else:
            why = {"state": "could_not_read", "reason": opened.reason}
        def publish_empty():
            store.clear_pending_proposals(did)
            store.update_document_meta(did, read=read)

        save_text(store, blobs, user_id, doc, "", [], info={**text_info(opened, "", "read"), **why},
                  publish=publish_empty)
        _audit(user_id, did, doc, read, 0)
        return {"document_id": did, "status": read["status"], "summary": read["summary"],
                "proposals": 0, "counts": {}, "model": {"status": "not_asked"}}

    progress(40, "working out what it is")
    found = U.classify(text, opened.kind)
    cls = found["kind"]
    if opened.kind == "ccda":
        proposals = U.ccda_proposals(opened.tree, text)
    elif opened.kind == "fhir":
        proposals = U.fhir_proposals(opened.data, text)
    else:
        proposals = U.rule_proposals(text, cls, tables=opened.tables)

    model = {"status": "off" if not use_ai else "not_asked", "entries": 0, "dropped": 0}
    # A lab report goes to Labs and the model is not asked about it, unless it
    # is only nearly one: a visit note or discharge summary that quotes results
    # comes a close second, and its diagnoses and medicines are then read too.
    skip_model = cls in NO_MODEL_CLASSES and not (
        cls == "lab_report" and found.get("runner_up") in ("visit_note", "discharge_summary")
        and float(found.get("margin") or 0) < U.TITLE_WEIGHT)
    if (use_ai and ai is not None and not skip_model and opened.kind not in ("ccda", "fhir")
            and sum(1 for ch in text if ch.isalnum()) >= MIN_MODEL_CHARS):
        got = _model_pass(ai, user_id, text, progress)
        model = {"status": got["status"], "entries": len(got["proposals"]),
                 "dropped": sum(got["dropped"].values()), "dropped_why": got["dropped"],
                 "calls": got["calls"]}
        if got["code"]:
            model["code"] = got["code"]
        if got["sent_chars"] < got["all_chars"]:
            model["partial"] = True
        if got["status"] == "ok":
            if cls == "other" and got["kind"] and got["kind"] != "other":
                cls = got["kind"]  # the rules could not tell; the model's reading names it
                if opened.kind not in ("ccda", "fhir"):
                    proposals = U.dedupe(proposals + [p for p in U.rule_proposals(text, cls, tables=opened.tables)
                                                      if p["target"] != "item"])
            proposals = U.dedupe(proposals + got["proposals"])

    # A FHIR file is a list of dated entries, not a document with a date of its own.
    day = None if opened.kind == "fhir" else U.document_date(text, cls)
    doc_date = day[0] if day else None
    title = U.title_of(text)

    if cls == "imaging_report":
        study = match_study(_studies(user_id, store.ukey, cards) if studies is None else studies, text, doc_date)
        if study:
            proposals.append({
                "target": "imaging_report", "kind": "imaging_report",
                "display": f"Link this report to your scan: {study_label(study)}",
                "status": None, "effective_dt": str(study.get("study_date") or "")[:10] or None,
                "value": None, "code": "", "code_system": "none",
                "quote": day[1] if day else title or "Imaging report", "source": "rule",
                "where": "the kind of scan and its date",
                "extra": {"study_id": str(study.get("id") or ""), "study_label": study_label(study)}})

    have, answered = _already(store, did)
    fresh = []
    for p in proposals:
        if (p["target"] == "visit" and "visit" not in cards) or (p["target"] == "labs" and "labs" not in cards):
            continue  # no card on this server to take it
        if p["target"] == "item" and (p["kind"], U.norm(p["display"])) in have:
            continue
        if (p["kind"], U.norm(p["display"]), p.get("effective_dt") or "") in answered:
            continue
        p["page"] = _page_of(opened.pages, text, p.get("quote") or "")
        fresh.append(p)

    progress(92, "saving")
    counts: dict[str, int] = {}
    read = {**base, "status": "read", "doc_class": cls, "doc_class_words": U.CLASS_WORDS[cls],
            "doc_date": doc_date, "title": title[:120], "chars": len(text), "model": model,
            "counts": counts, "why_not": "", "suggestion": "", "reason": ""}

    def publish_read():
        store.clear_pending_proposals(did)
        for p in store.add_proposals(did, fresh):
            counts[p["kind"]] = counts.get(p["kind"], 0) + 1
        read["summary"] = U.understood_line(cls, doc_date, counts)
        changes: dict = {"read": read}
        if not doc["label"] or (doc.get("read") or {}).get("label_auto"):
            changes["label"] = U.auto_label(cls, doc_date, title)
            read["label_auto"] = True
        store.update_document_meta(did, **changes)

    save_text(store, blobs, user_id, doc, text, [p.as_dict() for p in opened.pages],
              info=text_info(opened, text, "read"), recognised=opened.recognised, publish=publish_read)
    count = sum(counts.values())
    _audit(user_id, did, doc, read, count)
    return {"document_id": did, "status": "read", "doc_class": cls, "doc_date": doc_date,
            "summary": read["summary"], "proposals": count, "counts": counts,
            "methods": opened.methods, "pages": read["pages"], "chars": len(text), "model": model}


def _audit(user_id: str, did: str, doc: dict, read: dict, proposals: int) -> None:
    """One audit row per reading: structural values only, never the text.
    `status` is one of the reader's three codes (read, no_text, stored_only);
    `methods` is HOW MANY ways the file was read (text layer, OCR, the vision
    model), a count: their names joined into one string is not a value an
    audit row may carry, and was refused, so such a reading left no row."""
    try:
        audit_mod.record(user_id, "records.document_read", subject_user_id=user_id,
                         target_type="records_document", target_id=did,
                         meta={"doc_kind": doc["doc_kind"], "status": read["status"],
                               "methods": len(read.get("methods") or []),
                               "model": (read.get("model") or {}).get("status", "not_asked"),
                               "proposals": proposals}, ip="")
    except Exception:  # noqa: BLE001 — the audit must not fail the read
        pass


def read_job(ctx) -> dict:
    """Job handler "records.read": payload {document_id, ai, pictures?}."""
    user_id = ctx.user_id
    did = str(ctx.payload.get("document_id") or "")
    con = db_mod.get_db()
    if not consent_mod.is_allowed(user_id, "store"):
        raise ValueError("consent_required")
    store = engine.Store(user_id, con, ctx.ukey)
    try:
        store.get_document(did)
    except engine.NotFound:
        raise ValueError("records_document_unavailable") from None
    # The model reads only with the person's standing consent, checked now (the
    # job may run after the request that asked for it).
    use_ai = bool(ctx.payload.get("ai", True)) and consent_mod.is_allowed(user_id, "ai_processing")
    return read_document(store, ctx.blobs, ctx.ai, user_id, did, use_ai=use_ai,
                         progress=ctx.progress, job_id=ctx.job_id,
                         pictures_by_model=ctx.payload.get("pictures") == "model")


# ------------------------------------------------------------------ hand-off to Labs
def text_pdf(text: str) -> bytes:
    """The text as a plain PDF with a real text layer (Courier, 60 lines to a
    page), so the Labs reader can open a lab report that arrived as a Word
    file, a web page or an e-mail. Written by hand: no PDF library is needed.
    Characters outside Latin-1 become "?"."""
    lines: list[str] = []
    for raw in text.split("\n"):
        raw = raw.replace("\t", "   ").rstrip()
        while len(raw) > 100:
            cut = raw.rfind(" ", 40, 100)
            cut = cut if cut > 0 else 100
            lines.append(raw[:cut])
            raw = raw[cut:].lstrip()
        lines.append(raw)
    pages = [lines[i:i + 60] for i in range(0, len(lines), 60)][:400] or [[""]]
    objects: list[bytes] = [b"", b""]
    kids = []
    for page in pages:
        ops = ["BT", "/F1 9 Tf", "12 TL", "40 760 Td"]
        for line in page:
            safe = line.encode("latin-1", "replace").decode("latin-1")
            safe = safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            ops.append(f"({safe}) Tj T*")
        ops.append("ET")
        stream = "\n".join(ops).encode("latin-1", "replace")
        number = len(objects) + 1
        kids.append(number)
        objects.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents "
                       + str(number + 1).encode() + b" 0 R /Resources << /Font << /F1 FONT 0 R >> >> >>")
        objects.append(b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream")
    font = str(len(objects) + 1).encode()
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>")
    objects = [o.replace(b"/F1 FONT 0 R", b"/F1 " + font + b" 0 R") for o in objects]
    objects[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[1] = (b"<< /Type /Pages /Kids [" + b" ".join(str(k).encode() + b" 0 R" for k in kids)
                  + b"] /Count " + str(len(kids)).encode() + b" >>")
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += str(number).encode() + b" 0 obj\n" + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 " + str(len(objects) + 1).encode() + b"\n0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (b"trailer\n<< /Size " + str(len(objects) + 1).encode() + b" /Root 1 0 R >>\nstartxref\n"
            + str(xref).encode() + b"\n%%EOF\n")
    return bytes(out)
