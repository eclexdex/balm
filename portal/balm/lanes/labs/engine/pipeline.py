"""balm.lanes.labs.engine.pipeline — the intake job.

kind "labs.intake": blob -> text -> voters -> agreement -> normalization ->
store -> timeline + audit. Progress is reported through JobContext.progress.

Degradation policy (visible, never silent):
  - voter B (model) unavailable (gate down) or ai_processing consent missing:
    PDF/CSV still ingest through the deterministic parser, but EVERY row lands
    in the confirm queue (reason ai_unavailable_single_voter) and the report is
    marked status="degraded" with degraded_voter=True.
  - images have no non-AI path: the report is marked status="needs_review"
    with error="ai_unavailable" and zero facts; the person can retry.

Not every PDF or photo is a lab report. When nothing read from one is a test
this lane knows by name (a visit letter, an invoice), the rows are NOT stored
as "results to confirm": the report is marked status="needs_review" with
error="not_a_lab_report" and zero facts, and the person is told so.
"""
from __future__ import annotations

import re

from balm.core import consent as consent_mod
from balm.core import db as db_mod
from balm.core import timeline as timeline_mod

from . import csvread, modelvoter, parse, pdf_text, store, trend
from .agree import agree, lend_specimen, single_voter_rows
from .normalize import Fact

_PURPOSE = "labs.extraction"
# the note that says a line of the file was read and not stored as a result
LEFT_OUT_KIND = "not_a_result"


def looks_like_lab_report(facts: list) -> bool:
    """True when at least one extracted row is a lab test this lane knows.

    The parser will happily read "Invoice number 20481" or "Total 16.25" as
    name/value rows; none of them maps to an analyte. A real lab report has at
    least one row that does. This is a deterministic check on the finished
    fact list (it never calls a model and changes no voter).
    """
    return any(f.group != "unmapped" for f in facts)


# units that are not a lab result's (vital signs; a percentage is on invoices too)
_NOT_LAB_UNITS = {"kg", "cm", "[lb_av]", "[in_i]", "/min", "mm[Hg]", "Cel", "[degF]", "%"}


def reads_like_results(facts: list) -> bool:
    """Rows printed as results although BALM knows none of their names (a report in another
    language): at least three numbers, each with a lab unit BALM recognises. Read by the AI
    reader too, they are kept as unrecognised results to check, not refused as "not a lab
    report" (a Spanish report was, with every row read)."""
    return sum(1 for f in facts if f.value_kind in ("number", "comparator") and f.unit_ucum
               and f.unit_ucum not in _NOT_LAB_UNITS) >= 3


def intake_job(ctx) -> dict:
    payload = ctx.payload
    user_id = ctx.user_id
    report_id = payload["report_id"]
    blob_id = payload["blob_id"]
    filename = payload.get("filename") or "report"
    mime = payload.get("mime") or ""
    csv_mapping = payload.get("csv_mapping")
    # a report read while the AI reader was down, read again: the values the person has
    # already confirmed or corrected stay as they are (routes.h_retry)
    keep_checked = bool(payload.get("keep_checked"))

    con = db_mod.get_db()
    with db_mod.tx(con):
        store._require_active(con, user_id)
        if con.execute("SELECT 1 FROM labs_reports WHERE id=? AND user_id=?",
                       (report_id, user_id)).fetchone() is None:
            raise ValueError("labs_report_unavailable")
        store_ok = consent_mod.is_allowed(user_id, "store")
        if not store_ok:
            con.execute("UPDATE labs_reports SET status='failed' WHERE id=? AND user_id=?",
                        (report_id, user_id))
    if not store_ok:
        raise ValueError("consent_required")
    prefs = store.get_prefs(con, ctx.ukey, user_id)
    sex = prefs.get("sex")
    age_years = _age(prefs.get("birth_year"))

    ctx.progress(5, "reading file")
    data = ctx.blobs.get(user_id, blob_id)

    kind = _kind_of(filename, mime, data)
    ai_ok = consent_mod.is_allowed(user_id, "ai_processing")

    ctx.progress(20, "extracting text")
    facts: list[Fact] = []
    degraded_voter = False
    model_read = False          # the model voter read the whole report
    unchecked: set[int] = set()  # pages the model voter could not read
    notes: list[dict] = []
    collected_hint = None
    scanned = False             # a PDF with no text layer (a scan): nothing for either reader

    def model_progress(done, total):
        ctx.progress(50 + int(30 * done / max(total, 1)), f"model voter: part {done} of {total}")

    def vote(va, page_texts, head_lines):
        """Both voters over every page: the model reads the report piece by
        piece (modelvoter.chat_rows_pages), so a long report is read whole and
        a piece it cannot read leaves only that piece's rows unchecked."""
        nonlocal degraded_voter, model_read, unchecked
        if not ai_ok:
            degraded_voter = True
            return single_voter_rows(va, sex=sex, age_years=age_years)
        ctx.progress(50, "model voter")
        try:
            vb, unchecked, n = modelvoter.chat_rows_pages(
                ctx.ai, page_texts, purpose=_PURPOSE, user_id=user_id,
                progress=model_progress, head_lines=head_lines)
        except Exception:  # noqa: BLE001
            vb, unchecked, n = [], set(range(1, len(page_texts) + 1)), 0
        if n == 0 or unchecked >= set(range(1, len(page_texts) + 1)):
            degraded_voter = True
            return single_voter_rows(va, sex=sex, age_years=age_years)
        model_read = not unchecked
        degraded_voter = bool(unchecked)
        checked = [r for r in va if r.page not in unchecked]
        rest = [r for r in va if r.page in unchecked]
        # a model row that names no panel is the same printed line as the parser's row of
        # that name and value: it takes that row's specimen
        lend_specimen(vb, checked, pages={pages[0]: set(pages) for pages, _text in
                                          modelvoter.pieces(page_texts, head_lines=head_lines)})
        return (agree(checked, vb, sex=sex, age_years=age_years, notes=notes, drop_unknown_a=True)
                + single_voter_rows(rest, sex=sex, age_years=age_years))

    if kind == "pdf":
        try:
            dt = pdf_text.to_doc_text(data)
        except Exception:
            kind = "image"  # not a readable PDF: try the vision path
        else:
            collected_hint = dt.collected_hint
            scanned = sum(len(ln) for page in dt.pages for ln in page) < 20
            # a results table is read by where its cells sit (trend.py); the
            # line parser reads every other page
            t_rows, t_pages, t_notes = trend.read_tables(dt)
            va, notes = parse.parse_pages(dt, skip_pages=t_pages)
            drawn = _collected_lines(dt)
            if len({d for _p, _i, d in drawn}) > 1:
                # several reports in one file (two labs' reports, a merged download): each
                # row takes the collection date printed above it, not the file's first one
                collected_hint = None
                _date_by_nearest_line(va, drawn)
            va, notes = va + t_rows, notes + t_notes
            facts = vote(va, _page_texts(dt), modelvoter._HEADER_LINES)

    if kind == "csv":
        va, mapping = csvread.read_csv(data, csv_mapping)
        for r in va:
            r.page = 1
        # the model reads the file itself (in pieces, its header line repeated), so its
        # reading is a second one: given the reader's own rows, it could only echo them,
        # and every value, the wrong column's too, was "agreed" (bug hunt 24 November, P3)
        facts = vote(va, [csvread.file_text(data)], 1)

    if kind == "image":
        if not ai_ok:
            store.set_report_status(con, ctx.ukey, user_id, report_id, "needs_review",
                                    {"error": "consent_required",
                                     "degraded_voter": True})
            return {"report_id": report_id, "facts": 0, "needs_confirm": 0,
                    "status": "needs_review", "error": "consent_required",
                    "degraded": True}
        ctx.progress(40, "vision voter A")
        try:
            va = modelvoter.vision_rows(ctx.ai, data, purpose=_PURPOSE,
                                        user_id=user_id, which=0)
            ctx.progress(70, "vision voter B")
            vb = modelvoter.vision_rows(ctx.ai, data, purpose=_PURPOSE,
                                        user_id=user_id, which=1)
        except Exception as e:
            store.set_report_status(con, ctx.ukey, user_id, report_id, "needs_review",
                                    {"error": "ai_unavailable",
                                     "degraded_voter": True,
                                     "error_detail": type(e).__name__})
            return {"report_id": report_id, "facts": 0, "needs_confirm": 0,
                    "status": "needs_review", "error": "ai_unavailable",
                    "degraded": True}
        # one read named the panel and the other did not: the same line is the same test
        lend_specimen(va, vb)
        lend_specimen(vb, va)
        facts = agree(va, vb, sex=sex, age_years=age_years,
                      voter_a="vision-A", voter_b="vision-B")

    unknown_but_results = (kind == "image" or model_read) and reads_like_results(facts)
    if (kind in ("pdf", "image") and not looks_like_lab_report(facts) and not unknown_but_results) \
            or (kind == "csv" and not facts):
        # Nothing read from it is a test this lane knows: keep no junk
        # "results". It is "not a lab report" only when both readers read all
        # of it (the AI reader too) and found none; when the AI reader was off,
        # down or read only part of it, the layout may simply be one the
        # parser does not know, and the person is told that instead (E36).
        # (a spreadsheet nothing was read from is "no_results_read": it ended "done",
        # "0 results added.")
        error = "not_a_lab_report" if (kind == "image" or (kind == "pdf" and model_read)) else "no_results_read"
        _forget_earlier_read(con, user_id, report_id, keep=_checked(con, ctx.ukey, user_id, report_id)
                             if keep_checked else ())
        if scanned:
            # a scan has no text for either reader: the AI reader was not the reason, and
            # reading it again repeats the same (the page says so, and what to do instead)
            degraded_voter = False
        store.set_report_status(con, ctx.ukey, user_id, report_id, "needs_review", {
            "filename": filename, "error": error, "kind": kind,
            "blob_id": blob_id, "n_facts": 0, "n_needs_confirm": 0,
            "degraded_voter": degraded_voter, "ai_used": ai_ok, "scanned": scanned})
        from balm.core import audit as audit_mod
        audit_mod.record(user_id, "labs.extract", subject_user_id=user_id,
                         target_type="labs_report", target_id=report_id,
                         meta={"n": 0, "confirm": 0, "kind": kind,
                               "degraded": degraded_voter,
                               "refused": error})
        ctx.progress(100, "done")
        return {"report_id": report_id, "facts": 0, "needs_confirm": 0,
                "status": "needs_review", "error": error,
                "degraded": degraded_voter, "ai_used": ai_ok, "kind": kind, "scanned": scanned}

    ctx.progress(85, "normalizing")
    n_confirm = sum(1 for f in facts if f.needs_confirm)
    panel = _panel_of(facts)
    # A report prints its collection date once, in the header. Rows that carry
    # no date of their own take the report's, so each result has a date in
    # the results table and a place on the trend chart.
    if collected_hint:
        for f in facts:
            if not f.collected:
                f.collected = collected_hint
    # The report is dated by its collection line; a file whose results carry several
    # dates (a cumulative printout, two reports in one file) by its newest, with the
    # span kept: dated by the first row, a printout up to October showed April as its
    # "latest results" (bug hunt 24 November, P12).
    days = sorted({f.collected for f in facts if f.collected})
    collected_at = collected_hint or (days[-1] if days else None)
    collected_first = days[0] if len(days) > 1 else None

    kept = _checked(con, ctx.ukey, user_id, report_id) if keep_checked else []
    if kept:
        # a value read again that the person has already checked is theirs: the new read
        # of the same row is not stored beside it
        facts = [f for f in facts if not any(_same_row(f, k.fact) for k in kept)]
        n_confirm = sum(1 for f in facts if f.needs_confirm) + sum(1 for k in kept if k.fact.needs_confirm)
    _forget_earlier_read(con, user_id, report_id, keep=kept)
    store.save_facts(con, ctx.ukey, user_id, report_id, facts)

    status = "degraded" if degraded_voter else "done"
    # lines read from the file and not stored as results (agree: a line with no unit, range
    # or flag under a name BALM does not know, which the AI reader did not give either).
    # Counted in full: the notes kept with the report stop at 20. The page says how many.
    n_left_out = sum(1 for n in notes if n.get("kind") == LEFT_OUT_KIND)
    store.set_report_status(con, ctx.ukey, user_id, report_id, status, {
        "filename": filename,
        "collected_at": collected_at,
        "collected_first": collected_first,
        "panel": panel,
        "n_facts": len(facts) + len(kept),
        "n_needs_confirm": n_confirm,
        "degraded_voter": degraded_voter,
        "notes": notes[:20],
        "n_notes": len(notes),
        "n_left_out": n_left_out,
        "pages_unchecked": len(unchecked),
        "blob_id": blob_id,
        "kind": kind,
    })

    ctx.progress(95, "recording")
    timeline_mod.emit(
        user_id, card="labs",
        kind="report_ingested" if kind != "manual" else "manual_entry",
        occurred_at=collected_at or db_mod.now_iso()[:10],
        title=(f"Lab report added: {len(facts)} "
               f"result{'' if len(facts) == 1 else 's'}"
               + (f", {n_confirm} to check" if n_confirm else "")
               + (" (the AI double-check was unavailable)"
                  if degraded_voter else "")),
        ref_type="labs_report", ref_id=report_id)

    from balm.core import audit as audit_mod
    audit_mod.record(user_id, "labs.extract", subject_user_id=user_id,
                     target_type="labs_report", target_id=report_id,
                     meta={"n": len(facts), "confirm": n_confirm,
                           "kind": kind, "degraded": degraded_voter,
                           "unchecked": len(unchecked)})
    ctx.progress(100, "done")
    return {"report_id": report_id, "facts": len(facts), "needs_confirm": n_confirm,
            "status": status, "degraded": degraded_voter, "left_out": n_left_out}


def _checked(con, ukey, user_id: str, report_id: str) -> list:
    """The report's values the person has confirmed or corrected."""
    return [sf for sf in store.facts_for_report(con, ukey, user_id, report_id)
            if sf.confirm_status in ("confirmed", "corrected")]


def _same_row(new: Fact, old: Fact) -> bool:
    """The new read of a row the earlier read stored: the same test, page, line and day,
    and the value as it was read then (before any correction)."""
    then = (old.original or {}).get("value_raw", old.value_raw)
    return (new.key == old.key and new.page == old.page and new.line_no == old.line_no
            and (new.collected or None) == (old.collected or None) and new.value_raw == then)


def _forget_earlier_read(con, user_id: str, report_id: str, keep=()) -> None:
    """Reading a report again (a retry, or a job picked up after a restart)
    replaces what an earlier read of it stored. The earlier values go, and
    with them what the timeline says about them: the "value confirmed" and
    "value corrected" entries, which point at values that no longer exist
    (the new values get new ids), and the earlier "Lab report added" entry,
    whose counts are those of the earlier read. The read that follows adds
    its own entry when it finds results. Nothing to forget on a first read."""
    keep_ids = {sf.id for sf in keep}
    old_facts = [f for f in store.fact_ids_for_report(con, user_id, report_id) if f not in keep_ids]
    store.delete_facts_for_report(con, user_id, report_id, keep=keep_ids)
    for fact_id in old_facts:
        timeline_mod.remove(user_id, card="labs", ref_type="labs_fact", ref_id=fact_id)
    timeline_mod.remove(user_id, card="labs", ref_type="labs_report", ref_id=report_id)


def manual_entry(con, ukey, user_id: str, *, collected_at: str | None, panel: str | None,
                 rows: list[dict]) -> dict:
    """Manual rows: the person is the source; no voters, human-confirmed."""
    from .loinc_table import clean_label
    from .rows import Row
    from . import analytes

    prefs = store.get_prefs(con, ukey, user_id)
    sex, age = prefs.get("sex"), _age(prefs.get("birth_year"))
    facts: list[Fact] = []
    for r in rows:
        name = str(r.get("name") or "").strip()
        value = str(r.get("value") or "").strip()
        if not name or not value:
            continue
        cl = clean_label(name)
        cands = analytes.lookup_alias(cl.clean) or analytes.lookup_alias_fuzzy(cl.clean)
        conf = 0.97 if cands else 0.3
        row = Row(name_raw=cl.clean, value_raw=value, unit_raw=r.get("unit") or None,
                  range_raw=r.get("range") or None, flag_raw=r.get("flag") or None,
                  conf=conf, collected=collected_at, panel_hint=panel,
                  note=r.get("note") or None)
        facts.append(_finalize_manual(row, sex=sex, age_years=age))
    report_id = store.new_id("r")
    store.save_report(con, ukey, user_id, report_id, source_kind="manual",
                      status="done", job_id=None, payload={
                          "filename": "manual entry",
                          "collected_at": collected_at,
                          "panel": panel,
                          "n_facts": len(facts),
                          "n_needs_confirm": sum(1 for f in facts if f.needs_confirm),
                          "entered": "human"})
    store.save_facts(con, ukey, user_id, report_id, facts)
    # manual facts are human-confirmed for the VALUE; mapping doubts stay open
    _mark_confirmed(con, ukey, user_id, report_id, facts)
    timeline_mod.emit(user_id, card="labs", kind="manual_entry",
                      occurred_at=collected_at or db_mod.now_iso()[:10],
                      title=(f"Lab results added by hand: {len(facts)} "
                             f"result{'' if len(facts) == 1 else 's'}"),
                      ref_type="labs_report", ref_id=report_id)
    return {"report_id": report_id, "facts": len(facts)}


def _finalize_manual(row, *, sex, age_years) -> Fact:
    """Manual rows: value accepted as entered (human source); finalize() still
    adds mapping/unit reasons (unmapped_analyte, mapping_uncertain, unit_missing)
    which DO require confirmation even for manual entry."""
    from .normalize import finalize, prepare
    p = prepare(row)
    return finalize(p, sex=sex, age_years=age_years, panel_hint=row.panel_hint)


_MAPPING_REASONS = ("unmapped_analyte", "mapping_uncertain", "unit_missing",
                    "unit_incompatible")


def _mark_confirmed(con, ukey, user_id: str, report_id: str, facts: list[Fact]) -> None:
    """Manual entry confirms the VALUE; only mapping/unit doubts stay open."""
    rows = con.execute(
        "SELECT id, payload_enc FROM labs_facts WHERE user_id=? AND report_id=?",
        (user_id, report_id)).fetchall()
    for row in rows:
        payload = ukey.open_json(row["payload_enc"], f"labs:fact:{user_id}:{row['id']}")
        fact = _fact_from_payload(payload)
        keep = [r for r in fact.confirm_reasons if r in _MAPPING_REASONS]
        fact.confirm_reasons = keep
        fact.needs_confirm = bool(keep)
        _update_payload(con, ukey, user_id, row["id"], fact, "human")


def _fact_from_payload(payload: dict) -> Fact:
    delta = payload.pop("delta", None)
    payload.pop("fact_id", None)
    payload.pop("report_id", None)
    f = Fact(**{k: v for k, v in payload.items() if k in Fact.__dataclass_fields__})
    f.delta = delta
    return f


def _update_payload(con, ukey, user_id: str, fact_id: str, fact: Fact,
                    confirm_status: str) -> None:
    # the flag is sealed with the row's other facts (store.write_fact)
    store.write_fact(con, ukey, user_id, fact_id, fact, confirm_status)


def _kind_of(filename: str, mime: str, data: bytes) -> str:
    name = filename.lower()
    if mime in ("image/png", "image/jpeg") or name.endswith((".png", ".jpg", ".jpeg")):
        return "image"
    if name.endswith(".csv") or name.endswith(".tsv") or "csv" in mime:
        return "csv"
    if data[:5] == b"%PDF-" or name.endswith(".pdf") or "pdf" in mime:
        return "pdf"
    # text-ish?
    try:
        txt = data[:4000].decode("utf-8")
        if "," in txt.splitlines()[0]:
            return "csv"
    except Exception:
        pass
    return "pdf"  # let pdfium decide; falls to image on failure


def _text_of(dt) -> str:
    return "\n".join(ln for _p, _i, ln in dt.lines())


def _page_texts(dt) -> list[str]:
    """Each page as the model voter reads it: as printed, columns kept apart
    (trend.layout_text), or its text lines when there are no positions."""
    if dt.words and len(dt.words) == len(dt.pages):
        return [trend.layout_text(ws) or "\n".join(lines)
                for ws, lines in zip(dt.words, dt.pages)]
    return ["\n".join(lines) for lines in dt.pages]


def _panel_of(facts: list[Fact]) -> str | None:
    for f in facts:
        if f.panel:
            return f.panel
    return None


def _first_collected(facts: list[Fact]) -> str | None:
    for f in facts:
        if f.collected:
            return f.collected
    return None


def _collected_lines(dt) -> list[tuple[int, int, str]]:
    """(page, line, ISO day) of every collection-date line of the file."""
    out = []
    for pno, i, ln in dt.lines():
        m = pdf_text._DATE_LINE_RE.search(ln)
        iso = pdf_text._to_iso(m.group("d")) if m else None
        if iso:
            out.append((pno, i, iso))
    return out


def _date_by_nearest_line(rows, drawn) -> None:
    """Each undated row takes the date of the nearest collection line above it (on its page
    or an earlier one); a row above every such line stays undated."""
    for r in rows:
        if r.collected:
            continue
        above = [d for p, i, d in drawn if (p, i) <= (r.page, r.line_no)]
        if above:
            r.collected = above[-1]


def _age(birth_year) -> int | None:
    if not birth_year:
        return None
    m = re.match(r"^(19|20)\d{2}$", str(birth_year))
    if not m:
        return None
    import datetime as _dt
    return _dt.date.today().year - int(birth_year)
