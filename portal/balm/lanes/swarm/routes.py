"""Swarm lane routes (CONTRACT §8 swarm).

  POST /api/swarm/runs                  create run (consent swarm+ai_processing)
  GET  /api/swarm/runs                  list this user's runs
  GET  /api/swarm/runs/{id}             detail (live roster/progress while running)
  POST /api/swarm/runs/{id}/release     held -> released (human gate, audited)
  POST /api/swarm/runs/{id}/discard     held/released -> discarded
  GET  /api/swarm/runs/{id}/export      doctor-visit sheet txt|html (released only)
  GET  /api/swarm/summary               card summary (runs, held, last)
  GET  /api/swarm/records               the timeline entries a review can read (the record picker)
  GET  /api/swarm/audit                 swarm actions for this user (counts only)
"""
from __future__ import annotations

import json
import re

from balm.core import audit as audit_mod
from balm.core import consent as consent_mod
from balm.core import db as db_mod
from balm.core.crypto import require_active_user
from balm.core import jobs as jobs_mod
from balm.core import timeline as timeline_mod
from balm.core.lanes import CardSpec, Lane, Route
from balm.lanes.lifecycle import user_delete_hook
from balm.core.web import BadRequest, NotFoundE, ApiError, ok, raw
from balm.core.jobs import JobNotFound

from .engine import store
from .engine import sheet as sheet_mod
from .engine.sources import ACTIONABLE_REASONS, TimelineSource, one_count
from .engine.run import readable_events, run_job

QUESTION_MIN = 8
QUESTION_MAX = 1000
MAX_RECORDS = 20
# the picker's opt-in Cortex suggestions (consumers, W12): what may be named as
# a suggested card, how long the asked question may be, and how many rows show
SUGGEST_Q_MIN = 3
SUGGEST_Q_MAX = 300
SUGGEST_MAX = 8
CORTEX_CARDS = ("visit", "records", "labs", "meds", "imaging", "case", "swarm")

PICKER_CARDS = ("imaging", "labs", "genomics", "swarm", "notes")
# the picker's not-offered groups: what the person can act on first, then what needs nothing
GROUP_ORDER = ("not_read", "being_read", "not_reviewed", "no_report", "no_text", "could_not_read", "empty",
               "lane_error", "no_export", "no_match", "ai_output", "not_a_record")
GROUP_SHOWN = 60  # entries listed for one group (its count is always the whole number)


def _short(question: str) -> str:
    q = question.strip()
    return q[:60] + ("…" if len(q) > 60 else "")


# --------------------------------------------------------------- handlers
def create_run(rc):
    rc.consent.require("swarm")
    rc.consent.require("ai_processing")
    body = rc.json()
    question = str(body.get("question", "")).strip()
    if not (QUESTION_MIN <= len(question) <= QUESTION_MAX):
        raise BadRequest(f"question must be {QUESTION_MIN}-{QUESTION_MAX} chars")
    records = body.get("records", [])
    if not isinstance(records, list) or not records:
        raise BadRequest("records: non-empty list of timeline event ids")
    if len(records) > MAX_RECORDS:
        raise BadRequest(f"records: at most {MAX_RECORDS}")
    ids = [str(r) for r in records if str(r).strip()]
    if len(ids) != len(records) or len(set(ids)) != len(ids):
        raise BadRequest("records: non-empty unique string ids")

    src = TimelineSource()
    found = src.fetch(rc.user.id, ids)
    if len(found) != len(ids):
        have = {r.id for r in found}
        missing = [i for i in ids if i not in have]
        raise BadRequest(f"unknown record ids (not in your timeline): "
                         f"{','.join(missing[:5])}")

    run_id = store.new_run(rc.user.id, question=question,
                           records=[r.as_dict() for r in found], job_id=None)
    job_id = jobs_mod.submit("swarm.run", rc.user.id, {
        "run_id": run_id, "question": question, "record_ids": ids,
        "engines": engines_serving(rc.settings),
        "tz": rc.tz,  # the review dates its records by the person's own day (engine/sources.person_day)
    })
    con = rc.db
    with db_mod.tx(con):  # record job id on the run row
        require_active_user(rc.user.id, con)
        con.execute("UPDATE swarm_runs SET job_id=? WHERE id=? AND user_id=?",
                    (job_id, run_id, rc.user.id))
    rc.audit("swarm.create", target_type="swarm_run", target_id=run_id,
             meta={"records": len(ids), "q_len": len(question)})
    rc.timeline.emit(rc.user.id, card="swarm", kind="run",
                     occurred_at=_now(),
                     title=f"Swarm review: {_short(question)}",
                     ref_type="swarm_run", ref_id=run_id)
    return ok({"run_id": run_id, "job_id": job_id, "status": "running"}, status=201)


def create_variant(rc):
    """An explicit new review. The original retains its identity and release state."""
    from .engine.alternate import create_variant as fork
    return fork(rc)


def engines_serving(settings) -> dict:
    """Which engines a seat may depend on, as of run creation (ERRATA E13).
    Config, not data: read through the lane's own availability module; a lane
    that is missing or raises counts as not serving."""
    out = {"genomics": False}
    try:
        from balm.lanes.genomics import availability as genomics_availability  # noqa: PLC0415
        out["genomics"] = bool(genomics_availability.capability(settings).get("available"))
    except Exception:  # noqa: BLE001 — absence is "not serving", never a failed run
        pass
    return out


def _now() -> str:
    from balm.core.db import now_iso
    return now_iso()


def _get_run(rc, run_id: str) -> dict:
    """Fetch a run owned by the caller; unknown/other-user -> 404 (never 403)."""
    try:
        return store.get(rc.user.id, run_id)
    except store.RunNotFound:
        raise NotFoundE("run not found")


def list_runs(rc):
    limit = _int_query(rc, "limit", 50)
    return ok({"runs": store.list_runs(rc.user.id, limit)})


def run_detail(rc):
    run_id = rc.path["id"]
    run = _get_run(rc, run_id)
    out = dict(run)
    job = None
    if run.get("job_id"):
        try:
            j = jobs_mod.get(run["job_id"], rc.user.id)
            job = {"id": j.id, "status": j.status, "progress": j.progress,
                   "error": j.error}
        except JobNotFound:
            job = None
        if run["status"] == "running" and (job is None or job["status"] in {"done", "failed"}):
            with db_mod.tx():
                run = _get_run(rc, run_id)
                if run["status"] == "running":
                    store.set_status(rc.user.id, run_id, "failed", error="worker_failed")
                    run = _get_run(rc, run_id)
            out = dict(run)
    out["job"] = job
    return ok(out)


def release_run(rc):
    with db_mod.tx():
        run = _get_run(rc, rc.path["id"])
        if run["status"] != "held":
            raise ApiError("run_state", 409, f"run is {run['status']}, not held")
        for scope in ("store", "swarm", "ai_processing"):
            rc.consent.require(scope)
        store.set_status(rc.user.id, run["id"], "released", released=True)
    rc.audit("swarm.release", target_type="swarm_run", target_id=run["id"],
             meta={"claims": int(run.get("n_claims", 0)),
                   "records": int(run.get("n_records", 0))})
    rc.timeline.emit(rc.user.id, card="swarm", kind="release",
                     occurred_at=_now(),
                     title=f"Swarm review released: {_short(run['question'])}",
                     ref_type="swarm_run", ref_id=run["id"])
    return ok({"run_id": run["id"], "status": "released"})


def discard_run(rc):
    with db_mod.tx():
        run = _get_run(rc, rc.path["id"])
        if run["status"] not in ("held", "released", "failed"):  # a failed review can be put away too
            raise ApiError("run_state", 409, f"cannot discard a {run['status']} run")
        store.set_status(rc.user.id, run["id"], "discarded")
    rc.audit("swarm.discard", target_type="swarm_run", target_id=run["id"],
             meta={"held": run["status"] == "held"})
    return ok({"run_id": run["id"], "status": "discarded"})


def export_run(rc):
    run = _get_run(rc, rc.path["id"])
    if run["status"] == "held":
        raise ApiError("run_held", 409,
                       "run is held; release it before exporting")
    if run["status"] != "released":
        raise ApiError("run_state", 409, f"run is {run['status']}")
    fmt = str(rc.query.get("format", "txt")).lower()
    if fmt not in ("txt", "html"):
        raise BadRequest("format must be txt or html")
    rc.audit("swarm.export", target_type="swarm_run", target_id=run["id"],
             meta={"format": fmt, "claims": int(run.get("n_claims", 0))})
    name = f"balm-swarm-{run['id']}.{fmt}"
    if fmt == "html":
        return raw(sheet_mod.build_sheet_html(run, rc.tz).encode("utf-8"),
                   "text/html; charset=utf-8", download_name=name)
    return raw(sheet_mod.build_sheet_text(run, rc.tz).encode("utf-8"),
               "text/plain; charset=utf-8", download_name=name)


def card_summary(rc):
    s = store.summary(rc.user.id)
    return ok(s)


def summary_for_card(rc) -> dict:
    from balm.core.db import now_iso

    s = store.summary(rc.user.id)
    rows = [
        {"label": "Runs", "value": str(s["runs"])},
        {"label": "Held", "value": str(s["held"])},
        {"label": "Released", "value": str(s["released"])},
    ]
    if s["last"]:
        rows.append({"label": "Last run",
                     "value": s["last"]["created"][:16].replace("T", " "),
                     "hint": s["last"]["status"]})
    badge = None
    if s["held"]:
        badge = {"text": f"{s['held']} held", "tone": "hold"}
    elif s["last"] and s["last"]["status"] == "failed":
        # the newest review failed: an old failure no longer keeps the tile red for good (bug hunt 2026-11-24)
        badge = {"text": "failed", "tone": "fail"}
    elif s["released"]:
        badge = {"text": "released", "tone": "pass"}
    return {
        "rows": rows[:6],
        "badge": badge,
        "source": "balm/lanes/swarm",
        "as_of": now_iso(),
        "stale": False,
    }


def picker_records(rc):
    """The entries a review can read: `events`. An entry of the timeline that is
    not a record (the account's creation, an earlier Swarm run) or whose content
    cannot be read is not offered; `not_offered` says how many there were and
    `none_readable` that nothing at all can be reviewed yet. `groups` lists
    every entry that is not offered, grouped by why (a reason code the page
    turns into words and into what to do), so that none disappears without a
    word; `unread` is the flat list of those the person can do something about.
    An offered entry may carry `note`: it exists, and nothing in it was read."""
    limit = _int_query(rc, "limit", 200)
    cards_param = rc.query.get("cards", "")
    cards = [c.strip() for c in cards_param.split(",") if c.strip()] or None
    events = timeline_mod.list(rc.user.id, cards=cards, limit=limit)
    # a title another card built with "1 frames" reads "1 frame", as it will in the review
    events = [dict(e, title=one_count(e["title"])) if isinstance(e.get("title"), str) else e for e in events]
    offered, missing = readable_events(rc.user.id, events)
    # entries the person can do something about (a document not read yet, a study with no report):
    # listed with the reason code, which the page turns into why and what to do
    unread = [dict(e, reason=missing[str(e["id"])]) for e in events
              if missing.get(str(e["id"])) in ACTIONABLE_REASONS]
    # The stage account: 44 entries were not offered and none of them carried one of those reasons (22
    # pointed at an item no longer stored, 15 were account and case activity, 7 earlier AI reviews), so
    # the list above was empty and the 44 vanished without a word. Every entry that is not offered is
    # listed here, under its reason.
    by_reason: dict[str, list] = {}
    for e in events:
        why = missing.get(str(e["id"]))
        if why:
            by_reason.setdefault(why, []).append({"id": e["id"], "title": e.get("title"), "card": e.get("card"),
                                                  "kind": e.get("kind"), "occurred_at": e.get("occurred_at")})
    order = {reason: n for n, reason in enumerate(GROUP_ORDER)}
    groups = [{"reason": why, "count": len(rows), "entries": rows[:GROUP_SHOWN]}
              for why, rows in sorted(by_reason.items(), key=lambda kv: (order.get(kv[0], len(order)), kv[0]))]
    return ok({"events": offered, "not_offered": len(missing), "none_readable": not offered, "unread": unread,
               "groups": groups})


_REF_ID = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
_REF_DAY = re.compile(r"\d{4}-\d{2}-\d{2}|undated")


def _ref_ident(ref, card: str) -> str:
    """The record id a Cortex ref names. A Cortex ref is card:type:id — a
    dated lab report carries card:report:id:day, which still names that one
    report. The ref must be well-formed and name the source's own card; a ref
    that names nothing returns '' and the source is dropped. Titles and days
    are display, never a matching key: two records can share both.

    Note this is never a timeline entry id: a Cortex ref names the record a
    timeline entry points at (its ref_id), which is a different thing."""
    segs = str(ref or "").split(":")
    if len(segs) == 4 and card == "labs" and segs[1] == "report" and _REF_DAY.fullmatch(segs[3]):
        segs = segs[:3]  # the day is display on the report's own ref, not another id
    if len(segs) != 3 or segs[0] != card or not all(_REF_ID.fullmatch(s) for s in segs):
        return ""
    return segs[2]


def _cortex_search(rc, q: str, card: str | None):
    """Cortex's own ranking for one question -> (mode, sources) or None. The
    parent's lane, imported at call time (no cycle, no presence assumption):
    absent or failing, the picker simply says suggestions are unavailable."""
    try:
        import importlib
        cortex = importlib.import_module("balm.lanes.ask.cortex")
        out = cortex.search(rc, q, card=card)
    except Exception:  # noqa: BLE001 - absence is "no suggestions", never a failed call
        return None
    if not isinstance(out, dict) or not isinstance(out.get("sources"), list):
        return None
    return out.get("mode"), out["sources"]


def _suggest_href(value) -> str:
    v = str(value or "")
    return v if v.startswith("/") or v.startswith("https://") else ""


def suggest_records(rc):
    """POST /api/swarm/records/suggest {q, card?} -> {suggestions, mode,
    unavailable, skipped}: Cortex's own ranking matched against what this
    person's picker would offer, so the person can let Cortex point at records
    for the question they typed — and choose them. Human choice, never
    automatic: this writes nothing, starts no run, and an entry the picker
    would not offer (or a source of an earlier AI draft) is never suggested;
    an unmatched source is dropped, not invented. The question goes in the
    body, never in a URL (no PHI in URLs)."""
    rc.consent.require("swarm")
    body = rc.json()
    if set(body) - {"q", "card"}:
        raise BadRequest("unknown fields")
    q = body.get("q")
    if not isinstance(q, str) or not (SUGGEST_Q_MIN <= len(q.strip()) <= SUGGEST_Q_MAX):
        raise BadRequest(f"q must be {SUGGEST_Q_MIN}-{SUGGEST_Q_MAX} chars")
    q = q.strip()
    card = body.get("card")
    if card is not None and (not isinstance(card, str) or card not in CORTEX_CARDS):
        raise BadRequest(f"card must be one of {', '.join(CORTEX_CARDS)}")
    found = _cortex_search(rc, q, card)
    if found is None:
        rc.audit("swarm.suggest", meta={"count": 0, "unavailable": True})
        return ok({"suggestions": [], "mode": None, "unavailable": True, "skipped": 0})
    mode, sources = found
    # the same reading the picker itself uses: only an entry it would offer can be suggested
    events = timeline_mod.list(rc.user.id, limit=200)
    offered, _missing = readable_events(rc.user.id, events)
    by_id = {str(e["id"]): e for e in offered}
    # a Cortex ref names the record an entry points at (its ref_id), never
    # the entry's own id; the match is the ref's card plus that record id.
    # Titles and days are display only: an unmatched ref is dropped, never
    # substituted by a similar-looking title or date.
    by_ref: dict[tuple, str] = {}
    for e in offered:
        ident = str(e.get("ref_id") or "")
        if ident:
            by_ref.setdefault((str(e.get("card") or ""), ident), str(e["id"]))
    suggestions: list[dict] = []
    skipped = 0
    for s in sources:
        if not isinstance(s, dict) or s.get("ai"):
            skipped += 1  # an earlier AI draft is not a record a review may read
            continue
        s_card = str(s.get("card") or "")
        if card is not None and s_card != card:
            skipped += 1  # the person scoped the ask to one card: stay inside that scope
            continue
        ident = _ref_ident(s.get("ref"), s_card)
        hit_id = by_ref.get((s_card, ident)) if ident else None
        if hit_id is None or any(x["id"] == hit_id for x in suggestions):
            skipped += hit_id is None  # a repeat of one already suggested is not a miss, and not a second row
            continue
        ev = by_id.get(hit_id) or next(e for e in offered if str(e["id"]) == hit_id)
        suggestions.append({"id": hit_id, "ref": s["ref"], "title": ev.get("title"), "card": ev.get("card"),
                            "kind": ev.get("kind"), "occurred_at": ev.get("occurred_at"),
                            "why": str(s.get("excerpt") or "")[:400], "href": _suggest_href(s.get("href")),
                            "rank": len(suggestions)})
        if len(suggestions) >= SUGGEST_MAX:
            break
    rc.audit("swarm.suggest", meta={"count": len(suggestions), "unavailable": False})
    return ok({"suggestions": suggestions, "mode": mode, "unavailable": False, "skipped": skipped})


def audit_counts(rc):
    """Swarm actions for this user — COUNTS ONLY (no meta bodies)."""
    rows = audit_mod.for_subject(rc.user.id, limit=1000)
    counts: dict[str, int] = {}
    total = 0
    for row in rows:
        action = row["action"]
        if action.startswith("swarm."):
            counts[action] = counts.get(action, 0) + 1
            total += 1
    return ok({"counts": counts, "total": total})


def export_hook(rc) -> dict:
    """ERRATA E1 lane export: the user's released swarm runs (swarm.json) and,
    as text, every other review BALM still holds for them: discarded, failed,
    waiting for their decision or still running, each marked as what it is.

    Text, not JSON, on purpose: other cards read a lane's exported JSON as the
    person's records, and a review that was discarded or never released must
    not come back to a model as if it were one (Ask and Medications do the
    same with what the AI wrote). Its value is a function: only the account
    export asks for it; the cards that read swarm.json never open those runs."""
    user_id = rc.user.id
    files: dict = {"swarm.json": store.export_json(user_id)}
    ids = [row["id"] for row in db_mod.get_db().execute(
        "SELECT id FROM swarm_runs WHERE user_id=? AND status<>'released' ORDER BY created, id",
        (user_id,))]

    def not_released() -> bytes:
        marks = {"discarded": "DISCARDED", "failed": "FAILED (it did not finish)",
                 "held": "WAITING FOR YOUR DECISION (finished, neither released nor discarded)",
                 "running": "STILL RUNNING when this export was made"}
        lines = ["BALM Swarm: reviews that were not released (decrypted for export)",
                 "Each review below was discarded, failed, is waiting for your decision or was still",
                 "running when this export was made. None of them is part of your medical record.",
                 "Released reviews are in swarm.json.", ""]
        for run_id in ids:
            run = store.get(user_id, run_id)
            stored = {k: v for k, v in run.items()
                      if k not in ("id", "status", "question", "created", "updated", "released_at", "job_id")}
            lines += ["=" * 72,
                      f"Review {run['id']}: {marks.get(run['status'], str(run['status']).upper())}",
                      f"Asked: {run['created']}    Last change: {run['updated']}"
                      + (f"    Released before it was discarded: {run['released_at']}" if run["released_at"] else ""),
                      f"Question: {run.get('question', '')}", "",
                      "What BALM stored for this review:",
                      json.dumps(stored, indent=2, sort_keys=True, default=str), ""]
        return "\n".join(lines).encode("utf-8")

    if ids:
        files["reviews-not-released.txt"] = not_released
    return files


def _int_query(rc, key: str, default: int) -> int:
    try:
        v = int(rc.query.get(key, default))
    except (TypeError, ValueError):
        raise BadRequest(f"{key} must be an integer")
    return max(1, min(v, 500))


# ------------------------------------------------------------------ lane
ROUTES = [
    Route("POST", "/runs", create_run),
    Route("GET", "/runs", list_runs),
    Route("GET", "/runs/{id}", run_detail),
    Route("POST", "/runs/{id}/release", release_run),
    Route("POST", "/runs/{id}/variant", create_variant),
    Route("POST", "/runs/{id}/discard", discard_run),
    Route("GET", "/runs/{id}/export", export_run),
    Route("GET", "/summary", card_summary),
    Route("GET", "/records", picker_records),
    Route("POST", "/records/suggest", suggest_records),
    Route("GET", "/audit", audit_counts),
]

LANE = Lane(
    id="swarm",
    title="Swarm",
    card=CardSpec(kind="swarm", title="Swarm review", summary=summary_for_card),
    routes=ROUTES,
    migrations=store.MIGRATIONS,
    jobs={"swarm.run": run_job},
    on_startup=None,
    export=export_hook,
    on_user_delete=user_delete_hook("swarm_runs"),
)

__all__ = ["LANE", "store", "sheet_mod"]
