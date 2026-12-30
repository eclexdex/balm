"""balm.core.totp — RFC 6238 TOTP (SHA1/30 s/6 digits) + enrollment helpers.

TOTP is implemented locally (hmac/hashlib, stdlib only). The QR code for the
otpauth:// URL is generated server-side as an inline SVG by the pure-Python
`qrcode` package (BSD-3-Clause, qrcode==8.2, PyPI) — no external service is
contacted.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time
import unicodedata
from urllib.parse import quote


def generate_secret(nbytes: int = 20) -> str:
    return base64.b32encode(secrets.token_bytes(nbytes)).decode("ascii").rstrip("=")


def _decode_secret(secret_b32: str) -> bytes:
    s = secret_b32.strip().replace(" ", "").upper()
    pad = (-len(s)) % 8
    return base64.b32decode(s + "=" * pad, casefold=True)


def totp_at(secret_b32: str, t: int, *, step: int = 30, digits: int = 6) -> str:
    """RFC 6238, HMAC-SHA1, truncated to `digits`."""
    counter = int(t // step)
    msg = counter.to_bytes(8, "big")
    mac = hmac.new(_decode_secret(secret_b32), msg, hashlib.sha1).digest()
    off = mac[-1] & 0x0F
    code = (
        ((mac[off] & 0x7F) << 24)
        | (mac[off + 1] << 16)
        | (mac[off + 2] << 8)
        | mac[off + 3]
    )
    return str(code % (10**digits)).zfill(digits)


def verify(
    secret_b32: str,
    code: str,
    *,
    at: int | None = None,
    window: int = 1,
    last_used_step: int = 0,
) -> tuple[bool, int]:
    """Returns (ok, matched_step). A step <= last_used_step is replay and
    fails. Constant-time comparison per candidate.

    ERRATA E41: digits of any script are read as the digits they are (an input
    method's full-width "１２３", an Arabic keyboard's "١٢٣"); anything else is
    a wrong code. Only ASCII reaches compare_digest, which raises on any other
    text (a 500, counted toward the sign-in pause)."""
    if not code or not code.strip().isdecimal():
        return (False, 0)
    code = "".join(str(unicodedata.decimal(c)) for c in code.strip())
    t0 = at if at is not None else int(time.time())
    base = t0 // 30
    for delta in (0, -1, 1):  # ±1 step
        step = base + delta
        if step <= last_used_step:
            continue
        expect = totp_at(secret_b32, step * 30)
        if hmac.compare_digest(expect, code):
            return (True, step)
    return (False, 0)


def otpauth_url(secret_b32: str, email: str, issuer: str = "BALM") -> str:
    label = quote(f"{issuer}:{email}")
    return f"otpauth://totp/{label}?secret={secret_b32}&issuer={quote(issuer)}&algorithm=SHA1&digits=6&period=30"


def qr_svg(secret_b32: str, email: str, issuer: str = "BALM") -> str:
    """Inline SVG (no external font/CDN/image service) of the otpauth URL."""
    import qrcode
    import qrcode.image.svg

    url = otpauth_url(secret_b32, email, issuer)
    img = qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage, border=2)
    import io

    buf = io.BytesIO()
    img.save(buf)
    return buf.getvalue().decode("utf-8")


def qr_svg_data_uri(secret_b32: str, email: str, issuer: str = "BALM") -> str:
    svg = qr_svg(secret_b32, email, issuer)
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode("utf-8")).decode("ascii")


def generate_recovery_codes(n: int = 10) -> list[str]:
    """Crockford-ish groups: xxxxxxxx-xxxxxxxx (lowercase, unambiguous).

    QC-8: 16 chars over the 31-char alphabet ~ 79 bits per code (was
    10 chars / ~49.5 bits). Pre-fix 5+5 codes remain verifiable (auth
    accepts both shapes) so issued codes are not invalidated by the change."""
    alpha = "abcdefghjkmnpqrstuvwxyz23456789"
    out = []
    for _ in range(n):
        a = "".join(secrets.choice(alpha) for _ in range(8))
        b = "".join(secrets.choice(alpha) for _ in range(8))
        out.append(f"{a}-{b}")
    return out
