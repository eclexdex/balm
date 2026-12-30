"""tests.lanes.labs.conftest — shared fixtures (harness, corpus, scripted AI)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from balm.testing import make_harness  # noqa: E402

from . import corpus  # noqa: E402


@pytest.fixture(scope="module")
def harness():
    from balm.lanes.labs import LANE
    h = make_harness(lanes=[LANE])
    yield h
    h.close()


@pytest.fixture(scope="module")
def member(harness):
    return harness.login("member")


@pytest.fixture(scope="module")
def other(harness):
    return harness.login("member")


@pytest.fixture(scope="module")
def key():
    corpus.verify_seal()  # refuse to score against an unsealed key
    return json.loads(corpus.KEY_PATH.read_text())


@pytest.fixture(scope="module")
def corpus_dir():
    return corpus.CORPUS_DIR


def model_script_from_gold(rows: list[dict], *, perturb: dict | None = None,
                           drop: set | None = None) -> list[dict]:
    """Build the FakeAI chat script for voter B from the SEALED gold rows.

    perturb: {group: new_value} — a realistic model misread (must surface as
    voter_disagreement, never silent acceptance).
    drop: {groups} — rows the model voter missed (single_voter -> needs_confirm).
    """
    perturb = perturb or {}
    drop = drop or set()
    out = []
    for r in rows:
        if r["group"] in drop:
            continue
        value = perturb.get(r["group"], r["value"])
        value = str(value)
        if r.get("cmp") and not value[:1] in ("<", ">", "≤", "≥"):
            value = r["cmp"] + value
        out.append({
            "name": r["name"], "value": str(value),
            "unit": r["unit"] or None,
            "reference_range": (f"{r['low']}-{r['high']}" if r["low"] is not None
                                else r.get("range_text")),
            "flag": r["flag"] or None,
            "panel": None, "collected": r.get("collected"),
            "note": None})
    return out


def vision_script_from_gold(rows: list[dict]) -> str:
    return json.dumps(model_script_from_gold(rows))


def wait_job(member_client, job_id: str, timeout_s: float = 15.0) -> dict:
    import time
    deadline = time.time() + timeout_s
    last = None
    while time.time() < deadline:
        r = member_client.get(f"/api/labs/jobs/{job_id}")
        assert r.status_code == 200, r.text
        last = r.json()["data"]
        if last["status"] in ("done", "failed"):
            return last
        time.sleep(0.05)
    return last
