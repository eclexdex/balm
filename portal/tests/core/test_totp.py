"""TOTP: RFC 6238 vectors, window, replay, QR, recovery codes."""
from __future__ import annotations

import base64

import pytest

from balm.core import totp

RFC_SECRET = base64.b32encode(b"12345678901234567890").decode().rstrip("=")


@pytest.mark.parametrize(
    "t,expect8",
    [
        (59, "94287082"),
        (1111111109, "07081804"),
        (1111111111, "14050471"),
        (1234567890, "89005924"),
        (2000000000, "69279037"),
        (20000000000, "65353130"),
    ],
)
def test_rfc6238_vectors(t, expect8):
    # 8-digit form per RFC 6238 appendix B; our API returns the last 6 digits
    eight = totp.totp_at(RFC_SECRET, t, digits=8)
    assert eight == expect8
    six = totp.totp_at(RFC_SECRET, t, digits=6)
    assert six == expect8[-6:]


def test_verify_exact_and_window():
    t = 1_700_000_000
    code = totp.totp_at(RFC_SECRET, t)
    assert totp.verify(RFC_SECRET, code, at=t) == (True, t // 30)
    # previous step code accepted within ±1 window
    prev = totp.totp_at(RFC_SECRET, t - 30)
    ok, step = totp.verify(RFC_SECRET, prev, at=t)
    assert ok and step == t // 30 - 1
    # two steps old is rejected
    old = totp.totp_at(RFC_SECRET, t - 60)
    assert totp.verify(RFC_SECRET, old, at=t)[0] is False


def test_verify_replay_rejected():
    t = 1_700_000_000
    step0 = t // 30
    code = totp.totp_at(RFC_SECRET, t)
    ok, step = totp.verify(RFC_SECRET, code, at=t, last_used_step=step0)
    assert ok is False  # same step cannot be reused
    next_code = totp.totp_at(RFC_SECRET, t + 30)
    assert totp.verify(RFC_SECRET, next_code, at=t + 30, last_used_step=step0)[0]


def test_verify_rejects_non_numeric():
    assert totp.verify(RFC_SECRET, "abcdef", at=59)[0] is False
    assert totp.verify(RFC_SECRET, "", at=59)[0] is False


def test_generate_secret_shape():
    s = totp.generate_secret()
    assert 26 <= len(s) <= 32
    base64.b32decode(s + "=" * ((-len(s)) % 8))  # decodable base32
    assert isinstance(totp.generate_secret(20), str)


def test_otpauth_url():
    u = totp.otpauth_url("JBSWY3DPEHPK3PXP", "a@example.test")
    assert u.startswith("otpauth://totp/")
    assert "a%40example.test" in u
    assert "secret=JBSWY3DPEHPK3PXP" in u
    assert "issuer=BALM" in u
    assert "period=30" in u and "digits=6" in u


def test_qr_svg_is_inline_svg():
    svg = totp.qr_svg("JBSWY3DPEHPK3PXP", "a@example.test")
    assert svg.lstrip().startswith("<svg") or "<svg" in svg
    assert "path" in svg.lower()
    uri = totp.qr_svg_data_uri("JBSWY3DPEHPK3PXP", "a@example.test")
    assert uri.startswith("data:image/svg+xml;base64,")
    base64.b64decode(uri.split(",", 1)[1])  # decodable


def test_recovery_codes_shape():
    codes = totp.generate_recovery_codes(10)
    assert len(codes) == 10
    assert len(set(codes)) == 10
    for c in codes:
        # QC-8: 8+8 chars over the 31-char alphabet (~79 bits each)
        assert len(c) == 17 and c[8] == "-"
        assert c.replace("-", "").isalnum()
