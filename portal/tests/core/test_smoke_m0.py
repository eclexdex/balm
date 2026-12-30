"""M0 smoke: a dummy lane's GET and POST routes work through the harness."""
from __future__ import annotations

from balm.core.lanes import CardSpec, Lane, Route
from balm.testing import make_harness


def make_dummy_lane():
    def ping(rc):
        return {"pong": True, "user": rc.user.id}

    def echo(rc):
        body = rc.json()
        return {"echo": body.get("msg"), "len": len(str(body.get("msg", "")))}

    def summary(rc):
        return {
            "rows": [{"label": "Things", "value": "3"}],
            "source": "dummy",
            "as_of": "2026-11-07T00:00:00+00:00",
            "stale": False,
        }

    return Lane(
        id="dummy",
        title="Dummy",
        card=CardSpec(kind="dummy", title="Dummy card", summary=summary),
        routes=[
            Route("GET", "ping", ping),
            Route("POST", "echo", echo),
        ],
    )


def test_dummy_lane_get_and_post_through_harness():
    h = make_harness(lanes=[make_dummy_lane()])
    try:
        u = h.login("member")

        r = u.get("/api/dummy/ping")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ok"] is True
        assert body["data"]["pong"] is True
        assert body["data"]["user"] == u.user["id"]

        r = u.post("/api/dummy/echo", json={"msg": "hello-m0"})
        assert r.status_code == 200, r.text
        assert r.json()["data"]["echo"] == "hello-m0"

        # unauthenticated is rejected
        r = h.client.get("/api/dummy/ping")
        assert r.status_code == 401
        assert r.json()["error"]["code"] == "auth_required"
    finally:
        h.close()
