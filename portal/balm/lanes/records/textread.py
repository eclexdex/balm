"""balm.lanes.records.textread — a document's text is read when it is stored.

Storing a document queues the job "records.text" for its owner. The job opens
each waiting document with balm.core.docread and keeps its text, sealed, the
way a reading the person asks for does (reader.save_text). It uses only what
needs no model: the file's own text layer, the formats docread opens with the
standard library, and the host's `tesseract` for pages that are pictures.
Nothing is classified, nothing is proposed and no model is called, so no AI
consent is involved: this is part of storing, and it runs under the same
consent as storing ("store"). The "Read" action (reader.read_job) is separate
and unchanged; it reuses what tesseract already read.

Bounds (a 4-CPU server with no GPU):

  per document   MAX_BYTES of file, MAX_PDF_PAGES pages of a PDF, MAX_OCR_PAGES
                 picture pages recognised, PAGE_SECONDS for one of them,
                 DOC_SECONDS of recognition in all, MAX_CHARS of text kept.
                 A document past a bound is read in part and its state says so.
  per person     one job at a time; one document opened at a time
                 (reader.person_lock, shared with the Read job).
  per job        JOB_MAX_DOCS documents or JOB_SECONDS, then the job queues a
                 successor behind whatever else is waiting for a worker.
  per document   MAX_TRIES attempts, counted before the file is opened: a
                 file that stops the server is not opened a third time.

Documents stored before this existed have text_state '' and are queued once
at start-up (queue_backlog) and whenever their owner lists their documents
(ensure). Both only add a row to the job queue; no request waits for a
reading. A restart loses nothing: the queue column says what is still
waiting and the job table restarts interrupted jobs.
"""
from __future__ import annotations

import logging
import time

from balm.core import audit as audit_mod
from balm.core import consent as consent_mod
from balm.core import db as db_mod
from balm.core import docread
from balm.core import jobs as jobs_mod
from balm.core.blobs import BlobNotFound

from . import engine, reader

JOB_KIND = "records.text"

MAX_BYTES = 100 * 1024 * 1024   # a larger file is not opened here
MAX_PDF_PAGES = 300             # pages of one PDF whose text is read
MAX_OCR_PAGES = 12              # picture pages (or pictures) recognised per document
MAX_CHARS = 600_000             # characters of text kept from one document
PAGE_SECONDS = 45.0             # tesseract on one picture
DOC_SECONDS = 180.0             # recognition for one document, in all
JOB_MAX_DOCS = 25               # documents one job reads before it hands over
JOB_SECONDS = 300.0             # ... or this long
MAX_TRIES = 2                   # attempts at one document
STARTUP_MAX_PEOPLE = 5000       # people queued by one start-up

_log = logging.getLogger("balm.error")


def _trace(where: str, exc: BaseException) -> None:
    """The class of a failure and where, never its text (it can quote a file)."""
    _log.error("records_text_failed at=%s error=%s", where, type(exc).__name__[:80])


def clip(text: str, pages: list[dict], cap: int | None = None) -> tuple[str, list[dict], bool]:
    """(text, pages, cut): the text held to `cap` characters (MAX_CHARS when
    not given), ended at a line end where there is one near, with the page
    marks that still fall in it."""
    cap = MAX_CHARS if cap is None else int(cap)
    if len(text) <= cap:
        return text, pages, False
    cut = text.rfind("\n", cap * 9 // 10, cap)
    cut = cut if cut > 0 else cap
    kept = []
    for p in pages:
        if int(p.get("start") or 0) >= cut:
            break
        kept.append({**p, "end": min(int(p.get("end") or 0), cut)})
    return text[:cut], kept, True


def _audit(user_id: str, did: str, doc: dict, state: str, info: dict, source: str) -> None:
    """One row per document read at storing: codes, counts and yes/no only."""
    try:
        audit_mod.record(user_id, "records.text_read", subject_user_id=user_id,
                         target_type="records_document", target_id=did,
                         meta={"doc_kind": doc["doc_kind"], "state": state,
                               "methods": len(info.get("methods") or []),
                               "pages": int(info.get("pages_read") or 0),
                               "in_part": bool(info.get("in_part")),
                               "reason": info.get("reason") or "none",
                               "source": source}, ip="")
    except Exception:  # noqa: BLE001 — the audit must not fail the reading
        pass


def read_one(store: engine.Store, blobs, user_id: str, did: str, *, source: str = "upload") -> str:
    """Read the text of one stored document and keep it. Returns its state:
    text_read, no_text or could_not_read. No model is called.

    The caller holds reader.person_lock(user_id)."""
    doc = store.get_document(did)
    if doc["read_state"] == "text_read":
        # it has text already (a reading the person asked for, or one from before text
        # states existed): say how it was read, and leave the text alone
        read = doc.get("read") or {}
        info = {"by": "read", "methods": read.get("methods") or [], "pages": read.get("pages") or 0,
                "pages_read": read.get("pages") or 0, "left_chars": bool(read.get("truncated")),
                "in_part": bool(read.get("truncated"))}
        with reader.storage_write(store):
            store.adopt_text(did, info)
        return "text_read"

    def fail(reason: str, base: dict | None = None) -> str:
        info = {**(base or {}), "by": "store", "reason": reason}
        with reader.storage_write(store):
            store.set_text_state(did, "could_not_read", info)
            _audit(user_id, did, doc, "could_not_read", info, source)
        return "could_not_read"

    with reader.storage_write(store):
        tries = store.note_text_try(did)
    if tries > MAX_TRIES:
        return fail("failed")
    if int(doc["size"] or 0) > MAX_BYTES:
        return fail("too_large")
    try:
        data = blobs.get(user_id, doc["blob_id"])
    except BlobNotFound:
        return fail("file_missing")
    opened = docread.open_document(data, ocr=docread.Ocr(
        tesseract=True, vision=None, max_ocr_pages=MAX_OCR_PAGES, max_pdf_pages=MAX_PDF_PAGES,
        max_chars=MAX_CHARS, tesseract_timeout=PAGE_SECONDS,
        deadline=time.monotonic() + DOC_SECONDS))
    del data
    if not opened.readable:
        reason = opened.reason if opened.reason in engine.READ_REASONS else "damaged"
        return fail(reason, reader.text_info(opened, "", "store"))
    text, pages, cut = clip(opened.text, [p.as_dict() for p in opened.pages])
    if not text.strip():
        info = {**reader.text_info(opened, "", "store"), "state": "no_text",
                "reason": "pictures_not_read" if opened.pictures_unread else "no_words"}
        reader.save_text(store, blobs, user_id, doc, "", [], info=info,
                         publish=lambda: _audit(user_id, did, doc, "no_text", info, source))
        return "no_text"
    info = reader.text_info(opened, text, "store", cut=cut)
    # The read state is the public completion signal. Publish its audit row
    # before releasing the same writer lock, not in a later transaction.
    reader.save_text(store, blobs, user_id, doc, text, pages, info=info, recognised=opened.recognised,
                     publish=lambda: _audit(user_id, did, doc, "text_read", info, source))
    return "text_read"


def text_job(ctx) -> dict:
    """Job handler "records.text": payload {source: upload | backfill}. Reads
    the text of this person's waiting documents, oldest first, within the
    job's bounds. The result holds counts only."""
    user_id = ctx.user_id
    store = engine.Store(user_id, db_mod.get_db(), ctx.ukey)
    if not consent_mod.is_allowed(user_id, "store"):
        # storing is switched off: nothing new is kept, the documents wait
        return {"documents": 0, "held": store.release_waiting(hold=True), "more": False}
    source = "backfill" if ctx.payload.get("source") == "backfill" else "upload"
    started = time.monotonic()
    tried: set[str] = set()
    counts = {"text_read": 0, "no_text": 0, "could_not_read": 0}
    while len(tried) < JOB_MAX_DOCS and time.monotonic() - started < JOB_SECONDS:
        did = store.next_unread(tried)
        if did is None:
            break
        tried.add(did)
        ctx.progress(min(95, 5 + 90 * len(tried) // JOB_MAX_DOCS), "reading the text")
        with reader.person_lock(user_id):
            try:
                counts[read_one(store, ctx.blobs, user_id, did, source=source)] += 1
            except reader.StorageWithdrawn:
                return {"documents": sum(counts.values()), **counts,
                        "held": store.release_waiting(hold=True), "more": False}
            except engine.NotFound:
                continue        # deleted while it waited
            except Exception as exc:  # noqa: BLE001 — it stays queued; its attempt was counted
                _trace("read_one", exc)
    done = sum(counts.values())
    more = store.next_unread(tried) is not None
    if more and done:
        # hand over: the rest is read by a new job, behind whatever else is waiting
        try:
            jobs_mod.submit(JOB_KIND, user_id, {"source": source})
        except Exception as exc:  # noqa: BLE001 — the next listing or start-up queues it
            _trace("hand_over", exc)
    return {"documents": done, **counts, "more": bool(more)}


def ensure(user_id: str, *, source: str = "upload") -> str | None:
    """Start this person's text job when a document of theirs is waiting and
    no such job is queued or running. Returns the new job's id, else None.
    A few small queries; it never reads a document and never raises."""
    try:
        con = db_mod.get_db()
        states = {row[0] for row in con.execute(
            "SELECT DISTINCT text_state FROM records_documents WHERE user_id=?"
            " AND text_state IN ('', 'queued', 'held')", (user_id,))}
        if not states:
            return None
        store = engine.Store(user_id, con, None)
        if not consent_mod.is_allowed(user_id, "store"):
            if states & {"", "queued"}:
                store.release_waiting(hold=True)   # their state then says why they are not read
            return None
        if states & {"", "held"}:                  # written only when there is something to queue
            store.release_waiting()
        busy = con.execute(
            "SELECT 1 FROM jobs WHERE user_id=? AND kind=? AND status IN ('queued', 'running') LIMIT 1",
            (user_id, JOB_KIND)).fetchone()
        if busy is not None:
            return None
        return jobs_mod.submit(JOB_KIND, user_id, {"source": source})
    except Exception as exc:  # noqa: BLE001 — a listing or an upload never fails over this
        _trace("ensure", exc)
        return None


def queue_backlog() -> int:
    """Lane start-up: one text job for each person who has documents waiting
    (stored before text was read at storing, or left by an interrupted run).
    Adds rows to the job queue and returns how many; it reads nothing and
    never stops start-up."""
    try:
        # the lane's job handlers are bound after the start-up hooks have run
        jobs_mod.register(JOB_KIND, text_job)
        rows = db_mod.get_db().execute(
            "SELECT DISTINCT d.user_id AS uid FROM records_documents d JOIN users u ON u.id=d.user_id"
            " WHERE d.text_state IN ('', 'queued', 'held') AND u.disabled=0"
            " AND NOT EXISTS (SELECT 1 FROM user_shredded s WHERE s.user_id=d.user_id)"
            " ORDER BY d.user_id LIMIT ?", (STARTUP_MAX_PEOPLE,)).fetchall()
    except Exception as exc:  # noqa: BLE001
        _trace("queue_backlog", exc)
        return 0
    return sum(1 for row in rows if ensure(row["uid"], source="backfill"))
