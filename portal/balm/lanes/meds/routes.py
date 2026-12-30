"""balm.lanes.meds.routes — Medications card API (CONTRACT §8, E11).

Encrypted meds list + day-bucket check-ins. Adding and changing require the
`store` consent scope; removing a medicine or a taken mark never does
(deleting your own data works with every consent withdrawn). Ownership:
every store query is scoped to rc.user.id — another member's row is a 404
(engine.NotFound), never a 403. Audit rows carry counts, yes/no and fixed
codes only: never a medicine's name, code, route or a day.

Timeline emits on start/stop (mission spec) — never per check-in, so the
timeline cannot become an adherence diary. A medicine added without a start
day is entered as "Added" on the day it was added, never as "Started": a
start day is only ever one the person gave.

Interaction check (interactions.py): a background job that identifies the
medicines by lookup, reads official labels, searches the web and the local
literature service, and has the reasoning model write up only what the
retrieved sources say. Web lookups send medicine names only and need the
person's `meds_web_lookup` consent; without it the check runs on the local
literature service alone and says so.
"""
from __future__ import annotations

from datetime import datetime, timezone

from balm.core import consent as consent_mod
from balm.core import db as db_mod
from balm.core import weblookup
from balm.core.lanes import CardSpec, Lane, Route
from balm.core.web import ApiError, BadRequest, NotFoundE, raw, today_for

from . import engine, interactions
from balm.lanes.lifecycle import user_delete_hook
from balm.lanes.timeline_follow import entries, follow

VIEWS = ("active", "history", "all")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _store(rc) -> engine.Store:
    return engine.Store(rc.user.id, rc.db, rc.ukey)


def _bad(e: engine.BadParam) -> BadRequest:
    return BadRequest(str(e))


def _miss(e: engine.NotFound) -> NotFoundE:
    return NotFoundE(str(e))


def _title(med: dict, verb: str) -> str:
    tail = f" {med['dose']}" if med["dose"] else ""
    return f"{verb} {med['name']}{tail}".strip()[:120]


# the first word of each timeline entry this card writes (see _title)
_VERBS = ("Started", "Stopped", "Restarted", "Added")


def _emit_first(rc, med: dict, added_day: str) -> None:
    """The entry a medicine comes onto the timeline with: "Started" on its
    start day when the person gave one, otherwise "Added" on the day it was
    put on the list. BALM never dates a start the person did not give; the
    entry is still needed, because the Swarm's picker offers a medicine by
    its timeline entry."""
    if med["start_day"]:
        kind, verb, when = "start", "Started", med["start_day"]
    else:
        kind, verb, when = "added", "Added", added_day
    rc.timeline.emit(rc.user.id, card="meds", kind=kind, occurred_at=when,
                     title=_title(med, verb), ref_type="med", ref_id=med["id"])


def _first_word(e: dict) -> str:
    return str(e["title"] or "").split(" ", 1)[0]


def _follow(rc, med: dict) -> int:
    """After an edit the medicine's timeline entries say what it says now:
    each carries its name and dose; "Started" is on its start day; and while
    it is stopped, its latest "Stopped" is on its end day. The other entries
    keep their own days (the day of an earlier stop, of a restart, the day
    it was added). A start day given later turns "Added" into "Started" on
    that day; a start day taken back turns "Started" into "Added" on the day
    the medicine was added (its created day)."""
    # the first period's start: a restart after a stop is a new period, and
    # "Started" stays on the day the medicine was first started (ERRATA E41)
    first = ((med.get("earlier") or [{}])[0].get("start_day") if med.get("earlier")
             else med["start_day"])
    stale = "Added" if first else "Started"
    with db_mod.tx(rc.db):
        swapped = False
        for e in entries(rc.user.id, card="meds", ref_type="med", ref_id=med["id"]):
            if _first_word(e) != stale or not e["occurred_at"]:
                continue
            if rc.timeline.remove(rc.user.id, card="meds", ref_type="med", ref_id=med["id"],
                                  kind=e["kind"], occurred_at=e["occurred_at"],
                                  title=e["title"], limit=1) and not swapped:
                _emit_first(rc, {**med, "start_day": first}, med["created_day"])
                swapped = True
    stops = [e for e in entries(rc.user.id, card="meds", ref_type="med", ref_id=med["id"],
                                kind="stop") if e["occurred_at"]]
    last_stop = max(stops, key=lambda e: (e["occurred_at"], e["id"]))["id"] if stops else None

    def says(e):
        verb = _first_word(e)
        if verb not in _VERBS:
            return None
        when = e["occurred_at"]
        if verb == "Started":
            when = first
        elif e["id"] == last_stop and med["end_day"] and not med["active"]:
            when = med["end_day"]
        return when, _title(med, verb)

    return follow(rc.user.id, card="meds", ref_type="med", ref_id=med["id"], says=says)


# ------------------------------------------------------------------- meds
def create_med(rc):
    """POST /api/meds/meds — add a medication (encrypted, active by default)."""
    rc.consent.require("store")
    try:
        med = _store(rc).create(rc.json())
    except engine.BadParam as e:
        raise _bad(e)
    # The audit row says a medicine was added and whether it carries a code;
    # never the code, the route or the name (they are the clinical content).
    rc.audit("meds.add", target_type="med", target_id=med["id"],
             meta={"coded": bool(med["code"])})
    # "Added" (no start day given) is on the person's own calendar day
    _emit_first(rc, med, today_for(rc))
    return {"med": med}


def list_meds(rc):
    """GET /api/meds/meds?view=active|history|all — own meds only."""
    view = (rc.query.get("view") or "all").strip().lower()
    if view not in VIEWS:
        raise _bad(engine.BadParam("view must be active|history|all"))
    meds = _store(rc).list(view)
    return {"meds": meds, "count": len(meds), "today": engine.today_utc()}


def get_med(rc):
    """GET /api/meds/meds/{id} — one med + its adherence days (last 30)."""
    try:
        med = _store(rc).get(rc.path["med_id"])
        days = _store(rc).adherence(med_id=med["id"])
    except engine.NotFound as e:
        raise _miss(e)
    except engine.BadParam as e:
        raise _bad(e)
    return {"med": med, "adherence": days, "today": engine.today_utc()}


def update_med(rc):
    """PATCH /api/meds/meds/{id} — edit fields; {"active": false} stops
    (sets end_day), {"active": true} restarts (clears end_day). Both
    transitions emit timeline events."""
    rc.consent.require("store")
    try:
        # a restart after a stop starts on the person's own day (ERRATA E41)
        med, transition = _store(rc).update(rc.path["med_id"], rc.json(), today=today_for(rc))
    except engine.NotFound as e:
        raise _miss(e)
    except engine.BadParam as e:
        raise _bad(e)
    if transition == "stop":
        rc.audit("meds.stop", target_type="med", target_id=med["id"],
                 meta={"dated": bool(med["end_day"])})
        rc.timeline.emit(
            rc.user.id, card="meds", kind="stop",
            occurred_at=med["end_day"] or engine.today_utc(),
            title=_title(med, "Stopped"), ref_type="med", ref_id=med["id"],
        )
    elif transition == "restart":
        rc.audit("meds.restart", target_type="med", target_id=med["id"])
        rc.timeline.emit(
            rc.user.id, card="meds", kind="start",
            occurred_at=today_for(rc),          # the person's day, not the UTC one
            title=_title(med, "Restarted"), ref_type="med", ref_id=med["id"],
        )
    else:
        rc.audit("meds.update", target_type="med", target_id=med["id"])
    _follow(rc, med)   # a new name, dose or day shows on its timeline entries
    return {"med": med, "transition": transition}


def delete_med(rc):
    """DELETE /api/meds/meds/{id} — removes the med and its check-ins.
    Deleting your own data needs no consent: it works with every one off."""
    store = _store(rc)
    try:
        med = store.get(rc.path["med_id"])
        store.delete(rc.path["med_id"])
    except engine.NotFound as e:
        raise _miss(e)
    rc.audit("meds.delete", target_type="med", target_id=rc.path["med_id"])
    # its started / stopped / restarted entries leave the timeline with it
    rc.timeline.remove(rc.user.id, card="meds", ref_type="med", ref_id=rc.path["med_id"])
    # and so do the saved interaction checks that name it (ERRATA E41)
    interactions.CheckStore(rc.user.id, rc.db, rc.ukey).forget_medicine(rc.path["med_id"], med["name"])
    return {"deleted": rc.path["med_id"]}


# -------------------------------------------------------------- adherence
def checkin(rc):
    """POST /api/meds/meds/{id}/checkin {day} — idempotent taken mark."""
    rc.consent.require("store")
    try:
        day = engine.check_checkin_day(rc.json().get("day"))
        out = _store(rc).checkin(rc.path["med_id"], day)
    except engine.NotFound as e:
        raise _miss(e)
    except engine.BadParam as e:
        raise _bad(e)
    # no day in the audit row: the trail is not an adherence diary either
    rc.audit("meds.checkin", target_type="med", target_id=rc.path["med_id"])
    return out


def undo_checkin(rc):
    """DELETE /api/meds/meds/{id}/checkin/{day} — undo a taken mark (removing
    your own entry needs no consent)."""
    try:
        out = _store(rc).undo_checkin(rc.path["med_id"],
                                      rc.path["day"])
    except engine.NotFound as e:
        raise _miss(e)
    except engine.BadParam as e:
        raise _bad(e)
    rc.audit("meds.checkin_undo", target_type="med", target_id=rc.path["med_id"])
    return out


def adherence(rc):
    """GET /api/meds/adherence?from=&to= — own day buckets (default 30 d)."""
    try:
        days = _store(rc).adherence(rc.query.get("from"),
                                    rc.query.get("to"))
    except engine.BadParam as e:
        raise _bad(e)
    return {"days": days, "count": len(days)}


# ------------------------------------------------------ interaction check
LIBRARY_NOT_SET_UP = "the medical library is not set up on this server"
SCOPE_NOT_OFFERED = "the web lookup permission is not offered on this server"


def _current_meds(rc) -> list[dict]:
    today = today_for(rc)
    return [m for m in _store(rc).list("active") if engine.is_current(m, today)]


def _lookup_state(rc) -> dict:
    """What this check may use for this person, and why not when it may not."""
    web = interactions.web_client().state()
    known = interactions.LOOKUP_SCOPE in consent_mod.SCOPES
    return {
        "scope": interactions.LOOKUP_SCOPE,
        "web": {"set_up": bool(web["available"]),
                "reason": "" if web["available"] else weblookup.NOT_SET_UP,
                "offered": known,
                "consent": bool(known and rc.consent.allowed(interactions.LOOKUP_SCOPE))},
        "library": {"set_up": bool(rc.settings.lit_base), "consent": rc.consent.allowed("literature")},
        "ai": {"consent": rc.consent.allowed("ai_processing")},
    }


def _job_rows(rc, where: str = "", args: tuple = ()):
    return rc.db.execute(
        "SELECT id, status, progress_pct, progress_stage, payload_enc, error FROM jobs"
        " WHERE user_id=? AND kind=?" + where + " ORDER BY created DESC, rowid DESC LIMIT 1",
        (rc.user.id, interactions.JOB_KIND, *args)).fetchone()


def _job_view(rc, row) -> dict:
    """One check job as the page shows it. The stage is a code (never a
    medicine name: the jobs table keeps it in plain text); the names come
    from the job's own sealed payload, in the order the stage counts them."""
    names: list[str] = []
    mode = "local"
    try:
        payload = rc.ukey.open_json(row["payload_enc"], f"job:{row['id']}:payload")
        names = [str(n) for n in payload.get("names") or []]
        mode = "web" if payload.get("mode") == "web" else "local"
    except Exception:  # noqa: BLE001 — an unreadable payload only loses the names
        pass
    out = {"job_id": row["id"], "status": row["status"], "progress": row["progress_pct"],
           "stage": str(row["progress_stage"] or ""), "mode": mode, "medicines": names}
    if row["status"] == "failed":
        job = rc.jobs.get(row["id"], rc.user.id)  # the owner's sealed error detail
        out["error_code"], out["error"] = interactions.failure_text(job.error)
    return out


def interactions_state(rc):
    """GET /api/meds/interactions — everything the check panel shows: what
    may be used, a running check, the last saved result (with whether the
    medicine list has changed since) and the last check that failed."""
    meds = _current_meds(rc)
    saved = interactions.CheckStore(rc.user.id, rc.db, rc.ukey).latest()
    if saved is not None:
        saved = {**saved, **interactions.out_of_date(saved, meds)}
    running = _job_rows(rc, " AND status IN ('queued','running')")
    newest = _job_rows(rc)
    failed = None
    if newest is not None and newest["status"] == "failed":
        failed = _job_view(rc, newest)
    return {
        **_lookup_state(rc),
        "medicines": [{"id": m["id"], "name": m["name"]} for m in meds],
        "limits": {"medicines": interactions.MAX_MEDICINES, "extras": interactions.MAX_EXTRAS,
                   "searches": interactions.MAX_LIBRARY_SEARCHES},
        "running": _job_view(rc, running) if running is not None else None,
        "failed": failed,
        "last": saved,
        "disclaimer": interactions.DISCLAIMER,
    }


def interactions_check(rc):
    """POST /api/meds/interactions/check {mode: "web"|"local", extras: [...]}
    — start a check of the medicines being taken now (plus typed items).

    web   : needs the web lookup set up on this server AND the person's
            meds_web_lookup consent (409 consent_required names the scope).
    local : the local literature service only (needs the literature consent).
    Both need ai_processing: the reasoning model writes the summary."""
    body = rc.json()
    mode = body.get("mode") or "local"
    if mode not in ("web", "local"):
        raise _bad(engine.BadParam("mode must be web or local"))
    try:
        extras = interactions.check_extras(body.get("extras"))
    except engine.BadParam as e:
        raise _bad(e)
    rc.consent.require("ai_processing")
    state = _lookup_state(rc)
    if mode == "web":
        if not state["web"]["set_up"]:
            raise ApiError("lookup_unavailable", 503, weblookup.NOT_SET_UP)
        if not state["web"]["offered"]:
            raise ApiError("lookup_unavailable", 503, SCOPE_NOT_OFFERED)
        rc.consent.require(interactions.LOOKUP_SCOPE)
    else:
        if not state["library"]["set_up"]:
            raise ApiError("lookup_unavailable", 503, LIBRARY_NOT_SET_UP)
        rc.consent.require("literature")
    meds = _current_meds(rc)
    entries, _left_out = interactions.entries_for(meds, extras)
    if len(entries) < 2:
        twice = any(e.get("same_as") for e in entries)   # ERRATA E41: say why there is only one
        raise _bad(engine.BadParam("add at least two medicines to check them together"
                                   + (": the ones listed are one medicine listed twice" if twice else "")))
    running = _job_rows(rc, " AND status IN ('queued','running')")
    if running is not None:  # one check at a time for a person
        return {**_job_view(rc, running), "already_running": True}
    names = [e["typed"] for e in entries]
    job_id = rc.jobs.submit(interactions.JOB_KIND, rc.user.id, {
        "mode": mode, "extras": extras, "names": names, "today": today_for(rc),
        "forbid": interactions.forbidden_words(rc.user.display_name, rc.user.email),
    })
    rc.audit("meds.interactions_start", target_type="job", target_id=job_id,
             meta={"mode": mode, "medicines": len(names), "extras": len(extras)})
    return {"job_id": job_id, "status": "queued", "progress": 0, "stage": "", "mode": mode,
            "medicines": names, "already_running": False}


def interactions_job(rc):
    """GET /api/meds/interactions/jobs/{job_id} — how far a check is (own jobs only)."""
    row = _job_rows(rc, " AND id=?", (rc.path["job_id"],))
    if row is None:
        raise NotFoundE("no such check")
    return _job_view(rc, row)


# ---------------------------------------------------------------- summary
def summary(rc):
    """GET /api/meds/summary — page-head numbers (own meds only)."""
    return _store(rc).counts(today_for(rc))


def _check_row(rc) -> dict:
    """The tile's "Interaction check" row: the day of the last saved check
    and whether the list has changed since."""
    saved = interactions.CheckStore(rc.user.id, rc.db, rc.ukey).latest()
    if saved is None:
        return {"label": "Interaction check", "value": "—", "hint": "not run yet"}
    stale = interactions.out_of_date(saved, _current_meds(rc))["out_of_date"]
    left_out = any(m.get("how") == "not_sent" for m in saved.get("medicines") or [])
    return {"label": "Interaction check", "value": saved.get("day") or "—",
            "hint": "out of date: your list has changed" if stale
            else "not every medicine could be checked" if left_out else "covers your current list"}


def card_summary(rc):
    """CardSpec.summary for the home tile (CONTRACT §6 TileData rows):
    active count + next stop date + today's check-ins ("Taken today" is the
    person's own day: the home hands the tile the caller's time zone)."""
    c = _store(rc).counts(today_for(rc))
    rows = [
        {"label": "Active", "value": str(c["active"]),
         "hint": "current medications"},
        {"label": "Next course ends",
         "value": c["next_stop"] or "—",
         "hint": "earliest planned last day" if c["next_stop"]
                 else "none planned"},
        {"label": "Taken today", "value": str(c["taken_today"])},
        {"label": "Past", "value": str(c["history"]),
         "hint": "stopped or finished"},
        _check_row(rc),
    ]
    return {
        "rows": rows,
        "source": "balm medications db",
        "as_of": _now(),
        "stale": False,
        "error": None,
    }


# ---------------------------------------------------------------- exports
def export(rc):
    """GET /api/meds/export?format=json|csv — audited bulk download."""
    rc.consent.require("store")
    fmt = (rc.query.get("format") or "json").strip().lower()
    if fmt not in ("json", "csv"):
        raise _bad(engine.BadParam("format must be json or csv"))
    store = _store(rc)
    meds = store.list("all")
    if fmt == "json":
        data = engine.build_meds_json(meds)
        mime, name = "application/json", "balm-medications.json"
    else:
        days = store.all_marks()   # the whole log, not the 30-day window the page shows
        # for a person to read: each mark with the medicine's name and dose
        data = engine.build_checkin_log_csv(days, meds)
        mime, name = "text/csv; charset=utf-8", "balm-med-adherence.csv"
    rc.audit("meds.export", target_type="meds",
             meta={"format": fmt, "meds": len(meds)})
    return raw(data, mime, download_name=name)


def account_export(rc) -> dict:
    """ERRATA E1 lane export hook — network-free files under meds/."""
    store = _store(rc)
    meds = store.list("all")
    files = {
        # `current` on the reader's own day (a finished course is not current)
        "medications.json": engine.build_meds_json(meds, today_for(rc)),
        # every mark the person stored, not the 30-day window the page shows
        "adherence.csv": engine.build_adherence_csv(store.all_marks()),
        "notes.txt": engine.build_notes_txt(meds),
    }
    # The saved interaction check goes out as text, not JSON: other cards read
    # this lane's JSON files as record content, and an AI-written summary must
    # not come back to a model as if it were the person's record.
    saved = interactions.CheckStore(rc.user.id, rc.db, rc.ukey).latest()
    if saved is not None:
        files["interaction-check.txt"] = interactions.export_text(saved)
    return files


LANE = Lane(
    id="meds",
    title="Medications",
    card=CardSpec(kind="meds", title="Medications", summary=card_summary),
    routes=[
        Route("POST", "meds", create_med),
        Route("GET", "meds", list_meds),
        Route("GET", "meds/{med_id}", get_med),
        Route("PATCH", "meds/{med_id}", update_med),
        Route("DELETE", "meds/{med_id}", delete_med),
        Route("POST", "meds/{med_id}/checkin", checkin),
        Route("DELETE", "meds/{med_id}/checkin/{day}", undo_checkin),
        Route("GET", "adherence", adherence),
        Route("GET", "interactions", interactions_state),
        Route("POST", "interactions/check", interactions_check),
        Route("GET", "interactions/jobs/{job_id}", interactions_job),
        Route("GET", "summary", summary),
        Route("GET", "export", export),
    ],
    migrations=engine.MIGRATIONS + interactions.MIGRATIONS,
    jobs={interactions.JOB_KIND: interactions.run_job},
    export=account_export,
    on_startup=engine.migrate_at_rest,  # H5: seals rows from before, ahead of any request or job
    on_user_delete=user_delete_hook("meds_lookups", "meds_checks", "meds_adherence", "meds_list",
                                    "meds_secrets"),
)
