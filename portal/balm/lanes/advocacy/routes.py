"""balm.lanes.advocacy.routes — Advocacy: records requests and letters.

What is missing (rules over the other cards, no model), a letter to ask for
it under the HIPAA right of access (45 CFR 164.524), tracking from Missing to
Requested to Received (or Refused / Partial) with the 30-day limit and its one
30-day extension, a second request, a complaint draft for the HHS Office for
Civil Rights, and a request to amend a record (45 CFR 164.526) with a
statement of disagreement. United States federal rules only; not legal advice.

Adding and changing require the `store` consent scope; deleting a gap, the
saved sender details or a request never needs a consent (deleting your own
data works with every consent withdrawn); reads are the member's own rows
only. Audit rows carry fixed codes and counts, never a date. Ownership: every store query is scoped to rc.user.id, so another
member's (or an admin's) row is a 404 (engine.NotFound), never a 403. No AI
call is made anywhere in this lane.

Timeline (card "advocacy", ref_type "advocacy_request"): kinds `requested`
(day sent), `followup` (day the answer is due, while waiting), `received`,
`refused`. trail.sync rewrites a request's entries after every change and
trail.clear removes them when the request is deleted.

Audit actions: advocacy.gap_add, gap_dismiss, gap_restore, gap_delete,
profile_save, profile_clear, request_create, request_update, request_delete,
request_sent, extension, status, item_received, note_add, letter,
letter_edit, letter_download.
"""
from __future__ import annotations

import re

from balm.core.lanes import CardSpec, Lane, Route
from balm.core.web import BadRequest, NotFoundE, raw, today_for
from balm.lanes.lifecycle import user_delete_hook

from . import engine, gaps, letters, sources, trail

LAW_NOTE = "This uses United States federal rules; your state may give you more."
NOT_ADVICE = "This is not legal advice."


def _store(rc) -> engine.Store:
    return engine.Store(rc.user.id, rc.db, rc.ukey)


def _today(rc) -> str:
    """The person's own calendar day, so "overdue" turns over at their midnight."""
    return today_for(rc)


def _guard(fn, *args, **kw):
    """Engine errors as API errors: bad input 400, a miss 404."""
    try:
        return fn(*args, **kw)
    except engine.NotFound as e:
        raise NotFoundE(str(e)) from e
    except engine.BadParam as e:
        raise BadRequest(str(e)) from e


def _report(rc, store, today):
    """(snapshot, card states, merged gap report, requests by id)."""
    snapshot, state = sources.collect(rc)
    found = gaps.find_gaps(snapshot, today)
    requests = store.list_requests(today=today)
    # a tracked gap the rules no longer find is "gone" only after every card
    # was read and the report was not cut at its cap
    complete = not snapshot["unreadable"] and len(found) < gaps.MAX_GAPS
    merged = engine.merge_gaps(found, store.tracked_items(), {r["id"]: r for r in requests},
                               complete=complete)
    return snapshot, state, found, merged, requests


# --------------------------------------------------------------- overview
def overview(rc):
    """GET /api/advocacy/overview — everything the page shows: the gap
    report, the requests with their clocks, and the saved sender details."""
    store = _store(rc)
    today = _today(rc)
    snapshot, state, _found, merged, requests = _report(rc, store, today)
    return {
        "today": today,
        "gaps": merged["gaps"],
        "groups": [{"holder": g["holder"], "holder_key": g["holder_key"],
                    "keys": [x["key"] for x in g["gaps"]]}
                   for g in gaps.by_holder(merged["gaps"])],
        "dismissed": merged["dismissed"],
        "received": merged["received"],
        "requests": requests,
        "summary": store.summary(today),
        "sources": state,
        "holders": sources.known_holders(snapshot, requests),
        "profile": store.get_profile(),
        "limits": {"access_days": engine.RESPONSE_DAYS["access"],
                   "amendment_days": engine.RESPONSE_DAYS["amendment"],
                   "extension_days": engine.EXTENSION_DAYS,
                   "complaint_days": letters.COMPLAINT_DAYS},
        "note": gaps.NOTE,
        "law": LAW_NOTE,
        "not_advice": NOT_ADVICE,
    }


def linkable(rc):
    """GET /api/advocacy/linkable — the documents, studies, lab reports and
    visits a received record can be linked to."""
    snapshot, state = sources.collect(rc)
    return {"items": sources.linkable(snapshot), "sources": state}


def history(rc):
    """GET /api/advocacy/history — the card's own log, newest first."""
    entries = _store(rc).history()
    return {"entries": entries, "count": len(entries)}


# ------------------------------------------------------------------- gaps
def add_gap(rc):
    """POST /api/advocacy/gaps {what, holder?, date?, note?} — something the
    person knows is missing ("the ER told me they did an ultrasound")."""
    rc.consent.require("store")
    item = _guard(_store(rc).add_manual, rc.json(), day=_today(rc))
    rc.audit("advocacy.gap_add", target_type="advocacy_gap", target_id=item["id"],
             meta={"origin": "manual"})
    return {"gap": item}


def dismiss_gap(rc):
    """POST /api/advocacy/gaps/dismiss {key} — "I already have this"."""
    rc.consent.require("store")
    store = _store(rc)
    today = _today(rc)
    key = _guard(engine.check_key, rc.json().get("key"))
    found = {g["key"]: g for g in gaps.find_gaps(sources.collect(rc)[0], today)}
    item = _guard(store.dismiss, key, found.get(key), day=today)
    rc.audit("advocacy.gap_dismiss", target_type="advocacy_gap", target_id=item["id"],
             meta={"kind": item["kind"]})
    return {"gap": item}


def restore_gap(rc):
    """POST /api/advocacy/gaps/restore {key} — put a gap back on the list: one
    marked as already held, or one received whose request was deleted. One
    BALM found goes back only while the rules find it now (400 otherwise:
    nothing is deleted and then called "back on the list")."""
    rc.consent.require("store")
    key = _guard(engine.check_key, rc.json().get("key"))
    today = _today(rc)
    found = any(g["key"] == key for g in gaps.find_gaps(sources.collect(rc)[0], today))
    item = _guard(_store(rc).restore, key, day=today, found=found)
    rc.audit("advocacy.gap_restore", target_type="advocacy_gap", target_id=item["id"],
             meta={"kind": item["kind"]})
    return {"gap": item}


def delete_gap(rc):
    """DELETE /api/advocacy/gaps/{item_id} — remove one from the list: added
    by hand, or found by BALM and on no request (deleting your own data needs
    no consent)."""
    item = _guard(_store(rc).delete_item, rc.path["item_id"], day=_today(rc))
    rc.audit("advocacy.gap_delete", target_type="advocacy_gap", target_id=item["id"])
    return {"deleted": item["id"]}


# ---------------------------------------------------------------- profile
def get_profile(rc):
    """GET /api/advocacy/profile — the sender details the person chose to save."""
    return {"profile": _store(rc).get_profile()}


def save_profile(rc):
    """PUT /api/advocacy/profile {full_name, date_of_birth, address, phone,
    email, record_number} — kept only because the person asked."""
    rc.consent.require("store")
    profile = _guard(_store(rc).save_profile, rc.json())
    rc.audit("advocacy.profile_save", target_type="advocacy_profile",
             meta={"fields": sum(1 for f in engine.PROFILE_FIELDS if profile[f])})
    return {"profile": profile}


def clear_profile(rc):
    """DELETE /api/advocacy/profile — forget the saved sender details
    (deleting your own data needs no consent)."""
    gone = _store(rc).clear_profile()
    rc.audit("advocacy.profile_clear", target_type="advocacy_profile", meta={"had": gone})
    return {"cleared": gone, "profile": _store(rc).get_profile()}


# --------------------------------------------------------------- requests
def _picked(rc, body, today) -> list[dict]:
    """The rule findings named by body.gap_keys, read from a fresh report: the
    text that goes into a letter comes from the person's records, never from
    the request body."""
    keys = body.get("gap_keys") or []
    if not isinstance(keys, list):
        raise BadRequest("gap_keys must be a list")
    if not keys:
        return []
    found = {g["key"]: g for g in gaps.find_gaps(sources.collect(rc)[0], today)}
    out = []
    for key in keys:
        key = _guard(engine.check_key, key)
        if key not in found:
            raise BadRequest("one of these records is no longer on the list; reload the page")
        out.append(found[key])
    return out


def list_requests(rc):
    """GET /api/advocacy/requests — own requests, newest first."""
    requests = _store(rc).list_requests(today=_today(rc))
    return {"requests": requests, "count": len(requests)}


def create_request(rc):
    """POST /api/advocacy/requests {kind, holder: {name, address}, gap_keys?,
    item_ids?, delivery?, amendment?} — a request that is not sent yet."""
    rc.consent.require("store")
    body = rc.json()
    today = _today(rc)
    kind = _guard(engine.check_kind, body.get("kind") or "access")
    req = _guard(_store(rc).create_request, kind, body, _picked(rc, body, today), day=today)
    rc.audit("advocacy.request_create", target_type="advocacy_request", target_id=req["id"],
             meta={"kind": kind, "records": req["n_items"]})
    return {"request": req}


def get_request(rc):
    """GET /api/advocacy/requests/{id} — one request with its records, its
    letters (text included) and its history."""
    return {"request": _guard(_store(rc).get_request, rc.path["request_id"],
                              today=_today(rc))}


def update_request(rc):
    """PATCH /api/advocacy/requests/{id} {holder?, delivery?, amendment?,
    gap_keys?, item_ids?, remove_item_ids?}."""
    rc.consent.require("store")
    body = rc.json()
    today = _today(rc)
    req = _guard(_store(rc).update_request, rc.path["request_id"], body,
                 _picked(rc, body, today), day=today)
    rc.audit("advocacy.request_update", target_type="advocacy_request", target_id=req["id"],
             meta={"kind": req["kind"], "records": req["n_items"]})
    trail.sync(rc, req)  # a renamed holder renames its Timeline entries
    return {"request": req}


def delete_request(rc):
    """DELETE /api/advocacy/requests/{id} — the request, its letters, its
    history lines and its Timeline entries (no consent needed to delete)."""
    info = _guard(_store(rc).delete_request, rc.path["request_id"], day=_today(rc))
    rc.audit("advocacy.request_delete", target_type="advocacy_request", target_id=info["id"],
             meta={"kind": info["kind"], "letters": info["letters"], "records": info["items"]})
    removed = trail.clear(rc, info["id"])
    return {"deleted": info["id"], "letters_deleted": info["letters"],
            "timeline_removed": removed}


def mark_sent(rc):
    """POST /api/advocacy/requests/{id}/sent {sent_on, sent_how,
    delivered_on?} — Missing becomes Requested and the clock starts."""
    rc.consent.require("store")
    req = _guard(_store(rc).mark_sent, rc.path["request_id"], rc.json(), day=_today(rc))
    rc.audit("advocacy.request_sent", target_type="advocacy_request", target_id=req["id"],
             meta={"kind": req["kind"], "how": req["sent_how"]})   # no dates in the audit trail
    trail.sync(rc, req)
    return {"request": req}


def extension(rc):
    """POST /api/advocacy/requests/{id}/extension {extended?, noted_on?,
    note?} — the holder invoked its one 30-day extension."""
    rc.consent.require("store")
    req = _guard(_store(rc).extend, rc.path["request_id"], rc.json(), day=_today(rc))
    rc.audit("advocacy.extension", target_type="advocacy_request", target_id=req["id"],
             meta={"extended": req["extended"]})
    trail.sync(rc, req)
    return {"request": req}


def set_status(rc):
    """POST /api/advocacy/requests/{id}/status {status, on?, note?} —
    received | partial | refused, or back to requested."""
    rc.consent.require("store")
    store = _store(rc)
    before = _guard(store.get_request, rc.path["request_id"], full=False)["status"]
    req = _guard(store.set_status, rc.path["request_id"], rc.json(), day=_today(rc))
    rc.audit("advocacy.status", target_type="advocacy_request", target_id=req["id"],
             meta={"from": before, "to": req["status"], "kind": req["kind"]})
    trail.sync(rc, req)
    return {"request": req}


def receive_item(rc):
    """POST /api/advocacy/requests/{id}/items/{item_id}/received {received?,
    received_on?, link?: {card, id, label}} — one record arrived."""
    rc.consent.require("store")
    store = _store(rc)
    before = _guard(store.get_request, rc.path["request_id"], full=False)["status"]
    req = _guard(store.receive_item, rc.path["request_id"], rc.path["item_id"], rc.json(),
                 day=_today(rc))
    item = next((i for i in req["items"] if i["id"] == rc.path["item_id"]), {})
    meta = {"received": bool(item.get("received")), "status": req["status"]}
    if (item.get("link") or {}).get("card"):
        meta["linked"] = item["link"]["card"]
    rc.audit("advocacy.item_received", target_type="advocacy_request", target_id=req["id"],
             meta=meta)
    if req["status"] != before:
        rc.audit("advocacy.status", target_type="advocacy_request", target_id=req["id"],
                 meta={"from": before, "to": req["status"], "kind": req["kind"]})
    trail.sync(rc, req)
    return {"request": req}


def add_note(rc):
    """POST /api/advocacy/requests/{id}/notes {text, on?} — a dated note."""
    rc.consent.require("store")
    req = _guard(_store(rc).add_note, rc.path["request_id"], rc.json(), day=_today(rc))
    rc.audit("advocacy.note_add", target_type="advocacy_request", target_id=req["id"])
    return {"request": req}


# ---------------------------------------------------------------- letters
def create_letter(rc):
    """POST /api/advocacy/requests/{id}/letters {kind, sender?, remember?,
    disagree?} — fill the fixed template for this request and keep the result.
    `sender` are the person's own details for this letter; they are stored
    apart from the letter only when `remember` is true."""
    rc.consent.require("store")
    store = _store(rc)
    body = rc.json()
    today = _today(rc)
    req = _guard(store.get_request, rc.path["request_id"], today=today, full=False)
    kind = _guard(engine.check_letter_kind, body.get("kind"), req["kind"])
    if kind in ("second", "complaint", "disagreement") and req["status"] == engine.ST_DRAFT:
        raise BadRequest("mark the first letter as sent before writing this one")
    if kind == "second" and req["status"] == engine.ST_RECEIVED:
        raise BadRequest("this request has been answered; to ask again, mark a record not "
                         "received or reopen the request first")
    if kind == "disagreement" and req["status"] != engine.ST_REFUSED:
        raise BadRequest("a statement of disagreement answers a denial; mark the request "
                         "as denied first")
    saved = store.get_profile()
    sender = (_guard(engine.check_profile, body["sender"]) if isinstance(body.get("sender"), dict)
              else {f: saved[f] for f in engine.PROFILE_FIELDS})
    if body.get("remember") is True and isinstance(body.get("sender"), dict):
        _guard(store.save_profile, sender)
        rc.audit("advocacy.profile_save", target_type="advocacy_profile",
                 meta={"fields": sum(1 for f in engine.PROFILE_FIELDS if sender[f])})
    disagree = _guard(engine.check_disagreement, body.get("disagree"))
    ctx = engine.letter_context(req, sender, today=today, disagree=disagree,
                                second_on=store.last_letter_day(req["id"], "second"))
    built = letters.build(kind, ctx)
    letter = _guard(store.add_letter, req["id"], kind, built["text"], day=today)
    rc.audit("advocacy.letter", target_type="advocacy_letter", target_id=letter["id"],
             meta={"kind": kind, "request": req["id"],
                   "to_fill": len(letters.open_prompts(letter["text"]))})
    return {"letter": {**letter, "to_fill": letters.open_prompts(letter["text"])},
            "request": _guard(store.get_request, req["id"], today=today)}


def update_letter(rc):
    """PATCH /api/advocacy/letters/{letter_id} {text} — the person's edits."""
    rc.consent.require("store")
    letter = _guard(_store(rc).update_letter, rc.path["letter_id"], rc.json().get("text"),
                    day=_today(rc))
    rc.audit("advocacy.letter_edit", target_type="advocacy_letter", target_id=letter["id"],
             meta={"kind": letter["kind"], "request": letter["request_id"]})
    return {"letter": {**letter, "to_fill": letters.open_prompts(letter["text"])}}


def _file_name(letter: dict, ext: str) -> str:
    stem = re.sub(r"[^a-z0-9]+", "-", letter["title"].lower()).strip("-") or "letter"
    return f"{stem}-{letter['letter_date']}.{ext}"


def download_letter(rc):
    """GET /api/advocacy/letters/{letter_id}/file?format=txt|html — the
    letter as plain text, or as a page that prints as the letter."""
    letter = _guard(_store(rc).get_letter, rc.path["letter_id"])
    fmt = rc.query.get("format") or "txt"
    if fmt not in ("txt", "html"):
        raise BadRequest("format must be txt or html")
    rc.audit("advocacy.letter_download", target_type="advocacy_letter",
             target_id=letter["id"], meta={"kind": letter["kind"], "format": fmt})
    if fmt == "html":
        return raw(letters.printable_html(letter["title"], letter["text"]),
                   "text/html; charset=utf-8", download_name=_file_name(letter, "html"))
    return raw(letter["text"].encode("utf-8"), "text/plain; charset=utf-8",
               download_name=_file_name(letter, "txt"))


# ---------------------------------------------------------- tile + export
def card_summary(rc):
    """CardSpec.summary for the home tile (CONTRACT §6 TileData rows). Reads
    this card's own tables only, so it stays inside the 2 s budget."""
    s = _store(rc).summary(_today(rc))
    rows = [{"label": "Overdue", "value": str(s["overdue"]),
             "hint": (s["most_overdue"]["holder"][:80] or None) if s["most_overdue"] else None}]
    nxt = s["next_due"]
    rows.append({"label": "Next answer due", "value": nxt["due_on"] if nxt else "—",
                 "hint": (nxt["holder"][:80] or None) if nxt else None})
    rows.append({"label": "Waiting for an answer", "value": str(s["waiting"])})
    rows.append({"label": "Letters not sent yet", "value": str(s["drafts"])})
    rows.append({"label": "Received", "value": str(s["received"])})
    out = {"rows": rows[:6], "source": "balm advocacy db", "as_of": s["as_of"],
           "stale": False, "error": None}
    if s["overdue"]:
        out["badge"] = {"text": f"{s['overdue']} overdue", "tone": "fail"}
    elif s["due_soon"]:
        out["badge"] = {"text": "Answer due within a week", "tone": "hold"}
    return out


def account_export(rc) -> dict:
    """ERRATA E1 lane export hook: network-free files under advocacy/."""
    store = _store(rc)
    today = _today(rc)
    requests = [store.get_request(r["id"], today=today)
                for r in reversed(store.list_requests(today=today))]
    files = {
        "requests.json": engine.build_requests_json(requests),
        "tracked-records.json": engine.build_gaps_json(store.tracked_items()),
        "history.txt": engine.build_history_txt(store.history()),
    }
    profile = store.get_profile()
    if profile["saved"]:
        files["sender-details.json"] = engine.build_profile_json(profile)
    for r in requests:
        for n, letter in enumerate(r["letters"], 1):
            files[engine.letter_filename(r["id"], n, letter["kind"])] = \
                letter["text"].encode("utf-8")
    return files


LANE = Lane(
    id="advocacy",
    title="Advocacy",
    card=CardSpec(kind="advocacy", title="Advocacy", summary=card_summary),
    routes=[
        Route("GET", "overview", overview),
        Route("GET", "linkable", linkable),
        Route("GET", "history", history),
        Route("POST", "gaps", add_gap),
        Route("POST", "gaps/dismiss", dismiss_gap),
        Route("POST", "gaps/restore", restore_gap),
        Route("DELETE", "gaps/{item_id}", delete_gap),
        Route("GET", "profile", get_profile),
        Route("PUT", "profile", save_profile),
        Route("DELETE", "profile", clear_profile),
        Route("GET", "requests", list_requests),
        Route("POST", "requests", create_request),
        Route("GET", "requests/{request_id}", get_request),
        Route("PATCH", "requests/{request_id}", update_request),
        Route("DELETE", "requests/{request_id}", delete_request),
        Route("POST", "requests/{request_id}/sent", mark_sent),
        Route("POST", "requests/{request_id}/extension", extension),
        Route("POST", "requests/{request_id}/status", set_status),
        Route("POST", "requests/{request_id}/items/{item_id}/received", receive_item),
        Route("POST", "requests/{request_id}/notes", add_note),
        Route("POST", "requests/{request_id}/letters", create_letter),
        Route("PATCH", "letters/{letter_id}", update_letter),
        Route("GET", "letters/{letter_id}/file", download_letter),
    ],
    migrations=engine.MIGRATIONS,
    jobs={},
    export=account_export,
    on_startup=engine.migrate_at_rest,  # H5: seals rows from before, ahead of any request or job
    on_user_delete=user_delete_hook("advocacy_log", "advocacy_letters", "advocacy_items",
                                    "advocacy_requests", "advocacy_profile", "advocacy_secrets"),
)
