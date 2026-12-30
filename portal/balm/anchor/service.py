"""Anchor service: run_once() builds a Merkle root over new audit rows,
records an anchor row, and (mode != prepare) builds + broadcasts the BSV tx.

ERRATA E2: the hourly scheduler lives with OPS (systemd timer calling
`python -m balm.anchor.service run-once` style entry, here exposed via
`python -m balm.anchor.cli run-once`); the app runs no scheduler.
`POST /api/anchor/run` (admin) calls this same run_once().

Library-first: dependencies (db handle, audit row fetcher, audit writer,
transports) are injected, so the whole engine works without balm.core and the
lane wires core in when available (see balm/lanes/anchor/).
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Callable, Protocol, Sequence

from . import keys as keys_mod
from . import merkle, payload as payload_mod
from .broadcast import BroadcastResult, Transport, broadcast_with_fallback
from .bsvtx import DEFAULT_FEE_SAT_PER_KB, build_anchor_tx, next_utxo_after

MODES = ("prepare", "testnet", "mainnet")
STATUS_PREPARED = "prepared"
STATUS_BROADCAST = "broadcast"
STATUS_FAILED = "failed"

MIGRATION_SQL = """
CREATE TABLE IF NOT EXISTS anchor_anchors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    from_seq INTEGER NOT NULL,
    to_seq INTEGER NOT NULL,
    root_hex TEXT NOT NULL,
    payload_hex TEXT NOT NULL,
    mode TEXT NOT NULL,
    status TEXT NOT NULL,
    txid TEXT,
    created TEXT NOT NULL,
    broadcast_at TEXT,
    error TEXT
);
CREATE INDEX IF NOT EXISTS anchor_anchors_range ON anchor_anchors (from_seq, to_seq);
"""

MIGRATIONS: list[tuple[int, str]] = [(1, MIGRATION_SQL)]


@dataclass(frozen=True)
class AnchorSettings:
    mode: str = "prepare"
    data_dir: str = "."
    arc_url: str = ""
    woc_base: str = ""
    fee_sat_per_kb: int = DEFAULT_FEE_SAT_PER_KB
    network: str = "mainnet"  # which network transports target (testnet/mainnet)

    def __post_init__(self):
        if self.network not in ("testnet", "mainnet"):
            raise ValueError("anchor network must be BSV testnet|mainnet")
        if self.mode not in MODES:
            raise ValueError(f"anchor mode must be one of {MODES}, got {self.mode!r}")
        if self.mode != "prepare" and self.mode != self.network:
            raise ValueError(
                f"anchor mode {self.mode!r} requires network {self.mode!r}, "
                f"got network {self.network!r}"
            )

    @classmethod
    def from_core(cls, settings) -> "AnchorSettings":
        """Adapt core Settings (CONTRACT §3 anchor_mode/data_dir) + env endpoints."""
        return cls(
            mode=getattr(settings, "anchor_mode", "prepare"),
            data_dir=str(getattr(settings, "data_dir", ".")),
            arc_url=getattr(settings, "anchor_arc_url", os.environ.get("BALM_ANCHOR_ARC_URL", "")),
            woc_base=getattr(settings, "anchor_woc_base", os.environ.get("BALM_ANCHOR_WOC_BASE", "")),
            network=getattr(settings, "anchor_mode", "prepare")
            if getattr(settings, "anchor_mode", "prepare") != "prepare"
            else "mainnet",
        )


@dataclass(frozen=True)
class AuditLeaf:
    seq: int
    subject_user_id: str | None
    hash_hex: str
    # action of the audit row ("" when the source log has no action column).
    # ERRATA E5: run_once() skips runs whose new rows are all `anchor.*`.
    action: str = ""


class AnchorDeps(Protocol):
    """Injected dependencies. The lane adapts core; tests adapt fakes."""

    db: object  # sqlite3.Connection-like: execute/commit
    fetch_audit: Callable[[int], Sequence[AuditLeaf]]  # rows with seq > given
    audit: Callable[[str, dict], None]  # (action, meta) with valid §3 meta


class Refused(Exception):
    """run_once refused to act (bad mode, missing/unsafe key, missing utxo)."""


def _utcnow_iso() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def last_anchored_seq(db) -> int:
    row = db.execute(
        "SELECT COALESCE(MAX(to_seq), 0) AS m FROM anchor_anchors"
    ).fetchone()
    return int(row["m"]) if row and row["m"] is not None else 0


def ensure_schema(db) -> None:
    db.executescript(MIGRATION_SQL)
    db.commit()


def register_core_migrations() -> None:
    """Register our table with core's migration runner (idempotent, lazy)."""
    from balm.core import db as core_db  # noqa: PLC0415 (lazily imported on purpose)
    core_db.register_migrations("anchor", MIGRATIONS)


def _refusal(reason: str) -> dict:
    return {"created": 0, "refused": reason}


def run_once(
    deps: AnchorDeps,
    settings: AnchorSettings,
    *,
    transports: list[Transport] | None = None,
    now: Callable[[], str] = _utcnow_iso,
) -> dict:
    """One anchoring pass. Returns a summary dict; never raises for expected
    operational failures (those are recorded in the anchor row + returned)."""
    leaves = list(deps.fetch_audit(last_anchored_seq(deps.db)))
    if not leaves:
        return {"created": 0, "reason": "no new audit rows"}

    # ERRATA E5: when every new row is our own bookkeeping (`anchor.*`), skip
    # the run entirely — otherwise each run's `anchor.created` event would
    # force another anchor an hour later, forever, with zero user activity.
    # The rows are NOT lost: last anchored to_seq is unchanged, so the next
    # run that finds at least one non-`anchor.` row includes them in its tree.
    # A leaf with an unknown/empty action counts as a member row (fail toward
    # anchoring, never toward skipping).
    if all(l.action.startswith("anchor.") for l in leaves):
        return {
            "created": 0,
            "reason": "only anchor.* rows since last anchor (E5)",
            "pending_to_seq": leaves[-1].seq,
        }

    if settings.mode != "prepare":
        if transports is None:
            if not os.path.isfile(keys_mod.key_path(settings.data_dir)):
                return _refusal("anchor key file missing")
            from .broadcast import TransportError, default_transports
            try:
                transports = default_transports(settings)
            except TransportError as e:
                return _refusal(str(e))
        # testnet/mainnet require the key file, mode 0400 (refuse otherwise)
        try:
            priv = keys_mod.load_key(settings.data_dir, expected_network=settings.mode)
        except keys_mod.KeyError_ as e:
            return _refusal(str(e))
        utxo = keys_mod.load_utxo(settings.data_dir)
        if utxo is None:
            return _refusal(f"no anchor utxo at {keys_mod.utxo_path(settings.data_dir)}")


    from_seq, to_seq = leaves[0].seq, leaves[-1].seq
    root = merkle.merkle_root([bytes.fromhex(l.hash_hex) for l in leaves])
    root_hex = root.hex()
    payload_hex = payload_mod.build_payload(root, to_seq).hex()

    db = deps.db
    status = STATUS_PREPARED
    txid: str | None = None
    error: str | None = None
    broadcast_at: str | None = None
    cur = db.execute(
        "INSERT INTO anchor_anchors"
        " (from_seq, to_seq, root_hex, payload_hex, mode, status, txid, created,"
        "  broadcast_at, error)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (from_seq, to_seq, root_hex, payload_hex, settings.mode, status, None,
         now(), None, None),
    )
    anchor_id = int(cur.lastrowid)
    db.commit()

    deps.audit("anchor.created", {
        "id": anchor_id, "from": from_seq, "to": to_seq, "count": len(leaves),
        "mode": settings.mode, "status": status,
    })

    if settings.mode != "prepare":
        try:
            tx, fee = build_anchor_tx(
                priv, utxo, bytes.fromhex(payload_hex),
                fee_sat_per_kb=settings.fee_sat_per_kb,
            )
            result: BroadcastResult = broadcast_with_fallback(
                tx.serialize().hex(), tx.txid(), transports
            )
            if result.ok:
                status, txid, broadcast_at = STATUS_BROADCAST, result.txid, now()
            else:
                status, error = STATUS_FAILED, f"{result.service}: {result.detail}"
        except Exception as e:  # tx build failures land in the row, not a crash
            status, error = STATUS_FAILED, f"{type(e).__name__}: {e}"
        db.execute(
            "UPDATE anchor_anchors SET status = ?, txid = ?, broadcast_at = ?,"
            " error = ? WHERE id = ?",
            (status, txid, broadcast_at, error, anchor_id),
        )
        db.commit()
        deps.audit("anchor.broadcast", {
            "id": anchor_id, "status": status, "mode": settings.mode,
        })
        if status == STATUS_BROADCAST:
            # chain the change output as the next anchor UTXO
            try:
                keys_mod.save_utxo(
                    settings.data_dir,
                    next_utxo_after(tx, utxo.address),
                )
            except Exception as e:
                error = f"utxo rotation failed: {e}"

    out = {
        "created": 1,
        "anchor_id": anchor_id,
        "from_seq": from_seq,
        "to_seq": to_seq,
        "count": len(leaves),
        "root_hex": root_hex,
        "payload_hex": payload_hex,
        "mode": settings.mode,
        "status": status,
    }
    if txid is not None:
        out["txid"] = txid
    if error is not None:
        out["error"] = error
    return out


def list_anchors(db, *, limit: int = 50) -> list[dict]:
    rows = db.execute(
        "SELECT * FROM anchor_anchors ORDER BY id DESC LIMIT ?", (int(limit),)
    ).fetchall()
    return [dict(r) for r in rows]


def anchor_status(db, settings: AnchorSettings) -> dict:
    last = db.execute(
        "SELECT * FROM anchor_anchors ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if last is None:
        return {"mode": settings.mode, "last_to_seq": 0, "last_anchor": None}
    return {
        "mode": settings.mode,
        "last_to_seq": int(last["to_seq"]),
        "last_anchor": dict(last),
    }


def anchor_covering(db, seq: int) -> dict | None:
    row = db.execute(
        "SELECT * FROM anchor_anchors WHERE from_seq <= ? AND to_seq >= ?"
        " ORDER BY id ASC LIMIT 1",
        (int(seq), int(seq)),
    ).fetchone()
    return dict(row) if row else None


def build_proof(deps: AnchorDeps, seq: int, caller_user_id: str) -> dict | None:
    """Inclusion proof for audit event `seq`, ONLY if its subject is the caller.

    Returns None (the lane maps this to 404) when the event does not exist,
    belongs to someone else, or is not yet anchored.
    """
    row = None
    for leaf in deps.fetch_audit(0):
        if leaf.seq == seq:
            row = leaf
            break
    if row is None or row.subject_user_id != caller_user_id:
        return None
    anchor = anchor_covering(deps.db, seq)
    if anchor is None:
        return None
    from_seq, to_seq = int(anchor["from_seq"]), int(anchor["to_seq"])
    leaves = [l for l in deps.fetch_audit(0) if from_seq <= l.seq <= to_seq]
    leaves.sort(key=lambda l: l.seq)
    index = seq - from_seq
    path = merkle.inclusion_path(index, [bytes.fromhex(l.hash_hex) for l in leaves])
    return {
        "seq": seq,
        "audit_hash": row.hash_hex,
        "leaf_index": index,
        "tree_size": len(leaves),
        "root": anchor["root_hex"],
        "path": [p.hex() for p in path],
        "anchor": {
            "id": int(anchor["id"]),
            "txid": anchor["txid"],
            "mode": anchor["mode"],
            "status": anchor["status"],
        },
    }


if __name__ == "__main__":
    # ERRATA E2 names this entrypoint (`python -m balm.anchor.service
    # run-once ...`); delegate to the CLI so both spellings share one code
    # path (the lane's POST /api/anchor/run calls run_once() directly).
    import sys

    from .cli import main

    raise SystemExit(main(sys.argv[1:]))
