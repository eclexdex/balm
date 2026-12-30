"""Proof building + the standalone offline verifier, incl. tamper rejection."""
import copy
import json

import pytest

from balm.anchor import keys as keys_mod  # noqa: F401
from balm.anchor.service import AnchorSettings, build_proof, run_once
from balm.anchor.verify_proof import (ProofRejected, payload_hex_for,
                                      verify_proof, verify_path)

from anchor_conftest import FakeOkTransport, add_events


@pytest.fixture()
def anchored(deps, fakedb, tmpdir):
    add_events(fakedb, 6)  # subjects alternate u1 / None
    run_once(deps, AnchorSettings(mode="prepare", data_dir=str(tmpdir)))
    return deps


class TestBuildProof:
    def test_shape_exact_fields(self, anchored):
        proof = build_proof(anchored, 4, "u1")  # seq 4 subject u1
        assert set(proof) == {"seq", "audit_hash", "leaf_index", "tree_size",
                              "root", "path", "anchor"}
        assert set(proof["anchor"]) == {"id", "txid", "mode", "status"}
        assert proof["seq"] == 4
        assert proof["leaf_index"] == 3 and proof["tree_size"] == 6
        assert len(proof["path"]) == 3
        assert all(len(p) == 64 for p in proof["path"])

    def test_leaf_index_is_offset_from_from_seq(self, anchored):
        add_events(anchored.db, 2, first_seq=100)  # 100 even -> subject u1
        run_once(anchored, AnchorSettings(mode="prepare", data_dir="."))
        proof = build_proof(anchored, 100, "u1")
        assert proof["leaf_index"] == 0 and proof["tree_size"] == 2

    def test_wrong_subject_returns_none(self, anchored):
        assert build_proof(anchored, 3, "u1") is None   # seq3 subject None
        assert build_proof(anchored, 5, "u2") is None   # subject u1, caller u2

    def test_missing_seq_returns_none(self, anchored):
        assert build_proof(anchored, 999, "u1") is None

    def test_unanchored_seq_returns_none(self, deps, fakedb, tmpdir):
        add_events(fakedb, 2)
        # no run_once: nothing anchored yet
        assert build_proof(deps, 2, "u1") is None


class TestOfflineVerifier:
    def _proof(self, anchored, seq=4, caller="u1"):
        p = build_proof(anchored, seq, caller)
        assert p is not None
        return p

    def test_accepts_service_proof(self, anchored):
        info = verify_proof(self._proof(anchored))
        assert info["seq"] == 4 and info["tree_size"] == 6
        assert info["anchor"]["status"] == "prepared"

    def test_accepts_proof_from_broadcast_anchor(
            self, anchored, fakedb, tmpdir, anchor_key):
        addr = anchor_key.address(network=anchor_key.network)
        keys_mod.save_utxo(tmpdir, keys_mod.UtxoState(
            txid="cc" * 32, vout=0, satoshis=100_000, address=addr))
        add_events(fakedb, 2, first_seq=50)
        run_once(anchored, AnchorSettings(mode="testnet", data_dir=str(tmpdir),
                                          network="testnet"),
                 transports=[FakeOkTransport()])
        proof = build_proof(anchored, 50, "u1")
        assert proof is not None and proof["anchor"]["status"] == "broadcast"
        assert verify_proof(proof)["anchor"]["txid"] == proof["anchor"]["txid"]

    @pytest.mark.parametrize("field,new", [("audit_hash", None), ("root", None),
                                           ("leaf_index", +1), ("tree_size", 4)])
    def test_rejects_tampered_scalars(self, anchored, field, new):
        p = copy.deepcopy(self._proof(anchored))
        if new is None:
            p[field] = ("00" if field == "audit_hash" else "11") * 32
        else:
            p[field] = p[field] + new
        with pytest.raises(ProofRejected):
            verify_proof(p)

    def test_rejects_tampered_path_element(self, anchored):
        p = copy.deepcopy(self._proof(anchored))
        p["path"][0] = "22" * 32
        with pytest.raises(ProofRejected, match="recompute"):
            verify_proof(p)

    def test_rejects_dropped_path_element(self, anchored):
        p = copy.deepcopy(self._proof(anchored))
        p["path"] = p["path"][:-1]
        with pytest.raises(ProofRejected):
            verify_proof(p)

    def test_rejects_reordered_path(self, anchored):
        p = copy.deepcopy(self._proof(anchored))
        p["path"] = list(reversed(p["path"]))
        with pytest.raises(ProofRejected):
            verify_proof(p)

    def test_rejects_missing_fields(self, anchored):
        p = self._proof(anchored)
        for field in ("seq", "audit_hash", "leaf_index", "tree_size", "root",
                      "path", "anchor"):
            q = copy.deepcopy(p)
            del q[field]
            with pytest.raises(ProofRejected, match="missing"):
                verify_proof(q)

    def test_rejects_non_hex(self, anchored):
        p = copy.deepcopy(self._proof(anchored))
        p["audit_hash"] = "zz" * 32
        with pytest.raises(ProofRejected, match="hex"):
            verify_proof(p)

    def test_rejects_path_entry_wrong_length(self, anchored):
        p = copy.deepcopy(self._proof(anchored))
        p["path"][0] = "ab" * 31
        with pytest.raises(ProofRejected, match="32 bytes"):
            verify_proof(p)

    def test_verify_path_leafhash_applied(self):
        # the standalone verifier must apply the 0x00 leaf-hash step
        import hashlib
        leaf = hashlib.sha256(b"data").digest()
        root = hashlib.sha256(b"\x00" + leaf).digest()
        assert verify_path(leaf, 0, 1, [], root)
        assert not verify_path(hashlib.sha256(b"other").digest(), 0, 1, [], root)

    def test_payload_hex_for_derivation(self):
        assert payload_hex_for("ab" * 32, 7) == ("42414c4d01" + "ab" * 32 +
                                                 "0000000000000007")


class TestVerifierCli:
    def test_verify_command_valid(self, anchored, tmpdir, capsys):
        from balm.anchor.cli import main
        path = f"{tmpdir}/proof.json"
        with open(path, "w") as f:
            json.dump(build_proof(anchored, 4, "u1"), f)
        assert main(["verify", path]) == 0
        out = capsys.readouterr().out
        assert "PROOF VERIFIED" in out

    def test_verify_command_tampered(self, anchored, tmpdir, capsys):
        from balm.anchor.cli import main
        p = build_proof(anchored, 4, "u1")
        p["audit_hash"] = "00" * 32
        path = f"{tmpdir}/bad.json"
        with open(path, "w") as f:
            json.dump(p, f)
        assert main(["verify", path]) == 1
        assert "REJECTED" in capsys.readouterr().err

    def test_verify_command_usage(self, capsys):
        from balm.anchor.cli import main
        with pytest.raises(SystemExit) as exc:
            main(["verify"])
        assert exc.value.code == 2

    def test_standalone_script_runs_without_venv(self, anchored, tmpdir):
        # run the verifier with the system python3 (stdlib only, no bsv-sdk)
        import os
        import subprocess
        p = build_proof(anchored, 4, "u1")
        path = os.path.join(tmpdir, "proof.json")
        with open(path, "w") as f:
            json.dump(p, f)
        script = os.path.join(os.path.dirname(os.path.dirname(
            os.path.dirname(os.path.abspath(__file__)))),
            "balm", "anchor", "verify_proof.py")
        r = subprocess.run(
            ["/usr/bin/python3", script, path],
            capture_output=True, text=True, timeout=60)
        if r.returncode != 0 and "No such file" in r.stderr:
            pytest.skip("system python3 unavailable")
        assert "PROOF VERIFIED" in r.stdout, r.stderr
        # and a tampered one is rejected there too
        p["root"] = "11" * 32
        path2 = os.path.join(tmpdir, "bad.json")
        with open(path2, "w") as f:
            json.dump(p, f)
        r2 = subprocess.run(
            ["/usr/bin/python3", script, path2],
            capture_output=True, text=True, timeout=60)
        assert r2.returncode == 1 and "REJECTED" in r2.stderr
