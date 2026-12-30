"""balm.lanes.proof.routes — Proof & integrity card API (CONTRACT §8, E11).

Views (all member-scoped unless noted):
  GET  /api/proof/audit            filtered "who touched my data" slice
  GET  /api/proof/chain            slice chain-ok badge (admin: + global)
  GET  /api/proof/anchors          the caller's anchor checkpoints
  GET  /api/proof/proof/{seq}      RFC 6962 inclusion proof for OWN event
  GET  /api/proof/records          selectable records (own blobs)
  POST /api/proof/packs            build evidence pack (job proof.pack)
  GET  /api/proof/packs            pack job history
  GET  /api/proof/packs/{job_id}   status; ?download=1 = ONE-TIME zip
  DEL  /api/proof/packs/{job_id}   shred the pack blob
  GET  /api/proof/verifier         standalone verifiers (pack | proof)
  GET  /api/proof/summary          page-head numbers
  GET  /api/proof/admin/chain      admin: global verify + last anchor root

Ownership: every audit read goes through audit.for_subject(rc.user.id) /
service.build_proof(deps, seq, rc.user.id); jobs.get enforces owner; blobs
are owner-checked by BlobStore. Foreign rows/jobs/packs -> 404, never 403.
"""
from __future__ import annotations

import io
import json
import sqlite3
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from balm.anchor import service as anchor_service
from balm.anchor import verify_proof as verify_proof_mod
from balm.anchor.merkle import inclusion_path
from balm.anchor.service import AuditLeaf
from balm.core import audit as core_audit
from balm.core import db as core_db
from balm.core.crypto import require_active_user
from balm.core import timeline as core_timeline
from balm.core.blobs import BlobNotFound, records_only
from balm.core.jobs import JobNotFound
from balm.core.lanes import CardSpec, Lane, Route
from balm.core.web import BadRequest, NotFoundE, ok, raw

from . import engine
from balm.lanes.lifecycle import user_delete_hook

PACK_JOB_KIND = "proof.pack"  # public: CARETEAM duck-types this kind
VERIFY_PACK_SRC = Path(__file__).with_name("verify_pack.py").read_bytes()
VERIFY_PROOF_SRC = Path(verify_proof_mod.__file__).read_bytes()
# A name in the pack for stored files that have none, so the recipient can tell
# what they are (Records stores the text it read from a document without one).
_UNNAMED_KINDS = {"records_text": "text-read-by-balm.json"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------- anchor adapter
class _AuditLeafSource:
    """Read-only adapter over the core audit table for anchor service calls
    (same shape as balm.lanes.anchor.routes._CoreDeps)."""

    def __init__(self, db):
        self.db = db

    def fetch_audit(self, after_seq: int) -> list[AuditLeaf]:
        rows = self.db.execute(
            "SELECT seq, subject_user_id, hash, action FROM audit_log"
            " WHERE seq > ? ORDER BY seq",
            (after_seq,),
        ).fetchall()
        return [AuditLeaf(r["seq"], r["subject_user_id"], r["hash"],
                          r["action"] or "") for r in rows]

    def audit(self, action: str, meta: dict) -> None:
        core_audit.record(None, action, meta=meta)


def _leaves(db) -> list[AuditLeaf]:
    return _AuditLeafSource(db).fetch_audit(0)


def _anchors(db) -> list[dict] | None:
    """Anchor rows or None when the anchor lane's table is absent (visible
    degraded state, never a crash)."""
    try:
        return anchor_service.list_anchors(db, limit=500)
    except sqlite3.OperationalError:
        return None


def _my_events(user_id: str, limit: int = engine.PACK_MAX_EVENTS + 1):
    return core_audit.for_subject(user_id, limit=limit)


def _my_seqs(events: list[dict]) -> list[int]:
    return [e["seq"] for e in events]


def _covering_anchor(anchors: list[dict], seq: int) -> dict | None:
    for a in anchors:
        if int(a["from_seq"]) <= seq <= int(a["to_seq"]):
            return a
    return None


def _user_proofs(db, user_id: str, events: list[dict],
                 anchors: list[dict] | None) -> list[dict]:
    """RFC 6962 inclusion proofs for the caller's anchored events (capped).
    Mirrors balm.anchor.service.build_proof but computes many proofs from
    one leaf fetch, and only ever for events whose subject is the caller."""
    if not anchors:
        return []
    leaves = sorted(_leaves(db), key=lambda l: l.seq)
    by_seq = {l.seq: l for l in leaves}
    out = []
    for ev in sorted(events, key=lambda e: e["seq"]):
        seq = ev["seq"]
        if len(out) >= engine.PACK_MAX_PROOFS:
            break
        leaf = by_seq.get(seq)
        a = _covering_anchor(anchors, seq)
        if leaf is None or a is None or leaf.subject_user_id != user_id:
            continue
        from_seq, to_seq = int(a["from_seq"]), int(a["to_seq"])
        tree = [l for l in leaves if from_seq <= l.seq <= to_seq]
        index = seq - from_seq
        path = inclusion_path(index, [bytes.fromhex(l.hash_hex)
                                      for l in tree])
        out.append({
            "seq": seq,
            "audit_hash": leaf.hash_hex,
            "leaf_index": index,
            "tree_size": len(tree),
            "root": a["root_hex"],
            "path": [p.hex() for p in path],
            "anchor": {"id": int(a["id"]), "txid": a.get("txid"),
                       "mode": a.get("mode"), "status": a.get("status")},
        })
    return out


# ------------------------------------------------------------- view: audit
def audit_view(rc):
    try:
        kind = engine.check_kind(rc.query.get("kind"))
        actor = engine.check_actor(rc.query.get("actor"))
        date_from = engine.check_date(rc.query.get("from"), "from")
        date_to = engine.check_date(rc.query.get("to"), "to")
        limit = engine.check_limit(rc.query.get("limit"))
        before = engine.check_before(rc.query.get("before"))
    except engine.BadParam as e:
        raise BadRequest(str(e)) from e
    events = _my_events(rc.user.id, limit=engine.PACK_MAX_EVENTS)
    # From/To are days on the person's own calendar, as the table shows them
    page, has_more = engine.filter_events(
        events, user_id=rc.user.id, kind=kind, actor=actor,
        date_from=date_from, date_to=date_to, before=before, limit=limit,
        tz=getattr(rc, "tz", "UTC"))
    anchors = _anchors(rc.db)
    anchored = set()
    if anchors:
        for a in anchors:
            lo, hi = int(a["from_seq"]), int(a["to_seq"])
            anchored.update(s for s in _my_seqs(events) if lo <= s <= hi)
    # each row carries what the action is called in plain words: the same
    # name the access history on the Account page shows (the page words the
    # code itself only for an action that has no name)
    from balm.lanes.account.engine import label_for  # noqa: PLC0415
    rows = []
    for ev in page:
        rows.append({
            "seq": ev["seq"], "ts": ev["ts"], "action": ev["action"],
            "label": label_for(ev["action"]),
            "actor_id": ev.get("actor_id"),
            "actor": engine.actor_label(ev, rc.user.id),
            "target_type": ev.get("target_type"),
            "target_id": ev.get("target_id"),
            "meta": ev.get("meta"),
            "hash": ev["hash"],
            "prev_hash": ev.get("prev_hash"),
            "anchored": ev["seq"] in anchored,
        })
    return {
        "events": rows,
        "has_more": has_more,
        "next_before": rows[-1]["seq"] if has_more and rows else None,
        "filters": {"kind": kind, "actor": actor, "from": date_from,
                    "to": date_to, "limit": limit},
        "chain": engine.chain_slice_ok(events),
        "total": len(events),
    }


def chain_view(rc):
    events = _my_events(rc.user.id, limit=engine.PACK_MAX_EVENTS)
    out = {"slice": engine.chain_slice_ok(events),
           "total_events": len(events)}
    if rc.user.role == "admin":
        g = core_audit.verify_chain()
        anchors = _anchors(rc.db)
        last = anchors[0] if anchors else None
        out["global"] = {"ok": g.ok, "checked": g.checked,
                         "first_bad_seq": g.first_bad_seq,
                         "last_seq": core_audit.last_seq(),
                         "last_anchor": ({
                             "id": int(last["id"]),
                             "to_seq": int(last["to_seq"]),
                             "root_hex": last["root_hex"],
                             "status": last["status"], "txid": last["txid"],
                             "mode": last["mode"]} if last else None)}
    return out


# ----------------------------------------------------------- view: anchors
def anchors_view(rc):
    anchors = _anchors(rc.db)
    mode = getattr(rc.settings, "anchor_mode", "prepare")
    env = getattr(rc.settings, "env", "test")
    if anchors is None:
        return {"available": False,
                "reason": "anchor_store_not_installed",
                "mode": mode, "dev_mode": env != "prod",
                "checkpoints": [], "my_events": 0, "covered": 0,
                "pending": 0}
    events = _my_events(rc.user.id, limit=engine.PACK_MAX_EVENTS)
    view = engine.user_anchor_view(_my_seqs(events), anchors, mode=mode,
                                   env=env)
    view["available"] = True
    return view


def proof_by_seq(rc):
    try:
        seq = int(rc.path["seq"])
    except (KeyError, ValueError):
        raise BadRequest("seq must be an integer") from None
    if seq < 1:
        raise BadRequest("seq must be positive")
    deps = _AuditLeafSource(rc.db)
    p = anchor_service.build_proof(deps, seq, rc.user.id)
    if p is None:
        # unknown, someone else's, or not yet anchored: all 404
        raise NotFoundE("event")
    payload = dict(p)
    payload["verify_instructions"] = (
        "1. Save this file (proof.json) and verify_pack/verify_proof.py from "
        "the Proof page.\n"
        "2. Offline: python3 verify_proof.py proof.json — recomputes the "
        "RFC 6962 path against the recorded root.\n"
        "3. On chain (broadcast mode): the printed OP_RETURN payload binds "
        "root+to_seq; check the anchor txid on any BSV explorer.\n"
        "4. A prepare-mode anchor is recorded on the BALM server only and is "
        "never broadcast (its txid is null): it proves nothing to someone "
        "outside BALM.")
    payload["payload_hex"] = anchor_service.payload_mod.build_payload(
        bytes.fromhex(p["root"]),
        p["seq"] + (p["tree_size"] - 1 - p["leaf_index"])).hex()
    if rc.query.get("download") == "1":
        rc.audit("proof.proof_download", target_type="audit_seq",
                 target_id=str(seq), meta={"anchor": p["anchor"]["id"]})
        return raw(json.dumps(payload, indent=2).encode("utf-8"),
                   "application/json",
                   download_name=f"balm-proof-{seq}.json")
    return payload


# ---------------------------------------------------- view: records + packs
def records_list(rc):
    out = []
    for m in records_only(rc.blobs.list(rc.user.id)):  # an earlier pack is not a record
        out.append({"id": m.id, "kind": m.kind, "mime": m.mime,
                    "size": m.size, "sha256": m.sha256,
                    "name": m.name or m.id[:12], "created": m.created})
    out.sort(key=lambda r: r["created"], reverse=True)
    return {"records": out, "count": len(out)}


def packs_create(rc):
    body = rc.json()
    try:
        blob_ids = engine.check_blob_ids(body.get("blob_ids"))
    except engine.BadParam as e:
        raise BadRequest(str(e)) from e
    except engine.PackTooLarge as e:
        raise BadRequest(str(e)) from e
    if blob_ids is not None:
        # records only: an earlier pack cannot be chosen into a new one
        mine = records_only(rc.blobs.list(rc.user.id))
        known = {m.id for m in mine}
        missing = [i for i in blob_ids if i not in known]
        if missing:
            # own-blob ids only; unknown/foreign -> 404, never 403
            raise NotFoundE(f"record {missing[0]}")
        engine.check_pack_selection(
            [{"size": m.size} for m in mine if m.id in set(blob_ids)])
    include_audit = bool(body.get("include_audit", True))
    if blob_ids == [] and not include_audit:
        raise BadRequest("nothing to pack: pick at least one file or include"
                         " the activity log")
    job_id = rc.jobs.submit(PACK_JOB_KIND, rc.user.id,
                            {"blob_ids": blob_ids,
                             "include_audit": include_audit,
                             "pack_id": body.get("pack_id")})
    rc.audit("proof.pack_start", target_type="job", target_id=job_id,
             meta={"files": len(blob_ids) if blob_ids is not None else -1,
                   "audit": "1" if include_audit else "0"})
    return ok({"job_id": job_id}, status=202)


def _pack_job_or_404(rc, job_id: str):
    try:
        return rc.jobs.get(job_id, rc.user.id)  # owner-scoped
    except JobNotFound as e:
        raise NotFoundE("pack") from e


_PACK_SUMMARY_KEYS = ("n_files", "total_bytes", "manifest_sha256",
                      "generated", "filename")


def _pack_summary(rc, job_id: str) -> tuple[dict | None, bool | None]:
    """(result summary, zip still on the server?) for one finished pack job.

    The history list shows what each pack holds without a second request, and
    says honestly when the zip was deleted: a deleted pack keeps its job row
    (the audit trail of the build), but it must never be offered for download.
    """
    try:
        job = rc.jobs.get(job_id, rc.user.id)  # owner-scoped
    except JobNotFound:
        return None, None
    result = job.result if isinstance(job.result, dict) else None
    if result is None:
        return None, None
    blob_id = result.get("pack_id") or result.get("blob_id")
    available = False
    if blob_id:
        try:
            rc.blobs.meta(rc.user.id, blob_id)
            available = True
        except Exception:  # BlobNotFound or a shredded/foreign id: not there
            available = False
    summary = {k: result[k] for k in _PACK_SUMMARY_KEYS
               if result.get(k) is not None}
    return summary, available


def packs_list(rc):
    con = core_db.get_db()
    # A pack that could not be built holds nothing and cannot be deleted (no
    # zip; the job row is core's): it is not listed, or it came back on every
    # visit (ERRATA E41). The page shows a failure when it happens.
    rows = con.execute(
        "SELECT id, status, progress_pct, progress_stage, created, updated,"
        " error FROM jobs WHERE user_id=? AND kind=? AND status != 'failed'"
        " ORDER BY created DESC LIMIT 100",
        (rc.user.id, PACK_JOB_KIND)).fetchall()
    out = []
    for r in rows:
        job_id = r["id"]
        dl = con.execute(
            "SELECT 1 FROM proof_pack_downloads WHERE job_id=? AND user_id=?",
            (job_id, rc.user.id)).fetchone() is not None
        summary, available = (None, None)
        if r["status"] == "done":
            summary, available = _pack_summary(rc, job_id)
        can_download = r["status"] == "done" and available is not False
        out.append({"job_id": job_id, "status": r["status"],
                    "progress": r["progress_pct"], "stage": r["progress_stage"],
                    "created": r["created"], "updated": r["updated"],
                    "error": r["error"], "downloaded": dl,
                    "available": available, "result": summary,
                    "download_href": (f"/api/proof/packs/{job_id}?download=1"
                                      if can_download else None)})
    return {"packs": out, "count": len(out)}


def pack_status(rc):
    """GET /api/proof/packs/{job_id} — status; with ?download=1 the ONE-TIME
    zip download (second attempt 404s, like the core account export)."""
    job = _pack_job_or_404(rc, rc.path["job_id"])
    if rc.query.get("download") == "1":
        return _pack_download(rc, job)
    out = {"job_id": job.id, "status": job.status, "progress": job.progress,
           "error": job.error, "created": job.created, "updated": job.updated,
           "result": job.result if job.status == "done" else None}
    return out


def _pack_download(rc, job):
    job_id = job.id
    if job.status != "done" or not isinstance(job.result, dict):
        raise NotFoundE("pack not ready")
    result = job.result
    blob_id = result.get("pack_id") or result.get("blob_id")
    con = core_db.get_db()
    # Claim the one download before reading the zip, in one statement: two
    # clicks at once both passed a check-then-insert, and the second insert
    # hit the primary key and answered 500 (ERRATA E41).
    with core_db.tx(con):
        require_active_user(rc.user.id, con)
        claimed = con.execute(
            "INSERT OR IGNORE INTO proof_pack_downloads(job_id, user_id,"
            " blob_id, downloaded_at) VALUES(?,?,?,?)",
            (job_id, rc.user.id, blob_id, core_db.now_iso())).rowcount == 1
    if not claimed:
        raise NotFoundE("pack already downloaded (one-time download)")
    try:
        data = rc.blobs.get(rc.user.id, blob_id)  # owner-checked
    except Exception as e:
        # nothing was handed over: the one download is still the person's
        with core_db.tx(con):
            con.execute("DELETE FROM proof_pack_downloads WHERE job_id=?"
                        " AND user_id=?", (job_id, rc.user.id))
        if isinstance(e, BlobNotFound):
            raise NotFoundE("pack blob gone") from e
        raise
    rc.audit("proof.pack_download", target_type="job", target_id=job_id,
             meta={"blob": blob_id,
                   "sha256": result.get("manifest_sha256", "")})
    return raw(data, "application/zip",
               download_name=result.get("filename", "balm-evidence-pack.zip"))


def pack_delete(rc):
    job_id = rc.path["job_id"]
    job = _pack_job_or_404(rc, job_id)
    blob_id = None
    if job.status == "done" and isinstance(job.result, dict):
        blob_id = job.result.get("pack_id") or job.result.get("blob_id")
    shredded = False
    if blob_id:
        try:
            rc.blobs.delete(rc.user.id, blob_id)
            shredded = True
        except BlobNotFound:
            shredded = False
    con = core_db.get_db()
    with core_db.tx(con):
        require_active_user(rc.user.id, con)
        con.execute("DELETE FROM proof_pack_downloads WHERE job_id=?",
                    (job_id,))
    rc.audit("proof.pack_delete", target_type="job", target_id=job_id,
             meta={"shredded": "1" if shredded else "0"})
    return {"deleted": job_id, "blob_shredded": shredded}


def verifier_download(rc):
    which = (rc.query.get("which") or "pack").strip().lower()
    if which == "proof":
        return raw(VERIFY_PROOF_SRC, "text/x-python",
                   download_name="verify_proof.py")
    if which == "pack":
        return raw(VERIFY_PACK_SRC, "text/x-python",
                   download_name="verify_pack.py")
    raise BadRequest("which must be 'pack' or 'proof'")


def _plain_size(n: int) -> str:
    """Bytes as a person reads them ("197 bytes", "4.0 KB", "1.5 MB")."""
    if n < 1024:
        return f"{n} byte{'' if n == 1 else 's'}"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / (1024 * 1024):.1f} MB"


def pack_event_title(n_files: int, total_bytes: int) -> str:
    """Timeline line for a finished pack. A pack with no files holds only the
    activity log, and says so instead of "0 files, 0 bytes"."""
    if n_files <= 0:
        return "Evidence pack built: activity log only"
    return (f"Evidence pack built: {n_files} file{'' if n_files == 1 else 's'}, "
            f"{_plain_size(total_bytes)}")


# ----------------------------------------------------------- pack job (E11)
def pack_job_handler(ctx):
    payload = dict(ctx.payload or {})
    want_ids = payload.get("blob_ids")  # None = all my stored records
    include_audit = bool(payload.get("include_audit", True))
    db = core_db.get_db()
    ctx.progress(10, "collecting")
    # never an earlier pack, asked for or not: it would carry records deleted since
    metas = records_only(ctx.blobs.list(ctx.user_id))
    if want_ids is not None:
        by_id = {m.id: m for m in metas}
        missing = [i for i in want_ids if i not in by_id]
        if missing:
            raise engine.NotFound(
                f"unknown blob ids: {','.join(missing[:3])}")
        metas = [by_id[i] for i in want_ids]
    metas = sorted(metas, key=lambda m: m.created)
    if not metas and not include_audit:
        # no file and no log: a "ready" empty zip would be handed over as if
        # it held the person's records (ERRATA E41)
        raise engine.BadParam("nothing to pack: no files and no activity log")
    engine.check_pack_selection([{"size": m.size} for m in metas])

    ctx.progress(30, "reading records")
    files = []
    for i, m in enumerate(metas):
        data = ctx.blobs.get(ctx.user_id, m.id)
        if len(data) != m.size or hashlib_sha(data) != m.sha256:
            raise RuntimeError(f"blob {m.id} fails its stored sha256/size")
        path = engine.member_path(i, m.name or _UNNAMED_KINDS.get(m.kind), m.id,
                                  mime=m.mime)
        files.append({"path": path, "blob_id": m.id, "kind": m.kind,
                      "mime": m.mime, "size": m.size, "sha256": m.sha256,
                      "name": m.name})

    ctx.progress(60, "chain slice")
    events = None
    truncated = {}
    if include_audit:
        events = _my_events(ctx.user_id, limit=engine.PACK_MAX_EVENTS + 1)
        if len(events) > engine.PACK_MAX_EVENTS:
            truncated["audit_events"] = {
                "kept_latest": engine.PACK_MAX_EVENTS, "had": len(events)}
            # the log comes newest first: keep the newest entries
            events = sorted(events, key=lambda e: e["seq"])[-engine.PACK_MAX_EVENTS:]
    anchors = _anchors(db) or []
    # proofs only for entries the pack holds: the checker binds each proof
    # to its entry
    proofs = _user_proofs(db, ctx.user_id, events or [], anchors)

    generated = _now()
    if anchors and len(proofs) >= engine.PACK_MAX_PROOFS:
        truncated["proofs"] = {"kept": engine.PACK_MAX_PROOFS}
    manifest = engine.build_manifest(
        generated=generated, user_id=ctx.user_id, files=files,
        audit_events=events, anchors=anchors, proofs=proofs,
        truncated_notes=truncated or None)
    manifest_bytes = json.dumps(manifest, indent=2).encode("utf-8")
    import hashlib as _hl

    manifest_sha = _hl.sha256(manifest_bytes).hexdigest()
    mode = (anchors[0].get("mode") or "prepare") if anchors else "prepare"
    env = "test"
    try:
        from balm.core import jobs as jobs_mod

        if jobs_mod._APP is not None:
            env = getattr(jobs_mod._APP.state.settings, "env", "test")
    except Exception:
        pass
    readme = engine.build_readme(
        manifest_sha256=manifest_sha, n_files=len(files),
        total_bytes=sum(f["size"] for f in files), mode=mode, env=env,
        generated=generated)

    ctx.progress(75, "packaging")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in files:
            zf.writestr(f["path"], ctx.blobs.get(ctx.user_id, f["blob_id"]))
        zf.writestr("manifest.json", manifest_bytes)
        zf.writestr("README.txt", readme.encode("utf-8"))
        zf.writestr("verify_pack.py", VERIFY_PACK_SRC)
        zf.writestr("verify_proof.py", VERIFY_PROOF_SRC)
    zip_bytes = buf.getvalue()

    ctx.progress(90, "sealing")
    filename = f"balm-evidence-pack-{generated[:10]}.zip"
    ref = ctx.blobs.put(ctx.user_id, "proof_pack", zip_bytes,
                        mime="application/zip", name_hint=filename)
    total_records = sum(f["size"] for f in files)
    core_timeline.emit(
        ctx.user_id, card="proof", kind="pack", occurred_at=generated,
        title=pack_event_title(len(files), total_records)[:engine.TITLE_MAX],
        ref_type="proof_pack", ref_id=ref.id)
    core_audit.record(ctx.user_id, "proof.pack_ready",
                      subject_user_id=ctx.user_id, target_type="blob",
                      target_id=ref.id,
                      meta={"files": len(files), "bytes": total_records,
                            "sha256": manifest_sha[:64]})
    ctx.progress(100, "done")
    return {
        "pack_id": ref.id,
        "request_ref": payload.get("pack_id"),
        "n_files": len(files),
        "total_bytes": total_records,
        "manifest_sha256": manifest_sha,
        "generated": generated,
        "filename": filename,
        "audit_included": include_audit,
        "n_events": len(events or []),
        "n_anchors": len(anchors),
        "n_proofs": len(proofs),
        "download_href": f"/api/proof/packs/{ctx.job_id}?download=1",
    }


def hashlib_sha(data: bytes) -> str:
    import hashlib

    return hashlib.sha256(data).hexdigest()


# ------------------------------------------------------------ summary/card
def summary(rc):
    events = _my_events(rc.user.id, limit=engine.PACK_MAX_EVENTS)
    anchors = _anchors(rc.db)
    mode = getattr(rc.settings, "anchor_mode", "prepare")
    env = getattr(rc.settings, "env", "test")
    if anchors is None:
        return {"available": False, "reason": "anchor_store_not_installed",
                "chain": engine.chain_slice_ok(events),
                "total_events": len(events)}
    v = engine.user_anchor_view(_my_seqs(events), anchors, mode=mode, env=env)
    v["chain"] = engine.chain_slice_ok(events)
    v["available"] = True
    return v


def card_summary(rc):
    events = _my_events(rc.user.id, limit=engine.PACK_MAX_EVENTS)
    chain = engine.chain_slice_ok(events)
    anchors = _anchors(rc.db)
    mode = getattr(rc.settings, "anchor_mode", "prepare")
    # Same words as the Proof & integrity page: the "log" and its "entries",
    # "sealed by an anchor". Row shape is unchanged (label/value/hint).
    n = chain["checked"]
    rows = [
        {"label": "Your log", "value": "Intact" if chain["ok"] else "Broken",
         "hint": (f"{n} {'entry' if n == 1 else 'entries'} checked"
                  if chain["ok"] else
                  f"first bad entry #{chain['first_bad_seq']}")},
        {"label": "Log entries", "value": str(len(events))},
    ]
    badge = None
    if anchors is None:
        rows.append({"label": "Anchors", "value": "Unavailable",
                     "hint": "anchoring is not installed on this server"})
        badge = {"text": "anchors unavailable", "tone": "hold"}
    else:
        v = engine.user_anchor_view(_my_seqs(events), anchors, mode=mode,
                                    env="prod")
        waiting_first = bool(v["pending"]) and not v["checkpoints"]
        sealed = {"label": "Sealed by an anchor",
                  "value": f"{v['covered']} of {v['my_events']}"}
        if waiting_first:
            # Nothing for the person to do: the first anchor runs on the
            # server's schedule. Said on the row — a badge here made the home
            # guide list it under "Worth a look" every day.
            sealed["hint"] = "the first anchor has not run yet"
        rows.append(sealed)
        rows.append({"label": "Waiting for the next anchor",
                     "value": str(v["pending"])})
        rows.append({"label": "Anchors so far",
                     "value": str(len(v["checkpoints"]))})
        if v["checkpoints"]:
            # full timestamp: the home page prints it in the reader's time zone
            rows.append({"label": "Latest anchor",
                         "value": v["checkpoints"][0]["created"],
                         "hint": f"fingerprint {v['checkpoints'][0]['root_hex'][:12]}…"})
        if not chain["ok"]:
            badge = {"text": "log broken", "tone": "fail"}
    return {
        "rows": rows[:6],
        "source": "balm audit chain + anchors",
        "as_of": _now(),
        "stale": False,
        "error": None,
        **({"badge": badge} if badge else {}),
    }


# ------------------------------------------------------------- admin chain
def admin_chain(rc):
    if rc.user.role != "admin":
        raise NotFoundE("chain")  # role floor already admin; defense in depth
    g = core_audit.verify_chain()
    anchors = _anchors(rc.db)
    mode = getattr(rc.settings, "anchor_mode", "prepare")
    return {
        "ok": g.ok, "checked": g.checked, "first_bad_seq": g.first_bad_seq,
        "last_seq": core_audit.last_seq(), "mode": mode,
        "anchors": ([{"id": int(a["id"]), "from_seq": int(a["from_seq"]),
                      "to_seq": int(a["to_seq"]), "root_hex": a["root_hex"],
                      "status": a["status"], "txid": a["txid"],
                      "mode": a["mode"], "created": a["created"]}
                     for a in (anchors or [])[:20]]
                    if anchors is not None else None),
    }


# ------------------------------------------------------------- E1 export
def account_export(rc) -> dict:
    events = _my_events(rc.user.id, limit=engine.PACK_MAX_EVENTS)
    anchors = _anchors(rc.db) or []
    manifest = engine.build_manifest(
        generated=_now(), user_id=rc.user.id, files=[],
        audit_events=events, anchors=anchors, proofs=[])
    return {
        "audit-slice.json": json.dumps(manifest, indent=2).encode("utf-8"),
        "verify_pack.py": VERIFY_PACK_SRC,
        "verify_proof.py": VERIFY_PROOF_SRC,
    }


LANE = Lane(
    id="proof",
    title="Proof & integrity",
    card=CardSpec(kind="proof", title="Proof & integrity",
                  summary=card_summary),
    routes=[
        Route("GET", "audit", audit_view),
        Route("GET", "chain", chain_view),
        Route("GET", "anchors", anchors_view),
        Route("GET", "proof/{seq}", proof_by_seq),
        Route("GET", "records", records_list),
        Route("POST", "packs", packs_create),
        Route("GET", "packs", packs_list),
        Route("GET", "packs/{job_id}", pack_status),
        Route("DELETE", "packs/{job_id}", pack_delete),
        Route("GET", "verifier", verifier_download),
        Route("GET", "summary", summary),
        Route("GET", "admin/chain", admin_chain, role="admin"),
    ],
    migrations=engine.MIGRATIONS,
    jobs={PACK_JOB_KIND: pack_job_handler},
    export=account_export,
    on_user_delete=user_delete_hook("proof_pack_downloads"),
)
