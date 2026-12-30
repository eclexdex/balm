"""Lane API tests through the core harness (auth, roles, isolation, audit)."""
import json
import os
import sys

import pytest

HERE = os.path.abspath(os.path.dirname(__file__))
ALPHA = os.path.abspath(os.path.join(HERE, "..", ".."))

balm_testing = pytest.importorskip(
    "balm.testing", reason="core harness (M0) required"
)


@pytest.fixture(scope="module")
def harness():
    # module-scoped: core re-registers lane migrations per create_app, so a
    # second harness in one process trips schema_migrations UNIQUE
    from balm.lanes.anchor import LANE
    from balm.testing import make_harness

    h = make_harness(lanes=[LANE])
    yield h
    h.close()


def _subject_events(h, user_id, n=3):
    """Create n audit events whose subject is user_id (via core audit)."""
    from balm.core import audit as audit_mod
    for i in range(n):
        audit_mod.record(
            actor_id=user_id, action="labs.view", subject_user_id=user_id,
            target_type="lab", target_id=f"l{i}",
            meta={"i": i, "k": "v"},
        )


class TestAnchorLaneApi:
    def test_routes_mounted(self, harness):
        admin = harness.admin()
        r = admin.get("/api/anchor/status")
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] and body["data"]["mode"] == "prepare"
        assert body["data"]["last_anchor"] is None

    def test_auth_required(self, harness):
        r = harness.client.get("/api/anchor/status")
        assert r.status_code == 401

    def test_member_cannot_run_or_list(self, harness):
        member = harness.login("member")
        assert member.get("/api/anchor/anchors").status_code == 403
        assert member.post("/api/anchor/run").status_code == 403
        assert member.get("/api/anchor/status").status_code == 403

    def test_admin_run_records_anchor_and_audits(self, harness):
        admin = harness.admin()
        _subject_events(harness, admin.user["id"], n=4)
        r = admin.post("/api/anchor/run")
        assert r.status_code == 200
        data = r.json()["data"]
        assert data["created"] == 1 and data["status"] == "prepared"
        assert data["count"] >= 4

        listed = admin.get("/api/anchor/anchors").json()["data"]["anchors"]
        assert listed and listed[0]["status"] == "prepared"
        assert len(bytes.fromhex(listed[0]["payload_hex"])) == 45

        # audit rows for anchor.created exist with §3-valid action names
        from balm.core import db as db_mod
        con = db_mod.get_db()
        rows = con.execute(
            "SELECT action, meta_json FROM audit_log WHERE action LIKE"
            " 'anchor.%' ORDER BY seq"
        ).fetchall()
        assert [r_["action"] for r_ in rows] == ["anchor.created"]
        meta = json.loads(rows[0]["meta_json"])
        assert set(meta) == {"id", "from", "to", "count", "mode", "status"}

        st = admin.get("/api/anchor/status").json()["data"]
        assert st["last_to_seq"] == listed[0]["to_seq"]

    def test_second_run_no_new_rows(self, harness):
        # ERRATA E5: the first run's own anchor.created audit row is the only
        # new row, so the second run must create NOTHING (no anchor row, no
        # audit event) — otherwise an idle deployment anchors every hour
        # forever.
        from balm.core import db as db_mod

        admin = harness.admin()
        _subject_events(harness, admin.user["id"], n=1)
        first = admin.post("/api/anchor/run").json()["data"]
        assert first["created"] == 1

        con = db_mod.get_db()
        anchors_before = admin.get("/api/anchor/anchors"
                                   ).json()["data"]["anchors"]
        audit_before = con.execute(
            "SELECT COUNT(*) c FROM audit_log WHERE action LIKE 'anchor.%'"
        ).fetchone()["c"]

        second = admin.post("/api/anchor/run").json()["data"]
        assert second["created"] == 0
        assert "anchor.*" in second["reason"]

        anchors_after = admin.get("/api/anchor/anchors").json()["data"]["anchors"]
        assert len(anchors_after) == len(anchors_before)  # no anchor row
        audit_after = con.execute(
            "SELECT COUNT(*) c FROM audit_log WHERE action LIKE 'anchor.%'"
        ).fetchone()["c"]
        assert audit_after == audit_before  # no audit row

    def test_skipped_tail_covered_by_next_real_run(self, harness):
        # E5 counterpart: the skipped anchor.created row must be inside the
        # next real run's tree as soon as any member event arrives.
        # Self-contained: does not depend on the previous test's db state
        # (each harness.admin()/login() appends its own consent rows).
        from balm.core import db as db_mod

        admin = harness.admin()
        _subject_events(harness, admin.user["id"], n=1)
        assert admin.post("/api/anchor/run").json()["data"]["created"] == 1
        assert admin.post("/api/anchor/run").json()["data"]["created"] == 0  # skip

        con = db_mod.get_db()
        tail = con.execute(
            "SELECT seq, action FROM audit_log WHERE seq >"
            " (SELECT COALESCE(MAX(to_seq), 0) FROM anchor_anchors)"
            " ORDER BY seq"
        ).fetchall()
        assert [r["action"] for r in tail] == ["anchor.created"]
        tail_seq = tail[0]["seq"]

        _subject_events(harness, admin.user["id"], n=1)
        r = admin.post("/api/anchor/run").json()["data"]
        assert r["created"] == 1
        assert r["from_seq"] == tail_seq  # earlier anchor.created covered
        assert r["to_seq"] > tail_seq

    def test_proof_for_own_event_verifies_offline(self, harness):
        member = harness.login("member")
        _subject_events(harness, member.user["id"], n=5)
        admin = harness.admin()
        admin.post("/api/anchor/run")

        seq = None
        from balm.core import db as db_mod
        seq = db_mod.get_db().execute(
            "SELECT MIN(seq) m FROM audit_log WHERE subject_user_id=?",
            (member.user["id"],),
        ).fetchone()["m"]
        assert seq is not None
        r = member.get(f"/api/anchor/proof/{seq}")
        assert r.status_code == 200
        proof = r.json()["data"]
        assert set(proof) == {"seq", "audit_hash", "leaf_index", "tree_size",
                              "root", "path", "anchor"}

        from balm.anchor.verify_proof import verify_proof
        assert verify_proof(proof)["seq"] == seq

    def test_proof_isolation_other_user_404(self, harness):
        alice = harness.login("member")
        bob = harness.login("member")
        _subject_events(harness, alice.user["id"], n=2)
        harness.admin().post("/api/anchor/run")
        from balm.core import db as db_mod
        con = db_mod.get_db()
        seq = con.execute(
            "SELECT MIN(seq) m FROM audit_log WHERE subject_user_id=?",
            (alice.user["id"],),
        ).fetchone()["m"]
        assert seq is not None
        # bob asks for alice's event: 404, and never a hint it exists
        r = bob.get(f"/api/anchor/proof/{seq}")
        assert r.status_code == 404
        assert r.json()["error"]["code"] == "not_found"
        # alice can get it
        assert alice.get(f"/api/anchor/proof/{seq}").status_code == 200

    def test_proof_unanchored_404(self, harness):
        member = harness.login("member")
        _subject_events(harness, member.user["id"], n=1)
        from balm.core import db as db_mod
        con = db_mod.get_db()
        seq = con.execute(
            "SELECT MIN(seq) m FROM audit_log WHERE subject_user_id=?",
            (member.user["id"],),
        ).fetchone()["m"]
        r = member.get(f"/api/anchor/proof/{seq}")
        assert r.status_code == 404

    def test_proof_unknown_seq_404(self, harness):
        member = harness.login("member")
        assert member.get("/api/anchor/proof/99999").status_code == 404

    def test_proof_bad_seq_400(self, harness):
        member = harness.login("member")
        assert member.get("/api/anchor/proof/zero").status_code == 400
        assert member.get("/api/anchor/proof/-1").status_code == 400

    def test_broadcast_mode_refuses_without_key(self, harness, monkeypatch):
        # a second harness would double-register migrations; instead adapt the
        # running one by overriding env for the *next* settings build
        monkeypatch.setenv("BALM_ANCHOR_MODE", "testnet")
        # AnchorSettings.from_core reads rc.settings.anchor_mode (already
        # built), so this run stays in prepare mode; assert the refusal path
        # directly through the service with the harness data_dir instead.
        from balm.anchor.service import AnchorSettings, run_once
        from balm.lanes.anchor.routes import _CoreDeps
        admin = harness.admin()

        class Rc:  # minimal rc-shaped stub carrying the harness db
            pass

        rc = Rc()
        rc.db = __import__("balm.core.db", fromlist=["get_db"]).get_db()

        class _Audit:
            def __init__(self, con):
                self.con = con

            def audit(self, action, meta=None):
                from balm.core import audit as audit_mod
                audit_mod.record(None, action, meta=meta)

        rc.audit = _Audit(rc.db).audit
        s = AnchorSettings(mode="testnet", data_dir=harness.settings.data_dir,
                           network="testnet")
        _subject_events(harness, admin.user["id"], n=1)
        out = run_once(_CoreDeps(rc), s)
        assert out["created"] == 0 and "anchor key file missing" in out["refused"]
