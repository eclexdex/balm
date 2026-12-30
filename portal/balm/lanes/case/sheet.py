"""balm.lanes.case.sheet — the doctor sheet that writes itself from the case.

`assemble` builds the one-page sheet from the case and one "world"
(sources.world): the question, what happened (the linked records, with
dates), current medicines, key results and images with their status, what a
Swarm review concluded when the person has released one, what is still
missing, the person's own notes, and their questions. It is deterministic: no
model, no guessing, the same case gives the same sheet.

Every line carries where it came from:

  origin "you"     the person's own words (a question, a note, a visit they wrote up)
  origin "record"  read from a record in BALM (a value the person typed into a
                   card is a record too, and says "typed in by you")
  origin "ai"      drafted by AI (a released Swarm review, an AI image read the
                   person marked as looked at)

and the record(s) it cites (`sources`). A line the person rewrote is marked
`edited` and keeps the text it replaced; a line they took off is `removed`
and can be put back; a line whose wording the optional model pass shortened is
`tightened` and keeps its original (wording.py; `trace_guard` below decides
what of a model's rewrite may stay).

The stored content (schema 2) is a superset of the first, hand-typed sheet
(engine.build_sheet): title, summary, cited, uncited, missing, questions,
next_steps, evidence_refs, reading_grade, counts and not_medical_advice keep
their meaning, so everything that read the old content still can.
"""
from __future__ import annotations

import hashlib
import re

from . import engine
from . import runtime
from .sources import HREF, KIND_WORDS, READABLE_KINDS, digest

SCHEMA = 2
YOU, RECORD, AI = "you", "record", "ai"
ORIGIN_WORDS = {YOU: "your own words", RECORD: "from your records", AI: "drafted by AI"}
SECTIONS = (
    ("question", "The question"),
    ("happened", "What happened"),
    ("medicines", "Current medicines"),
    ("results", "Key results and images"),
    ("review", "What the AI review concluded"),
    ("missing", "What is still missing"),
    ("own", "In your own words"),
)
SECTION_TITLE = dict(SECTIONS)
FLAG_WORDS = {"H": "high", "L": "low", "HH": "very high", "LL": "very low", "A": "marked abnormal"}
# Why Labs did not hold a value against a range (Fact.compared, ERRATA E33 #3).
# Only "range" means it was compared: any other value is never left to read
# as inside a range (ERRATA E41).
NOT_COMPARED_WORDS = {"no_range": "no range to compare it with",
                      "no_unit": "no unit, so not compared with a range",
                      "other_unit": "not in the unit of its range, so not compared",
                      "not_number": "not compared with a range"}
FACTS_PER_REPORT = 12
# How a note Records put on a study begins (records routes.confirm_proposal):
# the report of a document, not the person's own words. The file name is not
# printed (ERRATA E31: it is not handed on).
_FROM_RECORDS = re.compile(r"\A(Radiologist's report) \(from the document \".{0,300}?\" in Records\):", re.S)
LINES_MAX = 240
# What a sheet over LINES_MAX lines leaves out, first to go first (ERRATA E41).
# Only lines read from the records that say the least: everything else stays
# however long the sheet gets (the question, a lab value that is marked, not
# checked or corrected, the medicines, a released review, what is missing, the
# person's own words and any line they rewrote).
_CUT_CALM, _CUT_NOT_COMPARED, _CUT_RECORD = 0, 1, 2
LEGEND = ("How to read this sheet: every line says where it comes from. “Your own words” "
          "are things you wrote. “From your records” was read from a record you keep in "
          "BALM. “Drafted by AI” was written by a model and is not a clinician's finding.")


def line_id(section: str, key: str) -> str:
    return hashlib.sha256(f"{section}|{key}".encode("utf-8")).hexdigest()[:12]


def _source(ref: str, label: str, href: str = "") -> dict:
    return {"ref": ref, "label": label, "href": href}


def _line(section: str, key: str, text: str, origin: str, sources: list[dict], *,
          date: str = "", status: str = "", role: str = "") -> dict:
    out = {"id": line_id(section, key), "section": section, "text": " ".join(str(text).split()),
           "date": date, "origin": origin, "sources": sources, "status": status}
    if role:
        out["role"] = role
    return out


def _rec_source(rec: dict) -> dict:
    return _source(rec["ref"], runtime.name_of(rec), rec.get("href") or "")


def _sentence(text: str) -> str:
    text = str(text or "").strip()
    return text if not text or text[-1] in ".!?" else text + "."


# ------------------------------------------------------------ the sections
def _happened(rows: list[dict], world: dict) -> list[dict]:
    out = []
    for row in rows:
        rec, kind, ref = row["rec"], row["kind"], row["ref"]
        words = KIND_WORDS.get(kind, "Record")
        if rec is None:
            label = f" “{row['label']}”" if row["label"] else ""
            out.append(_line("happened", ref, f"{words}{label}: this record could not be opened.",
                             RECORD, [_source(ref, words, HREF.get(kind, ""))], status="not found"))
            continue
        src, day = [_rec_source(rec)], rec.get("date") or ""
        label = rec.get("link_label") or rec.get("label") or words
        if kind == "labs":
            facts = rec.get("facts") or []
            flagged = sum(1 for f in facts if f.get("flag"))
            text = f"Lab results: {label}. {runtime.count(len(facts), 'result')}"
            if flagged:
                text += f", {flagged} marked outside {'its' if flagged == 1 else 'their'} range"
            state, why = runtime.read_state(rec)
            out.append(_line("happened", ref, text + ".", RECORD, src, date=day,
                             status=("typed in by you" if rec.get("typed") else "")
                             if state == "read" else why))
        elif kind == "imaging":
            out.append(_line("happened", ref, f"Imaging: {label}.", RECORD, src, date=day,
                             status={"reviewed": "AI read looked at by you",
                                     "pending_review": "AI read not looked at yet"}.get(
                                         rec.get("read_state"), "no AI read yet")))
        elif kind == "visit":
            where = " at " + rec["facility"] if rec.get("facility") else ""
            who = " with " + rec["provider"] if rec.get("provider") else ""
            text = f"Visit{where}{who}."
            if rec.get("reason"):
                text += " Reason: " + _sentence(rec["reason"])
            if rec.get("summary"):
                text += " " + _sentence(rec["summary"])
            doc = rec.get("from_document")
            if isinstance(doc, dict) and doc.get("ref"):
                # made by Records from a document: the clinic's words, cited (ERRATA E41)
                out.append(_line("happened", ref, text, RECORD,
                                 src + [_source(doc["ref"], doc.get("label") or "Document", doc.get("href") or "")],
                                 date=day, status="read from a document in Records"))
            else:
                out.append(_line("happened", ref, text, YOU, src, date=day,
                                 status="written by you in Visits"))
        elif kind == "records":
            if rec.get("sub") == "document":
                state, why = runtime.read_state(rec)
                out.append(_line("happened", ref, f"Document: {label}.", RECORD, src, date=day,
                                 status={"read": "", "pending": why}.get(state, "kept as a file; not read")))
            for it in rec.get("items") or []:
                text = f"{(it.get('kind') or 'entry').capitalize()}: {it.get('display') or 'not named'}"
                if it.get("status"):
                    text += f" ({it['status']})"
                out.append(_line("happened", f"{ref}|{it['id']}", text + ".", RECORD, src,
                                 date=it.get("date") or day,
                                 status="typed in by you" if it.get("typed") else ""))
        else:
            out.append(_line("happened", ref, f"{words}: {label}.", RECORD, src, date=day,
                             status="kept as a file; not read"))
    out.sort(key=lambda l: (l["date"] == "", l["date"]))
    return out


def _medicines(world: dict) -> tuple[list[dict], str]:
    meds = world.get("meds")
    if meds is None:
        return [], "BALM could not read your medicine list here."
    if not meds:
        return [], "No current medicine is listed in Medications."
    out = []
    for m in meds:
        bits = [b for b in (m.get("dose"), m.get("route"), m.get("schedule")) if b]
        text = (m.get("name") or "A medicine") + (": " + ", ".join(bits) if bits else "")
        # restarted after a stop: the sheet also says when it was taken before,
        # or years of use read as a medicine begun on the restart day (ERRATA E41)
        earlier = " and ".join(
            f"{runtime.plain_day(e['start_day'])} to {runtime.plain_day(e['end_day'])}"
            for e in m.get("earlier") or [] if isinstance(e, dict) and e.get("start_day") and e.get("end_day"))
        when = [f"since {runtime.plain_day(m['start_day'])}"] if m.get("start_day") else []
        if earlier:
            when.append("taken earlier " + earlier)
        if when:
            text += f" ({'; '.join(when)})"
        out.append(_line("medicines", f"meds:{m['id']}", text + ".", RECORD,
                         [_source(f"meds:{m['id']}", "Medications list", HREF["meds"])],
                         date=m.get("start_day") or ""))
    return out, ""


def _held(f: dict) -> bool:
    """Labs compared this value, in one unit, with a range."""
    return f.get("compared") == "range"


def _fact_line(rec: dict, f: dict) -> dict:
    text = runtime.fact_words(f)
    extra = []
    if f.get("flag"):
        extra.append(FLAG_WORDS.get(f["flag"], "marked " + f["flag"]))
    elif not _held(f):
        extra.append(NOT_COMPARED_WORDS.get(f.get("compared"), "not compared with a range"))
    if f.get("range"):
        extra.append("usual range " + f["range"])
    if extra:
        text += " (" + "; ".join(extra) + ")"
    status = {"confirmed": "confirmed by you", "corrected": "corrected by you"}.get(
        f.get("confirm_status"), "typed in by you" if rec.get("typed") else "")
    if f.get("needs_confirm"):
        status = "not checked by you yet"
    # dated by its own draw: a cumulative report holds several days (ERRATA E36)
    return _line("results", f"{rec['ref']}|{f['id']}", text + ".", RECORD, [_rec_source(rec)],
                 date=f.get("collected") or rec.get("date") or "", status=status)


def _same_as_range(f: dict) -> bool:
    """A result that is word for word the usual result printed beside it
    ("Negative", usual "Negative"): a urinalysis is a dozen of them."""
    def plain(v) -> str:
        return " ".join(str(v or "").split()).casefold().rstrip(".")
    return bool(plain(f.get("value"))) and plain(f.get("value")) == plain(f.get("range"))


def _results(rows: list[dict]) -> tuple[list[dict], dict]:
    """(the lines, {line id: _CUT_*} of those a sheet that is too long may
    leave out). The values that are marked, not checked or corrected come
    first, of every report: nothing is listed before them (ERRATA E41)."""
    first, out, spare = [], [], {}

    def may_go(line: dict, rank: int) -> dict:
        spare[line["id"]] = rank
        return line

    for row in rows:
        rec = row["rec"]
        if rec is None:
            continue
        if row["kind"] == "labs":
            facts = rec.get("facts") or []
            key = [f for f in facts if f.get("flag") or f.get("needs_confirm")
                   or f.get("confirm_status") == "corrected"]
            # a value Labs held against no range is listed, saying so: the
            # sheet never lets it read as inside its range (ERRATA E41)
            unjudged = [f for f in facts if f not in key and not _held(f)]
            # ... and those that only repeat their printed range share one line
            same = [f for f in unjudged if _same_as_range(f)]
            same = same if len(same) > 1 else []
            listed = [f for f in unjudged if f not in same]
            for f in key[:FACTS_PER_REPORT]:
                first.append(_fact_line(rec, f))
            if len(key) > FACTS_PER_REPORT:
                first.append(_line("results", f"{rec['ref']}|more",
                                   f"{len(key) - FACTS_PER_REPORT} more results of {runtime.name_of(rec)} "
                                   "are marked; see the report in Labs.", RECORD, [_rec_source(rec)],
                                   date=rec.get("date") or ""))
            for f in listed[:FACTS_PER_REPORT]:
                out.append(may_go(_fact_line(rec, f), _CUT_NOT_COMPARED))
            if len(listed) > FACTS_PER_REPORT:
                out.append(may_go(_line("results", f"{rec['ref']}|more_not_compared",
                                        f"{len(listed) - FACTS_PER_REPORT} more results of {runtime.name_of(rec)} "
                                        "were not compared with a range; see the report in Labs.", RECORD,
                                        [_rec_source(rec)], date=rec.get("date") or ""), _CUT_NOT_COMPARED))
            if same:
                text = (f"{len(same)} results of {runtime.name_of(rec)} read the same as the usual result "
                        "printed beside them and were not compared with a range: "
                        + runtime.listed([runtime.fact_words(f) for f in same], FACTS_PER_REPORT) + ".")
                if len(same) > FACTS_PER_REPORT:
                    text += " See the report in Labs."
                out.append(may_go(_line("results", f"{rec['ref']}|same_as_range", text, RECORD,
                                        [_rec_source(rec)], date=rec.get("date") or ""), _CUT_CALM))
            if facts and not key and len(unjudged) < len(facts):
                other = " other" if unjudged else ""
                out.append(may_go(_line("results", f"{rec['ref']}|none",
                                        f"No{other} result in {runtime.name_of(rec)} is marked outside its range.",
                                        RECORD, [_rec_source(rec)], date=rec.get("date") or ""), _CUT_CALM))
        elif row["kind"] == "imaging":
            name = runtime.name_of(rec)
            if rec.get("read_state") == "reviewed" and rec.get("ai_words"):
                out.append(_line("results", f"{rec['ref']}|ai", f"AI read of {name}: {rec['ai_words']}",
                                 AI, [_rec_source(rec)], date=rec.get("date") or "",
                                 status="AI draft you marked as looked at; not a radiologist's report"))
            if rec.get("has_report"):
                out.append(_line("results", f"{rec['ref']}|report",
                                 f"A radiologist's report was checked against {name} in Imaging.",
                                 RECORD, [_rec_source(rec)], date=rec.get("date") or ""))
            for n in rec.get("notes") or []:
                copied = _FROM_RECORDS.match(n["text"])
                if copied:   # Records put a document's report on the study: not the person's words
                    out.append(_line("results", f"{rec['ref']}|note|{n.get('id')}",
                                     f"{copied.group(1)} on {name}: {_sentence(n['text'][copied.end():].strip())}",
                                     RECORD, [_rec_source(rec)], date=rec.get("date") or "",
                                     status="copied from a document in Records"))
                    continue
                out.append(_line("results", f"{rec['ref']}|note|{n.get('id')}",
                                 f"Your note on {name}: {_sentence(n['text'])}", YOU, [_rec_source(rec)],
                                 date=rec.get("date") or "", status="written by you in Imaging"))
    return first + out, spare


def _fit(lines: list[dict], spare: dict, keep: set) -> dict:
    """Bring a sheet that is too long down to LINES_MAX lines by leaving out
    the lines of `spare` ({line id: _CUT_*}), the lowest rank first and the
    oldest first within a rank, and no line of `keep` (ids). `lines` is cut in
    place; returns {section: lines left out}. A sheet whose other lines alone
    are more than LINES_MAX stays longer: they are never left out."""
    over = len(lines) - LINES_MAX
    if over <= 0:
        return {}
    may_go = sorted((i for i, l in enumerate(lines) if l["id"] in spare and l["id"] not in keep),
                    key=lambda i: (spare[lines[i]["id"]], lines[i]["date"] == "", lines[i]["date"], i))
    gone = set(may_go[:over])
    left: dict = {}
    for i in gone:
        left[lines[i]["section"]] = left.get(lines[i]["section"], 0) + 1
    lines[:] = [l for i, l in enumerate(lines) if i not in gone]
    return left


def _left_out_note(section: str, n: int) -> str:
    """What the sheet says, under the section, of the lines it left out."""
    were = "was" if n == 1 else "were"
    if section == "happened":
        return (f"{runtime.count(n, 'line')} about the oldest records {were} left out to keep this sheet to "
                f"{LINES_MAX} lines. The case in BALM lists every record.")
    return (f"{runtime.count(n, 'line')} about results that are not marked {were} left out to keep this sheet "
            f"to {LINES_MAX} lines, the oldest first. None of them is marked outside its range, waits for "
            "your check or was corrected by you. Labs holds every value.")


def _review(run: dict | None, readable: list[dict], world: dict) -> tuple[list[dict], str]:
    if run is None:
        return [], ""
    if run["status"] != "released":
        return [], ("A Swarm review of this case exists, but you have not released it, "
                    "so it is not on this sheet.")
    # the day it was released where the person is (ERRATA E41), not the UTC day
    when = runtime.plain_moment(run.get("released_at"), world)
    day = runtime.local_day(run.get("released_at"), str(world.get("tz") or "UTC"))[:10]
    src = [_source(f"swarm:{run['id']}", f"Swarm review released {when}".strip(), HREF["swarm"])]
    status = f"AI draft that you released on {when}" if when else "AI draft that you released"
    out = []
    if run.get("text"):
        out.append(_line("review", f"swarm:{run['id']}|text", run["text"], AI, src,
                         date=day, status=status))
    for i, point in enumerate(run.get("points") or []):
        out.append(_line("review", f"swarm:{run['id']}|point|{i}", point, AI, src,
                         date=day, status=status))
    older = runtime.review_gaps(run, readable, world)
    note = ("This review was written before the case reached its present state: " + " ".join(older)
            if older else "")
    return out, note


def _missing(rows: list[dict], world: dict, period: dict) -> tuple[list[dict], str]:
    out, note = [], ""
    gaps = world.get("gaps")
    if gaps is None:
        note = "BALM could not check for missing records here."
    else:
        for g in gaps.get("gaps") or []:
            if not runtime.in_period(g.get("date") or "", period):
                continue
            who = f" ({g['holder']})" if g.get("holder") else ""
            if g["status"] == "requested":
                state = "asked for" + (f" on {runtime.plain_day(g['sent_on'])}" if g.get("sent_on") else "")
                if g.get("due_on"):
                    state += f"; an answer is due by {runtime.plain_day(g['due_on'])}"
            elif g["status"] == "refused":
                state = "the request was refused"
            else:
                state = "not asked for yet"
            out.append(_line("missing", f"advocacy:{g['key']}", f"{g['what']}{who}: {state}.", RECORD,
                             [_source(f"advocacy:{g['key']}", "Advocacy", HREF["advocacy"])],
                             date=g.get("date") or ""))
    for row in rows:
        rec = row["rec"]
        if rec is None or row["kind"] not in READABLE_KINDS:
            continue
        state, why = runtime.read_state(rec)
        if state == "pending":
            out.append(_line("missing", f"{rec['ref']}|read", f"{runtime.name_of(rec)} {why}.", RECORD,
                             [_rec_source(rec)], date=rec.get("date") or ""))
        waiting = runtime.to_check(rec)
        if waiting:
            out.append(_line("missing", f"{rec['ref']}|check",
                             f"{runtime.count(len(waiting), 'lab value')} in {runtime.name_of(rec)} "
                             f"{'is' if len(waiting) == 1 else 'are'} not checked by you yet.", RECORD,
                             [_rec_source(rec)], date=rec.get("date") or ""))
        proposed = runtime.entries_to_check(rec)
        if proposed:
            out.append(_line("missing", f"{rec['ref']}|entries",
                             f"{runtime.count(proposed, 'entry', 'entries')} BALM read from "
                             f"{runtime.name_of(rec)} {'is' if proposed == 1 else 'are'} not checked by you yet.",
                             RECORD, [_rec_source(rec)], date=rec.get("date") or ""))
    return out, note


def _own(case: dict, steps: list[dict], links: list[dict], notes: list[dict], tz: str = "UTC") -> list[dict]:
    out = []
    by_step: dict[int, list[dict]] = {}
    for link in links:
        by_step.setdefault(link.get("step_n"), []).append(link)
    for spec in engine.STEPS:
        if spec["key"] not in ("observe", "infer"):
            continue
        row = next((s for s in steps if s.get("n") == spec["n"]), None)
        text = ((row or {}).get("note") or "").strip()
        if not text:
            continue
        refs = [_source(f"{l['kind']}:{l['ref_id']}", l.get("label") or KIND_WORDS.get(l["kind"], "Record"),
                        HREF.get(l["kind"], "")) for l in by_step.get(spec["n"], [])]
        out.append(_line("own", f"step:{spec['n']}", text, YOU,
                         refs or [], status=f"your note on step {spec['n']}"
                         + ("" if refs else "; no record is linked to that step"),
                         role="step_note"))
    for nt in notes:
        if nt.get("on_sheet"):
            out.append(_line("own", f"note:{nt['id']}", nt["body"], YOU,
                             [_source(f"note:{nt['id']}", "your note in this case")],
                             date=runtime.local_day(nt.get("created"), tz)[:10], status="your note"))
    return out


# ------------------------------------------------------------ fingerprint
def _core(rec: dict | None) -> dict | None:
    if rec is None:
        return None
    out = {k: v for k, v in rec.items() if k not in ("added", "changed", "href", "ai_read_at")}
    if isinstance(out.get("facts"), list):
        out["facts"] = [_fact_core(f, rec.get("date") or "") for f in out["facts"]]
    return out


def _fact_core(f, day: str):
    """A lab value as the fingerprint counts it. `compared` and `collected`
    (carried since ERRATA E41) count only where they change what the sheet
    says: a value not compared with a range, a value of another day than its
    report's. A sheet built before E41 is then out of date exactly when a
    sheet built now would say something else."""
    if not isinstance(f, dict):
        return f
    out = dict(f)
    if out.get("compared") in ("range", "", None):
        out.pop("compared", None)
    if out.get("collected") in ("", None, day):
        out.pop("collected", None)
    return out


def inputs(case: dict, steps: list[dict], links: list[dict], notes: list[dict],
           state: dict, world: dict) -> dict:
    """What the sheet is written from, as fingerprints. Two equal results mean
    a sheet built now would say the same as one built then."""
    rows = runtime.linked_records(links, world)
    period = runtime.period_of(case, state, rows)
    readable = [r for r in rows if r["rec"] and r["kind"] in READABLE_KINDS]
    run = _live_run(world)
    gaps = world.get("gaps")
    return {
        "question": digest([runtime.question_of(case, state), case.get("condition") or ""]),
        "records": {r["ref"]: digest(_core(r["rec"])) for r in rows},
        "names": {r["ref"]: (runtime.name_of(r["rec"]) if r["rec"] else r["label"] or r["ref"]) for r in rows},
        "meds": digest(world.get("meds")),
        "missing": digest(None if gaps is None else
                          [g for g in gaps.get("gaps") or [] if runtime.in_period(g.get("date") or "", period)]),
        "review": (f"{run['id']}:{run['status']}:{run.get('released_at') or ''}:"
                   f"{digest(runtime.review_gaps(run, readable, world))}"
                   if run and run["status"] == "released" else ""),
        "own": _own_digest(steps, links, notes),
    }


def _own_digest(steps: list[dict], links: list[dict], notes: list[dict]) -> str:
    """The person's own part of the sheet: the notes they put on it, and their
    notes on steps 5 and 7 with the records linked to those steps (which a
    step note cites). A step with no note puts nothing on the sheet, so what
    is linked to it does not count."""
    noted = {s.get("n"): (s.get("note") or "").strip() for s in steps if s.get("n") in (5, 7)}
    noted = {n: text for n, text in noted.items() if text}
    return digest([[n["id"], n["body"]] for n in notes if n.get("on_sheet")]
                  + [[n, text] for n, text in sorted(noted.items())]
                  + sorted([l.get("step_n"), l["kind"], l["ref_id"]] for l in links
                           if l.get("step_n") in noted))


_GONE = digest(None)    # the fingerprint of a linked record that is no longer there


def _live_run(world: dict) -> dict | None:
    return runtime.live_run(world)


def changes(old: dict | None, new: dict) -> list[str] | None:
    """What differs between the case a sheet was written from (`old`, its
    stored inputs) and the case now (`new`), in plain words. [] = nothing;
    None = the sheet has no inputs (it was typed by hand, before schema 2)."""
    if not isinstance(old, dict) or "records" not in old:
        return None
    out = []
    was, now = old.get("records") or {}, new.get("records") or {}
    names = {**(old.get("names") or {}), **(new.get("names") or {})}
    added = [r for r in now if r not in was]
    gone = [r for r in was if r not in now]
    # still linked, but deleted in its own card: said as such (ERRATA E41)
    lost = [r for r in now if r in was and now[r] == _GONE and was[r] != _GONE]
    changed = [r for r in now if r in was and was[r] != now[r] and r not in lost]
    if added:
        out.append(f"{runtime.count(len(added), 'record')} {'was' if len(added) == 1 else 'were'} "
                   "added to the case: " + runtime.listed([names.get(r, r) for r in added]) + ".")
    if gone:
        out.append(f"{runtime.count(len(gone), 'record')} {'was' if len(gone) == 1 else 'were'} "
                   "taken out of the case: " + runtime.listed([names.get(r, r) for r in gone]) + ".")
    if lost:
        was_named = old.get("names") or {}   # the name it had while it was there
        out.append(f"{runtime.count(len(lost), 'record')} in the case {'is' if len(lost) == 1 else 'are'} "
                   "no longer in BALM: " + runtime.listed([was_named.get(r) or names.get(r, r) for r in lost])
                   + ". A new version of the sheet leaves " + ("it" if len(lost) == 1 else "them") + " out.")
    if changed:
        out.append(f"{runtime.count(len(changed), 'record')} changed (a value checked, a read looked "
                   "at, an entry edited): " + runtime.listed([names.get(r, r) for r in changed]) + ".")
    if old.get("meds") != new.get("meds"):
        out.append("Your medicine list changed.")
    if old.get("missing") != new.get("missing"):
        out.append("The list of missing records changed.")
    if old.get("review") != new.get("review"):
        out.append("A Swarm review of this case was released." if new.get("review") and not old.get("review")
                   else "The Swarm review on the sheet is no longer the current one.")
    if old.get("own") != new.get("own"):
        out.append("Your notes for the sheet changed.")
    if old.get("question") != new.get("question"):
        out.append("The question or the condition changed.")
    return out


# ---------------------------------------------------------------- assemble
def assemble(case: dict, steps: list[dict], links: list[dict], notes: list[dict],
             questions: list[str] | None, next_steps: list[str] | None, *,
             state: dict, world: dict, generated_at: str, previous: dict | None = None) -> dict:
    """The sheet's content, written from the case. `questions` / `next_steps`
    of None keep those of `previous` (the sheet version before this one), and
    the lines the person edited or removed there stay edited or removed."""
    prev = previous if isinstance(previous, dict) else {}
    if questions is None:
        questions = list(prev.get("questions") or [])
    if next_steps is None:
        next_steps = list(prev.get("next_steps") or [])
    rows = runtime.linked_records(links, world)
    period = runtime.period_of(case, state, rows)
    readable = [r for r in rows if r["rec"] and r["kind"] in READABLE_KINDS]
    run = _live_run(world)
    question = runtime.question_of(case, state)

    notes_by_section: dict[str, str] = {}
    lines = [_line("question", "question", question, YOU, [_source(f"case:{case['id']}", "this case")],
                   status="the question you gave this case")]
    if case.get("condition"):
        lines.append(_line("question", "condition", f"Condition being followed: {case['condition']}.", YOU,
                           [_source(f"case:{case['id']}", "this case")], status="as you named it"))
    happened = _happened(rows, world)
    lines += happened
    meds, notes_by_section["medicines"] = _medicines(world)
    lines += meds
    results, spare = _results(rows)
    lines += results
    review, notes_by_section["review"] = _review(run, readable, world)
    lines += review
    missing, notes_by_section["missing"] = _missing(rows, world, period)
    lines += missing
    lines += _own(case, steps, links, notes, str(world.get("tz") or "UTC"))
    # The cap (ERRATA E41): it was a cut after the first LINES_MAX lines, which
    # took the released review, the person's notes and a flagged value of a late
    # report without a word. Now only record lines that say the least go, the
    # sheet says how many, and a line the person rewrote is theirs and stays.
    spare.update({l["id"]: _CUT_RECORD for l in happened if l["origin"] == RECORD})
    left_out = _fit(lines, spare, {l.get("id") for l in prev.get("lines") or []
                                   if isinstance(l, dict) and l.get("edited")})
    for section, n in left_out.items():
        notes_by_section[section] = _left_out_note(section, n)
    _carry(lines, prev.get("lines") or [])

    # The review's questions in the Swarm card's own words, each with the
    # wording it is stored in: a question chosen before the rewording was kept
    # as stored, and is still the review's and not offered again (ERRATA E41).
    asked = []
    if run and run["status"] == "released":
        stored = run.get("questions_stored") or []
        asked = [(q, stored[i] if i < len(stored) else q) for i, q in enumerate(run.get("questions") or [])]
    suggested = [{"text": q, "origin": AI, "from": "the AI review you released"}
                 for q, was in asked if q not in questions and was not in questions]
    asked_by_ai = {wording for pair in asked for wording in pair}
    model = {
        "schema": SCHEMA,
        "title": case.get("title") or "Visit sheet",
        "case_id": case["id"],
        "status": case.get("status"),
        "generated_ts": generated_at,
        "question": question,
        "period_from": period["from"],
        "lines": lines,
        "section_notes": {k: v for k, v in notes_by_section.items() if v},
        "questions": list(questions),
        "question_origins": [AI if q in asked_by_ai else YOU for q in questions],
        "next_steps": list(next_steps),
        "suggested_questions": suggested[:8],
        "inputs": inputs(case, steps, links, notes, state, world),
        "wording": None,   # the last wording pass on this version (wording.py), if any
        "legend": LEGEND,
        "not_medical_advice": engine.NOT_MEDICAL_ADVICE,
    }
    return finish(model)


def _carry(lines: list[dict], before: list[dict]) -> None:
    """Keep what the person did to the sheet before this one: an edited line
    stays edited (and says so when its record has changed since), a removed
    line stays removed. Wording a model shortened is kept only while the line
    it shortened is still word for word what the records say."""
    old = {l.get("id"): l for l in before if isinstance(l, dict)}
    for line in lines:
        was = old.get(line["id"])
        if not was:
            continue
        if was.get("removed"):
            line["removed"] = True
        if was.get("edited"):
            line["original"] = line["text"]
            line["record_changed"] = was.get("original") not in (None, line["text"])
            line["text"] = was["text"]
            line["edited"] = True
        elif was.get("tightened") and was.get("original") == line["text"]:
            line["original"] = line["text"]
            line["text"] = was["text"]
            line["tightened"] = True


def shown(model: dict) -> list[dict]:
    return [l for l in model.get("lines") or [] if not l.get("removed")]


def finish(model: dict) -> dict:
    """Recompute everything derived from the lines (after assembly, an edit, a
    removal, a wording pass): the first sheet's fields, the counts and the
    reading level."""
    lines = shown(model)
    cited, uncited = [], []
    for l in lines:
        if l["section"] in ("question", "missing"):
            continue
        refs = [s["ref"] for s in l.get("sources") or []]
        if l.get("role") == "step_note":  # the first sheet's rule for a step's own line
            entry = {"text": l["text"], "refs": refs,
                     "confidence": "records-backed" if refs else "no-evidence"}
        else:
            entry = {"text": l["text"], "refs": refs,
                     "confidence": {YOU: "patient-verified", AI: "ai-draft"}.get(l["origin"], "records-backed")}
        (cited if refs else uncited).append(entry)
    missing = [l["text"] for l in lines if l["section"] == "missing"]
    if model.get("section_notes", {}).get("missing"):
        missing.append(model["section_notes"]["missing"])
    refs = sorted({r for f in cited for r in f["refs"]})
    summary = []
    if model.get("question"):
        summary.append(f"Question: {_sentence(model['question'])}")
    corpus = " ".join(_sentence(t) for t in
                      [l["text"] for l in lines] + list(model.get("questions") or [])
                      + list(model.get("next_steps") or []))
    by_origin = {o: sum(1 for l in lines if l["origin"] == o) for o in (YOU, RECORD, AI)}
    model.update({
        "summary": " ".join(summary),
        "cited": cited,
        "uncited": uncited,
        "missing": missing,
        "evidence_refs": refs,
        "reading_grade": engine.reading_grade(corpus),
        "counts": {
            "findings": len(cited) + len(uncited),
            "cited": len(cited),
            "uncited": len(uncited),
            "missing": len(missing),
            "questions": len(model.get("questions") or []),
            "next_steps": len(model.get("next_steps") or []),
            "sources": len(refs),
            "lines": len(lines),
            "removed": sum(1 for l in model.get("lines") or [] if l.get("removed")),
            "edited": sum(1 for l in lines if l.get("edited")),
            "tightened": sum(1 for l in lines if l.get("tightened")),
            "yours": by_origin[YOU], "records": by_origin[RECORD], "ai": by_origin[AI],
        },
    })
    return model


# ------------------------------------------------------- the person's edits
def _find(model: dict, lid: str) -> dict:
    for line in model.get("lines") or []:
        if line.get("id") == lid:
            return line
    raise engine.NotFound("no such line on this sheet")


def edit_line(model: dict, lid: str, text: str) -> dict:
    """The person rewrote a line: it is theirs now, and keeps what it replaced."""
    line = _find(model, lid)
    text = engine.check_line_text(text)
    if text == line["text"]:
        return finish(model)
    line.setdefault("original", line["text"])
    if line.get("tightened"):  # the model's wording is gone; `original` is still the record's
        line.pop("tightened")
    line["text"] = text
    line["edited"] = True
    return finish(model)


def restore_line(model: dict, lid: str) -> dict:
    """Back to what the records (or the person's own note) said."""
    line = _find(model, lid)
    if "original" in line:
        line["text"] = line.pop("original")
    for key in ("edited", "tightened", "record_changed"):
        line.pop(key, None)
    return finish(model)


def remove_line(model: dict, lid: str, removed: bool) -> dict:
    line = _find(model, lid)
    if removed:
        line["removed"] = True
    else:
        line.pop("removed", None)
    return finish(model)


# -------------------------------------------------------------- the guard
# What of a model's rewrite of one line may stay. Two rules:
#
#   nothing new    every word and every number of the rewrite is already in
#                  the line the records gave (small connecting words aside)
#   nothing lost   every number and every word that carries meaning is still
#                  there: a name, a unit, a route, "with", "by", "no". Only
#                  filler may go ("the", "is", "usual", "marked", "their").
#
# A sentence that adds something is dropped. A rewrite that loses something,
# turns a "no" around or grows longer is refused whole. A line left with
# nothing keeps the wording the records gave it. On the live gate the model
# shortened "…, oral, 1 tablet with the evening meal" to "…, 1 tablet evening
# meal" and left the clinic's name out of a missing-record line; both read as
# "tighter" and both lose what a doctor needs, hence the second rule.
#
# The only words a rewrite may bring in are connecting words: articles,
# plain prepositions, "and", "or", "is", "has", "it", "your". A flag or a
# judgement ("high", "low", "normal"), a comparison ("above", "under",
# "within"), a quantity or a count ("all", "both", "one", "very", "once") and
# a time ("now", "yet", "weeks") must already be in the line (ERRATA E41: the
# model added "; both normal", "; all high" and "within normal range" and all
# three were kept). The words of a "no" may stand in a sentence; the count of
# them is held to the line's below.
_FUNCTION_WORDS = frozenset("""
a an the of in on at by for from to with into as and or but
is are was were be been being has have had do does did
it its this that these those they their them you your
not no nor none never without
""".split())
_NEGATIONS = frozenset({"no", "not", "none", "never", "nor", "without", "negative", "absent", "denies",
                        "denied", "neither", "cannot"})
# The only words a rewrite may leave out. Everything else in a line carries
# meaning for somebody: the unit, the route, the clinic, "with", "by you".
_FILLER = frozenset("""
a an the is are was were be been being has have had this that these those it its their
also both each usual marked
""".split())
_WORD = re.compile(r"[A-Za-z][A-Za-z'’-]*")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
# A number with what belongs to it: a comparison sign before it ("<0.01",
# "> 60") and a minus sign (one that does not join two numbers, as in "70-99").
_SIGNED = re.compile(r"(?:([<>≤≥]=?)\s?)?(?:(?<![\w.])(-))?(\d+(?:[.,]\d+)*)")
_CMP_SIGN = {"≤": "<=", "≥": ">="}
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9“\"(])")
_MONTH_NUMBER = {m.lower(): str(i + 1) for i, m in enumerate(runtime.MONTHS)}
_MONTH_NUMBER.update({m[:3].lower(): n for m, n in list(_MONTH_NUMBER.items())})
_MONTH_NUMBER["sept"] = "9"
_MONTH_ALT = "|".join(sorted(_MONTH_NUMBER, key=len, reverse=True))
# A whole date, in the ways a line writes one: it counts as one number, so it
# may be written another way ("September 15, 2026" / "2026-09-15").
_DATES = (
    (re.compile(rf"\b({_MONTH_ALT})\.?\s+(\d{{1,2}}),?\s+(\d{{4}})\b", re.I), ("m", "d", "y")),
    (re.compile(rf"\b(\d{{1,2}})\s+({_MONTH_ALT})\.?,?\s+(\d{{4}})\b", re.I), ("d", "m", "y")),
    (re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b"), ("y", "m", "d")),
)


def _stem(word: str) -> str:
    w = word.lower().replace("’", "'").strip("'-")
    if w.endswith("n't"):
        return "not"
    for end in ("'s", "ies", "es", "s", "ed", "ing", "ly"):
        if len(w) - len(end) >= 3 and w.endswith(end):
            return w[: -len(end)] + ("y" if end == "ies" else "")
    return w


def _numbers(text: str) -> list[str]:
    """The numbers of a text in the order they stand. A number keeps its
    minus sign and its comparison sign ("-2.6", "<0.01", ">60"); leading
    zeros and thousands commas do not count. A whole date is one number
    ("2026-09-15"), so it may be written another way; a month written as a
    word on its own counts as its number."""
    found: list[tuple[int, str]] = []
    work = str(text or "")
    for pattern, order in _DATES:
        def as_day(m, order=order):
            part = dict(zip(order, m.groups()))
            month = part["m"] if part["m"].isdigit() else _MONTH_NUMBER.get(part["m"].lower(), "0")
            y, mo, d = int(part["y"]), int(month), int(part["d"])
            if not (1 <= mo <= 12 and 1 <= d <= 31):
                return m.group(0)
            found.append((m.start(), f"{y:04d}-{mo:02d}-{d:02d}"))
            return " " * len(m.group(0))       # the same length: later positions stay where they are
        work = pattern.sub(as_day, work)
    for m in _SIGNED.finditer(work):
        cmp, minus, raw = m.groups()
        n = raw.replace(",", "")
        if "." in n:
            whole, frac = n.split(".", 1)
            n = (whole.lstrip("0") or "0") + "." + frac
        else:
            n = n.lstrip("0") or "0"
        found.append((m.start(), (_CMP_SIGN.get(cmp, cmp) if cmp else "") + ("-" if minus else "") + n))
    for m in _WORD.finditer(work):
        if m.group(0).lower() in _MONTH_NUMBER:
            found.append((m.start(), _MONTH_NUMBER[m.group(0).lower()]))
    return [token for _at, token in sorted(found)]


def _vocabulary(text: str) -> set[str]:
    return {_stem(w) for w in _WORD.findall(text)}


def _negations(text: str) -> int:
    return sum(1 for w in _WORD.findall(text)
               if w.lower().replace("’", "'") in _NEGATIONS or w.lower().endswith(("n't", "n’t")))


def sentence_traces(sentence: str, source: str) -> str:
    """"" when every meaning-bearing word and every number of `sentence` is in
    `source`; otherwise why not, in a few words."""
    have_words, have_numbers = _vocabulary(source), set(_numbers(source))
    for n in _numbers(sentence):
        if n not in have_numbers:
            return f"a number that is not in the record ({n})"
    for w in _WORD.findall(sentence):
        low = w.lower()
        if low in _FUNCTION_WORDS or low in _MONTH_NUMBER or _stem(w) in have_words:
            continue
        return f"a word that is not in the record ({w})"
    return ""


def words_lost(rewrite: str, original: str) -> list[str]:
    """The words of `original` that carry meaning and are missing from
    `rewrite` (anything but filler; a month may be written as its number)."""
    have = _vocabulary(rewrite)
    lost = []
    for w in _WORD.findall(original):
        low = w.lower()
        if low in _FILLER or _stem(w) in have:
            continue
        if low in _MONTH_NUMBER:
            continue    # a month is a number: the numbers of a rewrite are held to the line's, in order
        if w not in lost:
            lost.append(w)
    return lost


def trace_guard(candidate: str, original: str) -> tuple[str, list[str]]:
    """(text to keep, why the rest was dropped). The kept text is `candidate`
    minus every sentence that does not trace to `original`; it is "" when the
    rewrite as a whole breaks a rule, and the line then keeps its original."""
    candidate = " ".join(str(candidate or "").split())
    original = " ".join(str(original or "").split())
    if not candidate:
        return "", ["nothing came back for this line"]
    if candidate == original:
        return "", []
    dropped, kept = [], []
    for sentence in _SENTENCE_END.split(candidate):
        why = sentence_traces(sentence, original)
        if why:
            dropped.append(f"dropped a sentence with {why}")
        else:
            kept.append(sentence)
    text = " ".join(kept).strip()
    if not text:
        return "", dropped or ["nothing of the rewrite could be kept"]
    # every number of the line, with its sign, in the line's order: a value
    # swapped with a range bound, a dropped minus or "<" is a different line
    if _numbers(text) != _numbers(original):
        return "", dropped + ["the rewrite left out a number that is in the record, or changed its sign or "
                              "its place"]
    if _negations(text) != _negations(original):
        return "", dropped + ["the rewrite changed a “no” or a “not”"]
    lost = words_lost(text, original)
    if lost:
        return "", dropped + ["the rewrite left out a word that carries meaning (" + ", ".join(lost[:4]) + ")"]
    if len(text) > len(original):       # a pass that shortens never makes a line longer (ERRATA E25)
        return "", dropped + ["the rewrite is longer than the line it replaces"]
    if text == original:
        return "", dropped
    return text, dropped


def tightenable(model: dict) -> list[dict]:
    """The lines a wording pass may touch: read from a record, still worded by
    the assembly (not edited, not removed, not AI text the person released)."""
    return [l for l in model.get("lines") or []
            if l.get("origin") == RECORD and not l.get("removed") and not l.get("edited")
            and l.get("section") in ("happened", "medicines", "results", "missing")]


def apply_wording(model: dict, rewrites: dict[str, str]) -> dict:
    """Put a model's rewrites (line id -> text) through the guard and keep
    what passes. Returns the report; `model` is updated in place."""
    report = {"lines": 0, "tightened": 0, "unchanged": 0, "kept_original": 0, "dropped": []}
    for line in tightenable(model):
        report["lines"] += 1
        base = line.get("original", line["text"]) if line.get("tightened") else line["text"]
        if line["id"] not in rewrites:
            report["unchanged"] += 1
            continue
        text, why = trace_guard(rewrites[line["id"]], base)
        report["dropped"] += [f"{w} (line: {base[:80]})" for w in why]
        if not text:
            if why:
                report["kept_original"] += 1
            else:
                report["unchanged"] += 1
            if line.get("tightened"):
                line["text"] = line.pop("original")
                line.pop("tightened")
            continue
        line["original"] = base
        line["text"] = text
        line["tightened"] = True
        report["tightened"] += 1
    report["dropped"] = report["dropped"][:40]
    finish(model)
    return report


# ------------------------------------------------------------------ text
def _tag(line: dict) -> str:
    bits = []
    if line.get("edited"):
        bits.append("edited by you")
    bits.append(ORIGIN_WORDS.get(line.get("origin"), "from your records")
                + (", wording shortened by AI" if line.get("tightened") else ""))
    if line.get("status"):
        bits.append(line["status"])
    labels = [f"{s['label']} [{s['ref']}]" for s in line.get("sources") or []]
    if labels:
        bits.append("source: " + ", ".join(labels))
    return "; ".join(bits)


def render_text(model: dict, *, version: int | None = None, released_at: str | None = None) -> bytes:
    """The sheet as plain text for printing (schema 2). The first, hand-typed
    kind of sheet is rendered by engine.build_sheet_txt."""
    L: list[str] = [model["title"], "=" * min(64, max(8, len(model["title"])))]
    head = ["Doctor visit sheet"]
    if model.get("generated_ts"):
        head.append(f"prepared {model['generated_ts']}")
    if version is not None:
        head.append(f"version {version}")
    L.append(" | ".join(head))
    if version is None:
        L.append("Release status not provided in this content snapshot; "
                 "printing does not establish human release or clinical review.")
    elif released_at:
        L.append(f"Released by its owner on {released_at}. Release is the owner's own act; "
                 "it does not establish clinical review.")
    else:
        L.append("DRAFT: not released by its owner.")
    L += ["", model["not_medical_advice"], "", model.get("legend") or LEGEND]
    lines = shown(model)
    notes = model.get("section_notes") or {}
    for key, title in SECTIONS:
        rows = [l for l in lines if l["section"] == key]
        if not rows and not notes.get(key) and key in ("review", "own"):
            continue
        L += ["", title.upper()]
        for l in rows:
            day = f"{l['date']}  " if l.get("date") and key in ("happened", "results") else ""
            L.append(f"  - {day}{l['text']}  [{_tag(l)}]")
        if notes.get(key):
            L.append(f"  ({notes[key]})")
        elif not rows:
            L.append("  (nothing is listed)")
    L += ["", "QUESTIONS TO ASK"]
    origins = model.get("question_origins") or []
    for i, q in enumerate(model.get("questions") or [], 1):
        who = "suggested by the AI review; you chose to ask it" if i <= len(origins) and origins[i - 1] == AI \
            else "your own words"
        L.append(f"  {i}. [ ] {q}  [{who}]")
    if not model.get("questions"):
        L.append("  (no questions listed)")
    L += ["", "WHAT TO DO NEXT"]
    for ns in model.get("next_steps") or []:
        L.append(f"  - {ns}  [your own words]")
    if not model.get("next_steps"):
        L.append("  (no next steps listed)")
    c = model["counts"]
    grade = model.get("reading_grade")
    L += ["", f"{c['lines']} lines: {c['records']} from your records, {c['yours']} in your own words, "
              f"{c['ai']} drafted by AI | {c['sources']} cited sources | "
              f"reading level: grade {grade if grade is not None else '-'} (estimate)"]
    if c.get("removed"):
        L.append(f"{runtime.count(c['removed'], 'line')} taken off this sheet by its owner.")
    # Not cut (ERRATA E41): the questions and next steps come last, and a cut
    # at 60,000 bytes lost them on a long sheet. The copy is bounded by the
    # sheet: LINES_MAX lines unless what must stay is more (see _fit), and
    # 12 + 12 of the person's own.
    return "\n".join(L).encode("utf-8")


def text_of(sheet: dict) -> bytes:
    """Plain text of a stored sheet row, whichever kind its content is."""
    payload = sheet.get("payload") or {}
    if payload.get("schema") == SCHEMA:
        return render_text(payload, version=sheet.get("version"), released_at=sheet.get("released_at"))
    return engine.build_sheet_txt(payload)
