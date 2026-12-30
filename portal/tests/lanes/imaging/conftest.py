"""Shared fixtures for the imaging lane tests (synthetic DICOM only).

NOTE: the harness is SESSION-scoped on purpose. balm.core.db.register_migrations
appends lane steps on every create_app call, so a second make_harness in the
same process double-applies version 1 and explodes ("table imaging_studies
already exists"). Patch request filed with CORE; until then one harness per
process, and per-test isolation comes from per-test users (unique emails).
"""
from __future__ import annotations
import sys as _orch_sys; _orch_sys.modules.setdefault("imaging_conftest", _orch_sys.modules[__name__])  # ORCH alias (whole-tree collection fix)

import time

import pytest

from balm.lanes.imaging import LANE
from balm.lanes.meds import LANE as MEDS
from balm.lanes.records import LANE as RECORDS
from balm.lanes.visit import LANE as VISIT
from balm.testing import make_harness

import imaging_synthetic as synth


@pytest.fixture(scope="session")
def harness():
    # ERRATA E18: the connected AI read takes the person's history from their
    # other cards (through each lane's export hook), so the harness carries them.
    h = make_harness(lanes=[LANE, RECORDS, MEDS, VISIT])
    yield h
    h.close()


@pytest.fixture(autouse=True)
def _clean_fake_ai(request):
    """The harness is shared by the session: no test inherits another's
    scripted replies, pending failure or recorded calls."""
    if "harness" not in request.fixturenames:
        return
    fake = request.getfixturevalue("harness").fake_ai
    fake.script.clear()
    fake.calls.clear()
    fake.fail_next = False


@pytest.fixture()
def sent(harness, monkeypatch):
    """What each vision call was handed, in order:
    [{purpose, prompt, pictures: [(caption, png bytes)], stage}] — `stage` is
    the progress stage the running read job had reported when it made the call."""
    from balm.core import db as db_mod

    seen: list[dict] = []
    real = harness.fake_ai.vision

    def vision(png, prompt, **kw):
        items = [png] if isinstance(png, (bytes, bytearray)) else list(png)
        row = db_mod.get_db().execute(
            "SELECT progress_stage FROM jobs WHERE status='running' AND kind='imaging.read'"
            " ORDER BY updated DESC LIMIT 1").fetchone()
        seen.append({"purpose": kw.get("purpose"), "prompt": prompt,
                     "pictures": [it if isinstance(it, tuple) else ("", it) for it in items],
                     "stage": row["progress_stage"] if row else None})
        return real(png, prompt, **kw)

    monkeypatch.setattr(harness.fake_ai, "vision", vision)
    return seen


@pytest.fixture()
def ac(harness):
    """A fresh member (own account, own consents) per test."""
    return harness.login("member")


def wait_job(ac, job_id: str, timeout: float = 30.0) -> dict:
    """Poll the lane job route until done/failed; returns the job dict."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        r = ac.get(f"/api/imaging/jobs/{job_id}")
        assert r.status_code == 200, r.text
        job = r.json()["data"]
        if job["status"] in ("done", "failed"):
            return job
        time.sleep(0.1)
    raise AssertionError(f"job {job_id} did not finish in {timeout}s")


def upload_files(ac, files: list[tuple[str, bytes]], mime: str = "application/dicom"):
    """Upload [(name, data)...] in one POST and wait for the ingest job."""
    r = ac.upload("/api/imaging/upload",
                  [("file", (n, d, mime)) for n, d in files])
    assert r.status_code == 200, r.text
    body = r.json()["data"]
    if body["job_id"] is None:
        return None, body
    return wait_job(ac, body["job_id"]), body


def first_study(ac) -> dict:
    r = ac.get("/api/imaging/studies")
    assert r.status_code == 200
    studies = r.json()["data"]["studies"]
    assert studies, "no studies indexed"
    detail = ac.get(f"/api/imaging/studies/{studies[0]['id']}")
    assert detail.status_code == 200
    return detail.json()["data"]


@pytest.fixture()
def ct_study(harness, ac):
    files = synth.make_ct(slices=3, study_date="20260301")
    job, _ = upload_files(ac, [("ct-0.dcm", files[0]), ("ct-1.dcm", files[1]),
                               ("ct-2.dcm", files[2])])
    assert job["status"] == "done" and job["result"]["ok"] == 3
    return first_study(ac)


@pytest.fixture()
def us_study(harness, ac):
    job, _ = upload_files(ac, [("us.dcm", synth.make_us_multiframe()[0])])
    assert job["status"] == "done" and job["result"]["ok"] == 1
    return first_study(ac)
