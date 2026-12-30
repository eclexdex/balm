"""Timeline lane API tests — real app through the harness (CONTRACT §11)."""
from __future__ import annotations

import csv
import io
import json
import types
from datetime import datetime, timedelta, timezone


def _day(offset: int = 0) -> str:
    """A day relative to today (UTC, as the summary counts it). Fixed dates here failed once
    the calendar passed them (bug scan 2026-11-22)."""
    return (datetime.now(timezone.utc).date() + timedelta(days=offset)).isoformat()


SUBJECTS = [  # synthetic clinical vocabulary, never real data
    "Synthetic comprehensive metabolic panel drawn at clinic visit",
    "Brain MRI without contrast — synthetic imaging study",
    "Whole-genome variant report (synthetic sample WGS-042)",
]


# ------------------------------------------------------------------ shape
def test_lane_shape():
    from balm.lanes.timeline import LANE

    assert LANE.id == "timeline"
    assert LANE.card is not None and LANE.card.kind == "timeline"
    paths = {r.path for r in LANE.routes}
    assert {"events", "summary", "then-now", "export"} <= paths
    assert all(r.method == "GET" for r in LANE.routes)
    assert LANE.migrations == []  # timeline_events is core's table


def test_unauthenticated_is_401(harness):
    for path in ("/api/timeline/events", "/api/timeline/summary",
                 "/api/timeline/then-now", "/api/timeline/export"):
        r = harness.client.get(path)
        assert r.status_code == 401, path
        assert r.json()["error"]["code"] == "auth_required"


# ----------------------------------------------------------------- events
def test_events_envelope_order_and_decryption(harness, emit):
    u = harness.login("member")
    uid = u.user["id"]
    emit(uid, card="imaging", kind="mri-brain", occurred_at="2026-10-01",
         title=SUBJECTS[1], ref_id="syn-img-1")
    emit(uid, occurred_at="2026-11-02", title=SUBJECTS[0], ref_id="syn-lab-1")

    r = u.get("/api/timeline/events")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    events = body["data"]["events"]
    assert [e["occurred_at"] for e in events] == ["2026-11-02", "2026-10-01"]
    assert events[0]["title"] == SUBJECTS[0]  # decrypted server-side
    assert body["data"]["next_cursor"] is None
    for e in events:
        for k in ("id", "card", "kind", "occurred_at", "title",
                  "ref_type", "ref_id", "created"):
            assert k in e


def test_events_card_and_kind_filters(harness, emit):
    u = harness.login("member")
    uid = u.user["id"]
    emit(uid, card="imaging", kind="mri-brain", occurred_at="2026-11-01",
         title="syn imaging", ref_id="i1")
    emit(uid, card="labs", kind="cbc", occurred_at="2026-11-02",
         title="syn labs cbc", ref_id="l1")
    emit(uid, card="labs", kind="cmp", occurred_at="2026-11-03",
         title="syn labs cmp", ref_id="l2")

    r = u.get("/api/timeline/events?cards=labs")
    assert [e["kind"] for e in r.json()["data"]["events"]] == ["cmp", "cbc"]
    r = u.get("/api/timeline/events?kinds=cbc")
    assert [e["card"] for e in r.json()["data"]["events"]] == ["labs"]
    r = u.get("/api/timeline/events?cards=imaging&kinds=cbc")
    assert r.json()["data"]["events"] == []


def test_events_date_range(harness, emit):
    u = harness.login("member")
    uid = u.user["id"]
    for d in ("2026-09-30", "2026-10-15", "2026-11-05"):
        emit(uid, occurred_at=d, title=f"syn {d}", ref_id=d)
    r = u.get("/api/timeline/events?since=2026-10-01&until=2026-10-31")
    assert [e["occurred_at"] for e in r.json()["data"]["events"]] == ["2026-10-15"]


def test_events_search_over_decrypted_titles(harness, emit):
    u = harness.login("member")
    uid = u.user["id"]
    emit(uid, occurred_at="2026-11-01", title="Lipid panel with LDL 121 (synthetic)",
         ref_id="s1")
    emit(uid, occurred_at="2026-11-02", title="CBC unremarkable (synthetic)",
         ref_id="s2")
    r = u.get("/api/timeline/events?q=ldl")
    events = r.json()["data"]["events"]
    assert len(events) == 1
    assert "LDL" in events[0]["title"]
    r = u.get("/api/timeline/events?q=" + "z"*130)
    assert r.status_code == 400  # q length cap


def test_events_long_title_120_chars_roundtrip(harness, emit):
    u = harness.login("member")
    uid = u.user["id"]
    long_title = "Comprehensive follow-up recommendations from synthetic "
    long_title += "multidisciplinary review board including imaging, laboratory "
    long_title += "and genomic correlation findings 120chars"
    emit(uid, occurred_at="2026-11-01", title=long_title, ref_id="long-1")
    events = u.get("/api/timeline/events").json()["data"]["events"]
    assert events[0]["title"] == long_title
    # survives export too
    csv_text = u.get("/api/timeline/export?format=csv").content.decode("utf-8-sig")
    assert long_title in [row[4] for row in csv.reader(io.StringIO(csv_text))][1]


def test_bad_params_rejected(harness, emit):
    u = harness.login("member")
    emit(u.user["id"])
    checks = [
        "?since=notadate", "?until=2026-13-99", "?cards=IMAGING",
        "?cards=imaging;drop", "?kinds=%24bad", "?limit=0", "?limit=9999",
        "?limit=abc", "?cursor=garbage%21", "?cursor=",
    ]
    for q in checks:
        r = u.get("/api/timeline/events" + q)
        assert r.status_code == 400, q
        assert r.json()["error"]["code"] == "bad_request"


def test_cursor_pagination_roundtrip(harness, emit):
    u = harness.login("member")
    uid = u.user["id"]
    for i in range(1, 6):
        emit(uid, occurred_at=f"2026-11-0{i}", title=f"syn event {i}",
             ref_id=f"c{i}")
    seen = []
    cursor = ""
    pages = 0
    while pages < 5:
        url = "/api/timeline/events?limit=2" + (f"&cursor={cursor}" if cursor else "")
        body = u.get(url).json()["data"]
        seen.extend(e["id"] for e in body["events"])
        pages += 1
        cursor = body["next_cursor"]
        if not cursor:
            break
    assert len(seen) == 5 and len(set(seen)) == 5
    assert pages == 3


def test_cursor_stability_under_same_timestamp_insert(harness, emit):
    u = harness.login("member")
    uid = u.user["id"]
    for i in range(1, 5):  # four events on the same day
        emit(uid, occurred_at="2026-11-01T08:00:00", title=f"syn tie {i}",
             ref_id=f"t{i}")
    p1 = u.get("/api/timeline/events?limit=2").json()["data"]
    assert len(p1["events"]) == 2
    emit(uid, occurred_at="2026-11-01T08:00:00", title="syn tie NEW",
         ref_id="tnew")  # lands between page fetches, same ts
    p2 = u.get(f"/api/timeline/events?limit=2&cursor={p1['next_cursor']}").json()["data"]
    ids = [e["id"] for e in p1["events"]] + [e["id"] for e in p2["events"]]
    assert len(ids) == len(set(ids)) == 4
    assert p2["next_cursor"] is None


# --------------------------------------------------------------- isolation
def test_user_isolation(harness, emit):
    a = harness.login("member")
    b = harness.login("member")
    emit(a.user["id"], occurred_at="2026-11-01", title="AARDVARK private alpha",
         ref_id="iso-a")
    emit(b.user["id"], occurred_at="2026-11-02", title="BISON private beta",
         ref_id="iso-b")

    a_events = a.get("/api/timeline/events").json()["data"]["events"]
    b_events = b.get("/api/timeline/events").json()["data"]["events"]
    assert [e["title"] for e in a_events] == ["AARDVARK private alpha"]
    assert [e["title"] for e in b_events] == ["BISON private beta"]

    # B cannot search A's decrypted titles
    hits = b.get("/api/timeline/events?q=aardvark").json()["data"]["events"]
    assert hits == []
    # B's then-now never pairs A's events into theirs
    assert b.get("/api/timeline/then-now").json()["data"]["count"] == 0
    # B's export contains only B's rows
    csv_text = b.get("/api/timeline/export?format=csv").content.decode("utf-8-sig")
    assert "AARDVARK" not in csv_text and "BISON" in csv_text


def test_user_id_param_cannot_override_identity(harness, emit):
    a = harness.login("member")
    b = harness.login("member")
    emit(a.user["id"], occurred_at="2026-11-01", title="AARDVARK private alpha",
         ref_id="iso-a")
    r = b.get(f"/api/timeline/events?user_id={a.user['id']}")
    assert r.status_code == 200
    assert r.json()["data"]["events"] == []  # identity comes from the session


# ------------------------------------------------------------------ export
def test_export_csv_content_headers_and_audit(harness, emit):
    from balm.core import audit as audit_mod

    u = harness.login("member")
    uid = u.user["id"]
    emit(uid, occurred_at="2026-11-02", title='Synthetic "panel", with, commas',
         ref_id="exp-1")
    emit(uid, card="imaging", occurred_at="2026-11-01", title="syn imaging",
         ref_id="exp-2")

    r = u.get("/api/timeline/export?format=csv")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    assert r.headers["content-disposition"].startswith('attachment; filename="balm-timeline-')
    assert r.content.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))
    assert rows[0] == ["id", "card", "kind", "occurred_at", "title",
                       "ref_type", "ref_id", "created"]
    assert rows[1][4] == 'Synthetic "panel", with, commas'
    assert rows[2][4] == "syn imaging"

    events = audit_mod.for_subject(uid, limit=50)
    exports = [e for e in events if e["action"] == "timeline.export"]
    assert exports, "export must be audited"
    assert exports[0]["meta"]["format"] == "csv"
    assert exports[0]["meta"]["rows"] == 2


def test_export_json_and_audit_meta(harness, emit):
    from balm.core import audit as audit_mod

    u = harness.login("member")
    uid = u.user["id"]
    emit(uid, occurred_at="2026-11-01", title="syn json row", ref_id="exp-j")
    r = u.get("/api/timeline/export?format=json")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/json")
    payload = json.loads(r.content)
    assert payload["count"] == 1
    assert payload["events"][0]["title"] == "syn json row"
    exports = [e for e in audit_mod.for_subject(uid, limit=50)
               if e["action"] == "timeline.export"]
    assert exports[0]["meta"]["format"] == "json"


def test_export_bad_format_400_and_no_audit(harness, emit):
    from balm.core import audit as audit_mod

    u = harness.login("member")
    emit(u.user["id"])
    r = u.get("/api/timeline/export?format=pdf")
    assert r.status_code == 400
    assert all(e["action"] != "timeline.export"
               for e in audit_mod.for_subject(u.user["id"], limit=50))


def test_export_respects_filters(harness, emit):
    u = harness.login("member")
    uid = u.user["id"]
    emit(uid, card="imaging", occurred_at="2026-11-01", title="syn imaging",
         ref_id="f1")
    emit(uid, card="labs", occurred_at="2026-11-02", title="syn labs only",
         ref_id="f2")
    r = u.get("/api/timeline/export?format=csv&cards=labs")
    text = r.content.decode("utf-8-sig")
    assert "syn labs only" in text and "syn imaging" not in text
    r = u.get("/api/timeline/export?format=csv&q=imaging")
    assert "syn labs only" not in r.content.decode("utf-8-sig")


# ---------------------------------------------------------------- then/now
def test_then_now_pairs_and_links(harness, emit):
    u = harness.login("member")
    uid = u.user["id"]
    emit(uid, card="imaging", kind="mri-brain", occurred_at="2026-06-01",
         title="syn brain mri june", ref_id="img-june")
    emit(uid, card="imaging", kind="mri-brain", occurred_at="2026-11-01",
         title="syn brain mri november", ref_id="img-nov")
    emit(uid, card="imaging", kind="ct-chest", occurred_at="2026-11-02",
         title="syn chest ct (unpaired)", ref_id="img-ct")
    emit(uid, card="labs", kind="Lipid panel", occurred_at="2026-05-01",
         title="syn lipids may", ref_id="lab-may")
    emit(uid, card="labs", kind="lipid panel", occurred_at="2026-11-03",
         title="syn lipids november", ref_id="lab-nov")

    data = u.get("/api/timeline/then-now").json()["data"]
    assert data["count"] == 2
    by_card = {p["card"]: p for p in data["pairs"]}
    img = by_card["imaging"]
    assert img["kind"] == "mri-brain"
    assert img["now"]["ref_id"] == "img-nov"
    assert img["compare_href"] == "/app/imaging?compare=img-june,img-nov"
    assert img["then"]["href"] == "/app/imaging?focus=img-june"
    labs = by_card["labs"]
    assert labs["compare_href"] == "/app/labs?analyte=lipid%20panel"


def test_then_now_respects_cards_filter(harness, emit):
    u = harness.login("member")
    uid = u.user["id"]
    for card in ("imaging", "labs"):
        emit(uid, card=card, kind="panel", occurred_at="2026-06-01",
             title=f"syn then {card}", ref_id=f"{card}-then")
        emit(uid, card=card, kind="panel", occurred_at="2026-11-01",
             title=f"syn now {card}", ref_id=f"{card}-now")
    data = u.get("/api/timeline/then-now?cards=labs").json()["data"]
    assert data["count"] == 1
    assert data["pairs"][0]["card"] == "labs"


# ----------------------------------------------------------------- summary
def test_summary_route(harness, emit):
    u = harness.login("member")
    uid = u.user["id"]
    emit(uid, occurred_at=_day(0), title="syn event today", ref_id="s-n")
    # due later: not an event yet, whether or not it falls in this month
    emit(uid, kind="followup", occurred_at=_day(10),
         title="syn follow-up due", ref_id="s-f")
    data = u.get("/api/timeline/summary").json()["data"]
    rows = {r["label"]: r for r in data["rows"]}
    assert rows["Events this month"]["value"] == "1"
    assert rows["Next follow-up"]["value"] == "syn follow-up due"


def test_card_summary_callable_tiledata(harness, emit):
    from balm.core import timeline as core_timeline
    from balm.lanes.timeline import LANE

    u = harness.login("member")
    uid = u.user["id"]
    emit(uid, occurred_at=_day(0), title="syn tile event", ref_id="t-1")
    rc = types.SimpleNamespace(
        user=types.SimpleNamespace(id=uid), timeline=core_timeline)
    tile = LANE.card.summary(rc)
    assert len(tile["rows"]) <= 6
    assert all({"label", "value"} <= set(r) for r in tile["rows"])
    assert tile["source"] and tile["as_of"]
    assert tile["stale"] is False
    values = {r["label"]: r["value"] for r in tile["rows"]}
    assert values["Events this month"] == "1"
    assert values["Last event"] == "syn tile event"


def test_account_export_hook_e1(harness, emit):
    u = harness.login("member")
    uid = u.user["id"]
    emit(uid, occurred_at="2026-11-01", title="syn hook row", ref_id="h-1")
    from balm.core import timeline as core_timeline
    from balm.lanes.timeline.routes import account_export

    rc = types.SimpleNamespace(
        user=types.SimpleNamespace(id=uid), timeline=core_timeline)
    files = account_export(rc)
    assert set(files) == {"events.csv", "events.json"}
    assert isinstance(files["events.csv"], bytes) and files["events.csv"].startswith(b"\xef\xbb\xbf")
    payload = json.loads(files["events.json"])
    assert payload["count"] == 1


def test_events_limit_default_and_max(harness, emit):
    u = harness.login("member")
    uid = u.user["id"]
    for i in range(1, 4):
        emit(uid, occurred_at=f"2026-10-0{i}", title=f"syn {i}", ref_id=f"m{i}")
    assert len(u.get("/api/timeline/events").json()["data"]["events"]) == 3
    r = u.get("/api/timeline/events?limit=2")
    assert r.json()["data"]["next_cursor"] is not None
