"""API tests for the case lane through the harness (CONTRACT §11):
auth, wrong-user isolation (404 never 403), consent gates, audit rows,
timeline events, the halted showpiece, the D15 release gate, E1 export."""
from __future__ import annotations

import json

from balm.core import audit as audit_mod
from balm.core import timeline as timeline_mod


def make_case(ac, title="Knee pain after a fall", condition="knee sprain"):
    r = ac.post("/api/case/cases", json={"title": title, "condition": condition})
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _d(r):
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _patch(ac, path, json=None):
    """PATCH via the raw client with the authed client's headers."""
    return ac._c.patch(path, json=json, headers=ac._headers())


# ------------------------------------------------------------- lifecycle
def test_auth_required(harness, member):
    # unauthenticated GET -> 401; unauthenticated POST is refused by the
    # CSRF/Origin middleware before auth (403 csrf) — both are hard walls.
    for path in ("/api/case/cases", "/api/case/summary"):
        r = harness.client.get(path)
        assert r.status_code == 401, (path, r.status_code)
    r = harness.client.post("/api/case/cases", json={})
    assert r.status_code == 403
    assert r.json()["error"]["code"] in ("csrf", "forbidden")


def test_create_and_get_case(member):
    d = make_case(member, "Knee pain after a fall", "knee sprain")
    cid = d["case"]["id"]
    assert d["case"]["status"] == "active"
    assert len(d["steps"]) == 9
    r = _d(member.get(f"/api/case/cases/{cid}"))
    assert r["current_step"] == 1
    assert r["case"]["title"] == "Knee pain after a fall"
    assert all(s["state"] == "todo" for s in r["steps"])


def test_create_validates_title(member):
    r = member.post("/api/case/cases", json={"title": ""})
    assert r.status_code == 400
    r = member.post("/api/case/cases", json={"title": "x" * 201})
    assert r.status_code == 400


def test_list_filters_status(member):
    make_case(member, "One")
    d = _d(member.get("/api/case/cases?status=halted"))
    assert d["count"] == 0
    d = _d(member.get("/api/case/cases"))
    assert d["count"] == 1
    r = member.get("/api/case/cases?status=bogus")
    assert r.status_code == 400


# -------------------------------------------------------------- isolation
def test_wrong_user_isolation_404(harness, member, other, admin):
    cid = make_case(member)["case"]["id"]
    for ac in (other, admin):
        r = ac.get(f"/api/case/cases/{cid}")
        assert r.status_code == 404, r.status_code
        assert r.json()["error"]["code"] == "not_found"
        assert ac.get(f"/api/case/cases/{cid}/notes").status_code == 404
        assert ac.post(f"/api/case/cases/{cid}/notes",
                       json={"body": "x"}).status_code == 404
        assert ac.post(f"/api/case/cases/{cid}/status",
                       json={"status": "halted"}).status_code == 404
        assert ac.get(f"/api/case/cases/{cid}/links").status_code == 404
        assert ac.post(f"/api/case/cases/{cid}/sheet",
                       json={}).status_code == 404
    # listing shows only own rows
    assert _d(other.get("/api/case/cases"))["count"] == 0
    # a note id from another user is also just a miss
    r = member.post(f"/api/case/cases/{cid}/notes", json={"body": "mine"})
    nid = _d(r)["note"]["id"]
    assert _patch(other, f"/api/case/notes/{nid}",
                  json={"on_sheet": True}).status_code == 404
    assert other.delete(f"/api/case/notes/{nid}").status_code == 404


# ---------------------------------------------------------------- consent
def test_store_consent_required(harness, member):
    member.put("/api/account/consents",
               json={"consents": {"store": False}})
    r = member.post("/api/case/cases", json={"title": "Nope"})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "consent_required"
    member.put("/api/account/consents", json={"consents": {"store": True}})
    assert member.post("/api/case/cases", json={"title": "Now"}).status_code == 200


def test_share_clinician_consent_required_for_release(member):
    d = make_case(member)
    cid = d["case"]["id"]
    sheet = _d(member.post(f"/api/case/cases/{cid}/sheet", json={}))["sheet"]
    member.put("/api/account/consents",
               json={"consents": {"share_clinician": False}})
    r = member.post(f"/api/case/sheets/{sheet['id']}/release",
                    json={"confirm": True})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "consent_required"
    assert "share_clinician" in r.text
    member.put("/api/account/consents",
               json={"consents": {"share_clinician": True}})
    r = member.post(f"/api/case/sheets/{sheet['id']}/release",
                    json={"confirm": True})
    assert r.status_code == 200


# ------------------------------------------------------------- the spine
def test_step_lifecycle_and_gate(member):
    cid = make_case(member)["case"]["id"]
    d = _d(member.post(f"/api/case/cases/{cid}/steps/2",
                       json={"state": "needs", "note": "check with clinic"}))
    assert d["case"]["status"] == "gate"
    assert d["step"]["note"] == "check with clinic"
    d = _d(member.post(f"/api/case/cases/{cid}/steps/2",
                       json={"state": "done"}))
    assert d["case"]["status"] == "active"
    _ = _d(member.post(f"/api/case/cases/{cid}/steps/1", json={"state": "done"}))
    d = _d(member.get(f"/api/case/cases/{cid}"))
    assert d["steps"][1]["state"] == "done"
    assert d["current_step"] == 3
    r = member.post(f"/api/case/cases/{cid}/steps/11",
                    json={"state": "done"})
    assert r.status_code == 400
    r = member.post(f"/api/case/cases/{cid}/steps/2",
                    json={"state": "bogus"})
    assert r.status_code == 400


def test_halt_is_the_showpiece(harness, member):
    cid = make_case(member)["case"]["id"]
    _ = _d(member.post(f"/api/case/cases/{cid}/steps/1", json={"state": "done"}))
    d = _d(member.post(f"/api/case/cases/{cid}/status",
                       json={"status": "halted", "reason": "waiting for new scan"}))
    assert d["case"]["status"] == "halted"
    assert d["case"]["halt_reason"] == "waiting for new scan"
    # every mutation refuses, honestly
    r = member.post(f"/api/case/cases/{cid}/steps/2", json={"state": "done"})
    assert r.status_code == 409 and "halted" in r.json()["error"]["message"]
    assert member.post(f"/api/case/cases/{cid}/notes",
                       json={"body": "x"}).status_code == 409
    assert member.post(f"/api/case/cases/{cid}/links",
                       json={"step_n": 1, "kind": "imaging",
                             "ref_id": "a" * 16}).status_code == 409
    assert member.post(f"/api/case/cases/{cid}/sheet",
                       json={}).status_code == 409
    assert _patch(member, f"/api/case/cases/{cid}",
                  json={"title": "new"}).status_code == 409
    # reads still work
    assert member.get(f"/api/case/cases/{cid}").status_code == 200
    # resume is a human act, then writes flow again
    d = _d(member.post(f"/api/case/cases/{cid}/status",
                       json={"status": "active"}))
    assert d["case"]["status"] == "active"
    assert member.post(f"/api/case/cases/{cid}/notes",
                       json={"body": "flows again"}).status_code == 200


def test_status_fsm_refuses_bad_transitions(member):
    cid = make_case(member)["case"]["id"]
    r = member.post(f"/api/case/cases/{cid}/status", json={"status": "active"})
    assert r.status_code == 409
    r = member.post(f"/api/case/cases/{cid}/status", json={"status": "nope"})
    assert r.status_code == 400
    _ = _d(member.post(f"/api/case/cases/{cid}/status",
                       json={"status": "closed"}))
    r = member.post(f"/api/case/cases/{cid}/status", json={"status": "active"})
    assert r.status_code == 409  # closed is terminal
    assert member.post(f"/api/case/cases/{cid}/notes",
                       json={"body": "frozen"}).status_code == 409


def test_closed_case_emits_followup(harness, member):
    cid = make_case(member)["case"]["id"]
    _ = _d(member.post(f"/api/case/cases/{cid}/status",
                       json={"status": "closed"}))
    evs = timeline_mod.list(member.user["id"], cards=["case"])
    kinds = [e["kind"] for e in evs]
    assert "followup" in kinds
    f = next(e for e in evs if e["kind"] == "followup")
    assert f["occurred_at"] > "2026-"  # a future date, not today's stamp


# ---------------------------------------------------------------- links
def test_link_blob_checks_ownership(harness, member):
    from balm.core.blobs import BlobStore

    cid = make_case(member)["case"]["id"]
    blobs = BlobStore(str(harness.settings.data_dir))
    ref = blobs.put(member.user["id"], "scan", b"knee-mri-bytes",
                    mime="application/octet-stream")
    d = _d(member.post(f"/api/case/cases/{cid}/links",
                       json={"step_n": 1, "kind": "blob", "ref_id": ref.id,
                             "label": "my scan"}))
    assert d["link"]["blob_meta"]["size"] == len(b"knee-mri-bytes")
    assert d["link"]["blob_meta"]["mime"] == "application/octet-stream"
    # an unknown/foreign blob id is a plain 404 (never a silent link)
    r = member.post(f"/api/case/cases/{cid}/links",
                    json={"step_n": 1, "kind": "blob", "ref_id": "f" * 32})
    assert r.status_code == 404
    r = member.post(f"/api/case/cases/{cid}/links",
                    json={"step_n": 1, "kind": "wallet", "ref_id": "x"})
    assert r.status_code == 400


def test_link_other_lane_ids_stored_verbatim(member):
    cid = make_case(member)["case"]["id"]
    d = _d(member.post(f"/api/case/cases/{cid}/links",
                       json={"step_n": 3, "kind": "swarm",
                             "ref_id": "run-4711", "label": "swarm read"}))
    assert d["link"]["ref_id"] == "run-4711"
    assert d["link"]["kind"] == "swarm"
    d = _d(member.get(f"/api/case/cases/{cid}/links"))
    assert d["links"][0]["label"] == "swarm read"
    r = member.delete(f"/api/case/links/{d['links'][0]['id']}")
    assert r.status_code == 200
    assert member.get(f"/api/case/cases/{cid}/links").json()["data"]["links"] == []


# ----------------------------------------------------------------- notes
def test_notes_encrypted_and_sheet_flag(member, harness):
    cid = make_case(member)["case"]["id"]
    d = _d(member.post(f"/api/case/cases/{cid}/notes",
                       json={"body": "Pain worse on stairs.",
                             "on_sheet": True}))
    assert d["note"]["on_sheet"] is True
    # raw db has no plaintext
    row = harness.client and _raw_row(harness, "case_notes", d["note"]["id"])
    assert b"Pain worse on stairs." not in row
    d = _d(_patch(member, f"/api/case/notes/{d['note']['id']}",
                  json={"on_sheet": False}))
    assert d["note"]["on_sheet"] is False
    assert member.delete(f"/api/case/notes/{d['note']['id']}").status_code == 200


def _raw_row(harness, table, rid):
    from balm.core import db as db_mod
    con = db_mod.get_db()
    r = con.execute(f"SELECT * FROM {table} WHERE id=?", (rid,)).fetchone()
    return bytes(r["body_enc"]) if "body_enc" in r.keys() else b""


# ---------------------------------------------------------------- sheets
def test_sheet_build_and_release_gate(harness, member):
    cid = make_case(member)["case"]["id"]
    _ = _d(member.post(f"/api/case/cases/{cid}/steps/5",
                       json={"state": "done", "note": "Swollen inner knee."}))
    _ = _d(member.post(f"/api/case/cases/{cid}/links",
                       json={"step_n": 5, "kind": "imaging",
                             "ref_id": "study-77"}))
    _ = _d(member.post(f"/api/case/cases/{cid}/notes",
                       json={"body": "I can still walk.", "on_sheet": True}))
    d = _d(member.post(f"/api/case/cases/{cid}/sheet", json={
        "questions": ["Do I need an X-ray?"],
        "next_steps": ["Book a follow-up in two weeks."]}))
    sheet = d["sheet"]
    p = sheet["payload"]
    assert sheet["released_at"] is None
    assert p["counts"]["cited"] >= 2
    assert any(f["confidence"] == "patient-verified" for f in p["cited"])
    assert p["reading_grade"] is not None and p["reading_grade"] <= 8.0
    assert "not medical advice" in p["not_medical_advice"]
    # release without confirm is refused
    r = member.post(f"/api/case/sheets/{sheet['id']}/release", json={})
    assert r.status_code == 400
    r = member.post(f"/api/case/sheets/{sheet['id']}/release",
                    json={"confirm": "yes"})
    assert r.status_code == 400
    # deliberate release works, freezes, and is audited
    d = _d(member.post(f"/api/case/sheets/{sheet['id']}/release",
                       json={"confirm": True}))
    assert d["sheet"]["released_at"] is not None
    r = member.post(f"/api/case/sheets/{sheet['id']}/release",
                    json={"confirm": True})
    assert r.status_code == 409  # already released
    # a new draft is a new version
    d2 = _d(member.post(f"/api/case/cases/{cid}/sheet", json={}))
    assert d2["sheet"]["version"] == 2
    # versions listing
    d3 = _d(member.get(f"/api/case/cases/{cid}/sheets"))
    assert d3["count"] == 2


def test_sheet_print_is_text_and_audited(harness, member):
    cid = make_case(member)["case"]["id"]
    sheet = _d(member.post(f"/api/case/cases/{cid}/sheet",
                           json={"questions": ["One question?"]}))["sheet"]
    r = member.get(f"/api/case/sheets/{sheet['id']}/print")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/plain")
    assert "[ ] One question?" in r.text
    assert "not medical advice" in r.text


def test_sheet_isolation(harness, member, other):
    cid = make_case(member)["case"]["id"]
    sheet = _d(member.post(f"/api/case/cases/{cid}/sheet", json={}))["sheet"]
    assert other.get(f"/api/case/sheets/{sheet['id']}").status_code == 404
    assert other.get(f"/api/case/sheets/{sheet['id']}/print").status_code == 404
    r = other.post(f"/api/case/sheets/{sheet['id']}/release",
                   json={"confirm": True})
    assert r.status_code == 404


# ------------------------------------------------------- audit + timeline
def test_audit_rows_written(harness, member):
    cid = make_case(member)["case"]["id"]
    _ = _d(member.post(f"/api/case/cases/{cid}/steps/1", json={"state": "done"}))
    _ = _d(member.post(f"/api/case/cases/{cid}/notes", json={"body": "n"}))
    sheet = _d(member.post(f"/api/case/cases/{cid}/sheet", json={}))["sheet"]
    _ = _d(member.post(f"/api/case/sheets/{sheet['id']}/release",
                       json={"confirm": True}))
    _ = member.get(f"/api/case/sheets/{sheet['id']}/print")
    evs = [e for e in audit_mod.for_subject(member.user["id"], limit=200)
           if e["action"].startswith("case.")]
    actions = [e["action"] for e in evs]
    for expected in ("case.create", "case.step", "case.note_add",
                     "case.sheet_build", "case.sheet_release",
                     "case.sheet_print"):
        assert expected in actions, expected


def test_timeline_events_emitted(harness, member):
    cid = make_case(member)["case"]["id"]
    _ = _d(member.post(f"/api/case/cases/{cid}/notes", json={"body": "n"}))
    sheet = _d(member.post(f"/api/case/cases/{cid}/sheet", json={}))["sheet"]
    _ = _d(member.post(f"/api/case/sheets/{sheet['id']}/release",
                       json={"confirm": True}))
    evs = timeline_mod.list(member.user["id"], cards=["case"])
    kinds = [e["kind"] for e in evs]
    for expected in ("created", "note", "sheet", "released"):
        assert expected in kinds, expected
    rel = next(e for e in evs if e["kind"] == "released")
    assert rel["ref_type"] == "sheet" and rel["ref_id"] == sheet["id"]
    crt = next(e for e in evs if e["kind"] == "created")
    assert crt["ref_type"] == "case" and crt["ref_id"] == cid


# ------------------------------------------------------------- card + E1
def test_card_summary_shape_and_speed(harness, member):
    make_case(member, "Alpha")
    cid = make_case(member, "Beta")["case"]["id"]
    _ = _d(member.post(f"/api/case/cases/{cid}/status", json={"status": "halted"}))
    import time as _t
    t0 = _t.monotonic()
    r = member.get("/api/home/cards")
    dt = _t.monotonic() - t0
    assert r.status_code == 200
    card = next(c for c in r.json()["data"]["cards"] if c["kind"] == "case")
    assert dt < 2.0
    labels = [row["label"] for row in card["rows"]]
    assert "Cases" in labels and "Halted" in labels
    assert card["badge"]["tone"] == "hold" and "halted" in card["badge"]["text"]
    assert card["source"] and card["as_of"]
    # "Last activity" is the whole timestamp, so the home page can print it in
    # the reader's own time zone (a cut-off UTC date read as tomorrow at night)
    last = next(row for row in card["rows"] if row["label"] == "Last activity")
    from datetime import datetime as _dt
    assert "T" in last["value"] and len(last["value"]) > 10
    assert _dt.fromisoformat(last["value"]).tzinfo is not None
    for row in card["rows"]:
        assert set(row) <= {"label", "value", "hint"}  # TileData row shape


def test_card_summary_without_cases_has_a_plain_dash(harness, member):
    r = member.get("/api/home/cards")
    card = next(c for c in r.json()["data"]["cards"] if c["kind"] == "case")
    last = next(row for row in card["rows"] if row["label"] == "Last activity")
    assert last["value"] == "—"


def test_lane_summary(member):
    make_case(member)
    d = _d(member.get("/api/case/summary"))
    assert d["total"] == 1 and d["active"] == 1 and d["halted"] == 0


def test_e1_export_hook(harness, member):
    cid = make_case(member, "Exported case", "sprain")["case"]["id"]
    _ = _d(member.post(f"/api/case/cases/{cid}/steps/5",
                       json={"state": "done", "note": "Swollen."}))
    _ = _d(member.post(f"/api/case/cases/{cid}/notes",
                       json={"body": "note text", "on_sheet": True}))
    sheet = _d(member.post(f"/api/case/cases/{cid}/sheet",
                           json={"questions": ["Q?"]}))["sheet"]
    from balm.lanes.case.routes import account_export
    rc = _rc_for(harness, member)
    files = account_export(rc)
    assert "cases.json" in files
    payload = json.loads(files["cases.json"])
    case = payload["cases"][0]
    assert case["title"] == "Exported case"
    assert payload["notes"][cid][0]["body"] == "note text"
    txtkey = f"sheet-{cid}-v{sheet['version']}.txt"
    assert txtkey in files
    assert b"[ ] Q?" in files[txtkey]


def _rc_for(harness, ac):
    """A minimal RequestContext-shaped object for the E1 hook."""
    from types import SimpleNamespace
    from balm.core import db as db_mod
    from balm.core.crypto import keyring

    uid = ac.user["id"]

    class _RC:
        user = SimpleNamespace(id=uid, email=ac.user.get("email"),
                               display_name=ac.user.get("display_name"),
                               role=ac.user.get("role"))

        @property
        def db(self):
            return db_mod.get_db()

        @property
        def ukey(self):
            return keyring.for_user(uid)

    return _RC()


# ---------------------------------------------------------------- errors
def test_error_shapes(member):
    cid = make_case(member)["case"]["id"]
    r = member.post(f"/api/case/cases/{cid}/notes", json={"body": ""})
    assert r.status_code == 400 and r.json()["error"]["code"] == "bad_request"
    r = member.get("/api/case/cases/does-not-exist")
    assert r.status_code == 404
    r = member.post(f"/api/case/cases/{cid}/sheet",
                    json={"questions": ["x" * 501]})
    assert r.status_code == 400


# ---------------------------------------- SECFIX-B2: security review H6 and M4

def _withdraw_every_consent(ac):
    from balm.core import consent as consent_mod
    for scope in consent_mod.SCOPES:
        consent_mod.set_consent(ac.user["id"], scope, False, actor_id=ac.user["id"])


def test_deleting_a_link_and_a_note_needs_no_consent_and_the_trail_holds_no_typed_id(harness, member):
    """Review M4: withdrawing consent must never block cleanup. Review H6:
    the id typed into a link request is not written to the audit trail."""
    cid = make_case(member)["case"]["id"]   # this module's own helper (not another directory's conftest)
    note = _d(member.post(f"/api/case/cases/{cid}/notes", json={"body": "a synthetic note"}))["note"]
    link = _d(member.post(f"/api/case/cases/{cid}/links",
                          json={"step_n": 1, "kind": "imaging", "ref_id": "study-zebra-77"}))["link"]
    rows = [e for e in audit_mod.for_subject(member.user["id"], limit=50) if e["action"] == "case.link_add"]
    assert [e["meta"] for e in rows] == [{"step": 1, "kind": "imaging"}]
    assert "zebra" not in json.dumps(audit_mod.for_subject(member.user["id"], limit=50))
    _withdraw_every_consent(member)
    r = member.post(f"/api/case/cases/{cid}/notes", json={"body": "x"})      # adding still needs it
    assert r.status_code == 409 and r.json()["error"]["code"] == "consent_required"
    assert member.delete(f"/api/case/links/{link['id']}").status_code == 200
    assert member.delete(f"/api/case/notes/{note['id']}").status_code == 200
    assert _d(member.get(f"/api/case/cases/{cid}/links"))["links"] == []
