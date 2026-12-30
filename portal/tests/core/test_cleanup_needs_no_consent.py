"""Withdrawing consent must never block cleanup (security review M4).

Deleting your own data and revoking a allow work with every consent
withdrawn. This reads every lane's route table: a DELETE route, or a route
that revokes a allow, whose handler asks for a consent fails here.

KNOWN lists the handlers that still do. It is compared exactly, so it can
only shrink (it is empty now): a new handler that asks fails at once.
"""
from __future__ import annotations

import inspect
import re

from balm.lanes import load_lanes

_ASKS = re.compile(r"consent\w*\.require\(\s*(?:rc\s*,\s*)?[\"'](\w+)[\"']")

# (lane, handler): what it still asks for. The fix is to delete that line.
KNOWN: dict = {}


def _cleanup_routes():
    for lane in load_lanes():
        for route in lane.routes:
            if route.method == "DELETE" or route.path.rstrip("/").endswith("/revoke"):
                yield lane.id, route


def test_there_are_cleanup_routes_to_check():
    found = {(lane, route.handler.__name__) for lane, route in _cleanup_routes()}
    assert len(found) >= 25
    for expected in (("careteam", "revoke_allow"), ("careteam", "delete_person"),
                     ("records", "delete_document"), ("labs", "h_report_delete"),
                     ("visit", "delete_visit"), ("meds", "delete_med"), ("trials", "unsave"),
                     ("library", "delete_item"), ("genomics", "h_file_delete")):
        assert expected in found, expected


def test_no_delete_or_revoke_route_asks_for_a_consent():
    asking = {}
    for lane, route in _cleanup_routes():
        scopes = _ASKS.findall(inspect.getsource(route.handler))
        if scopes:
            asking[(lane, route.handler.__name__)] = scopes
    new = {k: v for k, v in asking.items() if k not in KNOWN}
    assert new == {}, f"a delete or revoke route must work with every consent withdrawn: {new}"
    assert asking == KNOWN, (
        "KNOWN lists handlers that no longer ask for a consent; remove them: "
        f"{sorted(set(KNOWN) - set(asking))}")
