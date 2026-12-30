"""Session-authenticated literature team chat, replay, evidence citations and panel.

Public route namespace is /api/lit/team-chat*. Registration is independent
of the optional lane registry; every request uses the existing session/CSRF
middleware, existing encrypted job pool and core AI egress choke point.

Routes: POST (ask, or save a question) · GET (the owner's recent reviews, a
page at a time, and the one still running, if any) · GET /{id} (one review) ·
DELETE /{id} (delete a review) · POST /{id}/cancel (stop a running review) ·
GET /{id}/cite/{key} (a paper's citation) · GET /panel.
"""
from __future__ import annotations

import copy
import re
import sqlite3

from balm.lanes.litteam import store
from balm.lanes.litteam.engine import FOOTER, REASONS, TeamFailure, TeamRunner
from balm.lanes.litteam.privacy import MAX_QUESTION, redact_query

from . import audit, consent, db, jobs
from .ai import AIUnavailable, EgressRefused
from .lanes import Route
from .web import ApiError, BadRequest, NotFoundE, ok, raw

PREFIX = "/api/lit/team-chat"
JOB_KIND = "lit.team_chat"
# What a review needs: `store` to keep the question and the answer in the
# account, `literature` to search the paper index, `ai_processing` for the
# models that read the papers. Not `swarm`: that is the consent under which
# AI reviewers read a person's own records, and this team never does. Its
# search is fixed medical terms found in the question (privacy.redact_query;
# the question itself reaches neither the index nor a model) and what it
# reads is published papers.
SCOPES = ("store", "literature", "ai_processing")
# Earlier reviews come back a page at a time, newest first; ?before=<id> asks
# for the page after that review (ERRATA E41: the list stopped at the newest 20).
RECENT_PAGE = 20
RUN_ID = re.compile(r"lt_[0-9a-f]{24}\Z")


def _initial(question: str) -> dict:
    safe = redact_query(question)
    return {"question": question, "safe_query": safe.query, "privacy_policy": safe.policy,
            "privacy_notice": "Only recognized medical concepts are searched; identifiers, dates, personal details and unknown terms are excluded.",
            "stage": "queued", "reason": "none", "roster": [], "transcript": [],
            "evidence": [], "final": None, "consensus": False,
            "draft": {"saved": True}, "footer": FOOTER,
            "model_notice": "These are different review roles, not independent clinicians; they may share the same local model. Confidence is an evidence label, not a probability."}


def _fail(payload: dict, reason: str) -> dict:
    payload.update(status="draft", stage="stopped", reason=reason, final=None, consensus=False)
    for agent in payload["roster"]:
        if agent["status"] == "reading":
            agent["status"] = "failed"
    return payload


def _public(payload: dict) -> dict:
    out = dict(payload)
    out["reason_message"] = REASONS.get(out["reason"], REASONS["worker_failed"])
    rid = out["id"]
    # A link is generated ONLY from an owner-authorized evidence key. Neither
    # retrieved metadata nor agent text controls its host/path.
    out["evidence"] = [{**e, "cite_href": f"{PREFIX}/{rid}/cite/{e['id']}"} for e in out["evidence"]]
    if out["final"] is not None:
        out["final"] = {**out["final"], "citations": [
            {**e, "cite_href": f"{PREFIX}/{rid}/cite/{e['id']}"} for e in out["final"]["citations"]]}
    return out


def _load(uid: str, rid: str) -> dict:
    try:
        return store.get(uid, rid)
    except store.RunNotFound:
        raise NotFoundE() from None


def run_job(ctx) -> dict:
    """Existing core workers only; snapshots persist after each actual turn.
    A run its owner deleted is left alone: nothing of it is written again."""
    uid, rid = ctx.user_id, ctx.payload["run_id"]
    try:
        payload = store.get(uid, rid)
    except store.RunNotFound:  # deleted before it started
        return {"run_id": rid, "status": "deleted"}
    if payload["status"] in store.TERMINAL:
        return {"run_id": rid, "status": payload["status"]}

    def check() -> None:
        if not all(consent.is_allowed(uid, scope) for scope in SCOPES):
            raise TeamFailure("consent_revoked")
        # The owner stopped it (h_cancel closed the run) or deleted it: no further turn.
        try:
            state = store.status(uid, rid)
        except store.RunNotFound:
            raise TeamFailure("cancelled_by_user") from None
        if state not in store.ACTIVE:
            raise TeamFailure("cancelled_by_user")

    # The last snapshot saved, and so saved while every consent held (emit
    # checks and saves in one transaction). Empty until this attempt saved one.
    last_saved: list[dict] = []

    def emit(snapshot: dict) -> None:
        with db.tx():
            check()
            store.save(uid, rid, snapshot)
        last_saved[:] = [copy.deepcopy(snapshot)]
        ctx.progress(min(95, 5 + len(snapshot["transcript"]) * 12), snapshot["stage"])

    # A restarted job re-deliberates from a clean transcript, but keeps the
    # monotonic row revision so pollers can safely replace the prior attempt.
    payload.update(transcript=[], evidence=[], roster=[], final=None, members_failed=[])
    try:
        safe = redact_query(payload["question"])
        payload = TeamRunner(ai=ctx.ai, lit=ctx.lit, check_consent=check).run(uid, safe, payload, emit)
    except TeamFailure as exc:
        if exc.reason == "consent_revoked" and last_saved:
            # Papers or a reply that came back after the consent was switched
            # off are not kept: the review is closed as it was last saved.
            payload = last_saved[0]
        payload = _fail(payload, exc.reason)
    except Exception:  # no provider/raw exception text in DB, UI, audit or logs
        payload = _fail(payload, "worker_failed")
    with db.tx():
        try:
            check()  # the owner's consent and the terminal snapshot commit atomically
        except TeamFailure as exc:
            payload = _fail(payload, exc.reason)
        try:
            store.save(uid, rid, payload, payload["status"], finish=True)
        except store.RunNotFound:  # deleted while it worked
            return {"run_id": rid, "status": "deleted"}
    return {"run_id": rid, "status": payload["status"]}


def h_create(rc):
    body = rc.json()
    if set(body) - {"question", "draft_only"}:
        raise BadRequest("Only question and draft_only are accepted")
    question, draft_only = body.get("question"), body.get("draft_only", False)
    if not isinstance(question, str) or not question.strip() or len(question) > MAX_QUESTION:
        raise BadRequest(f"question must be 1..{MAX_QUESTION} characters")
    if type(draft_only) is not bool:
        raise BadRequest("draft_only must be boolean")
    rc.consent.require("store")
    if not draft_only:
        for scope in SCOPES[1:]:
            rc.consent.require(scope)
    uid = rc.user.id
    payload = _initial(question)
    reason = "saved_by_user" if draft_only else ("redaction_empty" if not payload["safe_query"] else None)
    try:
        with db.tx():
            if reason is None and store.active(uid):
                raise ApiError("team_busy", 409, "An evidence team is already running. Replay it before starting another.")
            rid = store.create(uid, payload, "draft" if reason else "queued")
            if reason:
                store.save(uid, rid, _fail(payload, reason), "draft", finish=True)
            else:
                jid = jobs.submit(JOB_KIND, uid, {"run_id": rid})
                store.attach_job(uid, rid, jid)
    except sqlite3.IntegrityError:
        raise ApiError("team_busy", 409, "An evidence team is already running.") from None
    return ok(_public(store.get(uid, rid)), status=201 if reason else 202)


def h_replay(rc):
    payload = _load(rc.user.id, rc.path["run_id"])
    if payload["status"] in store.ACTIVE and payload["job_id"]:
        try:
            job = jobs.get(payload["job_id"], rc.user.id)
            broken = job.status in {"failed", "done"}
        except jobs.JobNotFound:
            broken = True
        if broken:
            # Re-read inside the write lock: the worker may just have finished.
            with db.tx():
                payload = _load(rc.user.id, rc.path["run_id"])
                if payload["status"] in store.ACTIVE:
                    store.save(rc.user.id, payload["id"], _fail(payload, "worker_failed"), "draft", finish=True)
                    payload = store.get(rc.user.id, payload["id"])
    return ok(_public(payload))


def h_list(rc):
    """The owner's recent reviews, newest first, and the id of the one still
    running. The page opens with this: a person who left while a review ran,
    or who wants an earlier answer back, finds it here. A page holds
    RECENT_PAGE reviews; `more` says older ones exist, and ?before=<id of
    the last one shown> gives the next page."""
    uid = rc.user.id
    before = rc.query.get("before") or None
    if before is not None and not RUN_ID.fullmatch(before):
        raise BadRequest("before must be the id of one of your reviews")
    try:
        runs = store.recent(uid, RECENT_PAGE + 1, before=before)
    except store.RunNotFound:
        raise NotFoundE() from None
    more, runs = len(runs) > RECENT_PAGE, runs[:RECENT_PAGE]
    return ok({"runs": runs, "active": next((r["id"] for r in runs if r["status"] in store.ACTIVE), None)
               or store.active(uid), "more": more})


def h_delete(rc):
    """Delete one review: the question as it was typed, the papers, what the
    team said and the answer. Deleting needs no consent (ERRATA E29). A
    review still waiting or working is deleted all the same: its worker finds
    it gone before the next turn and stops; a model call already in flight
    runs out and its reply is dropped. A copy the person downloaded or added
    to a case is theirs and stays."""
    uid, rid = rc.user.id, rc.path["run_id"]
    with db.tx():
        try:
            store.delete(uid, rid)
        except store.RunNotFound:
            raise NotFoundE() from None
        rc.audit("lit.team_delete", target_type="litteam", target_id=rid)
    return ok({"deleted": rid})


def h_cancel(rc):
    """Stop a running review. The run is closed at once as a saved draft
    ("cancelled_by_user"); the worker sees that before its next turn and
    stops. A model call already in flight runs out and its reply is dropped.
    A review that already ended is returned as it is."""
    uid, rid = rc.user.id, rc.path["run_id"]
    payload = _load(uid, rid)
    if payload["status"] in store.ACTIVE:
        with db.tx():
            payload = _load(uid, rid)  # inside the write lock: the worker may just have finished
            if payload["status"] in store.ACTIVE:
                store.save(uid, rid, _fail(payload, "cancelled_by_user"), "draft", finish=True)
                payload = store.get(uid, rid)
    return ok(_public(payload))


def h_cite(rc):
    payload = _load(rc.user.id, rc.path["run_id"])
    evidence = next((e for e in payload["evidence"] if e["id"] == rc.path["ref_id"]), None)
    if evidence is None:
        raise NotFoundE()
    rc.consent.require("literature")
    try:
        citation = rc.lit.cite(evidence["doc_id"], fmt="bibtex", user_id=rc.user.id, purpose="lit.team_cite")
    except (AIUnavailable, EgressRefused):
        raise ApiError("litsearch_unavailable", 503, "The literature service cannot supply this citation right now. No citation was fabricated.") from None
    if not isinstance(citation, str) or not citation.strip():
        raise ApiError("litsearch_unavailable", 503, "The literature service returned no citation.")
    return raw(citation.encode("utf-8"), "text/plain")


# External module boot only: no CSP exception, inline style/script or raw
# question interpolated into HTML. Same V4-first styling as the app shell.
PANEL_HTML = b'''<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>BALM - Literature team</title>
<link rel="stylesheet" href="/static/kit/v4.css">
<link rel="stylesheet" href="/static/kit/balm.css">
</head><body><header class="top"><a class="brand" href="/home"><span class="word">BALM</span></a>
<div class="top-actions"><a class="btn ghost" href="/home">Back to records</a></div></header>
<main id="lit-team-root" class="page"><p>Loading the literature team...</p></main>
<script type="module" src="/static/shell/lit_team.js"></script></body></html>'''


def h_panel(rc):
    return raw(PANEL_HTML, "text/html")


def build_routes() -> list[Route]:
    """Called from web.create_app before lifespan migrations/jobs start."""
    db.register_migrations("litteam", store.MIGRATIONS)
    jobs.register(JOB_KIND, run_job)
    return [Route("POST", PREFIX, h_create),
            Route("GET", PREFIX, h_list),
            Route("GET", PREFIX + "/panel", h_panel),
            Route("POST", PREFIX + "/{run_id}/cancel", h_cancel),
            Route("GET", PREFIX + "/{run_id}/cite/{ref_id}", h_cite),
            Route("GET", PREFIX + "/{run_id}", h_replay),
            Route("DELETE", PREFIX + "/{run_id}", h_delete)]
