"""Real full-registry HTTP counterexamples for F6-SPEC-01 (synthetic only)."""
from __future__ import annotations

import json
import threading
import time

import anyio
import pytest

from balm.core import audit, auth, crypto, db, sessions, totp, web

PW = "Synthetic-Guard-HTTP-Only-42!"
RACES = (
    ("/api/account/profile", "h_account_profile_update", {"display_name": "SYNTHETIC_POST_DELETE_PROFILE"}),
    ("/api/account/consents", "h_account_consents_set", {"consents": {"ai_processing": True}}),
    ("/api/home/layout", "h_layout_put", {"kinds": ["genomics", "labs"]}),
)


def state(uid):
    con = db.get_db()
    user = auth.user_by_id(uid)
    result = {"display_name": user["display_name"], "disabled": user["disabled"],
              "has_udk": crypto.keyring.has_key(uid)}
    for table in ("consents", "home_layout", "sessions", "recovery_codes", "login_challenges"):
        result[table] = [tuple(row) for row in con.execute(f"SELECT * FROM {table} WHERE user_id=? ORDER BY rowid", (uid,))]
    return result


@pytest.mark.parametrize("path,handler_name,payload", RACES, ids=["profile", "consents", "layout"])
def test_actual_inflight_http_refuses_after_real_account_delete(full_app, monkeypatch, record_property, path, handler_name, payload):
    h = full_app
    other = h.account(scopes=())
    row = auth._create_user("inflight@guard.synthetic.invalid", "member", "Synthetic inflight", PW)
    uid = row["id"]
    factor = auth.get_totp_secret(row)
    db.get_db().execute("UPDATE users SET totp_enrolled=1 WHERE id=?", (uid,))
    token = sessions.create(uid, idle_s=1800, abs_s=43200)
    headers = {"Cookie": "__Host-balm_s=" + token["id"], "X-BALM-CSRF": token["csrf"], "Origin": h.settings.public_origin}
    for route, _, body in RACES:
        response = h.client.put(route, json=body, headers=headers)
        assert response.status_code == 200, response.text
    before_other = state(other.uid)
    retained_audit = [tuple(row) for row in db.get_db().execute("SELECT * FROM audit_log ORDER BY seq")]
    started, release = threading.Event(), threading.Event()
    original = web.run_in_threadpool
    cached_rc = []
    responses, failures = [], []

    async def paused(func, *args, **kwargs):
        if getattr(func, "__name__", "") == handler_name:
            rc = args[0]
            assert isinstance(rc, web.RequestContext) and rc.user.id == uid
            await anyio.to_thread.run_sync(lambda: rc.ukey)
            cached_rc.append(rc)
            started.set()
            assert await anyio.to_thread.run_sync(release.wait, 8), "owned inflight pause timed out"
        return await original(func, *args, **kwargs)

    def request():
        try:
            responses.append(h.client.put(path, json=payload, headers=headers))
        except BaseException as exc:
            failures.append(exc)

    monkeypatch.setattr(web, "run_in_threadpool", paused)
    worker = threading.Thread(target=request, name="PROD9-GUARD-owned-http")
    worker.start()
    try:
        assert started.wait(5), "did not reach real post-auth RequestContext"
        deleted = h.client.post("/api/account/delete", json={"password": PW, "code": totp.totp_at(factor, int(time.time()))}, headers=headers)
        assert deleted.status_code == 200 and deleted.json()["data"]["deleted"] is True, deleted.text
        after_delete = state(uid)
        assert after_delete["display_name"] == "deleted account"
        assert after_delete["disabled"] == 1 and after_delete["has_udk"] is False
        assert all(after_delete[table] == [] for table in ("consents", "home_layout", "sessions", "recovery_codes", "login_challenges"))
        assert len(cached_rc) == 1 and cached_rc[0]._ukey is not None
        release.set()
        worker.join(8)
        assert not worker.is_alive() and not failures and len(responses) == 1
        response = responses[0]
        record_property("before_release", json.dumps(after_delete))
        record_property("after_release", json.dumps(state(uid)))
        record_property("late_write_status", response.status_code)
        record_property("other_tenant_unchanged", state(other.uid) == before_other)
        # Existing CryptoError mapping is intentionally unchanged in this leaf.
        assert response.status_code == 500 and response.json()["ok"] is False, response.text
        assert response.json()["error"]["message"] == "crypto failure"
        assert state(uid) == after_delete, "late core write recreated erased owner state"
        assert state(other.uid) == before_other
        current_audit = [tuple(row) for row in db.get_db().execute("SELECT * FROM audit_log ORDER BY seq")]
        assert current_audit[:len(retained_audit)] == retained_audit
        assert audit.verify_chain().ok
        assert h.client.get("/api/auth/session", headers=headers).status_code == 401
        assert len(h.app.state.lanes) == 21
    finally:
        release.set()
        worker.join(8)
        assert not worker.is_alive()


@pytest.mark.parametrize("path,handler_name,payload", RACES, ids=["profile", "consents", "layout"])
def test_cached_request_context_refuses_after_full_delete(full_app, path, handler_name, payload):
    h = full_app
    row = auth._create_user("cached@guard.synthetic.invalid", "member", "Synthetic cached", PW)
    uid = row["id"]
    db.get_db().execute("UPDATE users SET totp_enrolled=1 WHERE id=?", (uid,))
    token = sessions.create(uid, idle_s=1800, abs_s=43200)
    headers = {"Cookie": "__Host-balm_s=" + token["id"], "X-BALM-CSRF": token["csrf"], "Origin": h.settings.public_origin}
    from starlette.requests import Request
    request = Request({"type": "http", "method": "PUT", "path": path, "headers": [], "query_string": b"", "balm": {"client_ip": ""}})
    rc = web.RequestContext(request, settings=h.settings, app=h.app,
                            user=web.User(uid, row["email"], row["display_name"], row["role"]), body=json.dumps(payload).encode())
    cached = rc.ukey
    # A genuine live control using the exact context and handler to be replayed.
    from balm.core import home
    handler = getattr(home if handler_name == "h_layout_put" else auth, handler_name)
    assert handler(rc).status_code == 200
    deleted = h.client.post("/api/account/delete", json={"password": PW, "code": totp.totp_at(auth.get_totp_secret(row), int(time.time()))}, headers=headers)
    assert deleted.status_code == 200, deleted.text
    before = state(uid)
    assert rc.ukey is cached
    with pytest.raises(crypto.KeyShredded):
        handler(rc)
    assert state(uid) == before
    assert before["display_name"] == "deleted account"
    assert before["consents"] == [] and before["home_layout"] == []
    assert audit.verify_chain().ok
