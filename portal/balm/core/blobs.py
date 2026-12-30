"""balm.core.blobs — encrypted blob storage (CONTRACT §3).

Each blob: random DEK, AES-256-GCM, DEK wrapped by the user's UDK,
AAD 'blob:<blob_id>:<user_id>:<kind>'. On disk data_dir/blobs/<2>/<2>/<id>.bin
(ciphertext only). sha256 is of the PLAINTEXT and stored encrypted.
Ownership is checked on every call (another user's id -> NotFound, never 403).
"""
from __future__ import annotations

import hashlib
import os
import secrets
from dataclasses import dataclass
from pathlib import Path

from . import crypto, db


# Stored files that BALM made by bundling other stored files (an evidence pack). A bundle is
# never put inside another bundle: it would carry records the person deleted after it was
# built. Anything that gathers "all of a person's stored files" to hand on leaves these out.
# A new kind of bundle is added here (tests/core/test_blob_kinds.py makes every kind choose).
BUNDLE_KINDS = frozenset({"proof_pack"})


def records_only(metas):
    """The stored files that are records, in the order given: no bundles."""
    return [m for m in metas if m.kind not in BUNDLE_KINDS]


class BlobNotFound(Exception):
    """Raised for missing blobs AND blobs owned by another user (404, never 403)."""


@dataclass
class BlobRef:
    id: str
    kind: str
    size: int
    sha256: str
    mime: str
    created: str
    name: str | None = None

    def as_dict(self) -> dict:
        d = {
            "id": self.id,
            "kind": self.kind,
            "size": self.size,
            "sha256": self.sha256,
            "mime": self.mime,
            "created": self.created,
        }
        if self.name is not None:
            d["name"] = self.name
        return d


def _store_durably(path: Path, envelope: bytes) -> None:
    """Write a stored file so that it is on disk, whole, before this returns.

    The caller commits the file's row only afterwards, so a committed row
    never points at a file that a power cut left empty or cut short: the
    bytes go to a temporary name, are synced, the file takes its own name in
    one rename, and the three folders that hold the name (blobs/<2>/<2>) are
    synced too. A failure removes what was written and raises, and the
    caller's transaction rolls the row back. Every writer of a stored file
    must come through here."""
    part = path.with_name(path.name + ".part")
    fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        try:
            os.fchmod(fd, 0o600)
            view = memoryview(envelope)
            while view:
                view = view[os.write(fd, view):]
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(part, path)
        folder = path.parent
        for _ in range(3):
            dirfd = os.open(folder, os.O_RDONLY)
            try:
                os.fsync(dirfd)
            finally:
                os.close(dirfd)
            folder = folder.parent
    except BaseException:
        for leftover in (part, path):
            try:
                leftover.unlink()
            except OSError:
                pass
        raise


class BlobStore:
    def __init__(self, data_dir: str):
        self.data_dir = Path(data_dir)

    def _path(self, blob_id: str) -> Path:
        return self.data_dir / "blobs" / blob_id[:2] / blob_id[2:4] / f"{blob_id}.bin"

    def _aad(self, blob_id: str, user_id: str, kind: str) -> str:
        return f"blob:{blob_id}:{user_id}:{kind}"

    # ------------------------------------------------------------------ api
    def put(
        self,
        user_id: str,
        kind: str,
        data: bytes,
        *,
        mime: str,
        name_hint: str | None = None,
    ) -> BlobRef:
        blob_id = secrets.token_hex(16)
        dek = os.urandom(32)
        nonce = os.urandom(12)
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        ct = AESGCM(dek).encrypt(nonce, data, self._aad(blob_id, user_id, kind).encode())
        envelope = crypto.VERSION + nonce + ct
        ukey = crypto.keyring.for_user(user_id)
        dek_wrapped = ukey.seal(dek, f"blobdek:{blob_id}")
        meta_enc = ukey.seal_json(
            {"sha256": hashlib.sha256(data).hexdigest(), "name": name_hint},
            f"blobmeta:{blob_id}",
        )
        created = db.now_iso()
        con = db.get_db()
        with db.tx(con):
            crypto.require_active_user(user_id, con)
            con.execute(
                "INSERT INTO blobs(id, user_id, kind, mime, size, meta_enc,"
                " dek_wrapped, created) VALUES(?,?,?,?,?,?,?,?)",
                (blob_id, user_id, kind, mime, len(data), meta_enc, dek_wrapped, created),
            )
            # Deletion must not unlink a not-yet-written file and then race
            # an in-flight writer recreating it after the shred commits.
            p = self._path(blob_id)
            p.parent.mkdir(parents=True, exist_ok=True)
            # On disk, whole, before the row above can commit.
            _store_durably(p, envelope)
            # A document publication that joined this transaction may still fail.
            db.on_rollback(con, lambda: p.unlink(missing_ok=True))
        return BlobRef(
            id=blob_id,
            kind=kind,
            size=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
            mime=mime,
            created=created,
            name=name_hint,
        )

    def _row(self, user_id: str, blob_id: str):
        con = db.get_db()
        row = con.execute(
            "SELECT * FROM blobs WHERE id=?", (blob_id,)
        ).fetchone()
        if row is None or row["user_id"] != user_id:
            # Not found for other users' objects too — never a 403 leak.
            raise BlobNotFound(blob_id)
        return row

    def _decrypt(self, row) -> tuple[bytes, dict]:
        ukey = crypto.keyring.for_user(row["user_id"])
        dek = ukey.open(row["dek_wrapped"], f"blobdek:{row['id']}")
        from cryptography.exceptions import InvalidTag
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        try:
            envelope = self._path(row["id"]).read_bytes()
        except FileNotFoundError:
            raise BlobNotFound(row["id"]) from None
        if not envelope or envelope[0:1] != crypto.VERSION:
            raise BlobNotFound(row["id"])
        # a view, not a slice: slicing would copy the whole file a second time
        # (a 512 MB scan then needs three times its size in memory, not two)
        nonce, ct = envelope[1:13], memoryview(envelope)[13:]
        try:
            data = AESGCM(dek).decrypt(
                nonce, ct, self._aad(row["id"], row["user_id"], row["kind"]).encode()
            )
        except InvalidTag:
            raise crypto.CryptoError(
                "blob ciphertext failed authentication (tampered or wrong key)"
            )
        meta = ukey.open_json(row["meta_enc"], f"blobmeta:{row['id']}")
        return data, meta

    def get(self, user_id: str, blob_id: str) -> bytes:
        row = self._row(user_id, blob_id)
        data, _meta = self._decrypt(row)
        return data

    def meta(self, user_id: str, blob_id: str) -> BlobRef:
        """What the row holds (name and sha256 from meta_enc). ERRATA E41: the
        stored file is not decrypted: a name or size costs no whole-file read,
        and a file that no longer authenticates fails only when it is opened.
        A file that is not there is still BlobNotFound, as for get()."""
        row = self._row(user_id, blob_id)
        try:
            with self._path(row["id"]).open("rb") as fh:  # read only; writers use _store_durably
                head = fh.read(1)
        except FileNotFoundError:
            raise BlobNotFound(row["id"]) from None
        if head != crypto.VERSION:
            raise BlobNotFound(row["id"])
        ukey = crypto.keyring.for_user(row["user_id"])
        meta = ukey.open_json(row["meta_enc"], f"blobmeta:{row['id']}")
        return BlobRef(
            id=row["id"],
            kind=row["kind"],
            size=row["size"],
            sha256=meta["sha256"],
            mime=row["mime"],
            created=row["created"],
            name=meta.get("name"),
        )

    def list(self, user_id: str, kind: str | None = None) -> list[BlobRef]:
        con = db.get_db()
        if kind is None:
            rows = con.execute(
                "SELECT * FROM blobs WHERE user_id=? ORDER BY created", (user_id,)
            ).fetchall()
        else:
            rows = con.execute(
                "SELECT * FROM blobs WHERE user_id=? AND kind=? ORDER BY created",
                (user_id, kind),
            ).fetchall()
        out = []
        ukey = crypto.keyring.for_user(user_id)
        for row in rows:
            meta = ukey.open_json(row["meta_enc"], f"blobmeta:{row['id']}")
            out.append(
                BlobRef(
                    id=row["id"],
                    kind=row["kind"],
                    size=row["size"],
                    sha256=meta["sha256"],
                    mime=row["mime"],
                    created=row["created"],
                    name=meta.get("name"),
                )
            )
        return out

    def retire(self, user_id: str, blob_id: str) -> None:
        """Remove export eligibility and queue file removal in the caller's transaction."""
        con = db.get_db()
        if not con.in_transaction:
            raise RuntimeError("retiring a stored file requires a transaction")
        cur = con.execute("DELETE FROM blobs WHERE id=? AND user_id=?", (blob_id, user_id))
        if cur.rowcount:
            con.execute("INSERT INTO blob_unlinks(id) VALUES(?)", (blob_id,))

    def sweep_retired(self, ids=None) -> None:
        """After commit only. Retry interrupted unlinks on the next startup."""
        con = db.get_db()
        if con.in_transaction:
            return  # a caller still owns the commit; leave durable work queued
        if ids is None:
            ids = [r[0] for r in con.execute("SELECT id FROM blob_unlinks")]
        for blob_id in ids:
            with db.tx(con):
                if not con.execute(
                    "SELECT 1 FROM blob_unlinks WHERE id=? AND NOT EXISTS "
                    "(SELECT 1 FROM blobs WHERE id=?)", (blob_id, blob_id)
                ).fetchone():
                    continue
                path = self._path(blob_id)
                try:
                    path.unlink(missing_ok=True)
                    if path.parent.is_dir():
                        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
                        try:
                            os.fsync(fd)
                        finally:
                            os.close(fd)
                except OSError:
                    continue  # keep queued; removal is idempotent
                con.execute("DELETE FROM blob_unlinks WHERE id=?", (blob_id,))

    def delete(self, user_id: str, blob_id: str) -> None:
        self._row(user_id, blob_id)
        con = db.get_db()
        with db.tx(con):
            con.execute("DELETE FROM blobs WHERE id=?", (blob_id,))
        try:
            self._path(blob_id).unlink(missing_ok=True)
        except OSError:
            pass

    def delete_all_for_user(self, user_id: str) -> int:
        con = db.get_db()
        rows = con.execute("SELECT id FROM blobs WHERE user_id=?", (user_id,)).fetchall()
        with db.tx(con):
            con.execute("DELETE FROM blobs WHERE user_id=?", (user_id,))
        for r in rows:
            try:
                self._path(r["id"]).unlink(missing_ok=True)
            except OSError:
                pass
        return len(rows)
