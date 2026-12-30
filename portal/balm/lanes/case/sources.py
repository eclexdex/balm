"""balm.lanes.case.sources — what the other cards hold, for the case runtime.

Read-only. Each card is read through its own store functions, the way its own
page reads it (the Advocacy card's sources module set the pattern). Nothing
here writes, nothing here calls a model, and no other card's file is edited:

  labs      engine.store.list_reports / facts_for_report
  imaging   engine.store.list_studies / study_summary / study_detail
  records   engine.Store.list_documents / get_document / list / get (a document
            carries what Records understood when it read it, and how many of
            the entries it proposes still wait for the person)
  visit     engine.Store.list
  meds      engine.Store.list("active")
  swarm     engine.store.get (a run linked to the case); engine.run.readable_events
            (what its record picker offers and would read: see Picker)
  advocacy  sources.collect + gaps.find_gaps + engine.merge_gaps (its gap report)
  insights  engine.fetch_sources / input_hash / Store.latest_run
  core      timeline.list (the event ids a Swarm review is started with),
            consent.get_all

`world(rc, links, today)` returns one plain dictionary, the only thing the
runtime (runtime.py) and the sheet (sheet.py) read, so both are pure functions
of it and are tested on hand-made worlds. (Its one entry that is not plain
data is `picker`, a function the runtime asks only when it words the offer to
start a review; a hand-made world gives a function of its own, or none.) A
card this server does not run is
"off"; one that fails to read is "unavailable" and counts as empty, so one
broken card never takes the case page down and the page can say which card it
could not read.
"""
from __future__ import annotations

import hashlib
import json
import re

OK, OFF, UNAVAILABLE = "ok", "off", "unavailable"
_OPEN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:\-]{0,79}")   # what a card page accepts after "#open=<type>:"
CARDS = ("labs", "imaging", "records", "visit", "meds", "swarm", "advocacy", "insights")

# Where each kind of record lives (the link the page offers beside it).
HREF = {
    "labs": "/app/labs", "imaging": "/app/imaging", "records": "/app/records",
    "visit": "/app/visit", "swarm": "/app/swarm", "library": "/app/library",
    "genomics": "/app/genomics", "meds": "/app/meds", "advocacy": "/app/advocacy",
    "insights": "/app/insights", "watch": "/app/watch", "blob": "/app/records",
}
# What each card calls a record in a link that opens it: "/app/labs#open=report:<id>"
# (the same words the Ask card's sources use; the card page opens or scrolls to
# that record when it loads, static/shell/router.mjs openTarget).
OPEN_TYPE = {"labs": "report", "imaging": "study", "visit": "visit"}


def open_href(kind: str, ref_id: str, sub: str = "") -> str:
    """The link that opens one record in its own card: the card's page plus
    "#open=<type>:<id>". A kind with no such target is the card's page alone."""
    base = HREF.get(kind, "")
    open_type = sub if kind == "records" and sub in ("document", "item") else OPEN_TYPE.get(kind, "")
    ref_id = str(ref_id or "")
    if not base or not open_type or not _OPEN_ID.fullmatch(ref_id):
        return base
    return f"{base}#open={open_type}:{ref_id}"


KIND_WORDS = {
    "labs": "Lab results", "imaging": "Imaging study", "records": "Document",
    "visit": "Visit", "swarm": "Swarm review", "library": "Library reference",
    "genomics": "DNA/RNA file", "blob": "Stored file",
}
# The kinds a review can read. A Swarm review and a Library reference are
# results of the work, not records to be read.
READABLE_KINDS = ("labs", "imaging", "records", "visit")
OTHER_CAP = 400          # unlinked records listed for the picker
FACT_CAP = 200           # lab results carried for one report
NOTE_CAP = 6             # imaging notes carried for one study
TEXT_CAP = 600           # one free-text field carried into a world


def ref_of(kind: str, ref_id: str) -> str:
    return f"{kind}:{ref_id}"


def _clean(value, cap: int = TEXT_CAP) -> str:
    text = "".join(ch if ch.isprintable() or ch == " " else " " for ch in str(value or ""))
    text = " ".join(text.split())
    return text[:cap] + ("…" if len(text) > cap else "")


def _day(value) -> str:
    text = str(value or "")
    return text[:10] if len(text) >= 10 and text[4:5] == "-" and text[7:8] == "-" else ""


def digest(value) -> str:
    """A short fingerprint of anything JSON-able (what a step last saw)."""
    canon = json.dumps(value, sort_keys=True, ensure_ascii=True, default=str)
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()[:16]


def installed(rc) -> set:
    app = getattr(rc, "app", None)
    lanes = getattr(getattr(app, "state", None), "lanes", None) or []
    return {getattr(lane, "id", None) for lane in lanes}


# ------------------------------------------------------------------- labs
def _fact_name(f) -> str:
    """The name of a lab result for a reader: the report's own wording when it
    is a word a person can read ("Hemoglobin A1c"), else the name Labs gave it
    (a report that prints "GLU" is listed as "Glucose"). Labs' own name can be
    a coding-system phrase ("Hemoglobin A1c/Hemoglobin.total in Blood")."""
    raw = _clean(getattr(f, "name_raw", "") or "", 120)
    named = _clean(getattr(f, "name", "") or "", 120)
    readable = len(raw) >= 4 and any(ch.islower() for ch in raw)
    return raw if (readable or not named) else named


def _fact_row(sf) -> dict:
    f = sf.fact
    return {
        "id": sf.id,
        "name": _fact_name(f),
        "value": _clean(getattr(f, "value_raw", ""), 60),
        "unit": _clean(getattr(f, "unit_raw", "") or "", 30),
        "range": _clean(getattr(f, "range_raw", "") or getattr(f, "range_text", "") or "", 60),
        "flag": _clean(getattr(f, "flag", "") or "", 4),
        "needs_confirm": bool(getattr(f, "needs_confirm", False)),
        "confirm_status": str(getattr(sf, "confirm_status", "") or ""),
        "updated": str(getattr(sf, "updated", "") or ""),
        # how Labs held the value against a range (ERRATA E33 #3): only "range"
        # means it was compared; and the day of its own draw (a cumulative
        # report holds several days, ERRATA E36)
        "compared": str(getattr(f, "compared", "") or ""),
        "collected": _day(getattr(f, "collected", "")),
    }


def _lab_light(r: dict) -> dict:
    day = _day(r.get("collected_at")) or _day(r.get("created"))
    label = _clean(r.get("panel") or r.get("filename") or "Lab results", 120)
    return {
        "kind": "labs", "ref_id": r["id"], "ref": ref_of("labs", r["id"]),
        "label": label, "date": day, "added": str(r.get("created") or ""),
        "href": open_href("labs", r["id"]), "status": str(r.get("status") or ""),
        "typed": str(r.get("source_kind") or r.get("kind") or "") == "manual",
    }


def _labs_all(rc) -> list[dict]:
    from balm.lanes.labs.engine import store as labs
    return [_lab_light(r) for r in labs.list_reports(rc.db, rc.ukey, rc.user.id, limit=500)
            if r.get("status") != "failed"]


def _lab_full(rc, ref_id: str) -> dict | None:
    from balm.lanes.labs.engine import store as labs
    r = labs.get_report(rc.db, rc.ukey, rc.user.id, ref_id)
    if r is None:
        return None
    out = _lab_light(r)
    facts = [_fact_row(sf) for sf in
             labs.facts_for_report(rc.db, rc.ukey, rc.user.id, ref_id)[:FACT_CAP]]
    out["facts"] = facts
    out["changed"] = max([f["updated"] for f in facts] + [out["added"]])
    return out


# ---------------------------------------------------------------- imaging
def study_label(desc: str, modalities, body_part: str) -> str:
    name = _clean(desc, 120)
    if name:
        return name
    bits = [str(m) for m in (modalities or []) if m][:2]
    if body_part:
        bits.append(str(body_part).lower())
    return (" ".join(bits) + " study").strip() if bits else "Imaging study"


def _study_light(s: dict) -> dict:
    return {
        "kind": "imaging", "ref_id": s["id"], "ref": ref_of("imaging", s["id"]),
        "label": study_label(s.get("desc"), s.get("modalities"), s.get("body_part") or ""),
        "date": _day(s.get("study_date")) or _day(s.get("created")),
        "added": str(s.get("created") or ""), "href": open_href("imaging", s["id"]),
    }


def _imaging_all(rc) -> list[dict]:
    from balm.lanes.imaging.engine import store as imaging
    return [_study_light(s) for s in imaging.list_studies(rc.user.id, rc.ukey)]


def _draft_words(draft: dict) -> str:
    """One or two plain sentences from a reviewed AI image read. The read's
    own words, never rephrased here; long lists are cut, not summarised."""
    if not isinstance(draft, dict):
        return ""
    verdict = draft.get("pictures_only")
    if isinstance(verdict, dict):  # the threaded read (ERRATA E19)
        if verdict.get("status") != "ok":
            return ""
        bits = []
        if verdict.get("most_likely"):
            bits.append("Most likely: " + _clean(verdict["most_likely"], 240))
        if verdict.get("where"):
            bits.append("Where: " + _clean(verdict["where"], 160))
        return ". ".join(b.rstrip(".") for b in bits) + ("." if bits else "")
    findings = [f for f in draft.get("findings") or [] if isinstance(f, dict) and f.get("finding")]
    agreed = [f for f in findings if f.get("basis") == "both"] or findings
    said = [_clean(f["finding"], 200) for f in agreed[:2]]
    more = len(agreed) - len(said)
    return "; ".join(said) + (f"; and {more} more" if more > 0 else "") + ("." if said else "")


def _study_full(rc, ref_id: str) -> dict | None:
    from balm.lanes.imaging.engine import store as imaging
    summary = imaging.study_summary(rc.user.id, rc.ukey, ref_id)
    if summary is None:
        return None
    detail = imaging.study_detail(rc.user.id, rc.ukey, ref_id)
    out = _study_light({"id": ref_id, "desc": detail.get("desc"), "modalities": detail.get("modalities"),
                        "body_part": detail.get("body_part"), "study_date": detail.get("study_date"),
                        "created": detail.get("created")})
    drafts = detail.get("ai_drafts") or []
    reviewed = next((d for d in drafts if d.get("reviewed")), None)
    out.update({
        "read_state": str(summary.get("read_state") or "none"),
        "n_series": summary.get("n_series"),
        "notes": [{"id": n.get("id"), "text": _clean(n.get("text")), "created": str(n.get("created") or "")}
                  for n in (detail.get("notes") or [])[:NOTE_CAP] if _clean(n.get("text"))],
        "ai_words": _draft_words(reviewed.get("draft")) if reviewed else "",
        "ai_read_at": str(reviewed.get("created") or "") if reviewed else "",
        "has_report": bool(detail.get("concordances")),
    })
    out["changed"] = max([out["added"], out["ai_read_at"]] + [n["created"] for n in out["notes"]])
    return out


# ---------------------------------------------------------------- records
def _doc_read(d: dict) -> dict:
    """What Records understood about a document when it read it (its `read`
    entry: status "read" | "reading" | "no_text" | "stored_only"; absent on a
    document stored before Records could read)."""
    return d.get("read") if isinstance(d.get("read"), dict) else {}


def _doc_light(d: dict) -> dict:
    return {
        "kind": "records", "ref_id": d["id"], "ref": ref_of("records", d["id"]),
        "label": _clean(d.get("label") or d.get("filename") or "Document", 160),
        # the date written in the document, when Records found one; else the day it arrived
        "date": _day(_doc_read(d).get("doc_date")) or _day(d.get("received_at") or d.get("created")),
        "added": str(d.get("created") or d.get("received_at") or ""),
        "href": open_href("records", d["id"], "document"), "sub": "document",
    }


def _item_row(i: dict) -> dict:
    return {"id": i["id"], "kind": str(i.get("kind") or ""), "display": _clean(i.get("display"), 200),
            "status": str(i.get("status") or ""), "date": _day(i.get("effective_dt")),
            "typed": str(i.get("source") or "") == "manual", "updated": str(i.get("updated") or "")}


def _records_all(rc, made: dict | None = None) -> list[dict]:
    """Every stored document. `made`, when given, gets {visit id: the document
    it was made from}: Records makes a visit from a document the person
    confirms and keeps a link to it (records routes.confirm_proposal)."""
    from balm.lanes.records import engine as records
    store = records.Store(rc.user.id, rc.db, rc.ukey)
    docs = store.list_documents()
    for d in docs if made is not None else []:
        for k in d.get("links") or []:
            if isinstance(k, dict) and k.get("card") == "visit" and k.get("id"):
                made.setdefault(str(k["id"]), {
                    "ref": ref_of("records", d["id"]),
                    "label": _clean(d.get("label") or d.get("filename") or "Document", 160),
                    "href": open_href("records", d["id"], "document")})
    return [_doc_light(d) for d in docs]


def _record_full(rc, ref_id: str) -> dict | None:
    """A Records link points at a document (its items come with it) or at one
    entry (a problem, an allergy, a procedure ...)."""
    from balm.lanes.records import engine as records
    store = records.Store(rc.user.id, rc.db, rc.ukey)
    try:
        doc = store.get_document(ref_id)
    except records.NotFound:
        doc = None
    if doc is not None:
        out = _doc_light(doc)
        items = [_item_row(i) for i in store.list(document_id=ref_id)]
        out.update({"items": items, "ocr_status": str(doc.get("ocr_status") or "none"),
                    "filename": _clean(doc.get("filename"), 160),
                    "doc_read": str(_doc_read(doc).get("status") or ""),
                    "doc_class": _clean(_doc_read(doc).get("doc_class_words"), 80),
                    # entries Records proposes from the document, waiting for the person
                    "to_check": int(doc.get("to_check") or 0)})
        out["changed"] = max([out["added"], str(doc.get("updated") or "")] + [i["updated"] for i in items])
        return out
    try:
        item = store.get(ref_id)
    except records.NotFound:
        return None
    row = _item_row(item)
    return {
        "kind": "records", "ref_id": ref_id, "ref": ref_of("records", ref_id),
        "label": row["display"] or "Record entry", "date": row["date"] or _day(item.get("created")),
        "added": str(item.get("created") or ""), "href": open_href("records", ref_id, "item"), "sub": "item",
        "items": [row], "changed": row["updated"] or str(item.get("created") or ""),
    }


# ------------------------------------------------------------------ visit
def _visit_light(v: dict) -> dict:
    where = _clean(v.get("facility") or v.get("provider") or "", 120)
    return {
        "kind": "visit", "ref_id": v["id"], "ref": ref_of("visit", v["id"]),
        "label": "Visit" + (f": {where}" if where else ""),
        "date": _day(v.get("visit_date")), "added": str(v.get("created") or ""),
        "href": open_href("visit", v["id"]), "facility": _clean(v.get("facility"), 160),
        "provider": _clean(v.get("provider"), 160), "reason": _clean(v.get("reason")),
        "summary": _clean(v.get("summary")),
        "changed": str(v.get("updated") or v.get("created") or ""),
    }


def _visits_all(rc) -> list[dict]:
    from balm.lanes.visit import engine as visit
    return [_visit_light(v) for v in visit.Store(rc.user.id, rc.db, rc.ukey).list()]


# ------------------------------------------------------------------- meds
def _meds(rc, today: str | None = None) -> list[dict]:
    """The medicines taken now, by the Medications card's own rule on the
    person's day (engine.is_current): a course whose planned last day has
    passed is history there, though Stop was never pressed. A medicine that
    was restarted after a stop also carries the periods it was taken before
    (`earlier`, oldest first; ERRATA E41); any other medicine has no such key."""
    from balm.core.web import today_for
    from balm.lanes.meds import engine as meds
    store = meds.Store(rc.user.id, rc.db, rc.ukey)
    today = today or today_for(rc)
    return [{"id": m["id"], "name": _clean(m.get("name"), 160), "dose": _clean(m.get("dose"), 80),
             "route": _clean(m.get("route"), 40), "schedule": _clean(m.get("schedule"), 160),
             "start_day": _day(m.get("start_day")),
             **({"earlier": [{"start_day": _day(e.get("start_day")), "end_day": _day(e.get("end_day"))}
                             for e in m["earlier"]]} if m.get("earlier") else {})}
            for m in store.list("active") if meds.is_current(m, today)]


# ------------------------------------------------------------------ swarm
def swarm_run(rc, run_id: str) -> dict | None:
    from balm.lanes.swarm.engine import sheet as swarm_sheet
    from balm.lanes.swarm.engine import store as swarm
    try:
        run = swarm.get(rc.user.id, run_id)
    except swarm.RunNotFound:
        return None
    synthesis = run.get("synthesis") if isinstance(run.get("synthesis"), dict) else {}
    content = run.get("content") if isinstance(run.get("content"), dict) else {}
    records = []
    for r in run.get("records") or []:
        if isinstance(r, dict):
            records.append({"id": str(r.get("id") or ""), "card": str(r.get("card") or ""),
                            "ref_id": str(r.get("ref_id") or "")})

    def words(text) -> str:
        """The review's text as the Swarm card's own page and sheet word it:
        its row, issue and question labels and claim numbers put in words
        (swarm sheet.plain, ERRATA E32/E33 #2). Nothing reworded is stored."""
        return swarm_sheet.plain(text, run) if text else ""

    return {
        "id": run["id"], "status": str(run.get("status") or ""), "created": str(run.get("created") or ""),
        "released_at": str(run.get("released_at") or ""), "question": _clean(run.get("question"), 1000),
        "records": records,
        "not_read": {str(row.get("id")): str(row.get("reason") or "")
                     for row in content.get("title_only") or [] if isinstance(row, dict)},
        "text": _clean(words(synthesis.get("text")), 4000),
        "points": [_clean(words(p), 400) for p in (synthesis.get("points") or [])[:8] if _clean(p)],
        "questions": [_clean(words(q), 400) for q in (synthesis.get("questions")
                                                       or synthesis.get("open_questions") or [])[:8] if _clean(q)],
        # the same questions as the review stores them, one for one: the wording
        # a sheet built before the rewording kept for a question the person chose
        "questions_stored": [_clean(q, 400) for q in (synthesis.get("questions")
                                                      or synthesis.get("open_questions") or [])[:8] if _clean(q)],
        "n_papers": len(run.get("lit_hits") or []),
    }


def swarm_released(rc, linked: set) -> list[dict]:
    """The person's own released Swarm reviews that this case does not link
    yet, newest first: what the case page offers to add (a review started from
    the Swarm card was invisible to a case until its id was pasted). Read only."""
    from balm.lanes.swarm.engine import store as swarm
    out = []
    for run in swarm.list_runs(rc.user.id, 100):
        if run.get("status") != "released" or str(run.get("id")) in linked:
            continue
        out.append({"run_id": str(run["id"]), "question": _clean(run.get("question"), 300),
                    "released": _day(run.get("released_at")), "asked": _day(run.get("created")),
                    "records": int(run.get("n_records") or 0)})
    return out[:50]


def _released(rc, linked: set) -> list[dict]:
    """swarm_released, or nothing when the Swarm card cannot be read just now
    (an offer to add a review is a convenience: it never marks the card)."""
    try:
        return swarm_released(rc, linked)
    except Exception:  # noqa: BLE001
        return []


# --------------------------------------------------------------- advocacy
def _gaps(rc, today: str) -> dict:
    from balm.lanes.advocacy import engine as advocacy
    from balm.lanes.advocacy import gaps as gaps_mod
    from balm.lanes.advocacy import sources as adv_sources
    store = advocacy.Store(rc.user.id, rc.db, rc.ukey)
    snapshot, _state = adv_sources.collect(rc)
    found = gaps_mod.find_gaps(snapshot, today)
    requests = store.list_requests(today=today)
    merged = advocacy.merge_gaps(found, store.tracked_items(), {r["id"]: r for r in requests})
    by_id = {r["id"]: r for r in requests}

    def view(g: dict) -> dict:
        req = by_id.get(g.get("request_id")) or {}
        return {"key": str(g.get("key") or ""), "what": _clean(g.get("what") or g.get("line"), 300),
                "holder": _clean(g.get("holder"), 160), "date": _day(g.get("date")),
                "status": str(g.get("status") or "missing"),
                "sent_on": _day(req.get("sent_on")), "due_on": _day(req.get("due_on")),
                "received_on": _day(g.get("received_on"))}
    return {name: [view(g) for g in merged.get(name) or []]
            for name in ("gaps", "dismissed", "received")}


# --------------------------------------------------------------- insights
def _insights(rc) -> dict:
    from balm.lanes.insights import engine as insights
    sources, _meta = insights.fetch_sources(rc.db, rc.ukey, rc.user.id)
    latest = insights.Store(rc.user.id, rc.db, rc.ukey).latest_run()
    current = insights.input_hash(sources)
    return {"has_run": latest is not None,
            "stale": latest is not None and latest.get("input_hash") != current}


# ---------------------------------------------------------------- the world
_ALL = {"labs": _labs_all, "imaging": _imaging_all, "records": _records_all, "visit": _visits_all}
_FULL = {"labs": _lab_full, "imaging": _study_full, "records": _record_full}


def _newest_events(rc) -> dict:
    """ref -> the newest timeline event that points at that record (the event
    itself, as core timeline.list gives it). A Swarm review is started with
    timeline event ids (swarm routes.create_run).

    Every entry of the cards a review reads, with no window: the newest 1,000
    of all entries left an old linked record out ("Not on your timeline")
    once a person had more (ERRATA E41)."""
    from balm.core import timeline
    out: dict = {}
    for e in timeline.list(rc.user.id, cards=list(READABLE_KINDS), limit=-1):  # newest first
        ref = ref_of(str(e.get("card") or ""), str(e.get("ref_id") or ""))
        out.setdefault(ref, e)
    return out


class Picker:
    """What the Swarm's record picker says, at this moment, of the timeline
    entries a review of a case would be started with: for each record ref,
    {offered, read, why}. `offered`: the picker lets a review be started with
    the entry. `read`: the review would read something in it. `why`: when it
    would not, the reason in the Swarm lane's words ("" when it has none).

    The decision is the Swarm lane's own: readable_events, the function its
    record picker (GET /api/swarm/records) answers from, which decides by the
    very reading a run does at its start. The words are the Swarm lane's too,
    looked up in its own tables when asked. Nothing of its rule or its texts
    is kept in this card, so what a case says of a review cannot differ from
    what the picker shows.

    The Swarm's function keeps nothing and records nothing, so asking is a
    read. It is asked at most once for a request, and only when the runtime
    words the offer to start a review (runtime.review_request). The answer is
    None when the Swarm could not be asked."""

    def __init__(self, rc, events: dict):
        self._rc, self._events = rc, dict(events or {})
        self._said: dict | None = None
        self._asked = False

    def __call__(self) -> dict | None:
        if not self._asked:
            self._asked = True
            try:
                self._said = self._ask()
            except Exception:  # noqa: BLE001 — the case still opens; it says what it said before it could ask
                self._said = None
        return self._said

    def _ask(self) -> dict:
        from balm.lanes.swarm.engine import run as swarm_run          # noqa: PLC0415
        from balm.lanes.swarm.engine import sources as swarm_sources  # noqa: PLC0415
        mine = {ref: e for ref, e in self._events.items() if ref.split(":", 1)[0] in READABLE_KINDS}
        offered, missing = swarm_run.readable_events(self._rc.user.id, list(mine.values()))
        # an offered entry may carry a note: it exists, and nothing in it would be read
        notes = {str(e["id"]): str(e.get("note") or "") for e in offered}
        tables = [t for t in (getattr(swarm_sources, "EXISTS_WORDS", None),
                              getattr(swarm_run, "TITLE_ONLY_WORDS", None)) if isinstance(t, dict)]

        def say(code: str) -> str:
            return next((str(t[code]) for t in tables if t.get(code)), "")

        out: dict = {}
        for ref, e in mine.items():
            eid = str(e["id"])
            if eid in notes:
                out[ref] = {"offered": True, "read": not notes[eid], "why": say(notes[eid])}
            else:
                out[ref] = {"offered": False, "read": False, "why": say(str(missing.get(eid) or ""))}
        return out


def _consents(rc) -> dict:
    from balm.core import consent
    return consent.get_all(rc.user.id)


def shared_world(rc, today: str) -> dict:
    """The part of the world that is the same for every case of one person:
    what the other cards hold, the medicine list, what Advocacy finds missing,
    the Insights state, the timeline ids and the consents. A list of cases
    reads it once and hands it to world() for each case."""
    have = installed(rc)
    cards: dict = {}
    catalog: dict = {}

    def attempt(card: str, fn, default):
        return _attempt(have, cards, card, fn, default)

    made: dict = {}
    for card, reader in _ALL.items():
        read = (lambda: _records_all(rc, made)) if card == "records" else (lambda r=reader: r(rc))
        for rec in attempt(card, read, []):
            catalog[rec["ref"]] = rec
    # a visit Records made from a document holds the clinic's words, not the
    # person's: it says which document (ERRATA E41)
    for vid, doc in made.items():
        rec = catalog.get(ref_of("visit", vid))
        if rec is not None:
            rec["from_document"] = doc
    return {
        "today": today, "have": have, "cards": cards, "catalog": catalog,
        # the person's time zone: a stored moment is named by their own day (ERRATA E41)
        "tz": _safe(lambda: str(getattr(rc, "tz", "") or "UTC"), "UTC"),
        "consents": _safe(lambda: _consents(rc), {}),
        "meds": attempt("meds", lambda: _meds(rc, today), None),
        "gaps": attempt("advocacy", lambda: _gaps(rc, today), None),
        "insights": attempt("insights", lambda: _insights(rc), None),
        **_events_of(rc),
    }


def _events_of(rc) -> dict:
    """{events: {ref: newest timeline event}, event_ids: {ref: its id}}."""
    events = _safe(lambda: _newest_events(rc), {})
    return {"events": events, "event_ids": {ref: str(e["id"]) for ref, e in events.items()}}


def _attempt(have: set, cards: dict, card: str, fn, default):
    """Read one card, noting in `cards` whether it is off, read or unreadable."""
    if card not in have:
        cards.setdefault(card, OFF)
        return default
    try:
        value = fn()
        cards.setdefault(card, OK)
        return value
    except Exception:  # noqa: BLE001 — one unreadable card never breaks the case page
        cards[card] = UNAVAILABLE
        return default


def world(rc, links: list[dict], today: str, shared: dict | None = None, *,
          picker: bool = False) -> dict:
    """Everything the runtime and the sheet read, as one plain dictionary:

      today      the person's calendar day
      cards      {card: ok | off | unavailable}
      consents   {scope: bool}
      linked     {ref: record | None}   None: the link points at nothing now
      others     [record, ...]          records in BALM that this case does not link
      meds       [medicine, ...]        the active list (None when unreadable)
      gaps       {gaps, dismissed, received} from Advocacy (None when unreadable)
      runs       {run id: run | None}   the Swarm reviews linked to the case
      reviews    [review, ...]          the person's released reviews the case does not link yet
      insights   {has_run, stale} (None when unreadable)
      event_ids  {ref: timeline event id}
      picker     Picker (what the Swarm's record picker says of those events), or None

    `picker`: the case page's own read asks for it; a list of cases does not
    (it shows no offer, so nothing there needs the Swarm's answer).

    `shared`: shared_world(rc, today), when the caller already has it (a list
    of cases); it is read here otherwise. It is never changed.
    """
    if shared is None:
        shared = shared_world(rc, today)
    have = shared["have"]
    cards: dict = dict(shared["cards"])    # this case's own: a failed read of one of its links marks it here
    catalog: dict = shared["catalog"]

    def attempt(card: str, fn, default):
        return _attempt(have, cards, card, fn, default)

    linked: dict = {}
    runs: dict = {}
    for link in links:
        kind, ref_id = str(link.get("kind")), str(link.get("ref_id"))
        ref = ref_of(kind, ref_id)
        if kind == "swarm":
            runs[ref_id] = attempt("swarm", lambda i=ref_id: swarm_run(rc, i), None)
            continue
        if ref in linked:
            continue
        if kind == "visit":
            # a copy: the catalog is shared by every case of a list, and this
            # case's name for the visit (link_label) is this case's alone (ERRATA E41)
            rec = catalog.get(ref)
            linked[ref] = dict(rec) if rec is not None else None
        elif kind in _FULL:
            linked[ref] = attempt(kind, lambda k=kind, i=ref_id: _FULL[k](rc, i), None)
        else:  # a stored file, a DNA/RNA file, a Library reference: BALM reads no facts from these
            meta = link.get("blob_meta") or {}
            linked[ref] = {
                "kind": kind, "ref_id": ref_id, "ref": ref,
                "label": _clean(link.get("label"), 160) or KIND_WORDS.get(kind, "Record"),
                "date": _day(link.get("created")), "added": str(link.get("created") or ""),
                "href": HREF.get(kind, ""), "mime": str(meta.get("mime") or ""),
                "changed": str(link.get("created") or ""),
            }
        if linked[ref] is not None and link.get("label") and kind in READABLE_KINDS:
            linked[ref]["link_label"] = _clean(link.get("label"), 160)

    others = [rec for ref, rec in catalog.items() if ref not in linked]
    others.sort(key=lambda r: (r.get("date") or "", r.get("added") or ""), reverse=True)

    return {
        "today": today,
        "tz": shared.get("tz") or "UTC",
        "cards": cards,
        "consents": shared["consents"],
        "linked": linked,
        "others": others[:OTHER_CAP],
        "meds": shared["meds"],
        "gaps": shared["gaps"],
        "runs": runs,
        # released reviews of this person that the case could add (not linked yet); [] when Swarm is off
        "reviews": _released(rc, set(runs)) if "swarm" in have else [],
        "insights": shared["insights"],
        "event_ids": shared["event_ids"],
        "picker": Picker(rc, shared.get("events") or {}) if picker and "swarm" in have else None,
    }


def _safe(fn, default):
    try:
        return fn()
    except Exception:  # noqa: BLE001
        return default
