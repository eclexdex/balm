#!/usr/bin/env python3
"""Standalone offline verifier for BALM evidence packs (stdlib only).

Run by a person, offline, on the zip downloaded from the Proof card:

    python3 verify_pack.py balm-evidence-pack.zip
    # or: python path/to/verify_pack.py pack.zip

Checks (nothing is sent anywhere; no third-party deps):
  1. every manifest.files[] entry exists in the zip, byte-for-byte:
     size and sha256(plaintext) match;
  2. the zip contains NO members beyond the manifest, the two verifiers,
     the README and the declared records (no smuggled files);
  3. every audit event in the manifest is about the account the manifest
     names (subject_user_id == user_id) and recomputes its chain hash
     (sha256 over canonical JSON, CONTRACT §3 format) and seq-adjacent
     events link (prev_hash == previous hash); seq 1 must link to 64 zeros;
     gaps between the owner's events are counted: what sits in a gap is not
     in the pack, so this checker cannot say what it is;
  4. every anchor checkpoint re-derives its 45-byte OP_RETURN payload
     binding (b"BALM" || version 1 || merkle root || to_seq as 8-byte BE)
     so root and to_seq cannot be mixed and matched;
  5. every RFC 6962/9162 inclusion proof recomputes its recorded root
     (leaf hash = SHA-256(0x00 || audit_hash), then the audit path walk),
     and is bound to the entry it names: the manifest holds an event with
     that seq whose hash is the proof's audit_hash, at leaf_index =
     seq - from_seq of a tree of to_seq - from_seq + 1 leaves (ERRATA E41).
     Entries inside an anchor that carry no proof are counted as unproven.

What this check cannot show:
  * Any entry, proven or not, can be taken out together with its proof and
    leaves at most a gap. This check does not show that the pack holds all
    of your entries.
  * An entry not covered by an anchor in this pack may still be anchored on
    the BALM server: a pack does not always list every anchor.

Exit codes: 0 verified · 1 rejected · 2 usage/IO error.
"""
from __future__ import annotations

import hashlib
import json
import sys
import zipfile

MAGIC = b"BALM"
PAYLOAD_VERSION = 1
ZERO_HASH = "0" * 64
ALLOWED_EXTRA = {"manifest.json", "verify_pack.py", "verify_proof.py",
                 "README.txt"}


class PackRejected(Exception):
    pass


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True)


def event_hash(event: dict) -> str:
    body = {k: v for k, v in event.items() if k != "hash"}
    return hashlib.sha256(canonical(body).encode("ascii")).hexdigest()


# RFC 6962 §2.1 / RFC 9162 §2.1.3.2
def _leaf_hash(data: bytes) -> bytes:
    return hashlib.sha256(b"\x00" + data).digest()


def _node_hash(left: bytes, right: bytes) -> bytes:
    return hashlib.sha256(b"\x01" + left + right).digest()


def verify_path(audit_hash: bytes, leaf_index: int, tree_size: int,
                path: list[bytes], root: bytes) -> bool:
    if leaf_index < 0 or leaf_index >= tree_size:
        return False
    fn, sn = leaf_index, tree_size - 1
    r = _leaf_hash(audit_hash)
    for p in path:
        if (fn & 1) == 1 or fn == sn:
            r = _node_hash(p, r)
            if (fn & 1) == 0:
                while (fn & 1) == 0 and fn != 0:
                    fn >>= 1
                    sn >>= 1
        else:
            r = _node_hash(r, p)
        fn >>= 1
        sn >>= 1
    return sn == 0 and r == root


def payload_hex_for(root_hex: str, to_seq: int) -> str:
    root = bytes.fromhex(root_hex)
    payload = MAGIC + bytes([PAYLOAD_VERSION]) + root + int(to_seq).to_bytes(8, "big")
    return payload.hex()


def _check_manifest_shape(m) -> None:
    if not isinstance(m, dict):
        raise PackRejected("manifest.json is not an object")
    for key in ("format", "generated", "user_id", "files", "audit", "anchors",
                "proofs"):
        if key not in m:
            raise PackRejected(f"manifest missing field: {key}")
    if m["format"] != "balm-evidence-pack/1":
        raise PackRejected(f"unknown pack format {m['format']!r}")
    if not isinstance(m["files"], list):
        raise PackRejected("manifest.files must be a list")
    audit = m["audit"]
    if not isinstance(audit, dict) or "events" not in audit:
        raise PackRejected("manifest.audit must be an object with events")


def verify_pack(zf: zipfile.ZipFile) -> dict:
    """Verify an opened pack. Returns stats; raises PackRejected."""
    names = set(zf.namelist())
    if "manifest.json" not in names:
        raise PackRejected("no manifest.json in pack")
    try:
        m = json.loads(zf.read("manifest.json").decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise PackRejected(f"manifest.json unreadable: {e}") from None
    _check_manifest_shape(m)

    # 1 + 2: files present, hashes match, nothing smuggled in
    declared = set()
    files_ok = 0
    total_bytes = 0
    for f in m["files"]:
        path = f.get("path")
        if not isinstance(path, str) or not path.startswith("records/"):
            raise PackRejected(f"bad file path in manifest: {path!r}")
        if path in declared:
            raise PackRejected(f"duplicate file path: {path}")
        declared.add(path)
        if path not in names:
            raise PackRejected(f"missing pack member: {path}")
        data = zf.read(path)
        want_sha = f.get("sha256")
        want_size = f.get("size")
        got_sha = hashlib.sha256(data).hexdigest()
        if not isinstance(want_sha, str) or got_sha != want_sha:
            raise PackRejected(f"sha256 mismatch for {path}")
        if not isinstance(want_size, int) or isinstance(want_size, bool) \
                or len(data) != want_size:
            raise PackRejected(f"size mismatch for {path}")
        files_ok += 1
        total_bytes += len(data)
    unexpected = names - declared - ALLOWED_EXTRA
    if unexpected:
        raise PackRejected(f"unexpected members in pack: {sorted(unexpected)}")

    # 3: audit chain slice
    events = m["audit"]["events"]
    if not isinstance(events, list):
        raise PackRejected("manifest.audit.events must be a list")
    events = sorted(events, key=lambda e: e["seq"])
    chain_ok = 0
    gaps = 0
    prev = None
    for ev in events:
        if not isinstance(ev, dict) or not isinstance(ev.get("seq"), int):
            raise PackRejected("bad audit event in manifest")
        if ev.get("subject_user_id") != m["user_id"]:
            raise PackRejected(f"audit event seq {ev['seq']} is about another account")
        if event_hash(ev) != ev.get("hash"):
            raise PackRejected(f"audit hash mismatch at seq {ev['seq']}")
        if prev is not None and ev["seq"] == prev["seq"]:
            raise PackRejected(f"two audit events with seq {ev['seq']}")
        if prev is not None and ev["seq"] == prev["seq"] + 1:
            if ev.get("prev_hash") != prev["hash"]:
                raise PackRejected(f"chain link mismatch at seq {ev['seq']}")
        elif prev is not None:
            gaps += 1
        if ev["seq"] == 1 and ev.get("prev_hash") != ZERO_HASH:
            raise PackRejected("seq 1 must link to 64 zeros")
        prev = ev
        chain_ok += 1

    # 4: anchor payload binding
    anchors_ok = 0
    unpublished = 0
    roots: dict[int, str] = {}
    ranges: dict[int, tuple[int, int]] = {}
    for a in m["anchors"]:
        if not isinstance(a, dict):
            raise PackRejected("bad anchor entry")
        for k in ("id", "from_seq", "to_seq", "root_hex", "payload_hex"):
            if not isinstance(a.get(k), (str, int)) or a.get(k) is None:
                raise PackRejected(f"anchor {a.get('id')!r} missing {k}")
        try:
            lo, hi = int(a["from_seq"]), int(a["to_seq"])
        except ValueError:
            raise PackRejected(f"anchor {a.get('id')!r} range is not numbers") from None
        if not 1 <= lo <= hi:
            raise PackRejected(f"anchor {a.get('id')!r} range is empty or bad")
        root_hex = a["root_hex"]
        if not isinstance(root_hex, str) or len(root_hex) != 64:
            raise PackRejected("anchor root_hex must be 64 hex chars")
        try:
            int(root_hex, 16)
        except ValueError:
            raise PackRejected("anchor root_hex is not hex") from None
        if payload_hex_for(root_hex, a["to_seq"]) != a["payload_hex"]:
            raise PackRejected(
                f"anchor #{a['id']} payload does not bind (root, to_seq)")
        roots[int(a["id"])] = root_hex
        ranges[int(a["id"])] = (lo, hi)
        if not a.get("txid"):
            unpublished += 1  # prepared on the server only: no public copy
        anchors_ok += 1

    # 5: inclusion proofs, each bound to the entry it names
    by_seq = {ev["seq"]: ev for ev in events}
    proven: set[int] = set()
    proofs_ok = 0
    for p in m["proofs"]:
        if not isinstance(p, dict):
            raise PackRejected("bad proof entry")
        try:
            seq = p["seq"]
            audit_hash = p["audit_hash"]
            leaf_index = p["leaf_index"]
            tree_size = p["tree_size"]
            root_hex = p["root"]
            path_hexes = p["path"]
            anchor_id = p["anchor"]["id"]
        except (KeyError, TypeError) as e:
            raise PackRejected(f"proof missing field: {e}") from None
        if not isinstance(seq, int) or isinstance(seq, bool):
            raise PackRejected("proof seq must be an integer")
        if seq in proven:
            raise PackRejected(f"two proofs for seq {seq}")
        if anchor_id not in roots:
            raise PackRejected(f"proof refs unknown anchor #{anchor_id}")
        if roots[anchor_id] != root_hex:
            raise PackRejected(f"proof root differs from anchor #{anchor_id}")
        if not isinstance(audit_hash, str) or len(audit_hash) != 64:
            raise PackRejected("proof audit_hash must be 64 hex chars")
        if not isinstance(path_hexes, list):
            raise PackRejected("proof path must be a list")
        try:
            leaf = bytes.fromhex(audit_hash)
            root = bytes.fromhex(root_hex)
            path = [bytes.fromhex(x) for x in path_hexes]
        except ValueError:
            raise PackRejected("non-hex value in proof") from None
        if any(len(x) != 32 for x in path):
            raise PackRejected("proof path entries must be 32 bytes")
        if not isinstance(leaf_index, int) or not isinstance(tree_size, int) \
                or not 0 <= leaf_index < tree_size:
            raise PackRejected("proof leaf_index/tree_size inconsistent")
        if seq < leaf_index:
            raise PackRejected("proof seq < leaf_index (inconsistent)")
        # the proof's place must be the one its anchor gives that seq: the
        # audit log has no holes, so leaf i of anchor [lo, hi] is seq lo + i
        lo, hi = ranges[anchor_id]
        if leaf_index != seq - lo or tree_size != hi - lo + 1:
            raise PackRejected(
                f"proof for seq {seq} is not where anchor #{anchor_id} puts it")
        ev = by_seq.get(seq)
        if ev is None:
            raise PackRejected(f"proof for seq {seq} has no entry in this pack")
        if ev.get("hash") != audit_hash:
            raise PackRejected(f"proof for seq {seq} does not match its entry")
        if not verify_path(leaf, leaf_index, tree_size, path, root):
            raise PackRejected(
                f"inclusion proof for seq {seq} does not recompute the root")
        proven.add(seq)
        proofs_ok += 1

    # what the anchors do not prove: an entry inside an anchor with no proof
    # here, and an entry no anchor listed in this pack covers (not yet
    # anchored, or its anchor is not among those the pack lists)
    unproven = unanchored = 0
    for ev in events:
        if ev["seq"] in proven:
            continue
        if any(lo <= ev["seq"] <= hi for lo, hi in ranges.values()):
            unproven += 1
        else:
            unanchored += 1

    return {"files": files_ok, "bytes": total_bytes, "events": chain_ok,
            "gaps": gaps, "anchors": anchors_ok, "proofs": proofs_ok,
            "unproven": unproven, "unanchored": unanchored,
            "unpublished_anchors": unpublished,
            "manifest_sha256": hashlib.sha256(
                zf.read("manifest.json")).hexdigest()}


def _count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def verify_file(path: str) -> int:
    try:
        zf = zipfile.ZipFile(path, "r")
    except (OSError, zipfile.BadZipFile) as e:
        print(f"cannot open pack: {e}", file=sys.stderr)
        return 2
    try:
        with zf:
            stats = verify_pack(zf)
    except PackRejected as e:
        print(f"REJECTED: {e}", file=sys.stderr)
        return 1
    except Exception as e:  # corrupted zip internals
        print(f"REJECTED: unreadable member ({type(e).__name__}: {e})",
              file=sys.stderr)
        return 1
    unproven, unanchored = stats["unproven"], stats["unanchored"]
    published = stats["anchors"] - stats["unpublished_anchors"]
    print("PACK VERIFIED")
    print(f"  files    : {stats['files']} ({stats['bytes']} bytes, all sha256 match)")
    print(f"  audit    : {stats['events']} events hash-verified, "
          f"{stats['gaps']} gap(s) where entries that are not in this pack "
          "sit between yours")
    print(f"  anchors  : {stats['anchors']} checkpoint(s), payload binding ok")
    print(f"  proofs   : {stats['proofs']} inclusion proof(s) recompute their "
          "root and match the entry they name")
    print(f"  unproven : {_count(unproven, 'entry', 'entries')} inside an anchor "
          f"{'has' if unproven == 1 else 'have'} no proof in this pack; "
          f"{_count(unanchored, 'entry is', 'entries are')} not covered by an anchor "
          "in this pack")
    print(f"  manifest sha256: {stats['manifest_sha256']}")
    print("What this check cannot show:")
    print("  * Any entry, proven or not, can be taken out together with its proof and")
    print("    leaves at most a gap. This check does not show that the pack holds all")
    print("    of your entries.")
    print("  * An entry without a proof is checked against its neighbours only.")
    if unanchored:
        print("  * An entry not covered by an anchor in this pack may still be anchored on")
        print("    the BALM server: a pack does not always list every anchor.")
    if stats["unpublished_anchors"]:
        print(f"  * {stats['unpublished_anchors']} checkpoint(s) were only prepared on "
              "the BALM server, never")
        print("    published (no txid): they prove nothing to someone outside BALM.")
    if published:
        print(f"  * {published} checkpoint(s) carry a BSV txid: look each one up on a "
              "BSV explorer;")
        print("    its OP_RETURN must equal that checkpoint's payload_hex.")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: verify_pack.py <pack.zip>", file=sys.stderr)
        return 2
    return verify_file(argv[1])


if __name__ == "__main__":
    sys.exit(main(sys.argv))
