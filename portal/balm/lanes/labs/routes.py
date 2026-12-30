"""balm.lanes.labs.routes — API surface (CONTRACT §8 + brief).

All handlers are sync (Starlette threadpool). Auth/CSRF/Origin/CSP are core
middleware. Errors: ApiError from balm.core.web; ConsentRequired/JobNotFound/
AIUnavailable are mapped by the web layer.

Deleting a report never needs a consent (deleting your own data works with
every consent withdrawn). Audit rows carry counts, yes/no and fixed codes
only. The literature search behind an explanation carries the analyte
table's own name for a recognised test and fixed words, nothing else (see
literature_term).
"""
from __future__ import annotations

import json

from balm.core import audit as audit_mod
from balm.core import db as db_mod
from balm.core import docread
from balm.core import timeline as timeline_mod
from balm.core.lanes import CardSpec, Lane, Route
from balm.core.web import ApiError, NotFoundE, BadRequest, ok, raw, today_for

from .engine import analytes, fhir, pipeline, store
from .engine.explain import explain_fact

# The declared type of an upload, as the audit row may say it: one of these
# families, or "other". Never the text the browser sent.
_UPLOAD_FAMILIES = ("image", "application", "text")
# The whole text of the literature search behind an explanation.
LIT_QUERY = "{name} reference range clinical significance"

PANEL_ORDER = ["Complete Blood Count", "Metabolic Panel", "Lipid Panel", "Thyroid",
               "Cardiac & Critical", "Coagulation", "Blood Gas", "Iron Studies",
               "Urinalysis", "Drug Levels", "Tumor Markers", "Endocrine",
               "Vitamins", "Vitals", "Other"]


# ------------------------------------------------------------------ helpers
def _fact_public(sf: store.StoredFact) -> dict:
    f = sf.fact
    d = f.to_payload()
    d["fact_id"] = sf.id
    d["report_id"] = sf.report_id
    d["confirm_status"] = sf.confirm_status
    d["updated"] = sf.updated
    return d


def _report_public(r: dict) -> dict:
    return {"id": r["id"], "kind": r.get("kind") or r["source_kind"],
            "status": r["status"], "created": r["created"],
            "filename": r.get("filename"), "collected_at": r.get("collected_at"),
            "collected_first": r.get("collected_first"),
            "panel": r.get("panel"), "n_facts": r.get("n_facts"),
            "n_needs_confirm": r.get("n_needs_confirm"),
            "degraded_voter": r.get("degraded_voter", False),
            "error": r.get("error"), "job_id": r.get("job_id"),
            "ai_used": r.get("ai_used"), "pages_unchecked": r.get("pages_unchecked", 0),
            "scanned": bool(r.get("scanned")),
            "notes": r.get("notes", []),
            # lines read from the file and not stored as results (the page says how many)
            "left_out": int(r.get("n_left_out") or 0)}


def _get_report_or_404(rc, report_id: str) -> dict:
    r = store.get_report(rc.db, rc.ukey, rc.user.id, report_id)
    if r is None:
        raise NotFoundE("report not found")
    return r


# ------------------------------------------------------------------ upload
def h_upload(rc):
    rc.consent.require("store")
    files = rc.files()
    if not files:
        raise BadRequest("no files")
    out = []
    for up in files:
        if not up.data:
            out.append({"filename": up.filename, "error": "empty_file"})
            continue
        mime = up.mime or ""
        name = up.filename or "report"
        if mime in ("image/png", "image/jpeg") or name.lower().endswith(
                (".png", ".jpg", ".jpeg")):
            rc.consent.require("ai_processing")  # no non-AI path for images
        # the type kept with the stored file is what its bytes say it is (one
        # of docread's fixed kinds), never the text the browser declared
        blob = rc.blobs.put(rc.user.id, "labs_report", up.data,
                            mime=docread.sniff(up.data).mime, name_hint=name)
        report_id = store.new_id("r")
        store.save_report(rc.db, rc.ukey, rc.user.id, report_id,
                          source_kind="file", status="pending", job_id=None,
                          payload={"filename": name, "blob_id": blob.id})
        job_id = rc.jobs.submit("labs.intake", rc.user.id, {
            "report_id": report_id, "blob_id": blob.id, "filename": name,
            "mime": mime})
        store.set_report_job_id(rc.db, rc.user.id, report_id, job_id)
        family = mime.split("/")[0].strip().lower()
        rc.audit("labs.upload", target_type="labs_report", target_id=report_id,
                 meta={"bytes": min(len(up.data), 2_000_000_000),
                       "mime": family if family in _UPLOAD_FAMILIES else "other"})
        out.append({"filename": name, "report_id": report_id, "job_id": job_id,
                    "blob_id": blob.id})
    return ok(out)


def h_job_status(rc):
    job = rc.jobs.get(rc.path["job_id"], rc.user.id)  # JobNotFound -> 404
    return ok({"id": job.id, "kind": job.kind, "status": job.status,
               "progress": job.progress, "result": job.result, "error": job.error})


def h_retry(rc):
    body = rc.json()
    if rc.db.execute("SELECT 1 FROM labs_reports WHERE id=? AND user_id=?",
                     (body.get("report_id", ""), rc.user.id)).fetchone() is None:
        raise NotFoundE("report not found")
    rc.consent.require("store")
    report = _get_report_or_404(rc, body.get("report_id", ""))
    # a report read while the AI reader was down ("degraded": every value to check) can be
    # read again with the double-check; the values already confirmed or corrected stay
    if report.get("status") not in ("needs_review", "failed", "degraded"):
        raise BadRequest("report is not in a retryable state")
    if (report.get("kind") or report["source_kind"]) == "image":
        rc.consent.require("ai_processing")
    again = report.get("status") == "degraded"
    store.set_report_status(rc.db, rc.ukey, rc.user.id, report["id"], "pending",
                            {"error": None})
    job_id = rc.jobs.submit("labs.intake", rc.user.id, {
        "report_id": report["id"], "blob_id": report.get("blob_id"),
        "filename": report.get("filename") or "report", "mime": "",
        **({"keep_checked": True} if again else {})})
    store.set_report_job_id(rc.db, rc.user.id, report["id"], job_id)
    rc.audit("labs.retry", target_type="labs_report", target_id=report["id"], meta={})
    return ok({"report_id": report["id"], "job_id": job_id})


# ------------------------------------------------------------------ manual
def h_manual(rc):
    rc.consent.require("store")
    body = rc.json()
    rows = body.get("rows")
    if not isinstance(rows, list) or not rows:
        raise BadRequest("rows required")
    if len(rows) > 200:
        raise BadRequest("too many rows")
    collected = body.get("collected_at")
    if collected and not _iso_date(collected):
        raise BadRequest("collected_at must be YYYY-MM-DD")
    res = pipeline.manual_entry(rc.db, rc.ukey, rc.user.id,
                                collected_at=collected, panel=body.get("panel"),
                                rows=rows)
    rc.audit("labs.manual_add", target_type="labs_report",
             target_id=res["report_id"], meta={"n": res["facts"]})
    return ok(res, status=201)


def _iso_date(s: str) -> bool:
    import re
    return bool(re.match(r"^\d{4}-\d{2}-\d{2}$", s))


# ------------------------------------------------------------------ reads
def h_reports(rc):
    reports = store.list_reports(rc.db, rc.ukey, rc.user.id)
    return ok([_report_public(r) for r in reports])


def h_report(rc):
    r = _get_report_or_404(rc, rc.path["report_id"])
    sfs = store.facts_for_report(rc.db, rc.ukey, rc.user.id, r["id"])
    rc.audit("labs.view", target_type="labs_report", target_id=r["id"], meta={})
    return ok({"report": _report_public(r), "facts": [_fact_public(s) for s in sfs]})


def h_report_delete(rc):
    """DELETE /api/labs/reports/{report_id} — remove a report, every result
    read from it and the uploaded file (a mistaken upload, a wrong entry).

    Only a file uploaded to Labs is deleted with it: a report read from a
    Records document shares that document's file, which stays in Records.
    No consent is needed to delete."""
    r = _get_report_or_404(rc, rc.path["report_id"])
    fact_ids = [f.id for f in
                store.facts_for_report(rc.db, rc.ukey, rc.user.id, r["id"])]
    n = len(fact_ids)
    store.delete_report(rc.db, rc.user.id, r["id"])
    blob_id = r.get("blob_id")
    file_deleted = False
    if blob_id:
        try:
            if rc.blobs.meta(rc.user.id, blob_id).kind == "labs_report":
                rc.blobs.delete(rc.user.id, blob_id)
                file_deleted = True
        except Exception:  # noqa: BLE001 — file already gone: rows are deleted
            file_deleted = False
    rc.audit("labs.report_delete", target_type="labs_report",
             target_id=r["id"], meta={"n": n, "file": file_deleted})
    # the report and the confirmed / corrected values read from it leave the
    # timeline with it
    timeline_mod.remove(rc.user.id, card="labs", ref_type="labs_report", ref_id=r["id"])
    for fact_id in fact_ids:
        timeline_mod.remove(rc.user.id, card="labs", ref_type="labs_fact", ref_id=fact_id)
    return ok({"deleted": r["id"], "results_deleted": n,
               "file_deleted": file_deleted})


def h_results(rc):
    latest = store.latest_by_group(rc.db, rc.ukey, rc.user.id)
    groups = [_fact_public(s) for s in latest]
    groups.sort(key=lambda g: (PANEL_ORDER.index(g.get("panel"))
                               if g.get("panel") in PANEL_ORDER else 99,
                               g.get("name", "")))
    return ok(groups)


def h_analyte(rc):
    group = rc.path["group"]
    sfs = store.series(rc.db, rc.ukey, rc.user.id, group)
    if not sfs:
        raise NotFoundE("no data for this analyte")
    return ok({"group": group,
               "facts": [_fact_public(s) for s in sfs],
               "unit": sfs[-1].fact.canonical_unit or sfs[-1].fact.unit_raw})


def h_confirm_queue(rc):
    q = store.confirm_queue(rc.db, rc.ukey, rc.user.id)
    return ok([_fact_public(s) for s in q])


def h_summary(rc):
    return ok(store.summary(rc.db, rc.ukey, rc.user.id))


def card_summary(rc) -> dict:
    s = store.summary(rc.db, rc.ukey, rc.user.id)
    rows = [
        {"label": "Latest results", "value": s["latest_panel_date"] or "—"},
        {"label": "Tests tracked", "value": str(s["analytes_tracked"])},
        {"label": "Outside usual range", "value": str(s["out_of_range"])},
    ]
    if s["not_compared"]:
        # so that "0 outside" is never read as "all inside"
        rows.append({"label": "Not compared with a range",
                     "value": str(s["not_compared"])})
    if s["needs_confirmation"]:
        rows.append({"label": "Values to check",
                     "value": str(s["needs_confirmation"])})
    badge = None
    if s["critical"]:
        badge = {"text": "critical value", "tone": "fail"}
    elif s["critical_to_check"]:
        badge = {"text": "critical value to check", "tone": "fail"}
    elif s["needs_confirmation"]:
        badge = {"text": "values to check", "tone": "hold"}
    elif s["analytes_tracked"]:
        badge = {"text": "up to date", "tone": "pass"}
    return {
        "kind": "labs", "title": "Labs",
        "rows": rows[:6], "badge": badge,
        "source": "balm.lanes.labs", "as_of": s["latest_panel_date"],
        "stale": False, "error": None,
    }


# ------------------------------------------------------------------ confirm
def _split_typed_unit(value: str, unit: str | None) -> tuple[str, str | None]:
    import re
    from .engine.units import lookup_unit
    m = re.match(r"^((?:<=|>=|<|>|≤|≥)?\s*[+-]?\d[\d,]*(?:\.\d+)?)\s*(\S.*)$", value)
    if m and lookup_unit(m.group(2).strip()):
        return m.group(1).replace(" ", ""), m.group(2).strip()
    return value, unit


def _report_kind(rc, report_id: str) -> str | None:
    r = store.get_report(rc.db, rc.ukey, rc.user.id, report_id)
    return (r.get("kind") or r.get("source_kind")) if r else None


def h_confirm(rc):
    body = rc.json()
    fact_id = rc.path["fact_id"]
    if rc.db.execute("SELECT 1 FROM labs_facts WHERE id=? AND user_id=?",
                     (fact_id, rc.user.id)).fetchone() is None:
        raise NotFoundE("fact not found")
    rc.consent.require("store")
    sf = store.get_fact(rc.db, rc.ukey, rc.user.id, fact_id)  # None -> 404 below
    if sf is None:
        raise NotFoundE("fact not found")
    action = body.get("action")
    if action not in ("confirm", "correct"):
        raise BadRequest("action must be confirm or correct")
    fact = sf.fact
    original = None
    if action == "correct":
        new_value = str(body.get("value") or "").strip()
        if not new_value:
            raise BadRequest("value required for correct")
        original = {"value_raw": fact.value_raw, "unit_raw": fact.unit_raw,
                    "number": fact.number, "canonical_value": fact.canonical_value}
        new_unit = body.get("unit") or fact.unit_raw
        if not body.get("unit"):
            # "101 mg/dL" typed into the value box: the number is the value and the rest
            # its unit (stored as the word "101 mg/dL", it left the trend and every check)
            new_value, new_unit = _split_typed_unit(new_value, new_unit)
        from .engine.normalize import finalize, prepare
        from .engine.rows import Row
        # What the report printed stays the report's: its range and, when it
        # printed one, its flag. A flag BALM worked out from the old value is
        # NOT handed back as if printed (it used to be, and a printed flag
        # wins: potassium 41 corrected to 4.1 stayed "very high"). The flag,
        # the critical mark and the unit doubts are worked out again from the
        # corrected value, against the same ranges a first read would use.
        # A flag the AI reader gave (a value only it read, or any value of a photo,
        # where both readings are the model's) belongs to its reading of the value: it
        # goes with the value it was given for (a misread 7.4 "HH" corrected to 4.1 kept
        # "Very high"). Only a flag the line parser read from the report's text stays.
        printed = fact.flag_printed
        if "model_only" in (fact.confirm_reasons or []) or _report_kind(rc, sf.report_id) == "image":
            printed = None
        row = Row(name_raw=fact.name_raw, value_raw=new_value, unit_raw=new_unit,
                  range_raw=fact.range_raw, flag_raw=body.get("flag") or printed,
                  page=fact.page, line_no=fact.line_no,  # still the same row of the report
                  conf=1.0, collected=fact.collected, panel_hint=fact.panel,
                  note=(fact.note + "; " if fact.note else "") + "human corrected")
        p = prepare(row)
        kept = analytes.BY_KEY.get(fact.key)
        if kept is not None and (p.entry is None or p.entry.group != kept.group):
            # a correction changes the value, never which test it is (the
            # name alone can resolve to another test once the report's
            # section is gone: urine glucose would be held to blood glucose)
            p.entry = kept
        keep_reasons = [r for r in fact.confirm_reasons
                        if r in ("unmapped_analyte", "mapping_uncertain")]
        prefs = store.get_prefs(rc.db, rc.ukey, rc.user.id)
        fact = finalize(p, sex=prefs.get("sex"), age_years=pipeline._age(prefs.get("birth_year")),
                        panel_hint=fact.panel, extra_reasons=keep_reasons, conf=1.0)
        fact.original = original
    else:
        fact.needs_confirm = False
        fact.confirm_reasons = []
        fact.note = (fact.note + "; " if fact.note else "") + "human confirmed"
    confirm_status = "corrected" if action == "correct" else "confirmed"
    store.update_fact(rc.db, rc.ukey, rc.user.id, fact_id, fact, confirm_status)
    rc.audit("labs.confirm" if action == "confirm" else "labs.correct",
             target_type="labs_fact", target_id=fact_id,
             meta={"correct": action == "correct"})
    timeline_mod.emit(rc.user.id, card="labs",
                      kind="value_confirmed" if action == "confirm" else "value_corrected",
                      # no collection date: the person's own day, not the
                      # UTC day (which is already tomorrow in the evening)
                      occurred_at=fact.collected or today_for(rc),
                      title=(f"{fact.name}: value "
                             + ("corrected" if action == "correct" else "confirmed")),
                      ref_type="labs_fact", ref_id=fact_id)
    fresh = store.get_fact(rc.db, rc.ukey, rc.user.id, fact_id)
    return ok(_fact_public(fresh))


# ------------------------------------------------------------------ explain
def literature_term(fact) -> str | None:
    """The only words about a result that may go to the literature service:
    the analyte table's own name for a test BALM recognised. A test it did not
    recognise has no such name (its label is what the report or the person
    wrote, and that can hold anything), so nothing is searched for it."""
    entry = analytes.BY_KEY.get(getattr(fact, "key", None))
    if entry is None:
        return None
    return entry.display.split("[")[0].strip() or None


class _TableNameLit:
    """The literature client as an explanation may use it: one kind of search,
    whose text is built here from the table name. Whatever query the caller
    hands over is not sent."""

    def __init__(self, lit, term: str | None):
        self._lit = lit
        self._term = term

    def search(self, _query, **kw):
        if self._term is None:
            return []
        return self._lit.search(LIT_QUERY.format(name=self._term), **kw)


class _ExplainContext:
    """This request as explain_fact sees it: the same in everything except
    the literature client."""

    def __init__(self, rc, lit):
        self._rc = rc
        self.lit = lit

    def __getattr__(self, name):
        return getattr(self._rc, name)


def h_explain(rc):
    body = rc.json()
    fact_id = str(body.get("fact_id") or "")
    # An ownership-only lookup keeps foreign and nonexistent rows identical;
    # consent is enforced before decrypting any clinical payload.
    if rc.db.execute("SELECT 1 FROM labs_facts WHERE id=? AND user_id=?",
                     (fact_id, rc.user.id)).fetchone() is None:
        raise NotFoundE("fact not found")
    rc.consent.require("ai_processing")
    rc.consent.require("literature")
    sf = store.get_fact(rc.db, rc.ukey, rc.user.id, fact_id)
    if sf is None:
        raise NotFoundE("fact not found")
    payload = _fact_public(sf)
    # the change and any newer result, worked out now from the test's results (the
    # stored payload's change is always empty: only store.series works it out)
    newer = None
    if sf.fact.group != store.UNMAPPED_GROUP:
        series = store.series(rc.db, rc.ukey, rc.user.id, sf.fact.group)
        me = next((s for s in series if s.id == sf.id), None)
        payload["delta"] = me.fact.delta if me is not None else None
        later = [s for s in series if s.id != sf.id and s.fact.collected and sf.fact.collected
                 and s.fact.collected > sf.fact.collected]
        if later:
            from .engine.explain import value_words
            last = later[-1].fact
            newer = {"value": value_words(last.to_payload()), "collected": last.collected}
    lit = _TableNameLit(rc.lit, literature_term(sf.fact))
    result = explain_fact(_ExplainContext(rc, lit), payload,
                          literature_term=literature_term(sf.fact), newer=newer)
    return ok(result)


# ------------------------------------------------------------------ FHIR
def h_fhir(rc):
    report_id = rc.path.get("report_id") or rc.query.get("report_id")
    if report_id:
        r = _get_report_or_404(rc, report_id)
        report_id = r["id"]  # the stored id, not the text of the request
        sfs = store.facts_for_report(rc.db, rc.ukey, rc.user.id, report_id)
        name = f"balm-labs-{report_id}.json"
    else:
        sfs = store.all_facts(rc.db, rc.ukey, rc.user.id)
        name = "balm-labs-all.json"
    facts = [sf.fact for sf in sfs]
    b = fhir.bundle(facts, ids=[sf.id for sf in sfs])  # each result named by its own id
    if report_id:
        rc.audit("labs.fhir_export", target_type="labs_report", target_id=report_id,
                 meta={"n": len(facts)})
    else:
        rc.audit("labs.fhir_export", target_type="labs", meta={"n": len(facts)})
    return raw(fhir.to_json(b), "application/fhir+json", download_name=name)


# ------------------------------------------------------------------ audit view
def h_audit(rc):
    events = audit_mod.for_subject(rc.user.id, limit=100)
    labs_events = [e for e in events if str(e.get("action", "")).startswith("labs.")]
    return ok(labs_events)


# ------------------------------------------------------------------ prefs
def h_prefs_get(rc):
    return ok(store.get_prefs(rc.db, rc.ukey, rc.user.id))


def h_prefs_set(rc):
    rc.consent.require("store")
    body = rc.json()
    sex = body.get("sex")
    if sex not in (None, "M", "F"):
        raise BadRequest("sex must be M or F")
    birth_year = body.get("birth_year")
    if birth_year is not None:
        try:
            birth_year = int(birth_year)
        except (TypeError, ValueError):
            raise BadRequest("birth_year must be an integer")
        if not 1900 <= birth_year <= 2030:
            raise BadRequest("birth_year out of range")
    prefs = {"sex": sex, "birth_year": birth_year}
    store.set_prefs(rc.db, rc.ukey, rc.user.id, prefs)
    rc.audit("labs.prefs_set", meta={"updated": True})
    return ok(prefs)


# ------------------------------------------------------------------ timeline
def h_timeline(rc):
    events = timeline_mod.list(rc.user.id, cards=["labs"], limit=100)
    return ok(events)


# ------------------------------------------------------------------ export hook (E1)
def export_hook(rc) -> dict:
    # every report, not the newest 500 (SQLite: LIMIT -1 is no limit), and
    # what the person told Labs about themselves (sex, birth year)
    reports = store.list_reports(rc.db, rc.ukey, rc.user.id, limit=-1)
    facts = store.all_facts(rc.db, rc.ukey, rc.user.id)
    data = {"reports": [_report_public(r) for r in reports],
            "facts": [_fact_public(s) for s in facts],
            "prefs": store.get_prefs(rc.db, rc.ukey, rc.user.id)}
    bundle_json = fhir.bundle([sf.fact for sf in facts], ids=[sf.id for sf in facts])
    rc.audit("labs.export_account", meta={"n": len(facts)})
    return {
        "labs.json": json.dumps(data, indent=2, ensure_ascii=False).encode(),
        "labs-fhir-bundle.json": fhir.to_json(bundle_json),
    }


def h_table(rc):
    """Local analyte table stats (transparency for the person)."""
    return ok({"entries": analytes.n_entries(),
               "ranges": len(analytes.RANGES),
               "criticals": len(analytes.CRITICALS)})


def build_lanes() -> Lane:
    routes = [
        Route("POST", "upload", h_upload, upload=True),
        Route("GET", "jobs/{job_id}", h_job_status),
        Route("POST", "retry", h_retry),
        Route("POST", "manual", h_manual),
        Route("GET", "reports", h_reports),
        Route("GET", "reports/{report_id}", h_report),
        Route("DELETE", "reports/{report_id}", h_report_delete),
        Route("GET", "reports/{report_id}/fhir", h_fhir),
        Route("GET", "results", h_results),
        Route("GET", "analytes/{group}", h_analyte),
        Route("GET", "confirm-queue", h_confirm_queue),
        Route("GET", "summary", h_summary),
        Route("POST", "facts/{fact_id}/confirm", h_confirm),
        Route("POST", "explain", h_explain),
        Route("GET", "fhir", h_fhir),
        Route("GET", "audit", h_audit),
        Route("GET", "timeline", h_timeline),
        Route("GET", "prefs", h_prefs_get),
        Route("PUT", "prefs", h_prefs_set),
        Route("GET", "table", h_table),
    ]
    return Lane(
        id="labs",
        title="Labs",
        card=CardSpec(kind="labs", title="Labs", summary=card_summary),
        routes=routes,
        migrations=store.MIGRATIONS,
        jobs={"labs.intake": pipeline.intake_job},
        on_startup=store.migrate_at_rest,
        export=export_hook,
        on_user_delete=store.on_user_delete,
    )
