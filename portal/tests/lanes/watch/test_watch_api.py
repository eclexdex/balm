"""Watch lane API tests through the harness (CONTRACT §11): auth, CSRF,
ownership isolation (404 never 403), consent, audit rows, timeline emit,
export hook, demo seed."""
from __future__ import annotations

import json

from balm.core import db as db_mod
from balm.core.audit import for_subject

TODAYish = None  # every date assertion is relative to data we send


def _item(**kw):
    body = {
        "title": "Synthetic quarterly lab panel",
        "category": "lab",
        "cadence_n": 3,
        "cadence_unit": "m",
        "anchor_date": "2026-08-10",
        "artifact_ref": None,
        "note": "",
    }
    body.update(kw)
    return body


def _mk(member, **kw):
    r = member.post("/api/watch/items", json=_item(**kw))
    assert r.status_code == 200, r.text
    return r.json()["data"]["item"]


# ---------------------------------------------------------------- basics
def test_unauthenticated_401(harness):
    r = harness.client.get("/api/watch/board")
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "auth_required"


def test_csrf_required(member):
    r = member.raw_post("/api/watch/items", headers={
        "Cookie": f"__Host-balm_s={member.sid}",
        "Origin": harness_origin(member),
    }, json=_item())
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "csrf"


def harness_origin(member):
    return member.settings.public_origin


def test_create_get_list_board(member):
    # anchored a month ago, so the first three-monthly check is still ahead whatever today is
    # (the fixed default anchor fell overdue on 2026-11-11 and this test began to fail)
    from datetime import date, timedelta
    it = _mk(member, artifact_ref="labs-run-0042", anchor_date=(date.today() - timedelta(days=30)).isoformat())
    r = member.get(f"/api/watch/items/{it['id']}")
    assert r.status_code == 200
    d = r.json()["data"]
    assert d["item"]["title"] == "Synthetic quarterly lab panel"
    assert d["item"]["artifact_ref"] == "labs-run-0042"
    assert d["events"] == []
    r = member.get("/api/watch/items")
    assert r.json()["data"]["count"] == 1
    r = member.get("/api/watch/board")
    b = r.json()["data"]
    assert b["counts"]["overdue"] == 0
    assert b["notifications"] == "none"
    r = member.get("/api/watch/summary")
    s = r.json()["data"]
    assert s["items"] == 1


def test_validation_400(member):
    r = member.post("/api/watch/items", json=_item(cadence_unit="fortnights"))
    assert r.status_code == 400
    r = member.post("/api/watch/items", json=_item(anchor_date="2026-02-30"))
    assert r.status_code == 400
    r = member.post("/api/watch/items", json=_item(title="   "))
    assert r.status_code == 400
    r = member.post("/api/watch/items", json=_item(cadence_n=121,
                                                   cadence_unit="m"))
    assert r.status_code == 400


def test_update_patch_and_archive(member):
    it = _mk(member)
    r = member.put(f"/api/watch/items/{it['id']}", json={"cadence_n": 6})
    assert r.status_code == 405 or r.status_code == 404  # no PUT route
    # PATCH via the post-shaped helper on the same path
    import httpx
    r = member._c.patch(
        f"/api/watch/items/{it['id']}", json={"cadence_n": 6},
        headers=member._headers())
    assert r.status_code == 200, r.text
    assert r.json()["data"]["item"]["cadence_label"] == "every 6 months"
    r = member._c.patch(f"/api/watch/items/{it['id']}",
                        json={"archived": True},
                        headers=member._headers())
    assert r.json()["data"]["item"]["archived"] is True
    r = member.get("/api/watch/board")
    assert sum(r.json()["data"]["counts"].values()) == 0


def test_delete(member):
    it = _mk(member)
    r = member.post(f"/api/watch/items/{it['id']}/done",
                    json={"done_date": "2026-11-09", "note": "x"})
    assert r.status_code == 200
    r = member.delete(f"/api/watch/items/{it['id']}")
    assert r.status_code == 200
    assert r.json()["data"]["events_deleted"] == 1
    r = member.get(f"/api/watch/items/{it['id']}")
    assert r.status_code == 404
    rows = for_subject(member.user["id"], limit=20)
    assert any(r_["action"] == "watch.delete" and
               r_["target_id"] == it["id"] for r_ in rows)


# ------------------------------------------------------------- done log
def test_done_emits_timeline_and_audit(member):
    it = _mk(member)
    r = member.post(f"/api/watch/items/{it['id']}/done",
                    json={"done_date": "2026-11-09", "note": "drew early"})
    assert r.status_code == 200, r.text
    d = r.json()["data"]
    assert d["item"]["next_due"] == "2027-02-09"
    assert d["event"]["note"] == "drew early"
    # timeline event exists (core timeline.list)
    from balm.core import timeline as tl
    evs = tl.list(member.user["id"], cards=["watch"])
    assert any(e["kind"] == "done" and e["ref_id"] == it["id"]
               and e["occurred_at"].startswith("2026-11-09") for e in evs)
    # audit row with valid meta
    rows = for_subject(member.user["id"], limit=50)
    assert any(r_["action"] == "watch.done" and r_["target_id"] == it["id"]
               for r_ in rows)


def test_done_default_date_is_today(member):
    it = _mk(member, anchor_date="2026-01-01")
    r = member.post(f"/api/watch/items/{it['id']}/done", json={})
    ev = r.json()["data"]["event"]
    assert ev["done_date"] == r.json()["data"]["item"]["last_done"]
    assert len(ev["done_date"]) == 10


def test_done_undo_restores(member):
    it = _mk(member)
    r = member.post(f"/api/watch/items/{it['id']}/done",
                    json={"done_date": "2026-10-20"})
    eid = r.json()["data"]["event"]["id"]
    assert r.json()["data"]["item"]["next_due"] == "2027-01-20"
    r = member.delete(f"/api/watch/items/{it['id']}/events/{eid}")
    assert r.status_code == 200
    assert r.json()["data"]["item"]["next_due"] == "2026-11-10"


def test_snooze_route(member):
    it = _mk(member)
    r = member.post(f"/api/watch/items/{it['id']}/snooze", json={"days": 7})
    assert r.status_code == 200
    item = r.json()["data"]["item"]
    assert item["snoozed_until"]
    assert item["next_due"] == item["snoozed_until"]
    r = member.post(f"/api/watch/items/{it['id']}/snooze", json={"days": 0})
    assert r.status_code == 400


# --------------------------------------------------------------- snooze
# (covered above)


# ----------------------------------------------------------- isolation
def test_cross_member_is_404(member, other, admin):
    it = _mk(member)
    for ac in (other, admin):
        r = ac.get(f"/api/watch/items/{it['id']}")
        assert r.status_code == 404
        r = ac._c.patch(f"/api/watch/items/{it['id']}",
                        json={"title": "hijack"}, headers=ac._headers())
        assert r.status_code == 404
        r = ac.delete(f"/api/watch/items/{it['id']}")
        assert r.status_code == 404
        r = ac.post(f"/api/watch/items/{it['id']}/done", json={})
        assert r.status_code == 404
        r = ac.post(f"/api/watch/items/{it['id']}/snooze", json={"days": 7})
        assert r.status_code == 404
        r = ac.get("/api/watch/items")
        assert r.json()["data"]["count"] == 0


def test_admin_cannot_seed_over_member_data(member, admin):
    it = _mk(member)
    r = admin.get("/api/watch/board")
    assert sum(r.json()["data"]["counts"].values()) == 0


def test_user_id_query_spoof_is_ignored(member, other):
    """?user_id= must never override the session identity."""
    _mk(member)
    r = other.get(f"/api/watch/items?user_id={member.user['id']}")
    assert r.status_code == 200
    assert r.json()["data"]["count"] == 0
    r = other.get(f"/api/watch/board?user_id={member.user['id']}")
    assert sum(r.json()["data"]["counts"].values()) == 0
    r = other.post(f"/api/watch/items?user_id={member.user['id']}",
                   json=_item(title="spoofed create"))
    assert r.status_code == 200
    assert member.get("/api/watch/items").json()["data"]["count"] == 1
    assert other.get("/api/watch/items").json()["data"]["count"] == 1


# ---------------------------------------------------------------- consent
def _no_store(harness, ac):
    from balm.core import consent as consent_mod
    consent_mod.set_consent(ac.user["id"], "store", False,
                            actor_id=ac.user["id"])  # store is default-allowed
    return ac


def test_store_consent_required(harness):
    ac = _no_store(harness, harness.login("member"))
    r = ac.post("/api/watch/items", json=_item())
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "consent_required"
    assert r.json()["error"]["message"] == "store"
    # reads still fine
    r = ac.get("/api/watch/board")
    assert r.status_code == 200


def test_consent_blocks_done_snooze_seed(harness):
    ac = _no_store(harness, harness.login("member"))
    # (no items exist for this user; every write path must still 409)
    r = ac.post("/api/watch/items/missing/done", json={})
    assert r.status_code == 409
    r = ac.post("/api/watch/items/missing/snooze", json={"days": 7})
    assert r.status_code == 409
    r = ac.post("/api/watch/demo-seed", json={})
    assert r.status_code == 409


# ------------------------------------------------------------- demo seed
def test_demo_seed_idempotent_and_marked(member):
    r = member.post("/api/watch/demo-seed", json={})
    assert r.status_code == 200
    d = r.json()["data"]
    assert d["seeded"] == 5
    r = member.get("/api/watch/items")
    items = r.json()["data"]["items"]
    assert len(items) == 5
    assert all(i["title"].startswith("Demo (synthetic):") for i in items)
    cats = {i["category"] for i in items}
    assert "lab" in cats and "imaging" in cats
    b = member.get("/api/watch/board").json()["data"]
    assert b["counts"]["overdue"] >= 1
    # second call without force is a no-op
    r = member.post("/api/watch/demo-seed", json={})
    assert r.json()["data"]["seeded"] == 0
    # force reseeds
    r = member.post("/api/watch/demo-seed", json={"force": True})
    assert r.json()["data"]["seeded"] == 5
    r = member.get("/api/watch/items")
    assert r.json()["data"]["count"] == 10


# ------------------------------------------------------- export hook E1
def test_export_hook_files(harness, member):
    _mk(member, title="ExportMarkerPanel")
    from types import SimpleNamespace
    from balm.core import crypto
    from balm.lanes.watch.routes import account_export
    rc = SimpleNamespace(
        user=SimpleNamespace(id=member.user["id"]),
        db=db_mod.get_db(),
        ukey=crypto.keyring.for_user(member.user["id"]),
    )
    out = account_export(rc)
    assert set(out) == {"watch-items.json", "done-log.txt"}
    data = json.loads(out["watch-items.json"])
    assert any(i["title"] == "ExportMarkerPanel" for i in data)
    assert b"ExportMarkerPanel" in out["done-log.txt"]


# ------------------------------------------------------------- audit meta
def test_audit_actions_and_meta_charset(member):
    it = _mk(member)
    member.post(f"/api/watch/items/{it['id']}/snooze", json={"days": 7})
    member.post(f"/api/watch/items/{it['id']}/done", json={})
    rows = for_subject(member.user["id"], limit=100)
    actions = {r_["action"] for r_ in rows}
    assert {"watch.create", "watch.snooze", "watch.done"} <= actions
    import re
    for r_ in rows:
        for v in (r_.get("meta") or {}).values():
            assert isinstance(v, (int, float, bool, str))
            if isinstance(v, str):
                assert re.fullmatch(r"[A-Za-z0-9_.:\-]{1,64}", v), v


def test_bad_query_params_400(member):
    r = member.get("/api/watch/items?q=" + "x" * 201)
    assert r.status_code == 400
    r = member.get("/api/watch/board?category=labs")
    assert r.status_code == 400


# ---------------------------------------- SECFIX-B2: security review H6 and M4

def _withdraw_every_consent(ac):
    from balm.core import consent as consent_mod
    for scope in consent_mod.SCOPES:
        consent_mod.set_consent(ac.user["id"], scope, False, actor_id=ac.user["id"])


def test_deleting_an_item_or_a_done_entry_needs_no_consent(member):
    """Review M4: withdrawing consent must never block cleanup."""
    it = _mk(member)
    eid = member.post(f"/api/watch/items/{it['id']}/done",
                      json={"done_date": "2026-10-20"}).json()["data"]["event"]["id"]
    _withdraw_every_consent(member)
    r = member.post("/api/watch/items", json=_item())                      # adding still needs it
    assert r.status_code == 409 and r.json()["error"]["code"] == "consent_required"
    assert member.delete(f"/api/watch/items/{it['id']}/events/{eid}").status_code == 200
    assert member.delete(f"/api/watch/items/{it['id']}").status_code == 200
    assert member.get("/api/watch/items").json()["data"]["count"] == 0


def test_the_audit_trail_holds_codes_and_numbers_never_a_date(member):
    """Review H6: audit rows outlive the account; they say what happened only."""
    it = _mk(member, cadence_n=3, cadence_unit="m", anchor_date="2019-03-04")
    eid = member.post(f"/api/watch/items/{it['id']}/done",
                      json={"done_date": "2019-06-05"}).json()["data"]["event"]["id"]
    assert member.post(f"/api/watch/items/{it['id']}/snooze", json={"days": 7}).status_code == 200
    assert member.delete(f"/api/watch/items/{it['id']}/events/{eid}").status_code == 200
    rows = {e["action"]: e for e in for_subject(member.user["id"], limit=50)
            if e["action"].startswith("watch.")}
    assert rows["watch.create"]["meta"] == {"category": "lab", "every": 3, "unit": "m"}
    assert rows["watch.done"]["meta"] == {"backdated": True, "category": "lab"}
    assert rows["watch.snooze"]["meta"] == {"days": 7}
    assert rows["watch.event_delete"]["meta"] is None
    text = json.dumps(list(rows.values()))
    for secret in ("2019-03-04", "2019-06-05", "3m", "Synthetic quarterly"):
        assert secret not in text, secret
