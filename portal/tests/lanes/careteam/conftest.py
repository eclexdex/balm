"""Careteam lane test fixtures (CONTRACT §11)."""
from __future__ import annotations

import pytest

from balm.core import jobs
from balm.lanes.careteam import LANE, routes
from balm.testing import make_harness


@pytest.fixture()
def harness(monkeypatch):
    h = make_harness(lanes=[LANE])
    # This harness is the careteam lane ALONE: no proof lane. The lane finds the
    # proof lane by submitting its job kind, and job handlers are process-wide:
    # they stay registered after the app that brought them has gone (any earlier
    # test that built the full registry). Without this line the "no proof lane"
    # tests passed alone and failed in the full run, depending on what ran first.
    monkeypatch.delitem(jobs._HANDLERS, routes.PROOF_JOB_KIND, raising=False)
    yield h
    h.close()


@pytest.fixture()
def member(harness):
    return harness.login("member")


@pytest.fixture()
def other(harness):
    return harness.login("member")


@pytest.fixture()
def admin(harness):
    return harness.login("admin")
