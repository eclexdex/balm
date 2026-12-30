"""Ask lane fixtures (CONTRACT §11). `harness` runs Ask next to the cards it
reads; `solo` runs the lane by itself, so every other card is "not on this
server". Data and helpers live in ask_synth.py."""
from __future__ import annotations

import pytest

from balm.testing import make_harness

from ask_synth import LANE, LANES


@pytest.fixture()
def harness():
    h = make_harness(lanes=list(LANES))
    yield h
    h.close()


@pytest.fixture()
def solo():
    h = make_harness(lanes=[LANE])
    yield h
    h.close()


@pytest.fixture()
def member(harness):
    return harness.login("member")


@pytest.fixture()
def other(harness):
    return harness.login("member")
