"""Meds lane API tests through the real harness: auth, CSRF, ownership 404s,
consent, audit, timeline on start/stop, day-bucket check-ins, exports, card
summary (CONTRACT §11). The interaction check: test_meds_interactions.py."""
from __future__ import annotations

import json

import pytest

from balm.core import audit as audit_mod
from balm.core import timeline as timeline_mod
from balm.lanes.meds import engine, routes as meds_routes
from balm.testing import make_harness

from balm.lanes.meds import LANE

MED = {"name": "Zytoquixinamine", "code": "111111", "dose": "10 mg",
       "route": "oral", "schedule": "1 tab mornings",
       "prescriber_id": "dr-synthetic", "notes": "take with food",
       "start_day": "2026-01-05"}


def _later(days=45):
    """A planned last day that is still ahead whenever the tests run (a
    course whose last day has passed no longer counts as being taken)."""
    from datetime import date, timedelta
    return (date.today() + timedelta(days=days)).isoformat()


LATER = _later()


def _mk(member, **over):
    body = {**MED, **over}
    r = member.post("/api/meds/meds", json=body)
    assert r.status_code == 200, r.text
    return r.json()["data"]["med"]


def _events(uid):
    return timeline_mod.list(uid, cards=["meds"])


# ------------------------------------------------------------ auth basics
def test_unauthenticated_401(harness):
    for method, path in (("GET", "/api/meds/meds"),
                         ("GET", "/api/meds/summary"),
                         ("POST", "/api/meds/interactions/check")):
        r = harness.client.request(method, path)
        # GETs are walled at auth; a headerless POST hits the CSRF wall
        # first (core middleware order) — both are closed doors.
        assert r.status_code in (401, 403), (method, path, r.status_code)
        assert r.json()["error"]["code"] in ("auth_required", "csrf")


def test_csrf_required(harness, member):
    r = harness.client.post(
        "/api/meds/meds", json=MED,
        headers={"Cookie": f"__Host-balm_s={member.sid}",
                 "Origin": harness.settings.public_origin})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "csrf"


def test_bad_origin_rejected(harness, member):
    r = harness.client.post(
        "/api/meds/meds", json=MED,
        headers={"Cookie": f"__Host-balm_s={member.sid}",
                 "X-BALM-CSRF": member.csrf,
                 "Origin": "https://evil.example.test"})
    assert r.status_code == 403


# ------------------------------------------------------------------- crud
def test_create_list_get_roundtrip(member):
    med = _mk(member)
    assert med["active"] is True
    r = member.get("/api/meds/meds?view=active")
    assert r.status_code == 200
    d = r.json()["data"]
    assert d["count"] == 1 and d["meds"][0]["id"] == med["id"]
    assert d["meds"][0]["name"] == "Zytoquixinamine"
    r = member.get(f"/api/meds/meds/{med['id']}")
    assert r.status_code == 200
    assert r.json()["data"]["med"]["dose"] == "10 mg"
    assert "today" in r.json()["data"]


def test_create_validation_400(member):
    for over in ({"code": "abc"}, {"code": "123456789"},
                 {"route": "pill"}, {"start_day": "2026-02-30"},
                 {"end_day": "2025-12-31"}, {"name": ""},
                 {"prescriber_id": "has space"}):
        r = member.post("/api/meds/meds", json={**MED, **over})
        assert r.status_code == 400, over
        assert r.json()["error"]["code"] == "bad_request"


def test_update_fields_and_bad_view(member):
    med = _mk(member)
    r = harness_patch(member, f"/api/meds/meds/{med['id']}",
                      {"dose": "20 mg", "notes": "after breakfast"})
    assert r.status_code == 200
    m = r.json()["data"]["med"]
    assert m["dose"] == "20 mg" and m["notes"] == "after breakfast"
    assert r.json()["data"]["transition"] is None
    r = member.get("/api/meds/meds?view=bogus")
    assert r.status_code == 400


def harness_patch(ac, path, body):
    import httpx
    return ac._c.patch(
        path, json=body,
        headers={"Cookie": f"__Host-balm_s={ac.sid}",
                 "X-BALM-CSRF": ac.csrf,
                 "Origin": ac.settings.public_origin})


def test_delete(member):
    med = _mk(member)
    r = member.delete(f"/api/meds/meds/{med['id']}")
    assert r.status_code == 200
    r = member.get(f"/api/meds/meds/{med['id']}")
    assert r.status_code == 404


# ------------------------------------------------------- ownership + role
def test_ownership_404_across_members(harness, member, other):
    med = _mk(member)
    for method, path, kw in (
            ("GET", f"/api/meds/meds/{med['id']}", {}),
            ("PATCH", f"/api/meds/meds/{med['id']}", {"dose": "1 mg"}),
            ("DELETE", f"/api/meds/meds/{med['id']}", None)):
        if method == "PATCH":
            r = harness_patch(other, path, kw)
        elif method == "DELETE":
            r = other.delete(path)
        else:
            r = other.get(path)
        assert r.status_code == 404, (method, r.status_code)
        assert r.json()["error"]["code"] == "not_found"
    # check-in on someone else's med is a 404 too
    r = other.post(f"/api/meds/meds/{med['id']}/checkin",
                   json={"day": "2026-11-06"})
    assert r.status_code == 404
    r = other.delete(f"/api/meds/meds/{med['id']}/checkin/2026-11-06")
    assert r.status_code == 404
    # admin is not exempt: another person's med is a miss, not a allow
    admin = harness.login("admin")
    r = admin.get(f"/api/meds/meds/{med['id']}")
    assert r.status_code == 404
    # and the owner still sees it
    assert member.get(f"/api/meds/meds/{med['id']}").status_code == 200


# ---------------------------------------------------------------- consent
def test_store_consent_required(harness):
    from balm.core import consent as consent_mod

    denied = harness.login("member", consents=())
    # `store` ships allowed with the account (core DEFAULT_ALLOWED): revoke
    # it explicitly, exactly like the account page does.
    consent_mod.set_consent(denied.user["id"], "store", False,
                            actor_id=denied.user["id"])
    r = denied.post("/api/meds/meds", json=MED)
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "consent_required"
    member = harness.login("member")  # all scopes allowed
    med = _mk(member)
    r = denied.post(f"/api/meds/meds/{med['id']}/checkin",
                    json={"day": "2026-11-06"})
    assert r.status_code == 409
    r = denied.get("/api/meds/interactions")
    assert r.status_code == 200  # read-only, no consent wall
    # starting a check is not: with no consent at all it stops at the first wall
    r = denied.post("/api/meds/interactions/check", json={"mode": "local"})
    assert r.status_code == 409 and r.json()["error"]["message"] == "ai_processing"
    # reads are fine without store
    r = denied.get("/api/meds/meds")
    assert r.status_code == 200
    consent_mod.set_consent(denied.user["id"], "store", True,
                            actor_id=denied.user["id"])  # restore


# ------------------------------------------------------------ adherence
def test_checkin_day_bucket_and_undo(member):
    med = _mk(member)
    r = member.post(f"/api/meds/meds/{med['id']}/checkin",
                    json={"day": "2026-11-06"})
    assert r.status_code == 200 and r.json()["data"]["taken"] is True
    r = member.post(f"/api/meds/meds/{med['id']}/checkin",
                    json={"day": "2026-11-06"})
    assert r.status_code == 200  # idempotent
    r = member.get(f"/api/meds/adherence?from=2026-11-01&to=2026-11-30")
    days = r.json()["data"]["days"]
    assert days == [{"med_id": med["id"], "day": "2026-11-06"}]
    r = member.delete(f"/api/meds/meds/{med['id']}/checkin/2026-11-06")
    assert r.status_code == 200 and r.json()["data"]["taken"] is False
    assert member.get("/api/meds/adherence").json()["data"]["count"] == 0


def test_checkin_future_rejected(member):
    from datetime import date, timedelta
    med = _mk(member)
    far = (date.fromisoformat(engine.today_utc())
           + timedelta(days=engine.CHECKIN_SLACK_DAYS + 1)).isoformat()
    r = member.post(f"/api/meds/meds/{med['id']}/checkin",
                    json={"day": far})
    assert r.status_code == 400
    r = member.post(f"/api/meds/meds/{med['id']}/checkin",
                    json={"day": "not-a-day"})
    assert r.status_code == 400


def test_checkin_unknown_med_404(member):
    r = member.post("/api/meds/meds/deadbeef/checkin",
                    json={"day": "2026-11-06"})
    assert r.status_code == 404


# ------------------------------------------------------ stop/restart + timeline
def test_stop_restart_timeline_and_audit(harness, member):
    med = _mk(member, end_day="2026-12-24")
    uid = member.user["id"]

    def mine():
        return [e for e in _events(uid) if e["ref_id"] == med["id"]]

    ev = mine()
    assert len(ev) == 1
    assert ev[0]["kind"] == "start" and ev[0]["card"] == "meds"
    assert "Zytoquixinamine" in ev[0]["title"]

    r = harness_patch(member, f"/api/meds/meds/{med['id']}",
                      {"active": False, "end_day": "2026-03-01"})
    assert r.status_code == 200
    assert r.json()["data"]["transition"] == "stop"
    stopped = r.json()["data"]["med"]
    assert stopped["active"] is False and stopped["end_day"] == "2026-03-01"
    # stopped med moved to history
    r = member.get("/api/meds/meds?view=history")
    assert [m["id"] for m in r.json()["data"]["meds"]] == [med["id"]]
    stops = [e for e in mine() if e["kind"] == "stop"]
    assert len(stops) == 1 and stops[0]["occurred_at"] == "2026-03-01"

    r = harness_patch(member, f"/api/meds/meds/{med['id']}", {"active": True})
    assert r.json()["data"]["transition"] == "restart"
    assert r.json()["data"]["med"]["end_day"] is None
    kinds = [e["kind"] for e in mine()]
    assert kinds.count("start") == 2 and kinds.count("stop") == 1

    acts = [e["action"] for e in audit_mod.for_subject(uid, limit=50)]
    for want in ("meds.add", "meds.stop", "meds.restart"):
        assert want in acts, want


def test_audit_meta_shape(harness, member):
    """Audit rows must carry only contract-legal meta (no clinical values)."""
    import meds_fakes as mf

    med = _mk(member)
    _mk(member, name="Secobine", code="222222")
    member.post(f"/api/meds/meds/{med['id']}/checkin",
                json={"day": "2026-11-06"})
    job, _data = mf.run_check(member, mode="local")   # the harness's fake library + model
    assert job["status"] == "done", job
    rows = [e for e in
            audit_mod.for_subject(member.user["id"], limit=50)
            if e["action"].startswith("meds.")]
    assert rows, "no meds.* audit rows written"
    meta_val_re = __import__("re").compile(r"^[A-Za-z0-9_.:\-]{1,64}$")
    for e in rows:
        assert e["action"].startswith("meds.")
        meta = e.get("meta") or {}
        for k, v in meta.items():
            assert isinstance(v, (int, float, bool, str))
            if isinstance(v, str):
                assert meta_val_re.fullmatch(v), (e["action"], k, v)
    acts = [e["action"] for e in rows]
    assert "meds.checkin" in acts and "meds.interactions" in acts
    assert "meds.interactions_start" in acts
    blob = json.dumps([e.get("meta") for e in rows])
    assert "Zytoquixinamine" not in blob and "Secobine" not in blob  # counts only, no names


# ------------------------------------------------------------ card/export
class _RC:
    """Minimal RequestContext for CardSpec.summary / E1 export hook."""

    def __init__(self, harness, ac):
        from types import SimpleNamespace

        from balm.core import crypto, db as db_mod
        self.user = SimpleNamespace(id=ac.user["id"])
        self.db = db_mod.get_db()
        self.ukey = crypto.keyring.for_user(ac.user["id"])
        self.settings = harness.settings


def test_card_summary_shape(harness, member):
    _mk(member)
    _mk(member, name="Secobine", code="222222", end_day=LATER)
    out = meds_routes.card_summary(_RC(harness, member))
    assert set(out) >= {"rows", "source", "as_of", "stale", "error"}
    assert len(out["rows"]) <= 6
    labels = {r["label"]: r["value"] for r in out["rows"]}
    assert labels["Active"] == "2"
    assert labels["Next course ends"] == LATER
    assert labels["Taken today"] == "0"
    # the tile speaks to a patient: no "stub", no roadmap codes
    text = " ".join(f"{r['label']} {r['value']} {r.get('hint', '')}"
                    for r in out["rows"])
    assert "stub" not in text and "W4" not in text
    assert labels["Interaction check"] == "—"
    hints = {r["label"]: r.get("hint") for r in out["rows"]}
    assert hints["Interaction check"] == "not run yet"


def test_finished_course_is_not_counted_as_active(harness, member):
    """A short course whose last day has passed is over, even though nobody
    pressed Stop: the tile and summary stop counting it, and the interaction
    check leaves it out."""
    _mk(member)                                            # ongoing
    _mk(member, name="Secobine", code="222222",
        start_day="2025-11-01", end_day="2025-11-07")      # finished course
    _mk(member, name="Tertiamine", code="333333", end_day=LATER)
    d = member.get("/api/meds/summary").json()["data"]
    assert d["active"] == 2 and d["history"] == 1
    assert d["next_stop"] == LATER
    assert d["with_code"] == 2
    out = meds_routes.card_summary(_RC(harness, member))
    labels = {r["label"]: r["value"] for r in out["rows"]}
    assert labels["Active"] == "2" and labels["Past"] == "1"
    # the row itself is untouched: still listed, still restartable
    meds = member.get("/api/meds/meds?view=active").json()["data"]["meds"]
    assert len(meds) == 3
    listed = member.get("/api/meds/interactions").json()["data"]["medicines"]
    assert {m["name"] for m in listed} == {"Zytoquixinamine", "Tertiamine"}  # the finished one is out
    import meds_fakes as mf
    job, data = mf.run_check(member, mode="local")
    assert sorted(job["medicines"]) == ["Tertiamine", "Zytoquixinamine"]
    assert sorted(m["typed"] for m in data["last"]["medicines"]) == ["Tertiamine", "Zytoquixinamine"]
    assert data["last"]["covered"] == {"tertiamine": "Tertiamine", "zytoquixinamine": "Zytoquixinamine"}


def test_card_summary_degrades_for_empty(harness, member):
    out = meds_routes.card_summary(_RC(harness, member))
    labels = {r["label"]: r["value"] for r in out["rows"]}
    assert labels["Active"] == "0" and labels["Next course ends"] == "—"
    # nothing to say: every value is an "empty" value, so home shows the
    # card as one quiet line instead of a tile headlined "stub"
    assert all(v in ("0", "—") for v in labels.values()), labels


def test_export_json_and_csv(harness, member):
    med = _mk(member)
    member.post(f"/api/meds/meds/{med['id']}/checkin",
                json={"day": "2026-11-06"})
    r = member.get("/api/meds/export?format=json")
    assert r.status_code == 200
    assert "attachment" in r.headers.get("content-disposition", "")
    data = json.loads(r.content)
    assert data[0]["name"] == "Zytoquixinamine"
    r = member.get("/api/meds/export?format=csv")
    assert r.status_code == 200
    # for a person to read: the medicine by name, never by its id
    assert r.content.decode().splitlines() == ["medicine,dose,day,taken",
                                               "Zytoquixinamine,10 mg,2026-11-06,1"]
    assert med["id"].encode() not in r.content
    r = member.get("/api/meds/export?format=bogus")
    assert r.status_code == 400
    acts = [e["action"] for e in
            audit_mod.for_subject(member.user["id"], limit=10)]
    assert "meds.export" in acts


def test_e1_export_hook(harness, member):
    med = _mk(member, notes="secret adherence note")
    member.post(f"/api/meds/meds/{med['id']}/checkin",
                json={"day": "2026-11-06"})
    rc = _RC(harness, member)
    assert LANE.export is not None  # E1 hook present
    files = LANE.export(rc)
    assert set(files) == {"medications.json", "adherence.csv", "notes.txt"}
    assert b"Zytoquixinamine" in files["medications.json"]
    assert b"secret adherence note" in files["notes.txt"]
    assert b"2026-11-06" in files["adherence.csv"]


def test_summary_endpoint(member):
    _mk(member, end_day=LATER)
    r = member.get("/api/meds/summary")
    assert r.status_code == 200
    d = r.json()["data"]
    assert d["active"] == 1 and d["next_stop"] == LATER


# ---------------------------------------- SECFIX-B2: security review H6 and M4

def _withdraw_every_consent(ac):
    from balm.core import consent as consent_mod
    for scope in consent_mod.SCOPES:
        consent_mod.set_consent(ac.user["id"], scope, False, actor_id=ac.user["id"])


def _audit_text(uid):
    """Everything the audit log holds about this person, as one string."""
    from balm.core import db as db_mod
    rows = db_mod.get_db().execute(
        "SELECT action, target_type, target_id, meta_json FROM audit_log"
        " WHERE subject_user_id=? ORDER BY seq", (uid,)).fetchall()
    return json.dumps([dict(r) for r in rows])


def test_removing_a_medicine_or_a_taken_mark_needs_no_consent(harness, member):
    """Review M4: withdrawing consent must never block cleanup."""
    med = _mk(member)
    day = engine.today_utc()
    assert member.post(f"/api/meds/meds/{med['id']}/checkin", json={"day": day}).status_code == 200
    _withdraw_every_consent(member)
    r = member.post("/api/meds/meds", json=MED)        # adding still needs it
    assert r.status_code == 409 and r.json()["error"]["code"] == "consent_required"
    assert member.delete(f"/api/meds/meds/{med['id']}/checkin/{day}").status_code == 200
    assert member.delete(f"/api/meds/meds/{med['id']}").status_code == 200
    assert member.get("/api/meds/meds").json()["data"]["count"] == 0


def test_the_audit_trail_never_holds_a_medicine_its_code_route_or_a_day(harness, member):
    """Review H6: audit rows outlive the account; they say what happened only."""
    med = _mk(member, name="Zytoquixinamine", code="111111", route="oral", start_day="2019-03-04")
    member.post(f"/api/meds/meds/{med['id']}/checkin", json={"day": engine.today_utc()})
    r = harness_patch(member, f"/api/meds/meds/{med['id']}", {"active": False, "end_day": "2031-07-08"})
    assert r.status_code == 200, r.text
    rows = {e["action"]: e for e in audit_mod.for_subject(member.user["id"], limit=50)}
    assert rows["meds.add"]["meta"] == {"coded": True}
    assert rows["meds.stop"]["meta"] == {"dated": True}
    assert rows["meds.checkin"]["meta"] is None
    text = _audit_text(member.user["id"])
    for secret in ("Zytoquixinamine", "111111", "oral", "2019-03-04", "2031-07-08", "10 mg"):
        assert secret not in text, secret
