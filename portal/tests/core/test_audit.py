"""Audit chain: hashes, triggers, mirror, tamper detection (§3)."""
from __future__ import annotations

import json
import sqlite3

import pytest

from balm.core import audit
from core_conftest import mkuser


def test_record_and_verify_chain(core):
    uid = mkuser()
    for i in range(5):
        audit.record(uid, "labs.view", subject_user_id=uid, meta={"n": i})
    res = audit.verify_chain()
    assert res.ok and res.checked == 5 and res.first_bad_seq is None


def test_action_must_match_regex(core):
    with pytest.raises(audit.AuditMetaError):
        audit.record("u", "NotAn.Action")
    with pytest.raises(audit.AuditMetaError):
        audit.record("u", "no_dot_here")
    with pytest.raises(audit.AuditMetaError):
        audit.record("u", "ok.action_with_CAPS")


def test_meta_value_rules(core):
    ok_metas = [{"a": 1}, {"b": 1.5}, {"c": True}, {"d": "ok-value.1:x"},
                {"e": ""[:0] + "A" * 64}]
    for m in ok_metas:
        audit.record("u", "test.ok", meta=m)
    bad_metas = [
        {"x": [1, 2]},             # list value
        {"x": {"y": 1}},           # dict value
        {"x": " spaces not ok"},   # space
        {"x": "A" * 65},           # too long
        {"x": "line\nbreak"},      # newline
        {"bad key!": 1},           # bad key
    ]
    for m in bad_metas:
        with pytest.raises(audit.AuditMetaError):
            audit.record("u", "test.ok", meta=m)


def test_chain_hash_and_prev_link(core):
    uid = mkuser()
    audit.record(uid, "a.first", meta={"i": 1})
    audit.record(uid, "a.second", meta={"i": 2})
    con = audit.db.get_db()
    rows = con.execute("SELECT * FROM audit_log ORDER BY seq").fetchall()
    assert rows[0]["prev_hash"] == "0" * 64
    assert rows[1]["prev_hash"] == rows[0]["hash"]
    ev, stored = audit._row_event(rows[0])
    import hashlib

    calc = hashlib.sha256(audit.canonical(ev).encode("ascii")).hexdigest()
    assert calc == rows[0]["hash"]


def test_ip_is_hmac_not_plaintext(core):
    uid = mkuser()
    audit.record(uid, "auth.login_ok", ip="203.0.113.9")
    con = audit.db.get_db()
    row = con.execute("SELECT ip_hmac FROM audit_log").fetchone()
    assert row["ip_hmac"] and row["ip_hmac"] != "203.0.113.9"
    assert len(row["ip_hmac"]) == 64


def test_triggers_block_update_and_delete(core):
    uid = mkuser()
    audit.record(uid, "t.one")
    con = audit.db.get_db()
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        con.execute("UPDATE audit_log SET action='t.forged'")
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        con.execute("DELETE FROM audit_log WHERE seq=1")


def test_verify_detects_tampered_row(core):
    uid = mkuser()
    audit.record(uid, "v.one", meta={"i": 1})
    audit.record(uid, "v.two", meta={"i": 2})
    # simulate an attacker with direct sqlite access: drop trigger, mutate row
    raw = sqlite3.connect(str(core["data"] / "balm.db"))
    raw.execute("DROP TRIGGER audit_no_update")
    raw.execute("UPDATE audit_log SET action='v.forged' WHERE seq=2")
    raw.commit()
    raw.close()
    res = audit.verify_chain()
    assert res.ok is False
    assert res.first_bad_seq == 2


def test_verify_detects_tampered_mirror_line(core):
    uid = mkuser()
    audit.record(uid, "m.one")
    audit.record(uid, "m.two")
    f = next((core["data"] / "audit").glob("audit-*.jsonl"))
    lines = f.read_text().splitlines()
    obj = json.loads(lines[0])
    obj["action"] = "m.forged"
    lines[0] = json.dumps(obj, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=True)
    f.write_text("\n".join(lines) + "\n")
    res = audit.verify_chain()
    assert res.ok is False and res.first_bad_seq == 1


def test_mirror_line_matches_canonical_event(core):
    uid = mkuser()
    seq = audit.record(uid, "mm.one", meta={"k": "v"})
    f = next((core["data"] / "audit").glob("audit-*.jsonl"))
    line = f.read_text().splitlines()[-1]
    obj = json.loads(line)
    assert obj["seq"] == seq and obj["hash"]
    assert line == audit.canonical(obj)  # stored canonical


def test_verify_from_seq(core):
    uid = mkuser()
    for i in range(4):
        audit.record(uid, "f.one", meta={"i": i})
    res = audit.verify_chain(from_seq=3)
    assert res.ok and res.checked == 2


def test_for_subject_and_before_seq(core):
    u1 = mkuser("u_audit_a")
    u2 = mkuser("u_audit_b")
    audit.record(u1, "x.one", subject_user_id=u1)
    audit.record(u2, "x.one", subject_user_id=u2)
    audit.record(u1, "x.two", subject_user_id=u1)
    evts = audit.for_subject(u1, limit=10)
    assert len(evts) == 2
    assert all(e["subject_user_id"] == u1 for e in evts)
    older = audit.for_subject(u1, limit=10, before_seq=evts[0]["seq"])
    assert len(older) == 1 and older[0]["seq"] < evts[0]["seq"]


def test_concurrent_records_stay_consistent(core):
    """Parallel record() calls (separate threads/connections) keep the chain
    intact — BEGIN IMMEDIATE serializes the read-modify-write."""
    import threading

    from balm.core import db as db_mod

    errors = []

    def worker():
        try:
            for _ in range(5):
                audit.record("u", "cc.write", meta={"t": 1})
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    res = audit.verify_chain()
    assert res.ok and res.checked == 20
