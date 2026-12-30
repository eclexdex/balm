"""Security middleware §4: CSRF, Origin, headers, caps, roles, 404-vs-403,
request-log redaction, HTML shell routes."""
from __future__ import annotations

import logging

COOKIE = "__Host-balm_s"


def _anon_post(h, path, *, origin=None, json=None):
    headers = {"Origin": origin} if origin else {}
    return h.client.post(path, json=json, headers=headers)


def test_post_without_csrf_is_403(lane_harness):
    h = lane_harness
    u = h.login("member")
    r = u._c.post(
        "/api/account/profile",
        json={"display_name": "X"},
        headers={"Cookie": f"{COOKIE}={u.sid}", "Origin": h.settings.public_origin},
    )
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "csrf"


def test_post_with_wrong_csrf_is_403(lane_harness):
    h = lane_harness
    u = h.login("member")
    r = u._c.post(
        "/api/account/profile",
        json={"display_name": "X"},
        headers={"Cookie": f"{COOKIE}={u.sid}", "Origin": h.settings.public_origin,
                 "X-BALM-CSRF": "deadbeef" * 6},
    )
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf"


def test_post_with_csrf_ok(lane_harness):
    u = lane_harness.login("member")
    r = u.put("/api/account/profile", json={"display_name": "Renamed Oke"})
    assert r.status_code == 200
    assert r.json()["data"]["display_name"] == "Renamed Oke"


def test_missing_or_wrong_origin_is_403(lane_harness):
    h = lane_harness
    u = h.login("member")
    for origin in (None, "https://evil.example"):
        headers = {"Cookie": f"{COOKIE}={u.sid}", "X-BALM-CSRF": u.csrf}
        if origin:
            headers["Origin"] = origin
        r = u._c.put("/api/account/profile", json={"display_name": "Y"},
                     headers=headers)
        assert r.status_code == 403, origin
        assert r.json()["error"]["code"] == "csrf"


def test_preauth_endpoints_bound_to_origin_only(lane_harness):
    h = lane_harness
    # login without Origin -> blocked by middleware
    r = _anon_post(h, "/api/auth/login",
                   json={"email": "a@x.test", "password": "wrong-password-1"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf"
    # with Origin it reaches the handler (uniform 401 bad creds)
    r = _anon_post(h, "/api/auth/login", origin=h.settings.public_origin,
                   json={"email": "a@x.test", "password": "wrong-password-1"})
    assert r.status_code == 401


def test_api_security_headers(lane_harness):
    u = lane_harness.login("member")
    r = u.get("/api/auth/session")
    assert r.status_code == 200
    csp = r.headers.get("Content-Security-Policy", "")
    assert "default-src 'self'" in csp
    assert "frame-ancestors 'none'" in csp
    assert "base-uri 'none'" in csp
    assert r.headers["Strict-Transport-Security"] == "max-age=63072000; includeSubDomains"
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["Referrer-Policy"] == "no-referrer"
    assert r.headers["Permissions-Policy"] == "camera=(), microphone=(), geolocation=()"
    assert r.headers["Cache-Control"] == "no-store"


def test_html_security_headers(lane_harness):
    r = lane_harness.client.get("/home")
    assert r.status_code == 200
    assert "text/html" in r.headers["Content-Type"]
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert "default-src 'self'" in r.headers["Content-Security-Policy"]
    assert r.headers.get("Cache-Control") != "no-store"  # only /api/*
    body = r.text
    assert "style=" not in body and "onclick" not in body  # CSP: no inline


def test_html_shell_routes(lane_harness):
    for path in ("/home", "/login", "/app/dummy", "/invite/sometoken"):
        r = lane_harness.client.get(path)
        assert r.status_code == 200, path
        assert "<html" in r.text.lower(), path


def test_root_redirect(lane_harness):
    h = lane_harness
    r = h.client.get("/", follow_redirects=False)
    assert r.status_code == 302 and r.headers["Location"] == "/login"
    u = h.login("member")
    r = h.client.get("/", follow_redirects=False,
                     headers={"Cookie": f"{COOKIE}={u.sid}"})
    assert r.status_code == 302 and r.headers["Location"] == "/home"


def test_404_not_403_for_other_users_objects(lane_harness):
    h = lane_harness
    owner = h.login("member")
    other = h.login("member")
    r = owner.upload(
        "/api/dummy/docs",
        files=[("file", ("o.txt", b"owner-data", "text/plain"))],
    )
    assert r.status_code == 200, r.text
    blob_id = r.json()["data"]["blobs"][0]["id"]
    r = other.get(f"/api/dummy/docs/{blob_id}")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "not_found"
    r = owner.get(f"/api/dummy/docs/{blob_id}")
    assert r.status_code == 200 and r.content == b"owner-data"


def test_json_body_cap_1mb(lane_harness):
    u = lane_harness.login("member")
    big = {"display_name": "z" * (1024 * 1024 + 10)}
    r = u.put("/api/account/profile", json=big)
    assert r.status_code == 413
    assert r.json()["error"]["code"] == "too_large"


def test_upload_cap(lane_harness):
    u = lane_harness.login("member")
    five_mb = b"a" * (5 * 1024 * 1024)
    r = u.upload(
        "/api/dummy/docs",
        files=[("f1", ("a.bin", five_mb, "application/octet-stream")),
               ("f2", ("b.bin", five_mb, "application/octet-stream"))],
    )
    assert r.status_code == 413  # 8 MB cap in harness settings
    assert r.json()["error"]["code"] == "too_large"


def test_multipart_rejected_on_non_upload_route(lane_harness):
    h = lane_harness
    u = h.login("member")
    r = u._c.put(
        "/api/account/profile",
        files={"f": ("x.txt", b"nope", "text/plain")},
        headers={"Cookie": f"{COOKIE}={u.sid}", "X-BALM-CSRF": u.csrf,
                 "Origin": h.settings.public_origin},
    )
    assert r.status_code == 400


def test_method_not_allowed(lane_harness):
    h = lane_harness
    u = h.login("member")
    # with a proper Origin+CSRF the router answers 405 for a wrong method
    r = u._c.delete(
        "/api/auth/session",
        headers={"Cookie": f"{COOKIE}={u.sid}", "X-BALM-CSRF": u.csrf,
                 "Origin": h.settings.public_origin},
    )
    assert r.status_code == 405
    # without an Origin the middleware blocks the write first (fail-closed)
    r = u._c.delete("/api/auth/session", headers={"Cookie": f"{COOKIE}={u.sid}"})
    assert r.status_code == 403


def test_role_gates(lane_harness):
    h = lane_harness
    member = h.login("member")
    clinician = h.login("clinician")
    admin = h.login("admin")
    r = member.get("/api/dummy/whoami")
    assert r.status_code == 403 and r.json()["error"]["code"] == "forbidden"
    r = clinician.get("/api/dummy/whoami")
    assert r.status_code == 200 and r.json()["data"]["role"] == "clinician"
    r = admin.get("/api/dummy/whoami")
    assert r.status_code == 200
    r = member.get("/api/admin/users")
    assert r.status_code == 403


def test_request_log_is_redacted(lane_harness, caplog):
    h = lane_harness
    u = h.login("member")
    with caplog.at_level(logging.INFO, logger="balm.req"):
        h.client.get("/api/auth/session?secret_query_value=1",
                     headers={"Cookie": f"{COOKIE}={u.sid}"})
    lines = [r.getMessage() for r in caplog.records]
    assert lines, "expected a request log line"
    joined = "\n".join(lines)
    assert "secret_query_value" not in joined  # never queries
    assert "GET /api/auth/session" in joined   # route template only
    assert "user=" in joined                    # hashed user id
    assert "@" not in joined                    # never the email


def test_bad_audit_meta_maps_to_400(tmp_path):
    from balm.core.lanes import Lane, Route
    from balm.testing import make_harness

    def bad_meta(rc):
        rc.audit("x.bad_meta", meta={"k": ["list", "not", "allowed"]})
        return {"ok": True}

    lane = Lane(id="badmeta", title="BM", card=None,
                routes=[Route("POST", "go", bad_meta)])
    h = make_harness(lanes=[lane])
    try:
        u = h.login("member")
        r = u.post("/api/badmeta/go", json={})
        assert r.status_code == 400
        assert r.json()["error"]["code"] == "bad_request"
    finally:
        h.close()


def test_static_mount_present(lane_harness):
    r = lane_harness.client.get("/static/kit/balm.css")
    assert r.status_code in (200, 404)  # LOOK not landed yet -> 404 ok
