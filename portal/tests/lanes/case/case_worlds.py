"""Hand-made "worlds" for the case runtime and sheet tests.

A world is what sources.world() returns: what the other cards hold right
now. Building one by hand lets a test state exactly what is in BALM and ask
the runtime what it makes of it. Every name, value and date here is invented.
"""
from __future__ import annotations

from balm.lanes.case import engine, runtime, sheet as sheet_mod

OPENED = "2026-09-01T09:00:00+00:00"
CASE = {"id": "case0001", "title": "Is my sugar going up?", "condition": "prediabetes",
        "status": "active", "created": OPENED, "updated": OPENED, "halt_reason": ""}
ALL_CONSENTS = {"store": True, "ai_processing": True, "literature": True, "swarm": True,
                "share_clinician": True}
NO_GAPS = {"gaps": [], "dismissed": [], "received": []}


def fact(fid, name="Glucose", value="112", *, unit="mg/dL", rng="70-99", flag="H",
         needs_confirm=False, confirm_status="auto", updated="2026-09-08T10:00:00+00:00",
         compared="range", collected=""):
    # `compared`: how Labs held the value against a range (only "range" is a comparison)
    return {"id": fid, "name": name, "value": value, "unit": unit, "range": rng, "flag": flag,
            "needs_confirm": needs_confirm, "confirm_status": confirm_status, "updated": updated,
            "compared": compared, "collected": collected}


def lab(rid="r1", day="2026-09-08", *, status="done", facts=None, typed=False,
        added="2026-09-08T10:00:00+00:00", label="Metabolic Panel"):
    facts = [fact(f"{rid}-f1"), fact(f"{rid}-f2", "Sodium", "140", unit="mmol/L", rng="135-145", flag="")] \
        if facts is None else facts
    return {"kind": "labs", "ref_id": rid, "ref": f"labs:{rid}", "label": label, "date": day,
            "added": added, "href": "/app/labs", "status": status, "typed": typed, "facts": facts,
            "changed": max([f["updated"] for f in facts] + [added])}


def study(sid="s1", day="2026-09-10", *, read_state="reviewed", ai_words="Most likely: a rounded opacity.",
          notes=(), has_report=False, added="2026-09-10T10:00:00+00:00", label="Chest radiograph"):
    return {"kind": "imaging", "ref_id": sid, "ref": f"imaging:{sid}", "label": label, "date": day,
            "added": added, "href": "/app/imaging", "read_state": read_state, "n_series": 1,
            "notes": [{"id": f"n{i}", "text": t, "created": added} for i, t in enumerate(notes)],
            "ai_words": ai_words if read_state == "reviewed" else "",
            "ai_read_at": added if read_state == "reviewed" else "", "has_report": has_report,
            "changed": added}


def visit(vid="v1", day="2026-09-14", *, reason="Cough for three weeks", summary="Diet advice given.",
          added="2026-09-14T18:00:00+00:00", changed=None):
    return {"kind": "visit", "ref_id": vid, "ref": f"visit:{vid}", "label": "Visit: Synthetic Clinic",
            "date": day, "added": added, "href": "/app/visit", "facility": "Synthetic Clinic",
            "provider": "Synthetic Clinician", "reason": reason, "summary": summary,
            "changed": changed or added}


def doc(did="d1", day="2026-09-02", *, items=(), added="2026-09-02T10:00:00+00:00", doc_read="",
        to_check=0):
    return {"kind": "records", "ref_id": did, "ref": f"records:{did}", "label": "Clinic letter",
            "doc_read": doc_read, "doc_class": "", "to_check": to_check,
            "date": day, "added": added, "href": "/app/records", "sub": "document",
            "items": [{"id": f"{did}-i{i}", "kind": k, "display": text, "status": "active",
                       "date": day, "typed": False, "updated": added} for i, (k, text) in enumerate(items)],
            "ocr_status": "none", "filename": "letter.pdf", "changed": added}


def gap(key="visit_note:aaaaaaaa", *, what="Visit note and after-visit summary", holder="Synthetic Clinic",
        day="2026-09-14", status="missing", sent_on="", due_on=""):
    return {"key": key, "what": what, "holder": holder, "date": day, "status": status,
            "sent_on": sent_on, "due_on": due_on, "received_on": ""}


def run(rid="sr_1", status="released", *, created="2026-09-20T10:00:00+00:00",
        released_at="2026-09-20T11:00:00+00:00", records=(), n_papers=0, not_read=None,
        text="Not resolved — AI draft. The glucose value rose between the two results.",
        points=("Glucose was above its range on both tests.",),
        questions=("Should the test be repeated?",)):
    return {"id": rid, "status": status, "created": created,
            "released_at": released_at if status == "released" else "",
            "question": CASE["title"],
            "records": [{"id": str(100 + i), "card": ref.split(":")[0], "ref_id": ref.split(":", 1)[1]}
                        for i, ref in enumerate(records)],
            "not_read": dict(not_read or {}), "text": text, "points": list(points),
            "questions": list(questions), "n_papers": n_papers}


def link(ref: str, step_n: int = 1, *, created="2026-09-15T09:00:00+00:00", label="", lid=None):
    kind, ref_id = ref.split(":", 1)
    return {"id": lid or f"l-{ref_id}", "case_id": CASE["id"], "step_n": step_n, "kind": kind,
            "ref_id": ref_id, "label": label, "created": created, "blob_meta": None}


def steps(marks: dict | None = None, notes: dict | None = None) -> list[dict]:
    """The stored step rows. `marks` {n: state} are the person's own marks."""
    marks, notes = marks or {}, notes or {}
    return [{"n": n, "state": marks.get(n, "todo"), "note": notes.get(n, ""),
             "updated": OPENED, "manual": n in marks} for n in range(1, 10)]


def state(**over) -> dict:
    out = {k: (list(v) if isinstance(v, list) else dict(v) if isinstance(v, dict) else v)
           for k, v in engine.STATE_DEFAULT.items()}
    out.update(over)
    return out


def world(recs=(), *, others=(), meds=(), gaps=NO_GAPS, runs=(), insights="current",
          consents=None, cards=None, lost=(), events=True, today="2026-10-01") -> dict:
    """`recs` are linked records; `lost` refs are linked but no longer there."""
    linked = {r["ref"]: r for r in recs}
    linked.update({ref: None for ref in lost})
    return {
        "today": today,
        "cards": cards or {c: "ok" for c in ("labs", "imaging", "records", "visit", "meds",
                                             "swarm", "advocacy", "insights")},
        "consents": dict(ALL_CONSENTS if consents is None else consents),
        "linked": linked,
        "others": list(others),
        "meds": None if meds is None else list(meds),
        "gaps": gaps,
        "runs": {r["id"]: r for r in runs},
        "insights": {"current": {"has_run": True, "stale": False},
                     "stale": {"has_run": True, "stale": True},
                     "never": {"has_run": False, "stale": False}}.get(insights, insights),
        "event_ids": ({r["ref"]: str(40 + i) for i, r in enumerate(recs)} if events else {}),
    }


def links_for(recs, runs=(), *, created="2026-09-15T09:00:00+00:00", lost=()) -> list[dict]:
    out = [link(r["ref"], created=created) for r in recs]
    out += [link(ref, created=created) for ref in lost]
    out += [link(f"swarm:{r['id']}", 7, created=created) for r in runs]
    return out


def approved(recs, question=CASE["title"], at="2026-09-16T09:00:00+00:00") -> dict:
    return {"approved_at": at, "refs": sorted(r["ref"] for r in recs), "question": question}


def sheet_row(case, step_rows, links, notes, st, w, *, questions=("Is it rising?",), version=1,
              released_at=None, created="2026-09-21T09:00:00+00:00", previous=None) -> dict:
    payload = sheet_mod.assemble(case, step_rows, links, notes, list(questions), [], state=st,
                                 world=w, generated_at=created, previous=previous)
    return {"id": f"sheet{version}", "case_id": case["id"], "version": version,
            "released_at": released_at, "created": created, "payload": payload}


def evaluate(recs=(), *, w=None, links=None, st=None, step_rows=None, notes=(), sheet=None,
             released_at="", case=None, runs=()):
    """runtime.evaluate on a hand-made world; returns the result with the
    steps also reachable by number: out["by"][3]."""
    case = case or CASE
    w = w if w is not None else world(recs, runs=runs)
    links = links if links is not None else links_for(recs, runs)
    st = st or state()
    step_rows = step_rows or steps()
    notes = list(notes)
    changed = None
    if sheet is not None:
        now = sheet_mod.inputs(case, step_rows, links, notes, st, w)
        changed = sheet_mod.changes((sheet.get("payload") or {}).get("inputs"), now)
    out = runtime.evaluate(case, step_rows, links, notes, sheet, st, w,
                           released_at=released_at, sheet_changes=changed)
    out["by"] = {s["n"]: s for s in out["steps"]}
    return out


def texts(items) -> str:
    return " | ".join(i["text"] for i in items)
