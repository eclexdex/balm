#!/usr/bin/env python3
"""Streaming AES-256-GCM backups: BALMBKP2 | nonce(12) | ciphertext | tag(16).

Authenticates before publishing decrypted output; temporary plaintext stays in
root-only staging and is deleted on failure. Only the separate backup key is
read here; the master key is never part of an ordinary backup.
"""
import argparse
import hashlib
import os
from pathlib import Path
import secrets
import stat

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

MAGIC = b"BALMBKP2"
AAD = b"balm-backup-v2"
CHUNK = 1024 * 1024


def key_bytes(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) not in (0o400, 0o600) or info.st_size != 32:
            raise ValueError("backup key must be a private 32-byte regular file")
        return stream.read()


def transform(key, source, destination, decrypting=False):
    source, destination = Path(source), Path(destination)
    temporary = destination.with_name(destination.name + ".tmp-" + secrets.token_hex(8))
    if destination.exists() or destination.is_symlink():
        raise ValueError("refusing to overwrite crypto output")
    try:
        with source.open("rb") as src:
            remaining = source.stat().st_size
            if decrypting:
                if remaining < 36 or src.read(8) != MAGIC:
                    raise ValueError("unsupported backup format")
                nonce = src.read(12)
                src.seek(-16, 2)
                cipher = Cipher(algorithms.AES(key_bytes(key)), modes.GCM(nonce, src.read(16))).decryptor()
                src.seek(20)
                remaining -= 36
            else:
                nonce = secrets.token_bytes(12)
                cipher = Cipher(algorithms.AES(key_bytes(key)), modes.GCM(nonce)).encryptor()
            cipher.authenticate_additional_data(AAD)
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "wb") as dst:
                if not decrypting:
                    dst.write(MAGIC + nonce)
                while remaining:
                    chunk = src.read(min(CHUNK, remaining))
                    if not chunk:
                        raise ValueError("truncated backup input")
                    remaining -= len(chunk)
                    dst.write(cipher.update(chunk))
                dst.write(cipher.finalize())
                if not decrypting:
                    dst.write(getattr(cipher, "tag"))
                dst.flush()
                os.fsync(dst.fileno())
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def encrypt(key, source, destination):
    transform(key, source, destination)


def decrypt(key, source, destination):
    transform(key, source, destination, decrypting=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cmd", choices=("encrypt", "decrypt", "fingerprint"))
    parser.add_argument("--key", required=True)
    parser.add_argument("--in", dest="source")
    parser.add_argument("--out", dest="destination")
    args = parser.parse_args()
    try:
        if args.cmd == "fingerprint":
            print("backup key fingerprint: " + hashlib.sha256(key_bytes(args.key)).hexdigest())
        else:
            if not args.source or not args.destination:
                raise ValueError("input and output required")
            (encrypt if args.cmd == "encrypt" else decrypt)(args.key, args.source, args.destination)
            print(args.cmd + " authenticated=true")
    except (OSError, ValueError, InvalidTag):
        parser.exit(1, "FATAL: backup cryptography failed (key, format or authentication)\n")


if __name__ == "__main__":
    main()