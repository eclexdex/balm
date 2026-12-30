"""Bug hunt of 24 November 2026, group careteam-proof (ERRATA E41): the admin
anchor list answers a limit that is not a number with 400, never 500.
Synthetic data only."""
import pytest

balm_testing = pytest.importorskip("balm.testing", reason="core harness required")


@pytest.fixture(scope="module")
def harness():
    from balm.lanes.anchor import LANE
    from balm.testing import make_harness

    h = make_harness(lanes=[LANE])
    yield h
    h.close()


@pytest.mark.parametrize("limit", ["abc", "1e3", "%00", "é", "null", "[]", "2.5", "0", "501"])
def test_a_limit_that_is_not_a_count_is_a_400(harness, limit):
    r = harness.admin().get(f"/api/anchor/anchors?limit={limit}")
    assert r.status_code == 400, (limit, r.status_code, r.text)
    assert r.json()["error"]["code"] == "bad_request"


@pytest.mark.parametrize("limit", ["", "1", "500"])
def test_a_usable_limit_still_lists(harness, limit):
    r = harness.admin().get(f"/api/anchor/anchors?limit={limit}")
    assert r.status_code == 200, r.text
    assert isinstance(r.json()["data"]["anchors"], list)
