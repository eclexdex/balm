"""The audit row of a document reading (security review H6 follow-up).

A reading by two methods used to write no audit row at all: the methods'
names were joined into one string, which the audit rules refuse, and the
refusal was swallowed. The row now carries how many methods there were (a
count) and the reading's status as one of three fixed codes.
"""
from __future__ import annotations

import pytest

from balm.core import audit as audit_mod
from balm.core import audit_fields
from balm.lanes.records import reader


def _rows(uid):
    return [e for e in audit_mod.for_subject(uid, limit=50) if e["action"] == "records.document_read"]


@pytest.mark.parametrize("methods", [[], ["text layer"], ["text layer", "tesseract"],
                                     ["text layer", "tesseract", "vision model"]])
def test_a_reading_writes_one_row_whatever_number_of_methods_read_it(harness, member, methods):
    uid = member.user["id"]
    before = len(_rows(uid))
    reader._audit(uid, "0123456789abcdef", {"doc_kind": "pdf"},
                  {"status": "read", "methods": methods, "model": {"status": "ok"}}, 3)
    rows = _rows(uid)
    assert len(rows) == before + 1, "the reading left no audit row"
    meta = rows[0]["meta"] if rows[0]["meta"].get("proposals") == 3 else rows[-1]["meta"]
    assert meta["methods"] == len(methods) and type(meta["methods"]) is int
    assert meta["status"] == "read" and meta["doc_kind"] == "pdf" and meta["model"] == "ok"
    assert not any(isinstance(v, str) and "," in v for v in meta.values())


@pytest.mark.parametrize("status", ["read", "no_text", "stored_only"])
def test_every_status_the_reader_gives_is_a_registered_code(harness, member, status):
    uid = member.user["id"]
    before = len(_rows(uid))
    reader._audit(uid, "0123456789abcdef", {"doc_kind": "image"},
                  {"status": status, "methods": ["tesseract"]}, 0)
    assert len(_rows(uid)) == before + 1
    entry = audit_fields.REGISTRY["records.document_read"]
    assert status in entry["fields"]["status"]
    assert entry["fields"]["methods"] == audit_fields.COUNT
    assert "records.document_read" not in audit_fields.PENDING
