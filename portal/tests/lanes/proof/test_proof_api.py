"""Proof lane API tests through make_harness (CONTRACT §11): auth,
ownership 404s, audit rows + timeline, anchors (incl. degraded solo mode),
proof downloads, evidence pack job -> one-time download -> standalone
verifier, export hook, home card."""
from __future__ import annotations

import io
import json
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import pytest

from balm.anchor import verify_proof as verify_proof_mod
from balm.core import audit as core_audit
from balm.core import timeline as core_timeline
from balm.core.blobs import BlobStore
from balm.lanes.proof import verify_pack as verify_pack_mod
from balm.lanes.proof.routes import VERIFY_PACK_SRC

from .conftest import run_anchor, seed_blobs

VERIFY_PACK_CLI = Path(verify_pack_mod.__file__).resolve()


def _blobs(harness) -> BlobStore:
    return BlobStore(str(harness.settings.data_dir))


def _wait_job(ac, job_id: str, timeout=15.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        r = ac.get(f"/api/proof/packs/{job_id}")
        assert r.status_code == 200, r.text
        d = r.json()["data"]
        if d["status"] in ("done", "failed"):
            return d
        time.sleep(0.05)
    raise AssertionError("pack job did not finish")


# ------------------------------------------------------------------ auth
def test_unauth_401(harness):
    for path in ("/api/proof/audit", "/api/proof/chain", "/api/proof/anchors",
                 "/api/proof/records", "/api/proof/packs", "/api/proof/summary",
                 "/api/proof/proof/1", "/api/proof/admin/chain"):
        r = harness.client.get(path)
        assert r.status_code == 401, (path, r.status_code)
        assert r.json()["error"]["code"] == "auth_required"


def test_csrf_required_for_pack(harness, member):
    r = harness.client.post(
        "/api/proof/packs", json={"blob_ids": []},
        headers={"Cookie": f"__Host-balm_s={member.sid}",
                 "Origin": harness.settings.public_origin})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "csrf"


def test_admin_chain_role_gate(harness, member, admin):
    assert member.get("/api/proof/admin/chain").status_code == 403
    r = admin.get("/api/proof/admin/chain")
    assert r.status_code == 200
    d = r.json()["data"]
    assert d["ok"] is True and d["checked"] >= 1
    assert "first_bad_seq" in d and "last_seq" in d


# ------------------------------------------------------- audit view (who)
def test_audit_view_member_slice_and_filters(harness, member, other, admin):
    # actions ON member by member, by admin, and by the other member elsewhere
    uid = member.user["id"]
    core_audit.record(uid, "labs.view", subject_user_id=uid)
    core_audit.record(admin.user["id"], "admin.thing", subject_user_id=uid,
                      meta={"why": "audit"})
    core_audit.record(other.user["id"], "labs.view",
                      subject_user_id=other.user["id"])

    r = member.get("/api/proof/audit")
    assert r.status_code == 200
    d = r.json()["data"]
    actions = [e["action"] for e in d["events"]]
    assert "labs.view" in actions and "admin.thing" in actions
    # NEVER the other member's row (subject filter is server-side)
    seqs = [e["seq"] for e in d["events"]]
    other_row = core_audit.for_subject(other.user["id"], limit=10)[0]
    assert other_row["seq"] not in seqs
    assert d["chain"]["ok"] is True
    assert d["chain"]["checked"] == d["total"]  # slice-internal check

    # kind filter
    r = member.get("/api/proof/audit?kind=labs.")
    d = r.json()["data"]
    assert d["events"] and all(e["action"].startswith("labs.")
                               for e in d["events"])

    # actor filter: only the admin's touch
    r = member.get("/api/proof/audit?actor=others")
    d = r.json()["data"]
    assert [e["action"] for e in d["events"]] == ["admin.thing"]
    assert d["events"][0]["actor"] == "someone else"

    # cursor pagination
    r = member.get("/api/proof/audit?limit=1")
    d = r.json()["data"]
    assert len(d["events"]) == 1
    r2 = member.get(f"/api/proof/audit?limit=1&before={d['next_before']}")
    d2 = r2.json()["data"]
    assert d2["events"][0]["seq"] < d["events"][0]["seq"]

    # bad params
    assert member.get("/api/proof/audit?kind=X!").status_code == 400
    assert member.get("/api/proof/audit?actor=root").status_code == 400
    assert member.get("/api/proof/audit?limit=999").status_code == 400
    assert member.get("/api/proof/audit?from=20261107").status_code == 400


def test_chain_view_member_slice_only(harness, member, other):
    core_audit.record(member.user["id"], "labs.view",
                      subject_user_id=member.user["id"])
    d = member.get("/api/proof/chain").json()["data"]
    assert "global" not in d  # members never get the global verdict object
    assert d["slice"]["ok"] is True and d["total_events"] >= 1


# ------------------------------------------------------------- anchors
def test_anchors_before_and_after_run(harness, member, admin):
    uid = member.user["id"]
    core_audit.record(uid, "imaging.view", subject_user_id=uid)
    d = member.get("/api/proof/anchors").json()["data"]
    assert d["available"] is True
    assert d["pending"] >= 1 and d["checkpoints"] == []

    run_anchor(harness)
    d = member.get("/api/proof/anchors").json()["data"]
    assert d["available"] is True
    assert d["covered"] == d["my_events"] >= 1
    assert d["pending"] == 0
    cp = d["checkpoints"][0]
    assert cp["status"] == "prepared" and cp["txid"] is None
    assert cp["mode"] == "prepare"
    assert len(cp["root_hex"]) == 64 and len(cp["payload_hex"]) == 90
    assert d["dev_mode"] is True  # test env, prepare mode = honest dev state

    # audit view marks anchored events
    d = member.get("/api/proof/audit").json()["data"]
    mine = [e for e in d["events"] if e["action"] == "imaging.view"]
    assert mine and mine[0]["anchored"] is True


def _break_anchor_store(monkeypatch):
    """Simulate the anchor lane/table being absent (core's migration
    registry is process-sticky, so a second harness in one pytest process
    still finds anchor_anchors — patch the service entry point instead)."""
    import sqlite3

    from balm.anchor import service as anchor_service
    from balm.lanes.proof import routes as proof_routes

    def _raise(db, *, limit=50):
        raise sqlite3.OperationalError("no such table: anchor_anchors")

    monkeypatch.setattr(anchor_service, "list_anchors", _raise)


def test_anchors_degraded_when_anchor_lane_absent(harness, monkeypatch):
    ac = harness.login("member")
    core_audit.record(ac.user["id"], "labs.view",
                      subject_user_id=ac.user["id"])
    _break_anchor_store(monkeypatch)
    d = ac.get("/api/proof/anchors").json()["data"]
    assert d["available"] is False
    assert d["reason"] == "anchor_store_not_installed"
    assert d["checkpoints"] == []
    # audit view still works (chain badge from the slice alone)
    d = ac.get("/api/proof/audit").json()["data"]
    assert d["chain"]["ok"] is True
    s = ac.get("/api/proof/summary").json()["data"]
    assert s["available"] is False


# --------------------------------------------------------------- proofs
def test_proof_strict_verifier_qc7_behavior(harness, member):
    """QC-7 behavior pin (BRIEF-PROOF-C): inclusion proofs served by
    GET /api/proof/proof/<seq> must PASS the anchor lane's strict verifier,
    and drifted copies must be rejected wherever the RFC 9162 walk or the
    consistency bounds can see the drift."""
    from balm.anchor.verify_proof import ProofRejected, verify_proof

    uid = member.user["id"]
    seq = core_audit.record(uid, "labs.view", subject_user_id=uid)
    run_anchor(harness)
    r = member.get(f"/api/proof/proof/{seq}")
    assert r.status_code == 200
    p = r.json()["data"]
    info = verify_proof(p)  # untampered download verifies
    assert info["seq"] == seq and info["tree_size"] == p["tree_size"]

    # tree_size drift: the RFC 9162 walk recomputes a different root
    bad = dict(p, tree_size=p["tree_size"] + 1)
    with pytest.raises(ProofRejected):
        verify_proof(bad)
    bad = dict(p, tree_size=0)
    with pytest.raises(ProofRejected):
        verify_proof(bad)

    # leaf_index drift: range + walk both catch it
    bad = dict(p, leaf_index=p["leaf_index"] + 1)
    with pytest.raises(ProofRejected):
        verify_proof(bad)

    # seq below leaf_index: inconsistent range (strictness landed, QC-7)
    bad = dict(p, seq=p["leaf_index"] - 1)
    with pytest.raises(ProofRejected):
        verify_proof(bad)
    # RESIDUAL QC-7 EDGE (BOARD-noted): seq == leaf_index is ACCEPTED,
    # though real anchors always have from_seq >= 1, i.e. seq > leaf_index;
    # the drift is still caught by the on-chain payload binding.

    # non-hex / wrong-length hash fields still rejected
    with pytest.raises(ProofRejected):
        verify_proof(dict(p, audit_hash="zz" * 32))
    with pytest.raises(ProofRejected):
        verify_proof(dict(p, root="a" * 63))

    # KNOWN LIMIT (documented on the BOARD, not a lane defect): seq drift
    # ABOVE leaf_index cannot be detected standalone (the leaf hash binds
    # the event only via the audit chain, which a proof.json does not
    # carry); the drift IS caught on-chain by the OP_RETURN payload binding
    # (to_seq = seq + tree_size - 1 - leaf_index) and inside evidence packs
    # by verify_pack.py re-deriving every event hash from the chain slice.
    drifted = dict(p, seq=p["seq"] + 1)
    verify_proof(drifted)  # accepted standalone: expected current behavior
    to_seq = p["seq"] + (p["tree_size"] - 1 - p["leaf_index"])
    assert verify_proof_mod.payload_hex_for(p["root"], to_seq) == \
        p["payload_hex"]
    # ...so a seq-drifted file prints a payload that no longer matches the
    # anchor's recorded OP_RETURN payload:
    assert verify_proof_mod.payload_hex_for(p["root"], to_seq) != \
        verify_proof_mod.payload_hex_for(p["root"], to_seq + 1)


def test_proof_own_anchored_event_verifies(harness, member, admin):
    uid = member.user["id"]
    seq = core_audit.record(uid, "swarm.run", subject_user_id=uid,
                            meta={"run": "r1"})
    run_anchor(harness)
    r = member.get(f"/api/proof/proof/{seq}")
    assert r.status_code == 200
    p = r.json()["data"]
    assert p["seq"] == seq
    assert "verify_instructions" in p and "verify_proof.py" in \
        p["verify_instructions"]
    assert len(p["payload_hex"]) == 90
    # the anchor lane's standalone verifier accepts it (RFC 6962)
    info = verify_proof_mod.verify_proof(p)
    assert info["seq"] == seq
    # payload binding re-derives root + to_seq
    to_seq = seq + (p["tree_size"] - 1 - p["leaf_index"])
    assert verify_proof_mod.payload_hex_for(p["root"], to_seq) == \
        p["payload_hex"]


def test_proof_ownership_404s(harness, member, other, admin):
    seq_own = core_audit.record(member.user["id"], "labs.view",
                                subject_user_id=member.user["id"])
    seq_other = core_audit.record(other.user["id"], "labs.view",
                                  subject_user_id=other.user["id"])
    run_anchor(harness)
    # other member's event -> 404 (never 403, never confirmed)
    assert member.get(f"/api/proof/proof/{seq_other}").status_code == 404
    # admin viewing a member's event -> also 404 (user-scoped, role-blind)
    assert admin.get(f"/api/proof/proof/{seq_own}").status_code == 404
    # own but not yet anchored -> 404 until an anchor covers it
    seq_new = core_audit.record(member.user["id"], "labs.view",
                                subject_user_id=member.user["id"])
    assert member.get(f"/api/proof/proof/{seq_new}").status_code == 404
    assert member.get("/api/proof/proof/0").status_code == 400
    assert member.get("/api/proof/proof/abc").status_code == 400
    assert member.get("/api/proof/proof/999999").status_code == 404


def test_proof_download_audited(harness, member):
    seq = core_audit.record(member.user["id"], "labs.view",
                            subject_user_id=member.user["id"])
    run_anchor(harness)
    r = member.get(f"/api/proof/proof/{seq}?download=1")
    assert r.status_code == 200
    assert "attachment" in r.headers.get("content-disposition", "")
    body = json.loads(r.content)
    assert body["seq"] == seq
    rows = core_audit.for_subject(member.user["id"], limit=10)
    assert any(e["action"] == "proof.proof_download" and
               e["target_id"] == str(seq) for e in rows)


# ------------------------------------------------------------- records
def test_records_lists_own_blobs_only(harness, member, other):
    bs = _blobs(harness)
    seed_blobs(member, bs, n=2, kind="labs", prefix="panel")
    seed_blobs(other, bs, n=1, kind="imaging", prefix="scan")
    d = member.get("/api/proof/records").json()["data"]
    assert d["count"] == 2
    assert all(r["kind"] == "labs" for r in d["records"])
    other_ids = {m.id for m in bs.list(other.user["id"])}
    assert not (other_ids & {r["id"] for r in d["records"]})
    r0 = d["records"][0]
    assert len(r0["sha256"]) == 64 and r0["name"].startswith("panel-")


# ---------------------------------------------------------------- packs
def test_pack_flow_build_download_verify_once(harness, member):
    bs = _blobs(harness)
    refs = seed_blobs(member, bs, n=3, kind="labs", prefix="panel")
    seq = core_audit.record(member.user["id"], "labs.view",
                            subject_user_id=member.user["id"])
    run_anchor(harness)

    r = member.post("/api/proof/packs",
                    json={"blob_ids": [refs[0].id, refs[2].id]})
    assert r.status_code == 202, r.text
    job_id = r.json()["data"]["job_id"]
    job = _wait_job(member, job_id)
    assert job["status"] == "done", job
    res = job["result"]
    assert res["n_files"] == 2 and res["manifest_sha256"]
    assert res["download_href"].endswith(f"{job_id}?download=1")

    # timeline event for the user-visible thing (CONTRACT §3)
    events = core_timeline.list(member.user["id"], cards=["proof"])
    assert any(e["kind"] == "pack" and e["ref_id"] == res["pack_id"]
               for e in events)
    # audit rows with valid meta
    rows = core_audit.for_subject(member.user["id"], limit=50)
    acts = {e["action"] for e in rows}
    assert "proof.pack_start" in acts and "proof.pack_ready" in acts

    # one-time download
    r = member.get(f"/api/proof/packs/{job_id}?download=1")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/zip")
    cd = r.headers.get("content-disposition", "")
    assert cd.startswith("attachment") and "evidence-pack" in cd
    zip_bytes = r.content
    assert zipfile.is_zipfile(io.BytesIO(zip_bytes))
    assert member.get(f"/api/proof/packs/{job_id}?download=1").status_code == 404

    # pack list shows history + downloaded flag
    d = member.get("/api/proof/packs").json()["data"]
    mine = [p for p in d["packs"] if p["job_id"] == job_id]
    assert mine and mine[0]["downloaded"] is True
    # ...and what the pack holds, so a history card never needs a second call
    assert mine[0]["available"] is True
    assert mine[0]["result"]["n_files"] == 2
    assert mine[0]["result"]["manifest_sha256"] == res["manifest_sha256"]
    assert mine[0]["result"]["filename"].endswith(".zip")
    assert "pack_id" not in mine[0]["result"]  # summary only, no blob ids

    # standalone verifier (pure stdlib) accepts the pack: run as a subprocess
    # exactly like an offline holder would
    pfile = Path(harness.tmpdir) / "pack.zip"
    pfile.write_bytes(zip_bytes)
    out = subprocess.run([sys.executable, str(VERIFY_PACK_CLI), str(pfile)],
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr + out.stdout
    assert "PACK VERIFIED" in out.stdout
    assert res["manifest_sha256"] in out.stdout
    # the zip ships the verifier + README + manifest + records
    zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
    names = set(zf.namelist())
    assert {"manifest.json", "README.txt", "verify_pack.py",
            "verify_proof.py"} <= names
    assert sum(1 for n in names if n.startswith("records/")) == 2
    manifest = json.loads(zf.read("manifest.json"))
    assert any(e["seq"] == seq for e in manifest["audit"]["events"])
    assert manifest["proofs"] and manifest["anchors"]
    assert manifest["anchors"][0]["status"] == "prepared"

    # delete shreds the pack blob
    r = member.delete(f"/api/proof/packs/{job_id}")
    assert r.status_code == 200 and r.json()["data"]["blob_shredded"] is True
    assert all(m.kind != "proof_pack" for m in bs.list(member.user["id"],
                                                       kind="proof_pack"))
    # a deleted pack is reported as gone and is never offered for download
    # (it used to stay listed as done with a link that could only 404)
    d = member.get("/api/proof/packs").json()["data"]
    gone = [p for p in d["packs"] if p["job_id"] == job_id]
    assert gone and gone[0]["status"] == "done"
    assert gone[0]["available"] is False
    assert gone[0]["download_href"] is None


def test_pack_verifier_rejects_tampering(tmp_path):
    # build a small valid pack via engine helpers + real chain rows
    from balm.lanes.proof import engine as eng

    def ev(seq, prev):
        e = {"seq": seq, "ts": "2026-11-07T00:00:00Z", "actor_id": "u1",
             "action": "labs.view", "subject_user_id": "u1",
             "target_type": None, "target_id": None, "meta": None,
             "ip": None, "prev_hash": prev}
        e["hash"] = eng.event_hash(e)
        return e

    e1, e2 = ev(1, eng.ZERO_HASH), None
    e2 = ev(2, e1["hash"])
    files = []
    buf = io.BytesIO()
    data = b"SYNTHETIC RECORD BODY " * 10
    import hashlib

    files.append({"path": "records/000-a.txt", "blob_id": "b1",
                  "kind": "labs", "mime": "text/plain", "size": len(data),
                  "sha256": hashlib.sha256(data).hexdigest(),
                  "name": "a.txt"})
    root = "c" * 64
    anchors = [{"id": 1, "from_seq": 1, "to_seq": 2, "root_hex": root,
                "payload_hex": verify_proof_mod.payload_hex_for(root, 2),
                "mode": "prepare", "status": "prepared", "txid": None,
                "created": "2026-11-07T00:00:00Z"}]
    m = eng.build_manifest(generated="2026-11-07T00:00:00Z", user_id="u1",
                           files=files, audit_events=[e1, e2],
                           anchors=anchors, proofs=[])
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("records/000-a.txt", data)
        zf.writestr("manifest.json", json.dumps(m))
    good = tmp_path / "good.zip"
    good.write_bytes(buf.getvalue())
    assert verify_pack_mod.verify_file(str(good)) == 0

    # tamper the record body -> verifier must reject (hash mismatch)
    bad = tmp_path / "bad.zip"
    bbuf = io.BytesIO()
    with zipfile.ZipFile(bbuf, "w") as zf:
        zf.writestr("records/000-a.txt", data + b"X")
        zf.writestr("manifest.json", json.dumps(m))
    bad.write_bytes(bbuf.getvalue())
    assert verify_pack_mod.verify_file(str(bad)) == 1

    # tamper the chain (altered action) -> reject
    m2 = json.loads(json.dumps(m))
    m2["audit"]["events"][1]["action"] = "labs.altered"
    bbuf2 = io.BytesIO()
    with zipfile.ZipFile(bbuf2, "w") as zf:
        zf.writestr("records/000-a.txt", data)
        zf.writestr("manifest.json", json.dumps(m2))
    bad2 = tmp_path / "bad2.zip"
    bad2.write_bytes(bbuf2.getvalue())
    assert verify_pack_mod.verify_file(str(bad2)) == 1

    # smuggled member -> reject
    bbuf3 = io.BytesIO()
    with zipfile.ZipFile(bbuf3, "w") as zf:
        zf.writestr("records/000-a.txt", data)
        zf.writestr("manifest.json", json.dumps(m))
        zf.writestr("records/001-smuggled.txt", b"nope")
    bad3 = tmp_path / "bad3.zip"
    bad3.write_bytes(bbuf3.getvalue())
    assert verify_pack_mod.verify_file(str(bad3)) == 1

    # broken payload binding (root swapped) -> reject
    m3 = json.loads(json.dumps(m))
    m3["anchors"][0]["payload_hex"] = "ab" * 45
    bbuf4 = io.BytesIO()
    with zipfile.ZipFile(bbuf4, "w") as zf:
        zf.writestr("records/000-a.txt", data)
        zf.writestr("manifest.json", json.dumps(m3))
    bad4 = tmp_path / "bad4.zip"
    bad4.write_bytes(bbuf4.getvalue())
    assert verify_pack_mod.verify_file(str(bad4)) == 1

    # wrong usage -> 2
    assert verify_pack_mod.main([]) == 2


def test_pack_list_fresh_pack_is_available_and_running_has_no_summary(harness, member):
    bs = _blobs(harness)
    refs = seed_blobs(member, bs, n=1, kind="labs", prefix="solo")
    r = member.post("/api/proof/packs", json={"blob_ids": [refs[0].id]})
    job_id = r.json()["data"]["job_id"]
    assert _wait_job(member, job_id)["status"] == "done"
    d = member.get("/api/proof/packs").json()["data"]
    mine = [p for p in d["packs"] if p["job_id"] == job_id][0]
    assert mine["available"] is True and mine["downloaded"] is False
    assert mine["download_href"] == f"/api/proof/packs/{job_id}?download=1"
    assert mine["result"]["n_files"] == 1


def test_pack_ownership_and_validation(harness, member, other):
    bs = _blobs(harness)
    refs = seed_blobs(member, bs, n=1, kind="labs", prefix="panel")
    # foreign/unknown blob id -> 404 at submit
    r = member.post("/api/proof/packs", json={"blob_ids": ["does-not-exist"]})
    assert r.status_code == 404
    # bad charset -> 400
    r = member.post("/api/proof/packs", json={"blob_ids": ["../etc"]})
    assert r.status_code == 400
    # not a list -> 400
    r = member.post("/api/proof/packs", json={"blob_ids": "x"})
    assert r.status_code == 400

    r = member.post("/api/proof/packs", json={"blob_ids": [refs[0].id]})
    job_id = r.json()["data"]["job_id"]
    _wait_job(member, job_id)
    # other member cannot see/download/delete the job -> 404 everywhere
    assert other.get(f"/api/proof/packs/{job_id}").status_code == 404
    assert other.get(f"/api/proof/packs/{job_id}?download=1").status_code == 404
    assert other.delete(f"/api/proof/packs/{job_id}").status_code == 404
    assert other.get("/api/proof/packs").json()["data"]["count"] == 0
    # unknown job id -> 404
    assert member.get("/api/proof/packs/nope").status_code == 404


def test_pack_all_blobs_and_foreign_payload_shape(harness, member):
    bs = _blobs(harness)
    seed_blobs(member, bs, n=2, kind="imaging", prefix="scan")
    # CARETEAM pickup shape: no blob_ids, extra keys tolerated, request ref
    # echoed (duck-typed payload -> whole-account pack)
    r = member.post("/api/proof/packs",
                    json={"allow_id": "g1", "pack_id": "careteam-p1",
                          "person_id": "p1", "scope": "labs", "window": "30d"})
    assert r.status_code == 202
    job = _wait_job(member, r.json()["data"]["job_id"])
    assert job["status"] == "done"
    res = job["result"]
    assert res["n_files"] == 2 and res["request_ref"] == "careteam-p1"
    assert res["n_events"] >= 1 and res["n_anchors"] >= 0


# ------------------------------------------------------- verifier + export
def test_verifier_downloads(harness, member):
    r = member.get("/api/proof/verifier")
    assert r.status_code == 200
    assert r.content == VERIFY_PACK_SRC
    assert "verify_pack.py" in r.headers.get("content-disposition", "")
    r = member.get("/api/proof/verifier?which=proof")
    assert b"Standalone offline verifier for BALM anchor inclusion proofs" \
        in r.content
    assert member.get("/api/proof/verifier?which=x").status_code == 400


def test_export_hook(harness, member):
    from types import SimpleNamespace

    from balm.core import db as db_mod
    from balm.lanes.proof.routes import account_export

    core_audit.record(member.user["id"], "labs.view",
                      subject_user_id=member.user["id"])
    rc = SimpleNamespace(user=SimpleNamespace(id=member.user["id"]),
                         db=db_mod.get_db())
    files = account_export(rc)
    assert set(files) == {"audit-slice.json", "verify_pack.py",
                          "verify_proof.py"}
    m = json.loads(files["audit-slice.json"])
    assert m["format"] == "balm-evidence-pack/1"
    assert any(e["action"] == "labs.view" for e in m["audit"]["events"])
    assert files["verify_pack.py"] == VERIFY_PACK_SRC


# ------------------------------------------------------------ home card
def test_home_card_summary(harness):
    ac = harness.login("member")
    core_audit.record(ac.user["id"], "labs.view", subject_user_id=ac.user["id"])
    r = ac.get("/api/home/cards")
    assert r.status_code == 200
    cards = r.json()["data"]["cards"]
    tile = next(c for c in cards if c["kind"] == "proof")
    assert tile["title"] == "Proof & integrity"
    assert tile["error"] is None and tile["stale"] is False
    assert 1 <= len(tile["rows"]) <= 6
    assert tile["rows"][0]["label"] == "Your log"
    assert tile["rows"][0]["value"] == "Intact"
    assert tile["rows"][0]["hint"].endswith("checked")
    assert tile["source"] and tile["as_of"]
    # before the first anchor: said on the row, with NO badge — the person can
    # do nothing about it, so the home guide must not list it as "worth a look"
    assert "badge" not in tile
    sealed = next(r_ for r_ in tile["rows"] if r_["label"] == "Sealed by an anchor")
    assert sealed["value"].startswith("0 of ")
    assert sealed["hint"] == "the first anchor has not run yet"
    for r_ in tile["rows"]:
        assert set(r_) <= {"label", "value", "hint"}  # TileData row shape
    run_anchor(harness)
    cards = ac.get("/api/home/cards").json()["data"]["cards"]
    tile = next(c for c in cards if c["kind"] == "proof")
    hints = " ".join(f"{r_['label']}={r_['value']}" for r_ in tile["rows"])
    assert "Sealed by an anchor=" in hints and "Anchors so far=1" in hints
    assert "Waiting for the next anchor=0" in hints
    sealed = next(r_ for r_ in tile["rows"] if r_["label"] == "Sealed by an anchor")
    assert "hint" not in sealed
    latest = next(r_ for r_ in tile["rows"] if r_["label"] == "Latest anchor")
    assert "T" in latest["value"]  # full timestamp, shown in local time by home
    assert "badge" not in tile


def test_pack_event_title_reads_plainly():
    from balm.lanes.proof import routes as proof_routes
    t = proof_routes.pack_event_title
    assert t(0, 0) == "Evidence pack built: activity log only"
    assert t(1, 197) == "Evidence pack built: 1 file, 197 bytes"
    assert t(1, 1) == "Evidence pack built: 1 file, 1 byte"
    assert t(3, 4096) == "Evidence pack built: 3 files, 4.0 KB"
    assert t(2, 5 * 1024 * 1024) == "Evidence pack built: 2 files, 5.0 MB"


def test_home_card_degraded_when_anchor_absent(harness, monkeypatch):
    ac = harness.login("member")
    core_audit.record(ac.user["id"], "labs.view",
                      subject_user_id=ac.user["id"])
    _break_anchor_store(monkeypatch)
    cards = ac.get("/api/home/cards").json()["data"]["cards"]
    tile = next(c for c in cards if c["kind"] == "proof")
    assert tile["error"] is None
    assert tile["badge"]["tone"] == "hold"
    assert tile["badge"]["text"] == "anchors unavailable"
    assert any(r["label"] == "Anchors" and r["value"] == "Unavailable"
               for r in tile["rows"])
