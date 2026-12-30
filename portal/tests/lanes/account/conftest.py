"""V-ACCOUNT test fixtures: harness with the account lane, plus a stub anchor
lane whose proof route mimics the CONTRACT §8 anchor lane (subject==caller,
anchored up to a configurable seq). All data synthetic."""
from __future__ import annotations

import os
import sys

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from balm.core.audit import for_subject  # noqa: E402
from balm.core.lanes import Lane, Route  # noqa: E402
from balm.core.web import err, ok  # noqa: E402
from balm.lanes.account import LANE as ACCOUNT_LANE  # noqa: E402
from balm.testing import make_harness  # noqa: E402


class StubAnchorProof:
    """GET proof/{seq}: serves an inclusion proof only when the event's
    subject is the caller AND seq <= anchored_up_to (else 404), exactly like
    the anchor lane's contract."""

    def __init__(self):
        self.anchored_up_to = 10**9
        self.calls: list[dict] = []

    def __call__(self, rc):
        seq = int(rc.path.get("seq", "0"))
        self.calls.append({"seq": seq, "caller": rc.user.id})
        rows = for_subject(rc.user.id, limit=1, before_seq=seq + 1)
        if not rows or rows[0]["seq"] != seq:
            return err("not_found", 404, "not yours")
        if seq > self.anchored_up_to:
            return err("not_found", 404, "not anchored")
        return ok({
            "seq": seq,
            "audit_hash": "ab" * 32,
            "leaf_index": 0, "tree_size": 2,
            "root": "cd" * 32,
            "path": ["ef" * 32, "0f" * 32],
            "anchor": {"id": 1, "txid": "ff" * 32, "mode": "prepare",
                       "status": "prepared"},
        })


def make_stub_anchor_lane() -> tuple[Lane, StubAnchorProof]:
    handler = StubAnchorProof()
    lane = Lane(
        id="anchor",
        title="Anchor (stub)",
        card=None,
        routes=[Route("GET", "proof/{seq}", handler, role="member")],
        migrations=[],
        jobs={},
    )
    return lane, handler


@pytest.fixture()
def harness():
    h = make_harness(lanes=[ACCOUNT_LANE])
    try:
        yield h
    finally:
        h.close()


@pytest.fixture()
def harness_anchor():
    stub_lane, handler = make_stub_anchor_lane()
    h = make_harness(lanes=[ACCOUNT_LANE, stub_lane])
    try:
        h.stub = handler
        yield h
    finally:
        h.close()
