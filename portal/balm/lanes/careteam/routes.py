"""balm.lanes.careteam.routes — care team contacts + sharing allows API (E11).

Consent model:
- adding or changing a person is the member's own contact book -> `store`.
- allows / packs / delivery authorize or record SHARING -> `share_clinician`
  scope (plus `store`, because a allow is also stored data).
- taking away never needs a consent: deleting a person and revoking a allow
  work with every consent withdrawn (withdrawing `share_clinician` must not
  stop the member from ending the sharing it allowed).

Ownership: every store query is scoped to rc.user.id — another member's
or an admin's row is a 404 (engine.NotFound), never a 403.

Proof-lane adapter (duck-typed pickup, LIBRARY precedent): preparing a
share pack tries to submit the proof lane's public job kind. When that
kind is not registered (proof lane absent), the pack stays `pending`
with an honest human-next-step hint — never a silent success. When the
proof lane lands and registers the kind, packs start building with no
change here. -> PROOF see BOARD for the exact kind-name request.
"""
from __future__ import annotations

import re

from balm.core.blobs import records_only
from balm.core.lanes import CardSpec, Lane, Route
from balm.core.web import BadRequest, NotFoundE

from . import engine
from balm.lanes.lifecycle import user_delete_hook
from balm.lanes.timeline_follow import follow

PROOF_JOB_KIND = "proof.pack"   # -> PROOF: BOARD request open
EXPIRING_WINDOW_DAYS = engine.EXPIRING_WINDOW_DAYS
PERSON_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _today() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).date().isoformat()


def _store(rc) -> engine.Store:
    return engine.Store(rc.user.id, rc.db, rc.ukey)


def _map_err(fn, *args, **kw):
    try:
        return fn(*args, **kw)
    except engine.NotFound as e:
        raise NotFoundE(str(e)) from e
    except engine.BadParam as e:
        raise BadRequest(str(e)) from e


# ----------------------------------------------------------------- people
def list_people(rc):
    """GET /api/careteam/people?q=&role= — own contact book."""
    try:
        people = _store(rc).list_people(
            q=rc.query.get("q"), role=rc.query.get("role"),
            today=_today())
    except engine.BadParam as e:
        raise BadRequest(str(e)) from e
    return {"people": people, "count": len(people)}


def create_person(rc):
    """POST /api/careteam/people {name, role, org?, notes?}."""
    rc.consent.require("store")
    person = _map_err(_store(rc).create_person, rc.json())
    rc.audit("careteam.person_add", target_type="person",
             target_id=person["id"], meta={"role": person["role"]})
    rc.timeline.emit(
        rc.user.id, card="careteam", kind="person", occurred_at=_now(),
        title=engine.timeline_title_person(person),
        ref_type="person", ref_id=person["id"],
    )
    return {"person": person}


def get_person(rc):
    """GET /api/careteam/people/{id} — decrypted contact + allow counts."""
    return {"person": _map_err(_store(rc).get_person, rc.path["person_id"])}


def update_person(rc):
    """PATCH /api/careteam/people/{id} — merge name/role/org/notes."""
    store = _store(rc)
    _map_err(store.get_person, rc.path["person_id"])   # 404 before consent
    rc.consent.require("store")
    person = _map_err(store.update_person,
                      rc.path["person_id"], rc.json())
    rc.audit("careteam.person_update", target_type="person",
             target_id=person["id"], meta={"role": person["role"]})
    _follow_person(rc, store, person)
    return {"person": person}


def _follow_allow(rc, allow: dict, name: str) -> int:
    """A sharing permission's timeline entries say what it says now: who it
    is for and, on "sharing allowed", until when."""
    def says(e):
        if e["kind"] == "allow":
            return allow["allowed_on"], engine.timeline_title_allow(allow, name)
        if e["kind"] == "revoke":
            return e["occurred_at"], engine.timeline_title_revoke(name)
        return None

    return follow(rc.user.id, card="careteam", ref_type="allow", ref_id=allow["id"], says=says)


def _follow_person(rc, store, person: dict) -> None:
    """The timeline entries that name a contact carry the name and role the
    contact has now: "added to care team", and the "sharing allowed" and
    "sharing withdrawn" entries of their permissions. A pack keeps the name
    it was prepared under (engine.prepare_pack seals it in as the record of
    what was handed over), and so do its entries."""
    follow(rc.user.id, card="careteam", ref_type="person", ref_id=person["id"], kind="person",
           says=lambda e: (e["occurred_at"], engine.timeline_title_person(person)))
    for allow in store.list_allows(person_id=person["id"], today=_today()):
        _follow_allow(rc, allow, person["name"])


def delete_person(rc):
    """DELETE /api/careteam/people/{id} — the person and everything this
    card keeps about them: their sharing permissions (any still in force end
    here) and the packs prepared for them, with the timeline entries that
    name them. Needs no consent. What was already handed over stays with
    the person: it cannot be recalled."""
    store = _store(rc)
    _map_err(store.get_person, rc.path["person_id"])   # unknown or foreign: 404
    info = _map_err(store.delete_person, rc.path["person_id"])
    rc.audit("careteam.person_delete", target_type="person",
             target_id=info["id"],
             meta={"allows": info["allows_deleted"], "ended": info["allows_ended"],
                   "packs": info["packs_deleted"]})
    # every entry that names the person goes with them: "added to care team",
    # and the allow, withdrawal, pack and hand-over entries of their sharing
    rc.timeline.remove(rc.user.id, card="careteam", ref_type="person",
                       ref_id=info["id"])
    for allow_id in info["allow_ids"]:
        rc.timeline.remove(rc.user.id, card="careteam", ref_type="allow",
                           ref_id=allow_id)
    for pack_id in info["pack_ids"]:
        rc.timeline.remove(rc.user.id, card="careteam", ref_type="pack",
                           ref_id=pack_id)
    return {"deleted": info["id"], "allows_deleted": info["allows_deleted"],
            "allows_ended": info["allows_ended"],
            "packs_deleted": info["packs_deleted"],
            "packs_delivered": info["packs_delivered"]}


def get_contact(rc):
    """GET /api/careteam/contacts/{contact_id} — VISIT provider-link
    contract: {contact: {id, name, role, facility}}; facility mirrors org.
    404 for unknown or foreign ids (never 403)."""
    p = _map_err(_store(rc).get_person, rc.path["contact_id"])
    return {"contact": {"id": p["id"], "name": p["name"],
                        "role": p["role"], "facility": p["org"]}}


# ----------------------------------------------------------------- allows
def _names_by_id(store) -> dict:
    return {p["id"]: p["name"] for p in store.list_people()}


def _with_names(allows: list[dict], names: dict) -> list[dict]:
    return [{**g, "person_name": names.get(g["person_id"], "")}
            for g in allows]


_STATUS_FILTERS = (engine.ALLOW_ACTIVE, engine.ALLOW_EXPIRING,
                   engine.ALLOW_EXPIRED, engine.ALLOW_REVOKED)


def list_allows(rc):
    """GET /api/careteam/allows?person_id=&status= — the sharing ledger."""
    store = _store(rc)
    try:
        status = rc.query.get("status") or None
        if status is not None and status not in _STATUS_FILTERS:
            raise BadRequest("status must be one of: "
                             + ", ".join(_STATUS_FILTERS))
        person_id = rc.query.get("person_id") or None
        if person_id is not None and not PERSON_ID_RE.fullmatch(person_id):
            raise BadRequest("person_id charset is [A-Za-z0-9_-]")
        allows = store.list_allows(person_id=person_id, today=_today())
    except engine.BadParam as e:
        raise BadRequest(str(e)) from e
    if status is not None:
        allows = [g for g in allows if g["status"] == status]
    return {"allows": _with_names(allows, _names_by_id(store)),
            "count": len(allows)}


def person_allows(rc):
    """GET /api/careteam/people/{id}/allows."""
    store = _store(rc)
    allows = _map_err(store.list_allows, person_id=rc.path["person_id"],
                      today=_today())
    return {"allows": _with_names(
        allows, {rc.path["person_id"]:
                 _map_err(store.get_person, rc.path["person_id"])["name"]})}


def create_allow(rc):
    """POST /api/careteam/people/{id}/allows {scope, allowed_on?,
    expires_on, note?} — authorize sharing; the ledger entry."""
    store = _store(rc)
    person = _map_err(store.get_person, rc.path["person_id"])
    rc.consent.require("store")
    rc.consent.require("share_clinician")
    allow = _map_err(store.create_allow, person["id"], rc.json(),
                     today=_today())
    # what was allowed, as fixed codes and a count: never a case reference
    # the member typed, never a date
    scope = allow["scope"]
    rc.audit("careteam.allow_add", target_type="allow",
             target_id=allow["id"],
             meta={"person": person["id"],
                   "scope": scope["kind"],
                   "cls": scope.get("cls") or "none",
                   "cases": len(scope.get("case_ids") or [])})
    rc.timeline.emit(
        rc.user.id, card="careteam", kind="allow",
        occurred_at=allow["allowed_on"],
        title=engine.timeline_title_allow(allow, person["name"]),
        ref_type="allow", ref_id=allow["id"],
    )
    return {"allow": {**allow, "person_name": person["name"]}}


def get_allow(rc):
    """GET /api/careteam/allows/{id}."""
    store = _store(rc)
    allow = _map_err(store.get_allow, rc.path["allow_id"], today=_today())
    return {"allow": _with_names([allow], _names_by_id(store))[0]}


def revoke_allow(rc):
    """POST /api/careteam/allows/{id}/revoke — revocation is part of the
    ledger: the row stays, revoked=1 + revoked_at. Revoking needs no consent:
    a member who withdrew `share_clinician` can still end a allow."""
    store = _store(rc)
    _map_err(store.get_allow, rc.path["allow_id"], today=_today())
    allow = _map_err(store.revoke_allow, rc.path["allow_id"])
    name = _names_by_id(store).get(allow["person_id"], "")
    rc.audit("careteam.allow_revoke", target_type="allow",
             target_id=allow["id"], meta={"person": allow["person_id"]})
    rc.timeline.emit(
        rc.user.id, card="careteam", kind="revoke", occurred_at=_now(),
        title=engine.timeline_title_revoke(name),
        ref_type="allow", ref_id=allow["id"],
    )
    return {"allow": {**allow, "person_name": name,
                      "status": engine.ALLOW_REVOKED}}


def extend_allow(rc):
    """POST /api/careteam/allows/{id}/extend {expires_on} — forward only."""
    store = _store(rc)
    _map_err(store.get_allow, rc.path["allow_id"], today=_today())
    rc.consent.require("share_clinician")
    allow = _map_err(store.extend_allow, rc.path["allow_id"],
                     (rc.json() or {}).get("expires_on"), today=_today())
    rc.audit("careteam.allow_extend", target_type="allow", target_id=allow["id"])
    names = _names_by_id(store)
    # "sharing allowed ... until <day>" on the timeline says the new last day
    _follow_allow(rc, allow, names.get(allow["person_id"], ""))
    return {"allow": _with_names([allow], names)[0]}


# ------------------------------------------------------------------ packs
def _proof_selection(rc, scope: dict) -> dict | None:
    """Translate only supported blob scopes to the actual Proof contract.

    Proof consumes blob_ids, not the careteam ledger's scope field. Never
    omit that selection for a restricted scope: None means ALL owned blobs.
    Structured-only/case scopes need a reviewed adapter; keep them manual
    rather than silently exporting unrelated records or a whole audit slice.
    """
    if scope["kind"] == "all":
        # "Everything" is every stored record, never an earlier pack: a pack inside a pack
        # would hand on records the person deleted after it was built.
        return {"blob_ids": [m.id for m in records_only(rc.blobs.list(rc.user.id))],
                "include_audit": True}
    blob_kinds = {
        "imaging": ("dicom", "dicom_frame"),
        "labs": ("labs_report",),
        "records": ("records_doc",),
        "visit": ("visit",),
        "genomics": ("genomics", "genomics_pgx", "genomics_rna", "genomics_rna_cmp"),
    }
    kinds = blob_kinds.get(scope["cls"]) if scope["kind"] == "class" else None
    if kinds is None:
        return None
    return {"blob_ids": [m.id for m in rc.blobs.list(rc.user.id) if m.kind in kinds],
            "include_audit": False}


def _poll_job(rc, pack: dict) -> dict:
    """Refresh a pack from its proof job (honest transitions only) and
    surface the proof lane's RESULT (download link, filename, manifest
    sha256) on done packs. The link is one-time and owned by the proof
    lane, so it is attached on read, never stored in the pack row."""
    if not pack["job_id"]:
        return pack
    try:
        job = rc.jobs.get(pack["job_id"], rc.user.id)
    except Exception:  # noqa: BLE001 — degrade, never break a read
        return pack
    if job is None:
        return pack
    if pack["status"] == engine.PACK_PENDING:
        if job.status == "done":
            pack = _store(rc).set_pack_status(
                pack["id"], engine.PACK_READY, job_id=pack["job_id"])
        elif job.status == "failed":
            pack = _store(rc).set_pack_status(
                pack["id"], engine.PACK_FAILED, job_id=pack["job_id"])
    res = job.result if isinstance(job.result, dict) else {}
    href = res.get("download_href")
    if job.status == "done" and isinstance(href, str) and href:
        pack = {**pack, "download_href": href,
                "pack_filename": res.get("filename"),
                "manifest_sha256": res.get("manifest_sha256"),
                # what the pack holds, so the page can say it: stored files
                # only (never results typed in), and the activity log or not
                # (a pack built before BALM said so: it has a log entry count)
                "n_files": res.get("n_files"),
                "total_bytes": res.get("total_bytes"),
                "includes_activity_log": bool(res.get("audit_included",
                                                      res.get("n_events")))}
    return pack


def prepare_pack(rc):
    """POST /api/careteam/allows/{id}/packs {note?} — prepare a share
    pack for an ACTIVE allow. Builds via the proof lane's public job when
    available; otherwise the pack stays `pending` with a human-next-step
    hint (the app itself never sends anything — D11)."""
    store = _store(rc)
    _map_err(store.get_allow, rc.path["allow_id"], today=_today())
    rc.consent.require("store")
    rc.consent.require("share_clinician")
    pack = _map_err(store.prepare_pack, rc.path["allow_id"],
                    (rc.json() or {}).get("note") or "", today=_today())
    selection = _proof_selection(rc, pack["scope"])
    # A card's pack carries that card's stored files only. With none of them
    # (lab results typed in, say) there is nothing to put in it: no job, so no
    # empty zip reads "Ready" as if it held the records (ERRATA E41).
    empty = (selection is not None and not selection["blob_ids"]
             and not selection["include_audit"])
    job_id = None
    try:
        if selection is not None and not empty:
            job_id = rc.jobs.submit(PROOF_JOB_KIND, rc.user.id, {
                "allow_id": pack["allow_id"], "pack_id": pack["id"],
                "person_id": pack["person_id"], "scope": pack["scope"],
                "window": pack["window"], **selection,
            })
    except Exception:  # noqa: BLE001 — proof lane absent = pending
        job_id = None
    if job_id:
        pack = store.set_pack_status(pack["id"], engine.PACK_PENDING,
                                     job_id=job_id)
    rc.audit("careteam.pack_prepare", target_type="pack",
             target_id=pack["id"], meta={"allow": pack["allow_id"],
                                         "job": bool(job_id)})
    rc.timeline.emit(
        rc.user.id, card="careteam", kind="pack", occurred_at=_now(),
        title=(f"Records pack prepared: {pack['person_name']}"
               f" — {engine.scope_words(pack['scope'])}")
        [:engine.TITLE_MAX],
        ref_type="pack", ref_id=pack["id"],
    )
    return {"pack": pack, "proof_lane": bool(job_id), "empty": empty,
            "hint": ("This scope needs manual preparation: no scoped structured"
                     " export adapter is connected. No proof job was started;"
                     " BALM sent nothing.") if selection is None else
            ("No stored file matches this scope, so there is nothing to put"
             " in a pack (a pack carries stored files only, not results or"
             " notes typed in). No proof job was started; pack marked"
             " pending; BALM sent nothing.") if empty else None if job_id else
            "Proof lane not connected — pack marked pending. Export the"
            " evidence pack yourself when you share it; record the"
            " delivery here afterwards."}


def allow_packs(rc):
    """GET /api/careteam/allows/{id}/packs — refreshed from proof jobs."""
    store = _store(rc)
    _map_err(store.get_allow, rc.path["allow_id"], today=_today())
    packs = [_poll_job(rc, p) for p in
             _map_err(store.list_packs, allow_id=rc.path["allow_id"])]
    return {"packs": packs, "count": len(packs)}


def list_packs(rc):
    """GET /api/careteam/packs — all own packs (page join), polled."""
    packs = [_poll_job(rc, p) for p in _map_err(_store(rc).list_packs)]
    return {"packs": packs, "count": len(packs)}


def get_pack(rc):
    """GET /api/careteam/packs/{id}."""
    pack = _poll_job(rc, _map_err(_store(rc).get_pack, rc.path["pack_id"]))
    return {"pack": pack}


def deliver_pack(rc):
    """POST /api/careteam/packs/{id}/deliver {note, method?} — record the
    HUMAN delivery act. Ownership resolves BEFORE the consent gate (a
    foreign row is a 404 whatever the caller's consents). The note is free
    text: encrypted in the pack row, never in the audit chain (its detail
    carries only ids minted here and fixed codes)."""
    store = _store(rc)
    _map_err(store.get_pack, rc.path["pack_id"])
    rc.consent.require("share_clinician")
    body = rc.json() or {}
    pack = _map_err(store.deliver_pack, rc.path["pack_id"],
                    body.get("note"), body.get("method") or "")
    rc.audit("careteam.pack_delivered", target_type="pack",
             target_id=pack["id"], meta={"allow": pack["allow_id"],
                                         "status": pack["status"]})
    rc.timeline.emit(
        rc.user.id, card="careteam", kind="share", occurred_at=_now(),
        title=engine.timeline_title_delivery(pack),
        ref_type="pack", ref_id=pack["id"],
    )
    return {"pack": pack}


# ------------------------------------------------------- summary + export
def summary(rc):
    """GET /api/careteam/summary — page-head numbers."""
    return _store(rc).summary(_today())


def card_summary(rc):
    """CardSpec.summary for the home tile (CONTRACT §6 TileData rows):
    people count + allows expiring in 30 days (mission) + ledger state."""
    s = _store(rc).summary(_today())
    rows = [
        {"label": "People", "value": str(s["people"]),
         "hint": "they have no BALM account"},
        {"label": "Sharing allowed", "value": str(s["allows_active"]),
         "hint": "permissions in force"},
        {"label": "Ending within 30 days", "value": str(s["allows_expiring"])},
        {"label": "Packs to hand over", "value": str(
            s["packs_pending"] + s["packs_ready"])},
        {"label": "Handed over", "value": str(s["packs_delivered"]),
         "hint": "recorded by you"},
    ][:6]
    out = {
        "rows": rows,
        "source": "balm careteam db",
        "as_of": s["as_of"],
        "stale": False,
        "error": None,
    }
    if s["allows_expiring"]:
        n = s["allows_expiring"]
        out["badge"] = {"text": f"{n} sharing permission{'' if n == 1 else 's'}"
                                " ending soon", "tone": "hold"}
    return out


def account_export(rc) -> dict:
    """ERRATA E1 lane export hook — decrypted, deterministic files."""
    store = _store(rc)
    return {
        "people.json": engine.build_people_json(store.list_people()),
        "allows.json": engine.build_allows_json(
            store.list_allows(today=_today())),
        "packs.json": engine.build_packs_json(store.list_packs()),
    }


LANE = Lane(
    id="careteam",
    title="Care team",
    card=CardSpec(kind="careteam", title="Care team",
                  summary=card_summary),
    routes=[
        Route("GET", "people", list_people),
        Route("POST", "people", create_person),
        Route("GET", "people/{person_id}", get_person),
        Route("PATCH", "people/{person_id}", update_person),
        Route("DELETE", "people/{person_id}", delete_person),
        Route("GET", "contacts/{contact_id}", get_contact),
        Route("GET", "allows", list_allows),
        Route("POST", "people/{person_id}/allows", create_allow),
        Route("GET", "people/{person_id}/allows", person_allows),
        Route("GET", "allows/{allow_id}", get_allow),
        Route("POST", "allows/{allow_id}/revoke", revoke_allow),
        Route("POST", "allows/{allow_id}/extend", extend_allow),
        Route("POST", "allows/{allow_id}/packs", prepare_pack),
        Route("GET", "allows/{allow_id}/packs", allow_packs),
        Route("GET", "packs", list_packs),
        Route("GET", "packs/{pack_id}", get_pack),
        Route("POST", "packs/{pack_id}/deliver", deliver_pack),
        Route("GET", "summary", summary),
    ],
    migrations=engine.MIGRATIONS,
    jobs={},
    export=account_export,
    on_user_delete=user_delete_hook("careteam_packs", "careteam_allows", "careteam_people"),
)
