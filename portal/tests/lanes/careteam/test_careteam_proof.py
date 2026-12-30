"""End-to-end integration with the REAL proof lane (BOARD 2026-11-07
15:35Z: job kind proof.pack registered; result carries download_href,
filename, manifest_sha256; download is one-time). Loads both lanes in one
harness: prepare -> job -> ready -> surfaced link -> one-time download ->
delivery recorded."""
from __future__ import annotations

import time

import pytest

from balm.lanes.careteam import LANE as CARETEAM
from balm.lanes.proof import LANE as PROOF
from balm.testing import make_harness


@pytest.fixture()
def harness():
    h = make_harness(lanes=[CARETEAM, PROOF])
    yield h
    h.close()


@pytest.fixture()
def member(harness):
    return harness.login("member")


def _active_setup(ac, harness):
    # a stored scan for the imaging permission: a pack with nothing in it is
    # not built (ERRATA E41)
    harness.app.state.blobs.put(ac.user["id"], "dicom", b"SYNTHETIC DICOM",
                                mime="application/dicom", name_hint="scan.dcm")
    p = ac.post("/api/careteam/people", json={
        "name": "Dr. Ada Fake", "role": "physician",
        "org": "Alpha Clinic"}).json()["data"]["person"]
    g = ac.post(f"/api/careteam/people/{p['id']}/allows", json={
        "scope": {"kind": "class", "cls": "imaging"},
        "expires_on": "2027-06-01"}).json()["data"]["allow"]
    return p, g


def test_real_proof_lane_pack_flow(harness, member):
    _p, g = _active_setup(member, harness)

    d = member.post(f"/api/careteam/allows/{g['id']}/packs",
                    json={"note": "second opinion"}).json()["data"]
    assert d["proof_lane"] is True
    assert d["hint"] is None                       # connected: no hint
    job_id = d["pack"]["job_id"]
    assert job_id

    pack = None
    for _ in range(150):                           # worker async: ~15 s
        pack = member.get(
            f"/api/careteam/packs/{d['pack']['id']}"
        ).json()["data"]["pack"]
        if pack["status"] in ("ready", "failed"):
            break
        time.sleep(0.1)
    assert pack["status"] == "ready", pack["status"]

    # the proof lane's BOARD-confirmed result shape is surfaced on reads
    assert pack["download_href"] == \
        f"/api/proof/packs/{job_id}?download=1"
    assert isinstance(pack["manifest_sha256"], str) \
        and len(pack["manifest_sha256"]) == 64
    assert pack["pack_filename"].endswith(".zip")

    # one-time download with the owner's session, then gone
    r = member.get(pack["download_href"])
    assert r.status_code == 200 and r.content[:2] == b"PK"
    assert member.get(pack["download_href"]).status_code == 404

    # delivery still records the human act on the same pack row
    r = member.post(f"/api/careteam/packs/{pack['id']}/deliver",
                    json={"note": "handed over at the visit"})
    assert r.status_code == 200
    got = member.get(
        f"/api/careteam/packs/{pack['id']}").json()["data"]["pack"]
    assert got["delivered_at"] and got["status"] == "ready"
    assert got["job_id"] == job_id


def test_real_proof_lane_pending_pack_visible_before_worker(harness, member):
    """A pack with a job that has not finished yet reads as pending with
    the building hint (no fake readiness)."""
    from balm.core import jobs as jobs_mod

    # block the worker: a slow handler keeps the job queued/running
    import threading
    gate = threading.Event()

    def slow(ctx):
        gate.wait(30)
        return {"download_href": "/api/proof/packs/none?download=1"}

    jobs_mod.register("proof.pack.careteam-slow", slow)
    from balm.lanes.careteam import routes as ct_routes
    old = ct_routes.PROOF_JOB_KIND
    ct_routes.PROOF_JOB_KIND = "proof.pack.careteam-slow"
    d = None
    try:
        _p, g = _active_setup(member, harness)
        d = member.post(f"/api/careteam/allows/{g['id']}/packs",
                        json={}).json()["data"]
        assert d["proof_lane"] is True
        pid = d["pack"]["id"]
        pack = member.get(
            f"/api/careteam/packs/{pid}").json()["data"]["pack"]
        assert pack["status"] == "pending"
        assert "download_href" not in pack       # never faked early
    finally:
        gate.set()                                # release the worker
        ct_routes.PROOF_JOB_KIND = old
        for _ in range(100):                      # let it finish cleanly
            try:
                if jobs_mod.get(d["pack"]["job_id"],
                                member.user["id"]).status == "done":
                    break
            except Exception:
                break
            time.sleep(0.1)
