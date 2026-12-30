"""Home cards API §6: tiles, layout, offered kinds, 2s timeout isolation."""
from __future__ import annotations

from util_lane import make_test_lane


def _h(**kw):
    from balm.testing import make_harness

    h = make_harness(lanes=[make_test_lane(**kw)])
    return h


def test_cards_shape_and_rows(harness_lane):
    u = harness_lane.login("member")
    r = u.get("/api/home/cards")
    assert r.status_code == 200, r.text
    cards = r.json()["data"]["cards"]
    assert len(cards) == 1
    tile = cards[0]
    assert tile["kind"] == "dummy"
    assert tile["href"] == "/app/dummy"
    assert tile["title"] == "Dummy card"
    assert tile["error"] is None
    assert tile["rows"] and len(tile["rows"]) <= 6
    assert tile["badge"] == {"text": "pass", "tone": "pass"}
    assert tile["source"] == "dummy-db" and tile["as_of"]
    assert tile["stale"] is False


def test_slow_card_yields_unavailable_not_broken_page():
    h = _h(slow_card=True)
    try:
        u = h.login("member")
        r = u.get("/api/home/cards")
        assert r.status_code == 200  # page still renders
        tile = r.json()["data"]["cards"][0]
        assert tile["error"] == "unavailable"
        assert tile["rows"] == []
        assert "badge" not in tile
    finally:
        h.close()


def test_crashing_card_yields_unavailable():
    h = _h(crash_card=True)
    try:
        u = h.login("member")
        r = u.get("/api/home/cards")
        assert r.status_code == 200
        assert r.json()["data"]["cards"][0]["error"] == "unavailable"
    finally:
        h.close()


def test_catalog_and_layout(harness_lane):
    h = harness_lane
    u = h.login("member")
    r = u.get("/api/home/catalog")
    assert r.json()["data"]["offered"] == ["dummy"]
    titles = r.json()["data"]["titles"]
    assert set(titles) == {"dummy"} and titles["dummy"].strip()
    # layout must only use offered kinds
    r = u.put("/api/home/layout", json={"kinds": ["imaging"]})
    assert r.status_code == 400
    # a kind not installed is not offered
    r = u.put("/api/home/layout", json={"kinds": ["not-a-lane"]})
    assert r.status_code == 400
    r = u.put("/api/home/layout", json={"kinds": ["dummy"]})
    assert r.status_code == 200
    r = u.get("/api/home/cards")
    assert [c["kind"] for c in r.json()["data"]["cards"]] == ["dummy"]


def test_layout_max_24(harness_lane):
    u = harness_lane.login("member")
    kinds = ["dummy"] * 25
    r = u.put("/api/home/layout", json={"kinds": kinds})
    assert r.status_code == 400


def test_admin_offered_cards(harness_lane):
    h = harness_lane
    admin = h.login("admin")
    u = h.login("member")
    r = admin.put("/api/admin/cards", json={"offered": ["dummy"]})
    assert r.status_code == 200
    r = admin.get("/api/admin/cards")
    assert r.json()["data"]["offered"] == ["dummy"]
    # member sees only offered kinds in default layout
    r = u.get("/api/home/cards")
    assert [c["kind"] for c in r.json()["data"]["cards"]] == ["dummy"]
    # unknown kind rejected
    r = admin.put("/api/admin/cards", json={"offered": ["ghost"]})
    assert r.status_code == 400


def test_cards_require_auth(harness_lane):
    r = harness_lane.client.get("/api/home/cards")
    assert r.status_code == 401
