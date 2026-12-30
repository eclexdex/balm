"""REF-8 fail-closed mirror and chain witnesses, synthetic events only."""
from __future__ import annotations

import json
import hashlib
from typing import Any

import pytest

from balm.core import audit, db


def _seed():
    for i in range(4):
        audit.record(None, "probe.event", meta={"n": i})
    directory = audit._MIRROR_DIR
    assert directory is not None
    return next(directory.glob("audit-*.jsonl"))


@pytest.mark.parametrize("damage", [
    "corrupt_tail", "invalid_utf8", "duplicate", "cross_file_duplicate", "missing_line",
    "missing_file", "mirror_tail_deleted", "db_tail_deleted", "ghost", "blank_line",
    "array", "bool_seq", "string_seq", "float_seq", "negative_seq", "duplicate_json_key",
])
def test_ref8_mirror_tampering_never_skipped(core, damage):
    path = _seed()
    lines = path.read_text().splitlines()
    if damage == "corrupt_tail":
        con = db.get_db()
        con.execute("DROP TRIGGER audit_no_delete")
        con.execute("DELETE FROM audit_log WHERE seq>=3")
        lines[2:] = ["garbage", "{invalid"]
    elif damage == "invalid_utf8":
        path.write_bytes(path.read_bytes() + b"\xff\n")
        assert not audit.verify_chain().ok
        return
    elif damage == "duplicate":
        lines.append(lines[-1])
    elif damage == "cross_file_duplicate":
        (path.parent / "audit-29990101.jsonl").write_text(lines[-1] + "\n")
    elif damage == "missing_line":
        del lines[1]
    elif damage == "missing_file":
        path.unlink()
        assert not audit.verify_chain().ok
        return
    elif damage == "mirror_tail_deleted":
        lines.pop()
    elif damage == "db_tail_deleted":
        con = db.get_db()
        con.execute("DROP TRIGGER audit_no_delete")
        con.execute("DELETE FROM audit_log WHERE seq=4")
    elif damage == "ghost":
        lines.append('{"seq":9}')
    elif damage == "blank_line":
        lines.append("")
    elif damage == "array":
        lines.append("[]")
    elif damage == "duplicate_json_key":
        lines.append('{"seq":9,"seq":4}')
    else:
        seq = {"bool_seq": True, "string_seq": "4", "float_seq": 4.0, "negative_seq": -1}[damage]
        obj = json.loads(lines[-1])
        obj["seq"] = seq
        lines.append(audit.canonical(obj))
    path.write_text("\n".join(lines) + "\n")
    result = audit.verify_chain()
    assert not result.ok, (damage, result)
    assert result.first_bad_seq is not None


def test_ref8_clean_partial_verification_and_missing_mirror_dir(core):
    path = _seed()
    result = audit.verify_chain(from_seq=3)
    assert result.ok and result.checked == 2
    path.unlink()
    path.parent.rmdir()
    assert not audit.verify_chain().ok


def test_ref8_unconfigured_mirror_fails_closed(core, monkeypatch):
    monkeypatch.setattr(audit, "_MIRROR_DIR", None)
    assert not audit.verify_chain().ok


def test_ref8_clean_empty_and_invalid_start(core):
    assert audit.verify_chain().ok
    starts: list[Any] = [0, -1, True, "1"]
    for start in starts:
        with pytest.raises(ValueError):
            audit.verify_chain(start)


def test_recomputed_row_and_mirror_cannot_hide_broken_link(core):
    path = _seed()
    lines = path.read_text().splitlines()
    obj = json.loads(lines[1])
    obj["prev_hash"] = audit.ZERO_HASH  # row 2 must link to row 1, not genesis
    obj.pop("hash")
    obj["hash"] = hashlib.sha256(audit.canonical(obj).encode("ascii")).hexdigest()
    con = db.get_db()
    con.execute("DROP TRIGGER audit_no_update")
    con.execute("UPDATE audit_log SET prev_hash=?, hash=? WHERE seq=2", (obj["prev_hash"], obj["hash"]))
    lines[1] = audit.canonical(obj)
    path.write_text("\n".join(lines) + "\n")
    result = audit.verify_chain()
    assert not result.ok and result.first_bad_seq == 2
