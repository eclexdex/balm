"""Proof lane test fixtures (CONTRACT §11).

Two harness shapes matter here:
  harness      — proof + anchor lanes both installed (full path)
  harness_solo — proof lane alone (anchor table absent -> degraded states)

The two lane-local adapters this file carried (crypto-before-db.open
ordering, SQLITE_REINDEX allow) were REMOVED by PROOF-C: CORE-FIX landed
both (web.py create_app configures crypto first; db.py allows
SQLITE_REINDEX for lane-prefixed indexes). Verified 2026-11-07.
"""
from __future__ import annotations

import pytest

from balm.anchor.service import AnchorSettings, AuditLeaf, run_once
from balm.core import audit as core_audit
from balm.core import db as db_mod
from balm.lanes.anchor import LANE as ANCHOR_LANE
from balm.lanes.proof import LANE
from balm.testing import make_harness


@pytest.fixture()
def harness():
    h = make_harness(lanes=[LANE, ANCHOR_LANE])
    yield h
    h.close()


@pytest.fixture()
def harness_solo():
    h = make_harness(lanes=[LANE])
    yield h
    h.close()


@pytest.fixture()
def member(harness):
    return harness.login("member")


@pytest.fixture()
def other(harness):
    return harness.login("member")


@pytest.fixture()
def admin(harness):
    return harness.login("admin")


def seed_blobs(ac, blobs_facade, n=2, kind="labs", prefix="panel") -> list:
    """Put synthetic record blobs for the authed user; returns BlobRefs."""
    refs = []
    for i in range(n):
        data = f"SYNTHETIC {prefix} {i} ".encode() * 40
        ref = blobs_facade.put(
            ac.user["id"], kind, data, mime="text/plain",
            name_hint=f"{prefix}-{i}.txt")
        refs.append(ref)
    return refs


class _Deps:
    """AnchorDeps over the live harness DB (same wiring as the anchor lane)."""

    def __init__(self):
        self.db: object = db_mod.get_db()

    def fetch_audit(self, after_seq: int) -> list[AuditLeaf]:
        rows = self.db.execute(
            "SELECT seq, subject_user_id, hash, action FROM audit_log"
            " WHERE seq > ? ORDER BY seq", (after_seq,)).fetchall()
        return [AuditLeaf(r["seq"], r["subject_user_id"], r["hash"],
                          r["action"] or "") for r in rows]

    def audit(self, action: str, meta: dict) -> None:
        core_audit.record(None, action, meta=meta)


def run_anchor(harness) -> dict:
    """One anchor pass in prepare mode (the dev/test fake-anchor path)."""
    s = AnchorSettings(mode="prepare",
                       data_dir=str(harness.settings.data_dir))
    out = run_once(_Deps(), s)
    assert out.get("created") == 1, out
    return out
