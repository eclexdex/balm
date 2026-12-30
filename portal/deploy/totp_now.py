#!/usr/bin/env python3
"""totp_now.py — RFC 6238 TOTP (SHA1, 30 s, 6 digits) for the e2e happy path.

  totp_now.py BASE32SECRET [step-offset]
Prints the 6-digit code for now (or now + step-offset*30s). Stdlib only.
"""
import base64
import hashlib
import hmac
import struct
import sys
import time


def totp(secret_b32, offset=0):
    key = base64.b32decode(secret_b32.upper() + "=" * (-len(secret_b32) % 8))
    counter = int(time.time()) // 30 + offset
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    o = digest[-1] & 0x0F
    code = (struct.unpack(">I", digest[o:o + 4])[0] & 0x7FFFFFFF) % 1_000_000
    return f"{code:06d}"


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    print(totp(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 0))
