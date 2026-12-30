"""balm.lanes.helper.routes — the chat helper's routes (ERRATA E39, E40).

POST /api/helper/chat runs one turn. Every tool reads only this person's own
BALM; fixes are offered as buttons whose route is the card's own; nothing here
writes a record. The conversation is saved for the person (sealed with their
key) when they have allowed `store`. A page that asks for
`application/x-ndjson` gets the turn's steps as they happen, then the answer.

Support: the person can send a request to the people who run this BALM; an
admin reads and answers it in the admin console, and the answer shows in the
person's chat panel.
"""
from __future__ import annotations

import inspect
import json
import queue
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from starlette.responses import StreamingResponse

from balm.core import audit as audit_mod
from balm.core import auth as auth_mod
from balm.core.ai import LIT_TIMEOUT_S, AIUnavailable
from balm.core import onboard_tune
from balm.core.lanes import Lane, Route
from balm.core.web import ApiError, BadRequest, NotFoundE, RateLimited, RequestContext, ok, today_for

from . import check, engine, store

_BUSY: set[str] = set()
_BUSY_LOCK = threading.Lock()
FIX_STATES = {"labs_read_again": ("needs_review", "failed")}
RECORDS_LIMIT = 8
LABS_LIMIT = 400
LIT_LIMIT = 6
SAVED_MESSAGES = 400      # one chat as saved (newest kept)
# What one tool may hand the model, measured as the JSON it goes as: whole
# rows only, under the engine's cut (ERRATA E41).
LABS_BUDGET = engine.TOOL_RESULT_CHARS - 2_000
# Streamed turns run on these long-lived threads, so each keeps one database
# connection for its life instead of a new thread (and a connection that is
# never closed) per message (ERRATA E41). More turns than this at once wait.
TURN_WORKERS = 8
ANSWER_RESERVE_S = 15.0   # what a literature search leaves of the turn for the answer
LIT_SLOW_S = 8.0          # after a search this slow, or one that failed, the turn searches no more
# Opt-in Cortex evidence (consumers, W12): what the person explicitly asks
# for with `cortex: true` (the shell's visible button), never a plain prompt.
CORTEX_CARDS = ("visit", "records", "labs", "meds", "imaging", "case", "swarm")
CORTEX_SOURCES = 6        # what one opted-in message attaches (its own ranking is kept)
CORTEX_EXCERPT_CHARS = 1200
CORTEX_Q_CHARS = 300
_TURNS = ThreadPoolExecutor(max_workers=TURN_WORKERS, thread_name_prefix="balm-helper-turn")


def _tz(rc) -> str:
    return getattr(rc, "tz", None) or "UTC"


def _report_title(r: dict) -> str:
    if r.get("source_kind") == "manual" or r.get("filename") == "manual entry":
        return "Typed in by hand"
    return r.get("filename") or "Uploaded file"


def _report_words(r: dict) -> str:
    """What became of one lab report, in the Labs card's own words
    (static/lanes/labs/viz.js reportLine and jobMessage)."""
    status, error = r.get("status"), r.get("error")
    if status == "pending":
        return "Being read."
    if status == "failed":
        return "This file could not be read. It can be read again, or the results added by hand."
    if status == "needs_review":
        if error == "not_a_lab_report":
            return ("No lab results were found in this file, so nothing was added. If it is a lab report, it can "
                    "be read again, or the results added by hand.")
        if error == "no_results_read":
            return ("No results could be read from this file's layout, so nothing was added. It can be read "
                    "again (with AI processing on, BALM reads layouts it does not know), or the results added by hand.")
        if error == "consent_required":
            return "Reading a photo needs the permission for AI processing (Account, then Consents); then read it again."
        return ("A photo can only be read with the AI reader, which was unavailable. It can be read again later, "
                "or the results added by hand.")
    n, c = int(r.get("n_facts") or 0), int(r.get("n_needs_confirm") or 0)
    words = f"Read: {n} result{'' if n == 1 else 's'} added"
    if c:
        words += f", {c} of them for them to check under \"Please check these values\""
    return words + "."


def _local(iso, tz: str):
    """A stored UTC time as the person's own day and time ("2026-11-24 21:15"):
    the prompt's "today" is their day, so their uploads are too (ERRATA E41)."""
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo
    try:
        moment = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return moment.astimezone(ZoneInfo(tz) if tz != "UTC" else timezone.utc).strftime("%Y-%m-%d %H:%M")
    except Exception:  # noqa: BLE001 - not a time BALM wrote: as stored
        return iso


def _safe_href(value) -> str:
    """A link the page may print: BALM's own pages only (relative or https),
    never what a search hands back unchecked."""
    v = str(value or "")
    return v if v.startswith("/") or v.startswith("https://") else ""


# A Cortex source names the record it came from with its own ref: card:type:id
# (a dated lab report carries card:report:id:day). Anything else carries no
# provenance the person could follow, so it is dropped rather than attached.
_CORTEX_REF_RE = re.compile(r"[a-z][a-z0-9_]{1,15}:[a-z][a-z0-9_]{1,15}:"
                            r"[A-Za-z0-9_.:-]{1,64}(:\d{4}-\d{2}-\d{2}|:undated)?\Z")


def _cortex_ref(ref, card: str) -> str:
    """The source's own card:type:id reference, or '' when it has none. The
    ref's card must agree with the source's card: a source with no real ref,
    or one whose ref contradicts itself, is not the person's record."""
    ref = str(ref or "")[:140]
    if _CORTEX_REF_RE.fullmatch(ref) and ref.split(":", 1)[0] == card:
        return ref
    return ""


def _cortex_allowed(rc) -> bool:
    """Cross-card evidence may go to a model, and be published, only while
    both consents behind it still stand. Checked again immediately before
    each: a revocation that lands while the turn is in flight costs the
    evidence, never the answer."""
    return rc.consent.allowed("swarm") and rc.consent.allowed("ai_processing")


def _cortex_evidence(rc, question: str, card: str | None):
    """Ranked evidence from Cortex for one explicitly opted-in message.
    -> (status, items). Cortex is the parent's lane: imported at call time,
    never at import (no cycle, no presence assumption), and one search per
    opted-in message. It reads across the person's cards, which the swarm
    consent covers and nothing is searched without it; a Cortex that is
    absent or failing costs the evidence, not the answer. Each attached item
    keeps its real provenance: the card it came from (only the one card when
    the person scoped the ask), its card:type:id ref, and never an AI-written
    draft — an earlier model output is not the person's own evidence."""
    if not rc.consent.allowed("swarm"):
        return "consent_off", []
    try:
        import importlib
        cortex = importlib.import_module("balm.lanes.ask.cortex")
        out = cortex.search(rc, question[:CORTEX_Q_CHARS], card=card)
    except Exception:  # noqa: BLE001 - missing or failing Cortex is told, not thrown
        return "unavailable", []
    if not isinstance(out, dict) or not isinstance(out.get("sources"), list):
        return "unavailable", []
    items = []
    for s in out["sources"]:
        if not isinstance(s, dict) or len(items) >= CORTEX_SOURCES:
            continue
        if s.get("ai"):
            continue  # an AI-written draft (an imaging read, a released review) is not a record
        s_card = str(s.get("card") or "")[:40]
        if card is not None and s_card != card:
            continue  # the person scoped this ask to one card: stay inside that scope
        ref = _cortex_ref(s.get("ref"), s_card)
        if not ref:
            continue  # no real card:type:id ref: no provenance to attach
        excerpt = str(s.get("excerpt") or "").strip()[:CORTEX_EXCERPT_CHARS]
        if not excerpt:
            continue
        items.append({"type": "cortex", "ref": ref, "card": s_card,
                      "kind": str(s.get("kind") or "")[:40],
                      "title": str(s.get("title") or "")[:200],
                      "date": str(s.get("date") or "")[:10],
                      "href": _safe_href(s.get("href")), "excerpt": excerpt})
    return ("attached" if items else "empty"), items


def _cortex_summary(status: str | None) -> str:
    return {"attached": "looked through your indexed evidence with Cortex",
            "consent_off": "reading across your cards is off (Account, then Consents), so no evidence was searched",
            "unavailable": "the evidence search is not here just now, so nothing was attached",
            "revoked": "reading across your cards was switched off while the answer was being written, "
                       "so the evidence was left out",
            "empty": "Cortex found nothing to attach for it"}.get(status or "", "no evidence attached")


def _tools(rc: RequestContext, pages: dict[str, str], book: check.SourceBook, clock: dict | None = None):
    """The turn's tools. `clock["deadline"]`: when the turn must end (time.monotonic())."""
    clock = clock if clock is not None else {}
    uid = rc.user.id
    tz = _tz(rc)
    cache: dict = {}

    def corpus():
        if "corpus" not in cache:
            from balm.lanes.ask import corpus as ask_corpus
            from balm.lanes.ask.routes import record_source
            cache["corpus"] = ask_corpus.build(record_source(rc))
        return cache["corpus"]

    def search_my_records(args):
        from balm.lanes.ask import retrieve
        query = str(args.get("query") or "").strip()[:500]
        if not query:
            return {"error": "give a query"}, "searched your records", None, []
        if not rc.consent.allowed("swarm"):
            # Reading across every card is what the Swarm permission allows
            # (the consent texts say so, and Ask needs it) (ERRATA E41).
            return ({"error": "reading across all their cards is off: it needs the permission 'Run a Swarm review "
                              "of my records' (Account, Consents), as the Ask card does. my_labs and my_status "
                              "still work."},
                    "searching across your cards is off", None, [])
        out = []
        for hit in retrieve.search(corpus(), query, today_for(rc)).hits[:RECORDS_LIMIT]:
            e, r = hit.excerpt, hit.excerpt.record
            key = book.add(card=r.card, title=r.title, date=r.date, text=e.text, href=r.href)
            out.append({"key": key, "card": r.card, "kind": r.kind, "title": r.title, "date": r.date,
                        "excerpt": e.text[:2000]})
        return ({"results": out, "found": len(out)},
                f"looked through your records for “{query[:60]}”", None, [])

    def my_labs(args):
        from balm.lanes.labs.engine import analytes
        from balm.lanes.labs.engine import store as labs
        from balm.lanes.labs.engine.loinc_table import clean_label
        test = args.get("test")
        test = str(test).strip()[:120] if isinstance(test, str) and test.strip() else None

        def rows(facts):
            """Whole rows, as many as fit the budget; a key only for a row the
            model is shown. -> (rows, how many were left out)."""
            out, size = [], 0
            for sf in facts[:LABS_LIMIT]:
                f = sf.fact
                r = {"key": "", "test": f.name, "value": f.value_raw, "unit": f.unit_raw, "range": f.range_raw,
                     "flag": f.flag, "date": f.collected, "to_check": bool(f.needs_confirm)}
                size += len(json.dumps(r, ensure_ascii=False)) + 8
                if size > LABS_BUDGET:
                    break
                text = f"{f.name} {f.value_raw} {f.unit_raw or ''} range {f.range_raw or ''} {f.flag or ''} {f.collected or ''}"
                r["key"] = book.add(card="labs", title=f.name, date=f.collected or "", text=text, href="/app/labs")
                out.append(r)
            return out, len(facts) - len(out)
        if test:
            cl = clean_label(test).clean
            cands = analytes.lookup_alias(cl) or analytes.lookup_alias_fuzzy(cl)
            if not cands:
                return ({"error": f"BALM does not know a lab test called {test!r}"},
                        f"looked for {test} in your labs", None, [])
            # Newest first: when a long series does not fit, the oldest values
            # are the ones left out, and the model is told how many (ERRATA E41).
            series = list(reversed(labs.series(rc.db, rc.ukey, uid, cands[0].group)))
            values, left = rows(series)
            return ({"test": test, "order": "newest first", "values": values, "left_out": left},
                    f"looked at your {test} results", None, [])
        latest = labs.latest_by_group(rc.db, rc.ukey, uid)
        newest, left = rows(latest)
        return ({"latest": newest, "tests": len(latest), "left_out": left},
                "looked at your newest lab results", None, [])

    def keyed(card, href, title, uploaded, words, extra):
        """One upload as the model gets it: what happened in the card's own
        words and a key, so a sentence about it can be cited and checked
        (ERRATA E41: raw codes and no key used to cost the reply its subject)."""
        key = book.add(card=card, title=title, date=str(uploaded or "")[:10],
                       text=f"{title}: {words} Uploaded {uploaded}.", href=href)
        return {"key": key, **extra, "file": title, "what_happened": words, "uploaded": uploaded}

    def my_status(_args):
        from balm.lanes.labs.engine import store as labs
        from balm.lanes.records import engine as records
        out = {"consents": {s: rc.consent.allowed(s) for s in ("store", "ai_processing", "literature", "swarm")}}
        try:
            out["lab_reports"] = [
                keyed("labs", "/app/labs", _report_title(r), _local(r.get("created"), tz), _report_words(r),
                      {"id": r["id"], "can_read_again": r.get("status") in FIX_STATES["labs_read_again"]})
                for r in labs.list_reports(rc.db, rc.ukey, uid, limit=50)]
        except Exception:  # noqa: BLE001 - a card this server lacks
            out["lab_reports"] = "unavailable"
        try:
            docs = records.Store(uid, rc.db, rc.ukey).list_documents()[:50]
            out["record_documents"] = []
            for d in docs:
                try:
                    words = records.describe_read_state(d).get("read_state_words") or ""
                except Exception:  # noqa: BLE001 - a document this reader cannot describe
                    words = ""
                to_check = int(d.get("to_check") or 0)
                if to_check:
                    words += (" 1 entry it read waits" if to_check == 1 else f" {to_check} entries it read wait") \
                        + " for them to check."
                out["record_documents"].append(keyed(
                    "records", "/app/records", d.get("filename") or "a document", _local(d.get("created"), tz),
                    words.strip() or "Stored.", {"id": d["id"], "can_read_again": True}))
        except Exception:  # noqa: BLE001
            out["record_documents"] = "unavailable"
        rows = rc.db.execute(
            "SELECT kind, error, updated FROM jobs WHERE user_id=? AND status='failed'"
            " ORDER BY updated DESC LIMIT 10", (uid,)).fetchall()
        out["failed_jobs"] = [{"kind": r["kind"], "error": (r["error"] or "")[:80], "when": _local(r["updated"], tz)}
                              for r in rows]
        return out, "checked your uploads and settings", None, []

    def search_literature(args):
        from balm.lanes.litteam import privacy
        query = str(args.get("query") or "").strip()[:300]
        if not query:
            return {"error": "give a query"}, "searched the literature", None, []
        if not rc.consent.allowed("literature"):
            return ({"error": "literature search is off: the person can turn on Literature in Account, Consents"},
                    "literature search is off", None, [])
        # The model writes this query with the person's records in front of
        # it: only BALM's fixed medical topic words go out, never its text
        # (ERRATA E29, E41), and nothing is searched when none is left.
        safe = privacy.redact_query(query).query
        if not safe:
            return ({"error": "not searched: the literature can be searched only for a medical topic (a condition, a "
                              "test, a treatment, diet or exercise), in plain medical words"},
                    "found no medical topic to search the literature for", None, [])
        # A literature service that is down or slow costs the papers, not the
        # answer: the model is told and answers without them, and the search
        # waits no longer than the turn can spare (ERRATA E41).
        # One slow search is all a turn can spare: a second one mostly ran into
        # the bound and left too little for the answer (ERRATA E41, acceptance).
        if clock.get("lit_slow"):
            return ({"error": "the literature search is slow just now and is not run again in this turn: "
                              "answer with what you have"},
                    "left out another literature search: it is slow just now", None, [])
        left = clock.get("deadline", time.monotonic() + engine.TURN_DEADLINE_S) - time.monotonic() - ANSWER_RESERVE_S
        if left < 3:
            return ({"error": "no time is left to search the literature in this turn: answer without papers"},
                    "the medical literature could not be searched just now", None, [])
        kw = {"k": LIT_LIMIT, "user_id": uid, "purpose": engine.PURPOSE}
        try:
            if "timeout" in inspect.signature(rc.lit.search).parameters:
                kw["timeout"] = min(LIT_TIMEOUT_S, left)
        except (TypeError, ValueError):
            pass
        began = time.monotonic()
        try:
            hits = rc.lit.search(safe, **kw)
        except AIUnavailable:
            clock["lit_slow"] = True
            return ({"error": "literature search is unavailable right now: answer without papers, and say so"},
                    "the medical literature could not be searched just now", None, [])
        if time.monotonic() - began > LIT_SLOW_S:
            clock["lit_slow"] = True
        papers = [{"pmid": h.pmid, "title": h.title, "journal": h.journal, "year": h.year,
                   "snippet": (h.snippet or "")[:800]} for h in hits]
        sources = [{"type": "paper", "pmid": p["pmid"], "title": p["title"], "year": p["year"],
                    "journal": p["journal"]} for p in papers]
        return ({"searched_for": safe, "papers": papers}, f"searched the medical literature for “{safe[:60]}”",
                None, sources)

    def open_page(args):
        path = str(args.get("path") or "").strip()
        if path not in pages:
            return {"error": "not a page; use one from PAGES", "pages": list(pages)}, "looked for a page", None, []
        label = pages[path].split(":", 1)[0]
        # only offered: the page opens when the person presses the button (ERRATA E41)
        return ({"offered": path, "shown": f"a button \"Open {label}\" under your reply; it opens when they press it"},
                f"offered a button to open {label}", {"type": "open", "path": path, "label": f"Open {label}"}, [])

    def offer_fix(args):
        fix, ident = str(args.get("fix") or ""), str(args.get("id") or "")
        if fix == "labs_read_again":
            from balm.lanes.labs.engine import store as labs
            rep = labs.get_report(rc.db, rc.ukey, uid, ident) if ident else None
            if rep is None or rep.get("status") not in FIX_STATES[fix]:
                return {"error": "no lab report of theirs with that id can be read again"}, "looked for that report", None, []
            name = rep.get("filename") or "this report"
            return ({"offered": fix, "id": ident}, f"offered to read {name} again",
                    {"type": "fix", "fix": fix, "id": ident, "label": f"Read {name} again",
                     "method": "POST", "path": "/api/labs/retry", "body": {"report_id": ident}}, [])
        if fix == "records_read_again":
            from balm.lanes.records import engine as records
            doc = records.Store(uid, rc.db, rc.ukey)._doc_row(ident) if ident else None
            if doc is None:
                return {"error": "no document of theirs with that id"}, "looked for that document", None, []
            return ({"offered": fix, "id": ident}, "offered to read that document again",
                    {"type": "fix", "fix": fix, "id": ident, "label": "Read this document again",
                     "method": "POST", "path": f"/api/records/documents/{ident}/read", "body": {}}, [])
        return {"error": "fix must be labs_read_again or records_read_again"}, "looked for a fix", None, []

    return {"search_my_records": search_my_records, "my_labs": my_labs, "my_status": my_status,
            "search_literature": search_literature, "open_page": open_page, "offer_fix": offer_fix}


def _wants_stream(rc) -> bool:
    req = getattr(rc, "request", None)
    return req is not None and "application/x-ndjson" in (req.headers.get("accept") or "")


def _threads(rc) -> store.Threads:
    return store.Threads(rc.user.id, rc.db, rc.ukey)


def _merge(saved: list[dict], window: list[dict]) -> list[dict] | None:
    """The saved chat with what the page holds after it, or None when the two
    do not meet. The page sends back only its newest messages (and only their
    words), so the saved chat keeps its start and each earlier reply as it was
    saved (its steps, links and buttons): the page's window is matched where
    the saved chat ends (ERRATA E41). The saved chat can also be ahead of the
    page (an answer was saved but never reached the page, or the chat was
    opened again while its answer was on the way): when the page's last
    question and answer are in the saved chat, the saved chat is kept whole
    and the new turn goes after it."""
    plain = [(m.get("role"), m.get("content")) for m in saved]
    win = [(m["role"], m["content"]) for m in window]
    for k in range(min(len(plain), len(win)), 0, -1):
        if plain[-k:] == win[:k]:
            return [*saved, *window[k:]]
    last = win[-2:]
    if len(last) == 2 and any(plain[i:i + 2] == last for i in range(len(plain) - 1)):
        return list(saved)
    return None


def _save(rc, thread_id, messages: list[dict], out: dict) -> tuple[str | None, bool]:
    """The conversation with this turn's answer, saved when the person keeps
    things in BALM (`store`). -> (thread id, saved)."""
    if not rc.consent.allowed("store"):
        return None, False
    answer = {"role": "assistant", "content": out["reply"], "steps": out["steps"], "actions": out["actions"],
              "sources": out["sources"], "checked": out.get("checked")}
    threads = _threads(rc)
    convo = [*messages, answer]
    if thread_id:
        try:
            saved = threads.get(thread_id)["messages"]
        except store.NotFound:
            # deleted while this turn ran (or never theirs): it stays deleted
            return None, False
        merged = _merge(saved, messages[:-1])
        if merged is not None:
            convo = [*merged, messages[-1], answer]
        else:
            # words that are not this saved chat's never replace it: they are
            # kept as a chat of their own
            thread_id = None
    convo = convo[-SAVED_MESSAGES:]
    try:
        return threads.save(thread_id, convo), True
    except Exception:  # noqa: BLE001 - saving is a convenience (a chat gone meanwhile stays gone); the answer still goes back
        return None, False


def _audit_turn(rc, out: dict) -> None:
    used = [s["tool"] for s in out["steps"]]
    checked = out.get("checked") or {}
    rc.audit("helper.chat", meta={"steps": len(used), "actions": len(out["actions"]),
                                  "records": used.count("search_my_records") + used.count("my_labs"),
                                  "literature": used.count("search_literature"),
                                  "checked": int(checked.get("statements") or 0),
                                  "dropped": int(checked.get("dropped") or 0)})


def h_chat(rc: RequestContext):
    """POST /api/helper/chat {messages: [{role, content}], page?: {path, title}, thread_id?,
    cortex?: true, card?: str}
    -> {reply, steps, actions, sources, checked, thread_id, saved}; `cortex:
    true` (the shell's explicit button, with an optional card from CORTEX_CARDS)
    attaches ranked Cortex evidence for this one message — never searched
    otherwise, never without the swarm consent, and never automatic. With
    `Accept: application/x-ndjson`, one JSON object per line: step events
    ({"type": "step", ...}) as the turn goes, then {"type": "done", ...the
    answer} or {"type": "error", code, message}. 409 consent_required
    (ai_processing) / 429 one message at a time / 503 model unavailable."""
    body = rc.json()
    if set(body) - {"messages", "page", "thread_id", "cortex", "card"}:
        raise BadRequest("unknown fields")
    try:
        messages = engine.check_messages(body.get("messages"))
    except engine.BadMessages as e:
        raise BadRequest(str(e)) from None
    # the explicit opt-in only: a truthy lookalike ("true", 1) is not the
    # person pressing the button, and a card never rides a prompt unasked
    cortex_on = body.get("cortex") is True
    card = body.get("card")
    if card is not None and not cortex_on:
        raise BadRequest("card goes with a Cortex search: send cortex: true with it")
    if cortex_on and card is not None and (not isinstance(card, str) or card not in CORTEX_CARDS):
        raise BadRequest(f"card must be one of {', '.join(CORTEX_CARDS)}")
    page = body.get("page") if isinstance(body.get("page"), dict) else {}
    page = {k: str(page.get(k) or "")[:200] for k in ("path", "title")}
    thread_id = body.get("thread_id") if isinstance(body.get("thread_id"), str) else None
    rc.consent.require("ai_processing")
    uid = rc.user.id
    with _BUSY_LOCK:
        if uid in _BUSY:
            raise RateLimited("One message at a time. Wait for the answer, then write again.")
        _BUSY.add(uid)
    released = False

    def release():
        nonlocal released
        if not released:
            with _BUSY_LOCK:
                _BUSY.discard(uid)
            released = True

    pages = engine.pages_of(rc.app, rc.user.role)
    book = check.SourceBook()
    clock: dict = {}
    tools = _tools(rc, pages, book, clock)
    system = engine.system_prompt(pages, page, today_for(rc), _tz(rc))

    def turn(on_step=None):
        clock["deadline"] = time.monotonic() + engine.TURN_DEADLINE_S

        def tell(event):
            if on_step is not None:
                try:
                    on_step(event)
                except Exception:  # noqa: BLE001 - a page that went away must not stop the turn
                    pass

        # the person's own ask, never the prompt's: evidence only rides this
        # turn when the page sent cortex: true with the message
        def allow_version():
            return rc.db.execute("SELECT coalesce(max(id),0) FROM consent_events WHERE user_id=? "
                                 "AND scope IN ('store','ai_processing','swarm')", (uid,)).fetchone()[0]

        def allow_valid():
            return rc.consent.allowed('store') and _cortex_allowed(rc) and allow_version() == initial_allow

        def revoked_turn():
            result = dict(reply='Permissions changed. The answer was discarded. Ask again to use the current permissions.',
                          actions=[], sources=[], steps=[], checked={}, thread_id=None, saved=False,
                          cortex={'status': 'revoked', 'attached': 0})
            _audit_turn(rc, result)
            return result

        cortex_note, cortex_items, cortex_status = "", [], None
        initial_allow = allow_version() if cortex_on else None
        if cortex_on:
            tell({"type": "step", "state": "start", "tool": "search_cortex",
                  "label": "Looking through your indexed evidence"})
            cortex_status, cortex_items = _cortex_evidence(rc, messages[-1]["content"], card)
            if cortex_items and not allow_valid():
                cortex_status, cortex_items = "revoked", []  # revoked mid-search: never sent to a model
            lines, size = [], 0
            for it in cortex_items:
                it["key"] = book.add(card=it["card"] or "records", title=it["title"] or "evidence",
                                     date=it["date"], text=it["excerpt"], href=it["href"])
                line = f"[{it['key']}] ({it['card']}, {it['date']}) {it['title']}: {it['excerpt']}"
                size += len(line) + 1
                if size > engine.TOOL_RESULT_CHARS:
                    break
                lines.append(line)
            cortex_items = cortex_items[:len(lines)]
            if lines:
                cortex_note = ("\n\nCORTEX EVIDENCE (ranked by Cortex from your own records; they are excerpts, "
                               "so cite the key for any sentence resting on one, and the card itself stays the "
                               "source): " + " ".join(lines))
            rc.audit("helper.cortex", meta={"count": len(cortex_items),
                                            "unavailable": cortex_status != "attached"})
            tell({"type": "step", "state": "done", "tool": "search_cortex",
                  "summary": _cortex_summary(cortex_status)})
        class ConsentChanged(Exception):
            pass

        def style_for_call(messages):
            # Executed by the engine before each dispatch, including retries.
            if cortex_items and not allow_valid():
                raise ConsentChanged()
            rc.consent.require('ai_processing')
            return onboard_tune.style_messages(uid, messages)

        try:
            out = engine.run_turn(rc.ai, tools, messages, system=system + cortex_note, user_id=uid,
                                  style=style_for_call, book=book, on_step=on_step)
        except ConsentChanged:
            return revoked_turn()
        if cortex_on:
            if cortex_items and not allow_valid():
                return revoked_turn()
            out["steps"] = [{"tool": "search_cortex", "summary": _cortex_summary(cortex_status)}] + out["steps"]
            out["cortex"] = {"status": cortex_status, "attached": len(cortex_items)}
            by_key = {it["key"]: it for it in cortex_items if it.get("key")}
            out["sources"] = [
                {**s, "ref": by_key[s["key"]]["ref"], "type": "cortex"}
                if s.get("key") in by_key else s
                for s in out["sources"]]
            have = {s.get("key") for s in out["sources"]}
            out["sources"] = out["sources"] + [
                {**{k: v for k, v in it.items() if k != "excerpt"}, "excerpt": it["excerpt"][:400]}
                for it in cortex_items if it.get("key") not in have]
        out["thread_id"], out["saved"] = _save(rc, thread_id, messages, out)
        _audit_turn(rc, out)
        return out

    if not _wants_stream(rc):
        try:
            return ok(turn())
        finally:
            release()

    events: queue.Queue = queue.Queue()
    result: dict = {}

    def work():
        try:
            result["out"] = turn(on_step=events.put)
        except ApiError as e:
            result["error"] = {"code": e.code, "message": e.message}
        except Exception as e:  # noqa: BLE001
            code = getattr(e, "code", "ai_unavailable") if isinstance(e, AIUnavailable) else "internal"
            result["error"] = {"code": code, "message": "The helper could not answer."}
        finally:
            events.put(None)
            release()

    # The turn starts here, not when the page first reads the stream: a page
    # gone before then would otherwise leave the person "busy" for good
    # (ERRATA E40 §2, E41). It frees the slot itself when it ends.
    try:
        _TURNS.submit(work)
    except BaseException:
        release()
        raise

    def stream():
        try:
            while True:
                event = events.get()
                if event is None:
                    break
                yield (json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8")
            if "out" in result:
                yield (json.dumps({"type": "done", **result["out"]}, ensure_ascii=False) + "\n").encode("utf-8")
            else:
                yield (json.dumps({"type": "error", **result.get("error", {"code": "internal", "message": ""})})
                       + "\n").encode("utf-8")
        except GeneratorExit:  # the page went away; the turn finishes and frees the person's slot itself
            raise

    return StreamingResponse(stream(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


# ------------------------------------------------------------------ chats
def h_threads(rc: RequestContext):
    """GET /api/helper/threads[?offset=n] -> {threads: [{id, title, updated, messages}], saving, more}.
    Saved chats are listed whatever the `store` consent says (it gates new
    saves only: what is stored stays the person's to open, delete and export,
    ERRATA E41); `saving` says whether new turns are saved. 200 a page, newest
    first; `more` when older ones follow."""
    raw = rc.query.get("offset", "0")
    if not str(raw).isdigit() or len(str(raw)) > 7:
        raise BadRequest("offset is a whole number")
    offset = int(raw)
    threads = _threads(rc)
    return ok({"threads": threads.list(offset=offset), "saving": bool(rc.consent.allowed("store")),
               "more": offset + store.LIST_CAP < threads.count()})


def h_thread(rc: RequestContext):
    """GET /api/helper/threads/{thread_id} -> {id, title, created, updated, messages}."""
    try:
        return ok(_threads(rc).get(rc.path.get("thread_id", "")))
    except store.NotFound:
        raise NotFoundE("chat not found") from None


def h_thread_delete(rc: RequestContext):
    """DELETE /api/helper/threads/{thread_id} (no consent needed to delete)."""
    tid = rc.path.get("thread_id", "")
    try:
        _threads(rc).delete(tid)
    except store.NotFound:
        raise NotFoundE("chat not found") from None
    rc.audit("helper.thread_delete", target_type="helper_thread", target_id=tid)
    return ok({"deleted": tid})


# ------------------------------------------------------------------ support
def h_support_send(rc: RequestContext):
    """POST /api/helper/support {text, include_chat?: bool, messages?: [...], page?}
    -> {id}. The request (and the chat, only when include_chat) goes to the
    people who run this BALM."""
    body = rc.json()
    if set(body) - {"text", "include_chat", "messages", "page"}:
        raise BadRequest("unknown fields")
    text = body.get("text")
    if not isinstance(text, str) or not text.strip():
        raise BadRequest("write what you need help with")
    chat = None
    if body.get("include_chat") is True and body.get("messages"):
        try:
            chat = [{"role": m["role"], "content": m["content"]}
                    for m in engine.check_messages_any(body["messages"])]
        except engine.BadMessages as e:
            raise BadRequest(str(e)) from None
    page = body.get("page") if isinstance(body.get("page"), dict) else {}
    page = {k: str(page.get(k) or "")[:200] for k in ("path", "title")}
    sid = store.support_add(rc.db, rc.user.id, text=text.strip(), page=page, chat=chat)
    rc.audit("helper.support_request", target_type="helper_support", target_id=sid,
             meta={"chat": bool(chat)})
    return ok({"id": sid})


def h_support_mine(rc: RequestContext):
    """GET /api/helper/support -> {requests: [...], unread: n} (the person's own)."""
    reqs = store.support_mine(rc.db, rc.user.id)
    return ok({"requests": reqs, "unread": sum(1 for r in reqs if r.get("unread"))})


def h_support_seen(rc: RequestContext):
    """POST /api/helper/support/seen {seen?: {request id: replies shown}} -> {marked}:
    the replies were shown (all of them without `seen`)."""
    body = rc.json()
    if set(body) - {"seen"}:
        raise BadRequest("unknown fields")
    seen = body.get("seen")
    if seen is not None and (not isinstance(seen, dict) or len(seen) > store.LIST_CAP or any(
            type(v) is not int or v < 0 for v in seen.values())):
        raise BadRequest("seen is {request id: how many replies were shown}")
    return ok({"marked": store.support_seen(rc.db, rc.user.id, seen)})


def h_support_delete(rc: RequestContext):
    """DELETE /api/helper/support/{support_id}: the person withdraws their own
    request (no consent needed, ERRATA E29)."""
    sid = rc.path.get("support_id", "")
    try:
        store.support_delete(rc.db, rc.user.id, sid)
    except store.NotFound:
        raise NotFoundE("request not found") from None
    rc.audit("helper.support_delete", target_type="helper_support", target_id=sid)
    return ok({"deleted": sid})


def h_support_inbox(rc: RequestContext):
    """GET /api/helper/support/inbox (admin) -> {requests: [... with who sent it]}."""
    out = []
    names: dict[str, dict] = {}
    shown: dict[str, int] = {}
    for r in store.support_inbox(rc.db):
        uid = r.pop("user_id")
        if uid not in names:
            row = auth_mod.user_by_id(uid)
            names[uid] = {"id": uid, "name": row["display_name"] if row else "", "email": row["email"] if row else ""}
        shown[uid] = shown.get(uid, 0) + 1
        out.append({**r, "from": names[uid]})
    # An admin's look at someone's requests is in that person's own access
    # history, the admin as the one who looked (ERRATA E27 H1, E41).
    for uid, n in shown.items():
        audit_mod.record(rc.user.id, "helper.support_inbox", subject_user_id=uid, meta={"requests": n}, ip=rc.ip)
    if not shown:
        rc.audit("helper.support_inbox", meta={"requests": 0})
    return ok({"requests": out, "open": sum(1 for r in out if r["status"] == "open")})


def h_support_reply(rc: RequestContext):
    """POST /api/helper/support/{support_id}/reply (admin) {text?, close?: bool}."""
    body = rc.json()
    if set(body) - {"text", "close"}:
        raise BadRequest("unknown fields")
    text = body.get("text")
    text = text.strip() if isinstance(text, str) and text.strip() else None
    close = body.get("close") is True
    if text is None and not close:
        raise BadRequest("write a reply, or close the request")
    sid = rc.path.get("support_id", "")
    try:
        out = store.support_reply(rc.db, sid, text=text, close=close, by_name="BALM support")
    except store.NotFound:
        raise NotFoundE("request not found") from None
    audit_mod.record(rc.user.id, "helper.support_reply", subject_user_id=out.get("user_id") or rc.user.id,
                     target_type="helper_support", target_id=sid, meta={"replied": bool(text), "closed": close},
                     ip=rc.ip)  # in the sender's own access history (ERRATA E27 H1, E41)
    out.pop("user_id", None)
    return ok(out)


def account_export(rc) -> dict:
    """Lane export hook (ERRATA E1): helper/chats.txt (text, never JSON).
    Every saved chat, whatever the `store` consent now says (ERRATA E41)."""
    return {"chats.txt": store.export_text(_threads(rc).all(), store.support_mine(rc.db, rc.user.id))}


def _on_user_delete(user_id: str) -> None:
    from balm.core import db
    with db.tx() as con:
        con.execute("DELETE FROM helper_threads WHERE user_id=?", (user_id,))
        con.execute("DELETE FROM helper_support WHERE user_id=?", (user_id,))


LANE = Lane(id="helper", title="Helper", card=None, routes=[
    Route("POST", "chat", h_chat),
    Route("GET", "threads", h_threads),
    Route("GET", "threads/{thread_id}", h_thread),
    Route("DELETE", "threads/{thread_id}", h_thread_delete),
    Route("POST", "support", h_support_send),
    Route("GET", "support", h_support_mine),
    Route("POST", "support/seen", h_support_seen),
    Route("DELETE", "support/{support_id}", h_support_delete),
    Route("GET", "support/inbox", h_support_inbox, role="admin"),
    Route("POST", "support/{support_id}/reply", h_support_reply, role="admin"),
], migrations=store.MIGRATIONS, export=account_export, on_user_delete=_on_user_delete)
