"""API tests through the harness (CONTRACT §11): auth, CSRF/Origin,
ownership 404s (member + admin), consent gates, audit rows, timeline
events, honest proof-lane pending state + duck-typed pickup, VISIT
contacts contract, page/card/export surfaces."""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone

import pytest

from balm.core import audit as audit_mod
from balm.core import consent as consent_mod
from balm.core import timeline as timeline_mod
from balm.lanes.careteam import routes as ct_routes


def today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _patch(u, path, json):
    """AuthedClient has no .patch; send its cookie/CSRF/Origin manually."""
    return u._c.patch(path, json=json, headers=u._headers())


def add_person(ac, **over):
    body = {"name": "Dr. Ada Fake", "role": "physician",
            "org": "Alpha Clinic", "notes": "desk phone only"}
    body.update(over)
    r = ac.post("/api/careteam/people", json=body)
    assert r.status_code == 200, r.text
    return r.json()["data"]["person"]


def add_allow(ac, person_id, **over):
    body = {"scope": {"kind": "class", "cls": "imaging"},
            "expires_on": "2027-06-01"}
    body.update(over)
    r = ac.post(f"/api/careteam/people/{person_id}/allows", json=body)
    assert r.status_code == 200, r.text
    return r.json()["data"]["allow"]


# ------------------------------------------------------------ auth basics
def test_unauthenticated_is_401(harness):
    for path in ["/api/careteam/people", "/api/careteam/summary",
                 "/api/careteam/allows"]:
        r = harness.client.get(path)
        assert r.status_code == 401, path
        assert r.json()["error"]["code"] == "auth_required"


def test_csrf_and_origin_required(harness, member):
    # cookie but no CSRF token -> 403 csrf
    r = member.raw_post("/api/careteam/people", json={"name": "x"},
                        headers={"Origin": harness.settings.public_origin,
                                 "Cookie":
                                 f"__Host-balm_s={member.sid}"})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "csrf"
    # CSRF but wrong Origin -> 403
    r2 = member.raw_post(
        "/api/careteam/people", json={"name": "x"},
        headers={"X-BALM-CSRF": member.csrf, "Origin": "https://evil.test",
                 "Cookie": f"__Host-balm_s={member.sid}"})
    assert r2.status_code == 403


# ------------------------------------------------------------ people CRUD
def test_person_crud_and_validation(harness, member):
    p = add_person(member)
    assert p["name"] == "Dr. Ada Fake" and p["n_allows"] == 0

    r = member.get(f"/api/careteam/people/{p['id']}")
    assert r.status_code == 200 and \
        r.json()["data"]["person"]["role"] == "physician"

    r = _patch(member, f"/api/careteam/people/{p['id']}",
               json={"org": "Beta Hospital"})
    assert r.json()["data"]["person"]["org"] == "Beta Hospital"

    listing = member.get("/api/careteam/people").json()["data"]
    assert listing["count"] == 1

    # bad input never reaches storage
    for bad in [{"name": "", "role": "physician"},
                {"name": "ok", "role": "wizard"},
                {"name": "x" * 201, "role": "physician"}]:
        rr = member.post("/api/careteam/people", json=bad)
        assert rr.status_code == 400, bad

    rr = member.delete(f"/api/careteam/people/{p['id']}")
    assert rr.status_code == 200
    assert member.get(f"/api/careteam/people/{p['id']}").status_code == 404


def _careteam_rows(uid):
    """Every Care team row of this person, opened: what the tables still hold."""
    from balm.core import crypto as crypto_mod
    from balm.core import db as db_mod
    from balm.lanes.careteam import engine
    st = engine.Store(uid, db_mod.get_db(), crypto_mod.keyring.for_user(uid))
    con = db_mod.get_db()
    counts = {t: con.execute(f"SELECT COUNT(*) c FROM careteam_{t} WHERE user_id=?",
                             (uid,)).fetchone()["c"] for t in ("people", "allows", "packs")}
    opened = json.dumps([st.list_people(), st.list_allows(today=today()), st.list_packs()])
    return counts, opened


def test_deleting_a_person_ends_their_allows_and_removes_their_packs(harness, member):
    """Deleting your own data is never refused: a person with sharing
    history goes together with their permissions (live, expired or
    withdrawn) and the packs prepared for them, and nothing that names them
    stays in a Care team table or on the timeline."""
    gone = add_person(member, name="Dr. The-runtime-host Quokka", org="Zebra Clinic", notes="zeppelin desk")
    stays = add_person(member, name="Ruth Pharm", role="pharmacy")
    live = add_allow(member, gone["id"], expires_on="2099-12-31")
    lapsed = add_allow(member, gone["id"], scope={"kind": "class", "cls": "labs"},
                       allowed_on="2020-01-01", expires_on="2020-02-01")
    withdrawn = add_allow(member, gone["id"], scope={"kind": "all"}, expires_on="2099-12-31")
    assert member.post(f"/api/careteam/allows/{withdrawn['id']}/revoke").status_code == 200
    kept = add_allow(member, stays["id"], expires_on="2099-12-31")
    statuses = {g["id"]: g["status"] for g in
                member.get("/api/careteam/allows").json()["data"]["allows"]}
    assert (statuses[live["id"]], statuses[lapsed["id"]], statuses[withdrawn["id"]]) == (
        "active", "expired", "revoked")
    handed = member.post(f"/api/careteam/allows/{live['id']}/packs", json={"note": "for the visit"})
    assert handed.status_code == 200, handed.text
    pack = handed.json()["data"]["pack"]
    assert member.post(f"/api/careteam/packs/{pack['id']}/deliver",
                       json={"note": "handed over at the desk", "method": "in person"}).status_code == 200
    spare = member.post(f"/api/careteam/allows/{live['id']}/packs", json={}).json()["data"]["pack"]
    kept_pack = member.post(f"/api/careteam/allows/{kept['id']}/packs", json={}).json()["data"]["pack"]
    uid = member.user["id"]
    assert _careteam_rows(uid)[0] == {"people": 2, "allows": 4, "packs": 3}
    assert "Quokka" in json.dumps([e["title"] for e in timeline_mod.list(uid, cards=["careteam"])])

    for scope in consent_mod.SCOPES:       # works with every consent withdrawn
        consent_mod.set_consent(uid, scope, False, actor_id=uid)
    r = member.delete(f"/api/careteam/people/{gone['id']}")
    assert r.status_code == 200, r.text
    assert r.json()["data"] == {"deleted": gone["id"], "allows_deleted": 3, "allows_ended": 2,
                                "packs_deleted": 2, "packs_delivered": 1}
    counts, opened = _careteam_rows(uid)
    assert counts == {"people": 1, "allows": 1, "packs": 1}, "the other person's rows are untouched"
    for word in ("The-runtime-host", "Quokka", "Zebra", "zeppelin", gone["id"], pack["id"], spare["id"], live["id"]):
        assert word not in opened, word
    assert kept["id"] in opened and kept_pack["id"] in opened and "Ruth Pharm" in opened
    for path in (f"/api/careteam/people/{gone['id']}", f"/api/careteam/allows/{live['id']}",
                 f"/api/careteam/packs/{pack['id']}"):
        assert member.get(path).status_code == 404, path
    titles = json.dumps([e["title"] for e in timeline_mod.list(uid, cards=["careteam"])])
    assert "Quokka" not in titles and "Ruth Pharm" in titles
    row = next(e for e in audit_mod.for_subject(uid, limit=80) if e["action"] == "careteam.person_delete")
    assert row["meta"] == {"allows": 3, "ended": 2, "packs": 2} and row["target_id"] == gone["id"]
    assert "Quokka" not in json.dumps(audit_mod.for_subject(uid, limit=80))
    assert member.delete(f"/api/careteam/people/{gone['id']}").status_code == 404


def test_another_member_cannot_delete_a_person_or_their_sharing(harness, member, other):
    p = add_person(member)
    add_allow(member, p["id"])
    assert other.delete(f"/api/careteam/people/{p['id']}").status_code == 404
    assert _careteam_rows(member.user["id"])[0] == {"people": 1, "allows": 1, "packs": 0}


# ------------------------------------------------------------- ownership
def test_ownership_404_member_and_admin(harness, member, other, admin):
    p = add_person(member)
    g = add_allow(member, p["id"])
    r = member.post(f"/api/careteam/allows/{g['id']}/packs", json={"note": "x"})
    pack = r.json()["data"]["pack"]

    for ac in (other, admin):
        assert ac.get(f"/api/careteam/people/{p['id']}").status_code == 404
        assert ac.get(f"/api/careteam/allows/{g['id']}").status_code == 404
        assert ac.get(f"/api/careteam/packs/{pack['id']}").status_code == 404
        assert ac.get(
            f"/api/careteam/contacts/{p['id']}").status_code == 404
        # no cross-writes either
        assert ac.post(f"/api/careteam/people/{p['id']}/allows",
                       json={"scope": {"kind": "all"},
                             "expires_on": "2027-01-01"}
                       ).status_code == 404
        assert ac.post(f"/api/careteam/packs/{pack['id']}/deliver",
                       json={"note": "steal"}).status_code == 404
        # and their listings see nothing
        assert ac.get("/api/careteam/people").json()["data"]["count"] == 0
        assert ac.get("/api/careteam/allows").json()["data"]["count"] == 0


def test_query_user_id_spoof_is_ignored(harness, member, other):
    p = add_person(member)
    r = other.get(f"/api/careteam/people/{p['id']}?user_id="
                  + member.user["id"])
    assert r.status_code == 404


def test_foreign_rows_404_even_without_consent(harness, member, other):
    """Consent gates never MASK ownership (live-smoke finding on real
    accounts, which start without share_clinician): a caller whose
    consents are revoked probing another member's rows gets 404 on every
    mutating route, not a 409 that leaks consent-state semantics."""
    p = add_person(member)
    g = add_allow(member, p["id"])
    pack = member.post(f"/api/careteam/allows/{g['id']}/packs",
                       json={}).json()["data"]["pack"]
    _revoke(other, "store")
    _revoke(other, "share_clinician")
    assert _patch(other, f"/api/careteam/people/{p['id']}",
                  json={"org": "x"}).status_code == 404
    assert other.delete(
        f"/api/careteam/people/{p['id']}").status_code == 404
    assert other.post(f"/api/careteam/people/{p['id']}/allows",
                      json={"scope": {"kind": "all"},
                            "expires_on": "2027-01-01"}).status_code == 404
    assert other.post(
        f"/api/careteam/allows/{g['id']}/revoke").status_code == 404
    assert other.post(f"/api/careteam/allows/{g['id']}/extend",
                      json={"expires_on": "2027-01-01"}).status_code == 404
    assert other.post(f"/api/careteam/allows/{g['id']}/packs",
                      json={}).status_code == 404
    assert other.post(f"/api/careteam/packs/{pack['id']}/deliver",
                      json={"note": "steal"}).status_code == 404


# --------------------------------------------------------------- consent
def _revoke(ac, scope):
    consent_mod.set_consent(ac.user["id"], scope, False,
                            actor_id=ac.user["id"])


def _allow_all(ac, scope):
    consent_mod.set_consent(ac.user["id"], scope, True,
                            actor_id=ac.user["id"])


def test_store_consent_gates_people_writes(harness, member):
    _revoke(member, "store")
    r = member.post("/api/careteam/people",
                    json={"name": "Nope", "role": "physician"})
    assert r.status_code == 409
    err = r.json()["error"]
    assert err["code"] == "consent_required" and err["message"] == "store"
    _allow_all(member, "store")
    assert member.post("/api/careteam/people",
                       json={"name": "Now ok", "role": "physician"}
                       ).status_code == 200


def test_share_consent_gates_allows_packs_delivery(harness, member):
    p = add_person(member)
    _revoke(member, "share_clinician")
    r = member.post(f"/api/careteam/people/{p['id']}/allows",
                    json={"scope": {"kind": "all"},
                          "expires_on": "2027-01-01"})
    assert r.status_code == 409
    assert r.json()["error"]["message"] == "share_clinician"
    _allow_all(member, "share_clinician")
    g = add_allow(member, p["id"])
    _revoke(member, "share_clinician")
    assert member.post(
        f"/api/careteam/allows/{g['id']}/packs",
        json={}).status_code == 409
    # allow survives as a ledger row; reads unaffected
    assert member.get("/api/careteam/allows").status_code == 200
    _allow_all(member, "share_clinician")
    pack = member.post(f"/api/careteam/allows/{g['id']}/packs",
                       json={}).json()["data"]["pack"]
    _revoke(member, "share_clinician")
    assert member.post(f"/api/careteam/packs/{pack['id']}/deliver",
                       json={"note": "x"}).status_code == 409


# --------------------------------------------------------------- allows
def test_allow_scopes_and_filters(harness, member):
    p = add_person(member, name="Dr. Ada Fake", role="physician")
    q = add_person(member, name="Ruth Pharm", role="pharmacy")
    add_allow(member, p["id"], scope={"kind": "all"},
              expires_on="2027-06-01")
    add_allow(member, q["id"], scope={"kind": "class", "cls": "labs"},
              expires_on=today())                      # expiring (0 days)
    add_allow(member, q["id"], scope={"kind": "cases",
                                      "case_ids": ["case-1", "case-1"]},
              allowed_on="2026-09-01", expires_on="2026-10-01")  # expired

    d = member.get("/api/careteam/allows").json()["data"]
    assert d["count"] == 3
    names = {g["person_name"] for g in d["allows"]}
    assert names == {"Dr. Ada Fake", "Ruth Pharm"}
    cases = [g for g in d["allows"]
             if g["scope"].get("kind") == "cases"][0]
    assert cases["scope"]["case_ids"] == ["case-1"]      # deduped
    assert cases["status"] == "expired"

    d2 = member.get("/api/careteam/allows?status=expiring").json()["data"]
    assert d2["count"] == 1 and d2["allows"][0]["status"] == "expiring"
    d3 = member.get(
        f"/api/careteam/allows?person_id={p['id']}").json()["data"]
    assert d3["count"] == 1
    assert member.get(
        "/api/careteam/allows?status=bogus").status_code == 400
    assert member.get(
        "/api/careteam/allows?person_id=!!bad!!").status_code == 400

    per_person = member.get(
        f"/api/careteam/people/{q['id']}/allows").json()["data"]["allows"]
    assert len(per_person) == 2


def test_allow_validation(harness, member):
    p = add_person(member)
    base = {"scope": {"kind": "all"}}
    assert member.post(f"/api/careteam/people/{p['id']}/allows",
                       json={**base, "expires_on": "not-a-date"}
                       ).status_code == 400
    assert member.post(f"/api/careteam/people/{p['id']}/allows",
                       json={**base, "allowed_on": "2026-12-01",
                             "expires_on": "2026-11-01"}).status_code == 400
    assert member.post(f"/api/careteam/people/{p['id']}/allows",
                       json={**base, "expires_on": "2027-01-01",
                             "note": "n" * 501}).status_code == 400
    assert member.post("/api/careteam/people/does-not-exist/allows",
                       json={**base, "expires_on": "2027-01-01"}
                       ).status_code == 404


def test_revoke_and_extend(harness, member):
    p = add_person(member)
    g = add_allow(member, p["id"])
    r = member.post(f"/api/careteam/allows/{g['id']}/revoke")
    assert r.status_code == 200
    body = r.json()["data"]["allow"]
    assert body["revoked"] is True and body["status"] == "revoked"
    again = member.post(f"/api/careteam/allows/{g['id']}/revoke")
    assert again.status_code == 400              # once-only ledger event

    g2 = add_allow(member, p["id"])
    r = member.post(f"/api/careteam/allows/{g2['id']}/extend",
                    json={"expires_on": "2026-11-01"})
    assert r.status_code == 400                  # cannot shorten
    r = member.post(f"/api/careteam/allows/{g2['id']}/extend",
                    json={"expires_on": "2028-01-01"})
    assert r.status_code == 200
    assert r.json()["data"]["allow"]["expires_on"] == "2028-01-01"


# ----------------------------------------------------------------- packs
def test_pack_pending_without_proof_lane_and_hint(harness, member):
    # a stored scan, so there is something to pack (ERRATA E41: with none, no
    # job is tried at all)
    harness.app.state.blobs.put(member.user["id"], "dicom", b"SYNTHETIC DICOM",
                                mime="application/dicom", name_hint="scan.dcm")
    p = add_person(member)
    g = add_allow(member, p["id"])
    r = member.post(f"/api/careteam/allows/{g['id']}/packs",
                    json={"note": "for the second opinion"})
    assert r.status_code == 200
    d = r.json()["data"]
    assert d["proof_lane"] is False
    assert d["pack"]["status"] == "pending"
    assert d["pack"]["job_id"] is None
    assert "pending" in d["hint"].lower()
    assert d["pack"]["prepare_note"] == "for the second opinion"
    assert d["pack"]["scope"]["cls"] == "imaging"

    # the hint is honest on reads too
    lst = member.get(f"/api/careteam/allows/{g['id']}/packs").json()["data"]
    assert lst["packs"][0]["status"] == "pending"


def test_pack_prepare_refused_for_inactive_allow(harness, member):
    p = add_person(member)
    g = add_allow(member, p["id"], allowed_on="2026-01-01",
                 expires_on="2026-02-01")          # long expired
    r = member.post(f"/api/careteam/allows/{g['id']}/packs", json={})
    assert r.status_code == 400
    assert "active" in r.json()["error"]["message"]


def test_delivery_flow(harness, member):
    p = add_person(member)
    g = add_allow(member, p["id"])
    pack = member.post(f"/api/careteam/allows/{g['id']}/packs",
                       json={}).json()["data"]["pack"]
    # note is required (it is the ledger's delivery record)
    r = member.post(f"/api/careteam/packs/{pack['id']}/deliver",
                    json={"note": ""})
    assert r.status_code == 400
    r = member.post(f"/api/careteam/packs/{pack['id']}/deliver",
                    json={"note": "handed over at the visit",
                          "method": "in person"})
    assert r.status_code == 200
    d = r.json()["data"]["pack"]
    assert d["delivered_at"] and d["delivery_note"] == \
        "handed over at the visit"
    assert d["delivered_by_method"] == "in person"
    # one delivery record per pack
    assert member.post(f"/api/careteam/packs/{pack['id']}/deliver",
                       json={"note": "again"}).status_code == 400
    # the delivery note never appears in the audit chain (free text)
    rows = audit_mod.for_subject(member.user["id"], limit=100)
    blob = json.dumps([dict(r) for r in rows]).encode()
    assert b"handed over at the visit" not in blob


def test_proof_lane_duck_typed_pickup(harness, member, monkeypatch):
    from balm.core import jobs as jobs_mod

    kind = "proof.pack.careteam-test"
    monkeypatch.setattr(ct_routes, "PROOF_JOB_KIND", kind)
    jobs_mod.register(kind, lambda ctx: {"pack": "synthetic"})
    harness.app.state.blobs.put(member.user["id"], "dicom", b"SYNTHETIC DICOM",
                                mime="application/dicom", name_hint="scan.dcm")

    p = add_person(member)
    g = add_allow(member, p["id"])
    r = member.post(f"/api/careteam/allows/{g['id']}/packs", json={})
    d = r.json()["data"]
    assert d["proof_lane"] is True
    assert d["pack"]["job_id"]

    pack = None
    for _ in range(80):                     # worker is async: poll ~8 s
        pack = member.get(f"/api/careteam/packs/{d['pack']['id']}"
                          ).json()["data"]["pack"]
        if pack["status"] in ("ready", "failed"):
            break
        time.sleep(0.1)
    assert pack["status"] == "ready"
    assert pack["job_id"] == d["pack"]["job_id"]


# ------------------------------------------------------ audit + timeline
def test_audit_rows_written_with_valid_meta(harness, member):
    p = add_person(member)
    g = add_allow(member, p["id"])
    member.post(f"/api/careteam/allows/{g['id']}/packs", json={})
    pack = member.get(f"/api/careteam/allows/{g['id']}/packs"
                      ).json()["data"]["packs"][0]
    member.post(f"/api/careteam/packs/{pack['id']}/deliver",
                json={"note": "n"})
    member.post(f"/api/careteam/allows/{g['id']}/revoke")

    rows = audit_mod.for_subject(member.user["id"], limit=100)
    actions = {r["action"] for r in rows}
    assert {"careteam.person_add", "careteam.allow_add",
            "careteam.pack_prepare", "careteam.pack_delivered",
            "careteam.allow_revoke"} <= actions
    for r in rows:
        if r["action"].startswith("careteam."):
            assert r["meta"] is None or all(
                isinstance(v, (int, float, bool))
                or (isinstance(v, str) and len(v) <= 64)
                for v in (r["meta"] or {}).values()), r


def test_timeline_events_emitted(harness, member):
    p = add_person(member)
    g = add_allow(member, p["id"])
    pack = member.post(f"/api/careteam/allows/{g['id']}/packs",
                       json={}).json()["data"]["pack"]
    member.post(f"/api/careteam/packs/{pack['id']}/deliver",
                json={"note": "n"})
    member.post(f"/api/careteam/allows/{g['id']}/revoke")

    evs = timeline_mod.list(member.user["id"], cards=["careteam"])
    kinds = [e["kind"] for e in evs]
    assert {"person", "allow", "pack", "share", "revoke"} <= set(kinds)
    titles = " | ".join(e["title"] for e in evs)
    assert "Dr. Ada Fake" in titles            # decrypted for the owner
    assert "all imaging" in titles
    assert any(e["ref_type"] == "pack" for e in evs)


# ----------------------------------------------------- VISIT contacts
def test_visit_contacts_contract(harness, member, other):
    p = add_person(member, name="Dr. Ada Fake", org="Alpha Clinic")
    r = member.get(f"/api/careteam/contacts/{p['id']}")
    assert r.status_code == 200
    contact = r.json()["data"]["contact"]
    assert set(contact) == {"id", "name", "role", "facility"}
    assert contact["name"] == "Dr. Ada Fake"
    assert contact["role"] == "physician"
    assert contact["facility"] == "Alpha Clinic"
    assert member.get("/api/careteam/contacts/nope").status_code == 404
    assert other.get(f"/api/careteam/contacts/{p['id']}").status_code == 404


# ------------------------------------------------ summary / card / export
def test_summary_and_home_card(harness, member):
    p = add_person(member)
    add_allow(member, p["id"], expires_on=today())     # expiring today
    s = member.get("/api/careteam/summary").json()["data"]
    assert s["people"] == 1 and s["allows_active"] == 1
    assert s["allows_expiring"] == 1

    cards = member.get("/api/home/cards").json()["data"]["cards"]
    mine = [c for c in cards if c["kind"] == "careteam"]
    assert len(mine) == 1
    card = mine[0]
    assert card["error"] is None and card["stale"] is False
    labels = {row["label"]: row["value"] for row in card["rows"]}
    assert labels["People"] == "1"
    assert labels["Ending within 30 days"] == "1"
    assert labels["Sharing allowed"] == "1"
    badge = card["badge"]
    assert badge is not None and badge["tone"] == "hold"  # sth expiring
    assert badge["text"] == "1 sharing permission ending soon"
    # a member reads this tile: no "allow", "ledger" or "≤"
    text = " ".join(f"{r['label']} {r.get('hint') or ''}" for r in card["rows"])
    for word in ("allow", "ledger", "≤", "authorization"):
        assert word not in text.lower(), (word, text)


def test_card_summary_degrades_cleanly_when_empty(harness, member):
    cards = member.get("/api/home/cards").json()["data"]["cards"]
    card = [c for c in cards if c["kind"] == "careteam"][0]
    assert card["error"] is None
    assert {row["label"] for row in card["rows"]} >= {"People",
                                                      "Sharing allowed"}


def test_export_hook_files(harness, member):
    from types import SimpleNamespace
    from balm.core import crypto as crypto_mod, db as db_mod

    p = add_person(member)
    g = add_allow(member, p["id"])
    pack = member.post(f"/api/careteam/allows/{g['id']}/packs",
                       json={}).json()["data"]["pack"]
    member.post(f"/api/careteam/packs/{pack['id']}/deliver",
                json={"note": "bye"})

    uid = member.user["id"]
    rc = SimpleNamespace(user=SimpleNamespace(id=uid),
                         db=db_mod.get_db(),
                         ukey=crypto_mod.keyring.for_user(uid))
    files = ct_routes.account_export(rc)
    assert set(files) == {"people.json", "allows.json", "packs.json"}
    people = json.loads(files["people.json"])
    allows = json.loads(files["allows.json"])
    packs = json.loads(files["packs.json"])
    assert people[0]["name"] == "Dr. Ada Fake"
    assert allows[0]["scope_label"] == "all imaging"
    assert packs[0]["delivery_note"] == "bye"


# ------------------------------------------------------ page + surfaces
def test_page_and_assets_served(harness, member):
    page = member.get("/app/careteam")
    assert page.status_code == 200
    assert "text/html" in page.headers["content-type"]
    js = member.get("/static/lanes/careteam/page.js")
    assert js.status_code == 200
    css = member.get("/static/kit/v4.css")
    assert css.status_code == 200
    # CSP + no-store on APIs (core middleware, verified for this lane)
    api = member.get("/api/careteam/summary")
    assert "default-src 'self'" in api.headers.get(
        "content-security-policy", "")
    assert api.headers.get("cache-control") == "no-store"


# ---------------------------------------- SECFIX-B2: security review H6 and M4
def _withdraw_every_consent(ac):
    for scope in consent_mod.SCOPES:
        consent_mod.set_consent(ac.user["id"], scope, False, actor_id=ac.user["id"])


def test_revoking_a_allow_and_deleting_a_person_need_no_consent(harness, member):
    """Review M4: a member who withdrew share_clinician (or everything) can
    still end the sharing it allowed and remove a person."""
    shared = add_person(member, name="Dr. The-runtime-host Synthetic")
    lone = add_person(member, name="Quokka Pharmacy", role="pharmacy")
    allow = add_allow(member, shared["id"])
    _withdraw_every_consent(member)
    r = member.post(f"/api/careteam/people/{shared['id']}/allows",
                    json={"scope": {"kind": "all"}, "expires_on": "2031-09-09"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "consent_required"   # allowing still needs it
    r = member.post(f"/api/careteam/allows/{allow['id']}/revoke")
    assert r.status_code == 200, r.text
    assert r.json()["data"]["allow"]["status"] == "revoked"
    assert member.delete(f"/api/careteam/people/{lone['id']}").status_code == 200
    rows = {e["action"] for e in audit_mod.for_subject(member.user["id"], limit=50)}
    assert {"careteam.allow_revoke", "careteam.person_delete"} <= rows


def test_the_audit_trail_holds_codes_and_counts_not_names_dates_or_case_references(harness, member):
    """Review H6: audit rows outlive the account; they say what happened only."""
    person = add_person(member, name="Dr. The-runtime-host Synthetic", org="Quokka Clinic")
    add_allow(member, person["id"], scope={"kind": "cases", "case_ids": ["case-zz9", "case-yy8"]},
              expires_on="2031-09-09")
    allow = add_allow(member, person["id"], scope={"kind": "class", "cls": "labs"},
                      expires_on="2031-09-10")
    r = member.post(f"/api/careteam/allows/{allow['id']}/extend", json={"expires_on": "2032-01-02"})
    assert r.status_code == 200, r.text
    rows = [e for e in audit_mod.for_subject(member.user["id"], limit=50)
            if e["action"].startswith("careteam.")]
    adds = [e["meta"] for e in rows if e["action"] == "careteam.allow_add"]
    assert {"person": person["id"], "scope": "cases", "cls": "none", "cases": 2} in adds
    assert {"person": person["id"], "scope": "class", "cls": "labs", "cases": 0} in adds
    assert next(e for e in rows if e["action"] == "careteam.allow_extend")["meta"] is None
    text = json.dumps(rows)
    for secret in ("The-runtime-host", "Quokka", "case-zz9", "case-yy8", "2031-09-09", "2031-09-10", "2032-01-02"):
        assert secret not in text, secret
