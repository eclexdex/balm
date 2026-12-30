"""balm.lanes.records.routes — Clinical Record registry API (CONTRACT §8, E11).

Adding and changing require the `store` consent scope; reads are auth-only
(same policy as library); deleting an item or a document never needs a
consent (deleting your own data works with every consent withdrawn).
Ownership: every store query is scoped to rc.user.id — another member's row
is a 404 (engine.NotFound), never a 403. Audit rows carry only what happened
and how much (kinds, counts, yes/no) — never a clinical code, a name, a file
name or text.

Documents (2026-11-10). Any file can be stored: its kind is told from its
bytes (balm.core.docread), never from its name. A file BALM cannot open is
stored with a plain explanation; only an empty file, and a file that says it
is a PDF or a picture and is not, are refused.

Storing reads the text and nothing more: it queues the job "records.text"
(textread.py), which keeps the document's text, sealed, by the ways that need
no model (the file's own text, the formats BALM opens itself, tesseract for
pictures). It classifies nothing, proposes nothing and needs no AI consent.
Every document says where its text stands (`read_state`: text_read, reading,
no_text, could_not_read). Reading for entries is its own request (POST
documents/{id}/read, job "records.read"), which says what kind of document it
is and queues proposed entries. A proposal becomes a record only through POST
proposals/{id}/confirm.

Confirming calls the other cards' own routes in process, as the person:
  visit    balm.lanes.visit.routes.create_visit, then add_attachments (the
           document itself is attached to the visit it describes)
  imaging  balm.lanes.imaging.routes.add_note (the report's text as a note on
           the study it is about)
  labs     balm.lanes.labs.engine.store.save_report + the "labs.intake" job
           (the same hand-off as request_ocr)
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from balm.core import db as db_mod, docread
from balm.core.blobs import BlobNotFound
from balm.core.lanes import CardSpec, Lane, Route
from balm.core.web import BadRequest, NotFoundE, RequestContext, Upload, raw

from . import atlas, engine, reader, semantic, textread
from balm.lanes.lifecycle import user_delete_hook
from balm.lanes.timeline_follow import follow

PDF_MAGIC = b"%PDF"  # kept for callers; uploads use balm.core.docread.sniff
# How the timeline entry of a stored document begins (update_document finds it by this).
_DOC_ADDED = "Document added: "
# The words a patient uses for each stored kind (timeline titles).
_KIND_WORD = {"problem": "Condition", "allergy": "Allergy",
              "medication": "Medication", "immunization": "Vaccine",
              "procedure": "Procedure"}
_DOWNLOAD_NAME = {"pdf": "record.pdf", "fhir": "bundle.json",
                  "image/png": "record.png", "image/jpeg": "record.jpg",
                  "image/gif": "record.gif", "image/bmp": "record.bmp",
                  "image/tiff": "record.tiff", "image/webp": "record.webp",
                  "text/plain": "record.txt", "text/markdown": "record.md",
                  "text/csv": "record.csv", "text/tab-separated-values": "record.tsv",
                  "application/rtf": "record.rtf", "text/html": "record.html",
                  "message/rfc822": "record.eml", "application/xml": "record.xml",
                  "application/json": "record.json", "application/zip": "record.zip",
                  docread.KINDS["docx"][1]: "record.docx", docread.KINDS["odt"][1]: "record.odt",
                  docread.KINDS["xlsx"][1]: "record.xlsx", docread.KINDS["ods"][1]: "record.ods",
                  docread.KINDS["pptx"][1]: "record.pptx", docread.KINDS["odp"][1]: "record.odp"}
# What a file says it is, by its name or its declared type. A file that says
# it is a PDF or a picture has to be one.
_CLAIMS_PDF = (".pdf",)
_CLAIMS_IMAGE = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp")
_IMAGE_MIMES = ("image/png", "image/jpeg", "image/gif", "image/bmp", "image/tiff", "image/webp")
# Stored bytes are only ever handed back as a download; these kinds keep their
# own type on the way out, everything else leaves as an opaque file so that no
# stored page or markup is ever shown by the browser as one.
_SAFE_DOWNLOAD_MIMES = ("application/pdf", "application/fhir+json") + _IMAGE_MIMES
ARCHIVE_DOCS = 200


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _store(rc) -> engine.Store:
    return engine.Store(rc.user.id, rc.db, rc.ukey)


def _item_or_404(store, iid: str) -> dict:
    try:
        return store.get(iid)
    except engine.NotFound as e:
        raise NotFoundE(str(e)) from e


def _doc_or_404(store, did: str) -> dict:
    try:
        return store.get_document(did)
    except engine.NotFound as e:
        raise NotFoundE(str(e)) from e


def _who(rc) -> str:
    return rc.user.display_name or rc.user.email


def _installed(rc) -> set:
    lanes = getattr(getattr(rc.app, "state", None), "lanes", None) or []
    return {getattr(lane, "id", None) for lane in lanes}


class _Sub(RequestContext):
    """This request, as the same person, carrying a body, path and files of
    our choosing: how another card's own route is called in process."""

    def __init__(self, rc, *, body: dict | None = None, path: dict | None = None,
                 files: list | None = None):
        super().__init__(rc.request, settings=rc.settings, app=rc.app, user=rc.user,
                         files=files or [],
                         body=json.dumps(body).encode("utf-8") if body is not None else b"",
                         tz=rc.tz)
        self._sub_path = dict(path or {})

    @property
    def path(self) -> dict:
        return dict(self._sub_path)

    @property
    def query(self) -> dict:
        return {}


# ------------------------------------------------------------------ items
def _add_item(rc, spec: dict, doc_id: str | None, *, read_from_document: bool = False) -> dict:
    """Create one item with its audit row and its timeline entry."""
    try:
        item = _store(rc).create_item(
            spec, document_id=doc_id, entered_by=rc.user.id,
            entered_by_name=_who(rc), read_from_document=read_from_document,
        )
    except engine.BadParam as e:
        raise BadRequest(str(e)) from e
    rc.audit("records.item_add", target_type="records_item",
             target_id=item["id"],
             meta={"kind": item["kind"], "coded": bool(item["code"]),
                   "source": item["source"]})
    _emit(rc, item, _added_title(item))
    return item


def _added_title(item: dict) -> str:
    """What an item's "added" timeline entry says."""
    return f"{_KIND_WORD[item['kind']]} added: {item['display'][:80]}"[:120]


def _follow_item(rc, before: dict, item: dict) -> int:
    """After an edit the item's timeline entries say what it says now. Its
    "added" entry carries its name and is on its day (the day it was added
    when it has none). A status entry that was on the item's day moves with
    it; one written on the day the status changed, because the item had no
    day then, stays there."""
    old, new = before.get("effective_dt"), item.get("effective_dt")

    def says(e):
        when = e["occurred_at"]
        if e["kind"] == "status":
            return (new if old and new and when == old else when), e["title"]
        if new:
            when = new
        elif old and when == old:
            when = item["created"]
        return when, _added_title(item)

    return follow(rc.user.id, card="records", ref_type="records_item", ref_id=item["id"],
                  says=says)


def create_item(rc):
    """POST /api/records/items — manual entry (source=manual)."""
    rc.consent.require("store")
    body = rc.json()
    doc_id = body.get("document_id") or None
    item = _add_item(rc, body, doc_id)
    return {"item": _with_provenance(rc, item)}


def list_items(rc):
    """GET /api/records/items?kind=&status=&document_id=&q= (own rows only)."""
    try:
        items = _store(rc).list(
            kind=rc.query.get("kind") or None,
            status=rc.query.get("status") or None,
            document_id=rc.query.get("document_id") or None,
            q=rc.query.get("q") or None,
        )
    except engine.BadParam as e:
        raise BadRequest(str(e)) from e
    docs = {d["id"]: d for d in _store(rc).list_documents()}
    return {"items": [_with_provenance(rc, it, docs) for it in items],
            "count": len(items)}


def get_item(rc):
    """GET /api/records/items/{id} — item + full custody provenance."""
    store = _store(rc)
    item = _item_or_404(store, rc.path["item_id"])
    doc = None
    if item["document_id"]:
        try:
            doc = _custody_view(store.get_document(item["document_id"]))
        except engine.NotFound:
            doc = None  # document was deleted; item survives (SET NULL)
    return {"item": _with_provenance(rc, item), "document": doc}


def update_item(rc):
    """PATCH /api/records/items/{id} {status?, display?, code?, ...}."""
    rc.consent.require("store")
    store = _store(rc)
    before = _item_or_404(store, rc.path["item_id"])
    try:
        item = store.update(rc.path["item_id"], rc.json())
    except engine.BadParam as e:
        raise BadRequest(str(e)) from e
    rc.audit("records.item_update", target_type="records_item",
             target_id=item["id"],
             meta={"kind": item["kind"],
                   "status": item["status"],
                   "status_changed": before["status"] != item["status"]})
    if before["status"] != item["status"]:
        _emit(rc, item,
              f"{_KIND_WORD[item['kind']]} status: "
              f"{before['status']} → {item['status']}",
              kind="status")
    _follow_item(rc, before, item)   # a new name or day shows on its timeline entries
    return {"item": _with_provenance(rc, item)}


def delete_item(rc):
    """DELETE /api/records/items/{id} (no consent needed to delete)."""
    store = _store(rc)
    item = _item_or_404(store, rc.path["item_id"])
    store.delete(rc.path["item_id"])
    rc.audit("records.item_delete", target_type="records_item",
             target_id=item["id"], meta={"kind": item["kind"]})
    _forget(rc, item["id"])
    return {"deleted": item["id"]}


# ------------------------------------------------------------------- FHIR
def _import_fhir(rc, bundle, filename: str, label: str, data: bytes | None = None) -> dict:
    """Parse a FHIR bundle, keep it as a document and add its conditions,
    allergies, vaccines and procedures to the list (E11 ingest). The chain is:
    blob -> records_documents(doc_kind=fhir) -> items. `data`: the file as the
    person uploaded it, stored byte for byte (a bundle sent as JSON in the
    request is stored as JSON text). Half a character (a lone surrogate) in
    the bundle's text becomes U+FFFD before anything is kept."""
    bundle = engine.no_lone_surrogates(bundle)
    items, report = engine.parse_fhir_bundle(bundle)
    store = _store(rc)
    # An entry already in the registry (same kind, code, date and name) is a
    # repeat, not a new item: importing the same file twice adds nothing.
    have = {engine.item_key(it) for it in store.list()}
    fresh = [spec for spec in items if engine.item_key(spec) not in have]
    report["duplicates"] += len(items) - len(fresh)
    report["created"] = len(fresh)
    raw = data if data is not None else json.dumps(bundle, ensure_ascii=True).encode("utf-8")
    blob = rc.blobs.put(rc.user.id, "records_doc", raw,
                        mime="application/fhir+json",
                        name_hint=filename or "bundle.json")
    doc = store.add_document(
        blob_id=blob.id, doc_kind="fhir", mime=blob.mime, size=blob.size,
        sha256=blob.sha256, filename=filename or "bundle.json",
        label=label or "FHIR import",
        entered_by=_who(rc),
        import_report={"entries": report["entries"],
                       "created": report["created"],
                       "skipped": report["skipped"],
                       "excluded_verification": report["excluded_verification"],
                       "duplicates": report["duplicates"],
                       "patient": report["patient"]},
    )
    created = []
    for spec in fresh:
        try:
            it = store.create_item(spec, document_id=doc["id"],
                                   entered_by=rc.user.id,
                                   entered_by_name=_who(rc))
        except engine.BadParam:
            report["skipped"] += 1
            report["created"] -= 1
            continue
        created.append(_with_provenance(rc, it))
    rc.audit("records.fhir_import", target_type="records_document",
             target_id=doc["id"],
             meta={"entries": report["entries"], "created": len(created),
                   "skipped": report["skipped"]})
    _emit(rc, {"kind": "problem", "display": "FHIR import", "id": doc["id"],
               "effective_dt": None},
          f"Health-record file imported: {len(created)} "
          f"item{'' if len(created) == 1 else 's'} added",
          kind="document", ref_id=doc["id"])
    return {"document": _custody_view(doc), "items": created,
            "report": {"entries": report["entries"],
                       "created": len(created), "skipped": report["skipped"],
                       "excluded_verification": report["excluded_verification"],
                       "duplicates": report["duplicates"],
                       "patient": report["patient"]}}


def fhir_import(rc):
    """POST /api/records/fhir {bundle} — parse + register (E11 ingest).

    The uploaded JSON is stored as a custody blob first, so the import
    chain is: blob -> records_documents(doc_kind=fhir) -> items.
    """
    rc.consent.require("store")
    body = rc.json()
    bundle = body.get("bundle", body)
    try:
        out = _import_fhir(rc, bundle, body.get("filename") or "bundle.json",
                           body.get("label") or "FHIR import")
    except engine.BadParam as e:
        raise BadRequest(str(e)) from e
    textread.ensure(rc.user.id)  # the stored file's text is read in the background
    return out


def fhir_export(rc):
    """GET /api/records/export/fhir — own items as a FHIR-ish bundle."""
    items = _store(rc).list()
    rc.audit("records.export", target_type="records",
             meta={"format": "fhir", "items": len(items)})
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    return raw(engine.build_fhir_json(items),
               "application/fhir+json; charset=utf-8",
               download_name=f"balm-records-{stamp}.json")


# -------------------------------------------------------------- documents
def _disguised(name: str, mime: str, sniffed) -> bool:
    """True when a file says, by its name or its declared type, that it is a
    PDF or a picture, and its bytes are neither. Such a file is not stored."""
    low = (name or "").lower()
    declared = (mime or "").lower().split(";")[0].strip()
    claims = (low.endswith(_CLAIMS_PDF) or low.endswith(_CLAIMS_IMAGE)
              or declared == "application/pdf" or declared in _IMAGE_MIMES)
    return claims and sniffed.family not in ("pdf", "image")


def _stored_only_read(sniffed, reason: str | None = None) -> dict:
    why, hint = docread.STORED_ONLY[reason or sniffed.kind]
    return {"status": "stored_only", "kind": sniffed.kind, "kind_name": sniffed.name,
            "why_not": why, "suggestion": hint, "reason": reason or sniffed.kind,
            "summary": why + " It is stored exactly as you gave it." + (" " + hint if hint else ""),
            "read_at": _now()}


def _store_one(rc, store, data: bytes, name: str, sniffed, *, read: dict | None = None) -> dict:
    """One file into custody: blob + sha256 + document row + audit + timeline.
    Nothing is read here. The document is left waiting for its text
    (text_state "queued": upload_document starts the job once, after the last
    file); a file nothing here can open is marked so at once, with the reason."""
    if read is None and not sniffed.opens:
        read = _stored_only_read(sniffed)
    cannot = bool(read) and read.get("status") == "stored_only"
    blob = rc.blobs.put(rc.user.id, "records_doc", data,
                        mime=sniffed.mime, name_hint=name)
    doc = store.add_document(
        blob_id=blob.id, doc_kind=sniffed.family, mime=sniffed.mime,
        size=blob.size, sha256=blob.sha256, filename=name,
        label="", entered_by=_who(rc), read=read,
        text_state="could_not_read" if cannot else "queued",
        text_reason=str(read.get("reason") or "") if cannot else "",
    )
    rc.audit("records.document_add", target_type="records_document",
             target_id=doc["id"],
             meta={"doc_kind": doc["doc_kind"], "bytes": blob.size})
    _emit(rc, {"kind": "problem", "display": name, "id": doc["id"],
               "effective_dt": None},
          f"{_DOC_ADDED}{name[:80]}", kind="document",
          ref_id=doc["id"])
    return {"document": _custody_view(doc)}


def _take(rc, store, data: bytes, name: str, mime: str = "", *, inside: str = "") -> list[dict]:
    """Store one uploaded file (or the files of a zip archive). -> one result
    per stored document, or one {filename, error}."""
    if not data:
        return [{"filename": name, "error": "empty_file"}]
    sniffed = docread.sniff(data)
    if _disguised(name, mime, sniffed):
        return [{"filename": name, "error": "unsupported_type"}]
    if sniffed.kind == "fhir":
        try:
            out = _import_fhir(rc, json.loads(docread.decode_text(data) or ""), name, "FHIR import", data)
            out["imported"] = True
            return [out]
        except (engine.BadParam, ValueError, RecursionError):
            return [_store_one(rc, store, data, name, sniffed)]  # kept as a file; reading it lists what it holds
    if sniffed.kind == "zip":
        if inside:
            return [_store_one(rc, store, data, name, sniffed, read=_stored_only_read(sniffed, "nested"))]
        try:
            members, notes = docread.zip_members(data, max_docs=ARCHIVE_DOCS)
        except docread.Hostile:
            return [_store_one(rc, store, data, name, sniffed, read=_stored_only_read(sniffed, "hostile"))]
        except docread.TooBig:
            return [_store_one(rc, store, data, name, sniffed, read=_stored_only_read(sniffed, "too_big"))]
        except docread.Locked:
            return [_store_one(rc, store, data, name, sniffed, read=_stored_only_read(sniffed, "locked"))]
        except docread.Malformed:
            return [_store_one(rc, store, data, name, sniffed, read=_stored_only_read(sniffed, "damaged"))]
        if not members:
            # every file in it was left out: locked with a password (the way
            # records are often e-mailed) is said as such, never as damaged
            locked = any("locked with a password" in n for n in notes)
            out = [_store_one(rc, store, data, name, sniffed,
                              read=_stored_only_read(sniffed, "locked" if locked else "damaged"))]
            if notes:
                out.append({"filename": name, "archive_notes": notes})
            return out
        out = []
        for member_name, member in members:
            for result in _take(rc, store, member, f"{name} / {member_name}"[:256], inside=name):
                result["from_archive"] = name
                out.append(result)
        if notes:
            out.append({"filename": name, "archive_notes": notes})
        return out
    return [_store_one(rc, store, data, name, sniffed)]


def upload_document(rc):
    """POST /api/records/documents — document upload (blob + sha256).

    Any file, several at once. Its kind is told from its bytes: PDFs,
    pictures, text, office documents, spreadsheets, web pages, e-mail and
    health-record exchange files are stored ready to be read; a FHIR file is
    imported the way POST /fhir imports it; the files of a zip archive are
    stored one by one; anything BALM cannot open is stored as it is, with a
    plain explanation in `document.read`. Refused per file: "empty_file", and
    "unsupported_type" for a file that says it is a PDF or a picture and is
    not.

    The request stores and returns; it reads nothing. Each stored document
    comes back with `read_state` "reading" and its text is read in the
    background by the job "records.text" (no model, no AI consent: see
    textread.py). Reading for entries stays a request of its own
    (request_read)."""
    rc.consent.require("store")
    files = rc.files()
    if not files:
        raise BadRequest("no files")
    out = []
    store = _store(rc)
    for up in files:
        out.extend(_take(rc, store, up.data, up.filename or "document", up.mime or ""))
    textread.ensure(rc.user.id)  # one job for this person, however many files came
    return out


def list_documents(rc):
    """GET /api/records/documents — custody list (own only). Each document
    carries where its text stands (`read_state`). A document stored before
    text was read at storing, or left waiting by an interrupted run, is
    queued here; the listing itself never reads one."""
    textread.ensure(rc.user.id, source="backfill")
    docs = _store(rc).list_documents()
    return {"documents": [_custody_view(d) for d in docs],
            "count": len(docs)}


def get_document(rc):
    """GET /api/records/documents/{id} — custody record + linked items."""
    store = _store(rc)
    doc = _doc_or_404(store, rc.path["doc_id"])
    items = store.list(document_id=doc["id"])
    return {"document": _custody_view(doc),
            "items": [{"id": i["id"], "kind": i["kind"],
                       "code": i["code"], "display": i["display"]}
                      for i in items]}


def document_file(rc):
    """GET /api/records/documents/{id}/file — the stored bytes, as uploaded."""
    store = _store(rc)
    doc = _doc_or_404(store, rc.path["doc_id"])
    try:
        data = rc.blobs.get(rc.user.id, doc["blob_id"])
    except BlobNotFound as e:
        raise NotFoundE("backing blob missing") from e
    rc.audit("records.document_view", target_type="records_document",
             target_id=doc["id"], meta={"doc_kind": doc["doc_kind"]})
    mime = doc["mime"] or "application/octet-stream"
    name = (_DOWNLOAD_NAME.get(doc["doc_kind"])
            or _DOWNLOAD_NAME.get(mime) or "record.bin")
    if mime not in _SAFE_DOWNLOAD_MIMES:
        mime = "application/octet-stream"  # a stored page or markup is never served as one
    return raw(data, mime, download_name=name)


def delete_document(rc):
    """DELETE /api/records/documents/{id} — custody row + blob; items live.
    No consent is needed to delete."""
    store = _store(rc)
    with db_mod.tx(rc.db):
        doc = _doc_or_404(store, rc.path["doc_id"])
        try:
            gone = store.delete_document(doc["id"])
        except engine.NotFound as e:
            raise NotFoundE(str(e)) from e
        for blob_id in gone:
            rc.blobs.retire(rc.user.id, blob_id)
        atlas.forget(rc, doc["id"])
        _forget(rc, doc["id"])
        rc.audit("records.document_delete", target_type="records_document",
                 target_id=doc["id"], meta={"doc_kind": doc["doc_kind"]})
    rc.blobs.sweep_retired(gone)
    return {"deleted": doc["id"]}


def request_ocr(rc):
    """POST /api/records/documents/{id}/ocr — optional lab-lane id-link.

    Uses the labs lane's public surface (save_report + the registered
    "labs.intake" job) IN PROCESS when labs is co-loaded; otherwise the
    response is an honest degraded state (ocr: unavailable), never a fake
    success. Marked for integration: if labs ships a first-class
    ingest-by-blob API this adapter goes away.
    """
    rc.consent.require("store")
    store = _store(rc)
    doc = _doc_or_404(store, rc.path["doc_id"])
    if doc["doc_kind"] != "pdf":
        raise BadRequest("OCR link is for PDF documents")
    lane_jobs = getattr(rc.app.state, "lane_jobs", {})
    if "labs.intake" not in lane_jobs:
        rc.audit("records.ocr_request", target_type="records_document",
                 target_id=doc["id"], meta={"status": "unavailable"})
        return {"ocr": {"status": "unavailable",
                        "reason": "labs lane not enabled on this server"}}
    try:
        from balm.lanes.labs.engine import store as labs_store
    except ImportError as e:  # pragma: no cover — labs present but renamed
        rc.audit("records.ocr_request", target_type="records_document",
                 target_id=doc["id"], meta={"status": "unavailable"})
        return {"ocr": {"status": "unavailable",
                        "reason": "labs store API not importable"}}
    already = _sent_to_labs(rc, doc)
    if already:  # one Labs report per document: the one it was sent as is still there
        _labs_entry_answered(store, doc["id"], already)
        return {"ocr": {"status": "requested", "job_id": already.get("job_id") or "",
                        "labs_report_id": already["id"], "already": True}}
    report_id = labs_store.new_id("r")
    labs_store.save_report(
        rc.db, rc.ukey, rc.user.id, report_id, source_kind="file",
        status="pending", job_id=None,
        payload={"filename": doc["filename"] or "record.pdf",
                 "blob_id": doc["blob_id"]},
    )
    job_id = rc.jobs.submit("labs.intake", rc.user.id, {
        "report_id": report_id, "blob_id": doc["blob_id"],
        "filename": doc["filename"] or "record.pdf",
        "mime": "application/pdf"})
    labs_store.set_report_job_id(rc.db, rc.user.id, report_id, job_id)
    doc = store.update_document_meta(doc["id"], ocr_status="requested",
                                     ocr_job_id=job_id)
    _link(store, doc, "labs", report_id, "lab_report")
    _labs_entry_answered(store, doc["id"], {"id": report_id, "job_id": job_id})
    rc.audit("records.ocr_request", target_type="records_document",
             target_id=doc["id"], meta={"status": "requested"})
    return {"ocr": {"status": "requested", "job_id": job_id,
                    "labs_report_id": report_id}}


def _sent_to_labs(rc, doc: dict) -> dict | None:
    """The Labs report this document was already handed to, while it stands:
    it is still in Labs and reading it did not fail. None when a new hand-off
    may be made (never sent, the report was deleted, or its reading failed:
    the page then offers to try again). One file is one Labs report, however
    the person sends it ("Read lab results" or "Send to Labs")."""
    from balm.lanes.labs.engine import store as labs_store  # noqa: PLC0415

    found = [labs_store.get_report(rc.db, rc.ukey, rc.user.id, k["id"])
             for k in doc.get("links") or [] if k.get("card") == "labs" and k.get("id")]
    found = [r for r in found if r]
    if not found and doc.get("ocr_job_id"):  # sent before documents kept their Labs link
        found = [r for r in labs_store.list_reports(rc.db, rc.ukey, rc.user.id, limit=500)
                 if r.get("job_id") == doc["ocr_job_id"]]
    for report in found:
        failed = report.get("status") == "failed"
        if report.get("job_id") and not failed:
            try:
                failed = rc.jobs.get(report["job_id"], rc.user.id).status == "failed"
            except Exception:  # noqa: BLE001 — a job that cannot be looked up is not known to have failed
                failed = False
        if not failed:
            return report
    return None


def _labs_entry_answered(store, did: str, report: dict) -> None:
    """The document's "Send to Labs" entry is answered by a hand-off made
    from its Documents row, so it is not offered a second time."""
    for p in store.list_proposals(document_id=did, status="pending"):
        if p["kind"] == "labs":
            try:
                store.resolve_proposal(p["id"], "confirmed", result={
                    "card": "labs", "id": report["id"], "job_id": report.get("job_id") or ""})
            except (engine.BadParam, engine.NotFound):
                pass  # answered at the same moment: nothing more to do


# ----------------------------------------------------- reading a document
def request_read(rc):
    """POST /api/records/documents/{id}/read {ai?, pictures?} — read a stored
    document.

    Queues the "records.read" job: the document's text is extracted (pages
    that are pictures by tesseract; by the vision model only with the
    ai_processing consent), its kind and date are worked out, and entries are
    proposed for the confirm queue (by fixed rules; by the chat model only
    with the same consent, and only entries that quote the document).
    `ai: false` reads without any model. `pictures: "model"` has the vision
    model read every picture page instead of tesseract (it needs the consent:
    409 consent_required without it). Nothing becomes a record here."""
    rc.consent.require("store")
    store = _store(rc)
    doc = _doc_or_404(store, rc.path["doc_id"])
    body = rc.json()
    if doc["doc_kind"] == "file" and (doc["read"] or {}).get("status") == "stored_only":
        return {"read": doc["read"], "job_id": None}  # nothing here can open it; the reason is already stored
    by_model = body.get("pictures") == "model"
    if by_model:
        rc.consent.require("ai_processing")
    use_ai = by_model or (body.get("ai", True) is not False and rc.consent.allowed("ai_processing"))
    payload = {"document_id": doc["id"], "ai": bool(use_ai)}
    if by_model:
        payload["pictures"] = "model"
    job_id = rc.jobs.submit(reader.JOB_KIND, rc.user.id, payload)
    # The job endpoint owns transient state. Preserve the last committed
    # reading if this job fails or consent is withdrawn before publication.
    rc.audit("records.read_request", target_type="records_document",
             target_id=doc["id"], meta={"doc_kind": doc["doc_kind"], "ai": bool(use_ai)})
    return {"job_id": job_id, "ai": bool(use_ai)}


def job_status(rc):
    """GET /api/records/jobs/{job_id} — a reading job of this person's."""
    job = rc.jobs.get(rc.path["job_id"], rc.user.id)  # JobNotFound -> 404
    if job.kind not in (reader.JOB_KIND, textread.JOB_KIND):
        raise NotFoundE("job not found")
    return {"id": job.id, "kind": job.kind, "status": job.status,
            "progress": job.progress, "result": job.result, "error": job.error}


def document_text(rc):
    """GET /api/records/documents/{id}/text — the text read from a document,
    with where each page starts and how it was read."""
    store = _store(rc)
    doc = _doc_or_404(store, rc.path["doc_id"])
    got = reader.load_text(rc.blobs, rc.user.id, doc)
    rc.audit("records.document_view", target_type="records_document",
             target_id=doc["id"], meta={"doc_kind": doc["doc_kind"], "what": "text"})
    return {"document": _custody_view(doc),
            "text": got["text"] if got else None,
            "pages": got["pages"] if got else [],
            "has_preview": doc["doc_kind"] in ("pdf", "image")}


def document_preview(rc):
    """GET /api/records/documents/{id}/preview?page=N — one page of a stored
    PDF or picture as a PNG, to show the original beside its text."""
    store = _store(rc)
    doc = _doc_or_404(store, rc.path["doc_id"])
    if doc["doc_kind"] not in ("pdf", "image"):
        raise NotFoundE("no preview for this kind of file")
    try:
        page = max(1, min(int(rc.query.get("page") or 1), docread.MAX_PDF_PAGES))
    except ValueError:
        raise BadRequest("page must be a number") from None
    try:
        data = rc.blobs.get(rc.user.id, doc["blob_id"])
    except BlobNotFound as e:
        raise NotFoundE("backing blob missing") from e
    png = docread.render_preview(data, page)
    if png is None:
        raise NotFoundE("this page cannot be shown")
    rc.audit("records.document_view", target_type="records_document",
             target_id=doc["id"], meta={"doc_kind": doc["doc_kind"], "what": "preview"})
    return raw(png, "image/png")


def update_document(rc):
    """PATCH /api/records/documents/{id} {label} — the person's own name for
    a document (it replaces the one BALM gave it)."""
    rc.consent.require("store")
    store = _store(rc)
    doc = _doc_or_404(store, rc.path["doc_id"])
    body = rc.json()
    if "label" not in body:
        raise BadRequest("label is required")
    try:
        doc = store.update_document_meta(doc["id"], label=body.get("label"),
                                         read={"label_auto": False} if doc["read"] else None)
    except engine.BadParam as e:
        raise BadRequest(str(e)) from e
    rc.audit("records.document_update", target_type="records_document",
             target_id=doc["id"], meta={"doc_kind": doc["doc_kind"]})
    # its "Document added" entry on the timeline carries the name the person
    # gave it (the file's name again when they took theirs away). Only here:
    # the name BALM gives a document after reading it does not rewrite the
    # entry, which would change its id under a review that was just started.
    title = f"{_DOC_ADDED}{(doc['label'] or doc['filename'] or '')[:80]}"[:120]
    follow(rc.user.id, card="records", ref_type="records_item", ref_id=doc["id"], kind="document",
           says=lambda e: (e["occurred_at"], title) if e["title"].startswith(_DOC_ADDED) else None)
    return {"document": _custody_view(doc)}


def search(rc):
    """GET /api/records/search?q= — full-text search across the documents
    that were read (every word must be in the document)."""
    store = _store(rc)
    docs = store.list_documents()
    texts = reader.all_texts(rc.blobs, rc.user.id, docs)
    try:
        hits = engine.search_texts(docs, texts, rc.query.get("q") or "")
    except engine.BadParam as e:
        raise BadRequest(str(e)) from e
    rc.audit("records.search", target_type="records",
             meta={"hits": len(hits), "documents": len(texts)})
    return {"hits": hits, "count": len(hits), "documents_read": len(texts),
            "documents": len(docs)}


# ------------------------------------------------------ the confirm queue
def _proposal_view(p: dict, docs: dict) -> dict:
    d = docs.get(p["document_id"])
    out = dict(p)
    out["document"] = ({"id": d["id"], "filename": d["filename"], "label": d["label"],
                        "doc_kind": d["doc_kind"]} if d else None)
    return out


def list_proposals(rc):
    """GET /api/records/proposals?document_id=&status= — entries BALM read
    from documents (status defaults to pending: the ones waiting to be
    checked). Each carries the words of the document it came from."""
    store = _store(rc)
    status = rc.query.get("status") or "pending"
    try:
        found = store.list_proposals(document_id=rc.query.get("document_id") or None,
                                     status=None if status == "all" else status)
    except engine.BadParam as e:
        raise BadRequest(str(e)) from e
    docs = {d["id"]: d for d in store.list_documents()}
    return {"proposals": [_proposal_view(p, docs) for p in found], "count": len(found)}


def _edits(p: dict, body: dict) -> dict:
    """The person's changes to a proposal, by field."""
    out = {}
    if isinstance(body.get("display"), str) and body["display"].strip():
        out["display"] = body["display"].strip()
    if "effective_dt" in body:
        out["effective_dt"] = body["effective_dt"] or None
    if isinstance(body.get("status"), str) and body["status"].strip():
        out["item_status"] = body["status"].strip()
    if isinstance(body.get("value"), dict):
        out["value"] = {**(p["value"] or {}), **body["value"]}
    return out


def _labs_hand_off(rc, store, doc: dict) -> dict:
    """Give a lab report to the Labs reader (its own two readers and its own
    confirm queue): the stored file when Labs can open it (PDF, PNG, JPEG,
    comma-separated values), otherwise the text BALM read, printed to a PDF."""
    if "labs.intake" not in getattr(rc.app.state, "lane_jobs", {}):
        raise BadRequest("the Labs card is not available on this server")
    from balm.lanes.labs.engine import store as labs_store  # noqa: PLC0415

    already = _sent_to_labs(rc, doc)
    if already:  # one Labs report per document: this file is already there
        return {"card": "labs", "id": already["id"], "job_id": already.get("job_id") or "", "already": True}
    name = doc["filename"] or "record"
    blob_id, mime = doc["blob_id"], doc["mime"]
    if mime in ("image/png", "image/jpeg"):
        rc.consent.require("ai_processing")  # Labs reads a picture with the vision model only
    elif mime == "application/pdf":
        pass
    elif mime == "text/csv":
        name = name if name.lower().endswith(".csv") else name + ".csv"
    else:
        got = reader.load_text(rc.blobs, rc.user.id, doc)
        if not got or not got["text"].strip():
            raise BadRequest("this document has no text to send to Labs")
        ref = rc.blobs.put(rc.user.id, "labs_report", reader.text_pdf(got["text"]),
                           mime="application/pdf", name_hint=name + ".pdf")
        blob_id, mime, name = ref.id, "application/pdf", name + ".pdf"
    report_id = labs_store.new_id("r")
    labs_store.save_report(
        rc.db, rc.ukey, rc.user.id, report_id, source_kind="file",
        status="pending", job_id=None,
        payload={"filename": name, "blob_id": blob_id})
    job_id = rc.jobs.submit("labs.intake", rc.user.id, {
        "report_id": report_id, "blob_id": blob_id, "filename": name, "mime": mime})
    labs_store.set_report_job_id(rc.db, rc.user.id, report_id, job_id)
    store.update_document_meta(doc["id"], ocr_status="requested", ocr_job_id=job_id)
    rc.audit("records.ocr_request", target_type="records_document",
             target_id=doc["id"], meta={"status": "requested"})
    return {"card": "labs", "id": report_id, "job_id": job_id}


def _link(store, doc: dict, card: str, ref_id: str, kind: str) -> None:
    links = [k for k in doc["links"] if not (k["card"] == card and k["id"] == ref_id)]
    store.update_document_meta(doc["id"], links=links + [{"card": card, "id": ref_id, "kind": kind}])


def _make_record(rc, store, p: dict, doc: dict, edits: dict, body: dict) -> tuple[dict, dict | None]:
    """Make the record a proposal stands for, in the card it belongs to.
    -> (what was made, the Records item when one was)."""
    item = None
    if p["target"] == "item":
        spec = {"kind": p["kind"], "display": edits.get("display", p["display"]),
                "status": edits.get("item_status", p["item_status"]),
                "effective_dt": edits.get("effective_dt", p["effective_dt"]),
                "value": edits.get("value", p["value"]),
                "code": p["code"], "code_system": p["code_system"], "source": "upload"}
        item = _add_item(rc, spec, doc["id"], read_from_document=True)
        result = {"card": "records", "id": item["id"]}
    elif p["target"] == "visit":
        if "visit" not in _installed(rc):
            raise BadRequest("the Visits card is not available on this server")
        from balm.lanes.visit import routes as visit_routes  # noqa: PLC0415

        fields = dict(p["value"] or {})
        for k in ("facility", "provider", "reason", "summary"):
            if isinstance(body.get(k), str):
                fields[k] = body[k]
        made = visit_routes.create_visit(_Sub(rc, body={
            "visit_date": edits.get("effective_dt", p["effective_dt"]),
            "facility": fields.get("facility") or "", "provider": fields.get("provider") or "",
            "reason": fields.get("reason") or "", "summary": fields.get("summary") or ""}))["visit"]
        result = {"card": "visit", "id": made["id"], "attached": False}
        try:  # the document is the visit's note: attach it, so the visit is not left without one
            data = rc.blobs.get(rc.user.id, doc["blob_id"])
            visit_routes.add_attachments(_Sub(rc, path={"visit_id": made["id"]}, files=[
                Upload("file", doc["filename"] or "record", doc["mime"], data)]))
            result["attached"] = True
        except Exception:  # noqa: BLE001 — the visit stands; the page says the file was not attached
            result["attached"] = False
        _link(store, doc, "visit", made["id"], "visit")
    elif p["target"] == "labs":
        result = _labs_hand_off(rc, store, doc)
        _link(store, store.get_document(doc["id"]), "labs", result["id"], "lab_report")
    else:  # imaging_report
        if "imaging" not in _installed(rc):
            raise BadRequest("the Imaging card is not available on this server")
        from balm.lanes.imaging import routes as imaging_routes  # noqa: PLC0415

        study_id = str((p["extra"] or {}).get("study_id") or "")
        got = reader.load_text(rc.blobs, rc.user.id, doc)
        if not study_id or not got or not got["text"].strip():
            raise BadRequest("this report can no longer be linked; read the document again")
        head = f"Radiologist's report (from the document \"{(doc['filename'] or 'record')[:120]}\" in Records):\n"
        imaging_routes.add_note(_Sub(rc, path={"study_id": study_id},
                                     body={"text": (head + got["text"])[:8000]}))
        result = {"card": "imaging", "id": study_id}
        _link(store, doc, "imaging", study_id, "imaging_report")
    return result, item


def confirm_proposal(rc):
    """POST /api/records/proposals/{id}/confirm {display?, status?,
    effective_dt?, value?, facility?, provider?, reason?, summary?} — make the
    proposed entry a record, with the person's edits if any:

      problem, allergy, medication, immunization, procedure -> an item in
        Records, linked to the document (source "upload");
      visit -> a visit in Visits, with the document attached to it;
      labs -> the report handed to the Labs reader;
      imaging_report -> the report's text as a note on its study in Imaging.
    """
    # All targets write synchronously on this connection. Even Labs only
    # enqueues a database job: no worker can see it before this commit.
    # Read the proposal and its current links under the same writer lock.
    with db_mod.tx(rc.db):
        rc.consent.require("store")
        return _confirm_claim(rc, _store(rc))


def _confirm_claim(rc, store):
    try:
        p = store.get_proposal(rc.path["proposal_id"])
    except engine.NotFound as e:
        raise NotFoundE(str(e)) from e
    if p["status"] != "pending":
        raise BadRequest("this entry was already " + p["status"])
    body = rc.json()
    edits = _edits(p, body)
    doc = _doc_or_404(store, p["document_id"])
    try:
        store.claim_proposal(p["id"])
    except engine.NotFound as e:
        raise NotFoundE(str(e)) from e
    except engine.BadParam as e:
        raise BadRequest(str(e)) from e
    # Any failure rolls back both the claim and all downstream writes.
    result, item = _make_record(rc, store, p, doc, edits, body)
    try:
        done = store.resolve_proposal(p["id"], "confirmed", result=result, changes=edits)
    except engine.NotFound as e:  # the document was deleted while its record was made
        raise NotFoundE(str(e)) from e
    except engine.BadParam as e:
        raise BadRequest(str(e)) from e
    rc.audit("records.proposal_confirm", target_type="records_document",
             target_id=doc["id"],
             meta={"kind": p["kind"], "source": p["source"], "edited": bool(edits),
                   "card": result["card"]})
    out = {"proposal": done, "created": result}
    if item is not None:
        out["item"] = _with_provenance(rc, item)
    return out


def dismiss_proposal(rc):
    """POST /api/records/proposals/{id}/dismiss — "this is wrong" or "not
    needed": the entry leaves the queue and no record is made."""
    rc.consent.require("store")
    store = _store(rc)
    try:
        p = store.get_proposal(rc.path["proposal_id"])
        done = store.resolve_proposal(p["id"], "dismissed")
    except engine.NotFound as e:
        raise NotFoundE(str(e)) from e
    except engine.BadParam as e:
        raise BadRequest(str(e)) from e
    rc.audit("records.proposal_dismiss", target_type="records_document",
             target_id=p["document_id"], meta={"kind": p["kind"], "source": p["source"]})
    return {"proposal": done}


# --------------------------------------------------------------- summary
def summary(rc):
    """GET /api/records/summary — page-head numbers (own registry only)."""
    store = _store(rc)
    out = store.counts()
    out["to_check"] = store.pending_count()
    return out


def card_summary(rc):
    """CardSpec.summary for the home tile (CONTRACT §6 TileData rows).

    Real DB fetch inside the 2 s budget; any failure is surfaced by the
    core timeout wrapper as error=unavailable — this function additionally
    reports a degraded badge when the registry is unreachable mid-query.
    """
    try:
        c = _store(rc).counts()
    except Exception:  # noqa: BLE001 — degrade, never break the home page
        return {"rows": [{"label": "Records", "value": "—",
                          "hint": "could not be loaded"}],
                "source": "balm records db", "as_of": _now(), "stale": True,
                "error": None,
                "badge": {"text": "db error", "tone": "fail"}}
    by_kind = c["by_kind"]
    rows = [
        {"label": "Total items", "value": str(c["total"]),
         "hint": "across all kinds"},
        {"label": "Conditions", "value": str(by_kind["problem"])},
        {"label": "Allergies", "value": str(by_kind["allergy"])},
        {"label": "Medications", "value": str(by_kind["medication"])},
        {"label": "Vaccines",
         "value": str(by_kind["immunization"])},
        {"label": "Documents", "value": str(c["documents"]),
         "hint": "stored files"},
    ]
    out = {"rows": rows, "source": "balm records db", "as_of": _now(),
           "stale": False, "error": None}
    try:
        waiting = _store(rc).pending_count()
    except Exception:  # noqa: BLE001 — the tile stands without this row
        waiting = 0
    if waiting:
        rows.append({"label": "To check", "value": str(waiting),
                     "hint": "read from your documents"})
    if c["last_added"]:
        rows.append({"label": "Last added", "value": c["last_added"][:10]})
    return out


# ----------------------------------------------------------- helpers/E1
def _custody_view(doc: dict) -> dict:
    """Provenance fields the D7 custody pattern shows; secrets stay out.
    With them, where the document's text stands: `read_state` (text_read,
    reading, no_text, could_not_read), how it was read, whether only part of
    it was, the reason code when there is no text, and the same in plain
    words (`read_state_words`, `read_can_do`)."""
    out = {k: doc.get(k) for k in
           ("id", "doc_kind", "mime", "size", "sha256", "received_at",
            "filename", "label", "ocr_status", "ocr_job_id",
            "entered_by_name", "import_report", "read", "links",
            "text_chars", "to_check")}
    state = engine.describe_read_state(doc)
    for k in ("read_state", "read_how", "read_in_part", "read_in_part_note", "read_reason",
              "read_state_words", "read_can_do"):
        out[k] = state[k]
    return out


def _with_provenance(rc, item: dict, docs: dict | None = None) -> dict:
    """Attach the D7 provenance line data (source doc + received-at + who)."""
    prov = {"source": item["source"], "received_at": item["created"],
            "entered_by": item["entered_by_name"] or item["entered_by"],
            "document_id": item["document_id"]}
    if item["document_id"]:
        if docs is not None:
            d = docs.get(item["document_id"])
        else:
            try:
                d = _store(rc).get_document(item["document_id"])
            except engine.NotFound:
                d = None
        if d:
            prov["document"] = {"id": d["id"], "doc_kind": d["doc_kind"],
                                "filename": d["filename"],
                                "sha256": d["sha256"][:16],
                                "received_at": d["received_at"]}
    item = dict(item)
    item["provenance"] = prov
    return item


def _emit(rc, item: dict, title: str, *, kind: str | None = None,
          ref_id: str | None = None) -> None:
    rc.timeline.emit(
        rc.user.id,
        card="records",
        kind=kind or item["kind"],
        occurred_at=item.get("effective_dt") or _now(),
        title=title[:120],
        ref_type="records_item",
        ref_id=ref_id or item["id"],
    )


def _forget(rc, ref_id: str) -> None:
    """A deleted item or document leaves the timeline too (both kinds of entry
    were written by _emit with ref_type "records_item")."""
    rc.timeline.remove(rc.user.id, card="records", ref_type="records_item",
                       ref_id=ref_id)


def _entries_read(proposals: list[dict]) -> list[dict]:
    """Proposed entries for the export: what BALM read, the words it came
    from and the person's answer. No id keys (see build_documents_json)."""
    return [{"entry": p["kind"], "answer": p["status"], "name": p["display"],
             "date": p["effective_dt"], "detail": p["value"], "words": p["quote"],
             "found_by": p["source"],
             "made": (p["result"] or {}).get("card") if p["result"] else None}
            for p in proposals]


def account_export(rc) -> dict[str, bytes]:
    """ERRATA E1 lane export hook — network-free files under records/.

    documents.json carries, for every document that was read, what kind of
    document it is and its text in parts (`text_parts`), so the cards that
    read this export (the swarm, the image read) get the document's content
    and not only its file name. Every row says where the document's text
    stands (`read_state`, `has_text`); a row without text says so in fixed
    words and carries nothing taken from the document's content
    (engine.build_documents_json). Nothing is queued or written here."""
    store = engine.Store(rc.user.id, rc.db, rc.ukey)
    items = store.list()
    docs = store.list_documents()
    blobs = getattr(rc, "blobs", None)
    texts = {}
    if blobs is not None:
        try:
            texts = reader.all_texts(blobs, rc.user.id, docs)
        except Exception:  # noqa: BLE001 — the export stands without the texts
            texts = {}
    by_doc: dict[str, list] = {}
    for p in store.list_proposals():
        by_doc.setdefault(p["document_id"], []).append(p)
    for d in docs:
        if by_doc.get(d["id"]):
            d["entries_read"] = _entries_read(by_doc[d["id"]])
    workspace = atlas.archive(rc)
    return {
        **({"atlas.json": workspace["atlas.json"]} if workspace else {}),
        "documents.json": engine.build_documents_json(docs, texts),
        "items.json": engine.build_items_json(items),
        "items.fhir.json": engine.build_fhir_json(items),
    }


def _startup() -> int:
    """H5: seal rows from before, ahead of any request or job; returns how
    many were converted, as engine.migrate_at_rest does. Then queue the
    documents whose text was never read (one job row per person; nothing is
    read here, and a failure to queue never stops start-up)."""
    converted = engine.migrate_at_rest()
    textread.queue_backlog()
    return converted


LANE = Lane(
    id="records",
    title="Records",
    card=CardSpec(kind="records", title="Records", summary=card_summary),
    routes=[
        Route("GET", "atlas", atlas.view),
        Route("POST", "atlas/semantic", semantic.handle),
        Route("POST", "atlas", atlas.write),
        Route("POST", "atlas/suggest", atlas.suggest),
        Route("POST", "atlas/export", atlas.export_notes),
        Route("POST", "atlas/import", atlas.import_notes, upload=True),
        Route("POST", "items", create_item),
        Route("GET", "items", list_items),
        Route("GET", "items/{item_id}", get_item),
        Route("PATCH", "items/{item_id}", update_item),
        Route("DELETE", "items/{item_id}", delete_item),
        Route("POST", "fhir", fhir_import),
        Route("GET", "export/fhir", fhir_export),
        Route("POST", "documents", upload_document, upload=True),
        Route("GET", "documents", list_documents),
        Route("GET", "documents/{doc_id}", get_document),
        Route("GET", "documents/{doc_id}/file", document_file),
        Route("PATCH", "documents/{doc_id}", update_document),
        Route("DELETE", "documents/{doc_id}", delete_document),
        Route("POST", "documents/{doc_id}/ocr", request_ocr),
        Route("POST", "documents/{doc_id}/read", request_read),
        Route("GET", "documents/{doc_id}/text", document_text),
        Route("GET", "documents/{doc_id}/preview", document_preview),
        Route("GET", "jobs/{job_id}", job_status),
        Route("GET", "proposals", list_proposals),
        Route("POST", "proposals/{proposal_id}/confirm", confirm_proposal),
        Route("POST", "proposals/{proposal_id}/dismiss", dismiss_proposal),
        Route("GET", "search", search),
        Route("GET", "summary", summary),
    ],
    migrations=engine.MIGRATIONS,
    jobs={reader.JOB_KIND: reader.read_job, textread.JOB_KIND: textread.text_job},
    export=account_export,
    on_startup=_startup,
    on_user_delete=user_delete_hook("records_atlas_vectors", "records_atlas", "records_items", "records_documents"),
)
