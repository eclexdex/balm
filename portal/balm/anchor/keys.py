"""Anchor key file handling: WIF at data_dir/anchor/anchor.key, mode 0400.

Never generates or funds a real key in tests (tests use fixed throwaway hex).
`keygen` is the only path that creates keys, and it prints the address only.
"""
from __future__ import annotations

import json
import os
import stat
from dataclasses import dataclass

from bsv import Network
from bsv.keys import PrivateKey

KEY_MODE = 0o400


class KeyError_(Exception):
    """Anchor key problems (missing file, wrong mode, bad content)."""


def key_path(data_dir: str) -> str:
    return os.path.join(str(data_dir), "anchor", "anchor.key")


def load_key(data_dir: str, *, expected_network: str | None = None) -> PrivateKey:
    """Load the anchor key. Refuses unless the file exists and is mode 0400."""
    if expected_network not in (None, "testnet", "mainnet"):
        raise KeyError_("expected network must be BSV testnet|mainnet")
    path = key_path(data_dir)
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        raise KeyError_(f"anchor key file missing: {path}") from None
    if not stat.S_ISREG(st.st_mode):
        raise KeyError_(f"anchor key file is not a regular file: {path}")
    mode = stat.S_IMODE(st.st_mode)
    if mode != KEY_MODE:
        raise KeyError_(
            f"anchor key file {path} must be mode 0400, found {oct(mode)}"
        )
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "r", encoding="ascii") as f:
        wif = f.read().strip()
    if not wif:
        raise KeyError_(f"anchor key file {path} is empty")
    try:
        priv = PrivateKey(wif)
    except Exception:
        raise KeyError_("anchor key file does not hold a valid WIF") from None
    if expected_network is not None:
        want = Network.TESTNET if expected_network == "testnet" else Network.MAINNET
        if priv.network is not want:
            raise KeyError_(
                f"anchor key network is {priv.network}, expected {expected_network}"
            )
    return priv


def write_key(path: str, priv: PrivateKey) -> None:
    """Write WIF to path with mode 0400, refusing to overwrite an existing file."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, KEY_MODE)
    try:
        with os.fdopen(fd, "w", encoding="ascii") as f:
            f.write(priv.wif() + "\n")
    finally:
        os.chmod(path, KEY_MODE)


def keygen(network: str = "testnet", data_dir: str = ".") -> tuple[str, str]:
    """Generate a fresh anchor key; returns (address, path). Prints nothing here."""
    if network not in ("testnet", "mainnet"):
        raise ValueError("network must be 'testnet' or 'mainnet'")
    net = Network.TESTNET if network == "testnet" else Network.MAINNET
    secrets = os.urandom(32)
    secrets = bytearray(secrets)
    # ensure the scalar is in [1, n-1]: set the top bit pattern conservatively
    secrets[0] &= 0x7F
    if int.from_bytes(secrets, "big") == 0:
        secrets[31] = 1
    priv = PrivateKey(bytes(secrets), network=net)
    path = key_path(data_dir)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    write_key(path, priv)
    return priv.address(network=net), path


@dataclass
class UtxoState:
    txid: str
    vout: int
    satoshis: int
    address: str


def utxo_path(data_dir: str) -> str:
    return os.path.join(str(data_dir), "anchor", "utxo.json")


def load_utxo(data_dir: str) -> UtxoState | None:
    path = utxo_path(data_dir)
    if not os.path.exists(path):
        return None
    with open(path, "r", encoding="utf-8") as f:
        d = json.load(f)
    if (not isinstance(d, dict) or set(d) != {"txid", "vout", "satoshis", "address"}
            or type(d["vout"]) is not int or type(d["satoshis"]) is not int
            or not isinstance(d["txid"], str) or not isinstance(d["address"], str)):
        raise KeyError_("invalid anchor UTXO types; values are never coerced")
    return UtxoState(**d)


def save_utxo(data_dir: str, utxo: UtxoState) -> None:
    path = utxo_path(data_dir)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(utxo.__dict__, f, indent=2)
        f.write("\n")
    os.replace(tmp, path)
