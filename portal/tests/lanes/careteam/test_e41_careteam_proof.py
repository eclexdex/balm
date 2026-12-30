"""Bug hunt of 24 November 2026, group careteam-proof (ERRATA E41): Care team
packs with the real Proof lane.

Each test here failed on a2a8009, the release it replaces. Synthetic data only.
"""
from __future__ import annotations

import time

import pytest

from balm.core import crypto
from balm.core import db as core_db
from balm.core import timeline as core_timeline
from balm.core.web import RequestContext, User
from balm.lanes.careteam import LANE as CARETEAM
from balm.lanes.careteam import engine
from balm.lanes.careteam import routes as ct_routes
from balm.lanes.labs import LANE as LABS
from balm.lanes.proof import LANE as PROOF
from balm.testing import make_harness


@pytest.fixture()
def harness():
    # this file needs the Proof lane (the conftest harness is Care team alone)
    h = make_harness(lanes=[CARETEAM, PROOF, LABS])
    yield h
    h.close()


def _ok(r):
    assert r.status_code in (200, 201), r.text
    return r.json()["data"]


def _allow(member, scope, name="Dr. Synthetic Kidney"):
    p = _ok(member.post("/api/careteam/people", json={"name": name, "role": "specialist"}))["person"]
    return _ok(member.post(f"/api/careteam/people/{p['id']}/allows",
                           json={"scope": scope, "expires_on": "2099-01-01"}))["allow"]


def _wait_pack(member, pack_id):
    for _ in range(300):
        pack = _ok(member.get(f"/api/careteam/packs/{pack_id}"))["pack"]
        if pack["status"] in ("ready", "failed"):
            return pack
        time.sleep(0.05)
    raise AssertionError("pack never finished")


def _proof_jobs(uid) -> int:
    return core_db.get_db().execute(
        "SELECT COUNT(*) AS n FROM jobs WHERE user_id=? AND kind='proof.pack'",
        (uid,)).fetchone()["n"]


def _tile(harness, member) -> dict:
    rc = RequestContext(None, settings=harness.settings, app=harness.app,
                        user=User(member.user["id"], member.user["email"], "Synthetic", "member"))
    return {r["label"]: r["value"] for r in ct_routes.card_summary(rc)["rows"]}


# ---------------------------------------------------- card-pack-holds-only-files
def test_a_card_pack_with_no_stored_file_is_not_built_as_an_empty_zip(harness):
    member = harness.login("member")
    uid = member.user["id"]
    # the person's lab results were typed in: Labs holds them, but as no stored file
    r = member.post("/api/labs/manual", json={"collected_at": "2026-11-20", "rows": [
        {"name": "Potassium", "value": "6.1", "unit": "mmol/L", "range": "3.5-5.1"},
        {"name": "Hemoglobin", "value": "9.2", "unit": "g/dL", "range": "13.5-17.5"}]})
    assert r.status_code == 201, r.text
    g = _allow(member, {"kind": "class", "cls": "labs"})
    made = _ok(member.post(f"/api/careteam/allows/{g['id']}/packs", json={}))
    assert made["proof_lane"] is False
    assert made["empty"] is True
    assert "no stored file" in made["hint"].lower()
    pack = made["pack"]
    assert pack["status"] == "pending" and pack["job_id"] is None
    assert "download_href" not in _ok(member.get(f"/api/careteam/packs/{pack['id']}"))["pack"]
    assert _proof_jobs(uid) == 0, "no pack job was started"
    titles = [e["title"] for e in core_timeline.list(uid, cards=["proof"], limit=-1)]
    assert not any(t.startswith("Evidence pack built") for t in titles), titles
    # the decision is on the person's list: they hand the results over themselves
    assert _ok(member.get("/api/careteam/summary"))["packs_pending"] == 1


def test_a_built_pack_says_what_it_holds(harness):
    member = harness.login("member")
    uid = member.user["id"]
    harness.app.state.blobs.put(uid, "dicom", b"SYNTHETIC DICOM", mime="application/dicom",
                                name_hint="knee.dcm")
    imaging = _allow(member, {"kind": "class", "cls": "imaging"})
    made = _ok(member.post(f"/api/careteam/allows/{imaging['id']}/packs", json={}))
    assert made["proof_lane"] is True and made["empty"] is False
    pack = _wait_pack(member, made["pack"]["id"])
    assert pack["status"] == "ready"
    assert (pack["n_files"], pack["includes_activity_log"]) == (1, False)
    assert pack["total_bytes"] == len(b"SYNTHETIC DICOM")

    everything = _allow(member, {"kind": "all"}, name="Dr. Synthetic All")
    made = _ok(member.post(f"/api/careteam/allows/{everything['id']}/packs", json={}))
    pack = _wait_pack(member, made["pack"]["id"])
    assert (pack["n_files"], pack["includes_activity_log"]) == (1, True)
    listed = {p["id"]: p for p in _ok(member.get("/api/careteam/packs"))["packs"]}
    assert listed[pack["id"]]["n_files"] == 1


# ---------------------------------------------- withdrawn-pack-still-to-hand-over
def test_withdrawn_sharing_leaves_no_pack_to_hand_over(harness):
    member = harness.login("member")
    uid = member.user["id"]
    harness.app.state.blobs.put(uid, "dicom", b"SYNTHETIC DICOM", mime="application/dicom",
                                name_hint="scan.dcm")
    g = _allow(member, {"kind": "class", "cls": "imaging"}, name="Dr. Synthetic Scan")
    made = _ok(member.post(f"/api/careteam/allows/{g['id']}/packs", json={}))
    assert _wait_pack(member, made["pack"]["id"])["status"] == "ready"
    assert _ok(member.get("/api/careteam/summary"))["packs_ready"] == 1
    assert _tile(harness, member)["Packs to hand over"] == "1"

    _ok(member.post(f"/api/careteam/allows/{g['id']}/revoke", json={}))
    s = _ok(member.get("/api/careteam/summary"))
    assert (s["packs_ready"], s["packs_pending"]) == (0, 0)
    assert _tile(harness, member)["Packs to hand over"] == "0"
    # the pack itself stays in the history under the withdrawn permission
    assert [p["id"] for p in _ok(member.get("/api/careteam/packs"))["packs"]] == [made["pack"]["id"]]


def test_a_pack_under_sharing_that_has_ended_is_not_to_hand_over(harness):
    member = harness.login("member")
    uid = member.user["id"]
    store = engine.Store(uid, core_db.get_db(), crypto.keyring.for_user(uid))
    p = store.create_person({"name": "Dr. Synthetic Ends", "role": "physician"})
    g = store.create_allow(p["id"], {"scope": {"kind": "class", "cls": "meds"},
                                     "allowed_on": "2026-11-01", "expires_on": "2026-12-01"},
                           today="2026-11-24")
    store.prepare_pack(g["id"], "", today="2026-11-24")
    assert store.summary("2026-11-24")["packs_pending"] == 1
    assert store.summary("2026-12-02")["packs_pending"] == 0, "sharing ended on 1 December"
