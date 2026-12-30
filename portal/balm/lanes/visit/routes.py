"""balm.lanes.visit.routes — Visits / encounters log API (CONTRACT §8, E11).

Adding and changing require the `store` consent scope; reads are the
member's own rows only; deleting a visit, an attachment or a follow-up never
needs a consent (deleting your own data works with every consent
withdrawn). Ownership: every store query is scoped to rc.user.id — another
member's (or an admin's) row is a 404 (engine.NotFound), never a 403.

Delete visit = crypto-shred of every attachment blob (BlobStore.delete)
after the row delete commits. Attachment download streams through
BlobStore.get (owner-checked there too).

Attachments. The type kept for a file is what its bytes say it is
(balm.core.docread.sniff), never the type the browser declared. A stored
file is only ever handed back as a download of an opaque file
(application/octet-stream, Content-Disposition: attachment), whatever it
is, so nothing a person uploaded is ever shown by the browser as a page.
Its name travels in the header in the encoded form (RFC 6266 filename*)
beside a plain-letters fallback, so a name in any script works and no name
can add to or break out of the header.

Audit rows carry counts and ids minted here: never a visit's date, a due
date or a file name.

Timeline (V-TIMELINE conventions): kind="visit" occurred_at=visit_date;
kind="followup" occurred_at=due date (future-dated); kind="attachment"
occurred_at=now.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timezone
from urllib.parse import quote

from starlette.responses import Response

from balm.core import docread
from balm.core.blobs import BlobNotFound
from balm.core.lanes import CardSpec, Lane, Route
from balm.core.web import BadRequest, NotFoundE

from . import engine
from balm.lanes.lifecycle import user_delete_hook
from balm.lanes.timeline_follow import follow


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _store(rc) -> engine.Store:
    return engine.Store(rc.user.id, rc.db, rc.ukey)


def _bad(e: engine.BadParam) -> BadRequest:
    return BadRequest(str(e))


def _visit_or_404(fn, *args):
    try:
        return fn(*args)
    except engine.NotFound as e:
        raise NotFoundE(str(e)) from e


# ------------------------------------------------- attachment downloads
DOWNLOAD_MIME = "application/octet-stream"
DOWNLOAD_NAME_MAX = 150
_NOT_PLAIN = re.compile(r"[^A-Za-z0-9._ -]+")
_PLAIN_EXT = re.compile(r"[A-Za-z0-9]{1,10}")


def download_name(name) -> str:
    """A stored file name as it may be offered for saving: no control or
    invisible characters (line breaks, direction overrides), no path
    separators, no leading dots, 150 characters at most; "attachment" when
    nothing is left."""
    text = "".join(ch for ch in unicodedata.normalize("NFC", str(name or ""))
                   if unicodedata.category(ch)[0] != "C")
    text = " ".join(text.replace("/", "_").replace("\\", "_").split())
    text = text.lstrip(". ")[:DOWNLOAD_NAME_MAX].rstrip(". ")
    return text or "attachment"


def content_disposition(name) -> str:
    """Content-Disposition for a stored file: always `attachment`. The name
    is given twice (RFC 6266): a fallback of plain letters, digits, dot,
    dash, underscore and space inside the quotes, and the real name
    percent-encoded as UTF-8 in filename*. Neither form can hold a quote, a
    semicolon, a backslash or a line break, so the name cannot end the
    parameter or start another header."""
    clean = download_name(name)
    stem, dot, ext = clean.rpartition(".")
    if not dot or not _PLAIN_EXT.fullmatch(ext):
        stem, ext = clean, ""
    plain = _NOT_PLAIN.sub("_", stem).strip("_. ") or "attachment"
    if ext:
        plain += "." + ext
    return f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(clean, safe='')}"


def _download(data: bytes, name) -> Response:
    return Response(bytes(data), media_type=DOWNLOAD_MIME,
                    headers={"Content-Disposition": content_disposition(name)})


# ----------------------------------------------------------------- visits
def list_visits(rc):
    """GET /api/visit/visits?q=&year= — own visits, newest first."""
    try:
        q = engine.check_query(rc.query.get("q"))
        year = engine.check_year(rc.query.get("year"))
    except engine.BadParam as e:
        raise _bad(e)
    visits = _store(rc).list(q=q, year=year)
    return {"visits": visits, "count": len(visits),
            "years": sorted({v["visit_date"][:4] for v in visits},
                            reverse=True)}


def create_visit(rc):
    """POST /api/visit/visits {visit_date, facility?, provider?,
    provider_contact_id?, reason?, summary?}."""
    rc.consent.require("store")
    try:
        visit = _store(rc).create(rc.json())
    except engine.BadParam as e:
        raise _bad(e)
    rc.audit("visit.create", target_type="visit", target_id=visit["id"])
    rc.timeline.emit(
        rc.user.id, card="visit", kind="visit",
        occurred_at=visit["visit_date"],
        title=engine.timeline_title(visit),
        ref_type="visit", ref_id=visit["id"],
    )
    return {"visit": visit}


def get_visit(rc):
    """GET /api/visit/visits/{id} — decrypted detail + follow-ups +
    attachment metadata (names/sizes from the owner-scoped BlobStore)."""
    store = _store(rc)
    visit = _visit_or_404(store.get, rc.path["visit_id"])
    followups = _visit_or_404(store.list_followups, visit["id"])
    attachments = []
    for a in _visit_or_404(store.list_attachments, visit["id"]):
        att = dict(a)
        try:
            m = rc.blobs.meta(rc.user.id, a["blob_id"])
            att.update({"name": m.name or a["blob_id"][:12],
                        "size": m.size, "mime": m.mime})
        except BlobNotFound:
            att.update({"name": None, "size": None, "mime": None,
                        "missing": True})
        attachments.append(att)
    visit = {**visit,
             "n_attachments": len(attachments),
             "n_followups": len(followups),
             "n_followups_open": sum(1 for f in followups if not f["done"])}
    return {"visit": visit, "followups": followups,
            "attachments": attachments}


def update_visit(rc):
    """PATCH /api/visit/visits/{id} — merge detail fields / visit_date."""
    rc.consent.require("store")
    try:
        visit = _visit_or_404(_store(rc).update,
                              rc.path["visit_id"], rc.json())
    except engine.BadParam as e:
        raise _bad(e)
    rc.audit("visit.update", target_type="visit", target_id=visit["id"])
    # the visit's own timeline entry carries its name and its day as they are
    # now (its follow-ups and attachments have entries of their own)
    follow(rc.user.id, card="visit", ref_type="visit", ref_id=visit["id"], kind="visit",
           says=lambda e: (visit["visit_date"], engine.timeline_title(visit)))
    return {"visit": visit}


def _shred(rc, blob_id: str) -> bool:
    try:
        rc.blobs.delete(rc.user.id, blob_id)
        return True
    except BlobNotFound:
        return False


def delete_visit(rc):
    """DELETE /api/visit/visits/{id} — crypto-shred attachments, drop rows
    (no consent needed to delete)."""
    store = _store(rc)
    try:
        info = store.delete(rc.path["visit_id"])
    except engine.NotFound as e:
        raise NotFoundE(str(e)) from e
    shredded = sum(1 for b in info["blob_ids"] if _shred(rc, b))
    rc.audit("visit.delete", target_type="visit", target_id=info["id"],
             meta={"attachments": shredded, "followups": info["followups"]})
    # the visit, its follow-ups and its attachments leave the timeline with it
    rc.timeline.remove(rc.user.id, card="visit", ref_type="visit", ref_id=info["id"])
    return {"deleted": info["id"], "attachments_shredded": shredded,
            "followups_deleted": info["followups"]}


# ------------------------------------------------------------ attachments
def add_attachments(rc):
    """POST /api/visit/visits/{id}/attachments (multipart, field `file`)."""
    rc.consent.require("store")
    store = _store(rc)
    visit = _visit_or_404(store.get, rc.path["visit_id"])
    files = rc.files()
    if not files:
        raise BadRequest("no files uploaded")
    blob_ids: list[str] = []
    names: list[str] = []
    for f in files:
        # the type is told from the bytes; what the browser declared is not kept
        mime = docread.sniff(f.data).mime
        ref = rc.blobs.put(rc.user.id, "visit", f.data, mime=mime,
                           name_hint=(f.filename or "")[:200] or None)
        blob_ids.append(ref.id)
        names.append(ref.name or ref.id[:12])
    try:
        rows = store.add_attachments(visit["id"], blob_ids)
    except engine.LimitReached as e:
        for b in blob_ids:  # roll back the just-put blobs
            _shred(rc, b)
        raise _bad(e)
    except engine.BadParam as e:
        for b in blob_ids:
            _shred(rc, b)
        raise _bad(e)
    rc.audit("visit.attach", target_type="visit", target_id=visit["id"],
             meta={"files": len(rows)})
    for name in names:
        rc.timeline.emit(
            rc.user.id, card="visit", kind="attachment",
            occurred_at=_now(),
            title=f"Visit attachment: {name}"[:engine.TITLE_MAX],
            ref_type="visit", ref_id=visit["id"],
        )
    return {"attachments": rows, "count": len(rows)}


def list_attachments(rc):
    """GET /api/visit/visits/{id}/attachments — metadata only."""
    store = _store(rc)
    visit = _visit_or_404(store.get, rc.path["visit_id"])
    out = []
    for a in _visit_or_404(store.list_attachments, visit["id"]):
        att = dict(a)
        try:
            m = rc.blobs.meta(rc.user.id, a["blob_id"])
            att.update({"name": m.name or a["blob_id"][:12],
                        "size": m.size, "mime": m.mime})
        except BlobNotFound:
            att.update({"name": None, "size": None, "mime": None,
                        "missing": True})
        out.append(att)
    return {"attachments": out, "count": len(out)}


def download_attachment(rc):
    """GET /api/visit/visits/{id}/attachments/{att_id}/file — the stored
    bytes, always as a download of an opaque file (see the module notes)."""
    store = _store(rc)
    att = _visit_or_404(store.attachment_row,
                        rc.path["visit_id"], rc.path["att_id"])
    try:
        data = rc.blobs.get(rc.user.id, att["blob_id"])
        m = rc.blobs.meta(rc.user.id, att["blob_id"])
    except BlobNotFound as e:
        raise NotFoundE("attachment blob is gone") from e
    rc.audit("visit.download", target_type="blob",
             target_id=att["blob_id"], meta={"visit": att["visit_id"]})
    return _download(data, m.name or att["blob_id"][:12])


def delete_attachment(rc):
    """DELETE /api/visit/visits/{id}/attachments/{att_id} — shred the blob
    (no consent needed to delete)."""
    store = _store(rc)
    try:
        blob_id = store.delete_attachment(rc.path["visit_id"],
                                          rc.path["att_id"])
    except engine.NotFound as e:
        raise NotFoundE(str(e)) from e
    try:  # the name its timeline entry was written with (before the shred)
        name = rc.blobs.meta(rc.user.id, blob_id).name or blob_id[:12]
    except BlobNotFound:
        name = blob_id[:12]
    shredded = _shred(rc, blob_id)
    rc.audit("visit.detach", target_type="blob", target_id=blob_id,
             meta={"visit": rc.path["visit_id"]})
    rc.timeline.remove(rc.user.id, card="visit", ref_type="visit",
                       ref_id=rc.path["visit_id"], kind="attachment",
                       title=f"Visit attachment: {name}"[:engine.TITLE_MAX], limit=1)
    return {"deleted": rc.path["att_id"], "blob_shredded": shredded}


# -------------------------------------------------------------- followups
def add_followup(rc):
    """POST /api/visit/visits/{id}/followups {text, due} — emits a
    future-dated timeline event (kind="followup", occurred_at=due)."""
    rc.consent.require("store")
    store = _store(rc)
    visit = _visit_or_404(store.get, rc.path["visit_id"])
    body = rc.json()
    try:
        fup = store.add_followup(visit["id"], body.get("text"),
                                 body.get("due"))
    except engine.BadParam as e:
        raise _bad(e)
    rc.audit("visit.followup_add", target_type="visit", target_id=visit["id"])
    rc.timeline.emit(
        rc.user.id, card="visit", kind="followup",
        occurred_at=fup["due"],
        title=f"Follow-up: {fup['text']}"[:engine.TITLE_MAX],
        ref_type="visit", ref_id=visit["id"],
    )
    return {"followup": fup}


def list_followups(rc):
    """GET /api/visit/visits/{id}/followups."""
    store = _store(rc)
    visit = _visit_or_404(store.get, rc.path["visit_id"])
    return {"followups": _visit_or_404(store.list_followups, visit["id"])}


def update_followup(rc):
    """PATCH /api/visit/followups/{fid} {done} — toggle completion."""
    rc.consent.require("store")
    body = rc.json()
    try:
        done = engine.check_done(body.get("done"))
        fup = _visit_or_404(_store(rc).set_followup_done,
                            rc.path["fup_id"], done)
    except engine.BadParam as e:
        raise _bad(e)
    rc.audit("visit.followup_done" if done else "visit.followup_reopen",
             target_type="visit", target_id=fup["visit_id"])
    return {"followup": fup}


def delete_followup(rc):
    """DELETE /api/visit/followups/{fid} (no consent needed to delete)."""
    store = _store(rc)
    try:
        fup = _visit_or_404(store.get_followup, rc.path["fup_id"])
        _visit_or_404(store.delete_followup, rc.path["fup_id"])
    except engine.NotFound as e:
        raise NotFoundE(str(e)) from e
    rc.audit("visit.followup_delete", target_type="followup",
             target_id=rc.path["fup_id"])
    rc.timeline.remove(rc.user.id, card="visit", ref_type="visit",
                       ref_id=fup["visit_id"], kind="followup", occurred_at=fup["due"],
                       title=f"Follow-up: {fup['text']}"[:engine.TITLE_MAX], limit=1)
    return {"deleted": rc.path["fup_id"]}


# ------------------------------------------------------- summary + export
def summary(rc):
    """GET /api/visit/summary — page-head numbers (own visits only)."""
    return _store(rc).summary(_today())


def card_summary(rc):
    """CardSpec.summary for the home tile (CONTRACT §6 TileData rows)."""
    s = _store(rc).summary(_today())
    rows = []
    if s["next_upcoming"]:
        rows.append({
            "label": "Next due",
            "value": s["next_upcoming"]["date"],
            "hint": (f"{s['next_upcoming']['kind']} — "
                     f"{s['next_upcoming']['label']}")[:80],
        })
    if s["last_visit"]:
        rows.append({
            "label": "Last visit",
            "value": s["last_visit"]["date"],
            "hint": (s["last_visit"]["facility"] or "")[:80] or None,
        })
    rows.append({"label": "Visits logged", "value": str(s["visits"]),
                 "hint": f"{s['this_year']} this year"})
    rows.append({"label": "Open follow-ups", "value": str(s["followups_open"])})
    rows.append({"label": "Attachments", "value": str(s["attachments"])})
    out = {
        "rows": rows[:6],
        "source": "balm visits db",
        "as_of": s["as_of"],
        "stale": False,
        "error": None,
    }
    if s["followups_overdue"]:
        out["badge"] = {"text": f"{s['followups_overdue']} overdue",
                        "tone": "hold"}
    return out


def account_export(rc) -> dict:
    """ERRATA E1 lane export hook — network-free files under visit/."""
    store = _store(rc)
    visits = store.list()
    followups: dict = {}
    for v in visits:
        followups[v["id"]] = store.list_followups(v["id"])
    attachments = []
    for v in visits:
        attachments.extend(store.list_attachments(v["id"]))
    meta_by_blob = {}
    for a in attachments:
        try:
            meta_by_blob[a["blob_id"]] = rc.blobs.meta(rc.user.id,
                                                       a["blob_id"])
        except BlobNotFound:
            pass
    return {
        "visits.json": engine.build_visits_json(visits, followups),
        "followups.txt": engine.build_followups_txt(visits, followups),
        "attachments.json": engine.build_attachments_json(attachments,
                                                          meta_by_blob),
    }


LANE = Lane(
    id="visit",
    title="Visits",
    card=CardSpec(kind="visit", title="Visits", summary=card_summary),
    routes=[
        Route("GET", "visits", list_visits),
        Route("POST", "visits", create_visit),
        Route("GET", "visits/{visit_id}", get_visit),
        Route("PATCH", "visits/{visit_id}", update_visit),
        Route("DELETE", "visits/{visit_id}", delete_visit),
        Route("POST", "visits/{visit_id}/attachments", add_attachments,
              upload=True),
        Route("GET", "visits/{visit_id}/attachments", list_attachments),
        Route("GET", "visits/{visit_id}/attachments/{att_id}/file",
              download_attachment),
        Route("DELETE", "visits/{visit_id}/attachments/{att_id}",
              delete_attachment),
        Route("POST", "visits/{visit_id}/followups", add_followup),
        Route("GET", "visits/{visit_id}/followups", list_followups),
        Route("PATCH", "followups/{fup_id}", update_followup),
        Route("DELETE", "followups/{fup_id}", delete_followup),
        Route("GET", "summary", summary),
    ],
    migrations=engine.MIGRATIONS,
    jobs={},
    export=account_export,
    on_startup=engine.migrate_at_rest,  # H5: seals rows from before, ahead of any request or job
    on_user_delete=user_delete_hook("visit_followups", "visit_attachments", "visit_visits"),
)
