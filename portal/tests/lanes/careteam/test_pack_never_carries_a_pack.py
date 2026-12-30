"""A pack never carries an earlier pack (bug scan 2026-11-22, S8).

An "Everything" pack used to take every stored file, earlier evidence packs
included, so a record deleted after the first pack travelled inside it to the
next person. Synthetic data only."""
from __future__ import annotations

import io
import time
import zipfile

import pytest

from balm.lanes.anchor import LANE as ANCHOR
from balm.lanes.careteam import LANE as CARETEAM
from balm.lanes.proof import LANE as PROOF
from balm.testing import make_harness

LETTER = b"SYNTHETIC LETTER the person later deletes. " * 20
LABS = b"SYNTHETIC lab report kept on file. " * 20


@pytest.fixture()
def harness():
    h = make_harness(lanes=[CARETEAM, PROOF, ANCHOR])
    yield h
    h.close()


@pytest.fixture()
def member(harness):
    return harness.login("member")


def d(r):
    assert r.status_code in (200, 202), r.text
    return r.json()["data"]


def _wait(get, done=("ready", "failed", "done")):
    for _ in range(200):
        got = get()
        if got["status"] in done:
            return got
        time.sleep(0.05)
    raise AssertionError("pack never finished")


def _everything_pack_for(member, name):
    p = d(member.post("/api/careteam/people", json={"name": name, "role": "physician"}))["person"]
    g = d(member.post(f"/api/careteam/people/{p['id']}/allows",
                      json={"scope": {"kind": "all"}, "expires_on": "2099-01-01"}))["allow"]
    pack = d(member.post(f"/api/careteam/allows/{g['id']}/packs", json={}))["pack"]
    ready = _wait(lambda: d(member.get(f"/api/careteam/packs/{pack['id']}"))["pack"])
    assert ready["status"] == "ready", ready
    return ready


def _every_byte(zip_bytes: bytes) -> bytes:
    """The bytes of every member of a zip, and of every zip inside it."""
    out = b""
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
        for name in z.namelist():
            data = z.read(name)
            out += name.encode() + b"\n" + data
            if name.lower().endswith(".zip"):
                out += _every_byte(data)
    return out


def test_an_everything_pack_does_not_hand_on_a_record_deleted_after_an_earlier_pack(harness, member):
    blobs = harness.app.state.blobs
    uid = member.user["id"]
    letter = blobs.put(uid, "records_doc", LETTER, mime="text/plain", name_hint="letter.txt")
    blobs.put(uid, "labs_report", LABS, mime="text/plain", name_hint="labs.txt")

    first = _everything_pack_for(member, "Dr. Synthetic One")
    assert LETTER in _every_byte(member.get(first["download_href"]).content), "the first pack holds the letter"

    blobs.delete(uid, letter.id)  # what the Records card does to a deleted document's file

    second = _everything_pack_for(member, "Dr. Synthetic Two")
    got = member.get(second["download_href"])
    assert got.status_code == 200, got.text
    inside = _every_byte(got.content)
    assert LABS in inside, "what is still on file is in the pack"
    assert LETTER not in inside, "a deleted record travelled inside an earlier pack"
    with zipfile.ZipFile(io.BytesIO(got.content)) as z:
        assert not [n for n in z.namelist() if n.lower().endswith(".zip")], z.namelist()


def test_proof_does_not_offer_or_accept_an_earlier_pack_as_a_record(harness, member):
    blobs = harness.app.state.blobs
    uid = member.user["id"]
    doc = blobs.put(uid, "records_doc", LETTER, mime="text/plain", name_hint="letter.txt")

    job = d(member.post("/api/proof/packs", json={}))["job_id"]
    assert _wait(lambda: d(member.get(f"/api/proof/packs/{job}")))["status"] == "done"
    packs = [m for m in blobs.list(uid) if m.kind == "proof_pack"]
    assert len(packs) == 1, "the pack is a stored file of its own kind"

    listed = d(member.get("/api/proof/records"))["records"]
    assert [r["id"] for r in listed] == [doc.id], "only the record is offered, not the pack"

    r = member.post("/api/proof/packs", json={"blob_ids": [packs[0].id]})
    assert r.status_code == 404, r.text  # as for any id that is not one of the person's records

    blobs.delete(uid, doc.id)
    again = d(member.post("/api/proof/packs", json={}))["job_id"]
    done = _wait(lambda: d(member.get(f"/api/proof/packs/{again}")))
    assert done["status"] == "done", done
    zip_bytes = member.get(f"/api/proof/packs/{again}?download=1").content
    assert LETTER not in _every_byte(zip_bytes), "a pack of everything took the earlier pack with it"
