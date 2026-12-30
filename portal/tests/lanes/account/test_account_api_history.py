"""API tests: /api/account/history (the "who touched my data" view model) and
the anchor-proof passthrough. All actors, emails and events are synthetic."""
from __future__ import annotations

import json
import time

from balm.core import audit


def _member(h, **kw):
    return h.login("member", **kw)


def _flatten(view):
    out = []
    for e in view["events"]:
        if e["type"] == "group":
            out.extend(e["items"])
        else:
            out.append(e)
    return out


# ------------------------------------------------------------------- gates
def test_history_requires_auth(harness):
    r = harness.client.get("/api/account/history")
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "auth_required"


def test_proof_requires_auth(harness):
    r = harness.client.get("/api/account/history/1/proof")
    assert r.status_code == 401


def test_history_bad_params_rejected(harness):
    ac = _member(harness)
    assert ac.get("/api/account/history?actor=nope").status_code == 400
    # longer than the search box; "bad value!" is answered as no match now (ERRATA E41)
    assert ac.get("/api/account/history?q=" + "x" * 65).status_code == 400
    assert ac.get("/api/account/history?limit=abc").status_code == 400
    assert ac.get("/api/account/history?category=NOTACAT").status_code == 400
    assert ac.get("/api/account/history?before_seq=0").status_code == 400


# ------------------------------------------------------------- view model
def test_history_shows_own_events_with_labels(harness):
    ac = _member(harness)
    r = ac.get("/api/account/history")
    assert r.status_code == 200
    view = r.json()["data"]
    events = _flatten(view)
    assert events, "login consent allows must seed events"
    own = [e for e in events if e["actor"]["kind"] == "self"]
    assert own
    assert all(e["label"] and e["label"] != e["action"] for e in own)
    assert all(e["proof_href"] == f"/api/account/history/{e['seq']}/proof"
               for e in events)
    assert all("ip" not in e for e in events)


def test_history_collapses_own_action_runs(harness):
    ac = _member(harness)
    for _ in range(4):
        assert ac.put("/api/account/profile", json={"display_name": "Syn Person"})
    view = ac.get("/api/account/history").json()["data"]
    groups = [e for e in view["events"] if e["type"] == "group"]
    assert groups and groups[0]["count"] >= 3
    assert view["own_actions_collapsed"] >= 3
    # the group keeps items so the page can expand without a new request
    assert groups[0]["items"][0]["action"] == "account.profile_update"


def test_history_actor_display_names_for_staff(harness):
    ac = _member(harness)
    admin = harness.login("admin", email="syn-admin@example.test")
    clin = harness.login("clinician", email="syn-clin@example.test")
    audit.record(admin.user["id"], "admin.revoke_sessions",
                 subject_user_id=ac.user["id"], target_type="user",
                 target_id=ac.user["id"], meta={"count": 1})
    audit.record(clin.user["id"], "imaging.view", subject_user_id=ac.user["id"],
                 target_type="study", target_id="st_syn1")
    audit.record("u_deleted_long_gone", "labs.view",
                 subject_user_id=ac.user["id"])
    view = ac.get("/api/account/history?actor=others").json()["data"]
    by_action = {e["action"]: e for e in _flatten(view)}
    a = by_action["admin.revoke_sessions"]["actor"]
    assert a["kind"] == "admin" and a["display"] == "Test admin"
    assert a["role"] == "admin" and "@" not in a["display"]
    c = by_action["imaging.view"]["actor"]
    assert c["kind"] == "clinician" and c["display"] == "Test clinician"
    d = by_action["labs.view"]["actor"]
    assert d["kind"] == "deleted" and d["display"] == "Deleted account"
    # staff emails are never part of the view model
    assert "syn-admin@example.test" not in json.dumps(view)


def test_history_actor_filters(harness):
    ac = _member(harness)
    other = harness.login("clinician", email="syn-clin2@example.test")
    audit.record(other.user["id"], "imaging.view", subject_user_id=ac.user["id"])
    only_self = ac.get("/api/account/history?actor=self").json()["data"]
    only_others = ac.get("/api/account/history?actor=others").json()["data"]
    assert all(e["actor"]["kind"] == "self" for e in _flatten(only_self))
    others_flat = _flatten(only_others)
    assert others_flat and all(e["actor"]["kind"] != "self" for e in others_flat)


def test_history_category_and_q_filters(harness):
    ac = _member(harness)
    audit.record("u_outside", "imaging.view", subject_user_id=ac.user["id"])
    by_cat = ac.get("/api/account/history?category=consent").json()["data"]
    assert _flatten(by_cat) and all(e["category"] == "consent"
                                    for e in _flatten(by_cat))
    by_q = ac.get("/api/account/history?q=imaging").json()["data"]
    found = _flatten(by_q)
    assert found and all(e["category"] == "imaging" for e in found)


def test_history_paging_no_overlap(harness):
    ac = _member(harness)
    for i in range(6):
        audit.record(ac.user["id"], "account.profile_update",
                     subject_user_id=ac.user["id"], meta={"i": i})
    p1 = ac.get("/api/account/history?limit=4").json()["data"]
    assert p1["page"]["has_more"] is True
    assert p1["page"]["next_before_seq"] is not None
    p2 = ac.get(
        f"/api/account/history?limit=4&before_seq={p1['page']['next_before_seq']}"
    ).json()["data"]
    s1 = {e["seq"] for e in _flatten(p1)}
    s2 = {e["seq"] for e in _flatten(p2)}
    assert s1 and s2 and not (s1 & s2)


def test_history_isolation_between_users(harness):
    ac1 = _member(harness, email="iso1@example.test")
    ac2 = _member(harness, email="iso2@example.test")
    audit.record(ac2.user["id"], "account.password_change",
                 subject_user_id=ac2.user["id"])
    v1 = ac1.get("/api/account/history").json()["data"]
    assert ac2.user["id"] not in json.dumps(v1)


# ------------------------------------------------------- anchor proofs
def test_proof_passthrough_to_anchor_lane(harness_anchor):
    ac = _member(harness_anchor)
    ac.put("/api/account/profile", json={"display_name": "Proof Tester"})
    newest = ac.get("/api/account/history?limit=1").json()["data"]
    seq = _flatten(newest)[0]["seq"]
    r = ac.get(f"/api/account/history/{seq}/proof")
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["seq"] == seq and data["root"] and data["path"]
    assert harness_anchor.stub.calls[-1] == {"seq": seq, "caller": ac.user["id"]}


def test_proof_not_anchored_yet_is_a_visible_state(harness_anchor):
    ac = _member(harness_anchor)
    harness_anchor.stub.anchored_up_to = 0  # nothing anchored
    seq = _flatten(ac.get("/api/account/history?limit=1").json()["data"])[0]["seq"]
    r = ac.get(f"/api/account/history/{seq}/proof")
    assert r.status_code == 200
    data = r.json()["data"]
    assert data == {"available": False, "seq": seq,
                    "reason": "not_anchored_yet"}


def test_proof_other_users_seq_404(harness_anchor):
    ac1 = _member(harness_anchor, email="proof-a@example.test")
    ac2 = _member(harness_anchor, email="proof-b@example.test")
    seq2 = _flatten(ac2.get("/api/account/history?limit=1").json()["data"])[0]["seq"]
    r = ac1.get(f"/api/account/history/{seq2}/proof")
    assert r.status_code == 404
    # the ownership pre-check must stop the call before the anchor lane
    assert all(c["seq"] != seq2 for c in harness_anchor.stub.calls)


def test_proof_unknown_seq_404(harness_anchor):
    ac = _member(harness_anchor)
    assert ac.get("/api/account/history/999999/proof").status_code == 404


def test_proof_bad_seq_400(harness_anchor):
    ac = _member(harness_anchor)
    r = ac.get("/api/account/history/notanumber/proof")
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "bad_request"
    assert ac.get("/api/account/history/0/proof").status_code == 400


def test_proof_download_attachment(harness_anchor):
    ac = _member(harness_anchor)
    ac.put("/api/account/profile", json={"display_name": "Dl Tester"})
    seq = _flatten(ac.get("/api/account/history?limit=1").json()["data"])[0]["seq"]
    r = ac.get(f"/api/account/history/{seq}/proof?download=1")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/json")
    assert r.headers["content-disposition"] == (
        f'attachment; filename="balm-proof-{seq}.json"')
    # the proof itself, as verify_proof.py reads it, not the API envelope (ERRATA E41)
    saved = json.loads(r.content)
    assert saved["seq"] == seq and "ok" not in saved and "data" not in saved


def test_proof_degrades_when_anchor_lane_missing(harness):
    ac = _member(harness)
    seq = _flatten(ac.get("/api/account/history?limit=1").json()["data"])[0]["seq"]
    r = ac.get(f"/api/account/history/{seq}/proof")
    assert r.status_code == 200
    assert r.json()["data"] == {"available": False, "seq": seq,
                                "reason": "anchor_lane_not_installed"}


def test_proof_state_is_stable_under_repeated_poll(harness_anchor):
    ac = _member(harness_anchor)
    seq = _flatten(ac.get("/api/account/history?limit=1").json()["data"])[0]["seq"]
    a = ac.get(f"/api/account/history/{seq}/proof").json()["data"]
    b = ac.get(f"/api/account/history/{seq}/proof").json()["data"]
    assert a == b and a["seq"] == seq
