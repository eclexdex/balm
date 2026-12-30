"""Trials lane test fixtures (CONTRACT §11, E11).

The harness loads the lane alone; the catalog is ingested through the ONE
admin ingest route from the real public sample (reference/trials-sample
.json — public ClinicalTrials.gov rows, synthetic-safe to store).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from balm.lanes.trials import LANE
from balm.testing import make_harness

ALPHA = Path(__file__).resolve().parents[3]
SAMPLE = ALPHA / "reference" / "trials-sample.json"


def sample_rows() -> list[dict]:
    return json.loads(SAMPLE.read_text(encoding="utf-8"))


def load_catalog(client) -> dict:
    r = client.post("/api/trials/catalog",
                    json={"trials": sample_rows(),
                          "source": "ClinicalTrials.gov VA sample (dev)"})
    assert r.status_code == 200, r.text
    return r.json()["data"]


@pytest.fixture()
def harness():
    h = make_harness(lanes=[LANE])
    yield h
    h.close()


@pytest.fixture()
def admin(harness):
    return harness.login("admin")


@pytest.fixture()
def member(harness):
    return harness.login("member")


@pytest.fixture()
def other(harness):
    return harness.login("member")


@pytest.fixture()
def loaded(harness, admin):
    """Catalog ingested through the admin route (the one ingest path)."""
    return load_catalog(admin)
