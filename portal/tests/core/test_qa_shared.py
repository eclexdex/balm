"""Shared fixes from the 2026-11-09 card QA pass (core side).

1. /static and the shell pages are revalidated on every use (`Cache-Control:
   no-cache` + ETag / Last-Modified + 304), so a release never leaves a browser
   running the previous release's JS.
2. A wrong current password or code on an Account action is 403
   `reauth_failed`, never 401: the session is still good, so the browser must
   stay on the page. A session that really ended is still 401 `auth_required`.
3. The request context knows the person's calendar day from the browser's
   time zone (header X-BALM-TZ, known zone names only, UTC otherwise), and the
   lanes named by QA use it instead of the UTC day.
4. An unknown address answers in plain words with a way back.
5. The sessions list marks the session making the request.
"""
from __future__ import annotations

import os
import time
from datetime import datetime, timedelta, timezone

import pytest

from balm.core import auth as auth_mod
from balm.core import sessions, totp as totp_mod
from balm.core import web as web_mod
from balm.core.lanes import CardSpec, Lane, Route
from balm.core.web import ok
from balm.testing import make_harness

PW = "correct-horse-battery-9"


# ------------------------------------------------------------ 1. static cache
def test_static_files_are_revalidated_not_cached_blind(harness):
    c = harness.client
    r = c.get("/static/kit/balm.js")
    assert r.status_code == 200
    assert r.headers["Cache-Control"] == "no-cache"
    etag, modified = r.headers["ETag"], r.headers["Last-Modified"]
    assert etag and modified and len(r.content) > 1000

    # the browser asks again with its validator and gets an empty 304
    again = c.get("/static/kit/balm.js", headers={"If-None-Match": etag})
    assert again.status_code == 304
    assert again.content == b""
    assert again.headers["Cache-Control"] == "no-cache"
    assert again.headers["ETag"] == etag
    by_date = c.get("/static/kit/balm.js", headers={"If-Modified-Since": modified})
    assert by_date.status_code == 304 and by_date.content == b""

    # a stale validator (the file changed in a release) gets the new file
    stale = c.get("/static/kit/balm.js", headers={"If-None-Match": '"0000"'})
    assert stale.status_code == 200 and stale.content == r.content
    old = c.get("/static/kit/balm.js",
                headers={"If-Modified-Since": "Mon, 01 Jan 2001 00:00:00 GMT"})
    assert old.status_code == 200

    # every kind of asset, and HEAD
    for path in ("/static/kit/balm.css", "/static/kit/v4.css", "/static/shell/app.js",
                 "/static/shell/home.js", "/static/kit/mark.svg"):
        resp = c.get(path)
        assert resp.status_code == 200, path
        assert resp.headers["Cache-Control"] == "no-cache", path
        assert resp.headers.get("ETag"), path
    head = c.head("/static/kit/balm.js")
    assert head.status_code == 200 and head.headers["Cache-Control"] == "no-cache"


def test_a_changed_static_file_gets_a_new_validator(harness, tmp_path, monkeypatch):
    """What a release does: the file changes, so the old ETag no longer matches."""
    static = tmp_path / "static"
    (static / "kit").mkdir(parents=True)
    f = static / "kit" / "probe.js"
    f.write_text("export const v = 1;\n")
    old_time = time.time() - 3600
    os.utime(f, (old_time, old_time))
    app = web_mod.RevalidatedStaticFiles(directory=str(static))
    from starlette.testclient import TestClient

    c = TestClient(app)  # a bare static app has no lifespan to run
    first = c.get("/kit/probe.js")
    assert first.status_code == 200 and first.headers["Cache-Control"] == "no-cache"
    assert c.get("/kit/probe.js", headers={"If-None-Match": first.headers["ETag"]}).status_code == 304
    f.write_text("export const v = 2; // released\n")
    second = c.get("/kit/probe.js", headers={
        "If-None-Match": first.headers["ETag"],
        "If-Modified-Since": first.headers["Last-Modified"]})
    assert second.status_code == 200
    assert "v = 2" in second.text
    assert second.headers["ETag"] != first.headers["ETag"]


def test_shell_pages_are_revalidated_and_api_is_still_no_store(lane_harness):
    c = lane_harness.client
    for path in ("/home", "/login", "/app/dummy", "/admin", "/invite/sometoken"):
        r = c.get(path)
        assert r.status_code == 200, path
        assert r.headers["Cache-Control"] == "no-cache", path
        assert "default-src 'self'" in r.headers["Content-Security-Policy"]
        again = c.get(path, headers={"If-None-Match": r.headers["ETag"]})
        assert again.status_code == 304 and again.content == b"", path
        assert "default-src 'self'" in again.headers["Content-Security-Policy"]
    u = lane_harness.login("member")
    assert u.get("/api/auth/session").headers["Cache-Control"] == "no-store"


# --------------------------------------------------------------- 4. 404 page
def test_unknown_address_is_plain_words_with_a_way_back(harness):
    c = harness.client
    r = c.get("/nowhere", headers={"Accept": "text/html,application/xhtml+xml"})
    assert r.status_code == 404
    assert "text/html" in r.headers["Content-Type"]
    body = r.text
    assert "We could not find that page" in body
    assert 'href="/"' in body and "Go to your home page" in body
    assert "Nothing has happened to your records" in body
    assert "<title>BALM — Page not found</title>" in body
    # CSP: no inline script or style, and the page uses the kit stylesheets
    assert "<script" not in body and "style=" not in body and "onclick" not in body
    assert body.index("/static/kit/v4.css") < body.index("/static/kit/balm.css")
    assert "default-src 'self'" in r.headers["Content-Security-Policy"]
    for deep in ("/app/visit/123", "/home/x", "/invite"):
        assert "We could not find that page" in c.get(deep, headers={"Accept": "text/html"}).text, deep

    # machines keep their short answers
    plain = c.get("/nowhere")
    assert plain.status_code == 404 and plain.text == "Not Found"
    asset = c.get("/static/lanes/nope/page.js", headers={"Accept": "text/html"})
    assert asset.status_code == 404 and asset.text == "Not Found"
    api = c.get("/api/nope", headers={"Accept": "text/html"})
    assert api.status_code == 404 and api.json()["error"]["code"] == "not_found"


# ------------------------------------------------------------- 2. re-auth
def _enrolled(h, email):
    """A member with a real second factor (harness.login marks them enrolled)."""
    u = h.login("member", email=email)
    row = auth_mod.user_by_email(email)
    return u, auth_mod.get_totp_secret(row)


def _bad_code(secret):
    good = {totp_mod.totp_at(secret, int(time.time()) + d) for d in (-60, -30, 0, 30, 60)}
    return next(c for c in ("000000", "111111", "222222", "333333", "444444", "555555") if c not in good)


def test_wrong_password_or_code_on_account_is_403_reauth_failed_and_keeps_the_session(harness):
    h = harness
    u, secret = _enrolled(h, "reauth@example.test")
    bad = _bad_code(secret)
    attempts = [
        ("/api/account/password", {"current_password": "wrong-password-99", "new_password": "new-battery-staple-77"}, "password"),
        ("/api/account/totp/re-enroll", {"password": "wrong-password-99", "code": bad}, "password"),
        ("/api/account/totp/re-enroll", {"password": PW, "code": bad}, "code"),
        ("/api/account/recovery/regenerate", {"password": "wrong-password-99"}, "password"),
        ("/api/account/delete", {"password": "wrong-password-99", "code": bad}, "password"),
        ("/api/account/delete", {"password": PW, "code": bad}, "code"),
    ]
    for n, (path, body, which) in enumerate(attempts):
        if n == 3:
            # Five wrong answers in 15 minutes pause the re-check (429
            # reauth_locked, tests/core/test_reauth_limit.py), and this test
            # makes six. A correct answer in between clears the count, so
            # every one of the six is still answered as a wrong answer.
            # (New recovery codes need a code as well, ERRATA E41.)
            spare = auth_mod.issue_recovery_codes(u.user["id"])[0]
            r = u.post("/api/account/recovery/regenerate", json={"password": PW, "code": spare})
            assert r.status_code == 200, r.text
        r = u.post(path, json=body)
        assert r.status_code == 403, (path, r.status_code, r.text)
        err = r.json()["error"]
        assert err["code"] == "reauth_failed", path
        # plain words; the page shows them as they are
        assert "Nothing was changed" in err["message"], path
        assert ("password" in err["message"].lower()) == (which == "password"), path
        assert ("code" in err["message"].lower()) == (which == "code"), path
        for jargon in ("totp", "invalid", "incorrect", "auth"):
            assert jargon not in err["message"].lower(), (path, err["message"])
        # the session is untouched: the browser stays where it is
        s = u.get("/api/auth/session")
        assert s.status_code == 200, path
    # nothing was changed: the old password still signs in, the account lives
    r = h.client.post("/api/auth/login", json={"email": "reauth@example.test", "password": PW},
                      headers={"Origin": h.settings.public_origin})
    assert r.status_code == 200
    # and the right password (with a right code) still works on the same screen
    r = u.post("/api/account/recovery/regenerate",
               json={"password": PW, "code": auth_mod.issue_recovery_codes(u.user["id"])[0]})
    assert r.status_code == 200 and len(r.json()["data"]["recovery_codes"]) == 10


def test_a_session_that_really_ended_is_still_401_auth_required(harness):
    h = harness
    u, _secret = _enrolled(h, "expired@example.test")
    sessions.revoke(u.sid)
    r = u.post("/api/account/password",
               json={"current_password": PW, "new_password": "new-battery-staple-77"})
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "auth_required"
    assert u.get("/api/auth/session").status_code == 401
    # no cookie at all
    r = h.client.post("/api/account/recovery/regenerate", json={"password": PW},
                      headers={"Origin": h.settings.public_origin})
    assert r.status_code == 401 and r.json()["error"]["code"] == "auth_required"
    # sign-in itself still answers 401 for bad credentials (the sign-in page stays put)
    r = h.client.post("/api/auth/login", json={"email": "expired@example.test", "password": "wrong-password-99"},
                      headers={"Origin": h.settings.public_origin})
    assert r.status_code == 401


def test_reauth_failed_is_a_distinct_error_class():
    e = web_mod.ReauthFailed("x")
    assert (e.code, e.status) == ("reauth_failed", 403)
    assert isinstance(e, web_mod.ApiError) and not isinstance(e, web_mod.AuthRequired)


# ----------------------------------------------------- 5. "this device" flag
def test_sessions_list_marks_the_session_making_the_request(harness):
    h = harness
    here = h.login("member", email="devices@example.test")
    there = h.login("member", email="devices@example.test")
    assert here.sid != there.sid
    for client in (here, there):
        items = client.get("/api/account/sessions").json()["data"]["sessions"]
        assert len(items) == 2
        current = [s for s in items if s["current"]]
        assert len(current) == 1
        assert current[0]["id"] == sessions.hash_sid(client.sid)[:12] + "…"
        assert all(isinstance(s["current"], bool) for s in items)


# ------------------------------------------------------- 3. the person's day
def test_clean_tz_accepts_known_zone_names_only():
    for good in ("America/New_York", "Europe/Paris", "Asia/Kolkata", "Pacific/Kiritimati",
                 "America/Argentina/Buenos_Aires", "Etc/GMT+5", "UTC"):
        assert web_mod.clean_tz(good) == good
    assert web_mod.clean_tz("  America/New_York ") == "America/New_York"
    for bad in (None, 7, b"America/New_York", "", "Mars/Olympus", "america/new_york", "../../etc/passwd",
                "/etc/localtime", "America/New_York\r\nX-Evil: 1", "America/New York", "A" * 65,
                "America/New_York; DROP", "posix/America/New_York/x/y", "<script>"):
        assert web_mod.clean_tz(bad) == "UTC", bad


def test_local_today_is_the_calendar_day_in_that_zone():
    evening_utc = datetime(2026, 11, 10, 1, 30, tzinfo=timezone.utc)  # 20:30 on Nov 9 in New York
    assert web_mod.local_today("America/New_York", now=evening_utc) == "2026-11-09"
    assert web_mod.local_today("UTC", now=evening_utc) == "2026-11-10"
    assert web_mod.local_today("Asia/Tokyo", now=evening_utc) == "2026-11-10"
    assert web_mod.local_today("Pacific/Kiritimati", now=datetime(2026, 11, 10, 11, 0, tzinfo=timezone.utc)) == "2026-11-11"
    # unknown or malformed zone: the UTC day, never an error
    for bad in ("Mars/Olympus", "", None, "../x"):
        assert web_mod.local_today(bad, now=evening_utc) == "2026-11-10"
    # daylight saving is the zone database's business, not a fixed offset
    assert web_mod.local_today("America/New_York", now=datetime(2026, 7, 1, 3, 30, tzinfo=timezone.utc)) == "2026-06-30"
    assert web_mod.local_today("America/New_York", now=datetime(2026, 7, 1, 4, 30, tzinfo=timezone.utc)) == "2026-07-01"
    assert len(web_mod.local_today()) == 10


def _far_zone():
    """A zone whose calendar day differs from the UTC day right now, whenever
    the tests run: UTC+14 once it is 10:00 UTC, UTC-11 before that."""
    now = datetime.now(timezone.utc)
    if now.hour >= 10:
        return "Pacific/Kiritimati", (now + timedelta(hours=14)).date().isoformat()
    return "Pacific/Pago_Pago", (now - timedelta(hours=11)).date().isoformat()


def _echo_day(rc):
    return ok({"tz": rc.tz, "today": rc.local_today(), "for": web_mod.today_for(rc)})


def _day_summary(rc):
    return {"rows": [{"label": "Zone", "value": rc.tz}, {"label": "Today", "value": rc.local_today()}],
            "source": "day probe", "as_of": "2026-11-07T01:02:03+00:00"}


def _day_lane():
    return Lane(id="dayprobe", title="Day probe",
                card=CardSpec(kind="dayprobe", title="Day probe", summary=_day_summary),
                routes=[Route("GET", "day", _echo_day), Route("POST", "day", _echo_day)])


def test_request_context_reads_the_browser_zone_and_falls_back_to_utc():
    h = make_harness(lanes=[_day_lane()])
    try:
        u = h.login("member")
        zone, local_day = _far_zone()
        utc_day = datetime.now(timezone.utc).date().isoformat()
        assert local_day != utc_day

        d = u.get("/api/dayprobe/day", headers={"X-BALM-TZ": zone}).json()["data"]
        assert d == {"tz": zone, "today": local_day, "for": local_day}
        d = u.post("/api/dayprobe/day", json={}, headers={"X-BALM-TZ": zone}).json()["data"]
        assert d["today"] == local_day

        for header in (None, "", "Mars/Olympus", "../../etc/passwd", "America/New York", "x" * 300):
            headers = {} if header is None else {"X-BALM-TZ": header}
            d = u.get("/api/dayprobe/day", headers=headers).json()["data"]
            assert d["tz"] == "UTC", header
            assert d["today"] in (utc_day, datetime.now(timezone.utc).date().isoformat()), header

        # home tiles are built without a request: the caller's zone is handed over
        cards = u.get("/api/home/cards", headers={"X-BALM-TZ": zone}).json()["data"]["cards"]
        rows = {r["label"]: r["value"] for r in cards[0]["rows"]}
        assert rows == {"Zone": zone, "Today": local_day}
        cards = u.get("/api/home/cards").json()["data"]["cards"]
        assert {r["label"]: r["value"] for r in cards[0]["rows"]}["Zone"] == "UTC"
    finally:
        h.close()


def test_today_for_handles_contexts_without_a_zone():
    class Bare:  # a duck-typed rc from a job or an older test
        pass

    assert web_mod.today_for(Bare()) == datetime.now(timezone.utc).date().isoformat()
    assert web_mod.today_for(None) == datetime.now(timezone.utc).date().isoformat()
    rc = web_mod.RequestContext(None, settings=None, app=None, tz="Pacific/Kiritimati")
    assert rc.tz == "Pacific/Kiritimati"
    assert web_mod.today_for(rc) == web_mod.local_today("Pacific/Kiritimati")
    assert web_mod.RequestContext(None, settings=None, app=None).tz == "UTC"
    assert web_mod.RequestContext(None, settings=None, app=None, tz="nope").tz == "UTC"


# --------------------------------------- 3b. the lanes named by the QA lists
def test_meds_taken_today_counts_the_persons_day_on_the_home_tile_and_page_head():
    from balm.lanes.meds import LANE as MEDS

    h = make_harness(lanes=[MEDS])
    try:
        u = h.login("member")
        zone, local_day = _far_zone()
        later = (datetime.now(timezone.utc) + timedelta(days=45)).date().isoformat()
        r = u.post("/api/meds/meds", json={"name": "Test Medicine", "dose": "10 mg", "route": "oral",
                                           "schedule": "mornings", "start_day": "2026-01-05", "end_day": later})
        assert r.status_code == 200, r.text
        med = r.json()["data"]["med"]
        # the page records "taken" under the person's own day
        r = u.post(f"/api/meds/meds/{med['id']}/checkin", json={"day": local_day})
        assert r.status_code == 200, r.text

        def taken(headers):
            cards = u.get("/api/home/cards", headers=headers).json()["data"]["cards"]
            rows = {row["label"]: row["value"] for row in cards[0]["rows"]}
            return rows["Taken today"]

        assert taken({"X-BALM-TZ": zone}) == "1"   # their day
        assert taken({}) == "0"                     # the UTC day is a different date right now
        head = u.get("/api/meds/summary", headers={"X-BALM-TZ": zone}).json()["data"]
        assert head["today"] == local_day and head["taken_today"] == 1
        assert u.get("/api/meds/summary").json()["data"]["taken_today"] == 0
    finally:
        h.close()


def test_watch_overdue_turns_over_at_the_persons_midnight():
    from balm.lanes.watch import LANE as WATCH

    h = make_harness(lanes=[WATCH])
    try:
        u = h.login("member")
        zone, local_day = _far_zone()
        utc_day = datetime.now(timezone.utc).date().isoformat()
        due = min(utc_day, local_day)             # due on the earlier of the two days
        anchor = (datetime.fromisoformat(due) - timedelta(days=1)).date().isoformat()
        r = u.post("/api/watch/items", json={"title": "Test check", "category": "lab", "cadence_n": 1,
                                             "cadence_unit": "d", "anchor_date": anchor,
                                             "artifact_ref": None, "note": ""})
        assert r.status_code == 200, r.text
        assert r.json()["data"]["item"]["next_due"] == due

        def overdue(headers):
            return u.get("/api/watch/summary", headers=headers).json()["data"]["overdue"]

        with_zone, without = overdue({"X-BALM-TZ": zone}), overdue({})
        # overdue means the due day is before today: true on the later day only
        assert with_zone == (1 if due < local_day else 0)
        assert without == (1 if due < utc_day else 0)
        assert with_zone != without
        board = u.get("/api/watch/board", headers={"X-BALM-TZ": zone}).json()["data"]
        assert board["today"] == local_day
        # the home tile agrees with the board
        cards = u.get("/api/home/cards", headers={"X-BALM-TZ": zone}).json()["data"]["cards"]
        rows = {row["label"]: row["value"] for row in cards[0]["rows"]}
        assert rows["Overdue"] == str(with_zone)
    finally:
        h.close()


def test_labs_confirm_without_a_collection_date_lands_on_the_persons_day(monkeypatch):
    """labs/routes.py::h_confirm emits its timeline event on fact.collected or
    the person's day (it used the UTC day)."""
    from balm.lanes.labs import routes as labs_routes

    src = open(labs_routes.__file__, encoding="utf-8").read()
    assert "occurred_at=fact.collected or today_for(rc)" in src
    assert "occurred_at=fact.collected or db_mod.now_iso()[:10]" not in src
    assert labs_routes.today_for is web_mod.today_for
