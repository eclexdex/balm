"""Bug hunt of 24 November 2026, group careteam-proof (ERRATA E41).

Each test here failed on a2a8009, the release it replaces. Synthetic data only.
"""
from __future__ import annotations

import io
import json
import threading
import time
import zipfile

import pytest

from balm.core import audit as core_audit
from balm.core import db as core_db
from balm.core import timeline as core_timeline
from balm.lanes.proof import engine
from balm.lanes.proof import routes as proof_routes
from balm.lanes.proof import verify_pack as vp

from .conftest import run_anchor


def _ok(r):
    assert r.status_code in (200, 202), r.text
    return r.json()["data"]


def _wait_job(ac, job_id: str, timeout: float = 15.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        d = _ok(ac.get(f"/api/proof/packs/{job_id}"))
        if d["status"] in ("done", "failed"):
            return d
        time.sleep(0.05)
    raise AssertionError("pack job did not finish")


def _zip_bytes(names_and_data) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as out:
        for name, data in names_and_data:
            out.writestr(name, data)
    return buf.getvalue()


def _with_manifest(raw: bytes, manifest: dict) -> zipfile.ZipFile:
    z = zipfile.ZipFile(io.BytesIO(raw))
    return zipfile.ZipFile(io.BytesIO(_zip_bytes(
        (n, json.dumps(manifest, indent=2).encode() if n == "manifest.json" else z.read(n))
        for n in z.namelist())))


def _anchored_pack(harness):
    """A real pack of the activity log: two accounts' entries interleaved (so the
    owner's entries have gaps between them, as on any real server) and one
    prepare-mode anchor over them. -> (zip bytes, manifest, owner)"""
    member = harness.login("member")
    other = harness.login("member")
    uid, oid = member.user["id"], other.user["id"]
    for _ in range(4):
        core_audit.record(uid, "labs.view", subject_user_id=uid)
        core_audit.record(oid, "labs.view", subject_user_id=oid)
    run_anchor(harness)
    job = _ok(member.post("/api/proof/packs", json={"blob_ids": [], "include_audit": True}))["job_id"]
    assert _wait_job(member, job)["status"] == "done"
    raw = member.get(f"/api/proof/packs/{job}?download=1").content
    return raw, json.loads(zipfile.ZipFile(io.BytesIO(raw)).read("manifest.json")), member


def _proven_seq_with_a_gap_after(manifest) -> int:
    """An owner's entry that has a proof and whose next entry is someone else's:
    rewriting it breaks no link inside the pack."""
    seqs = {e["seq"] for e in manifest["audit"]["events"]}
    return next(p["seq"] for p in sorted(manifest["proofs"], key=lambda p: p["seq"])
                if p["seq"] + 1 not in seqs)


# ------------------------------------------------ verify-pack-unbound-proofs
def test_the_pack_checker_refuses_an_entry_rewritten_after_its_proof(harness):
    raw, man, _ = _anchored_pack(harness)
    assert vp.verify_pack(zipfile.ZipFile(io.BytesIO(raw)))["proofs"] > 0  # the real pack passes
    seq = _proven_seq_with_a_gap_after(man)
    edited = json.loads(json.dumps(man))
    ev = next(e for e in edited["audit"]["events"] if e["seq"] == seq)
    ev["action"] = "records.document_view"   # "someone else opened a record"
    ev["actor_id"] = "f" * 32
    ev["hash"] = vp.event_hash(ev)          # anyone can recompute an entry's own hash
    with pytest.raises(vp.PackRejected, match=f"seq {seq}"):
        vp.verify_pack(_with_manifest(raw, edited))


def test_the_pack_checker_refuses_a_proof_left_behind_by_an_entry_taken_out(harness):
    # only the proof left behind is caught: an entry taken out with its proof
    # verifies (see the test of 3 December below)
    raw, man, _ = _anchored_pack(harness)
    seq = _proven_seq_with_a_gap_after(man)
    cut = json.loads(json.dumps(man))
    cut["audit"]["events"] = [e for e in cut["audit"]["events"] if e["seq"] != seq]
    with pytest.raises(vp.PackRejected, match=f"seq {seq}"):
        vp.verify_pack(_with_manifest(raw, cut))


def _synthetic_pack(n: int):
    """A pack of n entries (seq 1..n, all the owner's), one prepare-mode anchor
    over all of them and a proof for each, built from the anchor lane's own tree
    code. -> manifest"""
    from balm.anchor import merkle

    events, prev = [], engine.ZERO_HASH
    for seq in range(1, n + 1):
        e = {"seq": seq, "ts": "2026-11-07T00:00:00+00:00", "actor_id": "u1",
             "action": "labs.view", "subject_user_id": "u1", "target_type": None,
             "target_id": None, "meta": None, "ip": None, "prev_hash": prev}
        e["hash"] = prev = engine.event_hash(e)
        events.append(e)
    leaves = [bytes.fromhex(e["hash"]) for e in events]
    root = merkle.merkle_root(leaves).hex()
    anchor = {"id": 1, "from_seq": 1, "to_seq": n, "root_hex": root,
              "payload_hex": vp.payload_hex_for(root, n), "mode": "prepare",
              "status": "prepared", "txid": None, "created": "2026-11-07T01:00:00+00:00"}
    proofs = [{"seq": e["seq"], "audit_hash": e["hash"], "leaf_index": i, "tree_size": n,
               "root": root, "path": [p.hex() for p in merkle.inclusion_path(i, leaves)],
               "anchor": {"id": 1, "txid": None, "mode": "prepare", "status": "prepared"}}
              for i, e in enumerate(events)]
    return engine.build_manifest(generated="2026-11-07T02:00:00+00:00", user_id="u1",
                                 files=[], audit_events=events, anchors=[anchor],
                                 proofs=proofs)


def _zip_of(manifest) -> zipfile.ZipFile:
    return zipfile.ZipFile(io.BytesIO(_zip_bytes([("manifest.json", json.dumps(manifest))])))


def test_a_proof_must_sit_where_its_anchor_puts_that_entry():
    man = _synthetic_pack(3)
    assert vp.verify_pack(_zip_of(man))["proofs"] == 3
    # The first entry's path in a tree of 3 also recomputes the root when the
    # tree is said to hold 4 (RFC 6962): only the anchor's own range shows the
    # proof describes a tree the anchor never had.
    forged = json.loads(json.dumps(man))
    forged["proofs"][0]["tree_size"] = 4
    with pytest.raises(vp.PackRejected, match="seq 1"):
        vp.verify_pack(_zip_of(forged))
    # and a proof for an entry the anchor does not cover
    outside = json.loads(json.dumps(man))
    outside["anchors"][0]["from_seq"] = 2
    outside["anchors"][0]["payload_hex"] = vp.payload_hex_for(outside["anchors"][0]["root_hex"], 3)
    with pytest.raises(vp.PackRejected):
        vp.verify_pack(_zip_of(outside))


def test_a_second_entry_with_a_proven_seq_is_refused():
    man = _synthetic_pack(3)
    twin = json.loads(json.dumps(man["audit"]["events"][1]))
    twin["action"] = "records.document_view"
    twin["hash"] = vp.event_hash(twin)
    # listed after the genuine one, the twin would hide behind it
    man["audit"]["events"].insert(1, twin)
    with pytest.raises(vp.PackRejected, match="seq 2"):
        vp.verify_pack(_zip_of(man))


def test_the_pack_checker_says_what_it_cannot_prove(harness, tmp_path, capsys):
    raw, man, _ = _anchored_pack(harness)
    # one anchored entry of the owner's without its proof (a pack holds 100 at most)
    fewer = json.loads(json.dumps(man))
    fewer["proofs"].pop()
    path = tmp_path / "pack.zip"
    z = _with_manifest(raw, fewer)
    path.write_bytes(_zip_bytes((n, z.read(n)) for n in z.namelist()))
    stats = vp.verify_pack(zipfile.ZipFile(path))
    assert stats["unproven"] == 1, stats
    assert vp.verify_file(str(path)) == 0
    out = capsys.readouterr().out
    assert "PACK VERIFIED" in out
    assert "(other accounts)" not in out, "a gap can also be an entry taken out of the pack"
    assert "1 entry inside an anchor has no proof in this pack" in out
    # every anchor here was only prepared on the server: it proves nothing outside BALM
    assert "prove nothing to someone outside BALM" in out


# -------------------------------------------------------- pack-log-drops-newest
def test_a_long_log_keeps_its_newest_entries_and_only_their_proofs(harness):
    member = harness.login("member")
    uid = member.user["id"]
    for _ in range(engine.PACK_MAX_EVENTS + 50):
        core_audit.record(uid, "auth.logout", subject_user_id=uid)
    run_anchor(harness)
    newest = core_audit.record(uid, "auth.login_ok", subject_user_id=uid)

    class Ctx:
        payload = {"blob_ids": [], "include_audit": True}
        user_id = uid
        job_id = "j_" + "0" * 24
        blobs = harness.app.state.blobs

        def progress(self, *a, **k):
            pass

    newest_2000 = sorted(e["seq"] for e in core_audit.for_subject(uid, limit=engine.PACK_MAX_EVENTS))
    res = proof_routes.pack_job_handler(Ctx())
    data = harness.app.state.blobs.get(uid, res["pack_id"])
    z = zipfile.ZipFile(io.BytesIO(data))
    man = json.loads(z.read("manifest.json"))
    seqs = [e["seq"] for e in man["audit"]["events"]]
    assert newest in seqs, "the newest entry must be kept"
    assert seqs == newest_2000
    assert man["truncated"]["audit_events"]["kept_latest"] == engine.PACK_MAX_EVENTS
    assert man["proofs"] and {p["seq"] for p in man["proofs"]} <= set(seqs)
    assert vp.verify_pack(z)["proofs"] == len(man["proofs"])


# ------------------------------------------------------ card-pack-holds-only-files
def test_a_pack_with_nothing_in_it_is_refused(harness):
    member = harness.login("member")
    r = member.post("/api/proof/packs", json={"blob_ids": [], "include_audit": False})
    assert r.status_code == 400, r.text
    uid = member.user["id"]

    class Ctx:
        payload = {"blob_ids": [], "include_audit": False}
        user_id = uid
        job_id = "j_" + "1" * 24
        blobs = harness.app.state.blobs

        def progress(self, *a, **k):
            pass

    with pytest.raises(engine.BadParam):
        proof_routes.pack_job_handler(Ctx())
    assert not [m for m in harness.app.state.blobs.list(uid) if m.kind == "proof_pack"]
    assert not core_timeline.list(uid, cards=["proof"], limit=-1)


# --------------------------------------------------------- pack-file-names-lose-type
NAMES = [
    ("Discharge_Summary_Norfolk_General_Hospital_2025-03-14.pdf", "application/pdf", ".pdf"),
    ("MyChart - After Visit Summary - 2025-04-02 - Synthetic Clinic.pdf", "application/pdf", ".pdf"),
    ("1.2.840.113619.2.55.3.2831164355.786.1515405232.271.dcm", "application/dicom", ".dcm"),
    ("анализ крови.pdf", "application/pdf", ".pdf"),
    ("检验报告.pdf", "application/pdf", ".pdf"),
    ("short.pdf", "application/pdf", ".pdf"),
    ("1.2.840.113619.2.55.3.2831164355.786", "application/dicom", ".dcm"),
    (None, "application/pdf", ".pdf"),
]


@pytest.mark.parametrize("name,mime,ext", NAMES)
def test_a_packed_file_keeps_its_type(name, mime, ext):
    got = engine.sanitize_member_name(name, "b1", mime=mime)
    assert got.endswith(ext), got
    assert len(got) <= 60 and got.isascii() and "/" not in got and not got.startswith(".")
    stem = got[: -len(ext)]
    assert stem and not stem.endswith((".", "-")), got


def test_a_long_name_keeps_its_date_and_type():
    assert engine.sanitize_member_name(
        "Discharge_Summary_Norfolk_General_Hospital_2025-03-14.pdf", "b1",
        mime="application/pdf") == "Discharge_Summary_Norfolk_General_Hospital_2025-03-14.pdf"


def test_the_files_in_a_pack_reach_the_recipient_with_their_type(harness):
    member = harness.login("member")
    uid = member.user["id"]
    blobs = harness.app.state.blobs
    for i, (name, mime, _ext) in enumerate(NAMES[:6]):
        blobs.put(uid, "records_doc", b"SYNTHETIC DOCUMENT %d" % i, mime=mime, name_hint=name)
    # the text BALM read from a document is stored with no name (records/reader.py)
    blobs.put(uid, "records_text", json.dumps({"text": "SYNTHETIC TEXT"}).encode(),
              mime="application/json")
    ids = [r["id"] for r in _ok(member.get("/api/proof/records"))["records"]]
    job = _ok(member.post("/api/proof/packs", json={"blob_ids": ids, "include_audit": False}))["job_id"]
    assert _wait_job(member, job)["status"] == "done"
    z = zipfile.ZipFile(io.BytesIO(member.get(f"/api/proof/packs/{job}?download=1").content))
    members = [n for n in z.namelist() if n.startswith("records/")]
    assert len(members) == 7
    assert sum(n.endswith((".pdf", ".dcm")) for n in members) == 6, members
    assert [n for n in members if n.endswith("-text-read-by-balm.json")], members
    assert vp.verify_pack(z)["files"] == 7


# ---------------------------------------------------- one-time-download-race-500
def test_two_clicks_on_the_one_time_download_never_answer_500(harness, monkeypatch):
    member = harness.login("member")
    uid = member.user["id"]
    harness.app.state.blobs.put(uid, "records_doc", b"SYNTHETIC LETTER", mime="text/plain",
                                name_hint="letter.txt")
    ids = [r["id"] for r in _ok(member.get("/api/proof/records"))["records"]]
    job = _ok(member.post("/api/proof/packs", json={"blob_ids": ids, "include_audit": False}))["job_id"]
    assert _wait_job(member, job)["status"] == "done"
    store = harness.app.state.blobs
    real_get = store.get

    def slow_get(user_id, blob_id):  # a large zip takes a moment to open
        time.sleep(0.3)
        return real_get(user_id, blob_id)

    monkeypatch.setattr(store, "get", slow_get)
    go = threading.Barrier(2)
    got = []

    def click():
        go.wait()
        r = member.get(f"/api/proof/packs/{job}?download=1")
        got.append(r.status_code)

    threads = [threading.Thread(target=click) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(got) == [200, 404], got
    downloads = core_db.get_db().execute(
        "SELECT COUNT(*) AS n FROM proof_pack_downloads WHERE job_id=?", (job,)).fetchone()["n"]
    assert downloads == 1


def test_a_download_that_could_not_be_read_can_be_tried_again(harness, monkeypatch):
    member = harness.login("member")
    uid = member.user["id"]
    harness.app.state.blobs.put(uid, "records_doc", b"SYNTHETIC LETTER", mime="text/plain",
                                name_hint="letter.txt")
    ids = [r["id"] for r in _ok(member.get("/api/proof/records"))["records"]]
    job = _ok(member.post("/api/proof/packs", json={"blob_ids": ids, "include_audit": False}))["job_id"]
    assert _wait_job(member, job)["status"] == "done"
    store = harness.app.state.blobs

    def broken_get(user_id, blob_id):
        raise OSError("synthetic read failure")

    monkeypatch.setattr(store, "get", broken_get)
    assert member.get(f"/api/proof/packs/{job}?download=1").status_code == 500
    monkeypatch.undo()
    assert store.get is not broken_get
    r = member.get(f"/api/proof/packs/{job}?download=1")
    assert r.status_code == 200 and r.content[:2] == b"PK"
    assert member.get(f"/api/proof/packs/{job}?download=1").status_code == 404


# ---------------------------------------------------- failed-packs-never-removable
def test_a_pack_that_could_not_be_built_is_not_listed_on_every_visit(harness):
    member = harness.login("member")
    uid = member.user["id"]
    for i in range(engine.PACK_MAX_FILES + 1):
        harness.app.state.blobs.put(uid, "dicom", b"SYNTHETIC DICOM %d" % i,
                                    mime="application/dicom", name_hint="i%03d.dcm" % i)
    # blob_ids None: what a Care team "Everything" pack sends
    job = _ok(member.post("/api/proof/packs", json={"blob_ids": None, "include_audit": True}))["job_id"]
    assert _wait_job(member, job)["status"] == "failed"
    listed = [p["job_id"] for p in _ok(member.get("/api/proof/packs"))["packs"]]
    assert job not in listed
    # a pack that was built is still listed
    member2 = harness.login("member")
    harness.app.state.blobs.put(member2.user["id"], "records_doc", b"SYNTHETIC",
                                mime="text/plain", name_hint="a.txt")
    ok_job = _ok(member2.post("/api/proof/packs", json={"blob_ids": None}))["job_id"]
    assert _wait_job(member2, ok_job)["status"] == "done"
    assert ok_job in [p["job_id"] for p in _ok(member2.get("/api/proof/packs"))["packs"]]


# -------------------------------------------------------- proof-date-filter-utc
def test_the_date_filter_reads_days_on_the_persons_own_calendar(harness, monkeypatch):
    member = harness.login("member")
    uid = member.user["id"]
    # 01:30 UTC on 22 November is 20:30 on 21 November in New York
    monkeypatch.setattr(core_db, "now_iso", lambda: "2026-11-22T01:30:00+00:00")
    seq = core_audit.record(uid, "labs.view", subject_user_id=uid)
    monkeypatch.undo()
    ny = {"X-BALM-TZ": "America/New_York"}

    def seqs(day, headers=None):
        d = _ok(member.get(f"/api/proof/audit?from={day}&to={day}", headers=dict(headers or {})))
        return [e["seq"] for e in d["events"]]

    assert seq in seqs("2026-11-21", ny)
    assert seq not in seqs("2026-11-22", ny)
    # with no time zone (or an unknown one) the day is the UTC day, as before
    assert seq in seqs("2026-11-22")
    assert seq in seqs("2026-11-22", {"X-BALM-TZ": "Not/AZone"})


def test_filter_events_takes_the_zone():
    ev = {"seq": 7, "ts": "2026-11-22T01:30:00+00:00", "action": "labs.view", "actor_id": "u1"}
    page, _ = engine.filter_events([ev], user_id="u1", kind=None, actor=None,
                                   date_from="2026-11-21", date_to="2026-11-21",
                                   before=None, limit=50, tz="America/New_York")
    assert [e["seq"] for e in page] == [7]
    page, _ = engine.filter_events([ev], user_id="u1", kind=None, actor=None,
                                   date_from="2026-11-21", date_to="2026-11-21",
                                   before=None, limit=50)
    assert page == []


# ---------------------------------------------------- prepare-only-promises-publishing
def test_a_prepare_mode_pack_promises_no_publishing():
    for env in ("prod", "dev"):
        readme = engine.build_readme(manifest_sha256="0" * 64, n_files=1, total_bytes=1,
                                     mode="prepare", env=env, generated="2026-11-24T00:00:00+00:00")
        assert "In prod mode each checkpoint carries a txid" not in readme
        assert "NOT broadcast" in readme
        assert "prove nothing to someone outside BALM" in readme
    published = engine.build_readme(manifest_sha256="0" * 64, n_files=1, total_bytes=1,
                                    mode="mainnet", env="prod", generated="t")
    assert "txid" in published and "broadcast" in published


# ------------------------------------------- review of 3 December 2026 (E41)
def _flat(text: str) -> str:
    return " ".join(text.split())


TAKEN_OUT = ("Any entry, proven or not, can be taken out together with its proof and leaves "
             "at most a gap.")
NOT_ALL = "This check does not show that the pack holds all of your entries."


def test_an_entry_taken_out_with_its_proof_still_verifies_and_the_checker_says_so(
        harness, tmp_path, capsys):
    raw, man, _ = _anchored_pack(harness)
    whole = vp.verify_pack(zipfile.ZipFile(io.BytesIO(raw)))
    seq = _proven_seq_with_a_gap_after(man)
    cut = json.loads(json.dumps(man))
    cut["audit"]["events"] = [e for e in cut["audit"]["events"] if e["seq"] != seq]
    cut["proofs"] = [p for p in cut["proofs"] if p["seq"] != seq]
    z = _with_manifest(raw, cut)
    path = tmp_path / "cut.zip"
    path.write_bytes(_zip_bytes((n, z.read(n)) for n in z.namelist()))
    # nothing in the pack shows the entry was ever there: it verifies
    stats = vp.verify_pack(zipfile.ZipFile(path))
    assert (stats["events"], stats["proofs"]) == (whole["events"] - 1, whole["proofs"] - 1)
    assert stats["unproven"] == 0 and stats["gaps"] <= whole["gaps"] + 1
    assert vp.verify_file(str(path)) == 0
    out = _flat(capsys.readouterr().out)
    assert "PACK VERIFIED" in out
    # so the checker, which is copied into every pack, says it cannot show this
    assert TAKEN_OUT in out and NOT_ALL in out
    assert "one taken out of the pack would leave a gap" not in out, "true of proven entries too"
    # the same sentence is in the checker's own header and in the pack's README
    assert TAKEN_OUT in _flat(vp.__doc__) and NOT_ALL in _flat(vp.__doc__)
    readme = _flat(zipfile.ZipFile(io.BytesIO(raw)).read("README.txt").decode())
    assert TAKEN_OUT in readme and NOT_ALL in readme


def test_an_entry_whose_anchor_is_not_listed_in_the_pack_is_not_called_unanchored(
        harness, tmp_path, capsys):
    """An anchor an hour passes 500 in three weeks; a pack lists the newest 500."""
    from balm.anchor import service as anchor_service

    member = harness.login("member")
    uid = member.user["id"]
    for _ in range(505):
        core_audit.record(uid, "labs.view", subject_user_id=uid)
        run_anchor(harness)

    class Ctx:
        payload = {"blob_ids": [], "include_audit": True}
        user_id = uid
        job_id = "j_" + "2" * 24
        blobs = harness.app.state.blobs

        def progress(self, *a, **k):
            pass

    res = proof_routes.pack_job_handler(Ctx())
    data = harness.app.state.blobs.get(uid, res["pack_id"])
    path = tmp_path / "pack.zip"
    path.write_bytes(data)
    z = zipfile.ZipFile(io.BytesIO(data))
    man = json.loads(z.read("manifest.json"))
    con = core_db.get_db()
    assert len(man["anchors"]) == 500
    assert con.execute("SELECT COUNT(*) AS n FROM anchor_anchors").fetchone()["n"] > 500
    oldest_listed = min(a["from_seq"] for a in man["anchors"])
    older = [e["seq"] for e in man["audit"]["events"] if e["seq"] < oldest_listed]
    assert older, "the pack holds entries older than its oldest listed anchor"
    # each of them is anchored on the server
    assert all(anchor_service.anchor_covering(con, s) is not None for s in older)
    stats = vp.verify_pack(z)
    assert stats["unanchored"] >= len(older)
    assert vp.verify_file(str(path)) == 0
    out = _flat(capsys.readouterr().out)
    n = stats["unanchored"]
    assert f"{n} entries are not covered by an anchor in this pack" in out
    assert out.count("not covered by an anchor") == out.count("not covered by an anchor in this pack")
    assert "may still be anchored on the BALM server" in out
    readme = _flat(z.read("README.txt").decode())
    assert "not covered by an anchor in this pack" in readme
    assert "may still be anchored on the BALM server" in readme


def test_the_pack_checker_refuses_entries_about_another_account(harness):
    a = harness.login("member")
    b = harness.login("member")
    for ac in (a, b):
        for _ in range(3):
            core_audit.record(ac.user["id"], "labs.view", subject_user_id=ac.user["id"])
    run_anchor(harness)
    packs = []
    for ac in (a, b):
        job = _ok(ac.post("/api/proof/packs", json={"blob_ids": [], "include_audit": True}))["job_id"]
        assert _wait_job(ac, job)["status"] == "done"
        raw = ac.get(f"/api/proof/packs/{job}?download=1").content
        packs.append((raw, json.loads(zipfile.ZipFile(io.BytesIO(raw)).read("manifest.json"))))
    (raw_a, man_a), (_raw_b, man_b) = packs
    assert vp.verify_pack(zipfile.ZipFile(io.BytesIO(raw_a)))["proofs"] > 0
    # account B's entries and proofs under account A's name
    forged = json.loads(json.dumps(man_a))
    forged["audit"]["events"] = man_b["audit"]["events"]
    forged["proofs"] = man_b["proofs"]
    with pytest.raises(vp.PackRejected, match="another account"):
        vp.verify_pack(_with_manifest(raw_a, forged))
