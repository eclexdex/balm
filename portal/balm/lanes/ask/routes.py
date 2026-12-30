"""balm.lanes.ask.routes — Ask: a plain question about your own records.

A person types a question. Fixed rules check it for an emergency first
(emergency.py), then for a request for a diagnosis, advice or a prediction
(intent.py). BALM finds the parts of the person's own records the question
is about (corpus.py over the other cards' export hooks, retrieve.py), one
model call writes a few sentences from those excerpts only (answer.py), and a
guard drops every sentence the excerpts do not carry (guard.py). The turn is
sealed and kept in the card's own history (store.py).

Consents. Asking needs `store` (the turn is kept), `ai_processing` (a model
reads record text) and `swarm` (the consent that lets a card read across the
other cards). The emergency rules need none of them: `screen` always
answers, and an emergency that is happening now is answered without reading
any record or calling any model.

Ownership: every store query is scoped to rc.user.id, so another member's
(or an admin's) conversation is a 404, never a 403.

No timeline entries: an answer is an AI-written summary, not a record, and
must never be selectable as one by another card.

Audit actions: ask.question (one per question: outcome, refusal class,
emergency level, cards and records read, excerpts sent, sentences kept and
dropped; never the question or any record text), ask.delete_turn,
ask.delete_thread, ask.clear. The model call itself is audited by the AI
client as ai.call with purpose ask.answer.
"""
from __future__ import annotations

import threading

from balm.core import db as db_mod
from balm.core import home as home_mod
from balm.core.lanes import CardSpec, Lane, Route
from balm.core.web import ApiError, BadRequest, NotFoundE, RateLimited, RequestContext, today_for
from balm.lanes.lifecycle import user_delete_hook
from balm.lanes.swarm.engine.sources import LaneContentSource

from . import answer, corpus, cortex, desk, store, threads

REQUIRED_CONSENTS = ("store", "ai_processing", "swarm")
READ_CONSENT = "swarm"       # the consent under which a card reads across the other cards
EXAMPLES = (
    "When did my numbness start?",
    "What did my last MRI say?",
    "Which of my medicines were started this year?",
    "What was my most recent HbA1c result?",
)
THREADS_ON_PAGE = 30

_BUSY: set[str] = set()      # one question at a time per person (one model call in flight)
_BUSY_LOCK = threading.Lock()


def _store(rc) -> store.Store:
    return store.Store(rc.user.id, rc.db, rc.ukey)


def _guard(fn, *args, **kw):
    try:
        return fn(*args, **kw)
    except store.NotFound as e:
        raise NotFoundE("not found") from e
    except store.ThreadFull as e:
        raise ApiError("thread_full", 400, "This conversation is full. Start a new one.") from e
    except answer.BadQuestion as e:
        raise BadRequest(str(e)) from e


def record_source(rc) -> LaneContentSource:
    """The Swarm's content source over the cards Ask reads, as this person.

    Only cards this server offers are read. A lane hook's own audit call is
    dropped: the read is recorded once, as ask.question, so the person sees
    that Ask read their records and not a phantom export."""
    user = rc.user
    settings, app, tz = rc.settings, rc.app, rc.tz

    class _ReadContext(RequestContext):
        def audit(self, action, *, target_type=None, target_id=None, meta=None):
            return None

    def factory(_lane_id: str):
        return _ReadContext(None, settings=settings, app=app, user=user, tz=tz)

    try:
        offered = set(home_mod.get_offered(app))
    except Exception:  # noqa: BLE001 — no offering stored: every installed card counts
        offered = None
    lanes = [lane for lane in getattr(app.state, "lanes", [])
             if lane.id in corpus.CARD_TITLES and (offered is None or lane.id in offered)]
    return LaneContentSource(lanes, factory)


def _consents(rc) -> dict:
    return {scope: bool(rc.consent.allowed(scope)) for scope in REQUIRED_CONSENTS}


# --------------------------------------------------------------- overview
def overview(rc):
    """GET /api/ask/overview — what the page needs before a question: which
    consents are on, what Ask can read right now (per card, with the cards
    that are not available and why), the person's conversations, the notes
    and the limits. No model call."""
    consents = _consents(rc)
    if consents[READ_CONSENT]:
        try:
            sources = corpus.build(record_source(rc)).searched()
        except Exception:  # noqa: BLE001 — the page still opens
            sources = [{"card": c, "title": t, "state": corpus.UNAVAILABLE, "records": 0} for c, t in corpus.CARDS]
    else:
        sources = corpus.consent_off_state()
    threads, older = _page(_store(rc).threads(THREADS_ON_PAGE + 1), THREADS_ON_PAGE)
    return {
        "ready": all(consents.values()),
        "consents": consents,
        "needs": [scope for scope in REQUIRED_CONSENTS if not consents[scope]],
        "sources": sources,
        "records": sum(s["records"] for s in sources),
        "threads": threads,
        "threads_next": older,
        "examples": list(EXAMPLES),
        "limits": {"question_max": answer.QUESTION_MAX, "thread_turns": store.THREAD_TURNS},
        "notes": {"ai": answer.AI_NOTE, "not_in_records": answer.NOT_IN_RECORDS_TEXT},
        "today": today_for(rc),
    }


# ----------------------------------------------------------------- screen
def screen(rc):
    """POST /api/ask/screen {question} — the fixed rules alone, at once: the
    emergency notice (if any) and whether Ask will decline the question. Needs
    no consent, reads no record, calls no model, keeps nothing."""
    question = _guard(answer.check_question, rc.json().get("question"))
    return answer.screen(question)


# -------------------------------------------------------------- questions
def trace_context(rc):
    """A transient, exact term lookup. No query in the path, no model or new history."""
    term = threads.clean_term(rc.json().get("term"))
    if not term:
        raise BadRequest("Enter a short term, such as asthma, not a sentence or link.")
    emergency = answer.screen(term).get("emergency")
    if emergency and emergency.get("level") == "now":
        return {"emergency": emergency, "mentions": []}
    for scope in REQUIRED_CONSENTS:
        rc.consent.require(scope)
    uid = rc.user.id
    with _BUSY_LOCK:
        if uid in _BUSY:
            raise RateLimited("One search at a time. Please try again.")
        _BUSY.add(uid)
    try:
        cp = corpus.build(record_source(rc), cards=threads.CARDS)
        data = threads.collect(cp, term)
        for scope in REQUIRED_CONSENTS:
            rc.consent.require(scope)
        rc.audit("ask.context", meta={"scanned": data["scanned"], "mentions": data["total"],
                                      "limited": data["limited"]})
        return data
    finally:
        with _BUSY_LOCK:
            _BUSY.discard(uid)


def ask_question(rc):
    """POST /api/ask/questions {question, thread_id?} — one question, one
    stored turn. With `thread_id` it is a follow-up: the earlier turn's
    records stay in view. 409 consent_required names the missing consent;
    429 when this person already has a question in flight; 503 ai_* when the
    model did not give a usable answer (nothing is stored then).

    An emergency that is happening now is never refused: it needs no consent,
    does not wait for a question in flight, and a conversation that is full,
    gone or not this person's only means the notice starts a new one."""
    body = rc.json()
    question = _guard(answer.check_question, body.get("question"))
    use_cortex = body.get('cortex', False)
    if type(use_cortex) is not bool:
        raise BadRequest('Cortex must be on or off.')
    thread_id = body.get("thread_id")
    if thread_id is not None and not isinstance(thread_id, str):
        raise BadRequest("thread_id must be text")
    st = _store(rc)
    uid = rc.user.id
    if not answer.needs_records(question):
        return _emergency_turn(rc, st, question, thread_id)

    for scope in REQUIRED_CONSENTS:
        rc.consent.require(scope)
    prior = None
    if thread_id:
        turns = _guard(st.thread, thread_id)
        if len(turns) >= store.THREAD_TURNS:
            _guard(_full)
        last = turns[-1]
        prior = {"question": last.get("question", ""),
                 "answer": " ".join(s.get("text", "") for s in last.get("sentences") or []),
                 "in_view": last.get("in_view") or []}
    with _BUSY_LOCK:
        if uid in _BUSY:
            raise RateLimited("One question at a time. Wait for the answer, then ask again.")
        _BUSY.add(uid)
    try:
        screen_result = answer.screen(question)
        deep = use_cortex and not screen_result['refusal'] and not screen_result['emergency']
        evidence = cortex.Evidence(rc) if deep else None
        found = evidence.cp if evidence else corpus.build(record_source(rc))
        prepared = evidence.retrieve(question, today_for(rc), prior) if evidence else None

        def still_allowed():
            for scope in REQUIRED_CONSENTS:
                rc.consent.require(scope)
            if evidence:
                evidence.check()

        try:
            turn_body = answer.ask(question, corpus=found, ai=rc.ai, user_id=uid, today=today_for(rc),
                                   prior=prior, check_consent=still_allowed, prepared=prepared)
        except answer.Unreadable:
            raise ApiError("ai_unusable", 503, "The AI's answer could not be read. Please try again.") from None
        # a consent withdrawn while the model wrote (it can take minutes): the answer is shown
        # this once and kept nowhere
        saved = None
        if evidence:
            with db_mod.tx(rc.db):
                still_allowed()
                turn_body['retrieval_mode'] = evidence.mode
                turn_body['evidence_scope'] = evidence.info()
                saved = _guard(st.add, thread_id or None, turn_body)
                rc.audit('ask.cortex', meta={'count': len(turn_body['sources']), 'mode': evidence.mode})
        elif all(rc.consent.allowed(scope) for scope in REQUIRED_CONSENTS):
            saved = _guard(st.add, thread_id or None, turn_body)
    finally:
        with _BUSY_LOCK:
            _BUSY.discard(uid)
    return _answered(rc, turn_body, saved, bool(prior))


def _full():
    raise store.ThreadFull("this conversation is full")


def _emergency_turn(rc, st, question: str, thread_id):
    """The notice alone: no record read, no model, no consent needed. Kept in
    the history when the person lets BALM keep things (`store`), in the
    conversation it was asked in when that is possible, else in a new one."""
    turn_body = answer.ask(question, corpus=None, ai=None, user_id=rc.user.id, today=today_for(rc))
    saved = None
    if rc.consent.allowed("store"):
        try:
            saved = st.add(thread_id or None, turn_body)
        except (store.NotFound, store.ThreadFull):
            saved = st.add(None, turn_body)
    return _answered(rc, turn_body, saved, False)


def _answered(rc, turn_body: dict, saved: dict | None, follow_up: bool):
    emergency = turn_body.get("emergency") or {}
    searched = [s for s in turn_body["searched"] if s["state"] == corpus.SEARCHED]
    rc.audit("ask.question", target_type="ask_turn", target_id=saved["id"] if saved else None, meta={
        "outcome": turn_body["outcome"],
        "class": (turn_body.get("refusal") or {}).get("class") or "none",
        "emergency": emergency.get("level") or "none",
        "cards": len(searched),
        "records": sum(s["records"] for s in searched),
        "excerpts": int(turn_body.get("retrieved") or 0),
        "kept": len(turn_body["sentences"]),
        "dropped": int(turn_body["dropped"]["count"]),
        "ai_calls": int(turn_body["ai"]["calls"]),
        "follow_up": follow_up,
    })
    turn = saved if saved else {"id": None, "thread_id": None, "outcome": turn_body["outcome"],
                                "asked_at": None, **turn_body}
    return {"turn": store.public_turn(turn), "thread_id": turn["thread_id"], "saved": bool(saved)}


# ---------------------------------------------------------------- history
def _page(threads: list[dict], size: int) -> tuple[list[dict], str | None]:
    """(the first `size`, the id to list older ones after, or None when none remain)."""
    return threads[:size], (threads[size - 1]["thread_id"] if len(threads) > size else None)


def list_threads(rc):
    """GET /api/ask/threads[?before=<thread_id>] — own conversations, newest
    first, store.LIST_CAP at a time. `next`, present only when older ones
    remain, is the `before` that lists them."""
    before = rc.query.get("before")
    threads, older = _page(_guard(_store(rc).threads, store.LIST_CAP + 1, before), store.LIST_CAP)
    out = {"threads": threads, "count": len(threads)}
    if older:
        out["next"] = older
    return out


def get_thread(rc):
    """GET /api/ask/threads/{thread_id} — one conversation, oldest turn first."""
    turns = _guard(_store(rc).thread, rc.path["thread_id"])
    return {"thread_id": rc.path["thread_id"], "turns": [store.public_turn(t) for t in turns],
            "full": len(turns) >= store.THREAD_TURNS}


def delete_thread(rc):
    """DELETE /api/ask/threads/{thread_id} — a whole conversation."""
    n = _guard(_store(rc).delete_thread, rc.path["thread_id"])
    rc.audit("ask.delete_thread", target_type="ask_thread", target_id=rc.path["thread_id"], meta={"turns": n})
    return {"deleted": rc.path["thread_id"], "turns_deleted": n}


def delete_turn(rc):
    """DELETE /api/ask/turns/{turn_id} — one question and its answer."""
    gone = _guard(_store(rc).delete_turn, rc.path["turn_id"])
    rc.audit("ask.delete_turn", target_type="ask_turn", target_id=gone["id"])
    return {"deleted": gone["id"], "thread_id": gone["thread_id"]}


def clear_history(rc):
    """DELETE /api/ask/history — every question and answer this person has."""
    n = _store(rc).delete_all()
    rc.audit("ask.clear", target_type="ask_history", meta={"turns": n})
    return {"turns_deleted": n}


# ---------------------------------------------------------- tile + export
def card_summary(rc):
    """CardSpec.summary for the home tile (CONTRACT §6 TileData rows). Reads
    this card's own table only (no decryption), well inside the 2 s budget."""
    s = _store(rc).summary()
    rows = [
        {"label": "Questions asked", "value": str(s["questions"])},
        {"label": "Last question", "value": s["last_asked"][:10] if s["last_asked"] else "—"},
        {"label": "Answered from your records", "value": str(s["answered"])},
        {"label": "Not in your records", "value": str(s["not_in_records"])},
    ]
    return {"rows": rows, "source": "balm ask db", "as_of": s["last_asked"] or db_mod.now_iso(),
            "stale": False, "error": None}


def account_export(rc) -> dict:
    """ERRATA E1 lane export hook: ask/history.txt (text, never JSON: see
    store.export_text)."""
    files = {"history.txt": store.export_text(_store(rc).all_turns())}
    private = desk.export_workspace(rc)
    if private:
        files["workspace.txt"] = private
    return files


LANE = Lane(
    id="ask",
    title="Ask",
    card=CardSpec(kind="ask", title="Ask", summary=card_summary),
    routes=[
        Route("GET", "overview", overview),
        Route("POST", "screen", screen),
        Route("POST", "context", trace_context),
        Route("POST", "cortex", cortex.handle),
        Route("POST", "visit-clip", desk.visit_clip),
        Route("POST", "desk/{feature}", desk.workspace),
        Route("POST", "questions", ask_question),
        Route("GET", "threads", list_threads),
        Route("GET", "threads/{thread_id}", get_thread),
        Route("DELETE", "threads/{thread_id}", delete_thread),
        Route("DELETE", "turns/{turn_id}", delete_turn),
        Route("DELETE", "history", clear_history),
    ],
    migrations=store.MIGRATIONS,
    jobs={},
    export=account_export,
    on_user_delete=user_delete_hook("ask_desk", "ask_turns"),
)
