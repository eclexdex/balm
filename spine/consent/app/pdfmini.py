"""Dependency-free single-page PDF writer (PDF 1.4, Courier, WinAnsi) for consent receipts.

Writes a structurally valid PDF with a correct xref table so pdftotext/any reader opens it.
Only printable ASCII is emitted (inputs are restricted upstream); long lines are wrapped.
"""
from __future__ import annotations

import textwrap

PAGE_W, PAGE_H = 612, 792          # US Letter, points
MARGIN = 54
FONT_SIZE = 9
LEADING = 12
WRAP = 92                           # Courier 9pt: 0.6*9 = 5.4pt/char -> 504pt usable ~ 93 chars
MAX_LINES = (PAGE_H - 2 * MARGIN) // LEADING


def _ascii(s: str) -> str:
    return "".join(ch if 32 <= ord(ch) < 127 else "?" for ch in s)


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def wrap_lines(lines: list) -> list:
    out = []
    for ln in lines:
        ln = _ascii(ln)
        if not ln:
            out.append("")
            continue
        out.extend(textwrap.wrap(ln, WRAP, subsequent_indent="    ", break_long_words=True) or [""])
    return out


def render_pdf(lines: list, title: str = "BALM consent receipt") -> bytes:
    body = wrap_lines(lines)
    if len(body) > MAX_LINES:
        body = body[: MAX_LINES - 1] + ["[... truncated: see HTML artifact for the full receipt ...]"]
    ops = ["BT", f"/F1 {FONT_SIZE} Tf", f"{LEADING} TL", f"{MARGIN} {PAGE_H - MARGIN} Td"]
    for i, ln in enumerate(body):
        if i:
            ops.append("T*")
        ops.append(f"({_esc(ln)}) Tj")
    ops.append("ET")
    stream = "\n".join(ops).encode("latin-1")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] "
         b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>" % (PAGE_W, PAGE_H)),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Title (" + _esc(_ascii(title)).encode("latin-1") + b") /Producer (balm-spine-consent pdfmini) >>",
    ]
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for num, obj in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % num + obj + b"\nendobj\n"
    xref_at = len(out)
    out += b"xref\n0 %d\n" % (len(objs) + 1)
    out += b"0000000000 65535 f \n"
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += (b"trailer\n<< /Size %d /Root 1 0 R /Info 6 0 R >>\nstartxref\n%d\n%%%%EOF\n"
            % (len(objs) + 1, xref_at))
    return bytes(out)


def check_xref(pdf: bytes) -> bool:
    """Self-check used by tools/verify.py: every xref offset points at 'N 0 obj'."""
    try:
        sx = pdf.rindex(b"startxref")
        xref_at = int(pdf[sx + 9:].split()[0])
        lines = pdf[xref_at:].split(b"\n")
        if lines[0].strip() != b"xref":
            return False
        count = int(lines[1].split()[1])
        for num in range(1, count):
            off = int(lines[2 + num][:10])
            if not pdf[off:].startswith(b"%d 0 obj" % num):
                return False
        return pdf.startswith(b"%PDF-") and pdf.rstrip().endswith(b"%%EOF")
    except Exception:  # noqa: BLE001
        return False
