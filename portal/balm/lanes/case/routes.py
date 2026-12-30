"""balm.lanes.case.routes — the CASE card API (CONTRACT §8, ERRATA E11).

Nine-step case workspace. Writes need `store`; releasing (sharing) a sheet
is a human act (D15) needing `share_clinician` + confirm=true, audited and
emitted to the timeline. Halted cases refuse every mutation honestly (409).
Ownership: every query scoped to rc.user.id — another member's row (even an
admin's) is a 404, never a 403.

The case runtime (runtime.py) checks the nine steps against what the other
cards hold every time a case is read (GET cases/<id>): the reply carries where
the case stands, each step's status with its evidence, and what BALM offers to
do next. Reading a case writes nothing and starts nothing. The list of cases
(GET cases) and the home tile carry the same reading in short: each case's
`standing` (the step it is at and the one next thing), also without writing
anything. What the runtime offers happens only when the person approves it:

  POST cases/<id>/records   add the new records to the case, or set them aside
  POST cases/<id>/plan      approve the reading plan as shown
  POST cases/<id>/reviews   record a Swarm review the person started for the case
                            (the page starts it through the Swarm card's own
                            route, which asks for the Swarm card's own consents)
  POST cases/<id>/sheet     write a new sheet version from the case (no model)
  POST sheets/<id>/tighten  the one optional model pass over a draft's wording
                            (needs `ai_processing` and `swarm`)

Audit actions added with the runtime: case.records_add, case.records_set_aside,
case.plan_approve, case.review_link, case.step_auto, case.offer_set_aside,
case.sheet_edit, case.sheet_tighten.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone

from balm.core.lanes import CardSpec, Lane, Route
from balm.core.web import BadRequest, NotFoundE, today_for

from . import engine
from . import runtime
from . import sheet as sheet_mod
from . import sources
from . import wording
from balm.lanes.lifecycle import user_delete_hook
from balm.lanes.timeline_follow import entries, follow
from .engine import Store

_log = logging.getLogger("balm.error")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _store(rc) -> Store:
    return Store(rc.user.id, rc.db, rc.ukey)


def _bad(e: engine.BadParam) -> BadRequest:
    return BadRequest(str(e))


def _case_or_404(rc, case_id: str) -> dict:
    try:
        return _store(rc).get(case_id)
    except engine.NotFound as e:
        raise NotFoundE(str(e)) from e


def _emit(rc, case: dict, kind: str, title: str, ref_type: str = "case") -> None:
    rc.timeline.emit(
        rc.user.id,
        card="case",
        kind=kind,
        occurred_at=_now(),
        title=title[:120],
        ref_type=ref_type,
        ref_id=case["id"] if ref_type == "case" else case.get("sheet_id", case["id"]),
    )


# ------------------------------------------------------------------ cases
def create_case(rc):
    """POST /api/case/cases {title, condition?} — opens a case at step 1."""
    rc.consent.require("store")
    body = rc.json()
    try:
        title = engine.check_title(body.get("title"))
        condition = engine.check_condition(body.get("condition"))
    except engine.BadParam as e:
        raise _bad(e)
    case = _store(rc).create(title, condition, rc.user.id)
    rc.audit("case.create", target_type="case", target_id=case["id"],
             meta={"status": case["status"]})
    _emit(rc, case, "created", f"Case opened: {case['title']}")
    return {"case": case, "steps": engine.STEPS}


STANDING_CAP = 12   # cases one list works out the standing of (the newest; a case past it opens to show its own)
NEXT_CHARS = 220    # of the one next thing, on the list
TILE_NEXT_CHARS = 120   # and on the home tile, where a row is one short line or two


def _cut(text: str, cap: int) -> str:
    """One line of at most `cap` characters, cut visibly."""
    text = " ".join(str(text or "").split())
    return text if len(text) <= cap else text[:cap].rstrip(" .,;:…") + "…"


def list_cases(rc):
    """GET /api/case/cases?status= — own cases only. Each case carries
    `standing`: where it stands by the runtime's own reading (see
    _standing_of), or null when that could not be worked out. A read:
    nothing is written."""
    try:
        status = rc.query.get("status") or None
        store = _store(rc)
        cases = store.list(status=status)
    except engine.BadParam as e:
        raise _bad(e)
    shared = _Shared(rc)
    moving = 0
    for case in cases:
        can_move = case["status"] not in ("halted", "closed")
        if can_move and moving >= STANDING_CAP:
            case["standing"] = None
            continue
        moving += 1 if can_move else 0
        case["standing"] = _standing_of(rc, store, case, shared)
    return {"cases": cases, "count": len(cases),
            "steps": engine.STEPS, "statuses": engine.STATUSES,
            "step_states": engine.STEP_STATES}


class _Shared:
    """What every case of one person reads from the other cards, read once
    for a list of cases and only when a case needs it."""

    def __init__(self, rc):
        self.rc, self.value = rc, None

    def get(self) -> dict:
        if self.value is None:
            self.value = sources.shared_world(self.rc, today_for(self.rc))
        return self.value


def _standing_of(rc, store: Store, case: dict, shared: _Shared | None = None) -> dict | None:
    """Where one case stands, for a list: the runtime's own evaluation of it
    (runtime.evaluate: the same reading GET cases/<id> gives), cut down to
    {headline, detail, done, step, step_title, next}. `step` is the step the
    case is at and `next` the one next thing to do ("" when there is none).
    A halted or closed case cannot move, so no other card is read for it and
    it carries the runtime's fixed words. None when the reading failed.
    Nothing is written."""
    if case["status"] in ("halted", "closed"):
        fixed = runtime.standing(case, [], 1, None)
        return {"headline": fixed["headline"], "detail": fixed["detail"], "done": None,
                "step": None, "step_title": "", "next": ""}
    try:
        cid = case["id"]
        steps, links, notes = store.steps(cid), store.links(cid), store.notes(cid)
        sheet, state = store.latest_sheet(cid), store.state(cid)
        rt = _evaluate(rc, store, case, steps, links, notes, sheet, state,
                       shared=shared.get() if shared else None)
    except Exception as exc:  # noqa: BLE001 — the list must still show the case
        _log.error("case_standing_failed error=%s", type(exc).__name__)
        return None
    if rt is None:
        return None
    current = rt["current_step"]
    spec = next((sp for sp in engine.STEPS if sp["n"] == current), None)
    all_done = rt["standing"]["done"] == len(rt["steps"])
    return {"headline": rt["standing"]["headline"], "detail": rt["standing"]["detail"],
            "done": rt["standing"]["done"],
            "step": None if all_done else current,
            "step_title": "" if all_done or spec is None else spec["title"],
            "next": _cut((rt["next"] or {}).get("text"), NEXT_CHARS)}


def _world(rc, links: list[dict], shared: dict | None = None, *, picker: bool = False) -> dict:
    return sources.world(rc, links, today_for(rc), shared, picker=picker)


def _evaluate(rc, store: Store, case: dict, steps, links, notes, sheet, state, *,
              shared: dict | None = None, picker: bool = False) -> dict | None:
    """The runtime's view of one case, or None when it could not be worked
    out (the page then shows the steps as the person last marked them and says
    so). The failure is logged by class name only: exception text can quote
    clinical input. `shared`: sources.shared_world(), when a list of cases
    already read it. `picker`: let the runtime ask the Swarm's record picker
    what a new review would read (the case page, which shows that offer)."""
    try:
        world = _world(rc, links, shared, picker=picker)
        now = sheet_mod.inputs(case, steps, links, notes, state, world)
        changed = (sheet_mod.changes((sheet.get("payload") or {}).get("inputs"), now)
                   if sheet else None)
        return runtime.evaluate(case, steps, links, notes, sheet, state, world,
                                released_at=store.last_released_at(case["id"]),
                                sheet_changes=changed)
    except Exception as exc:  # noqa: BLE001 — the case itself must still open
        _log.error("case_runtime_failed error=%s", type(exc).__name__)
        return None


def get_case(rc):
    """GET /api/case/cases/<id> — the full workspace state, and the runtime's
    reading of it: where the case stands, each step's status with evidence,
    what is new, what BALM offers to do next. A read: nothing is written."""
    case = _case_or_404(rc, rc.path["case_id"])
    store = _store(rc)
    cid = case["id"]
    steps, links, notes = store.steps(cid), store.links(cid), store.notes(cid)
    sheet, state = store.latest_sheet(cid), store.state(cid)
    rt = _evaluate(rc, store, case, steps, links, notes, sheet, state, picker=True)
    return {"case": case, "steps": steps, "links": links,
            "notes": notes,
            "sheet": sheet,
            "current_step": rt["current_step"] if rt else engine.derive_current_step(
                {s["n"]: s["state"] for s in steps}),
            "runtime": rt,
            "state": {"question": state["question"], "period_from": state["period_from"],
                      "ignored": len(state["ignored"])},
            # every version, newest first: the one released to the doctor stays
            # reachable after a newer one is built (ERRATA E41)
            "versions": store.sheet_versions(cid),
            "history": store.events(cid, 60)}


def update_case(rc):
    """PATCH /api/case/cases/<id> {title?, condition?, question?, period_from?}.

    `question` is what the case asks (empty: the title); `period_from` the
    first day it covers (empty: worked out from its records)."""
    rc.consent.require("store")
    case = _case_or_404(rc, rc.path["case_id"])
    body = rc.json()
    store = _store(rc)
    try:
        changes = {}
        if "question" in body:
            changes["question"] = engine.check_case_question(body.get("question"))
        if "period_from" in body:
            changes["period_from"] = engine.check_day(body.get("period_from"), "period_from")
        out = store.update_meta(case["id"], title=body.get("title"),
                                condition=body.get("condition"))
        if changes:
            store.save_state(case["id"], changes)
            said = []
            if "question" in changes:
                said.append("the question" if changes["question"] else "the question (back to the title)")
            if "period_from" in changes:
                said.append("the first day this case covers")
            store.add_event(case["id"], "case_details", "You changed " + " and ".join(said) + ".",
                            steps=[1, 2, 8])
    except engine.BadParam as e:
        raise _bad(e)
    except engine.TransitionError as e:
        raise _conflict(e)
    rc.audit("case.update", target_type="case", target_id=case["id"])
    if body.get("title") is not None:
        _follow_case(rc, store, out)   # the one place a case's entries are rewritten: never on a read
    return {"case": out}


# How each timeline entry of a case begins (every title this file emits is one
# of these followed by the case's name); _follow_case puts the name it has now
# after it.
_ENTRY_HEAD = re.compile(
    r"(?:Case opened|Case (?:halted|resumed|closed|waiting)|Case review due"
    r"|Case waiting on you at step \d+ \([^)]*\)|Case note added"
    r"|Doctor sheet drafted \(v\d+\)|Doctor sheet released to care team \(v\d+\)): ")


def _follow_case(rc, store: Store, case: dict) -> int:
    """After a rename the case's timeline entries call it what it is called
    now: the ones that point at the case, and the "released" entry of each of
    its sheets. Each keeps its day and what it points at; only the entry's own
    id is new (it is removed and emitted again, balm.lanes.timeline_follow).

    Nothing holds that id, so no link is lost: a Swarm review never reads a
    case's own entries (swarm SWARM_NOT_RECORDS), a case finds its reviews by
    run id and its records by card and record id (runtime.review_gaps), and a
    sheet is found by its own id. This runs from the rename only: reading a
    case writes nothing."""
    def says(e):
        head = _ENTRY_HEAD.match(e["title"])
        return (e["occurred_at"], (head.group(0) + case["title"])[:120]) if head else None

    changed = follow(rc.user.id, card="case", ref_type="case", ref_id=case["id"], says=says)
    for sheet in store.all_sheets():
        if sheet["case_id"] == case["id"] and sheet.get("released_at"):
            changed += follow(rc.user.id, card="case", ref_type="sheet", ref_id=sheet["id"],
                              says=says)
    return changed


def set_status(rc):
    """POST /api/case/cases/<id>/status {status, reason?}.

    halt / resume / close / gate transitions, validated by the FSM. The
    halted state is the honesty showpiece: while halted, every case write
    refuses with 409 and says so in plain words.
    """
    rc.consent.require("store")
    case = _case_or_404(rc, rc.path["case_id"])
    body = rc.json()
    try:
        new = engine.check_status(body.get("status"))
        engine.check_transition(case["status"], new)
        reason = engine.check_reason(body.get("reason"))
    except engine.BadParam as e:
        raise _bad(e)
    except engine.TransitionError as e:
        raise _conflict(e)
    out = _store(rc).set_status(case["id"], new, reason)
    rc.audit("case.status", target_type="case", target_id=case["id"],
             meta={"status": new})
    label = {"halted": "halted", "active": "resumed", "closed": "closed",
             "gate": "waiting"}[new]
    _emit(rc, out, "status", f"Case {label}: {out['title']}")
    if new == "closed":
        # V-TIMELINE convention: future-dated followup so the Timeline card
        # can pair "next review" for this case.
        due = (datetime.now(timezone.utc) + timedelta(days=90)).date().isoformat()
        rc.timeline.emit(rc.user.id, card="case", kind="followup",
                         occurred_at=due,
                         title=f"Case review due: {out['title']}"[:120],
                         ref_type="case", ref_id=out["id"])
    return {"case": out}


def _conflict(e: Exception):
    from balm.core.web import ApiError
    return ApiError("conflict", 409, str(e))


def delete_case(rc):
    """DELETE /api/case/cases/<id> — the case and everything in it go: its
    steps, links, notes and every sheet version, and its timeline entries
    (ERRATA E41). No consent is needed to delete, and a halted or closed
    case is deleted like any other (ERRATA E29). What other cards hold is not
    touched: a link points at a record, it is not one."""
    case = _case_or_404(rc, rc.path["case_id"])
    try:
        gone = _store(rc).delete_case(case["id"])
    except engine.NotFound as e:
        raise NotFoundE(str(e)) from e
    except engine.TransitionError as e:
        raise _conflict(e)
    rc.audit("case.delete", target_type="case", target_id=case["id"], meta={"sheets": len(gone)})
    rc.timeline.remove(rc.user.id, card="case", ref_type="case", ref_id=case["id"])
    for sheet_id in gone:
        rc.timeline.remove(rc.user.id, card="case", ref_type="sheet", ref_id=sheet_id)
    return {"deleted": case["id"], "sheets": len(gone)}


def case_counts(rc):
    """GET /api/case/summary — page-head numbers (own cases only)."""
    return _store(rc).counts()


# ------------------------------------------------------------------ steps
STEP_MARK_WORDS = {"done": "done", "active": "in progress", "needs": "waiting on a person",
                   "todo": "not started"}


def set_step(rc):
    """POST /api/case/cases/<id>/steps/<n> {state, note?, manual?}.

    The person marks a step by hand: an override, shown as theirs, and BALM
    stops moving that step until it is handed back (steps/<n>/auto). Saving a
    note alone (the same state, no `manual`) leaves the step with whoever is
    moving it."""
    rc.consent.require("store")
    case = _case_or_404(rc, rc.path["case_id"])
    body = rc.json()
    store = _store(rc)
    try:
        n = engine.check_step_n(rc.path["n"])
        manual = body.get("manual")
        if manual is not None and not isinstance(manual, bool):
            raise engine.BadParam("manual must be true or false")
        before = next((s for s in store.steps(case["id"]) if s["n"] == n), None)
        step = store.set_step(case["id"], n, body.get("state"),
                              body.get("note"), manual=manual)
        if step["manual"] and before and (not before["manual"] or before["state"] != step["state"]):
            store.add_event(case["id"], "step_marked",
                            f"You marked step {n} ({engine.step_by_n(n)['short']}) as "
                            f"{STEP_MARK_WORDS[step['state']]} yourself.", steps=[n])
    except engine.BadParam as e:
        raise _bad(e)
    except engine.NotFound as e:
        raise NotFoundE(str(e)) from e
    except engine.TransitionError as e:
        raise _conflict(e)
    rc.audit("case.step", target_type="case", target_id=case["id"],
             meta={"step": n, "state": step["state"], "manual": step["manual"]})
    # only when the step comes to wait on the person: saving its note again
    # changes nothing (ERRATA E41: every "Save note" added another entry)
    if step["state"] == "needs" and (before is None or before["state"] != "needs"):
        spec = engine.step_by_n(n)
        _emit(rc, case, "status",
              f"Case waiting on you at step {n} ({spec['short']}): {case['title']}")
    return {"step": step, "case": _store(rc).get(case["id"])}


def step_auto(rc):
    """POST /api/case/cases/<id>/steps/<n>/auto — hand a step back to BALM:
    the person's mark is cleared (their note stays) and the step shows what
    the runtime finds."""
    rc.consent.require("store")
    case = _case_or_404(rc, rc.path["case_id"])
    store = _store(rc)
    try:
        n = engine.check_step_n(rc.path["n"])
        step = store.set_step(case["id"], n, "todo", None, manual=False)
        store.add_event(case["id"], "step_handed_back",
                        f"You handed step {n} ({engine.step_by_n(n)['short']}) back to BALM.",
                        steps=[n])
    except engine.BadParam as e:
        raise _bad(e)
    except engine.NotFound as e:
        raise NotFoundE(str(e)) from e
    except engine.TransitionError as e:
        raise _conflict(e)
    rc.audit("case.step_auto", target_type="case", target_id=case["id"], meta={"step": n})
    return {"step": step, "case": store.get(case["id"])}


# ------------------------------------------------- the runtime's offers
AFTER_NEW_RECORDS = [1, 2, 3, 4, 5, 7, 8]  # the steps a newly added record touches


def case_records(rc):
    """POST /api/case/cases/<id>/records {add?: [ref], set_aside?: [ref], restore?: [ref]}.

    The person's answer to "N new records since this case was last reviewed".
    `add` links records that are in their BALM to the case (step 1); a ref
    that is not theirs or not there is a 404 and nothing is linked.
    `set_aside` says a record is not part of this case, so it is not offered
    again; `restore` undoes that. Nothing is read, re-run or sent: the steps
    the new records touch show as needing another look.

    Each new record is answered on its own: the ones the request does not
    name stay new, and the case counts as dealt with (`reviewed_at`) only
    once every new record is added or set aside (ERRATA E41: adding one with
    its own button hid all the others)."""
    rc.consent.require("store")
    case = _case_or_404(rc, rc.path["case_id"])
    body = rc.json()
    store = _store(rc)
    cid = case["id"]
    try:
        engine.check_mutable(case)
        add = engine.check_refs(body.get("add") or [], "add")
        aside = engine.check_refs(body.get("set_aside") or [], "set_aside")
        restore = engine.check_refs(body.get("restore") or [], "restore")
        if not (add or aside or restore):
            raise engine.BadParam("nothing to add, set aside or restore")
        links = store.links(cid)
        have = {sources.ref_of(l["kind"], l["ref_id"]) for l in links}
        world = _world(rc, links)
        before = store.state(cid)
        period = runtime.period_of(case, before, runtime.linked_records(links, world))
        fresh, _older = runtime.new_records(case, before, world, period)
        offered = {r["ref"]: r for r in world["others"]} if add else {}
        wanted = [r for r in add if r not in have]
        missing = [r for r in wanted if r not in offered]
        if missing:
            raise NotFoundE("no such record")
        added = []
        for ref in wanted:
            rec = offered[ref]
            store.add_link(cid, 1, rec["kind"], rec["ref_id"], rec.get("label") or "")
            added.append(runtime.name_of(rec))
        state = store.state(cid)
        ignored = [r for r in state["ignored"] if r not in restore and r not in add]
        ignored += [r for r in aside if r not in ignored]
        changes = {"ignored": ignored[-engine.REFS_MAX:]}
        if all(r["ref"] in add or r["ref"] in aside for r in fresh):
            changes["reviewed_at"] = _now()      # nothing new is left without an answer
        store.save_state(cid, changes)
        if added:
            store.add_event(
                cid, "records_added",
                f"You added {runtime.count(len(added), 'record')} to this case."
                + (" The plan, the reading, the review and the sheet need another look."
                   if links else ""),
                steps=AFTER_NEW_RECORDS if links else [1], detail=added)
        if aside:
            store.add_event(cid, "records_set_aside",
                            f"You set {runtime.count(len(aside), 'record')} aside as not part of this case.",
                            steps=[1])
    except engine.BadParam as e:
        raise _bad(e)
    except engine.TransitionError as e:
        raise _conflict(e)
    if added:
        rc.audit("case.records_add", target_type="case", target_id=cid, meta={"n": len(added)})
    if aside:
        rc.audit("case.records_set_aside", target_type="case", target_id=cid, meta={"n": len(aside)})
    return {"added": len(added), "set_aside": len(aside), "restored": len(restore)}


def approve_plan(rc):
    """POST /api/case/cases/<id>/plan {refs: [ref]} — the person approves the
    reading plan exactly as it was shown. `refs` must be the records the case
    links now; if they changed in the meantime the approval is refused (409)
    and the page shows the plan again."""
    rc.consent.require("store")
    case = _case_or_404(rc, rc.path["case_id"])
    store = _store(rc)
    cid = case["id"]
    try:
        engine.check_mutable(case)
        refs = sorted(engine.check_refs(rc.json().get("refs"), "refs"))
        links = store.links(cid)
        world = _world(rc, links)
        current = sorted(r["ref"] for r in runtime.linked_records(links, world)
                         if r["rec"] and r["kind"] in sources.READABLE_KINDS)
        if not current:
            raise engine.TransitionError("there is nothing to plan until records are linked")
        if refs != current:
            raise engine.TransitionError(
                "the records in this case changed; look at the plan again before approving it")
        state = store.state(cid)
        question = runtime.question_of(case, state)
        store.save_state(cid, {"plan": {"approved_at": _now(), "refs": current, "question": question}})
        store.add_event(cid, "plan_approved",
                        f"You approved the reading plan: {runtime.count(len(current), 'record')} "
                        f"for “{question[:200]}”.", steps=[2])
    except engine.BadParam as e:
        raise _bad(e)
    except engine.TransitionError as e:
        raise _conflict(e)
    rc.audit("case.plan_approve", target_type="case", target_id=cid, meta={"records": len(current)})
    return {"plan": {"records": len(current)}}


def link_review(rc):
    """POST /api/case/cases/<id>/reviews {run_id} — record that a Swarm review
    was started for this case. This route starts nothing: the page starts the
    review through the Swarm card's own route (which checks the Swarm card's
    own consents) and then tells the case which run it was. An unknown run, or
    another member's, is a 404."""
    rc.consent.require("store")
    case = _case_or_404(rc, rc.path["case_id"])
    store = _store(rc)
    cid = case["id"]
    try:
        engine.check_mutable(case)
        run_id = engine.check_ref_id(rc.json().get("run_id"))
        run = None
        if "swarm" in sources.installed(rc):
            run = sources.swarm_run(rc, run_id)
        if run is None:
            raise NotFoundE("no such review")
        if not any(l["kind"] == "swarm" and l["ref_id"] == run_id for l in store.links(cid)):
            store.add_link(cid, 7, "swarm", run_id, "Swarm review")
            n = runtime.count(len(run['records']), 'record')
            store.add_event(cid, "review_started",
                            # a review picked from the person's released ones, or one just started here
                            f"A released Swarm review of {n} was added to this case."
                            if run["status"] == "released" else
                            f"A Swarm review of {n} was started for this case. It is held until you release "
                            "it in the Swarm card.",
                            steps=[7])
    except engine.BadParam as e:
        raise _bad(e)
    except engine.TransitionError as e:
        raise _conflict(e)
    rc.audit("case.review_link", target_type="case", target_id=cid, meta={"run": run_id[:64]})
    return {"run_id": run_id, "status": run["status"]}


def answer_offer(rc):
    """POST /api/case/cases/<id>/offers {id, decision: "not_now" | "ask_again"} —
    put one of the runtime's offers aside (it stays on its step, it just
    stops leading the page), or bring it back."""
    rc.consent.require("store")
    case = _case_or_404(rc, rc.path["case_id"])
    store = _store(rc)
    body = rc.json()
    try:
        engine.check_mutable(case)
        offer_id = engine.check_ref_id(body.get("id"))
        decision = body.get("decision")
        if decision not in ("not_now", "ask_again"):
            raise engine.BadParam("decision must be not_now or ask_again")
        dismissed = dict(store.state(case["id"])["dismissed"])
        if decision == "not_now":
            dismissed[offer_id] = _now()
        else:
            dismissed.pop(offer_id, None)
        # keep the newest 100: an offer's id changes whenever what it offers does
        newest = dict(sorted(dismissed.items(), key=lambda kv: kv[1])[-100:])
        store.save_state(case["id"], {"dismissed": newest})
    except engine.BadParam as e:
        raise _bad(e)
    except engine.TransitionError as e:
        raise _conflict(e)
    rc.audit("case.offer_set_aside", target_type="case", target_id=case["id"],
             meta={"decision": decision})
    return {"id": offer_id, "decision": decision}


def case_history(rc):
    """GET /api/case/cases/<id>/history — what changed in this case and when,
    newest first."""
    case = _case_or_404(rc, rc.path["case_id"])
    events = _store(rc).events(case["id"])
    return {"events": events, "count": len(events)}


# ------------------------------------------------------------------ links
def add_link(rc):
    """POST /api/case/cases/<id>/links {step_n, kind, ref_id, label?}.

    Links reference other lanes' objects BY ID. For blobs the id is really
    checked against the owner's blob store right here (cheap, core API):
    a foreign or unknown blob id is a 404, never a silent link.
    """
    rc.consent.require("store")
    case = _case_or_404(rc, rc.path["case_id"])
    body = rc.json()
    try:
        n = engine.check_step_n(body.get("step_n"))
        kind = engine.check_link_kind(body.get("kind"))
        ref_id = engine.check_ref_id(body.get("ref_id"))
        label = engine.check_label(body.get("label"))
    except engine.BadParam as e:
        raise _bad(e)
    blob_meta = None
    if kind == "blob":
        try:
            meta = rc.blobs.meta(rc.user.id, ref_id)
        except Exception:
            raise NotFoundE("no such blob") from None
        blob_meta = {"size": meta.size, "mime": meta.mime}
    try:
        link = _store(rc).add_link(case["id"], n, kind, ref_id, label,
                                   blob_meta)
    except engine.BadParam as e:
        raise _bad(e)
    except engine.TransitionError as e:
        raise _conflict(e)
    rc.audit("case.link_add", target_type="case", target_id=case["id"],
             meta={"step": n, "kind": kind})   # never the id typed into the request
    return {"link": link}


def list_links(rc):
    """GET /api/case/cases/<id>/links."""
    case = _case_or_404(rc, rc.path["case_id"])
    return {"links": _store(rc).links(case["id"])}


def delete_link(rc):
    """DELETE /api/case/links/<link_id> (no consent needed to delete)."""
    row = rc.db.execute(
        "SELECT case_id, kind FROM case_links WHERE id=? AND user_id=?",
        (rc.path["link_id"], rc.user.id)).fetchone()
    if row is None:
        raise NotFoundE("no such link")
    case = _case_or_404(rc, row["case_id"])  # ownership via the case scope
    try:
        _store(rc).delete_link(rc.path["link_id"])
    except engine.NotFound as e:
        raise NotFoundE(str(e)) from e
    except engine.TransitionError as e:
        raise _conflict(e)
    rc.audit("case.link_delete", target_type="case",
             target_id=case["id"], meta={"kind": row["kind"]})
    return {"deleted": rc.path["link_id"]}


# ------------------------------------------------------------------ notes
def add_note(rc):
    """POST /api/case/cases/<id>/notes {body, on_sheet?} — encrypted."""
    rc.consent.require("store")
    case = _case_or_404(rc, rc.path["case_id"])
    body = rc.json()
    try:
        note = _store(rc).add_note(case["id"], body.get("body"),
                                   bool(body.get("on_sheet")))
    except engine.BadParam as e:
        raise _bad(e)
    except engine.TransitionError as e:
        raise _conflict(e)
    rc.audit("case.note_add", target_type="case", target_id=case["id"],
             meta={"on_sheet": note["on_sheet"]})
    _emit(rc, case, "note", f"Case note added: {case['title']}")
    return {"note": note}


def list_notes(rc):
    """GET /api/case/cases/<id>/notes — decrypted for the owner only."""
    case = _case_or_404(rc, rc.path["case_id"])
    return {"notes": _store(rc).notes(case["id"])}


def patch_note(rc):
    """PATCH /api/case/notes/<note_id> {on_sheet?} — sheet membership only
    (body is immutable: an edited note is a new note, honest history)."""
    rc.consent.require("store")
    store = _store(rc)
    body = rc.json()
    if "on_sheet" not in body:
        raise BadRequest("on_sheet is required")
    try:
        note = store.set_note_on_sheet(rc.path["note_id"],
                                       bool(body.get("on_sheet")))
    except engine.NotFound as e:
        raise NotFoundE(str(e)) from e
    except engine.TransitionError as e:
        raise _conflict(e)
    rc.audit("case.note_update", target_type="note", target_id=note["id"],
             meta={"on_sheet": note["on_sheet"]})
    return {"note": note}


def delete_note(rc):
    """DELETE /api/case/notes/<note_id> (no consent needed to delete)."""
    store = _store(rc)
    row = store.note_row(rc.path["note_id"])
    if row is None:
        raise NotFoundE("no such note")
    case = _case_or_404(rc, row["case_id"])
    try:
        store.delete_note(rc.path["note_id"])
    except engine.TransitionError as e:
        raise _conflict(e)
    rc.audit("case.note_delete", target_type="note",
             target_id=rc.path["note_id"], meta={"case": case["id"]})
    return {"deleted": rc.path["note_id"]}


# ----------------------------------------------------------------- sheets
def build_draft(rc):
    """POST /api/case/cases/<id>/sheet {questions?, next_steps?}.

    Writes the sheet FROM THE CASE (sheet.assemble: deterministic, no AI, no
    guessing): the question, what happened, current medicines, key results
    and images, a released review, what is missing, the person's notes and
    questions, every line with its source. Stored as a new encrypted draft
    version. A list the request leaves out is kept from the version before,
    and so are the lines the person edited or took off there.
    """
    rc.consent.require("store")
    case = _case_or_404(rc, rc.path["case_id"])
    try:
        inputs = engine.check_sheet_request(rc.json())
    except engine.BadParam as e:
        raise _bad(e)
    store = _store(rc)
    cid = case["id"]
    try:
        engine.check_mutable(case)
        steps, links, notes = store.steps(cid), store.links(cid), store.notes(cid)
        before = store.latest_sheet(cid)
        prev = (before or {}).get("payload") or {}
        model = sheet_mod.assemble(
            case, steps, links, notes, inputs["questions"], inputs["next_steps"],
            state=store.state(cid), world=_world(rc, links), generated_at=_now(),
            previous=prev)
        sheet = store.save_sheet(cid, model)
        since = sheet_mod.changes(prev.get("inputs"), model["inputs"]) if before else None
        store.add_event(
            cid, "sheet_built",
            f"Sheet version {sheet['version']} was written from the case"
            + (": nothing in the case had changed since the version before."
               if since == [] else "."),
            steps=[8], detail=since or [])
    except engine.BadParam as e:
        raise _bad(e)
    except engine.TransitionError as e:
        raise _conflict(e)
    rc.audit("case.sheet_build", target_type="case", target_id=cid,
             meta={"version": sheet["version"],
                   "findings": model["counts"]["findings"],
                   "lines": model["counts"]["lines"]})
    _emit(rc, case, "sheet",
          f"Doctor sheet drafted (v{sheet['version']}): {case['title']}")
    return {"sheet": sheet}


def _draft_for_change(rc, store: Store) -> dict:
    """The sheet named in the path, when its lines can change: the person's
    own, written by BALM (schema 2), not released."""
    try:
        sheet = store.get_sheet(rc.path["sheet_id"])
    except engine.NotFound as e:
        raise NotFoundE(str(e)) from e
    if sheet["released_at"] is not None:
        raise _conflict(engine.TransitionError(
            "this sheet is released and cannot change; build a new version"))
    if (sheet["payload"] or {}).get("schema") != sheet_mod.SCHEMA:
        raise _conflict(engine.TransitionError(
            "this sheet was typed by hand; build a new version to change its lines"))
    return sheet


def edit_sheet_line(rc):
    """PATCH /api/case/sheets/<sheet_id>/lines/<line_id>
    {text} | {removed: bool} | {restore: true} — the person rewrites a line
    (it is marked as theirs and keeps what it replaced), takes one off the
    sheet or puts it back, or returns a line to what the records said. Draft
    sheets only: a released sheet never changes."""
    rc.consent.require("store")
    store = _store(rc)
    sheet = _draft_for_change(rc, store)
    body = rc.json()
    lid = rc.path["line_id"]
    payload = sheet["payload"]
    try:
        if "text" in body:
            what = "rewrote"
            sheet_mod.edit_line(payload, lid, body.get("text"))
        elif body.get("restore") is True:
            what = "put back the original wording of"
            sheet_mod.restore_line(payload, lid)
        elif isinstance(body.get("removed"), bool):
            what = "took off" if body["removed"] else "put back"
            sheet_mod.remove_line(payload, lid, body["removed"])
        else:
            raise engine.BadParam("send text, removed or restore")
        out = store.update_sheet(sheet["id"], payload)
        store.add_event(sheet["case_id"], "sheet_edited",
                        f"You {what} a line on sheet version {sheet['version']}.", steps=[8])
    except engine.BadParam as e:
        raise _bad(e)
    except engine.NotFound as e:
        raise NotFoundE(str(e)) from e
    except engine.TransitionError as e:
        raise _conflict(e)
    rc.audit("case.sheet_edit", target_type="sheet", target_id=sheet["id"],
             meta={"what": what.split(" ")[0]})
    return {"sheet": out}


def tighten_sheet(rc):
    """POST /api/case/sheets/<sheet_id>/tighten — the one optional model pass.

    Needs `ai_processing` and `swarm` (and `store`). Sends the draft's
    record-derived lines to the chat model once and asks for shorter wording;
    every rewrite goes through sheet.trace_guard and only what still traces
    to its line is kept. The person's own words, AI text they released and
    lines they edited are never sent. When the model's answer cannot be read
    the sheet is left exactly as it was and the reply says so.

    The model can take minutes to answer. Its rewrites are put on the draft
    as it is when the answer comes, read and written in one transaction: a
    line the person rewrote, took off or put back meanwhile stays as they
    left it (ERRATA E41; the copy read before the call was written back over
    their changes)."""
    for scope in ("store", "ai_processing", "swarm"):
        rc.consent.require(scope)
    store = _store(rc)
    sheet = _draft_for_change(rc, store)
    payload = sheet["payload"]
    try:
        engine.check_mutable(store.get(sheet["case_id"]))
        try:
            proposal = wording.propose(rc.ai, payload, user_id=rc.user.id)
        except wording.Unreadable:
            rc.audit("case.sheet_tighten", target_type="sheet", target_id=sheet["id"],
                     meta={"status": "unreadable"})
            return {"sheet": sheet, "wording": {
                "status": "unreadable", "lines": len(wording.pick(payload)), "tightened": 0,
                "unchanged": 0, "kept_original": 0, "dropped": []}}
        report = dict(wording.NOTHING_TO_DO, dropped=[])
        if proposal is not None:
            done: dict = {}

            def change(fresh: dict) -> None:
                done["report"] = got = wording.apply(fresh, proposal)
                fresh["wording"] = {k: got[k] for k in
                                    ("status", "lines", "tightened", "kept_original", "model")}
                fresh["wording"]["at"] = _now()

            sheet = store.change_sheet(sheet["id"], change)
            report = done["report"]
            store.add_event(
                sheet["case_id"], "sheet_tightened",
                f"AI shortened the wording of {runtime.count(report['tightened'], 'line')} on sheet "
                f"version {sheet['version']}"
                + (f"; {runtime.count(report['kept_original'], 'rewrite')} did not trace to "
                   "the records and those lines kept their wording."
                   if report["kept_original"] else "."), steps=[8])
    except engine.NotFound as e:
        raise NotFoundE(str(e)) from e
    except engine.TransitionError as e:
        raise _conflict(e)
    rc.audit("case.sheet_tighten", target_type="sheet", target_id=sheet["id"],
             meta={"status": report["status"], "tightened": report["tightened"],
                   "kept_original": report["kept_original"]})
    return {"sheet": sheet, "wording": report}


def delete_sheet(rc):
    """DELETE /api/case/sheets/<sheet_id> — a draft version goes, with its
    "drafted" timeline entry (ERRATA E41). A released version stays as it was
    shared (409); deleting the case removes it. No consent is needed."""
    store = _store(rc)
    try:
        gone = store.delete_sheet(rc.path["sheet_id"])
        case = store.get(gone["case_id"])
    except engine.NotFound as e:
        raise NotFoundE(str(e)) from e
    except engine.TransitionError as e:
        raise _conflict(e)
    head = f"Doctor sheet drafted (v{gone['version']}): "
    for e in entries(rc.user.id, card="case", ref_type="case", ref_id=case["id"], kind="sheet"):
        if e["title"].startswith(head):
            rc.timeline.remove(rc.user.id, card="case", ref_type="case", ref_id=case["id"], kind="sheet",
                               occurred_at=e["occurred_at"], title=e["title"], limit=1)
    store.add_event(case["id"], "sheet_deleted", f"You deleted draft sheet version {gone['version']}.",
                    steps=[8])
    rc.audit("case.sheet_delete", target_type="sheet", target_id=gone["id"],
             meta={"case": case["id"], "version": gone["version"]})
    return {"deleted": gone["id"]}


def get_sheet(rc):
    """GET /api/case/sheets/<sheet_id> — one stored sheet snapshot."""
    try:
        return {"sheet": _store(rc).get_sheet(rc.path["sheet_id"])}
    except engine.NotFound as e:
        raise NotFoundE(str(e)) from e


def sheet_print(rc):
    """GET /api/case/sheets/<sheet_id>/print — printable plain text."""
    try:
        sheet = _store(rc).get_sheet(rc.path["sheet_id"])
    except engine.NotFound as e:
        raise NotFoundE(str(e)) from e
    rc.audit("case.sheet_print", target_type="sheet",
             target_id=sheet["id"])
    from balm.core.web import raw
    stamp = (sheet["released_at"] or sheet["created"])[:10]
    return raw(sheet_mod.text_of(sheet),
               "text/plain; charset=utf-8",
               download_name=f"balm-sheet-{stamp}-v{sheet['version']}.txt")


def release_sheet(rc):
    """POST /api/case/sheets/<sheet_id>/release {confirm: true} — D15.

    Sharing a sheet is a HUMAN act: needs the share_clinician consent, a
    deliberate confirm, a non-halted case. Audited + timeline-emitted; the
    released snapshot is frozen (later edits produce a new version).
    """
    try:
        engine.check_confirm(rc.json().get("confirm"))
    except engine.GateRequired as e:
        # deliberate-gate refusal is a 400 bad request, not a silent release
        from balm.core.web import BadRequest as _BR
        raise _BR(str(e)) from None
    rc.consent.require("share_clinician")
    store = _store(rc)
    try:
        sheet = store.get_sheet(rc.path["sheet_id"])
    except engine.NotFound as e:
        raise NotFoundE(str(e)) from e
    try:
        out = store.release_sheet(rc.path["sheet_id"])
    except engine.NotFound as e:
        raise NotFoundE(str(e)) from e
    except engine.TransitionError as e:
        raise _conflict(e)
    rc.audit("case.sheet_release", target_type="sheet", target_id=out["id"],
             meta={"case": out["case_id"], "version": out["version"]})
    case = _case_or_404(rc, out["case_id"])
    rc.timeline.emit(
        rc.user.id, card="case", kind="released", occurred_at=_now(),
        title=f"Doctor sheet released to care team (v{out['version']}): "
              f"{case['title']}"[:120],
        ref_type="sheet", ref_id=out["id"])
    return {"sheet": out}


def list_sheets(rc):
    """GET /api/case/cases/<id>/sheets — versions, newest first."""
    case = _case_or_404(rc, rc.path["case_id"])
    store = _store(rc)
    sheets = [s for s in store.all_sheets() if s["case_id"] == case["id"]]
    sheets.reverse()
    return {"sheets": sheets, "count": len(sheets)}


# ------------------------------------------------------------ card + E1
def _tile_standing(rc, store: Store) -> list[dict]:
    """The two tile rows that say where the person's case stands: the case
    they changed last that can still move (not halted, not closed), the step
    it is at and the one next thing. [] when there is no such case or its
    standing could not be worked out. Nothing is written."""
    case = next((c for c in store.list() if c["status"] not in ("halted", "closed")), None)
    if case is None:
        return []
    st = _standing_of(rc, store, case)
    if st is None:
        return []
    name = "“" + _cut(case.get("title"), 60) + "”"
    if st["step"] is None:
        return [{"label": "Where it stands", "value": "All nine steps done", "hint": name}]
    rows = [{"label": "Where it stands", "value": f"Step {st['step']} of 9: {st['step_title']}", "hint": name}]
    if st["next"]:
        rows.append({"label": "Next", "value": _cut(st["next"], TILE_NEXT_CHARS)})
    return rows


def card_summary(rc):
    """CardSpec.summary for the home tile (CONTRACT §6 TileData rows). With a
    case that can still move, the tile says where it stands and what is next
    (the runtime's reading; a read, nothing is written); the count of sheets
    shared then moves into the first row's hint, so the tile stays at six rows."""
    store = _store(rc)
    c = store.counts()
    try:
        standing = _tile_standing(rc, store)
    except Exception as exc:  # noqa: BLE001 — the tile still shows its counts
        _log.error("case_tile_standing_failed error=%s", type(exc).__name__)
        standing = []
    shared = c["sheets_released"]
    rows = [
        {"label": "Cases", "value": str(c["total"]),
         "hint": f"{c['active']} active" + (
             f", {shared} sheet{'' if shared == 1 else 's'} shared" if len(standing) > 1 and shared else "")},
        *standing,
        {"label": "Halted", "value": str(c["halted"]),
         "hint": "stopped by you" if c["halted"] else "none"},
        {"label": "Waiting on you", "value": str(c["gate"])},
        *([] if len(standing) > 1 else [
            {"label": "Sheets shared", "value": str(c["sheets_released"]),
             "hint": "released to your care team"}]),
        # the full timestamp: the home page prints it in the reader's own
        # time zone (a cut-off UTC date showed tomorrow's date in the evening)
        {"label": "Last activity",
         "value": c["last_activity"] or "—"},
    ]
    out = {
        "rows": rows,
        "source": "case db",
        "as_of": _now(),
        "stale": False,
        "error": None,
    }
    if c["halted"]:
        out["badge"] = {"text": f"{c['halted']} halted", "tone": "hold"}
    elif c["gate"]:
        out["badge"] = {"text": "waiting on you", "tone": "hold"}
    return out


def account_export(rc) -> dict:
    """ERRATA E1 lane export hook — decrypted files under case/."""
    store = _store(rc)
    cases = store.list()
    steps = {}
    links = {}
    notes = {}
    sheets = []
    state = {}
    history = {}
    for c in cases:
        steps[c["id"]] = store.steps(c["id"])
        links[c["id"]] = store.links(c["id"])
        notes[c["id"]] = store.notes(c["id"])
        state[c["id"]] = store.state(c["id"])
        history[c["id"]] = store.events(c["id"])
    for s in store.all_sheets():
        sheets.append(s)
        s["text"] = sheet_mod.text_of(s).decode("utf-8")
    payload = {
        "cases": cases,
        "steps": steps,
        "links": links,
        "notes": notes,
        "state": state,
        "history": history,
        # every stored sheet whole (ERRATA E41): its lines, the person's own
        # questions and next steps, and when it was released. The plain-text
        # copies below are for reading; this is what the sheet holds.
        "sheets": [{k: s.get(k) for k in ("id", "case_id", "version", "released_at", "created", "payload")}
                   for s in sheets],
    }
    import json as _json
    out = {
        "cases.json": _json.dumps(payload, indent=2).encode("utf-8"),
    }
    for s in sheets:
        out[f"sheet-{s['case_id']}-v{s['version']}.txt"] = s["text"].encode("utf-8")
    return out


LANE = Lane(
    id="case",
    title="Cases",
    card=CardSpec(kind="case", title="Cases", summary=card_summary),
    routes=[
        Route("POST", "cases", create_case),
        Route("GET", "cases", list_cases),
        Route("GET", "cases/{case_id}", get_case),
        Route("PATCH", "cases/{case_id}", update_case),
        Route("DELETE", "cases/{case_id}", delete_case),
        Route("POST", "cases/{case_id}/status", set_status),
        Route("GET", "summary", case_counts),
        Route("POST", "cases/{case_id}/steps/{n}", set_step),
        Route("POST", "cases/{case_id}/steps/{n}/auto", step_auto),
        Route("POST", "cases/{case_id}/records", case_records),
        Route("POST", "cases/{case_id}/plan", approve_plan),
        Route("POST", "cases/{case_id}/reviews", link_review),
        Route("POST", "cases/{case_id}/offers", answer_offer),
        Route("GET", "cases/{case_id}/history", case_history),
        Route("POST", "cases/{case_id}/links", add_link),
        Route("GET", "cases/{case_id}/links", list_links),
        Route("DELETE", "links/{link_id}", delete_link),
        Route("POST", "cases/{case_id}/notes", add_note),
        Route("GET", "cases/{case_id}/notes", list_notes),
        Route("PATCH", "notes/{note_id}", patch_note),
        Route("DELETE", "notes/{note_id}", delete_note),
        Route("POST", "cases/{case_id}/sheet", build_draft),
        Route("GET", "cases/{case_id}/sheets", list_sheets),
        Route("GET", "sheets/{sheet_id}", get_sheet),
        Route("DELETE", "sheets/{sheet_id}", delete_sheet),
        Route("GET", "sheets/{sheet_id}/print", sheet_print),
        Route("POST", "sheets/{sheet_id}/release", release_sheet),
        Route("PATCH", "sheets/{sheet_id}/lines/{line_id}", edit_sheet_line),
        Route("POST", "sheets/{sheet_id}/tighten", tighten_sheet),
    ],
    migrations=engine.MIGRATIONS,
    jobs={},
    export=account_export,
    on_startup=engine.migrate_at_rest,  # H5: seals rows from before, ahead of any request or job
    on_user_delete=user_delete_hook("case_sheets", "case_notes", "case_links",
                                    "case_steps", "case_cases"),
)
