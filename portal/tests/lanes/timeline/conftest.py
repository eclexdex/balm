"""Timeline lane fixtures: real app through make_harness with the lane wired.

`emit` is a fixture (not an import) so test module names stay unique even
when other lanes ship same-named helpers in their own test dirs.
"""
from __future__ import annotations

import pytest

from balm.core import timeline as core_timeline
from balm.lanes.timeline import LANE
from balm.testing import make_harness


@pytest.fixture()
def harness():
    h = make_harness(lanes=[LANE])
    yield h
    h.close()


@pytest.fixture()
def emit():
    """Callable(uid, **overrides) -> event id; every value is synthetic."""

    def _emit(uid: str, **kw) -> str:
        params = dict(
            card="labs",
            kind="panel",
            occurred_at="2026-11-01",
            title="Synthetic metabolic panel",
            ref_type="study",
            ref_id="syn-1",
        )
        params.update(kw)
        return core_timeline.emit(uid, **params)

    return _emit
