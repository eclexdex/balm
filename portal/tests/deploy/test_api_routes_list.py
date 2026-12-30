"""Every API route needs a session, except the listed pre-auth ones, and the probe list
in deploy/api-routes.txt is the app's real route table (security review 2026-11-10).

The list had gone stale (108 routes listed, 344 served). preflight.sh probes a deployed
server from it, so a route missing from the list was never probed."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from balm import lanes
from balm.testing import make_harness

ROOT = Path(__file__).resolve().parents[2]
PRE_AUTH = {  # answer without a session by design: sign-in steps and link look-ups
    ("POST", "/api/auth/login"), ("POST", "/api/auth/totp"), ("POST", "/api/auth/enroll/confirm"),
    ("POST", "/api/auth/invite/accept"), ("POST", "/api/auth/reset/accept"),
    ("GET", "/api/auth/invite/{token}"), ("GET", "/api/auth/reset/{token}"),
}


@pytest.fixture(scope="module")
def full_app():
    h = make_harness(lanes=lanes.load_lanes())
    try:
        yield h
    finally:
        h.close()


def served(app) -> set[tuple[str, str]]:
    out = set()
    for route in app.routes:
        path = getattr(route, "path", "")
        if not path.startswith("/api"):
            continue
        for method in getattr(route, "methods", None) or ():
            if method not in ("HEAD", "OPTIONS"):
                out.add((method, path))
    return out


def probe(h, method: str, path: str) -> int:
    url = re.sub(r"\{[^}]+\}", "1", path)
    kw = {}
    if method != "GET":
        kw["headers"] = {"Origin": "http://testserver"}
        if method in ("POST", "PUT", "PATCH"):
            kw["json"] = {}
    return h.client.request(method, url, **kw).status_code


def test_no_route_outside_the_pre_auth_set_answers_without_a_session(full_app):
    routes = served(full_app.app)
    assert len(routes) > 300
    assert PRE_AUTH <= routes, sorted(PRE_AUTH - routes)
    answered = sorted((m, p, s) for m, p in routes - PRE_AUTH
                      for s in [probe(full_app, m, p)] if s not in (401, 403))
    assert answered == []
    # the pre-auth ones refuse an empty or unknown request; none of them answers 2xx
    for method, path in sorted(PRE_AUTH):
        assert probe(full_app, method, path) in (400, 401, 404), (method, path)


def test_the_probe_list_is_the_route_table(full_app):
    listed = {}
    for line in (ROOT / "deploy" / "api-routes.txt").read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        method, url, expected = line.split(" # ")[0].split(" ")
        listed[(method, url)] = {int(x) for x in expected.split(",")}
    want = {(m, re.sub(r"\{[^}]+\}", "1", p)): (m, p) for m, p in served(full_app.app)}
    assert sorted(set(want) - set(listed)) == [], "routes served but not in deploy/api-routes.txt"
    assert sorted(set(listed) - set(want)) == [], "routes listed but no longer served"
    for key, (m, p) in want.items():
        if (m, p) in PRE_AUTH:
            assert listed[key] <= {400, 401, 404}, key
        else:
            assert listed[key] == {401, 403}, key
