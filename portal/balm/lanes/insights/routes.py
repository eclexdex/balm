"""balm.lanes.insights.routes — Insights API (CONTRACT §8 addendum E11).

Deterministic views (trends, flags, co-occurrence) over the owner's OWN
data via the labs/meds/records engine accessors — read-only, never their
tables. AI "explain this trend" is an annotation through the core AI choke
point: consent.require("ai_processing"), ai.call audit by core, text stored
encrypted under a visible banner; every number the page shows comes from
the deterministic engine, never from the model.

Writes (run/resolve/reopen/explain) require `store`; reads are the member's
own rows only — another member's (or an admin's) row is a 404
(engine.NotFound), never a 403.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone

from balm.core import crypto, onboard_tune
from balm.core.lanes import CardSpec, Lane, Route
from balm.core.web import BadRequest, NotFoundE, today_for

from . import engine
from balm.lanes.lifecycle import user_delete_hook


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _store(rc) -> engine.Store:
    return engine.Store(rc.user.id, rc.db, rc.ukey)


def _sources(rc):
    return engine.fetch_sources(rc.db, rc.ukey, rc.user.id)


def _stale(latest_run: dict | None, current_hash: str | None) -> bool:
    if latest_run is None or current_hash is None:
        return False
    return latest_run["input_hash"] != current_hash


def _group_or_400(v) -> str:
    try:
        return engine.check_group(v)
    except engine.BadParam as e:
        raise BadRequest(str(e)) from e


# ----------------------------------------------------------------- reads
def overview(rc):
    """GET /api/insights/overview — sources, analyte summaries, run state."""
    sources, meta = _sources(rc)
    ih = engine.input_hash(sources) if not meta["missing"] else None
    analysis = engine.analyze(sources)
    store = _store(rc)
    latest = store.latest_run()
    open_flags = store.list_flags(state="open")
    by_group: dict[str, int] = {}
    flag_detail: dict[str, list[dict]] = {}
    for f in open_flags:
        by_group[f["group"]] = by_group.get(f["group"], 0) + 1
        flag_detail.setdefault(f["group"], []).append(
            {"id": f["id"], "kind": f["kind"], "message": f["message"],
             "opened_at": f.get("opened_at"), "state": f["state"]})
    analytes = []
    for group, st in analysis["analytes"].items():
        analytes.append({
            "group": group, "name": st["name"], "unit": st["unit"],
            "n": st["n"], "latest": st["latest"], "range": st["range"],
            "z": st["z"], "open_flags": by_group.get(group, 0),
            "flags": flag_detail.get(group, []),
            "to_check": st["to_check"],
        })
    return {
        "sources": {
            "labs": {"available": "labs" not in meta["missing"],
                     "facts": len(sources["labs"])},
            "meds": {"available": "meds" not in meta["missing"],
                     "meds": engine.count_meds(sources["meds"])},
            "records": {"available": "records" not in meta["missing"],
                        "problems": len(sources["problems"])},
        },
        "sources_missing": meta["missing"],
        "analytes": analytes,
        "open_flags": len(open_flags),
        "latest_run": latest,
        "current_input_hash": ih,
        "stale": _stale(latest, ih),
        "as_of": _now(),
    }


def analyte_detail(rc):
    """GET /api/insights/analytes/{group} — full series + stats + notes."""
    group = _group_or_400(rc.path["group"])
    sources, meta = _sources(rc)
    series = engine.series_by_analyte(sources["labs"]).get(group)
    if series is None:
        raise NotFoundE("no data for this analyte")
    st = engine.analyze_series(series)
    open_flags = [f for f in _store(rc).list_flags(state="open")
                  if f["group"] == group]
    return {
        "group": group,
        "name": st["name"],
        "unit": st["unit"],
        # every result, each in its own unit; one Labs still holds as "To
        # check" for its own sake is marked and left out of the analysis, and
        # one whose own range was printed in another unit says so (E41)
        "points": [{"date": p["collected"], "value": p["value"], "unit": p["unit"],
                    "range_low": p["range_low"], "range_high": p["range_high"],
                    "range_other_unit": bool(p.get("range_other_unit")),
                    "flag": p["flag"], "panel": p["panel"],
                    "needs_confirm": bool(p.get("needs_confirm"))}
                   for p in series["points"]],
        "stats": {k: v for k, v in st.items() if k != "flags"},
        "flags": [{"id": f["id"], "kind": f["kind"], "message": f["message"],
                   "opened_at": f.get("opened_at"),
                   "evidence": f.get("evidence")} for f in open_flags],
        "banner": engine.BANNER,
    }


def list_flags(rc):
    """GET /api/insights/flags?state= — decrypted flags + staleness."""
    state = rc.query.get("state")
    sources, meta = _sources(rc)
    ih = engine.input_hash(sources) if not meta["missing"] else None
    store = _store(rc)
    latest = store.latest_run()
    flags = store.list_flags(state=state)
    return {"flags": flags, "open": sum(1 for f in flags
                                        if f["state"] == "open"),
            "latest_run": latest, "stale": _stale(latest, ih),
            "current_input_hash": ih}


def cooccurrence(rc):
    """GET /api/insights/cooccurrence — med x problem table (live,
    deterministic, descriptive-only)."""
    sources, meta = _sources(rc)
    rows = engine.cooccurrence(sources["meds"], sources["problems"])
    by_med: dict[str, int] = {}
    for r in rows:
        by_med[r["med"]] = by_med.get(r["med"], 0) + 1
    return {"rows": rows, "by_med": by_med,
            "meds": engine.count_meds(sources["meds"]), "problems": len(sources["problems"]),
            "note": ("Co-occurrence in time only — it does not imply the "
                     "medication caused or treats the problem."),
            "sources_missing": meta["missing"]}


def summary(rc):
    """GET /api/insights/summary — page-head numbers."""
    sources, meta = _sources(rc)
    ih = engine.input_hash(sources) if not meta["missing"] else None
    store = _store(rc)
    latest = store.latest_run()
    counts = store.counts()
    return {**counts,
            "latest_run": ({"computed_at": latest["computed_at"],
                            "n_flags": latest["n_flags"]}
                           if latest else None),
            "analytes": len(engine.series_by_analyte(sources["labs"])),
            "sources_missing": meta["missing"],
            "stale": _stale(latest, ih), "as_of": _now()}


# ----------------------------------------------------------------- writes
def run_analysis(rc):
    """POST /api/insights/run — recompute deterministic flags now.

    New flags are inserted (dedup by kind+group+date+value); open flags
    whose condition vanished on this run are auto-resolved. Everything is
    stored encrypted with the run's input hash for staleness.
    """
    rc.consent.require("store")
    sources, meta = _sources(rc)
    if "labs" in meta["missing"]:
        raise BadRequest("labs source lane is not available")
    ih = engine.input_hash(sources)
    analysis = engine.analyze(sources)
    store = _store(rc)
    now = _now()
    existing_keys = store.open_flag_keys()
    new_flags = [f for f in analysis["flags"]
                 if engine.flag_key(f) not in existing_keys]
    keep_keys = {engine.flag_key(f) for f in analysis["flags"]}
    resolved = store.autoresolve_gone(keep_keys, now)
    sources_meta = {
        "labs_facts": len(sources["labs"]),
        "meds": engine.count_meds(sources["meds"]),
        "problems": len(sources["problems"]),
        "missing": ",".join(meta["missing"]) if meta["missing"] else "",
    }
    run, created = store.save_run(ih, new_flags, sources_meta, now)
    rc.audit("insights.run", target_type="insights_run", target_id=run["id"],
             meta={"flags": len(new_flags), "resolved": resolved,
                   "hash": ih[:16], "labs": len(sources["labs"])})
    if new_flags or resolved:
        rc.timeline.emit(
            rc.user.id, card="insights", kind="analysis",
            # the person's own day, not the UTC one (E41)
            occurred_at=today_for(rc),
            title=engine.timeline_title_run(len(new_flags),
                                            run["n_flags"]),
            ref_type="insights_run", ref_id=run["id"],
        )
    return {"run": run, "new_flags": len(new_flags),
            "resolved": resolved,
            "open_flags": store.counts()["open_flags"],
            "flags": created}


def _flag_or_404(fn, *args):
    try:
        return fn(*args)
    except engine.NotFound as e:
        raise NotFoundE(str(e)) from e


def resolve_flag(rc):
    """POST /api/insights/flags/{id}/resolve — owner marks it handled."""
    rc.consent.require("store")
    flag = _flag_or_404(_store(rc).set_flag_state,
                        rc.path["flag_id"], "resolved")
    rc.audit("insights.resolve", target_type="insights_flag",
             target_id=flag["id"], meta={"kind": flag["kind"]})
    return {"flag": {k: v for k, v in flag.items()
                     if k in ("id", "kind", "state", "updated")}}
    # (flag content itself stays encrypted at rest; only state changed)


def reopen_flag(rc):
    """POST /api/insights/flags/{id}/reopen."""
    rc.consent.require("store")
    flag = _flag_or_404(_store(rc).set_flag_state,
                        rc.path["flag_id"], "open")
    rc.audit("insights.reopen", target_type="insights_flag",
             target_id=flag["id"], meta={"kind": flag["kind"]})
    return {"flag": {k: v for k, v in flag.items()
                     if k in ("id", "kind", "state", "updated")}}


# ------------------------------------------------------------- AI explain
EXPLAIN_SYSTEM = (
    "You annotate a person's OWN medical lab trend for their personal "
    "records. Rules: use ONLY the numbers given in the message; never "
    "invent, estimate or correct any value, date or range; compare each "
    "result only with its own reference range as given for it; a result "
    "marked High, Low, Very high, Very low or Abnormal is not within range, "
    "never call it normal or within range; no diagnosis; "
    "plain language; at most 180 words; end with one sentence telling the "
    "person to verify with their clinician."
)

# The lab's mark in the words the Labs page uses (static/lanes/labs/viz.js)
MARK_WORDS = {"H": "High", "L": "Low", "HH": "Very high", "LL": "Very low",
              "A": "Abnormal"}


def _g(v) -> str:
    return "—" if v is None else f"{v:g}"


def _range_words(lo, hi, unit: str) -> str:
    return f"{_g(lo)}–{_g(hi)} {unit}".rstrip()


def _short(v: float) -> str:
    """A converted value as it may be quoted: three significant figures (it
    is no more exact than the value as written), never an exponent."""
    if not v or not math.isfinite(v):
        return f"{v:g}"
    places = 2 - math.floor(math.log10(abs(v)))
    s = f"{round(v, places):.{max(places, 0)}f}"
    return s.rstrip("0").rstrip(".") if "." in s else s


def _value_words(p: dict) -> str:
    """One result as the prompt states it (E41): a converted value rounded,
    with "about"; a value written "<0.1" keeps its sign."""
    sign = {"<=": "≤", ">=": "≥"}.get(p.get("cmp") or "", p.get("cmp") or "")
    num = _short(p["value"]) if p.get("converted") else f"{p['value']:g}"
    text = f"{sign}{num} {p['unit']}".rstrip()
    return "about " + text if p.get("converted") and not sign else text


def _prompt_line(p: dict, *, own_range: bool) -> str:
    """'2026-08-05: 5.8 % (reference range 4–5.6 %, marked High)': each
    result with its own mark and, when the results were not all given one
    range, its own range (E41: one merged range read as "all within"). A
    result whose own range was printed in another unit says so, so that it
    is not held against another result's range."""
    parts = []
    if p.get("converted") and p.get("value_raw"):
        parts.append(f"written as {p['value_raw']} {p.get('raw_unit') or ''}".rstrip())
    if own_range and p.get("range_other_unit"):
        parts.append("its own reference range is in another unit and is not given")
    elif own_range and (p["range_low"] is not None or p["range_high"] is not None):
        parts.append("reference range " + _range_words(p["range_low"], p["range_high"], p["unit"]))
    mark = MARK_WORDS.get(p.get("flag") or "")
    if mark:
        parts.append(f"marked {mark}")
    line = f"{p['collected'] or 'unknown date'}: {_value_words(p)}"
    return line + (f" ({', '.join(parts)})" if parts else "")


def explain_prompt(st: dict, used: list[dict], left_out: int) -> str:
    """The message the model gets: the checked results only (E41)."""
    n = f"{len(used)} result{'s' if len(used) != 1 else ''}"
    if st["ranges_differ"]:
        head = f"{n}; the reference range differs between results, so each result's own range is given"
    elif st["range"]:
        lo, hi = st["range"]
        head = f"{n}; reference range {_range_words(lo, hi, st['unit'])}"
    else:
        head = n
    lines = [f"Analyte: {st['name']} ({head})."]
    lines += [_prompt_line(p, own_range=st["ranges_differ"]) for p in used]
    if left_out == 1:
        lines.append("(1 more result is waiting to be checked in Labs and is left out.)")
    elif left_out:
        lines.append(f"({left_out} more results are waiting to be checked in Labs and are left out.)")
    lines.append("Explain what this trend shows in plain language.")
    return "\n".join(lines)


def explain(rc):
    """POST /api/insights/explain {group} — AI annotation of the trend.

    The chart data (series, stats) is computed by the engine and returned
    alongside; the model's text is stored as ANNOTATION ONLY under a
    visible banner. Ownership/validation resolve FIRST (foreign or unknown
    analyte -> uniform 404, never a 403 or a consent-shaped leak), then
    consent gates the AI call itself: ai_processing for the call, store for
    the stored annotation. The ai.call audit row is written by the core AI
    client.
    """
    body = rc.json()
    group = _group_or_400(body.get("group"))
    sources, meta = _sources(rc)
    if "labs" in meta["missing"]:
        raise BadRequest("labs source lane is not available")
    series = engine.series_by_analyte(sources["labs"]).get(group)
    if series is None:
        raise NotFoundE("no data for this analyte")
    st = engine.analyze_series(series)
    # a value Labs still holds as "To check" is not sent as a settled result
    used = engine.checked(series["points"])
    if len(used) < 2:
        raise BadRequest("need at least 2 results to explain a trend")
    rc.consent.require("store")
    rc.consent.require("ai_processing")
    ih = engine.input_hash(sources)
    sh = engine.series_hash(used)
    # compact, value-only prompt: dates + values + unit + each result's mark
    # and range (E41)
    prompt = explain_prompt(st, used, len(series["points"]) - len(used))
    result = rc.ai.chat(
        onboard_tune.style_messages(rc.user.id, [
            {"role": "system", "content": EXPLAIN_SYSTEM},
            {"role": "user", "content": prompt}]),
        # no output limit of its own: the model thinks first, and a small limit
        # ends the call as ai_truncated (ERRATA E17)
        role="chat", temperature=0.2,
        purpose="insights.explain", user_id=rc.user.id)
    store = _store(rc)
    dropped: list[str] = []
    saved = store.save_explain(group, result.text, result.model, ih, sh,
                               len(used), _now(), dropped=dropped)
    saved["stale"] = False
    rc.audit("insights.explain", target_type="insights_explain",
             target_id=saved["id"], meta={"model": result.model,
                                          "points": len(used)})
    # An analyte keeps a fixed number of notes; the oldest was dropped to make
    # room for this one. Its timeline entry goes with it.
    for old_id in dropped:
        rc.timeline.remove(rc.user.id, card="insights", ref_type="insights_explain", ref_id=old_id)
    rc.timeline.emit(
        rc.user.id, card="insights", kind="ai_note",
        # the person's own day, not the UTC one (E41)
        occurred_at=today_for(rc),
        title=engine.timeline_title_explain(st["name"]),
        ref_type="insights_explain", ref_id=saved["id"],
    )
    # the DATA is returned from the engine, never parsed out of AI text
    return {
        "explain": saved,
        "banner": engine.BANNER,
        "series": [{"date": p["collected"], "value": p["value"],
                    "flag": p["flag"]} for p in series["points"]],
        "stats": {k: v for k, v in st.items() if k != "flags"},
    }


def _current_hashes(rc) -> dict[str, str] | None:
    """What each analyte's series is now. None when Labs is not there to say,
    or cannot be read: the notes are the person's own and are still listed
    (and exported), only not marked either way (E41)."""
    try:
        labs = engine.fetch_labs(rc.db, rc.ukey, rc.user.id)
    except engine.SourceMissing:
        return None
    except crypto.KeyShredded:
        raise
    except Exception:  # noqa: BLE001 — a Labs read error must not cost the notes
        return None
    return engine.series_hashes(labs)


def list_explains(rc):
    """GET /api/insights/explains/{group} — stored annotations (banner on
    each). E41: each carries `stale` — written about results that have been
    corrected, deleted or added to since — so the page can say so."""
    group = _group_or_400(rc.path["group"])
    notes = _store(rc).list_explains(group)
    current = _current_hashes(rc)
    if current is None:
        for n in notes:
            n["stale"] = False
    else:
        engine.mark_stale(notes, current)
    return {"explains": notes, "banner": engine.BANNER}


def delete_explain(rc):
    """DELETE /api/insights/explain/{explain_id} — the person removes one of
    their AI notes, and its Timeline entry with it (E41). Deleting one's own
    data needs no consent; another member's note is a 404."""
    gone = _flag_or_404(_store(rc).delete_explain, rc.path["explain_id"])
    rc.audit("insights.explain_delete", target_type="insights_explain",
             target_id=gone["id"])
    rc.timeline.remove(rc.user.id, card="insights", ref_type="insights_explain",
                       ref_id=gone["id"])
    return {"deleted": gone["id"]}


# ------------------------------------------------------- summary + export
def card_summary(rc) -> dict:
    """CardSpec.summary for the home tile (CONTRACT §6 TileData rows).

    Card = open flags count + last run as-of; degraded (but honest) when
    source lanes are absent.
    """
    sources, meta = _sources(rc)
    ih = engine.input_hash(sources) if not meta["missing"] else None
    store = _store(rc)
    latest = store.latest_run()
    open_n = store.counts()["open_flags"]
    n_analytes = len(engine.series_by_analyte(sources["labs"]))
    rows = [
        {"label": "Open flags", "value": str(open_n),
         "hint": ("from your own history — not a diagnosis"
                  if open_n else "nothing flagged yet")},
    ]
    if latest:
        rows.append({"label": "Last computed",
                     # the whole timestamp: the home page prints it in
                     # the reader's own time zone (a cut-off UTC date showed
                     # tomorrow's date in the evening)
                     "value": latest["computed_at"],
                     "hint": "deterministic run" + (
                         " — inputs changed since" if _stale(latest, ih)
                         else "")})
    rows.append({"label": "Analytes tracked", "value": str(n_analytes),
                 "hint": "from labs" if "labs" not in meta["missing"]
                 else "labs lane not connected"})
    if meta["missing"]:
        rows.append({"label": "Sources",
                     "value": ",".join(meta["missing"]),
                     "hint": "not available on this server"})
    out = {
        "rows": rows[:6],
        "source": "balm insights engine",
        "as_of": _now(),
        "stale": _stale(latest, ih),
        "error": None,
    }
    if open_n:
        out["badge"] = {"text": f"{open_n} flag{'s' if open_n != 1 else ''} to look at",
                        "tone": "hold"}
    return out


def account_export(rc) -> dict:
    """ERRATA E1 lane export hook — decrypted files under insights/."""
    store = _store(rc)
    flags = store.list_flags()
    # E41: a note about results that changed since says so in the export too.
    # Reading the current results must never cost the person their notes.
    try:
        current = _current_hashes(rc)
    except crypto.KeyShredded:
        raise
    except Exception:  # noqa: BLE001 — the notes are exported unmarked
        current = None
    explains: dict[str, list[dict]] = {}
    for g in store.list_explain_groups():
        explains[g] = store.list_explains(g)
        if current is not None:
            engine.mark_stale(explains[g], current)
    latest = store.latest_run()
    runs = [latest] if latest else []
    flat_explains = [e for lst in explains.values() for e in lst]
    return {
        "flags.json": engine.build_flags_json(flags, runs),
        "explains.json": engine.build_explains_json(flat_explains),
    }


LANE = Lane(
    id="insights",
    title="Insights",
    card=CardSpec(kind="insights", title="Insights",
                  summary=card_summary),
    routes=[
        Route("GET", "overview", overview),
        Route("GET", "analytes/{group}", analyte_detail),
        Route("GET", "flags", list_flags),
        Route("GET", "cooccurrence", cooccurrence),
        Route("GET", "summary", summary),
        Route("POST", "run", run_analysis),
        Route("POST", "flags/{flag_id}/resolve", resolve_flag),
        Route("POST", "flags/{flag_id}/reopen", reopen_flag),
        Route("POST", "explain", explain),
        Route("DELETE", "explain/{explain_id}", delete_explain),
        Route("GET", "explains/{group}", list_explains),
    ],
    migrations=engine.MIGRATIONS,
    jobs={},
    export=account_export,
    on_startup=engine.migrate_at_rest,  # H5: seals rows from before, ahead of any request or job
    on_user_delete=user_delete_hook("insights_explains", "insights_flags", "insights_runs",
                                    "insights_secrets"),
)
