"""What is left of a Care team person in the Proof card after they are deleted.

Deleting a person removes them, their permissions and the packs prepared for
them from the Care team tables. A pack that was BUILT is a file in the Proof
card (a sealed blob) and stays there: it is the member's own evidence pack.
This test pins what that file holds, before and after the person is deleted:

  * the pack never names the person (not in any file inside it, not in its
    manifest, not in the audit events it carries: those hold ids only);
  * the person's name is sealed wherever it is stored, and after the deletion
    it is not stored anywhere: not in the Care team tables, not in a timeline
    title, not in the Proof job's payload or result, not in the database file;
  * the pack file itself is still there (deleting it is the Proof card's own
    action) and is ciphertext at rest.
"""
from __future__ import annotations

import io
import json
import time
import zipfile
from pathlib import Path

import pytest

from balm.core import crypto, db, jobs, timeline
from balm.lanes.careteam import LANE as CARETEAM
from balm.lanes.proof import LANE as PROOF
from balm.lanes.records import LANE as RECORDS
from balm.testing import make_harness

NAME, ORG, NOTE = "Dr Zqxhperson Synthetic", "Zqxhorg Clinic", "zqxhallownote for a second opinion"
WORDS = (NAME, "Zqxhperson", ORG, "Zqxhorg", NOTE, "zqxhallownote")


@pytest.fixture()
def harness():
    h = make_harness(lanes=[RECORDS, CARETEAM, PROOF])
    yield h
    h.close()


def _ok(r):
    assert r.status_code in (200, 201), r.text
    return r.json()["data"]


def _raw(harness) -> bytes:
    return b"".join(p.read_bytes() for p in sorted(Path(harness.settings.data_dir).glob("balm.db*")))


def _built_pack(harness, ac):
    """A person, a permission for everything, one stored document and a pack
    built by the real Proof job. -> (person, pack row, job id)."""
    _ok(ac.upload("/api/records/documents",
                  [("file", ("synthetic-letter.txt", b"a synthetic letter", "text/plain"))]))
    person = _ok(ac.post("/api/careteam/people", json={
        "name": NAME, "role": "physician", "org": ORG, "notes": NOTE}))["person"]
    allow = _ok(ac.post(f"/api/careteam/people/{person['id']}/allows", json={
        "scope": {"kind": "all"}, "expires_on": "2099-01-01", "note": NOTE}))["allow"]
    made = _ok(ac.post(f"/api/careteam/allows/{allow['id']}/packs", json={"note": NOTE}))
    assert made["proof_lane"] is True
    pack = made["pack"]
    for _ in range(300):
        pack = _ok(ac.get(f"/api/careteam/packs/{pack['id']}"))["pack"]
        if pack["status"] in ("ready", "failed"):
            break
        time.sleep(0.05)
    assert pack["status"] == "ready", pack["status"]
    return person, pack, pack["job_id"]


def test_a_built_pack_never_names_the_person_and_nothing_names_them_after_deletion(harness):
    ac = harness.login("member")
    uid = ac.user["id"]
    person, pack, job_id = _built_pack(harness, ac)
    con = db.get_db()
    blobs = harness.app.state.blobs

    # ---- before: the name is stored (sealed), and the built pack does not hold it
    assert any(NAME in e["title"] for e in timeline.list(uid, limit=500)), \
        "the timeline does name the person while they exist"
    job = jobs.get(job_id, uid)
    assert job.status == "done"
    pack_blob = job.result["pack_id"]
    zipped = blobs.get(uid, pack_blob)
    with zipfile.ZipFile(io.BytesIO(zipped)) as zf:
        names = zf.namelist()
        inside = {n: zf.read(n) for n in names}
    assert "manifest.json" in names and len(names) >= 4
    manifest = json.loads(inside["manifest.json"])
    assert manifest["audit"]["included"] is True and manifest["audit"]["events"], \
        "a pack for 'everything' carries the account's audit events"
    carried = json.dumps(manifest["audit"]["events"])
    assert person["id"] in carried, "the audit events name the person by id only"
    row = con.execute("SELECT payload_enc FROM jobs WHERE id=?", (job_id,)).fetchone()
    payload = crypto.keyring.for_user(uid).open_json(row["payload_enc"], f"job:{job_id}:payload")
    assert payload["person_id"] == person["id"], "the Proof job is told who the pack is for by id"
    for word in WORDS:
        assert word.encode() not in zipped
        assert all(word.encode() not in data for data in inside.values()), f"the pack names the person ({word})"
        assert word not in json.dumps(job.result) and word not in json.dumps(payload)
        assert word.encode() not in _raw(harness), f"{word} is readable in the database file"
    stored = Path(harness.settings.data_dir, "blobs").rglob(f"{pack_blob}.bin")
    assert all(b"manifest.json" not in p.read_bytes() for p in stored), "the pack file is ciphertext at rest"

    # ---- the person is deleted
    gone = _ok(ac.delete(f"/api/careteam/people/{person['id']}"))
    assert gone["packs_deleted"] == 1 and gone["allows_deleted"] == 1
    for table in ("careteam_people", "careteam_allows", "careteam_packs"):
        assert con.execute(f"SELECT COUNT(*) FROM {table} WHERE user_id=?", (uid,)).fetchone()[0] == 0
    titles = [e["title"] for e in timeline.list(uid, limit=500)]
    assert not [t for t in titles if any(w in t for w in WORDS)], "a timeline title still names the person"
    assert not [e for e in timeline.list(uid, limit=500) if e["card"] == "careteam"]
    for word in WORDS:
        assert word.encode() not in _raw(harness), f"{word} is still in the database file"

    # ---- what stays: the Proof card's own pack (never named them), until it is deleted there
    still = jobs.get(job_id, uid)
    assert still.result["pack_id"] == pack_blob and still.result["request_ref"] == pack["id"]
    assert blobs.get(uid, pack_blob) == zipped
    assert [e["title"] for e in timeline.list(uid, limit=500) if e["card"] == "proof"], \
        "the Proof card's own entry (a count and a size, no name) is still there"
    removed = _ok(ac.delete(f"/api/proof/packs/{job_id}"))
    assert removed["blob_shredded"] is True
    assert con.execute("SELECT COUNT(*) FROM blobs WHERE id=?", (pack_blob,)).fetchone()[0] == 0
    assert crypto.keyring.has_key(uid)
