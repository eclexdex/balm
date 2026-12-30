"""balm.lanes.advocacy.sources — what the other cards hold, for the gap rules.

Read-only. Each card is read through its own store functions, exactly as its
own page reads it (nothing here writes, and no other card's file is edited):

  visit     engine.Store.list / list_followups
  imaging   engine.store.list_studies / study_detail (for "a radiologist's
            report was checked against this study")
  labs      engine.store.list_reports
  records   engine.Store.list_documents (with each document's `links`: the
            records in other cards it was linked to) / list(kind="procedure")
  meds      engine.Store.list("all")
  careteam  engine.Store.list_people

A card this server does not run is reported "off"; one that fails to read is
reported "unavailable" and counts as empty, so one broken card never takes the
gap report down, and the page can say which card it could not read. The
snapshot lists the unavailable ones under `unreadable`: a gap rule that takes
an empty card as evidence that something is missing makes no claim from them.
"""
from __future__ import annotations

from . import gaps as gaps_mod

OK, OFF, UNAVAILABLE = "ok", "off", "unavailable"
STUDY_DETAIL_CAP = 60     # studies checked for a report on one page load
LAB_REPORT_CAP = 500
CARDS = ("visit", "imaging", "labs", "records", "meds", "careteam")


def installed(rc) -> set:
    app = getattr(rc, "app", None)
    lanes = getattr(getattr(app, "state", None), "lanes", None) or []
    return {lane.id for lane in lanes}


def _visits(rc) -> dict:
    from balm.lanes.visit import engine as visit
    store = visit.Store(rc.user.id, rc.db, rc.ukey)
    out = []
    for v in store.list():
        followups = []
        if v.get("n_followups"):
            followups = [f["text"] for f in store.list_followups(v["id"])]
        out.append({
            "id": v["id"], "visit_date": v["visit_date"], "facility": v["facility"],
            "provider": v["provider"], "provider_contact_id": v["provider_contact_id"],
            "reason": v["reason"], "summary": v["summary"],
            "n_attachments": v.get("n_attachments", 0), "followups": followups,
        })
    return {"visits": out}


def _imaging(rc) -> dict:
    from balm.lanes.imaging.engine import store as imaging
    out = []
    for s in imaging.list_studies(rc.user.id, rc.ukey)[:STUDY_DETAIL_CAP]:
        detail = imaging.study_detail(rc.user.id, rc.ukey, s["id"])
        out.append({
            "id": s["id"], "study_date": s.get("study_date") or "",
            "desc": s.get("desc") or "", "modalities": s.get("modalities") or [],
            "body_part": s.get("body_part") or "",
            "has_report": bool(detail.get("concordances")),
        })
    return {"studies": out}


def _labs(rc) -> dict:
    from balm.lanes.labs.engine import store as labs
    out = []
    for r in labs.list_reports(rc.db, rc.ukey, rc.user.id, limit=LAB_REPORT_CAP):
        if r.get("status") == "failed":
            continue
        day = str(r.get("collected_at") or r.get("created") or "")[:10]
        out.append({"id": r["id"], "date": day,
                    "label": str(r.get("filename") or r.get("panel") or "Lab results")})
    return {"lab_reports": out}


def _records(rc) -> dict:
    from balm.lanes.records import engine as records
    store = records.Store(rc.user.id, rc.db, rc.ukey)
    docs = [{"id": d["id"], "label": d["label"], "filename": d["filename"],
             "received_at": d["received_at"], "links": list(d.get("links") or [])}
            for d in store.list_documents()]
    items = [{"id": i["id"], "kind": i["kind"], "display": i["display"],
              "effective_dt": i["effective_dt"] or "", "document_id": i["document_id"],
              "status": i["status"]} for i in store.list(kind="procedure")]
    return {"documents": docs, "items": items}


def _meds(rc) -> dict:
    from balm.lanes.meds import engine as meds
    store = meds.Store(rc.user.id, rc.db, rc.ukey)
    return {"meds": [{"id": m["id"], "name": m["name"], "prescriber_id": m["prescriber_id"],
                      "start_day": m["start_day"] or ""} for m in store.list("all")]}


def _careteam(rc) -> dict:
    from balm.lanes.careteam import engine as careteam
    store = careteam.Store(rc.user.id, rc.db, rc.ukey)
    return {"people": [{"id": p["id"], "name": p["name"], "role": p["role"],
                        "org": p["org"]} for p in store.list_people()]}


_READERS = {"visit": _visits, "imaging": _imaging, "labs": _labs, "records": _records,
            "meds": _meds, "careteam": _careteam}
_EMPTY = {"visit": ("visits",), "imaging": ("studies",), "labs": ("lab_reports",),
          "records": ("documents", "items"), "meds": ("meds",), "careteam": ("people",)}


def collect(rc) -> tuple[dict, dict]:
    """(snapshot for gaps.find_gaps, {card: ok | off | unavailable})."""
    have = installed(rc)
    snapshot: dict = {}
    state: dict = {}
    for card in CARDS:
        for name in _EMPTY[card]:
            snapshot[name] = []
        if card not in have:
            state[card] = OFF
            continue
        try:
            snapshot.update(_READERS[card](rc))
            state[card] = OK
        except Exception:  # noqa: BLE001 — one unreadable card never breaks the report
            state[card] = UNAVAILABLE
    snapshot["unreadable"] = [card for card in CARDS if state[card] == UNAVAILABLE]
    return snapshot, state


def linkable(snapshot: dict) -> list[dict]:
    """What a received record can be linked to: the documents, studies, lab
    reports and visits already in BALM."""
    out = []
    for d in snapshot.get("documents") or []:
        out.append({"card": "records", "id": d["id"],
                    "label": d.get("label") or d.get("filename") or "Document",
                    "date": str(d.get("received_at") or "")[:10]})
    for s in snapshot.get("studies") or []:
        out.append({"card": "imaging", "id": s["id"], "label": gaps_mod.study_label(s),
                    "date": s.get("study_date") or ""})
    for r in snapshot.get("lab_reports") or []:
        out.append({"card": "labs", "id": r["id"], "label": r.get("label") or "Lab results",
                    "date": r.get("date") or ""})
    people = {p["id"]: p for p in snapshot.get("people") or []}
    for v in snapshot.get("visits") or []:
        out.append({"card": "visit", "id": v["id"],
                    "label": "Visit: " + (gaps_mod.visit_holder(v, people) or "no clinic named"),
                    "date": v.get("visit_date") or ""})
    return out


def known_holders(snapshot: dict, requests: list[dict]) -> list[dict]:
    """Names the person can pick a holder from: clinics named on visits, care
    team entries, and holders of earlier requests (which carry the address the
    person typed last time). Nothing here is looked up or invented."""
    out: dict[str, dict] = {}

    def add(name, address=""):
        key = gaps_mod.holder_key(name)
        if not key:
            return
        cur = out.setdefault(key, {"name": str(name).strip(), "address": ""})
        if address and not cur["address"]:
            cur["address"] = address

    for r in requests:  # newest first: the latest address wins
        h = r.get("holder") or {}
        add(h.get("name"), h.get("address") or "")
    people = {p["id"]: p for p in snapshot.get("people") or []}
    for v in snapshot.get("visits") or []:
        add(gaps_mod.visit_holder(v, people))
    for p in snapshot.get("people") or []:
        if p.get("role") != "family":
            add(p.get("org") or p.get("name"))
    return sorted(out.values(), key=lambda h: h["name"].lower())
