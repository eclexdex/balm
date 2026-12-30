"""BlobStore: encryption, ownership, plaintext-never-on-disk (§3)."""
from __future__ import annotations

import hashlib

import pytest

from balm.core import blobs as blobs_mod
from core_conftest import mkuser

MARKER = b"SYNTHETIC-MARKER-8f2b91c0-do-not-want-on-disk"


def _store(core) -> blobs_mod.BlobStore:
    return blobs_mod.BlobStore(str(core["data"]))


def _put(store, uid, data=MARKER, kind="labs", name="marker.txt",
         mime="text/plain") -> blobs_mod.BlobRef:
    return store.put(uid, kind, data, mime=mime, name_hint=name)


def test_put_get_roundtrip(core):
    uid = mkuser()
    store = _store(core)
    ref = _put(store, uid, data=b"synthetic lab report bytes")
    got = store.get(uid, ref.id)
    assert got == b"synthetic lab report bytes"


def test_ref_shape_and_plaintext_sha(core):
    uid = mkuser()
    store = _store(core)
    data = b"imaging payload for hashing"
    ref = _put(store, uid, data=data, kind="imaging")
    assert ref.sha256 == hashlib.sha256(data).hexdigest()
    assert ref.size == len(data)
    assert ref.mime == "text/plain"
    meta = store.meta(uid, ref.id)
    assert meta.sha256 == ref.sha256
    assert meta.name == "marker.txt"


def test_other_user_is_404_not_403(core):
    mkuser("u_owner_blobs")
    mkuser("u_intruder_blobs")
    store = _store(core)
    ref = _put(store, "u_owner_blobs")
    with pytest.raises(blobs_mod.BlobNotFound):
        store.get("u_intruder_blobs", ref.id)
    with pytest.raises(blobs_mod.BlobNotFound):
        store.meta("u_intruder_blobs", ref.id)
    with pytest.raises(blobs_mod.BlobNotFound):
        store.delete("u_intruder_blobs", ref.id)
    # and a fully unknown id
    with pytest.raises(blobs_mod.BlobNotFound):
        store.get("u_owner_blobs", "b" + "0" * 31)


def test_list_filters_by_kind(core):
    uid = mkuser()
    store = _store(core)
    _put(store, uid, data=b"one", kind="labs")
    _put(store, uid, data=b"two", kind="imaging")
    _put(store, uid, data=b"three", kind="labs")
    assert len(store.list(uid)) == 3
    assert len(store.list(uid, kind="labs")) == 2
    assert all(r.kind == "labs" for r in store.list(uid, kind="labs"))


def test_delete(core):
    uid = mkuser()
    store = _store(core)
    ref = _put(store, uid)
    store.delete(uid, ref.id)
    with pytest.raises(blobs_mod.BlobNotFound):
        store.get(uid, ref.id)
    assert store.list(uid) == []


def test_no_plaintext_on_disk(core):
    uid = mkuser()
    store = _store(core)
    _put(store, uid, data=MARKER, name="marker-secret-name.txt")
    # search EVERY file under the data dir for the marker and the name hint
    hits = []
    for p in core["data"].rglob("*"):
        if p.is_file():
            try:
                blob = p.read_bytes()
            except OSError:
                continue
            if MARKER in blob or b"marker-secret-name.txt" in blob:
                hits.append(str(p))
    assert hits == [], f"plaintext leaked in: {hits}"


def test_on_disk_path_shape(core):
    uid = mkuser()
    store = _store(core)
    ref = _put(store, uid)
    p = core["data"] / "blobs" / ref.id[:2] / ref.id[2:4] / f"{ref.id}.bin"
    assert p.is_file()
    raw = p.read_bytes()
    assert raw[0:1] == b"\x01"  # envelope version
    assert MARKER not in raw


def test_tampered_blob_file_fails_auth(core):
    uid = mkuser()
    store = _store(core)
    ref = _put(store, uid)
    p = core["data"] / "blobs" / ref.id[:2] / ref.id[2:4] / f"{ref.id}.bin"
    raw = bytearray(p.read_bytes())
    raw[-1] ^= 0xA5
    p.write_bytes(bytes(raw))
    with pytest.raises(Exception):
        store.get(uid, ref.id)  # AAD/GCM auth failure, never silent corruption


def test_two_blobs_same_user_independent_deks(core):
    uid = mkuser()
    store = _store(core)
    r1 = _put(store, uid, data=b"first blob")
    r2 = _put(store, uid, data=b"second blob")
    assert r1.id != r2.id
    assert store.get(uid, r1.id) == b"first blob"
    assert store.get(uid, r2.id) == b"second blob"


def test_shredded_udk_makes_blob_unreadable(core):
    from balm.core import crypto

    uid = mkuser()
    store = _store(core)
    ref = _put(store, uid, data=b"to-be-shredded")
    crypto.keyring.shred(uid)
    with pytest.raises(crypto.KeyShredded):
        store.get(uid, ref.id)
