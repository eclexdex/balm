"""balm.lanes.case.runtime — the nine steps, checked against what is in BALM.

A case used to be a list the person ticked by hand. This module gives every
step a definition of done that is read from the person's own cards, so the
case moves by itself:

  1 gather       records are linked, nothing new from the case's period is
                 waiting to be added, and Advocacy lists no record from that
                 period as missing, asked for or refused
  2 plan         the person approved reading exactly the records now linked,
                 for the question the case asks now
  3 swarm        every linked lab report was read in full, every linked
                 imaging study has an AI read the person marked as looked at,
                 and no linked document is still being read
  4 standardize  no lab value in the linked reports, and no entry Records read
                 from a linked document, waits for the person's check
  5 observe      every linked record says something BALM can list, and the
                 trend analysis in Insights is current when lab results are linked
  6 research     a Library reference is linked, or the released review found papers
  7 infer        a Swarm review linked to the case is released, read every
                 linked record, and nothing it read has changed since
  8 prepare      the newest sheet was built from the case as it is now, has at
                 least one question, and is released
  9 watch        steps 1-8 are done and nothing has changed since

`evaluate` is a pure function of the case's own rows and one "world" (what
the other cards hold right now, sources.world). It never writes, never starts
anything and never calls a model, so it runs on every read of a case: a lab
value confirmed in Labs, an image read marked as looked at, a review released,
a requested record received all show the next time the case is read.

What it returns for each step: done, in progress with what is still needed,
or not started; the evidence; where the work is done; and, when something
changed after the step was complete, that it is stale and why. A step the
person marked by hand is theirs: it shows their mark, with what BALM itself
sees beside it. Anything the runtime could do next is an OFFER the person
approves; an offer that needs a consent says which, and is not ready without it.
"""
from __future__ import annotations

from datetime import datetime, timezone

from balm.core.web import local_today

from . import engine
from .sources import HREF, KIND_WORDS, READABLE_KINDS, digest, ref_of

DONE, IN_PROGRESS, NOT_STARTED = "done", "in_progress", "not_started"
STATUS_WORDS = {DONE: "done", IN_PROGRESS: "in progress", NOT_STARTED: "not started"}
# a hand mark (engine.STEP_STATES) as a runtime status
MANUAL_STATUS = {"done": DONE, "active": IN_PROGRESS, "needs": IN_PROGRESS, "todo": NOT_STARTED}
CONSENT_WORDS = {
    "store": "Keep my records in BALM",
    "ai_processing": "Let the built-in AI help read my records",
    "literature": "Search medical literature for my questions",
    "swarm": "Run a Swarm review of my records",
    "share_clinician": "Let a clinician see my shared records",
}
SWARM_MAX_RECORDS = 20   # the Swarm card reads at most this many records in one review
SWARM_QUESTION_MIN = 8   # and wants a question of at least this many characters
LIST_SHOWN = 4           # names spelled out in one sentence before "and N more"
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December")


# ------------------------------------------------------------ small words
def plain_day(iso) -> str:
    """"2026-09-08..." -> "September 8, 2026"; "" when there is no date."""
    text = str(iso or "")
    try:
        y, m, d = int(text[0:4]), int(text[5:7]), int(text[8:10])
        return f"{MONTHS[m - 1]} {d}, {y}"
    except (ValueError, IndexError):
        return ""


def local_day(stamp, tz: str = "UTC") -> str:
    """The calendar day of a stored moment ("2026-11-25T03:30:00+00:00") where
    the person is: stamps are kept in UTC, and a sheet released at 22:30 in
    New York was released that day, not the next (ERRATA E41; the Swarm sheet
    does the same since E32). A bare day ("2026-11-24") stays as it is."""
    text = str(stamp or "")
    if len(text) <= 10:
        return text
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return text[:10]
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return local_today(tz, now=moment)


def plain_moment(stamp, world: dict | None) -> str:
    """plain_day of a stored moment, on the person's own calendar."""
    return plain_day(local_day(stamp, str((world or {}).get("tz") or "UTC")))


def count(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def listed(names: list[str], shown: int = LIST_SHOWN) -> str:
    names = [n for n in names if n]
    if len(names) <= shown:
        return "; ".join(names)
    return "; ".join(names[:shown]) + f"; and {len(names) - shown} more"


def name_of(rec: dict) -> str:
    day = plain_day(rec.get("date"))
    label = rec.get("link_label") or rec.get("label") or KIND_WORDS.get(rec.get("kind"), "Record")
    return f"{label} ({day})" if day else label


NEW_WORDS = {"labs": ("new lab report", "new lab reports"),
             "imaging": ("new imaging study", "new imaging studies"),
             "visit": ("new visit", "new visits"),
             "records": ("new document", "new documents")}


def new_words(recs: list[dict]) -> str:
    """"3 new lab reports" when they are all of one kind, else "3 new records"."""
    kinds = {r.get("kind") for r in recs}
    one, many = (NEW_WORDS.get(next(iter(kinds))) if len(kinds) == 1 else None) or ("new record", "new records")
    return count(len(recs), one, many)


def item(text: str, href: str | None = None, label: str | None = None, **more) -> dict:
    out = {"text": text}
    if href:
        out["href"] = href
        out["label"] = label or "Open"
    out.update(more)
    return out


def question_of(case: dict, state: dict) -> str:
    return (state.get("question") or "").strip() or case.get("title") or ""


# ------------------------------------------------------- reading a record
def read_state(rec: dict, consents: dict | None = None) -> tuple[str, str]:
    """("read" | "pending" | "file", why) for one linked record.

    read     BALM has read it (and, for pictures, the person looked at the read)
    pending  it can be read and has not been, or was read only in part
    file     BALM keeps it as a file and reads no facts from it
    """
    kind = rec.get("kind")
    if kind == "labs":
        status = rec.get("status")
        if status == "done":
            return "read", "read"
        if status in ("needs_review", "degraded"):
            return "pending", "was read only in part; check it in Labs"
        return "pending", "is still being read"
    if kind == "imaging":
        state = rec.get("read_state")
        if state == "reviewed":
            return "read", "has an AI read you marked as looked at"
        if state == "pending_review":
            return "pending", "has an AI read you have not marked as looked at"
        why = "has no AI read yet"
        if consents is not None and not consents.get("ai_processing"):
            why += f" (starting one needs your OK: “{CONSENT_WORDS['ai_processing']}”)"
        return "pending", why
    if kind == "visit":
        return "read", "written by you"
    if kind == "records":
        if rec.get("doc_read") == "reading":
            return "pending", "is still being read"
        if rec.get("doc_read") == "read":
            return "read", "was read in Records"
        if rec.get("sub") == "item" or rec.get("items"):
            return "read", "its entries are in Records"
        return "file", "is kept as a file; BALM has not read facts from it"
    return "file", "is kept as a file; BALM has not read facts from it"


def to_check(rec: dict) -> list[dict]:
    """The lab values of one report that wait for the person's check."""
    return [f for f in rec.get("facts") or [] if f.get("needs_confirm")]


def entries_to_check(rec: dict) -> int:
    """How many entries Records read from a document and still proposes to
    the person (none of them is a record until the person confirms it)."""
    return int(rec.get("to_check") or 0) if rec.get("kind") == "records" else 0


def says_something(rec: dict) -> bool:
    """Can BALM list at least one statement from this record?"""
    kind = rec.get("kind")
    if kind == "labs":
        return bool(rec.get("facts"))
    if kind == "imaging":
        return bool(rec.get("ai_words") or rec.get("notes") or rec.get("has_report"))
    if kind == "visit":
        return bool(rec.get("reason") or rec.get("summary"))
    return True  # a Records document or entry is listed by its name and date


def fact_words(f: dict) -> str:
    bits = [f.get("name") or "A result", f.get("value") or ""]
    if f.get("unit"):
        bits.append(f["unit"])
    return " ".join(b for b in bits if b)


def runs_newest_first(world: dict) -> list[dict]:
    """The Swarm reviews linked to the case, newest first. Two made in the
    same second keep the order they were linked in, the later link first."""
    runs = [r for r in (world.get("runs") or {}).values() if r]
    order = sorted(enumerate(runs), key=lambda p: (p[1].get("created") or "", p[0]), reverse=True)
    return [r for _i, r in order]


def live_run(world: dict) -> dict | None:
    """The review the case goes by: the newest one that is running, held or
    released. A failed or discarded review does not count."""
    return next((r for r in runs_newest_first(world)
                 if r["status"] in ("running", "held", "released")), None)


# ---------------------------------------------------------- case geometry
def linked_records(links: list[dict], world: dict) -> list[dict]:
    """One row per linked record (a Swarm review is not a record), in link order:
    {ref, kind, ref_id, rec | None, step_n, linked_at, label}."""
    out, seen = [], set()
    for link in links:
        if link.get("kind") == "swarm":
            continue
        ref = ref_of(link["kind"], link["ref_id"])
        if ref in seen:
            continue
        seen.add(ref)
        out.append({"ref": ref, "kind": link["kind"], "ref_id": link["ref_id"],
                    "rec": (world.get("linked") or {}).get(ref),
                    "step_n": link.get("step_n"), "linked_at": str(link.get("created") or ""),
                    "label": link.get("label") or ""})
    return out


def link_views(links: list[dict], world: dict) -> dict:
    """Every link of the case as a person reads it, by the link's own id:
    {title, kind_words, date, linked_on, found, href}. `title` is the name the
    person gave the link, else the record's own name (a review: its question);
    `date` the day of the record itself ("" when it has none: a stored file, a
    Library reference); `linked_on` the day it was linked; `found` whether the
    thing it points at is still there. Never the id of what it points at: the
    page shows a title, a kind and a day."""
    out: dict = {}
    for link in links:
        kind, ref_id = str(link.get("kind") or ""), str(link.get("ref_id") or "")
        own = " ".join(str(link.get("label") or "").split())
        if own == ref_id:
            own = ""                       # an id typed in as the name is not a name
        words, date, href = KIND_WORDS.get(kind, "Record"), "", HREF.get(kind, "")
        if kind == "swarm":
            run = (world.get("runs") or {}).get(ref_id)
            found = run is not None
            title = own or " ".join(str((run or {}).get("question") or "").split())
            date = str((run or {}).get("released_at") or (run or {}).get("created") or "")[:10]
        else:
            rec = (world.get("linked") or {}).get(ref_of(kind, ref_id))
            found = rec is not None
            title = own
            if rec is not None:
                view = _rec_view(rec)
                title = own or view["label"]
                words, href = view["kind_words"], view["href"] or href
                date = view["date"] if kind in READABLE_KINDS else ""
        if not title or title == ref_id:
            title = words
        out[str(link.get("id"))] = {
            "title": title if len(title) <= 160 else title[:159].rstrip() + "…",
            "kind_words": words, "date": date,
            "linked_on": str(link.get("created") or "")[:10], "found": found, "href": href}
    return out


def period_of(case: dict, state: dict, rows: list[dict]) -> dict:
    """The stretch of time the case covers: from the day the person set, else
    the earliest date among its linked records, else the day it was opened."""
    if state.get("period_from"):
        return {"from": state["period_from"], "set_by": "you"}
    days = sorted(r["rec"]["date"] for r in rows if r["rec"] and r["rec"].get("date"))
    return {"from": days[0] if days else str(case.get("created") or "")[:10], "set_by": "balm"}


def in_period(day: str, period: dict) -> bool:
    return not day or not period.get("from") or day >= period["from"]


def new_records(case: dict, state: dict, world: dict, period: dict) -> tuple[list[dict], list[dict]]:
    """(new, older): records in BALM that the case does not link and the person
    has not set aside. `new` arrived after the case was last dealt with and are
    dated in its period; they are what the runtime asks about."""
    ignored = set(state.get("ignored") or [])
    since = state.get("reviewed_at") or str(case.get("created") or "")
    new, older = [], []
    for rec in world.get("others") or []:
        if rec["ref"] in ignored:
            continue
        fresh = bool(rec.get("added")) and rec["added"] > since and in_period(rec.get("date") or "", period)
        (new if fresh else older).append(rec)
    return new, older


# ------------------------------------------------------------ the checks
def _result(status: str, needs=None, evidence=None, stale=None) -> dict:
    return {"status": status, "needs": needs or [], "evidence": evidence or [],
            "stale": stale or []}


def _card_note(world: dict, card: str, what: str) -> dict | None:
    state = (world.get("cards") or {}).get(card)
    if state == "off":
        return item(f"BALM could not check {what}: the card that holds it is not on this server.")
    if state == "unavailable":
        return item(f"BALM could not check {what} just now: that card could not be read.")
    return None


def check_gather(ctx) -> dict:
    rows, world, period = ctx["rows"], ctx["world"], ctx["period"]
    found = [r for r in rows if r["rec"]]
    lost = [r for r in rows if not r["rec"]]
    if not rows:
        return _result(NOT_STARTED, needs=[item("Add the records this case is about.", action="pick")])
    needs, evidence, stale = [], [], []
    days = sorted(r["rec"]["date"] for r in found if r["rec"].get("date"))
    span = (f", dated {plain_day(days[0])}" + (f" to {plain_day(days[-1])}" if days[-1] != days[0] else "")
            if days else "")
    evidence.append(item(f"{count(len(found), 'record')} linked{span}: "
                         + listed([name_of(r['rec']) for r in found]) + "."))
    for r in lost:
        why = _card_note(world, r["kind"], "it")
        needs.append(item(f"A linked {KIND_WORDS.get(r['kind'], 'record').lower()} "
                          + (f"(“{r['label']}”) " if r["label"] else "")
                          + ("could not be opened." if why else
                             "is no longer in BALM. Unlink it, or add it again."),
                          HREF.get(r["kind"]), "Open its card"))
    if ctx["new"]:
        text = (f"{count(len(ctx['new']), 'new record')} from this case's period "
                f"{'is' if len(ctx['new']) == 1 else 'are'} not in the case yet: "
                + listed([name_of(r) for r in ctx["new"]]) + ".")
        needs.append(item(text, action="add_records"))
        stale.append(text)
    gaps = world.get("gaps")
    if gaps is None:
        note = _card_note(world, "advocacy", "for missing records")
        if note:
            evidence.append(note)
    else:
        open_gaps = [g for g in gaps.get("gaps") or [] if in_period(g.get("date") or "", period)]
        for g in open_gaps:
            who = f" ({g['holder']})" if g.get("holder") else ""
            if g["status"] == "requested":
                when = f", asked for on {plain_day(g['sent_on'])}" if g.get("sent_on") else ""
                due = f"; an answer is due by {plain_day(g['due_on'])}" if g.get("due_on") else ""
                text = f"Waiting for: {g['what']}{who}{when}{due}."
            elif g["status"] == "refused":
                text = f"Refused: {g['what']}{who}. See what you can do next in Advocacy."
            else:
                text = f"Looks missing: {g['what']}{who}. Ask for it, or set it aside, in Advocacy."
            needs.append(item(text, HREF["advocacy"], "Open Advocacy"))
        set_aside = [g for g in gaps.get("dismissed") or [] if in_period(g.get("date") or "", period)]
        received = [g for g in gaps.get("received") or [] if in_period(g.get("date") or "", period)]
        if not open_gaps:
            evidence.append(item(f"Advocacy lists no missing record from {plain_day(period['from'])} on."))
        if set_aside:
            evidence.append(item(f"{count(len(set_aside), 'missing record')} set aside by you in Advocacy."))
        if received:
            evidence.append(item(f"{count(len(received), 'requested record')} received."))
    return _result(IN_PROGRESS if needs else DONE, needs, evidence, stale)


def check_plan(ctx) -> dict:
    readable, state = ctx["readable"], ctx["state"]
    if not readable:
        return _result(NOT_STARTED, needs=[item("Nothing to plan until records are linked.")])
    refs = sorted(r["ref"] for r in readable)
    lines = [item(f"{name_of(r['rec'])}: {_reader(r['rec'])}") for r in
             sorted(readable, key=lambda r: r["rec"].get("date") or "")]
    plan = state.get("plan") if isinstance(state.get("plan"), dict) else None
    if plan is None:
        return _result(IN_PROGRESS, needs=[item(
            f"Approve the plan: {count(len(refs), 'record')} will be read for your question, "
            f"“{ctx['question']}”.", action="approve_plan")], evidence=lines)
    approved = set(plan.get("refs") or [])
    added, gone = [r for r in refs if r not in approved], [r for r in approved if r not in refs]
    why = []
    if added:
        why.append(f"{count(len(added), 'record')} {'was' if len(added) == 1 else 'were'} added "
                   "after you approved the plan.")
    if gone:
        why.append(f"{count(len(gone), 'record')} {'was' if len(gone) == 1 else 'were'} taken out "
                   "after you approved the plan.")
    if (plan.get("question") or "") != ctx["question"]:
        why.append("The question changed after you approved the plan.")
    if why:
        return _result(IN_PROGRESS, needs=[item(
            f"Approve the plan again: it now covers {count(len(refs), 'record')}.",
            action="approve_plan")], evidence=lines, stale=why)
    head = item(f"You approved reading {count(len(refs), 'record')} on "
                f"{plain_moment(plan.get('approved_at'), ctx['world'])} for: “{ctx['question']}”.")
    return _result(DONE, evidence=[head] + lines)


def _reader(rec: dict) -> str:
    if rec.get("kind") == "visit" and rec.get("from_document"):
        return "a visit Records made from a document, read as written"
    return {"labs": "read by the lab reader, values double-checked",
            "imaging": "read by the image reader; you mark the read as looked at",
            "visit": "your own visit note, read as written",
            "records": "read from Records"}.get(rec.get("kind"), "kept as a file")


def check_read(ctx) -> dict:
    readable, consents = ctx["readable"], ctx["world"].get("consents") or {}
    if not readable:
        return _result(NOT_STARTED, needs=[item("Nothing to read until records are linked.")])
    needs, evidence, stale, n_read = [], [], [], 0
    for r in readable:
        state, why = read_state(r["rec"], consents)
        if state == "read":
            n_read += 1
        elif state == "pending":
            text = f"{name_of(r['rec'])} {why}."
            needs.append(item(text, r["rec"].get("href"), "Open " + _card_name(r["kind"])))
            if _after(r, ctx["anchor"]):
                stale.append(f"{name_of(r['rec'])} came in after your last sheet and is not read yet.")
        else:
            evidence.append(item(f"{name_of(r['rec'])} {why}."))
    evidence.insert(0, item(f"{n_read} of {len(readable)} linked records are read."))
    return _result(IN_PROGRESS if needs else DONE, needs, evidence, stale)


def _card_name(kind: str) -> str:
    return {"labs": "Labs", "imaging": "Imaging", "records": "Records", "visit": "Visits"}.get(kind, "its card")


def _after(row: dict, anchor: str) -> bool:
    """Did this record come into the case, or change, after the last released sheet?"""
    if not anchor:
        return False
    rec = row["rec"] or {}
    return (row.get("linked_at") or "") > anchor or (rec.get("changed") or "") > anchor


def check_standardize(ctx) -> dict:
    readable = ctx["readable"]
    if not readable:
        return _result(NOT_STARTED, needs=[item("Nothing to check until records are linked.")])
    labs = [r for r in readable if r["kind"] == "labs"]
    waiting, checked, stale = [], 0, []
    for r in labs:
        pending = to_check(r["rec"])
        waiting += [(r, f) for f in pending]
        checked += sum(1 for f in r["rec"].get("facts") or []
                       if f.get("confirm_status") in ("confirmed", "corrected"))
        if pending and _after(r, ctx["anchor"]):
            stale.append(f"{name_of(r['rec'])} has values to check that came in after your last sheet.")
    evidence, needs = [], []
    if checked:
        evidence.append(item(f"{count(checked, 'lab value')} confirmed or corrected by you."))
    if waiting:
        names = listed([f"{fact_words(f)} ({name_of(r['rec'])})" for r, f in waiting])
        needs.append(item(
            f"{count(len(waiting), 'lab value')} {'needs' if len(waiting) == 1 else 'need'} your check: {names}.",
            HREF["labs"], "Open Labs"))
    proposed = [(r, entries_to_check(r["rec"])) for r in readable if entries_to_check(r["rec"])]
    for r, n in proposed:
        needs.append(item(
            f"{count(n, 'entry', 'entries')} BALM read from {name_of(r['rec'])} "
            f"{'waits' if n == 1 else 'wait'} for your check in Records.", HREF["records"], "Open Records"))
        if _after(r, ctx["anchor"]):
            stale.append(f"{name_of(r['rec'])} has entries to check that came in after your last sheet.")
    if needs:
        return _result(IN_PROGRESS, needs=needs, evidence=evidence, stale=stale)
    evidence.append(item("No lab value in this case is waiting for your check."
                         if labs else "This case links no lab results, so there is nothing to check."))
    return _result(DONE, evidence=evidence)


def check_observe(ctx) -> dict:
    readable, world = ctx["readable"], ctx["world"]
    if not readable:
        return _result(NOT_STARTED, needs=[item("Nothing to list until records are linked.")])
    needs, evidence, stale = [], [], []
    silent = [r for r in readable if not says_something(r["rec"])]
    for r in silent:
        why = {"labs": "no result could be read from it",
               "imaging": "it has no read you looked at, no note and no checked report",
               "visit": "the visit has no reason or summary written"}.get(r["kind"], "nothing is written in it")
        needs.append(item(f"BALM cannot say what {name_of(r['rec'])} shows yet: {why}.",
                          r["rec"].get("href"), "Open " + _card_name(r["kind"])))
        if _after(r, ctx["anchor"]):
            stale.append(f"{name_of(r['rec'])} came in after your last sheet.")
    n_facts = sum(len(r["rec"].get("facts") or []) for r in readable)
    evidence.append(item(f"{len(readable) - len(silent)} of {len(readable)} linked records say "
                         "something BALM can list" + (f", with {count(n_facts, 'lab result')}" if n_facts else "")
                         + ". The list is on the sheet below, each line with its source."))
    if any(r["kind"] == "labs" for r in readable):
        insights = world.get("insights")
        if insights is None:
            note = _card_note(world, "insights", "the trend analysis")
            if note:
                evidence.append(note)
        elif not insights.get("has_run"):
            needs.append(item("Run the trend analysis in Insights: it has not been run on your lab results.",
                              HREF["insights"], "Open Insights"))
        elif insights.get("stale"):
            text = "Run the trend analysis in Insights again: your records changed since the last one."
            needs.append(item(text, HREF["insights"], "Open Insights"))
            if ctx["anchor"]:
                stale.append("Your lab values changed after the last trend analysis.")
        else:
            evidence.append(item("The trend analysis in Insights is up to date."))
    return _result(IN_PROGRESS if needs else DONE, needs, evidence, stale)


def check_research(ctx) -> dict:
    refs = [l for l in ctx["links"] if l.get("kind") == "library"]
    run = ctx["run"]
    if refs:
        return _result(DONE, evidence=[item(f"{count(len(refs), 'Library reference')} linked to this case.")])
    if run and run["status"] == "released" and run.get("n_papers"):
        return _result(DONE, evidence=[item(
            f"The review you released found {count(run['n_papers'], 'paper')}.", HREF["swarm"], "Open Swarm review")])
    if not ctx["rows"]:
        return _result(NOT_STARTED, needs=[item("Nothing to look up until records are linked.")])
    consents = ctx["world"].get("consents") or {}
    text = "Look up what studies say in the Library, then link what you saved to this case."
    if not consents.get("literature"):
        text += f" Searching needs your OK: “{CONSENT_WORDS['literature']}”."
    needs = [item(text, HREF["library"], "Open Library")]
    if run and run["status"] in ("running", "held") and run.get("n_papers"):
        return _result(IN_PROGRESS, needs=needs, evidence=[item(
            f"The review that is not released yet found {count(run['n_papers'], 'paper')}.")])
    return _result(NOT_STARTED, needs=needs)


def review_gaps(run: dict, readable: list[dict], world: dict) -> list[str]:
    """Why a released review no longer covers the case, in plain words."""
    read = {ref_of(r.get("card", ""), r.get("ref_id", "")) for r in run.get("records") or []}
    event_of = {ref_of(r.get("card", ""), r.get("ref_id", "")): r.get("id") for r in run.get("records") or []}
    why = []
    left_out = [r for r in readable if r["ref"] not in read]
    if left_out:
        why.append(f"{count(len(left_out), 'record')} in this case "
                   f"{'was' if len(left_out) == 1 else 'were'} not part of the review: "
                   + listed([name_of(r['rec']) for r in left_out]) + ".")
    for r in readable:
        if r["ref"] not in read:
            continue
        rec = r["rec"]
        skipped = (run.get("not_read") or {}).get(str(event_of.get(r["ref"])))
        if r["kind"] == "imaging" and skipped == "not_reviewed" and rec.get("read_state") == "reviewed":
            why.append(f"You marked the AI read of {name_of(rec)} as looked at after the review, "
                       "so the review did not use it.")
        elif r["kind"] == "labs" and any((f.get("updated") or "") > run["created"]
                                         and f.get("confirm_status") in ("confirmed", "corrected")
                                         for f in rec.get("facts") or []):
            why.append(f"A lab value in {name_of(rec)} was confirmed or corrected after the review.")
        elif r["kind"] in ("visit", "records") and (rec.get("changed") or "") > run["created"]:
            why.append(f"{name_of(rec)} changed after the review.")
    return why


def check_infer(ctx) -> dict:
    run, readable = ctx["run"], ctx["readable"]
    start = item("Start a Swarm review of this case's records.", action="start_review")
    if run is None:
        if not readable:
            return _result(NOT_STARTED, needs=[item("Nothing to review until records are linked.")])
        needs = [start]
        if ctx["failed_run"]:
            needs.insert(0, item("The last review did not finish. Start a new one."))
        return _result(NOT_STARTED, needs=needs)
    when = plain_moment(run.get("created"), ctx["world"])
    if run["status"] == "running":
        return _result(IN_PROGRESS, needs=[item(
            f"The review started on {when} is still running. It takes about 20 to 45 minutes.",
            HREF["swarm"], "Open Swarm review")])
    if run["status"] == "held":
        return _result(IN_PROGRESS, needs=[item(
            f"The review from {when} is finished and held for you. Read it, then release it in the "
            "Swarm card.", HREF["swarm"], "Open Swarm review")])
    why = review_gaps(run, readable, ctx["world"])
    evidence = [item(f"You released the review on {plain_moment(run.get('released_at'), ctx['world'])}. "
                     f"It read {count(len(run.get('records') or []), 'record')}.",
                     HREF["swarm"], "Open Swarm review")]
    if why:
        return _result(IN_PROGRESS, needs=[item(
            "Run the review again with the records as they are now.", action="start_review")],
            evidence=evidence, stale=why)
    return _result(DONE, evidence=evidence)


def check_prepare(ctx) -> dict:
    sheet, changes = ctx["sheet"], ctx["sheet_changes"]
    if sheet is None:
        if not ctx["rows"] and not ctx["notes_on_sheet"]:
            return _result(NOT_STARTED, needs=[item("Nothing to put on a sheet until records are linked.")])
        return _result(NOT_STARTED, needs=[item(
            "Build the doctor sheet. BALM writes it from this case; you add your questions.",
            action="refresh_sheet")])
    payload = sheet.get("payload") or {}
    needs, stale = [], []
    version = sheet.get("version")
    evidence = [item(f"Sheet version {version}, "
                     + (f"released on {plain_moment(sheet.get('released_at'), ctx['world'])}."
                        if sheet.get("released_at")
                        else f"a draft from {plain_moment(sheet.get('created'), ctx['world'])}."))]
    if changes is None:
        stale.append("This sheet was typed by hand, before BALM could write it from your records.")
    else:
        stale.extend(changes)
    if stale:
        needs.append(item("Refresh the sheet so it shows the case as it is now.", action="refresh_sheet"))
    n_q = len(payload.get("questions") or [])
    if n_q:
        evidence.append(item(f"{count(n_q, 'question')} for the doctor on it."))
    else:
        needs.append(item("Add at least one question for the doctor to the sheet.", action="questions"))
    if not sheet.get("released_at") and not stale and n_q:
        needs.append(item("Release the sheet when you are ready to share it.", action="release_sheet"))
    return _result(IN_PROGRESS if needs else DONE, needs, evidence, stale)


def check_watch(ctx, earlier: list[dict]) -> dict:
    """Step 9 has no work of its own: it is done while steps 1-8 are done and
    nothing has changed, and in progress once a released sheet is out of date."""
    changed = []
    for step in earlier:
        for why in step["balm"]["stale"]:
            if why not in changed:
                changed.append(why)
    if not ctx["anchor"]:
        return _result(NOT_STARTED, needs=[item(
            "Watching starts once your doctor sheet is released. Until then the steps above "
            "show what is left.")])
    since = plain_moment(ctx["anchor"], ctx["world"])
    evidence = [item("BALM checks this case against your cards every time you open it.",
                     HREF["watch"], "Open Care watch")]
    if changed:
        return _result(IN_PROGRESS, needs=[item(f"Since the sheet you released on {since}: " + " ".join(changed))],
                       evidence=evidence, stale=changed)
    if all(step["status"] == DONE for step in earlier):
        return _result(DONE, evidence=[item(f"Nothing has changed since the sheet you released on {since}.")]
                       + evidence)
    return _result(IN_PROGRESS, needs=[item("Finish the steps above; nothing new has arrived.")],
                   evidence=evidence)


CHECKS = {1: check_gather, 2: check_plan, 3: check_read, 4: check_standardize,
          5: check_observe, 6: check_research, 7: check_infer, 8: check_prepare}

# Where each step's work is done (label, href). Step 8 is the sheet on the case page.
WHERE = {
    1: (("Records", "/app/records"), ("Imaging", "/app/imaging"), ("Labs", "/app/labs"),
        ("Advocacy", "/app/advocacy")),
    2: (),
    3: (("Imaging", "/app/imaging"), ("Labs", "/app/labs")),
    4: (("Labs", "/app/labs"),),
    5: (("Insights", "/app/insights"),),
    6: (("Library", "/app/library"),),
    7: (("Swarm review", "/app/swarm"),),
    8: (),
    9: (("Care watch", "/app/watch"),),
}


# ---------------------------------------------------------------- offers
def _offer(kind: str, step: int, title: str, body: str, action: dict, *,
           steps: list[int], consents: dict | None = None, needs: tuple = ()) -> dict:
    asked = [{"scope": s, "name": CONSENT_WORDS.get(s, s), "allowed": bool((consents or {}).get(s))}
             for s in needs]
    return {"id": f"{kind}-{digest(action)}", "kind": kind, "step": step, "title": title,
            "body": body, "action": action, "steps": steps, "consents": asked,
            "ready": all(c["allowed"] for c in asked)}


def review_request(ctx) -> dict:
    """What a new review would be started with: the case's question and the
    timeline event of every linked record that the Swarm's record picker
    offers (the Swarm card's own inputs).

    Which records those are, and what a review would read in them, is the
    Swarm's decision, asked at this moment (world["picker"], sources.Picker):
    `records` are the events it offers, `read` how many of them a review would
    read, and `not_read` the linked records it would not read, each with why
    in the Swarm's own words. A case never works this out itself, so its offer
    and the picker cannot disagree. Without a picker to ask (a world made by
    hand, or the Swarm not answering) every linked record on the timeline is
    taken as read, as before there was one. `left_out`: the linked records
    with no timeline entry."""
    picker = ctx["world"].get("picker")
    said = picker() if callable(picker) else None
    events, unlisted, not_read = [], [], []      # events: (event id, would it be read)
    for r in sorted(ctx["readable"], key=lambda r: r["rec"].get("date") or "", reverse=True):
        eid = (ctx["world"].get("event_ids") or {}).get(r["ref"])
        if not eid:
            unlisted.append(name_of(r["rec"]))
            continue
        verdict = (said or {}).get(r["ref"]) if said is not None else None
        if verdict is None:
            events.append((str(eid), True))
            continue
        if verdict["offered"]:
            events.append((str(eid), bool(verdict["read"])))
        if not verdict["offered"] or not verdict["read"]:
            not_read.append({"name": name_of(r["rec"]), "why": str(verdict.get("why") or "")})
    question = ctx["question"]
    if len(question) < SWARM_QUESTION_MIN:
        question = f"What do the records in this case show about: {question}?"
    started = events[:SWARM_MAX_RECORDS]
    return {"type": "start_review", "question": question[:engine.CASE_QUESTION_MAX],
            "records": [eid for eid, _ in started],
            "read": sum(1 for _, read in started if read), "not_read": not_read,
            "left_out": unlisted, "over": max(0, len(events) - SWARM_MAX_RECORDS)}


def offers(ctx, steps: list[dict]) -> list[dict]:
    """What BALM could do next, for the person to approve. One per stale or
    waiting step, in step order; nothing here has been started."""
    out = []
    consents = ctx["world"].get("consents") or {}
    by = {s["n"]: s for s in steps}

    def waiting(n: int, action: str) -> bool:
        s = by[n]
        return s["by"] == "balm" and any(x.get("action") == action for x in s["needs"])

    if waiting(1, "add_records"):
        new = ctx["new"]
        refs = [r["ref"] for r in new]
        out.append(_offer(
            "add_records", 1,
            f"{new_words(new)} since this case was last reviewed: add "
            f"{'it' if len(new) == 1 else 'them'} to the case?",
            listed([name_of(r) for r in new], 8) + ". Adding them marks the plan, the review and "
            "the sheet as out of date; nothing is re-run until you say so.",
            {"type": "add_records", "refs": refs}, steps=[1, 2, 3, 4, 5, 7, 8]))
    if waiting(2, "approve_plan"):
        refs = sorted(r["ref"] for r in ctx["readable"])
        stale = bool(by[2]["stale"])
        out.append(_offer(
            "approve_plan", 2,
            ("The reading plan changed: approve it again?" if stale else "Approve the reading plan?"),
            f"{count(len(refs), 'record')} will be read for your question, “{ctx['question']}”: "
            + listed([name_of(r['rec']) for r in ctx["readable"]], 8) + ".",
            {"type": "approve_plan", "refs": refs, "question": ctx["question"]}, steps=[2]))
    if waiting(7, "start_review"):
        request = review_request(ctx)
        stale = bool(by[7]["stale"])
        body = (" ".join(by[7]["stale"]) + " " if stale else "") + (
            f"A new Swarm review would read {count(request['read'], 'record')} for: "
            f"“{request['question']}”. It takes about 20 to 45 minutes and is held until you release it.")
        if request["not_read"]:
            # which, and why: the Swarm's record picker's own answer and words
            body += (f" It would not read {count(len(request['not_read']), 'record')} of this case: "
                     + listed([f"{x['name']}: {x['why']}" if x["why"] else x["name"]
                               for x in request["not_read"]]) + ".")
        if request["over"]:
            body += f" One review reads at most {SWARM_MAX_RECORDS} records, so the {request['over']} oldest are left out."
        if request["left_out"]:
            body += " Not on your timeline, so left out: " + listed(request["left_out"]) + "."
        if request["records"]:
            out.append(_offer(
                "start_review", 7,
                ("Re-run the review with the records as they are now?" if stale else "Start the review?"),
                body, request, steps=[7], consents=consents, needs=("swarm", "ai_processing")))
    if waiting(8, "refresh_sheet"):
        stale = by[8]["stale"]
        out.append(_offer(
            "refresh_sheet", 8,
            ("The sheet is out of date: refresh it?" if stale else "Build the doctor sheet?"),
            (" ".join(stale) + " " if stale else "") +
            "BALM writes a new version from the case as it is now. Your questions and the lines "
            "you edited are kept. The version you released stays as it was.",
            {"type": "refresh_sheet", "from": ctx["sheet"]["id"] if ctx["sheet"] else ""}, steps=[8]))
    dismissed = ctx["state"].get("dismissed") or {}
    for offer in out:
        offer["set_aside"] = offer["id"] in dismissed
    return out


# -------------------------------------------------------------- evaluate
def evaluate(case: dict, steps: list[dict], links: list[dict], notes: list[dict],
             sheet: dict | None, state: dict, world: dict, *,
             released_at: str = "", sheet_changes: list[str] | None = None) -> dict:
    """The case as it stands. `sheet` is its newest sheet (or None),
    `released_at` when its newest released sheet was released, and
    `sheet_changes` what differs between the newest sheet and the case now
    (sheet.changes; None for a sheet typed before the runtime existed)."""
    rows = linked_records(links, world)
    period = period_of(case, state, rows)
    new, older = new_records(case, state, world, period)
    readable = [r for r in rows if r["rec"] and r["kind"] in READABLE_KINDS]
    runs = runs_newest_first(world)
    live = live_run(world)
    ctx = {
        "case": case, "links": links, "rows": rows, "readable": readable, "world": world,
        "state": state, "period": period, "new": new, "question": question_of(case, state),
        "run": live, "failed_run": bool(runs) and live is None and runs[0]["status"] == "failed",
        "sheet": sheet, "sheet_changes": sheet_changes, "anchor": released_at or "",
        "notes_on_sheet": [n for n in notes if n.get("on_sheet")],
    }
    stored = {s["n"]: s for s in steps}
    out_steps = []
    for spec in engine.STEPS:
        n = spec["n"]
        balm = CHECKS[n](ctx) if n in CHECKS else check_watch(ctx, out_steps)
        row = stored.get(n) or {"state": "todo", "note": "", "manual": False, "updated": None}
        manual = bool(row.get("manual", row.get("state", "todo") != "todo"))
        status = MANUAL_STATUS.get(row.get("state"), NOT_STARTED) if manual else balm["status"]
        out_steps.append({
            "n": n, "key": spec["key"], "title": spec["title"], "short": spec["short"],
            "status": status, "by": "you" if manual else "balm",
            "marked": row.get("state") if manual else None,
            "waiting_on_you": manual and row.get("state") == "needs",
            "needs": [] if manual and status == DONE else balm["needs"],
            "evidence": balm["evidence"], "stale": [] if manual else balm["stale"],
            "balm": balm, "note": row.get("note") or "", "updated": row.get("updated"),
            "where": [{"label": label, "href": href} for label, href in WHERE[n]],
        })
    current = next((s["n"] for s in out_steps if s["status"] != DONE), engine.STEP_N_MAX)
    frozen = case.get("status") in ("halted", "closed")
    todo = [] if frozen else offers(ctx, out_steps)
    return {
        "question": ctx["question"],
        "question_set": bool((state.get("question") or "").strip()),
        "period": period,
        "steps": out_steps,
        "current_step": current,
        "standing": standing(case, out_steps, current, sheet),
        "next": None if frozen else next_thing(out_steps, current, todo),
        "offers": todo,
        "changes": changes_since(ctx, out_steps),
        # every link in plain words, by link id (the step panels list them)
        "links": link_views(links, world),
        "records": {
            "linked": [_row_view(r) for r in rows],
            "new": [_rec_view(r) for r in new],
            "others": [_rec_view(r) for r in older],
        },
        "cards": world.get("cards") or {},
        # released Swarm reviews of the person's own that could be added to this case
        "reviews": [] if frozen else [dict(r) for r in world.get("reviews") or []],
    }


def _rec_view(rec: dict) -> dict:
    return {"ref": rec["ref"], "kind": rec["kind"], "ref_id": rec["ref_id"],
            "label": rec.get("label") or "", "date": rec.get("date") or "",
            "added": rec.get("added") or "", "href": rec.get("href") or "",
            "kind_words": ("Record entry" if rec.get("sub") == "item"
                           else KIND_WORDS.get(rec["kind"], "Record"))}


def _row_view(row: dict) -> dict:
    rec = row["rec"]
    if rec is None:
        return {"ref": row["ref"], "kind": row["kind"], "ref_id": row["ref_id"],
                "label": row["label"], "date": "", "found": False,
                "kind_words": KIND_WORDS.get(row["kind"], "Record"), "href": HREF.get(row["kind"], "")}
    out = _rec_view(rec)
    out.update({"found": True, "label": rec.get("link_label") or rec.get("label") or row["label"]})
    return out


def standing(case: dict, steps: list[dict], current: int, sheet: dict | None) -> dict:
    """Where the case stands, in one headline and one sentence."""
    done = sum(1 for s in steps if s["status"] == DONE)
    stale = [s for s in steps if s["stale"]]
    status = case.get("status")
    if status == "closed":
        return {"headline": "This case is closed.", "done": done,
                "detail": "It stays as an honest record; nothing in it can change."}
    if status == "halted":
        return {"headline": "This case is halted.", "done": done,
                "detail": "Nothing can be added, changed or shared until you resume it."}
    if done == len(steps):
        version = f" (version {sheet['version']})" if sheet else ""
        return {"headline": "This case is up to date.", "done": done,
                "detail": f"All nine steps are done and your doctor sheet{version} is released."}
    spec = steps[current - 1]
    detail = f"{done} of 9 steps are done. Now at step {current}: {spec['title']}."
    if stale:
        nums = [str(s["n"]) for s in stale]
        which = (f"step {nums[0]} needs" if len(nums) == 1
                 else "steps " + ", ".join(nums[:-1]) + f" and {nums[-1]} need")
        detail += f" New since your last sheet: {which} another look."
    return {"headline": ("Something changed in this case." if stale
                         else f"Step {current} of 9: {spec['short']}."),
            "done": done, "detail": detail}


def next_thing(steps: list[dict], current: int, todo: list[dict]) -> dict | None:
    """The one next thing to do: the first need of the first step not done."""
    step = steps[current - 1]
    if step["status"] == DONE:
        return None
    offer = next((o for o in todo if o["step"] == current), None)
    need = step["needs"][0] if step["needs"] else None
    if step["by"] == "you":
        return {"step": current, "text": ("You marked this step as waiting on a person. "
                                          if step["waiting_on_you"] else "You are moving this step yourself. ")
                + "Mark it done when it is, or hand it back to BALM.", "offer": None,
                "href": None, "label": None, "action": "step"}
    if need is None:
        return {"step": current, "text": f"Step {current}: {step['title']}.", "offer": None,
                "href": None, "label": None, "action": "step"}
    return {"step": current, "text": need["text"], "offer": offer["id"] if offer else None,
            "href": need.get("href"), "label": need.get("label"), "action": need.get("action") or "step"}


def changes_since(ctx, steps: list[dict]) -> list[dict]:
    """What is new and not dealt with yet, each with the steps it touches."""
    out = []
    for rec in ctx["new"]:
        out.append({"text": f"New in BALM, not in this case yet: {name_of(rec)}.",
                    "at": rec.get("added") or "", "steps": [1]})
    seen = set()
    for s in steps:
        for why in s["stale"]:
            if why in seen or s["n"] in (1, 9):
                continue
            seen.add(why)
            out.append({"text": why, "at": "", "steps": [s["n"]]})
    return out
