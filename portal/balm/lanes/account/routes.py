"""balm.lanes.account.routes — account lane API over CORE (CONTRACT §8).

Only what CORE does not provide: the "who touched my data" view model over
audit.for_subject, per-event anchor-proof passthrough (calls the anchor lane's
proof route), versioned consent screen texts, data-export status wrapper and
the account card summary. Auth itself is CORE's (§5).
"""
from __future__ import annotations

import json
import re

from balm.core import account_export, audit, consent, sessions
from balm.core.auth import user_by_id
from balm.core.db import now_iso
from balm.core.lanes import Route
from balm.core.web import BadRequest, NotFoundE, RequestContext, ok, raw

from . import engine

MAX_LIMIT = 200
DEFAULT_LIMIT = 50
# What the search box may send: words in any script, digits, spaces and the
# punctuation the labels are written with, at most 64 characters. It is only
# ever compared with action names and labels; a search with a space ("signed
# in", the box's own example) used to be refused as "bad q" (ERRATA E41).
_Q_RE = re.compile(r"[\w .:,()'’/—–-]{1,64}")
# What the box can send at all: at most 64 characters, none of them a control
# character (a line break, a tab). Only a search outside this is refused. One
# inside it that _Q_RE does not take (quotation marks, a question mark, "&",
# an email address) is written as no action or label is, so it matches
# nothing: it is answered so (filters.q_can_match false, no entries, nothing
# older to look through), and the page says what the box takes. It used to
# be refused, and the page said the history "could not be loaded" (E41).
_Q_SENT_RE = re.compile(r"[^\x00-\x1f\x7f]{1,64}")
_CATEGORY_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")


# ------------------------------------------------------------------ helpers
def _actor_lookup(actor_id: str) -> dict | None:
    row = user_by_id(actor_id)
    if row is None:
        return None
    return {
        "display_name": row["display_name"],
        "role": row["role"],
        "disabled": bool(row["disabled"]),
    }


def _int_query(rc: RequestContext, name: str, default: int, lo: int, hi: int) -> int:
    raw = rc.query.get(name)
    if raw in (None, ""):
        return default
    try:
        v = int(raw)
    except ValueError:
        raise BadRequest(f"{name} must be an integer")
    return max(lo, min(hi, v))


def _owns_event(user_id: str, seq: int) -> bool:
    """Exact subject check: the newest event of this user at or below seq."""
    rows = audit.for_subject(user_id, limit=1, before_seq=seq + 1)
    return bool(rows) and rows[0]["seq"] == seq


# ------------------------------------------------------------------ summary
def _summary_data(rc: RequestContext) -> dict:
    uid = rc.user.id
    user_row = user_by_id(uid)
    consents = consent.get_all(uid)
    # from the newest export job, not the access history: the history says an
    # export was started, never that it failed or was cleared unread (E41)
    last_export = account_export.last_export(rc.settings.data_dir, uid)
    two_factor_on = bool(user_row and user_row["totp_enrolled"])
    return {
        "profile": {
            "id": uid,
            "email": rc.user.email,
            "display_name": rc.user.display_name,
            "role": rc.user.role,
        },
        "two_factor": {"on": two_factor_on},
        "sessions_active": sessions.count_active(uid),
        "consents": consents,
        "last_export": last_export,
        "rows": engine.account_summary_rows(
            two_factor_on=two_factor_on,
            sessions_active=sessions.count_active(uid),
            consents=consents,
            last_export=last_export,
        ),
    }


def h_summary(rc: RequestContext):
    return ok(_summary_data(rc))


def card_summary(rc: RequestContext) -> dict:
    from balm.core.db import now_iso

    data = _summary_data(rc)
    return engine.card_summary_out(
        two_factor_on=data["two_factor"]["on"],
        sessions_active=data["sessions_active"],
        consents=data["consents"],
        last_export=data["last_export"],
        as_of=now_iso(),
    )


# ------------------------------------------------------------------ history
def h_history(rc: RequestContext):
    uid = rc.user.id
    limit = _int_query(rc, "limit", DEFAULT_LIMIT, 1, MAX_LIMIT)
    before_seq = None
    raw_before = rc.query.get("before_seq")
    if raw_before not in (None, ""):
        try:
            before_seq = int(raw_before)
        except ValueError:
            raise BadRequest("before_seq must be an integer")
        if before_seq < 1:
            raise BadRequest("before_seq must be >= 1")
    actor = rc.query.get("actor", "all")
    if actor not in ("all", "self", "others"):
        raise BadRequest("actor must be all|self|others")
    category = rc.query.get("category") or None
    if category is not None and not _CATEGORY_RE.match(category):
        raise BadRequest("bad category")
    q = rc.query.get("q") or None
    q_can_match = True
    if q is not None:
        if not _Q_SENT_RE.fullmatch(q):
            raise BadRequest("bad q")
        q = " ".join(q.split()) or None  # ends trimmed, a run of spaces as one
        q_can_match = q is None or _Q_RE.fullmatch(q) is not None

    raw = (audit.for_subject(uid, limit=limit + 1, before_seq=before_seq)
           if q_can_match else [])
    has_more = len(raw) > limit
    next_before = raw[limit - 1]["seq"] if has_more and len(raw) >= limit else None
    filtered = engine.apply_filters(raw, user_id=uid, actor=actor,
                                    category=category, q=q)
    shown = filtered[:limit]  # never show the +1 prefetch row
    view = engine.history_view(
        shown, user_id=uid, lookup=_actor_lookup, limit=limit,
        fetched=len(raw), before_seq=before_seq,
        filters={"actor": actor, "category": category, "q": q},
    )
    view["page"]["has_more"] = has_more
    view["page"]["next_before_seq"] = next_before
    view["filters"]["q_can_match"] = q_can_match
    return ok(view)


# ------------------------------------------------- anchor proof passthrough
class _ShimRequest:
    """Minimal request stand-in so a lane handler can run in-process."""

    def __init__(self, seq: int):
        self.scope = {"client": ("", 0)}
        self.query_params = {}
        self.path_params = {"seq": str(seq)}


def _anchor_proof_route(app):
    """Find the anchor lane's GET proof/<seq> route (CONTRACT §8 anchor)."""
    for lane in getattr(app.state, "lanes", []) or []:
        if getattr(lane, "id", "") != "anchor":
            continue
        for r in lane.routes:
            if (r.method == "GET" and "proof" in r.path
                    and r.path.count("{") == 1):
                return r
    return None


def h_history_proof(rc: RequestContext):
    try:
        seq = int(rc.path.get("seq", ""))
    except ValueError:
        raise BadRequest("seq must be an integer")
    if seq < 1:
        raise BadRequest("seq must be >= 1")
    # Ownership first (404, never 403 — never confirm someone else's seq).
    if not _owns_event(rc.user.id, seq):
        raise NotFoundE("event")
    route = _anchor_proof_route(rc.app)
    if route is None:
        return ok({"available": False, "seq": seq,
                   "reason": "anchor_lane_not_installed"})
    shim_rc = RequestContext(_ShimRequest(seq), settings=rc.settings,
                             app=rc.app, user=rc.user)
    resp = route.handler(shim_rc)
    if getattr(resp, "status_code", None) == 404:
        # ours but not anchored yet — a visible state, not an error
        return ok({"available": False, "seq": seq, "reason": "not_anchored_yet"})
    if rc.query.get("download") == "1":
        # The file is the proof itself, as the Proof card hands it out and as
        # verify_proof.py reads it. The anchor route answers with the proof
        # in its envelope, {"ok": true, "data": {...}}, which the verifier
        # rejects; that envelope used to be the file (ERRATA E41).
        try:
            proof = json.loads(bytes(getattr(resp, "body", b"") or b""))["data"]
        except (ValueError, TypeError, KeyError):
            proof = None
        if getattr(resp, "status_code", 200) != 200 or not isinstance(proof, dict):
            return resp
        anchor_id = (proof.get("anchor") or {}).get("id")
        rc.audit("proof.proof_download", target_type="audit_seq", target_id=str(seq),
                 meta={"anchor": anchor_id} if isinstance(anchor_id, int) else None)
        return raw(json.dumps(proof, indent=2).encode("utf-8"), "application/json",
                   download_name=f"balm-proof-{seq}.json")
    return resp


# ------------------------------------------------------------ consent texts
def h_consent_texts(rc: RequestContext):
    payload = engine.consent_texts_payload()
    payload["allows"] = consent.get_all(rc.user.id)
    return ok(payload)


# ------------------------------------------------------------ export status
def h_export_status(rc: RequestContext):
    job_id = rc.path.get("job_id", "")
    job = rc.jobs.get(job_id, rc.user.id)  # wrong owner -> JobNotFound -> 404
    if job.kind != "account.export":
        raise NotFoundE("export")
    rows = audit.for_subject(rc.user.id, limit=500)
    return ok(engine.export_status_view(
        job, downloaded_job_ids=engine.downloaded_job_ids_from_audit(rows)))


# ------------------------------------------------- ERRATA E1 lane export
def lane_export(rc: RequestContext) -> dict[str, bytes]:
    uid = rc.user.id
    profile = {
        "id": uid, "email": rc.user.email, "display_name": rc.user.display_name,
        "role": rc.user.role, "exported_at": now_iso(),
    }
    # every change of consent, not the newest 1,000 (SQLite: LIMIT -1 is no limit)
    history = consent.events_for(uid, limit=-1)
    return {
        "profile.json": json.dumps(profile, indent=2).encode(),
        "consent_history.json": json.dumps(history, indent=2).encode(),
    }


def build_routes() -> list[Route]:
    return [
        Route("GET", "summary", h_summary, role="member"),
        Route("GET", "history", h_history, role="member"),
        Route("GET", "history/{seq}/proof", h_history_proof, role="member"),
        Route("GET", "consent-texts", h_consent_texts, role="member"),
        Route("GET", "export/status/{job_id}", h_export_status, role="member"),
    ]
