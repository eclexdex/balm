"""Cookie-name migration: stale jars must not shadow a live session.

Outside development only the `__Host-` cookie is read (review 2026-11-10): a
live session presented under the unprefixed name is not a session there."""
from __future__ import annotations

import os
import secrets
import time
from http.cookies import SimpleCookie

import pytest
from starlette.testclient import TestClient

from balm.core import auth, db, sessions, totp
from balm.core.config import Settings
from balm.core.security import (COOKIE_NAME, COOKIE_NAMES, DEV_COOKIE_NAME, cookie_name_for,
                                cookie_names_for, session_cookie_names)
from balm.core.web import create_app

PW = "correct-horse-battery-9"


@pytest.fixture(params=["dev", "prod"])
def cookie_client(request, tmp_path):
    key = tmp_path / "master.key"
    key.write_bytes(secrets.token_bytes(32))
    os.chmod(key, 0o400)
    settings = Settings(env=request.param, data_dir=str(tmp_path / "data"),
                        master_key_file=str(key), public_origin="https://testserver")
    settings.validate_for_start()
    app = create_app(settings, lanes=[])
    try:
        with TestClient(app, base_url=settings.public_origin) as client:
            user = auth._create_user("cookies@example.test", "member", "Cookies", PW)
            with db.tx() as con:
                con.execute("UPDATE users SET totp_enrolled=1 WHERE id=?", (user["id"],))
            yield client, settings, user
    finally:
        db.close_all()


def new_session(user, settings):
    return sessions.create(user["id"], idle_s=settings.session_idle_s,
                           abs_s=settings.session_abs_s)


def cookie_headers(pairs, layout):
    values = [f"{name}={sid}" for name, sid in pairs]
    if layout == "one":
        return [("Cookie", "; ".join(values))]
    return [("Cookie", value) for value in values]


def response_cookies(response):
    # Do not comma-split Set-Cookie: Expires contains a comma.
    headers = response.headers.get_list("set-cookie")
    cookies = SimpleCookie()
    for header in headers:
        cookies.load(header)
    assert len(headers) == len(cookies) == len(COOKIE_NAMES)
    assert set(cookies) == set(COOKIE_NAMES)
    return cookies


def login(client, settings, user):
    headers = {"Origin": settings.public_origin}
    response = client.post("/api/auth/login", headers=headers,
                           json={"email": user["email"], "password": PW})
    assert response.status_code == 200, response.text
    response = client.post("/api/auth/totp", headers=headers, json={
        "challenge": response.json()["data"]["challenge"],
        "code": totp.totp_at(auth.get_totp_secret(user), int(time.time())),
    })
    assert response.status_code == 200, response.text
    return response


@pytest.mark.parametrize("layout", ["one", "two"])
@pytest.mark.parametrize("zombie_name", ["preferred", "legacy"])
@pytest.mark.parametrize("state", ["missing", "revoked", "idle", "absolute", "disabled"])
def test_zombie_first_authenticates_live_session(cookie_client, layout, zombie_name, state):
    client, settings, user = cookie_client
    preferred, legacy = cookie_names_for(settings)
    dead_name, live_name = (preferred, legacy) if zombie_name == "preferred" else (legacy, preferred)
    fresh = new_session(user, settings)
    zombie = new_session(user, settings)
    if state == "missing":
        zombie["id"] = "s_missing_cookie_zombie"
    elif state == "revoked":
        sessions.revoke(zombie["id"])
    elif state in ("idle", "absolute"):
        column = "last_seen" if state == "idle" else "expires_abs"
        with db.tx() as con:
            con.execute(f"UPDATE sessions SET {column}=? WHERE id=?",
                        ("2020-01-01T00:00:00+00:00", sessions.hash_sid(zombie["id"])))
    else:
        disabled = auth._create_user("disabled@example.test", "member", "Disabled", PW)
        zombie = new_session(disabled, settings)
        with db.tx() as con:
            con.execute("UPDATE users SET disabled=1 WHERE id=?", (disabled["id"],))
    headers = cookie_headers([(dead_name, zombie["id"]), (live_name, fresh["id"])], layout)
    response = client.get("/api/auth/session", headers=headers)
    if live_name not in session_cookie_names(settings):
        # production never reads the unprefixed cookie, live session or not
        assert settings.env == "prod" and live_name == DEV_COOKIE_NAME
        assert response.status_code == 401, response.text
        return
    assert response.status_code == 200, response.text
    assert response.json()["data"]["user"]["id"] == user["id"]
    assert response.json()["data"]["csrf"] == fresh["csrf"]


@pytest.mark.parametrize("layout", ["one", "two"])
@pytest.mark.parametrize("legacy_first", [False, True])
def test_two_live_sessions_prefer_deployment_name(cookie_client, layout, legacy_first):
    client, settings, user = cookie_client
    preferred, legacy = cookie_names_for(settings)
    fresh = new_session(user, settings)
    other_user = auth._create_user("other@example.test", "member", "Other", PW)
    other = new_session(other_user, settings)
    pairs = [(preferred, fresh["id"]), (legacy, other["id"])]
    if legacy_first:
        pairs.reverse()
    response = client.get("/api/auth/session", headers=cookie_headers(pairs, layout))
    assert response.status_code == 200, response.text
    assert response.json()["data"]["user"]["id"] == user["id"]
    assert response.json()["data"]["csrf"] == fresh["csrf"]


@pytest.mark.parametrize("case", ["both-dead", "unknown-name", "no-cookie"])
def test_no_valid_recognized_cookie_is_unauthorized(cookie_client, case):
    client, settings, user = cookie_client
    pairs = []
    if case == "both-dead":
        pairs = [(name, "s_missing_cookie_zombie") for name in COOKIE_NAMES]
    elif case == "unknown-name":
        pairs = [("not_balm_s", new_session(user, settings)["id"])]
    response = client.get("/api/auth/session", headers=cookie_headers(pairs, "two"))
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "auth_required"


@pytest.mark.parametrize("legacy_present", [False, True], ids=["plain-login", "migration-login"])
def test_login_sets_current_cookie_and_expires_legacy(cookie_client, legacy_present):
    client, settings, user = cookie_client
    preferred, legacy = cookie_names_for(settings)
    if legacy_present:
        client.cookies.set(legacy, "s_missing_cookie_zombie", domain="testserver.example.internal", path="/")
    response = login(client, settings, user)
    cookies = response_cookies(response)
    assert cookie_name_for(settings) == preferred
    assert cookies[preferred].value
    assert cookies[preferred]["max-age"] == str(settings.session_abs_s)
    assert bool(cookies[preferred]["secure"]) == (settings.env != "dev")
    assert cookies[legacy].value == ""
    assert cookies[legacy]["max-age"] == "0"
    assert cookies[legacy]["expires"]
    # Match the OLD cookie, not the new deployment's Secure flag. A __Host-
    # deletion without Secure is rejected by prefix-enforcing browsers.
    assert bool(cookies[legacy]["secure"]) == (legacy == COOKIE_NAME)
    for cookie in cookies.values():
        assert cookie["path"] == "/" and cookie["domain"] == ""
        assert cookie["httponly"] and cookie["samesite"].lower() == "strict"
    assert {cookie.name for cookie in client.cookies.jar} == {preferred}
    session = client.get("/api/auth/session")
    assert session.status_code == 200, session.text
    assert session.json()["data"]["csrf"] == response.json()["data"]["csrf"]
    assert session.json()["data"]["user"]["id"] == user["id"]


def test_fallback_csrf_and_logout_use_live_sid(cookie_client):
    client, settings, user = cookie_client
    preferred, legacy = cookie_names_for(settings)
    zombie, fresh = new_session(user, settings), new_session(user, settings)
    sessions.revoke(zombie["id"])
    headers = cookie_headers([(preferred, zombie["id"]), (legacy, fresh["id"])], "two")
    headers.append(("Origin", settings.public_origin))
    if settings.env != "dev":
        # no fallback outside development: the live session under the
        # unprefixed name is not read, so nothing is signed in and it stays
        assert session_cookie_names(settings) == (COOKIE_NAME,)
        response = client.post("/api/auth/logout", headers=headers + [("X-BALM-CSRF", fresh["csrf"])])
        assert response.status_code == 401, response.text
        assert client.get("/api/auth/session", headers=headers).status_code == 401
        assert sessions.get_valid(fresh["id"], idle_s=settings.session_idle_s,
                                  abs_s=settings.session_abs_s) is not None
        return
    response = client.post("/api/auth/logout", headers=headers + [("X-BALM-CSRF", zombie["csrf"])])
    assert response.status_code == 403
    assert sessions.get_valid(fresh["id"], idle_s=settings.session_idle_s,
                              abs_s=settings.session_abs_s) is not None
    response = client.post("/api/auth/logout", headers=headers + [("X-BALM-CSRF", fresh["csrf"])])
    assert response.status_code == 200, response.text
    assert sessions.get_valid(fresh["id"], idle_s=settings.session_idle_s,
                              abs_s=settings.session_abs_s) is None
    for name, cookie in response_cookies(response).items():
        assert cookie["max-age"] == "0" and cookie["path"] == "/" and cookie["domain"] == ""
        assert bool(cookie["secure"]) == (name == COOKIE_NAME)
    assert client.get("/api/auth/session", headers=headers).status_code == 401


def test_only_the_host_prefixed_cookie_is_read_outside_development():
    """Structural: every environment but dev reads exactly the `__Host-` name."""
    for env in ("prod", "test"):
        assert session_cookie_names(Settings(env=env)) == (COOKIE_NAME,)
    assert session_cookie_names(Settings(env="dev")) == (DEV_COOKIE_NAME, COOKIE_NAME)
    # both names are still cleared at sign-out and at a new sign-in, everywhere
    for env in ("prod", "test", "dev"):
        assert set(cookie_names_for(Settings(env=env))) == set(COOKIE_NAMES)


def test_a_planted_unprefixed_cookie_is_not_a_session_in_production(cookie_client):
    """What the prefix is for: a sibling host or a plain-http page can plant
    `balm_s`, never `__Host-balm_s`. Such a cookie must not sign anyone in."""
    client, settings, user = cookie_client
    live = new_session(user, settings)
    response = client.get("/api/auth/session", headers=[("Cookie", f"{DEV_COOKIE_NAME}={live['id']}")])
    assert response.status_code == (200 if settings.env == "dev" else 401)
    response = client.get("/api/auth/session", headers=[("Cookie", f"{COOKIE_NAME}={live['id']}")])
    assert response.status_code == 200
