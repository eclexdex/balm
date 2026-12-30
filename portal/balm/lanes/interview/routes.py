"""balm.lanes.interview.routes — AI Intake Interview card API (CONTRACT §8, E11).

Adaptive one-question-at-a-time intake, behavior ported from the approved
spine prototype (reference/spine-shell/onboarding.js): create -> question ->
turn -> stop conditions (max turns, user 'done', model 'complete'), with a
visible static question-set fallback when the AI gate is down or
`ai_processing` consent is missing.

Consent map: owner writes (create/turn/next/finish/case/export) need `store`.
The AI question loop needs `ai_processing`; when it is not allowed we do NOT
call the model — the intake continues on the static set, visibly labelled
(degraded_reason=consent). Ownership: every store query is scoped to
rc.user.id — another member's row is a 404 (engine.NotFound), never 403.

Emergencies first (ERRATA E41): the topic and every answer go through Ask's
fixed emergency rules before anything else: before the consent check, the
validation and the store, with no model. One that reads as happening now gets
Ask's notice (`emergency`) and the interview waits: nothing is asked until the
person carries on (POST .../next). The notice is never withheld: when such a
request is refused (keeping records switched off, the question already
answered, the interview finished), nothing is stored and the reply is 200 with
the notice and `refused` (the code, status and message of the refusal). One
that names a sign for an earlier time gets Ask's quiet line (`emergency` with
level `past`) and the next question with it, with no pause.

Looking at someone else's interview (ERRATA: sharing by allow). Neither a
role nor the owner's `share_clinician` consent opens anything. The owner
shares ONE session with ONE named account for a stated time (sharing.py);
that account may read it, and export, add a note or close it only where the
owner ticked those. Every such look is one audit row with the OWNER as
subject and the recipient as actor, written in the same transaction as the
last check of the allow, before anything is returned. No allow, an ended
allow, or an admin without a allow: 404, the same answer as an unknown id.
The consent stays the precondition for making a allow; withdrawing it ends
every allow.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from balm.core import db as db_mod
from balm.core.ai import AIUnavailable
from balm.core.consent import ConsentRequired
from balm.core.crypto import keyring
from balm.core.lanes import CardSpec, Lane, Route
from balm.core.web import ApiError, BadRequest, Forbidden, NotFoundE, RateLimited, raw

from . import engine, sharing, appointments
from balm.lanes.ask import emergency as ask_emergency
from balm.lanes.lifecycle import user_delete_hook

CARD_TIMEOUT_HINT = "balm interview db"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _store(rc) -> engine.Store:
    """The caller's OWN store. Nobody else's can be asked for here."""
    return engine.Store(rc.user.id, rc.db, rc.ukey)


def _bad(e: engine.BadParam) -> BadRequest:
    return BadRequest(str(e))


def _state(e: engine.StateError) -> BadRequest:
    return BadRequest(str(e))


def _own_or_404(rc, sid: str):
    try:
        return _store(rc).get(sid)
    except engine.NotFound as e:
        raise NotFoundE(str(e)) from e


# ------------------------------------------- someone else's interview (allow)
NO_SESSION = "no such interview session"


def _gate(rc, sid: str, act: str) -> dict:
    """The caller's live allow for this session, allowing `act`.

    No allow (never shared with this account, ended, expired, consent
    withdrawn, or the caller is an admin with no allow) is a 404: the same
    answer as an id that does not exist. A live allow that does not include
    `act` is a 403; the caller already reads the session, so that leaks
    nothing.
    """
    allow = sharing.live_allow(rc.db, session_id=sid, recipient_id=rc.user.id)
    if allow is None:
        raise NotFoundE(NO_SESSION)
    if not allow["allows"].get(act):
        raise Forbidden("the person who shared this did not allow that")
    return allow


def _allowed_store(rc, allow: dict) -> engine.Store:
    """The OWNER's store, for the account a live allow names. The only place
    in this lane where another person's key is used."""
    if allow.get("recipient_id") != rc.user.id:
        raise NotFoundE(NO_SESSION)
    owner = allow["owner_id"]
    return engine.Store(owner, rc.db, keyring.for_user(owner))


def _release(rc, sid: str, act: str, counts: dict) -> dict:
    """The last step before anything shared leaves the server: in ONE write
    transaction, check the allow again and write the look under the owner.
    A allow stopped or run out while the reply was being put together stops
    the reply here, and no look is recorded for something not handed over."""
    with db_mod.tx(rc.db):
        allow = _gate(rc, sid, act)
        sharing.record_look(rc.db, allow, act, counts=counts, ip=rc.ip)
    return allow


def _shared_view(rc, allow: dict) -> dict:
    """What the page needs to draw a shared interview: whose it is, until
    when, and which controls the owner allowed."""
    return {"allow_id": allow["id"],
            "member": {"name": sharing.name_of(rc.db, allow["owner_id"])},
            "allows": allow["allows"], "created": allow["created"],
            "expires": allow["expires"]}


def _with_names(rc, reviews: list[dict]) -> list[dict]:
    """Review notes with the display name of who wrote each one."""
    names: dict[str, str | None] = {}
    out = []
    for r in reviews:
        author = r.get("author")
        if author not in names:
            names[author] = sharing.name_of(rc.db, author) if author else None
        out.append({**r, "author_name": names[author]})
    return out


# ------------------------------------------------------- emergencies first
def _emergency(text) -> dict | None:
    """Ask's fixed emergency rules on what the person wrote (no model, no
    consent, nothing stored), or None when it shows no sign (ERRATA E41; the
    rules and their wording are Ask's, E23/E33). Level `now`: the notice, and
    the interview waits. Level `past` (the sign is named for an earlier
    time): Ask's quiet line, shown with the next question; nothing waits."""
    found = ask_emergency.check(text)
    level = found.get("level") if found else None
    lines = list(found.get("lines") or []) if found else []
    if level not in ("now", "past") or (level == "past" and not lines):
        return None
    return {"level": level, "categories": list(found.get("categories") or []),
            "headline": found.get("headline") or "", "lines": lines}


def _is_now(notice: dict | None) -> bool:
    """The notice says it is happening now: the interview waits, and the
    notice is given even when the request itself is refused."""
    return notice is not None and notice["level"] == "now"


def _notice_now(store: engine.Store, sess: dict, turns: list[dict] | None = None) -> dict | None:
    """While an interview can still be answered, the notice (or quiet line)
    for the latest thing the person wrote in it: their latest answer, or the
    topic before there is one. A page opened again shows it as the reply did."""
    if sess["status"] not in ("open", "in_progress"):
        return None
    turns = store.transcript(sess["id"]) if turns is None else turns
    answers = [t["answer"] for t in turns if t.get("answer")]
    return _emergency(answers[-1] if answers else sess["topic"])


def _written(rc, key: str) -> str | None:
    """What the person wrote in this request (`answer` or `topic`), read
    before any check so the emergency rules see it even when the request is
    then refused. Cleaned the way the engine cleans it, so an accepted
    request is rated on exactly what is stored; None when there is no text."""
    try:
        text = rc.json().get(key)
    except ApiError:
        return None
    if not isinstance(text, str):
        return None
    text = " ".join(text.split()) if key == "topic" else text.strip()
    return text[:engine.ANSWER_MAX]


def _refused(rc, e, notice: dict, sid: str | None = None) -> dict:
    """The reply to a request that a check refused (keeping records switched
    off, the question already answered, the interview finished, a value out
    of range, no such interview) while what the person wrote reads as an
    emergency happening now. The refusal stands: nothing was stored and
    nothing is asked. The notice is still given (ERRATA E41; Ask never
    refuses one either). `refused` is the code, status and message the
    refusal would have had; the rest is the interview as it stands."""
    if isinstance(e, ConsentRequired):
        why = {"code": "consent_required", "status": 409, "message": e.scope}
    else:
        why = {"code": e.code, "status": e.status, "message": e.message}
    sess, asked = None, {}
    if sid is not None:
        store = _store(rc)
        try:
            sess = store.get(sid)
        except engine.NotFound:
            sess = None                 # not this person's: nothing is said about it
        if sess is not None and sess["status"] in ("reviewed", "closed"):
            asked = {"done": True, "reason": sess["finish_reason"]}
        elif sess is not None:
            asked = _as_it_stands(store, sid)
    return {"session": sess, "recorded": None, **_ask_payload(rc, asked),
            "emergency": notice, "refused": why}


# ------------------------------------------------------------ the AI loop
def _ask_next(rc, sess: dict) -> dict:
    """Ask EXACTLY ONE next question, or report a stop condition.

    Returns {"question": turn} or {"done": True, "reason": ...}, or, when
    the model failed and every standard question has been asked, neither:
    one failed call never ends an interview; the person can carry on later.
    Static fallback is always visible: source=static + degraded_reason.
    """
    store = _store(rc)
    transcript = store.transcript(sess["id"])
    if rc.consent.allowed("ai_processing"):
        try:
            res = rc.ai.chat(
                engine.build_messages(sess["topic"], transcript),
                role="chat",
                # no output limit of its own: the model thinks first, and a small
                # limit ends the call as ai_truncated (ERRATA E17)
                temperature=0.3,
                json_mode=True,
                purpose="interview.question",
                user_id=rc.user.id,
            )
            question, complete = engine.parse_reply(res.text)
            if complete:
                out = store.finish(sess["id"], "model_complete")
                return {"done": True, "reason": "model_complete",
                        "session": out}
            if question:
                turn = store.ask(sess["id"], question, "ai", res.model)
                return {"question": turn, "source": "ai",
                        "model": res.model}
            # unparseable reply -> honest static fallback, never invented text
            reason = "reply"
        except AIUnavailable:
            reason = "gate"
    else:
        reason = "consent"
    # the first standard question not asked yet: questions the AI asked do
    # not use up the standard set (ERRATA E41)
    q = engine.next_static_question(sess["topic"], [t["question"] for t in transcript])
    if q is None:
        if reason != "consent":
            # the model failed once: wait for the person to carry on
            return {"degraded": True, "degraded_reason": reason}
        out = store.finish(sess["id"], "static_exhausted")
        return {"done": True, "reason": "static_exhausted", "session": out}
    turn = store.ask(sess["id"], q, "static", None)
    return {"question": turn, "source": "static", "degraded": True,
            "degraded_reason": reason}


def _as_it_stands(store: engine.Store, sid: str) -> dict:
    """For a request that met another one asking or finishing at the same
    time: the question waiting now, or how the interview ended. Nothing new
    is asked or written."""
    pend = store.pending(sid)
    if pend is not None:
        return {"question": pend, "source": pend["source"], "model": pend["model"],
                "degraded": pend["source"] == "static"}
    sess = store.get(sid)
    if sess["status"] in ("reviewed", "closed"):
        return {"done": True, "reason": sess["finish_reason"], "session": sess}
    return {}


def _carry_on(rc, store: engine.Store, sess: dict, *, pause: bool = False) -> dict:
    """What follows an answer, a new session, or the person asking to carry
    on: the interview ends at its question limit; an emergency notice
    (`pause`) stops it here, with no question from the model or the standard
    set until the person carries on (ERRATA E41); otherwise exactly ONE next
    question is asked."""
    sid = sess["id"]
    if sess["answered"] >= sess["max_turns"]:
        out = store.finish(sid, "max_turns")
        asked = {"done": True, "reason": "max_turns", "session": out}
    elif pause:
        return {}
    else:
        try:
            asked = _ask_next(rc, sess)
        except engine.StateError:
            return _as_it_stands(store, sid)
    if asked.get("question"):
        rc.audit("interview.ask", target_type="interview", target_id=sid,
                 meta={"session": sid, "idx": asked["question"]["idx"],
                       "source": asked.get("source", "ai")})
    elif asked.get("done"):
        rc.audit("interview.finish", target_type="interview", target_id=sid,
                 meta={"session": sid, "reason": asked["reason"]})
        _emit(rc, asked["session"], "finished",
              f"Interview finished: {sess['topic'][:80]}")
    return asked


def _ask_payload(rc, asked: dict) -> dict:
    """Fixed response shape: every key always present (None where n/a)."""
    return {
        "question": asked.get("question"),
        "done": asked.get("done", False),
        "finish_reason": asked.get("reason"),
        "source": asked.get("source"),
        "model": asked.get("model"),
        "degraded": asked.get("degraded", False),
        "degraded_reason": asked.get("degraded_reason"),
    }


# ------------------------------------------------------------- owner routes
def create_session(rc):
    """POST /api/interview/sessions {topic, max_turns?, case_ref?}.

    Creates the session (status open) and asks the FIRST question — one
    question, from the model when possible, else the static set. The topic
    is checked by Ask's fixed emergency rules first. One that reads as an
    emergency happening now gets Ask's notice (`emergency`) and no question
    yet: the person starts the questions (POST .../next) once they have read
    it. When such a request is refused, nothing is created and the reply is
    200 with the notice and `refused` (see _refused). One about an earlier
    time gets the quiet line with the first question (ERRATA E41).
    """
    notice = _emergency(_written(rc, "topic"))      # the fixed rules, before any check
    try:
        return _create(rc, notice)
    except (ApiError, ConsentRequired) as e:
        # every refusal in _create comes before anything is stored
        if not _is_now(notice):
            raise
        return {**_refused(rc, e, notice), "max_turns": None}


def _create(rc, notice: dict | None):
    rc.consent.require("store")
    body = rc.json()
    try:
        topic = engine.check_topic(body.get("topic"))
        max_turns = engine.check_max_turns(body.get("max_turns"))
        case_ref = body.get("case_ref")
        if case_ref not in (None, ""):
            case_ref = engine.check_case_ref(case_ref)
        else:
            case_ref = None
    except engine.BadParam as e:
        raise _bad(e)
    store = _store(rc)
    sess = store.create(topic, case_ref, max_turns)
    rc.audit("interview.create", target_type="interview",
             target_id=sess["id"], meta={"session": sess["id"]})
    rc.timeline.emit(rc.user.id, card="interview", kind="created",
                     occurred_at=_now(),
                     title=f"Interview started: {topic[:80]}",
                     ref_type="interview", ref_id=sess["id"])
    asked = _carry_on(rc, store, sess, pause=_is_now(notice))
    sess = store.get(sess["id"])
    return {"session": sess, "max_turns": max_turns, **_ask_payload(rc, asked),
            "emergency": notice}


def list_sessions(rc):
    """GET /api/interview/sessions?status= — own sessions only."""
    try:
        status = engine.check_status_filter(rc.query.get("status"))
    except engine.BadParam as e:
        raise _bad(e)
    items = _store(rc).list(status)
    return {"sessions": items, "count": len(items)}


def get_session(rc):
    """GET /api/interview/sessions/{id} — full transcript.

    The owner sees their own. The account a live allow names sees it too
    (reply carries `shared`), and that read is recorded under the owner.
    Everyone else gets a 404.
    """
    sid = rc.path["session_id"]
    store = _store(rc)
    try:
        sess = store.get(sid)
    except engine.NotFound:
        return _shared_read(rc, sid)
    turns = store.transcript(sid)
    return {"session": sess, "turns": turns,
            "pending": store.pending(sid),
            "reviews": _with_names(rc, store.reviews(sid)),
            "emergency": _notice_now(store, sess, turns)}


def _shared_read(rc, sid: str):
    """A recipient reads a session shared with them (one look, audited)."""
    store = _allowed_store(rc, _gate(rc, sid, "read"))
    try:
        sess = store.get(sid)
        turns = store.transcript(sid)
        pending = store.pending(sid)
        reviews = store.reviews(sid)
    except engine.NotFound as e:
        raise NotFoundE(NO_SESSION) from e
    allow = _release(rc, sid, "read",
                     {"turns": len(turns), "notes": len(reviews)})
    return {"session": sess, "turns": turns, "pending": pending,
            "reviews": _with_names(rc, reviews),
            "shared": _shared_view(rc, allow)}


def turn(rc):
    """POST /api/interview/sessions/{id}/turn {answer, turn_id?} — answer +
    next question.

    `turn_id` names the question the person answered (the page always sends
    it): when that question is no longer the one waiting, nothing is stored
    and the answer is refused with 409 `question_moved_on`, so it is never
    filed under a question the person did not see (ERRATA E41).

    Stop conditions: answer 'done' (user), max_turns reached, model
    complete, static set exhausted. The answer is checked by Ask's fixed
    emergency rules first: one that reads as happening now gets the notice
    (`emergency`) and no next question until the person carries on (POST
    .../next). When such an answer is refused (keeping records switched off,
    the question already answered, the interview finished), nothing is stored
    and the reply is 200 with the notice and `refused` (see _refused).
    Otherwise exactly one next question is asked when the session continues;
    an answer about an earlier time gets the quiet line with it.
    """
    notice = _emergency(_written(rc, "answer"))     # the fixed rules, before any check
    try:
        return _turn(rc, notice)
    except (ApiError, ConsentRequired) as e:
        # every refusal in _turn comes before the answer is stored
        if not _is_now(notice):
            raise
        return _refused(rc, e, notice, rc.path.get("session_id"))


def _turn(rc, notice: dict | None):
    rc.consent.require("store")
    sid = rc.path["session_id"]
    store = _store(rc)
    sess = _own_or_404(rc, sid)
    body = rc.json()
    answer = body.get("answer")
    turn_id = body.get("turn_id")
    if turn_id is not None and (not isinstance(turn_id, str) or not 1 <= len(turn_id) <= 64):
        raise BadRequest("turn_id must be the id of the question being answered")
    recorded = None
    if engine.is_done_token(answer if isinstance(answer, str) else ""):
        try:
            out = store.finish(sid, "user_done")
        except engine.StateError as e:
            raise _state(e)
        rc.audit("interview.finish", target_type="interview", target_id=sid,
                 meta={"session": sid, "reason": "user_done"})
        _emit(rc, out, "finished",
              f"Interview finished: {sess['topic'][:80]}")
        return {"session": out, "recorded": None, "question": None,
                "done": True, "finish_reason": "user_done", "emergency": None}
    try:
        recorded = store.answer_pending(sid, answer, turn_id)
    except engine.BadParam as e:
        raise _bad(e)
    except engine.Stale as e:
        raise ApiError("question_moved_on", 409, str(e)) from None
    except engine.StateError as e:
        raise _state(e)
    except engine.NotFound as e:
        raise NotFoundE(str(e)) from e
    rc.audit("interview.answer", target_type="interview", target_id=sid,
             meta={"session": sid, "idx": recorded["idx"]})
    sess = store.get(sid)
    asked = _carry_on(rc, store, sess, pause=_is_now(notice))
    return {"session": store.get(sid), "recorded": recorded,
            **_ask_payload(rc, asked), "emergency": notice}


def next_question(rc):
    """POST /api/interview/sessions/{id}/next — carry on an interview with no
    question waiting: one an emergency notice paused, or one whose question
    call never finished (a restart, a lost reply, a failed model call once
    every standard question was asked). Asks exactly ONE next question, or
    reports the stop. A question already waiting is returned as it is and
    nothing new is asked (a second tab, a double click) (ERRATA E41)."""
    rc.consent.require("store")
    sid = rc.path["session_id"]
    store = _store(rc)
    sess = _own_or_404(rc, sid)
    if sess["status"] not in ("open", "in_progress"):
        raise BadRequest(f"cannot ask in state {sess['status']}")
    if store.pending(sid) is not None:
        asked = _as_it_stands(store, sid)
    else:
        asked = _carry_on(rc, store, sess)
    sess = store.get(sid)
    return {"session": sess, "recorded": None, **_ask_payload(rc, asked),
            "emergency": _notice_now(store, sess)}


def finish(rc):
    """POST /api/interview/sessions/{id}/finish — applicant ends the intake."""
    rc.consent.require("store")
    sid = rc.path["session_id"]
    store = _store(rc)
    sess = _own_or_404(rc, sid)
    try:
        out = store.finish(sid, "manual")
    except engine.StateError as e:
        raise _state(e)
    rc.audit("interview.finish", target_type="interview", target_id=sid,
             meta={"session": sid, "reason": "manual"})
    _emit(rc, out, "finished", f"Interview finished: {sess['topic'][:80]}")
    return {"session": out, "done": True, "finish_reason": "manual"}


def set_case(rc):
    """POST /api/interview/sessions/{id}/case {case_ref} — link to a case."""
    rc.consent.require("store")
    sid = rc.path["session_id"]
    store = _store(rc)
    _own_or_404(rc, sid)
    body = rc.json()
    case_ref = body.get("case_ref")
    try:
        out = store.set_case_ref(
            sid, case_ref if case_ref not in (None, "") else None)
    except engine.BadParam as e:
        raise _bad(e)
    except engine.StateError as e:
        raise _state(e)
    if out["case_ref"]:
        rc.audit("interview.link_case", target_type="interview",
                 target_id=sid, meta={"session": sid})   # never the reference that was typed
        rc.timeline.emit(rc.user.id, card="interview", kind="linked",
                         occurred_at=_now(),
                         # the case's internal id is not a title a person can read
                         title="Interview linked to a case",
                         ref_type="interview", ref_id=sid)
    else:
        rc.audit("interview.unlink_case", target_type="interview",
                 target_id=sid, meta={"session": sid})
    return {"session": out}


def export_session(rc):
    """GET /api/interview/sessions/{id}/export?format=json|txt — audited.

    The owner's own export needs `store`. The account a live allow names may
    export only when the owner ticked "download a copy" (see _shared_export).
    """
    sid = rc.path["session_id"]
    store = _store(rc)
    try:
        sess = store.get(sid)
    except engine.NotFound:
        return _shared_export(rc, sid)
    rc.consent.require("store")
    try:
        fmt = engine.check_format(rc.query.get("format"))
    except engine.BadParam as e:
        raise _bad(e)
    turns = store.transcript(sid)
    reviews = store.reviews(sid)
    rc.audit("interview.export", target_type="interview", target_id=sid,
             meta={"session": sid, "format": fmt, "turns": len(turns)})
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    name = f"balm-interview-{sid}-{stamp}." + ("txt" if fmt == "txt" else "json")
    if fmt == "txt":
        return raw(engine.build_transcript_txt(sess, turns, reviews),
                   "text/plain; charset=utf-8", download_name=name)
    return raw(engine.build_transcript_json(sess, turns, reviews),
               "application/json", download_name=name)


def _shared_export(rc, sid: str):
    """A recipient downloads a copy. The file is put together first; the allow
    is checked again and the look written (one transaction) only then, so a
    allow stopped while the file was being made means no file leaves."""
    store = _allowed_store(rc, _gate(rc, sid, "export"))
    try:
        fmt = engine.check_format(rc.query.get("format"))
    except engine.BadParam as e:
        raise _bad(e)
    try:
        sess = store.get(sid)
        turns = store.transcript(sid)
        reviews = store.reviews(sid)
    except engine.NotFound as e:
        raise NotFoundE(NO_SESSION) from e
    if fmt == "txt":
        data = engine.build_transcript_txt(sess, turns, reviews)
        mime = "text/plain; charset=utf-8"
    else:
        data = engine.build_transcript_json(sess, turns, reviews)
        mime = "application/json"
    _release(rc, sid, "export", {"format": fmt, "turns": len(turns)})
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    return raw(data, mime,
               download_name=f"balm-interview-{sid}-{stamp}.{fmt}")


def _review_counts(rc, c: dict) -> dict:
    """A finished interview waits for a clinician only while someone can read
    it: a live allow (ERRATA E30). One shared with nobody is finished, not
    awaiting review: `awaiting_review` counts the shared ones,
    `finished_not_shared` the others (ERRATA E41)."""
    finished = c["awaiting_review"]
    waiting = 0
    if finished:
        shared = {g["session_id"] for g in sharing.list_for_owner(rc.db, rc.user.id)
                  if g["status"] == "active"}
        waiting = sum(1 for s in _store(rc).list("reviewed") if s["id"] in shared)
    return {**c, "awaiting_review": waiting, "finished_not_shared": finished - waiting}


def summary(rc):
    """GET /api/interview/summary — page-head counts."""
    return _review_counts(rc, _store(rc).counts())


# ---------------------------------------- acts on a shared interview (allow)
def review(rc):
    """POST /api/interview/sessions/{id}/review {note} — add a note to an
    interview shared with the caller, when its owner allowed notes.

    The allow check, the note and the audit row (owner = subject) are one
    transaction: a allow that ended leaves no note behind.
    """
    sid = rc.path["session_id"]
    _gate(rc, sid, "annotate")          # 404 / 403 before the body is read
    try:
        text = engine.check_note(rc.json().get("note"))
    except engine.BadParam as e:
        raise _bad(e)
    with db_mod.tx(rc.db):
        allow = _gate(rc, sid, "annotate")
        store = _allowed_store(rc, allow)
        try:
            sess = store.get(sid)
            if sess["status"] not in ("reviewed", "closed"):
                raise BadRequest("session is not awaiting review")
            note = store.add_review(sid, text, author_id=rc.user.id)
        except engine.NotFound as e:
            raise NotFoundE(NO_SESSION) from e
        rc.timeline.emit(allow["owner_id"], card="interview", kind="reviewed",
                         occurred_at=_now(),
                         title=(f"{rc.user.display_name} added a note to an"
                                " interview you shared")[:120],
                         ref_type="interview", ref_id=sid)
        sharing.record_look(rc.db, allow, "annotate", ip=rc.ip)
    return {"note": {**note, "author_name": rc.user.display_name}}


def close(rc):
    """POST /api/interview/sessions/{id}/close — close an interview shared
    with the caller, when its owner allowed closing (one transaction with
    the allow check and the audit row, as for a note)."""
    sid = rc.path["session_id"]
    _gate(rc, sid, "close")
    with db_mod.tx(rc.db):
        allow = _gate(rc, sid, "close")
        store = _allowed_store(rc, allow)
        try:
            topic = store.get(sid)["topic"]
            out = store.set_status(sid, "closed")
        except engine.NotFound as e:
            raise NotFoundE(NO_SESSION) from e
        except engine.StateError as e:
            raise _state(e)
        rc.timeline.emit(allow["owner_id"], card="interview", kind="closed",
                         occurred_at=_now(),
                         title=(f"{rc.user.display_name} closed an interview"
                                f" you shared: {topic}")[:120],
                         ref_type="interview", ref_id=sid)
        sharing.record_look(rc.db, allow, "close", ip=rc.ip)
    return {"session": out, "shared": _shared_view(rc, allow)}


# ------------------------------------------------- sharing: the owner's side
def _share_bad(e: Exception) -> BadRequest:
    return BadRequest(str(e))


def _find_person(rc, code) -> dict:
    """Sharing code -> the account it names (one 404 for every miss)."""
    try:
        return sharing.find_person(rc.db, code, asker_id=rc.user.id)
    except sharing.TooManyTries:
        raise RateLimited("too many wrong codes; try again in an hour") from None
    except sharing.BadParam as e:
        raise _share_bad(e)
    except sharing.NoSuchPerson:
        raise NotFoundE("no clinician has that code") from None


def sharing_overview(rc):
    """GET /api/interview/sharing — the caller's own sharing: who each
    interview is shared with and until when, and every look so far (who,
    what, when). `notice` is the one-time message for people whose
    interviews were open under the old rule."""
    con = rc.db
    topics = {s["id"]: s["topic"] for s in _store(rc).list()}
    allows = [{**g, "topic": topics.get(g["session_id"])}
              for g in sharing.list_for_owner(con, rc.user.id)]
    for g in allows:
        g.pop("recipient_id", None)
    looks = [{**look, "topic": topics.get(look["session_id"])}
             for look in sharing.looks_for_owner(con, rc.user.id)]
    return {
        "consent": rc.consent.allowed(sharing.CONSENT_SCOPE),
        "notice": sharing.notice_for(con, rc.user.id),
        "limits": {"default_days": sharing.DEFAULT_DAYS,
                   "max_days": sharing.MAX_DAYS,
                   "choices": list(sharing.DAY_CHOICES)},
        "allows": allows,
        "looks": looks,
        "can_receive": sharing.can_receive(con, rc.user.id),
    }


def sharing_lookup(rc):
    """POST /api/interview/sharing/lookup {code} — who a sharing code
    belongs to, so the person can check the name before sharing. Needs the
    sharing consent; wrong codes are limited."""
    rc.consent.require(sharing.CONSENT_SCOPE)
    person = _find_person(rc, rc.json().get("code"))
    return {"person": {"name": person["display_name"]}}


def create_allow(rc):
    """POST /api/interview/sessions/{id}/allows {code, days?, allow?} —
    share ONE of the caller's interviews with the account the code names.
    allow = {export, annotate, close} booleans; reading is always included.
    """
    sid = rc.path["session_id"]
    _own_or_404(rc, sid)                # a foreign id is a 404 before consent
    rc.consent.require(sharing.CONSENT_SCOPE)
    body = rc.json()
    try:
        days = sharing.check_days(body.get("days"))
        allow = sharing.check_allow(body.get("allow"))
    except sharing.BadParam as e:
        raise _share_bad(e)
    person = _find_person(rc, body.get("code"))
    # the allow and its record are one transaction: no allow without its
    # audit row
    with db_mod.tx(rc.db):
        try:
            allow = sharing.create_allow(
                rc.db, owner_id=rc.user.id, session_id=sid,
                recipient_id=person["id"], days=days, allow=allow)
        except sharing.NotFound as e:
            raise NotFoundE(NO_SESSION) from e
        except sharing.ConsentOff as e:
            raise ConsentRequired(str(e)) from None
        except sharing.NoSuchPerson:
            raise NotFoundE("no clinician has that code") from None
        except sharing.BadParam as e:
            raise _share_bad(e)
        rc.timeline.emit(rc.user.id, card="interview", kind="shared",
                         occurred_at=_now(),
                         title=f"Interview shared with {person['display_name']}"[:120],
                         ref_type="interview", ref_id=sid)
        rc.audit("interview.share_allow", target_type="interview",
                 target_id=sid,
                 meta={"session": sid, "allow": allow["id"],
                       "recipient": person["id"], "days": days,
                       "export": allow["export"],
                       "annotate": allow["annotate"],
                       "close": allow["close"]})
    allow.pop("recipient_id", None)
    return {"allow": allow}


def revoke_allow(rc):
    """POST /api/interview/allows/{allow_id}/revoke — stop sharing, at once.
    Needs no consent: stopping must always be possible. The stop is committed
    before it is written to the audit log, so nothing can keep a allow open.
    """
    try:
        before = sharing.get_allow(rc.db, owner_id=rc.user.id,
                                   allow_id=rc.path["allow_id"])
        allow = sharing.revoke_allow(rc.db, owner_id=rc.user.id,
                                     allow_id=rc.path["allow_id"])
    except sharing.NotFound as e:
        raise NotFoundE("no such sharing") from e
    if before["status"] in sharing.STOPPABLE:
        rc.audit("interview.share_revoke", target_type="interview",
                 target_id=allow["session_id"],
                 meta={"session": allow["session_id"], "allow": allow["id"]})
    allow.pop("recipient_id", None)
    return {"allow": allow}


def notice_seen(rc):
    """POST /api/interview/sharing/notice/seen — the person has read the
    one-time notice about named sharing."""
    sharing.mark_notice_seen(rc.db, rc.user.id)
    return {"notice": None}


# ---------------------------------------------- sharing: the clinician's side
def shared_with_me(rc):
    """GET /api/interview/shared — interviews shared with the caller right
    now: whose, since when, until when and what is allowed. No interview
    content is in this list; opening one is the look that gets recorded."""
    items = sharing.list_for_recipient(rc.db, rc.user.id)
    return {"shared": items, "count": len(items)}


def code_get(rc):
    """GET /api/interview/sharing/code — the caller's own sharing code."""
    return {"code": sharing.get_code(rc.db, rc.ukey, rc.user.id)}


def code_new(rc):
    """POST /api/interview/sharing/code — make (or replace) the caller's
    sharing code. An earlier code stops working at once."""
    code = sharing.new_code(rc.db, rc.ukey, rc.user.id)
    rc.audit("interview.share_code_new", target_type="interview")
    return {"code": code}


# ------------------------------------------------------------- card + E1
def _emit(rc, sess: dict, kind: str, title: str) -> None:
    rc.timeline.emit(rc.user.id, card="interview", kind=kind,
                     occurred_at=_now(), title=title[:120],
                     ref_type="interview", ref_id=sess["id"])


def card_summary(rc):
    """CardSpec.summary for the home tile (CONTRACT §6 TileData rows)."""
    c = _review_counts(rc, _store(rc).counts())
    rows = [
        {"label": "Active sessions", "value": str(c["open"] + c["in_progress"]),
         "hint": "open + in progress"},
        {"label": "Awaiting clinician review",
         "value": str(c["awaiting_review"])},
        {"label": "Questions answered", "value": str(c["questions_answered"])},
        {"label": "Closed", "value": str(c["closed"])},
        # the whole timestamp: the home page prints it in the reader's own
        # time zone (the cut-off form was a bare UTC clock time)
        {"label": "Last activity",
         "value": c["last_activity"] or "—"},
    ]
    out = {
        "rows": rows,
        "source": CARD_TIMEOUT_HINT,
        "as_of": _now(),
        "stale": False,
        "error": None,
    }
    if c["awaiting_review"]:
        out["badge"] = {"text": "awaiting review", "tone": "hold"}
    # people whose interviews were open under the old sharing rule are told
    # on the home page too, until they have read the notice on the card
    if sharing.notice_for(rc.db, rc.user.id):
        out["badge"] = {"text": "sharing has changed", "tone": "hold"}
    return out


def account_export(rc) -> dict:
    """ERRATA E1 lane export hook — network-free files under interview/."""
    store = _store(rc)
    files: dict[str, bytes] = {}
    for sess in store.list():
        turns = store.transcript(sess["id"])
        reviews = store.reviews(sess["id"])
        files[f"{sess['id']}.json"] = engine.build_transcript_json(
            sess, turns, reviews)
        files[f"{sess['id']}.txt"] = engine.build_transcript_txt(
            sess, turns, reviews)
    files["index.json"] = json.dumps(
        [{"id": s["id"], "topic": s["topic"], "status": s["status"],
          "case_ref": s["case_ref"], "asked": s["asked"],
          "answered": s["answered"]} for s in store.list()],
        indent=2, ensure_ascii=True).encode("utf-8")
    from .conversation import export_files
    name = "interview-conversations.json"
    files[name] = export_files(rc)[name]
    return files


LANE = Lane(
    id="interview",
    title="Interview",
    card=CardSpec(kind="interview", title="Interview", summary=card_summary),
    routes=[
        Route("GET", "conversations", appointments.status),
        Route("POST", "step", appointments.step),
        Route("POST", "sessions", create_session),
        Route("GET", "sessions", list_sessions),
        Route("GET", "sessions/{session_id}", get_session),
        Route("POST", "sessions/{session_id}/turn", turn),
        Route("POST", "sessions/{session_id}/next", next_question),
        Route("POST", "sessions/{session_id}/finish", finish),
        Route("POST", "sessions/{session_id}/case", set_case),
        Route("GET", "sessions/{session_id}/export", export_session),
        Route("POST", "sessions/{session_id}/review", review,
              role="clinician"),
        Route("POST", "sessions/{session_id}/close", close,
              role="clinician"),
        Route("GET", "summary", summary),
        # sharing one interview with one named account (sharing.py)
        Route("GET", "sharing", sharing_overview),
        Route("POST", "sharing/lookup", sharing_lookup),
        Route("POST", "sharing/notice/seen", notice_seen),
        Route("POST", "sessions/{session_id}/allows", create_allow),
        Route("POST", "allows/{allow_id}/revoke", revoke_allow),
        Route("GET", "shared", shared_with_me, role="clinician"),
        Route("GET", "sharing/code", code_get, role="clinician"),
        Route("POST", "sharing/code", code_new, role="clinician"),
    ],
    migrations=engine.MIGRATIONS + sharing.MIGRATIONS + appointments.MIGRATIONS,
    jobs={},
    export=account_export,
    # a allow made BY the person goes with their account; a allow made TO
    # them stays in its owner's record and is dead (live_allow: no account)
    on_user_delete=user_delete_hook(("interview_allows", "owner_id"),
                                    ("interview_looks", "owner_id"),
                                    "interview_share_codes",
                                    "interview_share_notice",
                                    "interview_conversation_next", "interview_conversation_receipts",
                                    "interview_conversation_link",
                                    ("interview_reviews", "owner_id"),
                                    "interview_turns", "interview_sessions"),
)
