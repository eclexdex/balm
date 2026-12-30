"""balm.core.crypto — AES-256-GCM envelope encryption (CONTRACT §3).

Format: 1-byte version 0x01 || 12-byte nonce || AES-256-GCM ciphertext+tag.
The master key never leaves this module; nothing else reads the key file.
Purpose-scoped secrets (for audit IP hashing, recovery-code hashing) are
derived from the master key with HMAC-SHA256 and are the only exports.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import sqlite3
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import db

VERSION = b"\x01"
_NONCE = 12
_KEY = 32


class CryptoError(Exception):
    pass


class KeyShredded(CryptoError):
    """The user's wrapped UDK no longer exists (crypto-shredded)."""


_MASTER: bytes | None = None
_MASTER_PATH: str | None = None


def load_master(path: str) -> bytes:
    data = Path(path).read_bytes()
    if len(data) != _KEY:
        raise CryptoError(f"master key must be { _KEY } bytes, got {len(data)}")
    return data


def configure(master_key_file: str) -> None:
    global _MASTER, _MASTER_PATH
    _MASTER = load_master(master_key_file)
    _MASTER_PATH = master_key_file


def master_loaded() -> bool:
    return _MASTER is not None


def secret(purpose: str) -> bytes:
    """Derive a purpose-bound secret from the master key (HMAC-SHA256)."""
    if _MASTER is None:
        raise CryptoError("crypto not configured")
    return hmac.new(_MASTER, b"balm-secret:" + purpose.encode(), hashlib.sha256).digest()


def master_seal(data: bytes, aad: str) -> bytes:
    """AES-256-GCM under the MASTER key directly (envelope format as §3).

    For server-side secrets whose availability must not be coupled to a
    user's UDK lifecycle (QC-5 TOTP secrets, QL-3 job error detail). The
    master key still never leaves this module."""
    return _wrap_master(data, aad)


def master_open(blob: bytes, aad: str) -> bytes:
    """Inverse of master_seal (raises CryptoError on wrong key/AAD)."""
    try:
        return _unwrap_master(blob, aad)
    except KeyShredded as e:
        raise CryptoError(str(e)) from None


class UserKey:
    """Per-user data key (UDK) wrapper implementing the §3 envelope."""

    def __init__(self, key: bytes):
        if len(key) != _KEY:
            raise CryptoError("user key must be 32 bytes")
        self._aes = AESGCM(key)

    def seal(self, data: bytes, aad: str) -> bytes:
        nonce = os.urandom(_NONCE)
        ct = self._aes.encrypt(nonce, data, aad.encode("utf-8"))
        return VERSION + nonce + ct

    def open(self, blob: bytes, aad: str) -> bytes:
        if not blob or blob[0:1] != VERSION or len(blob) < 1 + _NONCE + 16:
            raise CryptoError("bad ciphertext envelope")
        nonce, ct = blob[1 : 1 + _NONCE], blob[1 + _NONCE :]
        try:
            return self._aes.decrypt(nonce, ct, aad.encode("utf-8"))
        except InvalidTag:
            raise CryptoError("ciphertext failed authentication (wrong key or AAD)")

    def seal_json(self, obj, aad: str) -> bytes:
        return self.seal(json.dumps(obj, separators=(",", ":")).encode("utf-8"), aad)

    def open_json(self, blob: bytes, aad: str):
        return json.loads(self.open(blob, aad).decode("utf-8"))


def require_active_user(user_id: str, con: sqlite3.Connection) -> None:
    """Writer guard; caller must hold the same write transaction as its INSERT.

    An earlier UDK lookup cannot authorize a write after account deletion.
    """
    if not con.in_transaction:
        raise RuntimeError("active-user check requires a write transaction")
    user = con.execute("SELECT 1 FROM users WHERE id=? AND disabled=0", (user_id,)).fetchone()
    shredded = con.execute("SELECT 1 FROM user_shredded WHERE user_id=?", (user_id,)).fetchone()
    if user is None or shredded is not None:
        raise KeyShredded("user is inactive or crypto-shredded")


class _Keyring:
    """UDKs are created on first use and stored wrapped under the master key
    with AAD 'udk:<user_id>'. shred(user_id) deletes the wrapped UDK."""

    def for_user(self, user_id: str) -> UserKey:
        con = db.get_db()
        with db.tx(con):
            # Tombstone, lookup and creation are one serialized operation;
            # checking outside this transaction can resurrect a shredded UDK.
            require_active_user(user_id, con)
            row = con.execute(
                "SELECT wrapped FROM user_keys WHERE user_id=?", (user_id,)
            ).fetchone()
            if row is None:
                udk = os.urandom(_KEY)
                wrapped = _wrap_master(udk, f"udk:{user_id}")
                con.execute(
                    "INSERT INTO user_keys(user_id, wrapped, created) VALUES(?,?,?)",
                    (user_id, wrapped, db.now_iso()),
                )
                return UserKey(udk)
            return UserKey(_unwrap_master(row["wrapped"], f"udk:{user_id}"))

    def existing(self, user_id: str) -> UserKey:
        """The stored key of an account that still exists, active OR disabled.
        Never creates one.

        For the start-up backfills that seal rows which already exist
        (security review H5): an admin can disable an account and enable it
        again, and its records must be converted meanwhile; and a row whose
        owner has no key must never be sealed under a fresh one. Raises
        KeyShredded when the account is unknown, was deleted (its key is
        shredded) or has no key. New writes keep using for_user(), which
        refuses a disabled account."""
        con = db.get_db()
        known = con.execute("SELECT 1 FROM users WHERE id=?", (user_id,)).fetchone()
        gone = con.execute("SELECT 1 FROM user_shredded WHERE user_id=?", (user_id,)).fetchone()
        row = con.execute("SELECT wrapped FROM user_keys WHERE user_id=?", (user_id,)).fetchone()
        if known is None or gone is not None or row is None:
            raise KeyShredded("no stored key for this account")
        return UserKey(_unwrap_master(row["wrapped"], f"udk:{user_id}"))

    def shred(self, user_id: str) -> None:
        con = db.get_db()
        with db.tx(con):
            con.execute("DELETE FROM user_keys WHERE user_id=?", (user_id,))
            con.execute(
                "INSERT OR IGNORE INTO user_shredded(user_id, shredded_at)"
                " VALUES(?,?)",
                (user_id, db.now_iso()),
            )

    def has_key(self, user_id: str) -> bool:
        con = db.get_db()
        return (
            con.execute(
                "SELECT 1 FROM user_keys WHERE user_id=?", (user_id,)
            ).fetchone()
            is not None
        )


def _wrap_master(data: bytes, aad: str) -> bytes:
    if _MASTER is None:
        raise CryptoError("crypto not configured")
    nonce = os.urandom(_NONCE)
    ct = AESGCM(_MASTER).encrypt(nonce, data, aad.encode("utf-8"))
    return VERSION + nonce + ct


def _unwrap_master(blob: bytes, aad: str) -> bytes:
    if _MASTER is None:
        raise CryptoError("crypto not configured")
    if not blob or blob[0:1] != VERSION or len(blob) < 1 + _NONCE + 16:
        raise KeyShredded("wrapped key envelope unreadable")
    try:
        return AESGCM(_MASTER).decrypt(
            blob[1 : 1 + _NONCE], blob[1 + _NONCE :], aad.encode("utf-8")
        )
    except InvalidTag:
        raise KeyShredded("wrapped UDK missing or unwrappable (shredded?)")


keyring = _Keyring()
