"""balm.lanes.trials.routes — Oncology Trials card API (CONTRACT §8, E11).

Catalog reads are open to any signed-in member (public reference data);
adding to or changing personal data requires the `store` consent scope;
removing a saved trial or a case link never needs a consent (deleting your
own data works with every consent withdrawn); the AI eligibility gist
requires `ai_processing` and degrades honestly (503 ai_unavailable, never a
fake gist). Ownership: every saved/case query is scoped to rc.user.id —
another member's row is a 404 (engine.NotFound), never a 403. Honesty rails:
search/detail/meta/summary payloads carry the catalog as-of date and the
informational line; zero invented rows.

Audit rows never name a trial: which study a person read about, saved or
linked to a case says what they are being treated for. A row points at the
person's own saved entry or case link (an id minted here) and carries
counts and yes/no only; the registry number and a case reference the person
typed stay out of it.
"""
from __future__ import annotations

from datetime import datetime, timezone

from balm.core.ai import AIUnavailable
from balm.core.lanes import CardSpec, Lane, Route
from balm.core.web import BadRequest, NotFoundE, raw

from . import engine
from balm.lanes.lifecycle import user_delete_hook


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _catalog(rc) -> engine.Catalog:
    return engine.Catalog(rc.db)


def _saved(rc) -> engine.SavedStore:
    return engine.SavedStore(rc.user.id, rc.db, rc.ukey)


def _cases(rc) -> engine.CaseStore:
    return engine.CaseStore(rc.user.id, rc.db, rc.ukey)


def _bad(e: engine.BadParam) -> BadRequest:
    return BadRequest(str(e))


def _miss(fn, *args):
    try:
        return fn(*args)
    except engine.NotFound as e:
        raise NotFoundE(str(e)) from e


# ---------------------------------------------------------------- catalog
def ingest(rc):
    """POST /api/trials/catalog {trials: [...], source} — admin only.

    The ONE ingest path: the dev sample loads through it and a future live
    ClinicalTrials.gov source will load through the same fn. All-or-nothing
    validation; upsert keeps it idempotent.
    """
    body = rc.json()
    rows = body.get("trials")
    source = body.get("source") or "manual"
    try:
        result = _catalog(rc).ingest(rows, source=source)
    except engine.BadParam as e:
        raise _bad(e)
    rc.audit("trials.ingest", target_type="catalog",
             meta={"inserted": result["inserted"],
                   "updated": result["updated"],
                   "total": result["total"]})
    return result


def meta(rc):
    """GET /api/trials/meta — catalog as-of + honesty lines (member)."""
    cat = _catalog(rc)
    return {"meta": cat.meta(), "stale": cat.stale(),
            "informational": engine.INFO_LINE,
            "no_eligibility": engine.NO_ELIGIBILITY_LINE}


def search(rc):
    """GET /api/trials/search?q=&condition=&phase=&status=&intervention=
    &limit=&offset= — filtered catalog slice with facets + as-of."""
    q = rc.query
    try:
        res = _catalog(rc).search(
            q=q.get("q"), condition=q.get("condition"),
            phase=q.get("phase"), status=q.get("status"),
            intervention=q.get("intervention"),
            limit=q.get("limit"), offset=q.get("offset"),
        )
    except engine.BadParam as e:
        raise _bad(e)
    res["as_of"] = _catalog(rc).meta()["as_of"]
    res["informational"] = engine.INFO_LINE
    res["stale"] = _catalog(rc).stale()
    return res


def facets(rc):
    """GET /api/trials/facets — filter vocabularies FROM the loaded data."""
    return {"facets": _catalog(rc).facets(),
            "as_of": _catalog(rc).meta()["as_of"]}


def detail(rc):
    """GET /api/trials/trial/{nct_id} — one source row verbatim + derived
    gist lines + the caller's own saved/case state for it."""
    nct_id = rc.path.get("nct_id", "")
    try:
        nct = engine.check_nct(nct_id)
    except engine.BadParam as e:
        raise _bad(e)
    t = _catalog(rc).get(nct)
    if t is None:
        raise NotFoundE("no such trial in the catalog")
    mine = _saved(rc).find_by_nct(nct)
    links = _cases(rc).list_for(mine["id"]) if mine else []
    return {
        "trial": t,
        "gist": engine.trial_gist(t),
        "status_tone": engine.status_tone(t["status"]),
        "saved": mine,
        "cases": links,
        "as_of": _catalog(rc).meta()["as_of"],
        "informational": engine.INFO_LINE,
        "no_eligibility": engine.NO_ELIGIBILITY_LINE,
    }


# How a field is named to the model when its own name could mislead (E41)
GIST_LABELS = {"keywords": "keywords (search terms, not eligibility criteria)"}


def gist(rc):
    """POST /api/trials/gist {nct_id} — AI plain-language eligibility gist.

    The prompt carries ONLY stored source fields. Requires `ai_processing`;
    a down gate yields 503 ai_unavailable (visible degraded state), never a
    fabricated gist.
    """
    rc.consent.require("ai_processing")
    body = rc.json()
    try:
        nct = engine.check_nct(body.get("nct_id"))
    except engine.BadParam as e:
        raise _bad(e)
    t = _catalog(rc).get(nct)
    if t is None:
        raise NotFoundE("no such trial in the catalog")
    fields = "\n".join(
        f"{GIST_LABELS.get(f, f)}: {t.get(f, '')}" for f in
        ("nct_id", "title", "status", "phase", "study_type", "purpose",
         "conditions", "interventions", "keywords", "sponsor",
         "enrollment", "start_date", "completion_date")
        if t.get(f) not in ("", None)
    )
    prompt = (
        "You are writing for a person with cancer considering trials. In "
        "3-5 short plain-language sentences, say what this study tests, "
        "its stage, and what kind of patient it aims for. Use ONLY the "
        "fields below. Do not invent eligibility criteria, sites, drugs or "
        "dates. If a fact is missing, say it is not listed. "
        # E41: keywords that read like rules were written up as requirements
        "These fields hold no eligibility criteria: never write that "
        "anyone must, must not or is required to have anything, never turn "
        "the keywords into requirements, and say that the study team "
        "decides who can take part.\n\n" + fields
    )
    try:
        result = rc.ai.chat(
            [{"role": "user", "content": prompt}],
            purpose="trials.gist", user_id=rc.user.id,
        )
    except AIUnavailable:
        rc.audit("trials.gist", meta={"ok": False})
        raise
    rc.audit("trials.gist", meta={"ok": True})
    return {"gist": result.text, "model": result.model,
            "nct_id": nct, "informational": engine.INFO_LINE,
            "no_eligibility": engine.NO_ELIGIBILITY_LINE,
            "as_of": _catalog(rc).meta()["as_of"]}


# ------------------------------------------------------------- saved list
def saved_list(rc):
    """GET /api/trials/saved — own saved trials, decrypted, joined with
    catalog rows + case links. Honest empty list when none."""
    saved = _saved(rc).list()
    cat = _catalog(rc)
    cases = _cases(rc).list_all()
    by_sid: dict[str, list] = {}
    for l in cases:
        by_sid.setdefault(l["saved_id"], []).append(l)
    out = []
    for it in saved:
        t = cat.get(it["nct_id"])
        out.append({**it,
                    "trial": {k: t[k] for k in
                              ("title", "status", "phase", "conditions",
                               "interventions", "sponsor", "start_date")}
                    if t else None,
                    "cases": by_sid.get(it["id"], []),
                    "in_catalog": t is not None})
    return {"saved": out, "count": len(out),
            "as_of": cat.meta()["as_of"], "informational": engine.INFO_LINE}


def save(rc):
    """POST /api/trials/saved {nct_id, note?} — save to my list."""
    rc.consent.require("store")
    body = rc.json()
    try:
        nct = engine.check_nct(body.get("nct_id"))
    except engine.BadParam as e:
        raise _bad(e)
    if _catalog(rc).get(nct) is None:
        raise NotFoundE("no such trial in the catalog")
    try:
        item = _saved(rc).save(nct, body.get("note"))
    except engine.BadParam as e:
        raise _bad(e)
    except engine.Duplicate:
        raise BadRequest("already on your list") from None
    rc.audit("trials.save", target_type="saved", target_id=item["id"],
             meta={"note": bool(item["note"])})
    title = ""
    t = _catalog(rc).get(nct)
    if t:
        title = t["title"]
    rc.timeline.emit(
        rc.user.id, card="trials", kind="saved", occurred_at=_now(),
        title=f"Saved trial: {(title or nct)[:100]}",
        ref_type="trial", ref_id=nct,
    )
    return {"saved": item}


def update_note(rc):
    """PATCH /api/trials/saved/{sid} {note}."""
    rc.consent.require("store")
    try:
        item = _miss(lambda: _saved(rc).update_note(
            rc.path["sid"], rc.json().get("note")))
    except engine.BadParam as e:
        raise _bad(e)
    rc.audit("trials.note", target_type="saved", target_id=item["id"])
    return {"saved": item}


def unsave(rc):
    """DELETE /api/trials/saved/{sid} — removes it and its case links (no
    consent needed to delete)."""
    gone = _miss(lambda: _saved(rc).delete(rc.path["sid"]))
    rc.audit("trials.unsave", target_type="saved", target_id=gone["id"])
    rc.timeline.remove(rc.user.id, card="trials", ref_type="trial",
                       ref_id=gone["nct_id"])
    return {"deleted": gone["id"], "nct_id": gone["nct_id"]}


def link_case(rc):
    """POST /api/trials/saved/{sid}/case {case_id, label?} — attach a saved
    trial to a case (plain id reference; CASE-lane ids drop straight in)."""
    rc.consent.require("store")
    body = rc.json()
    try:
        link = _cases(rc).link(_saved(rc), rc.path["sid"],
                               body.get("case_id"), body.get("label"))
    except engine.NotFound as e:
        raise NotFoundE(str(e)) from e
    except engine.BadParam as e:
        raise _bad(e)
    except engine.Duplicate:
        raise BadRequest("already attached to that case") from None
    rc.audit("trials.case_link", target_type="case_link", target_id=link["id"])
    rc.timeline.emit(
        rc.user.id, card="trials", kind="case_link", occurred_at=_now(),
        title=f"Trial {link['nct_id']} attached to case {link['case_id']}",
        ref_type="case", ref_id=link["case_id"],
    )
    return {"case_link": link}


def cases(rc):
    """GET /api/trials/cases — all own case links."""
    return {"case_links": _cases(rc).list_all()}


def unlink(rc):
    """DELETE /api/trials/cases/{lid} (no consent needed to delete)."""
    gone = _miss(lambda: _cases(rc).delete(rc.path["lid"]))
    rc.audit("trials.case_unlink", target_type="case_link", target_id=gone["id"])
    return {"deleted": gone["id"]}


# ---------------------------------------------------------------- exports
def export(rc):
    """GET /api/trials/export?format=json|csv|txt — own data only, audited."""
    fmt = (rc.query.get("format") or "json").strip().lower()
    if fmt not in ("json", "csv", "txt"):
        raise BadRequest("format must be json, csv or txt")
    saved = _saved(rc).list()
    links = _cases(rc).list_all()
    cat = _catalog(rc)
    trials_by_nct = {it["nct_id"]: cat.get(it["nct_id"]) for it in saved}
    meta = cat.meta()
    rc.audit("trials.export", target_type="saved",
             meta={"format": fmt, "saved": len(saved)})
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    if fmt == "csv":
        return raw(engine.build_saved_csv(saved, links, trials_by_nct),
                   "text/csv; charset=utf-8",
                   download_name=f"balm-trials-{stamp}.csv")
    if fmt == "txt":
        return raw(engine.build_saved_txt(saved, trials_by_nct, meta),
                   "text/plain; charset=utf-8",
                   download_name=f"balm-trials-{stamp}.txt")
    return raw(engine.build_saved_json(saved, links, trials_by_nct, meta),
               "application/json; charset=utf-8",
               download_name=f"balm-trials-{stamp}.json")


def summary(rc):
    """GET /api/trials/summary — page-head numbers."""
    cat = _catalog(rc)
    saved = _saved(rc).list()
    match = engine.matching_recruiting(cat, saved)
    return {"saved": len(saved), "recruiting_matching": match["count"],
            "latest_match": (match["latest"] or {}).get("nct_id"),
            "catalog": cat.meta(), "stale": cat.stale(),
            "informational": engine.INFO_LINE}


def card_summary(rc):
    """CardSpec.summary for the home tile (CONTRACT §6 TileData rows)."""
    cat = engine.Catalog(rc.db)
    meta = cat.meta()
    saved = engine.SavedStore(rc.user.id, rc.db, rc.ukey).list()
    match = engine.matching_recruiting(cat, saved)
    rows = [
        {"label": "Saved trials", "value": str(len(saved)),
         "hint": "on your list"},
        {"label": "Recruiting now", "value": str(match["count"]),
         "hint": "match your saved trials' conditions"},
    ]
    latest = match["latest"]
    if latest:
        rows.append({"label": "Latest match", "value": latest["nct_id"],
                     "hint": (latest.get("title") or "")[:48]})
    as_of = meta.get("as_of") or ""
    # plain words on the home tile (same row shape; CONTRACT §6)
    rows.append({"label": "Trials listed", "value": str(meta["count"]),
                 "hint": f"list updated {as_of[:10]}" if as_of
                 else "list not loaded yet"})
    out = {
        "rows": rows,
        "source": "trials catalog — public ClinicalTrials.gov sample",
        "as_of": as_of,
        "stale": cat.stale(),
        "error": None,
    }
    if meta["count"] == 0:
        out["badge"] = {"text": "trial list not loaded yet", "tone": "hold"}
    elif cat.stale():
        out["badge"] = {"text": "list may be out of date", "tone": "hold"}
    return out


def account_export(rc) -> dict:
    """ERRATA E1 lane export hook — network-free files under trials/."""
    cat = engine.Catalog(rc.db)
    saved_store = engine.SavedStore(rc.user.id, rc.db, rc.ukey)
    saved = saved_store.list()
    links = engine.CaseStore(rc.user.id, rc.db, rc.ukey).list_all()
    trials_by_nct = {it["nct_id"]: cat.get(it["nct_id"]) for it in saved}
    meta = cat.meta()
    return {
        "saved.json": engine.build_saved_json(saved, links,
                                              trials_by_nct, meta),
        "saved.csv": engine.build_saved_csv(saved, links, trials_by_nct),
        "cases.csv": engine.build_cases_csv(links, saved),
        "saved.txt": engine.build_saved_txt(saved, trials_by_nct, meta),
    }


LANE = Lane(
    id="trials",
    title="Trials",
    card=CardSpec(kind="trials", title="Trials", summary=card_summary),
    routes=[
        Route("POST", "catalog", ingest, role="admin"),
        Route("GET", "meta", meta),
        Route("GET", "search", search),
        Route("GET", "facets", facets),
        Route("GET", "trial/{nct_id}", detail),
        Route("POST", "gist", gist),
        Route("GET", "saved", saved_list),
        Route("POST", "saved", save),
        Route("PATCH", "saved/{sid}", update_note),
        Route("DELETE", "saved/{sid}", unsave),
        Route("POST", "saved/{sid}/case", link_case),
        Route("GET", "cases", cases),
        Route("DELETE", "cases/{lid}", unlink),
        Route("GET", "export", export),
        Route("GET", "summary", summary),
    ],
    migrations=engine.MIGRATIONS,
    jobs={},
    export=account_export,
    on_user_delete=user_delete_hook("trials_case_links", "trials_saved"),
)
