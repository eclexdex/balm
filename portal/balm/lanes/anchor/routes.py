"""anchor lane routes: admin anchors/run/status, member proof (CONTRACT §8).

The engine is balm.anchor (library-first, core-free); this module adapts core
(RequestContext -> AnchorDeps) and owns nothing but wiring.
"""
from __future__ import annotations

from balm.anchor.service import (AnchorSettings, AuditLeaf, anchor_status,
                                 build_proof, list_anchors, run_once)
from balm.core.web import err, ok


class _CoreDeps:
    """Adapter: core RequestContext as the injected AnchorDeps."""

    def __init__(self, rc):
        self.rc = rc
        self.db = rc.db

    def fetch_audit(self, after_seq: int):
        rows = self.db.execute(
            "SELECT seq, subject_user_id, hash, action FROM audit_log"
            " WHERE seq > ? ORDER BY seq",
            (after_seq,),
        ).fetchall()
        return [
            AuditLeaf(r["seq"], r["subject_user_id"], r["hash"],
                      r["action"] or "") for r in rows
        ]

    def audit(self, action: str, meta: dict) -> None:
        self.rc.audit(action, meta=meta)


def _settings(rc) -> AnchorSettings:
    return AnchorSettings.from_core(rc.settings)


def anchors_list(rc):
    raw = rc.query.get("limit")
    try:
        # empty means the default, as everywhere else; any other text that is
        # not a whole number is the caller's mistake (it answered 500)
        limit = 50 if raw in (None, "") else int(raw)
    except ValueError:
        return err("bad_request", 400, "limit must be a whole number 1..500")
    if not 1 <= limit <= 500:
        return err("bad_request", 400, "limit must be 1..500")
    return ok({"anchors": list_anchors(rc.db, limit=limit)})


def run(rc):
    out = run_once(_CoreDeps(rc), _settings(rc))
    return ok(out)


def status(rc):
    return ok(anchor_status(rc.db, _settings(rc)))


def proof(rc):
    try:
        seq = int(rc.path["seq"])
    except (KeyError, ValueError):
        return err("bad_request", 400, "seq must be an integer")
    if seq < 1:
        return err("bad_request", 400, "seq must be positive")
    p = build_proof(_CoreDeps(rc), seq, rc.user.id)
    if p is None:
        # not the caller's event, unknown, or not yet anchored: all 404
        return err("not_found", 404)
    return ok(p)


ROUTES = [
    ("GET", "/anchors", anchors_list, "admin"),
    ("POST", "/run", run, "admin"),
    ("GET", "/status", status, "admin"),
    ("GET", "/proof/{seq}", proof, "member"),
]
