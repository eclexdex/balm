"""Interview lane test fixtures (CONTRACT §11, ERRATA E11).

The harness FakeAI stands in for the local gate behind the core client:
scripted JSON replies drive the adaptive loop; `fail_next` forces
AIUnavailable so the static fallback path is tested against the real
mapping. Roles: two isolated members, one clinician, one admin.
"""
from __future__ import annotations

import pytest

from balm.lanes.interview import LANE
from balm.testing import make_harness


@pytest.fixture()
def harness():
    h = make_harness(lanes=[LANE])
    yield h
    h.close()


@pytest.fixture()
def member(harness):
    return harness.login("member")


@pytest.fixture()
def other(harness):
    return harness.login("member")


@pytest.fixture()
def clinician(harness):
    return harness.login("clinician")


@pytest.fixture()
def admin(harness):
    return harness.login("admin")


def ai_question(text="What brings you in today?", complete=False):
    """A scripted gate reply the engine's parser understands."""
    import json as _json
    return _json.dumps({"question": text, "complete": complete})
