"""Proof engine unit tests: chain slice verify, filters, anchor view,
pack naming/manifest, param checkers."""
from __future__ import annotations

import pytest

from balm.lanes.proof import engine


def _ev(seq, prev, *, action="labs.view", actor="u1", subject="u1",
        ts="2026-11-07T10:00:00Z", meta=None):
    ev = {"seq": seq, "ts": ts, "actor_id": actor, "action": action,
          "subject_user_id": subject, "target_type": None, "target_id": None,
          "meta": meta, "ip": None, "prev_hash": prev}
    ev["hash"] = engine.event_hash(ev)
    return ev


# ------------------------------------------------------------- hash parity
def test_event_hash_matches_core_audit_format():
    import hashlib
    import json

    ev = {"seq": 3, "ts": "2026-11-07T01:02:03Z", "actor_id": "u1",
          "action": "labs.view", "subject_user_id": "u1",
          "target_type": None, "target_id": None,
          "meta": {"panel": "cbc"}, "ip": "ab" * 32,
          "prev_hash": "cd" * 32}
    want = hashlib.sha256(json.dumps(
        ev, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        .encode("ascii")).hexdigest()
    assert engine.event_hash(ev) == want


def test_event_hash_ignores_hash_key():
    ev = _ev(1, engine.ZERO_HASH)
    ev2 = dict(ev)
    ev2["hash"] = "ff" * 32
    assert engine.event_hash(ev) == engine.event_hash(ev2)


# ------------------------------------------------------------ chain slice
def test_chain_slice_ok_contiguous():
    e1 = _ev(1, engine.ZERO_HASH)
    e2 = _ev(2, e1["hash"])
    e3 = _ev(3, e2["hash"])
    r = engine.chain_slice_ok([e3, e1, e2])  # unsorted input
    assert r["ok"] and r["checked"] == 3 and r["links"] == 2
    assert r["gaps"] == 0 and r["first_bad_seq"] is None


def test_chain_slice_ok_with_gap():
    e1 = _ev(1, engine.ZERO_HASH)
    e5 = _ev(5, "ee" * 32)  # gap: rows 2-4 belong to someone else
    e6 = _ev(6, e5["hash"])
    r = engine.chain_slice_ok([e1, e5, e6])
    assert r["ok"] and r["checked"] == 3
    assert r["gaps"] == 1 and r["links"] == 1


def test_chain_slice_detects_tampered_hash():
    e1 = _ev(1, engine.ZERO_HASH)
    e2 = _ev(2, e1["hash"])
    bad = dict(e2)
    bad["action"] = "labs.altered"  # hash no longer matches content
    r = engine.chain_slice_ok([e1, bad])
    assert not r["ok"] and r["first_bad_seq"] == 2


def test_chain_slice_detects_broken_link():
    e1 = _ev(1, engine.ZERO_HASH)
    e2 = _ev(2, "00" * 32)  # wrong prev_hash, own hash still self-consistent
    r = engine.chain_slice_ok([e1, e2])
    assert not r["ok"] and r["first_bad_seq"] == 2


def test_chain_slice_seq1_must_link_zero():
    e1 = _ev(1, "ab" * 32)
    r = engine.chain_slice_ok([e1])
    assert not r["ok"] and r["first_bad_seq"] == 1


def test_chain_slice_first_event_prev_accepted():
    e7 = _ev(7, "zz" * 32)  # boundary: row 6 is another account's
    assert engine.chain_slice_ok([e7])["ok"]


# -------------------------------------------------------------- filtering
def test_checkers_valid_and_invalid():
    assert engine.check_kind("labs.") == "labs."
    assert engine.check_kind(None) is None
    with pytest.raises(engine.BadParam):
        engine.check_kind("Labs!")  # uppercase/charset
    with pytest.raises(engine.BadParam):
        engine.check_kind("../etc")
    assert engine.check_actor("ME ") == "me"
    with pytest.raises(engine.BadParam):
        engine.check_actor("admin")
    assert engine.check_date("2026-11-07", "from") == "2026-11-07"
    with pytest.raises(engine.BadParam):
        engine.check_date("2026-13-07", "from")
    assert engine.check_limit(None) == 50
    assert engine.check_limit("200") == 200
    with pytest.raises(engine.BadParam):
        engine.check_limit("201")
    with pytest.raises(engine.BadParam):
        engine.check_limit("x")
    assert engine.check_before("41") == 41
    with pytest.raises(engine.BadParam):
        engine.check_before("0")


def test_filter_events_kind_actor_dates_cursor():
    evs = [
        _ev(1, engine.ZERO_HASH, action="auth.login", actor="u1", ts="2026-11-01T09:00:00Z"),
        _ev(2, engine.ZERO_HASH, action="labs.view", actor="u1", ts="2026-11-02T09:00:00Z"),
        _ev(3, engine.ZERO_HASH, action="labs.view", actor="admin-1", subject="u1",
            ts="2026-11-03T09:00:00Z"),
        _ev(4, engine.ZERO_HASH, action="swarm.run", actor="admin-1", subject="u1",
            ts="2026-12-01T09:00:00Z"),
    ]
    page, more = engine.filter_events(evs, user_id="u1", kind="labs.",
                                      actor=None, date_from=None,
                                      date_to=None, before=None, limit=50)
    assert [e["seq"] for e in page] == [3, 2]
    assert not more

    page, _ = engine.filter_events(evs, user_id="u1", kind=None,
                                   actor="me", date_from=None,
                                   date_to=None, before=None, limit=50)
    assert [e["seq"] for e in page] == [2, 1]

    page, _ = engine.filter_events(evs, user_id="u1", kind=None,
                                   actor="others", date_from=None,
                                   date_to=None, before=None, limit=50)
    assert [e["seq"] for e in page] == [4, 3]

    page, _ = engine.filter_events(evs, user_id="u1", kind=None, actor=None,
                                   date_from="2026-11-02",
                                   date_to="2026-11-30", before=None,
                                   limit=50)
    assert [e["seq"] for e in page] == [3, 2]

    page, more = engine.filter_events(evs, user_id="u1", kind=None,
                                      actor=None, date_from=None,
                                      date_to=None, before=4, limit=1)
    assert [e["seq"] for e in page] == [3] and more


def test_actor_label():
    assert engine.actor_label({"actor_id": "u1"}, "u1") == "you"
    assert engine.actor_label({"actor_id": "admin"}, "u1") == "someone else"
    assert engine.actor_label({"actor_id": None}, "u1") == "system"


# ------------------------------------------------------------ anchor view
def test_user_anchor_view_covering_and_pending():
    anchors = [
        {"id": 2, "from_seq": 20, "to_seq": 40, "root_hex": "b" * 64,
         "payload_hex": "bb" * 45, "mode": "prepare", "status": "prepared",
         "txid": None, "created": "2026-11-07T02:00:00Z"},
        {"id": 1, "from_seq": 1, "to_seq": 10, "root_hex": "a" * 64,
         "payload_hex": "aa" * 45, "mode": "prepare", "status": "prepared",
         "txid": None, "created": "2026-11-07T01:00:00Z"},
    ]
    v = engine.user_anchor_view([5, 6, 9, 25, 41, 42], anchors,
                                mode="prepare", env="dev")
    assert v["mode"] == "prepare" and v["dev_mode"] is True
    assert v["my_events"] == 6 and v["covered"] == 4  # 5,6,9 + 25
    assert v["pending"] == 2  # 41,42 beyond last anchor
    assert v["last_anchored_to_seq"] == 40
    ids = [c["id"] for c in v["checkpoints"]]
    assert ids == [2, 1]  # newest first
    cp2 = v["checkpoints"][0]
    assert cp2["my_events"] == 1 and cp2["my_first_seq"] == 25
    assert cp2["my_provable_seqs"] == [25]


def test_user_anchor_view_no_anchors():
    v = engine.user_anchor_view([3, 4], [], mode="prepare", env="test")
    assert v["checkpoints"] == [] and v["pending"] == 2
    assert v["covered"] == 0 and v["last_anchored_to_seq"] == 0


# --------------------------------------------------------- pack selection
def test_sanitize_member_name_blocks_traversal():
    assert "/" not in engine.sanitize_member_name("../../etc/passwd", "x")
    assert ".." not in engine.sanitize_member_name("..\\..\\win", "x")
    assert engine.sanitize_member_name(None, "b1") == "record"
    assert engine.sanitize_member_name("", "b1") == "record"
    uni = engine.sanitize_member_name("árvíztűrő.png", "b1")
    assert uni.endswith(".png") and uni.isascii() and "/" not in uni
    long = "a" * 300 + ".txt"
    assert len(engine.sanitize_member_name(long, "b1")) <= 60
    assert engine.sanitize_member_name("panel-04.txt", "b1") == "panel-04.txt"
    assert engine.sanitize_member_name(".hidden", "b1") == "hidden"
    assert engine.sanitize_member_name("-.-", "b1") == "record"


def test_member_path_indexed_and_flat():
    assert engine.member_path(0, "a.txt", "b1") == "records/000-a.txt"
    p = engine.member_path(7, None, "BLOB/ID")
    assert p.startswith("records/007-") and "/" not in p[len("records/007-"):]


def test_check_blob_ids():
    assert engine.check_blob_ids(None) is None
    assert engine.check_blob_ids([]) == []
    assert engine.check_blob_ids(["a1", "a1", "b2"]) == ["a1", "b2"]
    with pytest.raises(engine.BadParam):
        engine.check_blob_ids("a1")  # not a list
    with pytest.raises(engine.BadParam):
        engine.check_blob_ids(["../x"])
    with pytest.raises(engine.PackTooLarge):
        engine.check_blob_ids([f"i{i}" for i in range(engine.PACK_MAX_FILES + 1)])


def test_check_pack_selection_caps():
    engine.check_pack_selection([{"size": 1}])
    with pytest.raises(engine.PackTooLarge):
        engine.check_pack_selection(
            [{"size": 1}] * (engine.PACK_MAX_FILES + 1))
    with pytest.raises(engine.PackTooLarge):
        engine.check_pack_selection(
            [{"size": engine.PACK_MAX_BYTES + 1}])


# --------------------------------------------------------------- manifest
def test_build_manifest_shape_and_truncation():
    many = [_ev(i, engine.ZERO_HASH) for i in range(1, engine.PACK_MAX_EVENTS + 5)]
    m = engine.build_manifest(
        generated="2026-11-07T00:00:00Z", user_id="u1",
        files=[{"path": "records/000-a.txt", "blob_id": "b1",
                "kind": "labs", "mime": "text/plain", "size": 10,
                "sha256": "0" * 64, "name": "a.txt"}],
        audit_events=many,
        anchors=[{"id": 1, "from_seq": 1, "to_seq": 9, "root_hex": "a" * 64,
                  "payload_hex": "aa" * 45, "mode": "prepare",
                  "status": "prepared", "txid": None,
                  "created": "2026-11-07T01:00:00Z"}],
        proofs=[{"seq": 2, "audit_hash": "b" * 64, "leaf_index": 1,
                 "tree_size": 9, "root": "a" * 64, "path": [],
                 "anchor": {"id": 1, "txid": None, "mode": "prepare",
                            "status": "prepared"}}])
    assert m["format"] == engine.PACK_FORMAT
    assert len(m["audit"]["events"]) == engine.PACK_MAX_EVENTS
    assert m["audit"]["events"][0]["seq"] == 5  # kept the LATEST
    assert m["audit"]["note"].startswith("earliest events dropped")
    assert m["anchors"][0]["to_seq"] == 9
    assert m["files"][0]["sha256"] == "0" * 64
    m2 = engine.build_manifest(generated="t", user_id="u1", files=[],
                               audit_events=None, anchors=[], proofs=[])
    assert m2["audit"]["included"] is False and m2["audit"]["events"] == []
    assert m2["audit"]["note"] is None


def test_build_readme_honesty():
    r = engine.build_readme(manifest_sha256="f" * 64, n_files=2,
                            total_bytes=100, mode="prepare", env="dev",
                            generated="2026-11-07T00:00:00Z")
    assert "NOT broadcast" in r and "verify_pack.py" in r
    assert "f" * 64 in r
    r2 = engine.build_readme(manifest_sha256="f" * 64, n_files=0,
                             total_bytes=0, mode="testnet", env="prod",
                             generated="t")
    assert "txid" in r2 and "broadcast" in r2
