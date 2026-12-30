"""ONB-TUNE — onboarding tuning hand (balm/core/onboard_tune.py).

Matrix: apply (focus first, rest hidden-not-deleted, comfort, worry
reminders into the WATCH lane), re-apply idempotence (zero writes, proven by
state hash + raw DB fingerprint + sqlite total_changes + audit count), undo
(single + stacked, reminder history preserved), cross-user refusal (IDOR),
admin-on-behalf, PHI-shaped profile stays chain-safe (meta + mirror + at-rest
marker scans), validation 400s, degrade paths (watch lane absent, store
consent revoked), AI style threading, schema self-heal.

Card lanes are in-process stubs (ids == card kinds); the watch lane is the
REAL balm.lanes.watch LANE (real engine, real sealed tables).
"""
from __future__ import annotations

import copy
import glob
import hashlib
import json
import os
import re

import pytest

from balm.core import audit as audit_mod
from balm.core import consent as consent_mod
from balm.core import db as db_mod
from balm.core import onboard_tune as tune
from balm.core.lanes import CardSpec, Lane
from balm.testing import make_harness

META_RE = re.compile(r"^[A-Za-z0-9_.:\-]{1,64}$")
CARD_KINDS = ("imaging", "labs", "genomics", "swarm", "timeline", "meds", "records")

# synthetic, PHI-SHAPED markers (never real data) — must never reach the
# audit chain, the mirror, or any plaintext DB column
PHI = {
    "name": "ZZJANE-QDOE-MARKER",
    "cond": "ZZCOND-STAGE3-MARKER",
    "med": "ZZMED-METHO-MARKER",
    "worry": "ZZWORRY-RECUR-MARKER",
    "note": "ZZNOTE-SSN-123-45-6789",
    "rem": "ZZREMIND-ONCOLOGY-MARKER",
}

PROFILE = {
    "version": 1,
    "conditions": ["synthetic condition A"],
    "medications": ["synthetic med 1"],
    "worries": ["recurrence"],
    "history_notes": ["synthetic history note"],
    "comfort": {"tone": "plain", "reading_level": 6},
    "focus_cards": ["imaging", "labs"],
    "reminders": [
        {"title": "Synthetic: bring scan questions", "due": "2027-01-15",
         "every": {"n": 6, "unit": "m"}, "category": "imaging"},
    ],
}


def _card_lane(kind: str) -> Lane:
    def summary(rc):
        return {"rows": [{"label": kind, "value": "1"}], "source": "stub",
                "as_of": "2026-11-07T00:00:00+00:00"}

    return Lane(id=kind, title=kind.title(),
                card=CardSpec(kind=kind, title=kind.title(), summary=summary),
                routes=[])


def _mount_if_absent(app) -> None:
    """ONB-FLOW mounts build_routes() via onboard_flow.SIBLING_MODULES; this
    keeps the suite meaningful if that registration is ever absent."""
    from starlette.routing import Route as SRoute

    from balm.core.web import make_endpoint

    have = {getattr(r, "path", None) for r in app.router.routes}
    for r in tune.build_routes():
        if r.path in have:
            continue
        app.router.routes.insert(0, SRoute(
            r.path, make_endpoint(r.handler, settings=app.state.settings,
                                  app_ref={"app": app}, role=r.role,
                                  upload=r.upload, require_auth=r.auth),
            methods=[r.method]))


def _harness(*, watch: bool = True, kinds=CARD_KINDS):
    from balm.lanes.watch import LANE as WATCH_LANE

    lanes = [_card_lane(k) for k in kinds]
    if watch:
        lanes.append(WATCH_LANE)
    h = make_harness(lanes=lanes)
    _mount_if_absent(h.app)
    return h


@pytest.fixture()
def h():
    hh = _harness()
    yield hh
    hh.close()


def _apply(u, profile, **kw):
    return u.post("/api/onboard/apply", json=profile, **kw)


def _layout(uid):
    row = db_mod.get_db().execute(
        "SELECT kinds_json FROM home_layout WHERE user_id=?", (uid,)).fetchone()
    return None if row is None else json.loads(row["kinds_json"])


def _events(action, subject=None):
    con = db_mod.get_db()
    if subject is None:
        rows = con.execute("SELECT * FROM audit_log WHERE action=? ORDER BY seq",
                           (action,)).fetchall()
    else:
        rows = con.execute("SELECT * FROM audit_log WHERE action=? AND"
                           " subject_user_id=? ORDER BY seq",
                           (action, subject)).fetchall()
    return [dict(r) for r in rows]


def _fingerprint(uid: str) -> str:
    """Raw-row fingerprint of everything the tuner can touch for uid —
    ciphertext bytes included, so a needless re-seal changes it."""
    con = db_mod.get_db()
    hsh = hashlib.sha256()
    for sql, args in (
        ("SELECT * FROM home_layout WHERE user_id=?", (uid,)),
        ("SELECT * FROM onboard_tune_state WHERE user_id=?", (uid,)),
        ("SELECT * FROM onboard_tune_snapshots WHERE user_id=? ORDER BY seq", (uid,)),
        ("SELECT * FROM onboard_tune_reminders WHERE user_id=? ORDER BY rkey", (uid,)),
        ("SELECT * FROM watch_items WHERE user_id=? ORDER BY id", (uid,)),
        ("SELECT * FROM watch_events WHERE user_id=? ORDER BY id", (uid,)),
        ("SELECT COUNT(*), MAX(seq) FROM audit_log", ()),
    ):
        try:
            rows = con.execute(sql, args).fetchall()
        except Exception as e:  # table absent (watch lane not loaded)
            hsh.update(f"absent:{type(e).__name__}".encode())
            continue
        for row in rows:
            hsh.update(repr(tuple(row)).encode())
        hsh.update(b"|")
    return hsh.hexdigest()


def _watch_items(u):
    r = u.get("/api/watch/items")
    assert r.status_code == 200, r.text
    return r.json()["data"]["items"]


# ------------------------------------------------------------------ apply
def test_apply_focus_first_rest_hidden_not_deleted(h):
    u = h.login("member")
    r = _apply(u, PROFILE)
    assert r.status_code == 200, r.text
    rep = r.json()["data"]
    assert rep["changed"] is True and rep["profile_version"] == 1
    want = ["imaging", "labs", "meds", "watch", "timeline"]
    assert rep["cards"]["after"] == want
    assert rep["cards"]["before"] is None
    assert rep["cards"]["focus"] == ["imaging", "labs"]
    assert sorted(rep["cards"]["hidden"]) == ["genomics", "records", "swarm"]
    assert _layout(u.user["id"]) == want
    # home payload shows the tuned order
    cards = u.get("/api/home/cards").json()["data"]["cards"]
    assert [c["kind"] for c in cards] == want
    # hidden != deleted: every hidden kind is still offered (re-addable)
    offered = u.get("/api/home/catalog").json()["data"]["offered"]
    for k in rep["cards"]["hidden"]:
        assert k in offered
    # comfort
    assert rep["comfort"]["after"] == {"tone": "plain", "reading_level": 6}
    # reminder row in the real watch lane: date-anchored (due on the date)
    assert rep["reminders"]["status"] == "ok" and rep["reminders"]["created"] == 1
    items = _watch_items(u)
    assert len(items) == 1
    it = items[0]
    assert it["title"] == "Synthetic: bring scan questions"
    assert it["category"] == "imaging"
    assert it["next_due"] == "2027-01-15"
    assert it["cadence_n"] == 6 and it["cadence_unit"] == "m"
    # ...and snoozable through the watch lane's own route
    s = u.post(f"/api/watch/items/{it['id']}/snooze", json={"days": 30})
    assert s.status_code == 200, s.text
    assert s.json()["data"]["item"]["snoozed_until"]
    # exactly one onboard.tuned event, meta = two numbers: the version and
    # how many focus cards (which cards is not written: review 2026-11-10)
    ev = _events("onboard.tuned", u.user["id"])
    assert len(ev) == 1
    assert json.loads(ev[0]["meta_json"]) == {"profile_version": 1, "focus_n": 2}
    assert rep["audit_seq"] == ev[0]["seq"]


def test_reapply_same_profile_is_zero_change_double_hash(h):
    u = h.login("member")
    r1 = _apply(u, PROFILE).json()["data"]
    fp1 = _fingerprint(u.user["id"])
    r2 = _apply(u, PROFILE)
    assert r2.status_code == 200, r2.text
    r2 = r2.json()["data"]
    fp2 = _fingerprint(u.user["id"])
    assert r2["changed"] is False
    assert r2["cards"]["changed"] is False and r2["comfort"]["changed"] is False
    assert r2["reminders"]["created"] == 0 and r2["reminders"]["kept"] == 1
    assert r2["snapshot_id"] is None and r2["audit_seq"] is None
    # double hash: logical state hash AND raw DB fingerprint unchanged
    assert r1["state_hash"] == r2["state_hash"]
    assert fp1 == fp2
    assert len(_events("onboard.tuned", u.user["id"])) == 1
    assert len(_watch_items(u)) == 1
    # in-process: the second apply performs ZERO sqlite row changes
    con = db_mod.get_db()
    t0 = con.total_changes
    rep3 = tune.apply_profile(u.user["id"], copy.deepcopy(PROFILE), app=h.app)
    assert rep3["changed"] is False
    assert con.total_changes - t0 == 0
    assert _fingerprint(u.user["id"]) == fp1
    # a key-order / duplicate-entry variant of the same profile is the same
    variant = json.loads(json.dumps(PROFILE))
    variant["focus_cards"] = ["imaging", "labs", "imaging"]
    variant["reminders"] = variant["reminders"] * 2
    assert _apply(u, variant).json()["data"]["changed"] is False
    assert _fingerprint(u.user["id"]) == fp1


# ------------------------------------------------------------------- undo
def test_undo_restores_previous_order_and_tone(h):
    u = h.login("member")
    uid = u.user["id"]
    assert u.put("/api/home/layout", json={"kinds": ["genomics", "swarm"]}).status_code == 200
    rep = _apply(u, PROFILE).json()["data"]
    assert rep["cards"]["before"] == ["genomics", "swarm"]
    assert rep["undo_available"] is True
    assert len(_watch_items(u)) == 1
    r = u.post("/api/onboard/undo")
    assert r.status_code == 200, r.text
    d = r.json()["data"]
    assert d["undone"] is True and d["snapshot_id"] == rep["snapshot_id"]
    assert d["cards"]["after"] == ["genomics", "swarm"]
    assert _layout(uid) == ["genomics", "swarm"]
    assert d["comfort"]["after"] is None
    assert tune.style_for(uid) is None
    # the untouched reminder this apply created is removed
    assert d["reminders"]["deleted"] == 1
    assert _watch_items(u) == []
    cards = u.get("/api/home/cards").json()["data"]["cards"]
    assert [c["kind"] for c in cards] == ["genomics", "swarm"]
    ev = _events("onboard.undo", uid)
    assert len(ev) == 1
    meta = json.loads(ev[0]["meta_json"])
    assert meta == {"snapshot": rep["snapshot_id"], "left": 0}
    # nothing left -> 409, and no further audit row
    r = u.post("/api/onboard/undo")
    assert r.status_code == 409 and r.json()["error"]["code"] == "conflict"
    assert len(_events("onboard.undo", uid)) == 1
    # apply -> undo -> apply again converges to the same tuned state
    rep2 = _apply(u, PROFILE).json()["data"]
    assert rep2["changed"] is True
    assert rep2["cards"]["after"] == rep["cards"]["after"]
    assert len(_watch_items(u)) == 1


def test_undo_of_first_apply_restores_default_layout(h):
    u = h.login("member")
    _apply(u, PROFILE)
    assert u.post("/api/onboard/undo").status_code == 200
    assert _layout(u.user["id"]) is None  # no custom layout row -> default
    kinds = [c["kind"] for c in u.get("/api/home/cards").json()["data"]["cards"]]
    assert kinds == ["imaging", "labs", "genomics", "swarm", "timeline", "meds",
                     "records", "watch"]


def test_undo_stack_two_applies(h):
    u = h.login("member")
    uid = u.user["id"]
    p2 = copy.deepcopy(PROFILE)
    p2["comfort"] = {"tone": "clinical", "reading_level": 10}
    p2["focus_cards"] = ["genomics"]
    p2["reminders"] = []
    p2["medications"] = []
    r1 = _apply(u, PROFILE).json()["data"]
    r2 = _apply(u, p2).json()["data"]
    assert r2["changed"] is True
    assert r2["cards"]["after"] == ["genomics", "timeline"]
    assert r2["comfort"]["after"] == {"tone": "clinical", "reading_level": 10}
    # the reminder no longer in the profile is PARKED (archived), not deleted
    assert r2["reminders"]["parked"] == 1
    items = _watch_items(u)
    assert len(items) == 1 and items[0]["archived"] is True
    assert tune.style_for(uid) == {"tone": "clinical", "reading_level": 10}
    assert tune.tuning_state(uid, app=h.app)["snapshots"] == 2
    # undo #1 -> back to PROFILE's state (reminder un-archived)
    d1 = u.post("/api/onboard/undo").json()["data"]
    assert d1["cards"]["after"] == r1["cards"]["after"]
    assert d1["comfort"]["after"] == {"tone": "plain", "reading_level": 6}
    assert d1["reminders"]["restored"] == 1
    assert _watch_items(u)[0]["archived"] is False
    assert d1["state_hash"] == r1["state_hash"]
    # undo #2 -> pristine
    d2 = u.post("/api/onboard/undo").json()["data"]
    assert d2["cards"]["after"] is None and d2["comfort"]["after"] is None
    assert d2["undo_available"] is False
    assert _watch_items(u) == []


def test_undo_keeps_reminder_the_user_logged_done(h):
    u = h.login("member")
    _apply(u, PROFILE)
    item = _watch_items(u)[0]
    r = u.post(f"/api/watch/items/{item['id']}/done", json={"done_date": "2026-11-01"})
    assert r.status_code == 200, r.text
    d = u.post("/api/onboard/undo").json()["data"]
    assert d["reminders"] == {"deleted": 0, "archived": 1, "restored": 0,
                              "reparked": 0, "unreverted": 0}
    items = _watch_items(u)
    assert len(items) == 1 and items[0]["archived"] is True
    ev = u.get(f"/api/watch/items/{item['id']}").json()["data"]["events"]
    assert [e["done_date"] for e in ev] == ["2026-11-01"]  # history kept
    # re-applying brings the same row back (un-archived), no duplicate
    rep = _apply(u, PROFILE).json()["data"]
    assert rep["reminders"]["restored"] == 1 and rep["reminders"]["created"] == 0
    items = _watch_items(u)
    assert len(items) == 1 and items[0]["archived"] is False


def test_user_deleted_reminder_is_not_resurrected(h):
    u = h.login("member")
    _apply(u, PROFILE)
    item = _watch_items(u)[0]
    assert u.delete(f"/api/watch/items/{item['id']}").status_code == 200
    rep = _apply(u, PROFILE).json()["data"]
    assert rep["changed"] is False  # the user's deletion is respected
    assert _watch_items(u) == []


# ------------------------------------------------------------ cross-user
def test_member_cannot_tune_or_undo_another_user_idor(h):
    a = h.login("member")
    b = h.login("member")
    _apply(a, PROFILE)
    fp_a = _fingerprint(a.user["id"])
    n_a = len(_events("onboard.tuned", a.user["id"]))
    p = copy.deepcopy(PROFILE)
    p["focus_cards"] = ["genomics"]
    for path in ("/api/onboard/apply", "/api/onboard/undo"):
        r = b.post(f"{path}?user_id={a.user['id']}", json=p)
        assert r.status_code == 404, (path, r.text)
        assert r.json()["error"]["code"] == "not_found"
    r = b.get(f"/api/onboard/tuning?user_id={a.user['id']}")
    assert r.status_code == 404
    # unknown id: same uniform 404 (existence never confirmed)
    assert b.post("/api/onboard/apply?user_id=u_nope", json=p).status_code == 404
    assert _fingerprint(a.user["id"]) == fp_a
    assert len(_events("onboard.tuned", a.user["id"])) == n_a
    assert not _events("onboard.undo", a.user["id"])
    # identity is never read from the body
    spoof = dict(p, user_id=a.user["id"], subject_user_id=a.user["id"])
    r = _apply(b, spoof)
    assert r.status_code == 200, r.text
    assert _layout(b.user["id"]) == ["genomics", "meds", "watch", "timeline"]
    assert _layout(a.user["id"]) == ["imaging", "labs", "meds", "watch", "timeline"]
    assert len(_events("onboard.tuned", a.user["id"])) == n_a
    # b's reminders live under b only
    assert len(_watch_items(b)) == 1 and len(_watch_items(a)) == 1


def test_admin_cannot_tune_on_behalf_of_another_account(h):
    """Review 2026-11-10: the admin-only ?user_id= is gone. These routes write
    reminders and the home layout into an account, so an administrator who
    names somebody else gets the same uniform 404 as anyone, and nothing is
    written in either account."""
    admin = h.login("admin")
    m = h.login("member")
    fp_m, fp_admin = _fingerprint(m.user["id"]), _fingerprint(admin.user["id"])
    for path in ("/api/onboard/apply", "/api/onboard/preview", "/api/onboard/undo"):
        r = admin.post(f"{path}?user_id={m.user['id']}", json=PROFILE)
        assert r.status_code == 404, (path, r.text)
        assert r.json()["error"]["code"] == "not_found"
    assert admin.get(f"/api/onboard/tuning?user_id={m.user['id']}").status_code == 404
    # an unknown id is the same answer (existence is never confirmed)
    assert admin.post("/api/onboard/apply?user_id=u_missing", json=PROFILE).status_code == 404
    assert _fingerprint(m.user["id"]) == fp_m and _fingerprint(admin.user["id"]) == fp_admin
    assert _layout(m.user["id"]) is None and _layout(admin.user["id"]) is None
    assert not _events("onboard.tuned", m.user["id"]) and not _watch_items(m)
    # the administrator's own account still works, named or not
    assert admin.post(f"/api/onboard/apply?user_id={admin.user['id']}", json=PROFILE).status_code == 200
    ev = _events("onboard.tuned", admin.user["id"])
    assert len(ev) == 1 and ev[0]["actor_id"] == admin.user["id"]


def test_no_onboarding_route_takes_the_account_from_the_request():
    """Structural: the tune routes resolve the account in one place, and that
    place only ever returns the signed-in person."""
    import inspect

    from balm.core import onboard_tune

    source = inspect.getsource(onboard_tune._target_user)
    assert "return rc.user.id" in source and source.count("return ") == 1
    assert 'rc.user.role' not in source
    for name in ("h_apply", "h_preview", "h_undo", "h_tuning"):
        body = inspect.getsource(getattr(onboard_tune, name))
        assert "_target_user(rc)" in body and "rc.query" not in body and "user_id" not in body.replace("?user_id", "")


def test_clinician_cannot_target_others(h):
    c = h.login("clinician")
    m = h.login("member")
    r = c.post(f"/api/onboard/apply?user_id={m.user['id']}", json=PROFILE)
    assert r.status_code == 404
    assert _layout(m.user["id"]) is None


# -------------------------------------------------------------- PHI safety
def _phi_profile():
    return {
        "version": 1,
        "conditions": [PHI["cond"], {"label": PHI["cond"], "since": "2019-04-02"}],
        "medications": [PHI["med"]],
        "worries": [PHI["worry"], {"key": "cancer_fear", "text": PHI["worry"]}],
        "history_notes": [PHI["note"], PHI["name"]],
        "comfort": {"tone": "clinical", "reading_level": 9},
        "focus_cards": [
            "imaging", f"{PHI['name']} 123-45-6789", "labs", "imaging; DROP TABLE users",
            "a" * 100, "<script>x</script>", "breast_cancer", PHI["cond"].lower(),
            {"kind": "genomics"}, {"kind": PHI["name"]}, 7, None,
        ],
        "reminders": [{"title": f"{PHI['rem']} for {PHI['name']}",
                       "due": "2027-02-01", "category": "lab"}],
        "raw_local": {"transcript": PHI["note"] + " " + PHI["name"]},
    }


def test_phi_shaped_profile_is_chain_safe(h):
    u = h.login("member")
    r = _apply(u, _phi_profile())
    assert r.status_code == 200, r.text
    rep = r.json()["data"]
    assert rep["cards"]["focus"] == ["imaging", "labs", "genomics"]
    assert rep["cards"]["invalid"] == 8  # non-kind-shaped entries rejected
    assert rep["cards"]["skipped"] == ["breast_cancer"]  # kind-shaped, not offered
    ev = _events("onboard.tuned", u.user["id"])
    assert len(ev) == 1
    meta = json.loads(ev[0]["meta_json"])
    assert meta == {"profile_version": 1, "focus_n": 3}
    for k, v in meta.items():
        assert META_RE.fullmatch(k)
        assert type(v) is int, "numbers only: nothing from the request is written"
    assert ev[0]["target_type"] is None and ev[0]["target_id"] is None
    assert audit_mod.verify_chain().ok
    # no marker anywhere in the audit chain or its JSONL mirror
    chain = json.dumps([dict(x) for x in db_mod.get_db().execute(
        "SELECT * FROM audit_log").fetchall()])
    mirror = "".join(open(p, encoding="utf-8").read() for p in glob.glob(
        os.path.join(h.settings.data_dir, "audit", "*.jsonl")))
    for label, marker in PHI.items():
        assert marker not in chain, label
        assert marker not in mirror, label
    # at rest: the reminder title is sealed (watch detail_enc), the comfort
    # and snapshot are sealed; no plaintext marker in the db/wal bytes
    db_mod.get_db().execute("PRAGMA wal_checkpoint(PASSIVE)")
    blob = b""
    for p in glob.glob(os.path.join(h.settings.data_dir, "balm.db*")):
        with open(p, "rb") as f:
            blob += f.read()
    for label, marker in PHI.items():
        assert marker.encode() not in blob, label
    # ...yet the owner sees their reminder decrypted
    items = _watch_items(u)
    assert items and PHI["rem"] in items[0]["title"]


def test_tuned_state_is_sealed_at_rest_and_aad_bound(h):
    a = h.login("member")
    b = h.login("member")
    p = copy.deepcopy(PROFILE)
    p["comfort"] = {"tone": "clinical", "reading_level": 9}
    _apply(a, p)
    _apply(b, PROFILE)
    con = db_mod.get_db()
    row = dict(con.execute("SELECT * FROM onboard_tune_state WHERE user_id=?",
                           (a.user["id"],)).fetchone())
    enc = row.pop("prefs_enc")
    assert enc[:1] == b"\x01" and b"clinical" not in enc and b"tone" not in enc
    for col, val in row.items():  # plaintext columns: ids + timestamps only
        s = str(val)
        assert "clinical" not in s and "tone" not in s and "reading" not in s, col
        assert "imaging" not in s and "labs" not in s, col
    for srow in con.execute("SELECT * FROM onboard_tune_snapshots").fetchall():
        srow = dict(srow)
        senc = srow.pop("snap_enc")
        assert senc[:1] == b"\x01" and b"layout" not in senc
        assert re.fullmatch(r"[0-9a-f]{16}", srow["id"])
        assert isinstance(srow["seq"], int)
        assert set(map(str, srow.values())) <= {
            srow["id"], srow["user_id"], str(srow["seq"]), srow["created"]}
    for mrow in con.execute("SELECT * FROM onboard_tune_reminders").fetchall():
        assert re.fullmatch(r"[0-9a-f]{32}", mrow["rkey"])
        assert re.fullmatch(r"[0-9a-f]{16}", mrow["watch_item_id"])
        assert mrow["status"] in ("active", "parked")
    # AAD binds the sealed comfort to its owner: a row copied onto another
    # user never opens (style lookup degrades to None, never a foreign style)
    with db_mod.tx(con):
        con.execute("UPDATE onboard_tune_state SET prefs_enc=? WHERE user_id=?",
                    (enc, b.user["id"]))
    assert tune.style_for(b.user["id"]) is None
    assert tune.style_for(a.user["id"]) == {"tone": "clinical", "reading_level": 9}


def test_focus_meta_is_a_count_and_nothing_else():
    """The audit trail is never rewritten and outlives the account, so the
    tuned event says how many cards, not which (their names come from the
    request)."""
    kinds = [f"lane{i:02d}_card" for i in range(12)]
    meta = tune.tuned_meta(1, kinds)
    assert meta == {"profile_version": 1, "focus_n": 12}
    assert all(type(v) is int for v in meta.values())
    # whatever the request named, however it is shaped
    for focus in (["Jane Doe", "x;y"], ["imaging:labs"], ["a" * 500], []):
        assert tune.focus_meta(focus) == {"focus_n": len(focus)}
    assert tune.tuned_meta(1, []) == {"profile_version": 1, "focus_n": 0}
    # and the registry of what an audit row may say has no such field any more
    from balm.core import audit_fields

    assert set(audit_fields.REGISTRY["onboard.tuned"]["fields"]) == {"profile_version", "focus_n"}
    assert "onboard.tuned" not in audit_fields.PENDING


# -------------------------------------------------------------- validation
@pytest.mark.parametrize("body,field", [
    ({}, "version"),
    ({"version": 2}, "version"),
    ({"version": True}, "version"),
    ({"version": "1"}, "version"),
    ({"version": 1, "comfort": {"tone": "ZZTONE-MARKER"}}, "tone"),
    ({"version": 1, "comfort": {"reading_level": 3}}, "reading_level"),
    ({"version": 1, "comfort": {"reading_level": 13}}, "reading_level"),
    ({"version": 1, "comfort": {"reading_level": "6"}}, "reading_level"),
    ({"version": 1, "comfort": {"reading_level": True}}, "reading_level"),
    ({"version": 1, "comfort": "plain"}, "comfort"),
    ({"version": 1, "focus_cards": "imaging"}, "focus_cards"),
    ({"version": 1, "focus_cards": ["imaging"] * 33}, "focus_cards"),
    ({"version": 1, "reminders": {"title": "x"}}, "reminders"),
    ({"version": 1, "reminders": [{}] * 25}, "reminders"),
    ({"version": 1, "worries": "ZZWORRY-MARKER"}, "worries"),
])
def test_bad_profiles_400_without_echo(h, body, field):
    u = h.login("member")
    r = _apply(u, body)
    assert r.status_code == 400, r.text
    msg = r.json()["error"]["message"]
    assert field in msg
    assert "MARKER" not in r.text
    assert _layout(u.user["id"]) is None
    assert not _events("onboard.tuned", u.user["id"])


def test_non_object_body_400(h):
    u = h.login("member")
    r = u.post("/api/onboard/apply", content=b"[1,2]",
               headers={"Content-Type": "application/json"})
    assert r.status_code == 400


def test_envelope_profile_accepted(h):
    u = h.login("member")
    r = _apply(u, {"profile": PROFILE})
    assert r.status_code == 200, r.text
    assert r.json()["data"]["cards"]["focus"] == ["imaging", "labs"]


def test_auth_and_csrf_walls(h):
    origin = {"Origin": h.settings.public_origin}
    r = h.client.post("/api/onboard/apply", json=PROFILE, headers=origin)
    assert r.status_code == 401
    assert h.client.post("/api/onboard/undo", headers=origin).status_code == 401
    assert h.client.get("/api/onboard/tuning").status_code == 401
    u = h.login("member")
    r = u.raw_post("/api/onboard/apply", json=PROFILE, headers={
        "Cookie": f"__Host-balm_s={u.sid}", **origin})  # no CSRF header
    assert r.status_code == 403
    assert _layout(u.user["id"]) is None


# ---------------------------------------------------------------- degrade
def test_watch_lane_absent_degrades_visibly():
    hh = _harness(watch=False)
    try:
        u = hh.login("member")
        rep = _apply(u, PROFILE).json()["data"]
        assert rep["reminders"]["status"] == "watch_unavailable"
        assert rep["reminders"]["created"] == 0
        assert rep["cards"]["after"] == ["imaging", "labs", "meds", "timeline"]
        assert rep["comfort"]["after"] == {"tone": "plain", "reading_level": 6}
        again = _apply(u, PROFILE).json()["data"]
        assert again["changed"] is False
        assert again["reminders"]["status"] == "watch_unavailable"
    finally:
        hh.close()


def test_store_consent_revoked_skips_reminders_only(h):
    u = h.login("member")
    consent_mod.set_consent(u.user["id"], "store", False, actor_id=u.user["id"])
    rep = _apply(u, PROFILE).json()["data"]
    assert rep["reminders"]["status"] == "consent_required"
    assert rep["reminders"]["created"] == 0
    assert "watch" not in rep["cards"]["after"]
    assert rep["comfort"]["after"]["tone"] == "plain"
    n = db_mod.get_db().execute(
        "SELECT COUNT(*) AS n FROM watch_items WHERE user_id=?",
        (u.user["id"],)).fetchone()["n"]
    assert n == 0
    # allow again -> the same profile now materializes the reminder
    consent_mod.set_consent(u.user["id"], "store", True, actor_id=u.user["id"])
    rep = _apply(u, PROFILE).json()["data"]
    assert rep["reminders"]["created"] == 1 and "watch" in rep["cards"]["after"]


def test_no_focus_cards_leaves_layout_untouched(h):
    u = h.login("member")
    assert u.put("/api/home/layout", json={"kinds": ["swarm"]}).status_code == 200
    p = {"version": 1, "focus_cards": ["not_installed"],
         "comfort": {"tone": "clinical"}}
    rep = _apply(u, p).json()["data"]
    assert rep["cards"]["layout_untouched"] is True
    assert rep["cards"]["skipped"] == ["not_installed"]
    assert _layout(u.user["id"]) == ["swarm"]
    assert rep["comfort"]["after"] == {"tone": "clinical", "reading_level": None}
    ev = _events("onboard.tuned", u.user["id"])
    assert json.loads(ev[0]["meta_json"]) == {"profile_version": 1, "focus_n": 0}


def test_admin_offered_set_is_respected(h):
    admin = h.login("admin")
    u = h.login("member")
    assert admin.put("/api/admin/cards", json={
        "offered": ["labs", "timeline", "watch"]}).status_code == 200
    rep = _apply(u, PROFILE).json()["data"]
    assert rep["cards"]["focus"] == ["labs"]
    assert rep["cards"]["skipped"] == ["imaging"]
    assert rep["cards"]["after"] == ["labs", "watch", "timeline"]
    # PUT /api/home/layout invariants hold for what the tuner wrote
    assert u.put("/api/home/layout", json={"kinds": rep["cards"]["after"]}).status_code == 200


# ---------------------------------------------------------- AI style thread
def test_style_messages_thread_vocabulary(h):
    u = h.login("member")
    uid = u.user["id"]
    msgs = [{"role": "system", "content": "SYSTEM RULES."},
            {"role": "user", "content": "trend data"}]
    same = tune.style_messages(uid, msgs)
    assert same == msgs and same is not msgs  # untuned: unchanged copy
    assert tune.style_directive(uid) == ""
    p = copy.deepcopy(PROFILE)
    p["comfort"] = {"tone": "clinical", "reading_level": 10}
    _apply(u, p)
    out = tune.style_messages(uid, msgs)
    assert msgs[0]["content"] == "SYSTEM RULES."  # input never mutated
    assert out[0]["content"].startswith("SYSTEM RULES.")
    assert "clinical terminology" in out[0]["content"]
    assert "grade-10" in out[0]["content"]
    assert out[1] == msgs[1]
    # no system message -> one is prepended
    out2 = tune.style_messages(uid, [{"role": "user", "content": "q"}])
    assert out2[0]["role"] == "system" and "grade-10" in out2[0]["content"]
    # the insights explain prompt (first consumer) composes cleanly
    from balm.lanes.insights.routes import EXPLAIN_SYSTEM

    composed = tune.style_messages(uid, [{"role": "system", "content": EXPLAIN_SYSTEM},
                                         {"role": "user", "content": "x"}])
    assert composed[0]["content"].startswith(EXPLAIN_SYSTEM)
    assert "replaces any 'plain language'" in composed[0]["content"]
    # plain tone
    p["comfort"] = {"tone": "plain", "reading_level": 5}
    _apply(u, p)
    assert "plain, everyday words at about a grade-5" in tune.style_directive(uid)
    t = u.get("/api/onboard/tuning").json()["data"]
    assert t["comfort"] == {"tone": "plain", "reading_level": 5}
    assert t["style"] == tune.style_directive(uid)
    # the directive itself carries no profile text
    for marker in PHI.values():
        assert marker not in t["style"]


def test_style_for_never_raises():
    assert tune.style_for("u_never_seen") is None
    assert tune.directive_for({"tone": None, "reading_level": None}) == ""
    assert "grade" not in tune.directive_for({"tone": "plain", "reading_level": True})


# ------------------------------------------------------------- invariants
def test_pins_against_home_and_watch():
    from balm.core import home as home_mod
    from balm.lanes.watch import engine as watch_engine

    assert tune.MAX_LAYOUT == home_mod.MAX_LAYOUT
    assert tune.TITLE_MAX == watch_engine.TITLE_MAX
    assert set(tune.WATCH_CATEGORIES) == set(watch_engine.CATEGORIES)
    assert tune.CADENCE_UNITS == watch_engine.CADENCE_UNITS
    assert tune.META_VAL_RE.pattern == audit_mod._META_VAL_RE.pattern


def test_routes_shape_and_namespace():
    routes = tune.build_routes()
    assert {(r.method, r.path) for r in routes} == {
        ("POST", "/api/onboard/apply"), ("POST", "/api/onboard/undo"),
        ("GET", "/api/onboard/tuning"), ("POST", "/api/onboard/preview")}
    assert all(r.auth and r.role == "member" for r in routes)


def test_mounted_by_onboard_flow_when_present(h):
    try:
        from balm.core import onboard_flow
    except ImportError:
        pytest.skip("ONB-FLOW spine not in tree")
    assert onboard_flow.MOUNT_REPORT.get("balm.core.onboard_tune") == "mounted 4"


def test_schema_self_heals_after_registry_reset(tmp_path):
    hh = make_harness(lanes=[_card_lane("labs")])
    try:
        _mount_if_absent(hh.app)
        con = db_mod.get_db()
        for t in tune._TABLES:  # tables exist after startup
            assert con.execute("SELECT 1 FROM sqlite_master WHERE name=?",
                               (t,)).fetchone()
        # simulate a DB that predates this module + a cleared registry
        with db_mod.tx(con):
            for t in tune._TABLES:
                con.execute(f"DROP TABLE {t}")
            con.execute("DELETE FROM schema_migrations WHERE prefix=?", (tune.PREFIX,))
        db_mod._REGISTRY.pop(tune.PREFIX, None)
        u = hh.login("member")
        r = _apply(u, {"version": 1, "focus_cards": ["labs"]})
        assert r.status_code == 200, r.text
        assert r.json()["data"]["cards"]["after"] == ["labs"]
        assert tune.PREFIX in db_mod._REGISTRY
        applied = {row["version"] for row in con.execute(
            "SELECT version FROM schema_migrations WHERE prefix=?", (tune.PREFIX,))}
        assert applied == {1, 2, 3}
    finally:
        hh.close()


def test_on_user_delete_drops_only_that_users_rows(h):
    a = h.login("member")
    b = h.login("member")
    _apply(a, PROFILE)
    _apply(b, PROFILE)
    con = db_mod.get_db()

    def rows(uid):
        return sum(con.execute(f"SELECT COUNT(*) AS n FROM {t} WHERE user_id=?",
                               (uid,)).fetchone()["n"] for t in tune._TABLES)

    # PROFILE -> 1 state row + 1 snapshot + 1 reminder map row per user
    assert rows(a.user["id"]) == 3
    assert tune.on_user_delete(a.user["id"]) == 3
    assert rows(a.user["id"]) == 0
    assert rows(b.user["id"]) == 3
    assert tune.style_for(a.user["id"]) is None
    assert tune.on_user_delete("u_unknown") == 0


def test_snapshot_depth_is_bounded(h):
    u = h.login("member")
    for i in range(tune.SNAPSHOT_KEEP + 3):
        p = {"version": 1, "focus_cards": ["labs"],
             "comfort": {"reading_level": 4 + (i % 9)}}
        _apply(u, p)
    st = tune.tuning_state(u.user["id"], app=h.app)
    assert st["snapshots"] <= tune.SNAPSHOT_KEEP


# ------------------------------------------- ONB-SCRIPT shared fixtures
FIXTURE_DIR = os.environ.get("ONB_TUNE_FIXTURE_DIR") or os.path.join(
    os.path.dirname(__file__), "..", "fixtures", "onboard")  # env: prove-run only
ALL_LANE_KINDS = ("imaging", "labs", "genomics", "swarm", "timeline", "account",
                  "meds", "records", "visit", "insights", "library", "trials",
                  "case", "interview", "careteam", "proof")


def _profiles_in(obj):
    """Profile JSON objects inside an ONB-SCRIPT fixture (the file itself or
    nested under a profile/expected key) — shape-agnostic discovery."""
    if isinstance(obj, dict):
        if obj.get("version") == tune.PROFILE_VERSION and (
                "focus_cards" in obj or "comfort" in obj):
            yield obj
            return
        for k in ("profile", "expected_profile", "expect", "expected", "output"):
            if isinstance(obj.get(k), (dict, list)):
                yield from _profiles_in(obj[k])
    elif isinstance(obj, list):
        for x in obj:
            yield from _profiles_in(x)


def _fixture_profiles():
    out = []
    for path in sorted(glob.glob(os.path.join(FIXTURE_DIR, "*.json"))):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        for i, p in enumerate(_profiles_in(data)):
            out.append(pytest.param(p, id=f"{os.path.basename(path)}#{i}"))
    return out or [pytest.param(None, id="no-onb-script-fixtures",
                                marks=pytest.mark.skip(
                                    reason="tests/fixtures/onboard/*.json not in tree"))]


@pytest.mark.parametrize("profile", _fixture_profiles())
def test_onb_script_fixture_profiles_apply_focus_first(profile):
    hh = _harness(kinds=ALL_LANE_KINDS)
    try:
        u = hh.login("member")
        r = _apply(u, profile)
        assert r.status_code == 200, r.text
        rep = r.json()["data"]
        offered = u.get("/api/home/catalog").json()["data"]["offered"]
        want_focus = []
        for item in profile.get("focus_cards") or []:
            k = tune._card_kind(item)
            if k and k in offered and k not in want_focus:
                want_focus.append(k)
        want_focus = want_focus[:tune.MAX_LAYOUT]
        kinds = [c["kind"] for c in u.get("/api/home/cards").json()["data"]["cards"]]
        if want_focus:
            assert kinds[:len(want_focus)] == want_focus
            assert kinds == rep["cards"]["after"]
        again = _apply(u, profile).json()["data"]
        assert again["changed"] is False
        assert again["state_hash"] == rep["state_hash"]
        for ev in _events("onboard.tuned", u.user["id"]):
            for v in json.loads(ev["meta_json"]).values():
                assert isinstance(v, int) or META_RE.fullmatch(v)
    finally:
        hh.close()


# ------------------------------------------------- preview (2026-11-10)
def test_preview_reports_what_apply_would_do_and_writes_nothing(h):
    u = h.login("member")
    uid = u.user["id"]
    before = _fingerprint(uid)
    con = db_mod.get_db()
    t0 = con.total_changes
    r = u.post("/api/onboard/preview", json=PROFILE)
    assert r.status_code == 200, r.text
    rep = r.json()["data"]
    assert rep["preview"] is True and rep["changed"] is True
    assert rep["cards"]["after"] == ["imaging", "labs", "meds", "watch", "timeline"]
    assert sorted(rep["cards"]["hidden"]) == ["genomics", "records", "swarm"]
    assert rep["comfort"]["after"] == {"tone": "plain", "reading_level": 6}
    assert rep["reminders"]["status"] == "ok"
    assert rep["reminders"]["planned"] == {"create": 1, "restore": 0, "park": 0}
    assert rep["reminders"]["created"] == 0 and rep["snapshot_id"] is None and rep["audit_seq"] is None
    # nothing at all was written: no layout, comfort, reminder, snapshot or audit row
    assert con.total_changes - t0 == 0
    assert _fingerprint(uid) == before
    assert _layout(uid) is None and _watch_items(u) == []
    assert _events("onboard.tuned", uid) == []
    assert u.get("/api/onboard/tuning").json()["data"]["tuned"] is False
    # Apply then does exactly what the preview said
    applied = _apply(u, PROFILE).json()["data"]
    assert applied["cards"]["after"] == rep["cards"]["after"]
    assert applied["reminders"]["created"] == rep["reminders"]["planned"]["create"]
    # and a preview of the same profile afterwards says nothing would change
    again = u.post("/api/onboard/preview", json=PROFILE).json()["data"]
    assert again["preview"] is True and again["changed"] is False
    assert again["reminders"]["planned"] == {"create": 0, "restore": 0, "park": 0}


def test_preview_refuses_what_apply_refuses_and_is_own_user_only(h):
    u, other = h.login("member"), h.login("member")
    assert u.post("/api/onboard/preview", json={"version": 2}).status_code == 400
    assert u.post("/api/onboard/preview", json=[]).status_code == 400
    r = u.post(f"/api/onboard/preview?user_id={other.user['id']}", json=PROFILE)
    assert r.status_code == 404
    assert h.client.post("/api/onboard/preview", json=PROFILE).status_code in (401, 403)


def test_account_cleanup_also_drops_the_saved_onboarding_progress(h):
    from balm.core import crypto as crypto_mod
    from balm.core import onboard_flow

    u, other = h.login("member"), h.login("member")
    for ac in (u, other):
        onboard_flow.save_data(ac.user["id"], crypto_mod.keyring.for_user(ac.user["id"]),
                               {"v": 1, "synthetic": True})
    con = db_mod.get_db()

    def rows(uid):
        return con.execute("SELECT COUNT(*) FROM onboard_flow_progress WHERE user_id=?",
                           (uid,)).fetchone()[0]

    assert rows(u.user["id"]) == 1 and rows(other.user["id"]) == 1
    assert tune.on_user_delete(u.user["id"]) == 1
    assert rows(u.user["id"]) == 0 and rows(other.user["id"]) == 1
    assert tune.on_user_delete(u.user["id"]) == 0


def test_a_past_event_keeps_the_visits_card_on_home():
    """Onboarding now saves a past event the person confirms into Visits; the
    card that holds it must not be tucked away by the setup that follows."""
    hh = _harness(kinds=CARD_KINDS + ("visit",))
    try:
        u = hh.login("member")
        rep = _apply(u, PROFILE).json()["data"]  # history_notes is not empty
        assert rep["cards"]["after"] == ["imaging", "labs", "meds", "visit", "watch", "timeline"]
        assert "visit" not in rep["cards"]["hidden"]
        other = hh.login("member")
        no_history = {**PROFILE, "history_notes": []}
        rep = _apply(other, no_history).json()["data"]
        assert rep["cards"]["after"] == ["imaging", "labs", "meds", "watch", "timeline"]
        assert "visit" in rep["cards"]["hidden"]
    finally:
        hh.close()
