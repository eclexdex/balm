"""V-SWARM fixtures (CONTRACT §11). Helpers: swarm.swarmhelpers."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from balm.lanes.swarm import LANE
from balm.testing import make_harness

sys.path.insert(0, str(Path(__file__).parent))
from swarmhelpers import content_lanes  # noqa: E402


@pytest.fixture

def harness():
    # the stand-in lanes give the seeded records something to read: a run over
    # records with nothing behind them fails instead of answering from titles
    h = make_harness(lanes=[LANE, *content_lanes()])
    yield h
    h.close()


@pytest.fixture
def bare_harness():
    """The swarm lane alone: no lane stands behind any record."""
    h = make_harness(lanes=[LANE])
    yield h
    h.close()
