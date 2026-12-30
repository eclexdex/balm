"""balm.core.docread — open any common document and return its text.

One front door for "what is this file and what does it say": the type is told
from the bytes (never from the file name), and each type is opened with what
the production server has: pypdfium2 (PDF), pillow (pictures), the standard
library (text, CSV, RTF, HTML, the zipped-XML office formats, e-mail, XML,
JSON) and the host's `tesseract` for pages that are pictures. A vision model
can be handed in by the caller as a plain function; this module never calls a
model, never opens the network and never reads or writes a file on disk.

Every document is treated as hostile:

  * XML is parsed with expat directly. Entity declarations are refused (no
    entity expansion, no external entities); nothing outside the document is
    ever fetched; depth and element counts are capped.
  * Zip containers (docx, odt, xlsx, ods, pptx, archives) are read in memory
    with caps on entries, on each entry, on the total, and on how far the
    container may expand against its own size. No entry is read past its cap,
    whatever size it states. Nothing is extracted to a path.
  * PDF pages and pictures are capped in count and in pixels before anything
    is rendered. Only the picture formats listed in IMAGE_FORMATS are decoded.
  * HTML is read as text: scripts, styles and embedded objects are dropped and
    no link or picture address in it is followed.
  * `tesseract` is run with a fixed argument list, the picture on its standard
    input, a time limit, and no shell.

open_document() never raises on a bad document: a file that cannot be opened
comes back `readable=False` with a plain explanation and a suggestion.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import threading
import time
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from html.parser import HTMLParser
from typing import Callable, Iterator
from xml.parsers import expat

# ------------------------------------------------------------------ limits
MAX_TEXT_CHARS = 2_000_000        # text kept from one document
MAX_PDF_PAGES = 1000              # pages of one PDF whose text is read
MAX_OCR_PAGES = 40                # pages or pictures read by tesseract per document
MAX_VISION_PAGES = 12             # pages or pictures read by the vision model per document
MAX_IMAGE_PIXELS = 60_000_000     # a picture larger than this is not decoded
MAX_IMAGE_FRAMES = 20             # frames of a multi-page TIFF or GIF
OCR_LONG_SIDE = 2200              # pixels on the long side of a page handed to OCR
PREVIEW_LONG_SIDE = 1400
TESSERACT_TIMEOUT_S = 90.0
OCR_USABLE = 55.0                 # mean word confidence below which a tesseract reading is called poor
OCR_SURE = 75.0                   # with a vision model on hand, below this the model reads the page instead
MAX_XML_BYTES = 48 * 1024 * 1024
MAX_XML_ELEMENTS = 4_000_000      # streamed elements of one XML part
MAX_TREE_ELEMENTS = 400_000       # elements of an XML part held as a tree
MAX_XML_DEPTH = 256
MAX_JSON_BYTES = 32 * 1024 * 1024
ZIP_MAX_ENTRIES = 5000
ZIP_MAX_MEMBER = 64 * 1024 * 1024
ZIP_MAX_TOTAL = 256 * 1024 * 1024
ZIP_MAX_RATIO = 200               # what a container unpacks to against its own size
ZIP_RATIO_FREE = 16 * 1024 * 1024
ARCHIVE_MAX_DOCS = 200            # documents taken from one zip archive
MAX_NEST = 2                      # a document inside an e-mail inside a zip, no deeper
MAX_ROWS = 20_000                 # table rows read from one spreadsheet or CSV
MAX_COLS = 256                    # table columns read (ERRATA E41: was 64; a wider table is said to be cut)
MAX_REPEAT = 64                   # repeated cells / rows honoured in a spreadsheet
MAX_ATTACHMENTS = 20

IMAGE_FORMATS = ("PNG", "JPEG", "GIF", "BMP", "TIFF", "WEBP")

# kind -> (family, mime, plain name). The family is what a lane stores as the
# coarse document kind; the plain name is what a person is told.
KINDS: dict[str, tuple[str, str, str]] = {
    "pdf": ("pdf", "application/pdf", "PDF"),
    "png": ("image", "image/png", "picture (PNG)"),
    "jpeg": ("image", "image/jpeg", "photo (JPEG)"),
    "gif": ("image", "image/gif", "picture (GIF)"),
    "bmp": ("image", "image/bmp", "picture (BMP)"),
    "tiff": ("image", "image/tiff", "scan (TIFF)"),
    "webp": ("image", "image/webp", "picture (WebP)"),
    "text": ("text", "text/plain", "text file"),
    "markdown": ("text", "text/markdown", "Markdown text"),
    "json": ("text", "application/json", "data file (JSON)"),
    "xml": ("text", "application/xml", "data file (XML)"),
    "csv": ("sheet", "text/csv", "table (CSV)"),
    "tsv": ("sheet", "text/tab-separated-values", "table (TSV)"),
    "xlsx": ("sheet", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
             "Excel spreadsheet"),
    "ods": ("sheet", "application/vnd.oasis.opendocument.spreadsheet", "OpenDocument spreadsheet"),
    "rtf": ("office", "application/rtf", "rich text document (RTF)"),
    "docx": ("office", "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
             "Word document"),
    "odt": ("office", "application/vnd.oasis.opendocument.text", "OpenDocument text"),
    "pptx": ("office", "application/vnd.openxmlformats-officedocument.presentationml.presentation",
             "PowerPoint slides"),
    "odp": ("office", "application/vnd.oasis.opendocument.presentation", "OpenDocument slides"),
    "html": ("web", "text/html", "web page (HTML)"),
    "eml": ("email", "message/rfc822", "e-mail message"),
    "ccda": ("health", "application/xml", "health-record exchange file (C-CDA)"),
    "fhir": ("fhir", "application/fhir+json", "health-record exchange file (FHIR)"),
    "zip": ("archive", "application/zip", "zip archive"),
    # kept as files, not opened
    "ole": ("file", "application/x-ole-storage", "older Office file"),
    "heic": ("file", "image/heic", "iPhone-format photo (HEIC)"),
    "dicom": ("file", "application/dicom", "medical image (DICOM)"),
    "media": ("file", "application/octet-stream", "sound or video file"),
    "packed": ("file", "application/octet-stream", "compressed archive"),
    "iwork": ("file", "application/octet-stream", "Apple Pages, Numbers or Keynote file"),
    "epub": ("file", "application/epub+zip", "e-book"),
    "unknown": ("file", "application/octet-stream", "file"),
}

# Why a kind is kept as a file, and what to do about it.
STORED_ONLY: dict[str, tuple[str, str]] = {
    "ole": ("This is an older Word, Excel or PowerPoint file (.doc, .xls or .ppt). "
            "BALM cannot open that format here.",
            "Open it and save it as PDF, or as .docx or .xlsx, then add that."),
    "heic": ("This is an iPhone-format photo (HEIC). BALM cannot open that format here.",
             "Export it as JPEG or as PDF and add that."),
    "dicom": ("This is a medical image file (DICOM), not a document.",
              "Add it on the Imaging card, where scans are shown and read."),
    "media": ("This is a sound or video file. BALM keeps it but cannot read it.", ""),
    "packed": ("This is a compressed archive BALM cannot open. Only .zip archives are opened.",
               "Unpack it and add the files inside, or put them in a .zip."),
    "iwork": ("This is an Apple Pages, Numbers or Keynote file. BALM cannot open that format here.",
              "Export it as PDF and add that."),
    "epub": ("This is an e-book file. BALM keeps it but does not read it.",
             "If it is a record, export it as PDF and add that."),
    "unknown": ("BALM does not recognise this kind of file, so it could not read it.",
                "If it is a document, export it as PDF and add that."),
    "pdf_locked": ("This PDF is locked with a password, so BALM cannot read it.",
                   "Open it with its password, print or export it to a new PDF without one, "
                   "and add that."),
    "pdf_damaged": ("This PDF is damaged or incomplete and could not be opened.",
                    "Download or export it again and add the new copy."),
    "image_damaged": ("This picture is damaged or incomplete and could not be opened.",
                      "Take or export the picture again and add the new copy."),
    "image_huge": ("This picture is too large to open safely.",
                   "Save a smaller copy, or export it as PDF, and add that."),
    "hostile": ("This file is built in a way that could harm the program reading it, "
                "so BALM did not open it.",
                "Export it as PDF from the program that made it and add that."),
    "too_big": ("This file unpacks to more than BALM will read in one go.",
                "Split it into smaller files, or export it as PDF, and add those."),
    "locked": ("This file is locked with a password, so BALM cannot read it.",
               "Save a copy without the password and add that."),
    "damaged": ("This file is damaged or incomplete and could not be opened.",
                "Download or export it again and add the new copy."),
    "nested": ("This is a file packed inside another packed file; BALM does not open that deep.",
               "Unpack it and add the files inside."),
}

METHOD_WORDS = {
    "text": "the file's own text",
    "ocr": "text recognition on this server (tesseract)",
    "vision": "the AI vision model",
}


# ------------------------------------------------------------------ results
class Hostile(Exception):
    """The document is built to hurt its reader (entity declarations, a zip
    bomb, absurd nesting). It is not opened."""


class TooBig(Exception):
    """The document, or a part of it, is larger than the caps allow."""


class Locked(Exception):
    """Password-protected."""


class Malformed(Exception):
    """Not well-formed enough to read."""


@dataclass(frozen=True)
class Sniffed:
    kind: str

    @property
    def family(self) -> str:
        return KINDS[self.kind][0]

    @property
    def mime(self) -> str:
        return KINDS[self.kind][1]

    @property
    def name(self) -> str:
        return KINDS[self.kind][2]

    @property
    def opens(self) -> bool:
        return self.family != "file"


@dataclass
class Page:
    number: int
    method: str        # text | ocr | vision | none
    start: int = 0     # offset of the page in Opened.text
    end: int = 0

    def as_dict(self) -> dict:
        return {"n": self.number, "method": self.method, "start": self.start, "end": self.end}


@dataclass
class Opened:
    kind: str
    readable: bool
    text: str = ""
    pages: list[Page] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)     # plain sentences about limits met
    why_not: str = ""                                   # when not readable
    suggestion: str = ""
    reason: str = ""                                    # a code: pdf_locked, hostile, ...
    tables: list[list[list[str]]] = field(default_factory=list)
    truncated: bool = False
    page_count: int = 0                                 # pages the file says it has
    pictures_unread: int = 0                            # picture pages left unread (cap, time, or nothing to read them)
    recognised: dict = field(default_factory=dict)      # picture digest -> [text, confidence] (not serialised)
    tree: object = None                                 # parsed XML of a C-CDA (not serialised)
    data: object = None                                 # parsed JSON of a FHIR file (not serialised)

    @property
    def family(self) -> str:
        return KINDS.get(self.kind, KINDS["unknown"])[0]

    @property
    def mime(self) -> str:
        return KINDS.get(self.kind, KINDS["unknown"])[1]

    @property
    def methods(self) -> list[str]:
        seen: list[str] = []
        for p in self.pages:
            if p.method != "none" and p.method not in seen:
                seen.append(p.method)
        return seen

    def as_dict(self) -> dict:
        return {"kind": self.kind, "family": self.family, "readable": self.readable,
                "chars": len(self.text), "pages": [p.as_dict() for p in self.pages],
                "page_count": self.page_count or len(self.pages), "methods": self.methods,
                "notes": list(self.notes), "why_not": self.why_not,
                "suggestion": self.suggestion, "reason": self.reason,
                "truncated": self.truncated}


@dataclass
class Ocr:
    """How pages that are pictures get read. `vision` is a function the caller
    supplies (PNG bytes -> the words in the picture); it is only ever handed in
    when the person has allowed a model to read their records."""
    tesseract: bool = True
    vision: Callable[[bytes], str] | None = None
    max_ocr_pages: int = MAX_OCR_PAGES
    max_vision_pages: int = MAX_VISION_PAGES
    # Bounds a caller may tighten (Records reads every document once when it
    # is stored, with smaller ones than a reading the person asks for).
    max_pdf_pages: int = MAX_PDF_PAGES
    max_chars: int = MAX_TEXT_CHARS
    tesseract_timeout: float = TESSERACT_TIMEOUT_S
    deadline: float | None = None     # time.monotonic() after which no further picture page is recognised
    # Pictures tesseract already read, by the SHA-256 of the exact picture it
    # was given: digest -> [text, confidence]. A page found here is not
    # recognised again; every other decision about it is made as usual.
    known: dict | None = None


class _Budget:
    def __init__(self, ocr: Ocr | None):
        self.ocr = ocr or Ocr()
        self.ocr_used = 0
        self.vision_used = 0
        self.skipped = 0          # picture pages left unread: nothing available to read them
        self.over = 0             # picture pages left unread: the per-document cap was reached
        self.late = 0             # picture pages left unread: the time allowed for the document ran out
        self.poor = 0             # pages whose recognised text is of low confidence
        self.failed = 0           # picture pages left unread: the vision model did not answer
        self.recalled = 0         # look-ups in ocr.known, with nothing else to read the page, that found nothing
        self.kept = 0             # picture pages given their earlier reading (ocr.known) without tesseract
        self.done: dict = {}      # picture digest -> [text, confidence], for every picture tesseract read

    def has_tesseract(self) -> bool:
        return bool(self.ocr.tesseract and tesseract_path())

    def out_of_time(self) -> bool:
        return self.ocr.deadline is not None and time.monotonic() >= self.ocr.deadline

    def can_tesseract(self) -> bool:
        return (self.has_tesseract() and self.ocr_used < self.ocr.max_ocr_pages
                and not self.out_of_time())

    def can_vision(self) -> bool:
        return self.ocr.vision is not None and self.vision_used < self.ocr.max_vision_pages

    def can_recall(self) -> bool:
        """ERRATA E41: without tesseract (the person asked the vision model to
        read the pictures) the readings tesseract made of this document before
        (ocr.known) still stand in for a picture the model does not read: past
        its page limit, or when its call fails. A look-up that finds the
        page's reading is not counted (blank pages between must not use up
        the allowance of the pages that had words); once as many look-ups as
        there are kept readings have found nothing, no more are made."""
        known = self.ocr.known or {}
        return bool(known) and not self.has_tesseract() and self.recalled < len(known)

    def can_read(self) -> bool:
        return self.can_tesseract() or self.can_vision() or self.can_recall()

    def miss(self) -> None:
        """One picture page that will not be read, and which reason applies."""
        if self.out_of_time() and (self.has_tesseract() or self.ocr.vision is not None):
            self.late += 1
        elif self.has_tesseract() or self.ocr.vision is not None:
            self.over += 1
        else:
            self.skipped += 1


def _stored_only(kind: str, reason: str | None = None) -> Opened:
    why, hint = STORED_ONLY[reason or kind]
    return Opened(kind=kind, readable=False, why_not=why, suggestion=hint, reason=reason or kind)


# ------------------------------------------------------------------ text
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_TRAILING = re.compile(r"[ \t]+\n")
_BLANKS = re.compile(r"\n{4,}")


def clean_text(text: str) -> str:
    """Line ends unified, control characters and trailing blanks removed, long
    runs of empty lines shortened. Words are never changed."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\u2028", "\n").replace("\u2029", "\n")
    text = _CONTROL.sub("", text).replace("\u00a0", " ").replace("\ufeff", "")
    text = _TRAILING.sub("\n", text)
    return _BLANKS.sub("\n\n\n", text).strip("\n")


# Well-formed UTF-8 sequences beyond ASCII (2 to 4 bytes, no surrogates or overlongs).
_UTF8_SEQ = re.compile(rb"[\xc2-\xdf][\x80-\xbf]|\xe0[\xa0-\xbf][\x80-\xbf]|[\xe1-\xec\xee\xef][\x80-\xbf]{2}"
                       rb"|\xed[\x80-\x9f][\x80-\xbf]|\xf0[\x90-\xbf][\x80-\xbf]{2}|[\xf1-\xf3][\x80-\xbf]{3}"
                       rb"|\xf4[\x80-\x8f][\x80-\xbf]{2}")
_HIGH_BYTES = bytes(range(0x80, 0x100))


def _mostly_utf8(data: bytes) -> bool:
    """ERRATA E41: more well-formed UTF-8 characters than stray bytes beyond
    ASCII (a UTF-8 note with one pasted cp1252 byte is still UTF-8)."""
    rest, valid = _UTF8_SEQ.subn(b"", data)
    stray = len(rest) - len(rest.translate(None, _HIGH_BYTES))
    return valid > stray


def _decode(data: bytes, codec: str, partial: bool, errors: str = "strict") -> str:
    """`partial`: the bytes are the start of a longer file, so a character
    cut at their end is left off instead of making them undecodable."""
    if partial:
        import codecs  # noqa: PLC0415

        return codecs.getincrementaldecoder(codec)(errors).decode(data, final=False)
    return data.decode(codec, errors)


def decode_text(data: bytes, *, partial: bool = False) -> str | None:
    """The text of a file that is text; None when the bytes are not text.
    `partial`: `data` is the start of a longer file (ERRATA E41)."""
    if not data:
        return ""
    for bom, codec in ((b"\xef\xbb\xbf", "utf-8-sig"), (b"\xff\xfe\x00\x00", "utf-32"),
                       (b"\x00\x00\xfe\xff", "utf-32"), (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16")):
        if data.startswith(bom):
            try:
                return _decode(data, codec, partial)
            except UnicodeDecodeError:
                if codec != "utf-8-sig":
                    return None
                # ERRATA E41: the mark says UTF-8: a byte that is not is replaced,
                # as for a file without the mark, unless much of it is not
                text = _decode(data, codec, partial, "replace")
                if text[:65536].count("\ufffd") > max(2, len(text[:65536]) // 200):
                    return None
                return text
    sample = data[:65536]
    if b"\x00" in sample:
        half = max(1, len(sample) // 2)
        for codec, zeros in (("utf-16-le", sample[1::2].count(0)), ("utf-16-be", sample[0::2].count(0))):
            if zeros > half * 0.6:
                try:
                    return _decode(data, codec, partial)
                except UnicodeDecodeError:
                    return None
        return None
    try:
        text = _decode(data, "utf-8", partial)
    except UnicodeDecodeError:
        # ERRATA E41: a stray byte in a file that is mostly UTF-8 is replaced;
        # the file is read as cp1252, as before, when it is not (or when too
        # many bytes would be replaced)
        text = data.decode("utf-8", errors="replace") if _mostly_utf8(data) else None
        if text is None or text[:65536].count("\ufffd") > max(2, len(text[:65536]) // 200):
            text = data.decode("cp1252", errors="replace")
            if text[:65536].count("\ufffd") > max(2, len(text[:65536]) // 200):
                return None
    head = text[:65536]
    if len(_CONTROL.findall(head)) > max(4, len(head) // 50):
        return None
    return text


# ------------------------------------------------------------------ sniff
_ZIP_MAGIC = (b"PK\x03\x04", b"PK\x05\x06")
_HEIC_BRANDS = (b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"mif1", b"msf1", b"heif", b"avif", b"avis")
_HTML_TAG = re.compile(r"<(html|head|body|div|p|span|table|tr|td|script|style|meta|title|h[1-6]|br|a|img|ul|ol|li|"
                       r"form|iframe|font|center|b|i|u|strong|em|pre|section|article|header|footer|nav|link|svg|"
                       r"object|embed)\b", re.I)
_MAIL_HEADERS = {"from", "to", "subject", "date", "message-id", "mime-version", "received", "content-type",
                 "return-path", "delivered-to", "cc", "reply-to"}
_MD_MARK = re.compile(r"(?m)^(#{1,6} \S|[-*+] \[[ xX]\] |```|\|[ :-]*-{3,}|> \S)|\*\*[^*\n]+\*\*|\[[^\]\n]+\]\([^)\n]+\)")
_MD_HEAD = re.compile(r"(?m)^#{1,6} \S")


def _zip_kind(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = set(zf.namelist()[:ZIP_MAX_ENTRIES])
            if "word/document.xml" in names:
                return "docx"
            if "xl/workbook.xml" in names:
                return "xlsx"
            if "ppt/presentation.xml" in names:
                return "pptx"
            if "mimetype" in names:
                info = zf.getinfo("mimetype")
                if info.file_size <= 200 and not info.flag_bits & 0x1:
                    with zf.open(info) as fh:
                        mt = fh.read(200).decode("ascii", "replace").strip()
                    if mt == "application/vnd.oasis.opendocument.text":
                        return "odt"
                    if mt == "application/vnd.oasis.opendocument.spreadsheet":
                        return "ods"
                    if mt == "application/vnd.oasis.opendocument.presentation":
                        return "odp"
                    if mt == "application/epub+zip":
                        return "epub"
            if any(n.startswith("Index/") and n.endswith(".iwa") for n in names) or "Index.zip" in names:
                return "iwork"
    except (zipfile.BadZipFile, OSError, ValueError, RuntimeError, NotImplementedError, EOFError):
        pass
    return "zip"


def _delimited(lines: list[str]) -> str | None:
    """"csv" or "tsv" when the first lines split into the same number of
    columns on one delimiter."""
    if len(lines) < 2:
        return None
    for delim, kind in (("\t", "tsv"), (",", "csv"), (";", "csv"), ("|", "csv")):
        try:
            rows = list(csv.reader(lines, delimiter=delim))
        except csv.Error:
            continue
        widths = [len(r) for r in rows if r]
        if not widths:
            continue
        mode = max(set(widths), key=widths.count)
        if mode < 2 or widths.count(mode) < len(widths) * 0.8:
            continue
        if delim != "\t" and len(widths) < 3 and mode < 3:
            continue
        if delim in (",", ";") and sum(len(c) for r in rows for c in r) / max(1, sum(widths)) > 60:
            continue  # long sentences that happen to hold commas are prose
        return kind
    return None


def _text_kind(text: str) -> str:
    head = text[:65536]
    stripped = head.lstrip()
    low = stripped[:4096].lower()
    if low.startswith("{\\rtf"):
        return "rtf"
    if low.startswith("<"):
        if "<clinicaldocument" in head[:40000].lower() and "urn:hl7-org:v3" in head[:40000]:
            return "ccda"
        if low.startswith("<!doctype html") or "<html" in low[:2048]:
            return "html"
        if low.startswith("<?xml"):
            return "xml"
        if _HTML_TAG.search(low):
            return "html"
        if re.match(r"<[a-z_][\w:.-]*[\s>/]", low):
            return "xml"
    if stripped[:1] in ("{", "[") and len(text) <= MAX_JSON_BYTES:
        try:
            parsed = json.loads(text)
        except (ValueError, RecursionError):
            parsed = None
        if isinstance(parsed, dict) and isinstance(parsed.get("resourceType"), str):
            return "fhir"
        if isinstance(parsed, (dict, list)):
            return "json"
    lines = head.split("\n")
    if lines and (re.match(r"[A-Za-z][A-Za-z0-9-]*:\s", lines[0]) or lines[0].startswith("From ")):
        names = set()
        for line in lines[:200]:
            if not line.strip():
                break
            m = re.match(r"([A-Za-z][A-Za-z0-9-]*):", line)
            if m:
                names.add(m.group(1).lower())
        if len(names & _MAIL_HEADERS) >= 2 and names & {"from", "received", "message-id", "mime-version"}:
            return "eml"
    filled = [ln for ln in (ln.rstrip("\r") for ln in lines[:40]) if ln.strip()]
    if len(text) > 65536 and filled:
        filled = filled[:-1]  # the sample may end in the middle of a line
    found = _delimited(filled[:30])
    if found:
        return found
    if len(_MD_HEAD.findall(head)) >= 2 or (len(_MD_HEAD.findall(head)) >= 1 and len(_MD_MARK.findall(head)) >= 3):
        return "markdown"
    return "text"


def sniff(data: bytes) -> Sniffed:
    """What a file is, from its bytes alone. The file name is never asked."""
    if not data:
        return Sniffed("unknown")
    at = data[:1024].find(b"%PDF-")
    if at == 0:
        return Sniffed("pdf")
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return Sniffed("png")
    if data.startswith(b"\xff\xd8\xff"):
        return Sniffed("jpeg")
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return Sniffed("gif")
    if data[:4] in (b"II*\x00", b"MM\x00*"):
        return Sniffed("tiff")
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return Sniffed("webp")
    if data[:2] == b"BM" and len(data) >= 26 and int.from_bytes(data[14:18], "little") in (12, 40, 52, 56, 64, 108, 124):
        return Sniffed("bmp")
    if data[4:8] == b"ftyp":
        return Sniffed("heic" if data[8:12] in _HEIC_BRANDS else "media")
    if data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        return Sniffed("ole")
    if data[:4] in _ZIP_MAGIC:
        return Sniffed(_zip_kind(data))
    if (data[:2] == b"\x1f\x8b" or data[:6] == b"7z\xbc\xaf\x27\x1c" or data[:4] == b"Rar!"
            or data[:3] == b"BZh" or data[:6] == b"\xfd7zXZ\x00"):
        return Sniffed("packed")
    if (data[:4] in (b"RIFF", b"OggS", b"fLaC", b"\x1aE\xdf\xa3") or data[:3] == b"ID3"
            or data[:2] in (b"\xff\xfb", b"\xff\xf3")):
        return Sniffed("media")
    # ERRATA E41: the header may sit behind a few stray bytes, but only in a
    # file that no known signature starts: a zip whose first entry is stored
    # uncompressed carries its PDF's "%PDF-" a few bytes in.
    if at > 0 and (at <= 16 or decode_text(data[:at]) is None):
        return Sniffed("pdf")
    if data[128:132] == b"DICM":
        return Sniffed("dicom")
    text = decode_text(data[:262144], partial=True) if len(data) > 262144 else decode_text(data)
    if text is None:
        return Sniffed("unknown")
    if len(data) > 262144 and text.lstrip()[:1] in ("{", "["):
        whole = decode_text(data)  # JSON has to be read whole to be told from text
        if whole is not None:
            text = whole
    return Sniffed(_text_kind(text))


# ------------------------------------------------------------------ XML
def _local(name: str) -> str:
    return name.rsplit("}", 1)[-1]


def xml_events(data: bytes, *, max_elements: int = MAX_XML_ELEMENTS,
               max_depth: int = MAX_XML_DEPTH) -> Iterator[tuple[str, str, object]]:
    """("start", name, attrs) / ("end", name, None) / ("text", "", chars), with
    namespaces dropped from element and attribute names. Raises Hostile on any
    entity declaration, TooBig past the caps, Malformed on bad XML. Nothing
    outside the document is read: expat is never given a way to fetch."""
    if len(data) > MAX_XML_BYTES:
        raise TooBig("xml part too large")
    parser = expat.ParserCreate(namespace_separator="}")
    parser.buffer_text = True
    out: list = []
    state = {"n": 0, "depth": 0}

    def start(name, attrs):
        state["n"] += 1
        state["depth"] += 1
        if state["depth"] > max_depth:
            raise Hostile("xml nested too deep")
        if state["n"] > max_elements:
            raise TooBig("too many xml elements")
        out.append(("start", _local(name), {_local(k): v for k, v in attrs.items()}))

    def end(name):
        state["depth"] -= 1
        out.append(("end", _local(name), None))

    def chars(text):
        out.append(("text", "", text))

    def forbid(*_args):
        raise Hostile("entity declarations are not read")

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = chars
    parser.EntityDeclHandler = forbid
    parser.UnparsedEntityDeclHandler = forbid
    parser.ExternalEntityRefHandler = forbid
    try:
        parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    except Exception:  # noqa: BLE001 — an expat built without DTD support has nothing to switch off
        pass
    try:
        for i in range(0, len(data), 65536):
            parser.Parse(data[i:i + 65536], False)
            if out:
                yield from out
                out.clear()
        parser.Parse(b"", True)
    except expat.ExpatError as exc:
        raise Malformed("xml is not well formed") from exc
    yield from out


class Node:
    """One XML element: tag and attributes without namespaces, and its content
    in document order (strings and Nodes)."""
    __slots__ = ("tag", "attrs", "content")

    def __init__(self, tag: str, attrs: dict):
        self.tag, self.attrs, self.content = tag, attrs, []

    @property
    def kids(self) -> list["Node"]:
        return [c for c in self.content if isinstance(c, Node)]

    def kid(self, tag: str) -> "Node | None":
        for c in self.content:
            if isinstance(c, Node) and c.tag == tag:
                return c
        return None

    def all(self, tag: str) -> list["Node"]:
        return [c for c in self.content if isinstance(c, Node) and c.tag == tag]

    def walk(self, tag: str | None = None) -> Iterator["Node"]:
        stack = [self]
        while stack:
            node = stack.pop()
            if tag is None or node.tag == tag:
                yield node
            stack.extend(reversed(node.kids))

    def text(self) -> str:
        parts: list[str] = []
        stack: list = [self]
        while stack:
            item = stack.pop()
            if isinstance(item, str):
                parts.append(item)
            else:
                stack.extend(reversed(item.content))
        return " ".join("".join(parts).split())


def xml_tree(data: bytes, *, max_elements: int = MAX_TREE_ELEMENTS) -> Node:
    """A whole XML document as Nodes, under the same protections as xml_events."""
    root: Node | None = None
    stack: list[Node] = []
    for kind, name, value in xml_events(data, max_elements=max_elements):
        if kind == "start":
            node = Node(name, value)  # type: ignore[arg-type]
            if stack:
                stack[-1].content.append(node)
            elif root is None:
                root = node
            stack.append(node)
        elif kind == "end":
            if stack:
                stack.pop()
        elif stack:
            stack[-1].content.append(value)
    if root is None:
        raise Malformed("empty xml")
    return root


# ------------------------------------------------------------------ zip
class _Zip:
    """A zip container read in memory, never past the caps."""

    def __init__(self, data: bytes):
        try:
            self.zf = zipfile.ZipFile(io.BytesIO(data))
            infos = self.zf.infolist()
        except (zipfile.BadZipFile, OSError, ValueError, RuntimeError, NotImplementedError, EOFError) as exc:
            raise Malformed("not a readable zip") from exc
        if len(infos) > ZIP_MAX_ENTRIES:
            raise TooBig("too many entries")
        stated = sum(max(0, i.file_size) for i in infos)
        if stated > ZIP_RATIO_FREE + ZIP_MAX_RATIO * len(data):
            raise Hostile("the archive unpacks to far more than its own size")
        self.infos = {i.filename: i for i in infos}
        self.order = [i.filename for i in infos]
        self.total = 0

    def has(self, name: str) -> bool:
        return name in self.infos

    def read(self, name: str, cap: int = ZIP_MAX_MEMBER) -> bytes:
        info = self.infos[name]
        if info.flag_bits & 0x1:
            raise Locked("entry is encrypted")
        if info.file_size > cap:
            raise TooBig("entry too large")
        try:
            with self.zf.open(info) as fh:
                data = fh.read(cap + 1)
        except (zipfile.BadZipFile, OSError, ValueError, RuntimeError, NotImplementedError, EOFError) as exc:
            if "password" in str(exc).lower() or "encrypt" in str(exc).lower():
                raise Locked("entry is encrypted") from exc
            raise Malformed("entry could not be read") from exc
        if len(data) > cap:
            raise Hostile("entry holds more than it states")
        self.total += len(data)
        if self.total > ZIP_MAX_TOTAL:
            raise TooBig("archive too large")
        return data


_JUNK_NAMES = (".ds_store", "thumbs.db", "desktop.ini")


def _display_name(name: str) -> str:
    """An archive entry's name for display: folders kept, nothing that climbs."""
    parts = [p for p in name.replace("\\", "/").split("/") if p and p not in (".", "..")]
    text = " / ".join("".join(ch for ch in p if ch.isprintable()) for p in parts)
    return text[:200] or "file"


def zip_members(data: bytes, *, max_docs: int = ARCHIVE_MAX_DOCS) -> tuple[list[tuple[str, bytes]], list[str]]:
    """The files of a zip archive of documents as (name, bytes), and plain
    notes about anything left out. Raises Hostile / TooBig / Locked / Malformed
    for an archive that is refused whole."""
    zf = _Zip(data)
    out: list[tuple[str, bytes]] = []
    notes: list[str] = []
    left = 0
    for name in zf.order:
        info = zf.infos[name]
        base = name.replace("\\", "/").rsplit("/", 1)[-1]
        if name.endswith("/") or not base or base.startswith("._") or base.lower() in _JUNK_NAMES \
                or name.startswith("__MACOSX/") or info.file_size == 0:
            continue
        if len(out) >= max_docs:
            left += 1
            continue
        shown = _display_name(name)
        try:
            out.append((shown, zf.read(name)))
        except Locked:
            notes.append(f"{shown} is locked with a password and was left out.")
        except TooBig:
            notes.append(f"{shown} is too large to unpack and was left out.")
    if left:
        notes.append(f"The archive holds more than {max_docs} files; {left} were left out.")
    return out, notes


# ------------------------------------------------------------------ pictures and OCR
_TESS_PATHS = ("/usr/bin/tesseract", "/usr/local/bin/tesseract", "/opt/homebrew/bin/tesseract")
_PDFIUM_LOCK = threading.Lock()  # pdfium is not safe to enter from two threads at once
# The same lock under the name other modules take it by. Every use of pypdfium2
# anywhere in balm/ runs under it (tests/lanes/labs/test_labs_pdf_lock.py): two
# threads inside the library at once kill the server process.
PDFIUM_LOCK = _PDFIUM_LOCK
_TESS_LIMIT = threading.local()  # .seconds: the time one tesseract run may take in this thread, when tighter


def tesseract_path() -> str | None:
    found = shutil.which("tesseract")
    if found:
        return found
    for path in _TESS_PATHS:
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def _tsv_text(tsv: str) -> tuple[str, float]:
    """tesseract's TSV as text (lines and paragraphs kept) and the mean word
    confidence, weighted by word length."""
    lines: list[str] = []
    words: list[str] = []
    key = None
    weight = total = 0.0
    for row in tsv.split("\n")[1:]:
        cols = row.split("\t")
        if len(cols) < 12 or cols[0] != "5":
            continue
        word = cols[11].strip()
        if not word:
            continue
        here = (cols[2], cols[3], cols[4])
        if key is not None and here != key:
            lines.append(" ".join(words))
            if here[:2] != key[:2]:
                lines.append("")
            words = []
        key = here
        words.append(word)
        try:
            conf = float(cols[10])
        except ValueError:
            conf = 0.0
        if conf >= 0:
            weight += len(word)
            total += conf * len(word)
    if words:
        lines.append(" ".join(words))
    return "\n".join(lines).strip(), (total / weight if weight else 0.0)


def run_tesseract(png: bytes) -> tuple[str, float]:
    """(text, mean confidence 0..100) of one picture; ("", 0) when tesseract is
    not installed, fails or runs out of time. Fixed arguments, no shell, the
    picture on standard input."""
    timeout = min(TESSERACT_TIMEOUT_S, float(getattr(_TESS_LIMIT, "seconds", None) or TESSERACT_TIMEOUT_S))
    exe = tesseract_path()
    if not exe:
        return "", 0.0
    env = {"PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin", "OMP_THREAD_LIMIT": "2", "LC_ALL": "C"}
    if os.environ.get("TESSDATA_PREFIX"):
        env["TESSDATA_PREFIX"] = os.environ["TESSDATA_PREFIX"]
    try:
        proc = subprocess.run([exe, "stdin", "stdout", "--psm", "3", "-l", "eng", "tsv"], input=png,
                              capture_output=True, timeout=timeout, env=env, check=False)
    except (OSError, subprocess.SubprocessError):
        return "", 0.0
    if proc.returncode != 0:
        return "", 0.0
    return _tsv_text(proc.stdout.decode("utf-8", "replace"))


def _alnum(text: str) -> int:
    return sum(1 for ch in text if ch.isalnum())


def _png(img) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _fit(img, long_side: int, *, grow: bool = False):
    """The picture as RGB or greyscale on white, no larger than long_side."""
    from PIL import Image

    if img.mode in ("RGBA", "LA", "P", "PA"):
        rgba = img.convert("RGBA")
        base = Image.new("RGB", rgba.size, (255, 255, 255))
        base.paste(rgba, mask=rgba.split()[-1])
        img = base
    elif img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    big = max(img.size)
    if big > long_side:
        scale = long_side / big
        img = img.resize((max(1, round(img.width * scale)), max(1, round(img.height * scale))), Image.Resampling.LANCZOS)
    elif grow and 0 < big < 1000:
        img = img.resize((img.width * 2, img.height * 2), Image.Resampling.LANCZOS)
    return img


# ERRATA E41: what a vision model says ABOUT a picture is not the words in it.
# A short reply that only says the picture holds no text, or that the model
# cannot or will not read it, counts as no text (the model is asked to answer
# NO TEXT for a picture without any; replies like these were kept as words).
_PIC = r"(?:image|picture|page|photo|photograph|scan|document)"
_WRITING = r"(?:(?:any|visible|readable|legible|discernible) )*(?:text|words|writing)"
_NO_TEXT_REPLY = re.compile(
    rf"(?:no {_WRITING}(?: (?:is )?(?:found|detected|visible|present|shown))?(?: (?:in|on) (?:this|the) {_PIC})?"
    rf"|(?:there is|there's|there are|i see|i can see|i found|i could find) no {_WRITING}"
    rf"(?: (?:in|on) (?:this|the) {_PIC})?(?: to (?:read|transcribe|copy))?"
    rf"|(?:the|this) {_PIC} (?:is (?:blank|empty)|(?:contains|has|shows) no {_WRITING}"
    rf"|does(?: not|n't) (?:contain|have|show) {_WRITING})(?: at all)?"
    rf"|\[?(?:blank|empty)(?: {_PIC})?\]?)")
# A refusal is matched as the whole reply, never as its opening: a real short
# page can open the same way ("I cannot read without glasses. Vision R 6/12 L
# 6/9."). After "I can't <read>" only the picture, its text or the request may
# be named, and then the reply ends.
_REFUSED_THING = (
    rf"(?:this|that|(?:(?:this|the|that|your|an?|any) )?(?:{_PIC}|file)s?"
    r"|(?:(?:the|any|this|that) )?(?:text|words|writing|handwriting|contents?)"
    rf"(?: (?:in|on|from|of) (?:(?:this|the|that|your|an?|any) )?(?:{_PIC}|file)s?)?)")
_REFUSAL_REPLY = re.compile(
    r"(?:(?:(?:i'm |i am )?(?:so |very )?sorry|unfortunately|i apologi[sz]e|my apologies)[,.!]? ?(?:but )?)?"
    r"(?:as an ai(?: [a-z-]+){0,3},? )?"
    r"(?:i (?:can't|cannot|can not|won't|will not|am unable to|am not able to)|i'm (?:unable|not able) to)"
    r" (?:help|assist|read|transcribe|process|extract|view|access|comply|identify|analy[sz]e)"
    r"(?: (?:you )?(?:with )?(?:(?:this|that|the|your) (?:request|task)"
    r"|(?:(?:reading|transcribing|extracting|processing|viewing|accessing|identifying|analy[sz]ing) )?"
    rf"{_REFUSED_THING}))?")


def _reply_said(seen: str) -> str:
    return " ".join(seen.replace("\u2019", "'").casefold().split()).strip(" .!")


def _refuses(seen: str) -> bool:
    """The whole reply says the model cannot or will not read the picture."""
    said = _reply_said(seen)
    return len(said) <= 240 and bool(_REFUSAL_REPLY.fullmatch(said))


def _says_no_text(seen: str) -> bool:
    """The reply is a comment on the picture, not its words: it only says the
    picture holds no text, or it is a refusal (_refuses)."""
    said = _reply_said(seen)
    return (len(said) <= 240 and bool(_NO_TEXT_REPLY.fullmatch(said))) or _refuses(seen)


def _read_picture(img, budget: _Budget) -> tuple[str, str]:
    """(text, method) of one page that is a picture. tesseract first when it is
    there; the vision model when the caller supplied one and tesseract is
    absent or not confident (OCR_SURE). If the model then fails, the tesseract
    reading is kept."""
    if not budget.can_read():
        budget.miss()
        return "", "none"
    recall_only = not budget.can_tesseract() and not budget.can_vision()
    png = _png(_fit(img, OCR_LONG_SIDE, grow=True))
    text, conf = "", 0.0
    digest = hashlib.sha256(png).hexdigest()
    # ERRATA E41: without tesseract a kept reading is looked up too, as the
    # fallback for a picture the model does not read (see _Budget.can_recall).
    before = (budget.ocr.known or {}).get(digest)
    kept = False
    if isinstance(before, (list, tuple)) and len(before) == 2:
        text, conf = str(before[0] or ""), float(before[1] or 0.0)  # read before: not recognised again
        budget.done[digest] = [text, conf]
        if budget.has_tesseract() and _alnum(text) >= 16 and conf >= (OCR_SURE if budget.can_vision() else OCR_USABLE):
            return text, "ocr"
        kept = not budget.has_tesseract()
    elif recall_only:
        budget.recalled += 1  # only a look-up that finds nothing uses up the allowance
        budget.miss()  # no kept reading, and nothing left to read it
        return "", "none"
    elif budget.can_tesseract():
        budget.ocr_used += 1
        left = budget.ocr.tesseract_timeout
        if budget.ocr.deadline is not None:
            left = max(1.0, min(left, budget.ocr.deadline - time.monotonic()))
        _TESS_LIMIT.seconds = left
        try:
            text, conf = run_tesseract(png)
        finally:
            _TESS_LIMIT.seconds = None
        text = clean_text(text)
        if text:  # a reading that failed or ran out of time is not remembered: it is tried again
            budget.done[digest] = [text, conf]
        # With a model on hand only a confident reading is taken as it stands.
        if _alnum(text) >= 16 and conf >= (OCR_SURE if budget.can_vision() else OCR_USABLE):
            return text, "ocr"
    failed = False
    if budget.can_vision():
        budget.vision_used += 1
        try:
            seen = clean_text(str(budget.ocr.vision(png) or ""))  # type: ignore[misc]
        except Exception:  # noqa: BLE001 — a model that fails leaves the OCR reading, if any
            seen, failed = "", True
        if _says_no_text(seen):
            # ERRATA E41: a comment on the picture, not its words. A refusal is
            # a page the model did not read (counted and said, the OCR reading
            # stands in), never a blank page read whole.
            failed = failed or _refuses(seen)
            seen = ""
        if _alnum(seen) >= 4:
            return seen, "vision"
    if _alnum(text) >= 4:
        if _alnum(text) < 16 or conf < OCR_USABLE:
            budget.poor += 1
        if kept:
            budget.kept += 1  # ERRATA E41: the earlier reading stands in for the model, and is said to
        return text, "ocr"
    if failed:
        budget.failed += 1  # ERRATA E41: not read, and said so (a call that failed is no blank page)
    return "", "none"


def _open_image(data: bytes, kind: str, budget: _Budget) -> Opened:
    from PIL import Image, ImageOps

    try:
        img = Image.open(io.BytesIO(data), formats=list(IMAGE_FORMATS))
        width, height = img.size
        frames = max(1, int(getattr(img, "n_frames", 1) or 1))
    except Image.DecompressionBombError:
        return _stored_only(kind, "image_huge")
    except Exception:  # noqa: BLE001 — pillow raises many types on a damaged picture
        return _stored_only(kind, "image_damaged")
    if width * height > MAX_IMAGE_PIXELS:
        return _stored_only(kind, "image_huge")
    out = Opened(kind=kind, readable=True, page_count=frames)
    texts: list[tuple[str, str]] = []
    for i in range(min(frames, MAX_IMAGE_FRAMES)):
        try:
            img.seek(i)
            if img.width * img.height > MAX_IMAGE_PIXELS:
                break
            frame = img.copy()
            frame.load()
            if i == 0:
                frame = ImageOps.exif_transpose(frame)
        except Exception:  # noqa: BLE001
            if i == 0:
                return _stored_only(kind, "image_damaged")
            break
        texts.append(_read_picture(frame, budget))
    if frames > MAX_IMAGE_FRAMES:
        out.notes.append(f"This file has {frames} pictures in it; BALM read the first {MAX_IMAGE_FRAMES}.")
    _assemble(out, texts)
    return out


def _assemble(out: Opened, texts: list[tuple[str, str]]) -> None:
    """Page texts into Opened.text with each page's offsets; text past the cap
    is dropped and said so."""
    parts: list[str] = []
    used = 0
    for n, (text, method) in enumerate(texts, 1):
        text = clean_text(text)
        if used + len(text) > MAX_TEXT_CHARS:
            text = text[:max(0, MAX_TEXT_CHARS - used)]
            out.truncated = True
        start = used + (2 if parts else 0)
        parts.append(text)
        out.pages.append(Page(n, method if text else "none", start, start + len(text)))
        used = start + len(text)
        if out.truncated:
            break
    out.text = "\n\n".join(parts)
    if out.truncated:
        out.notes.append("This document is very long; BALM kept the first "
                         f"{MAX_TEXT_CHARS:,} characters of its text.")


def _picture_notes(out: Opened, budget: _Budget) -> None:
    out.pictures_unread = budget.over + budget.skipped + budget.late + budget.failed
    if budget.kept:
        many = budget.kept != 1
        out.notes.append(f"BALM kept the text it had read before for {budget.kept} page{'s' if many else ''} "
                         f"that {'are pictures' if many else 'is a picture'}: "
                         f"{'they were' if many else 'it was'} not read again this time.")
    if budget.failed:
        many = budget.failed != 1
        out.notes.append(f"{budget.failed} page{'s' if many else ''} that {'are pictures were' if many else 'is a picture was'} "
                         "not read: the AI vision model did not answer.")
    if budget.late:
        many = budget.late != 1
        out.notes.append(f"{budget.late} page{'s' if many else ''} that {'are pictures were' if many else 'is a picture was'} "
                         "not read: reading this document was taking too long.")
    if budget.over:
        out.notes.append(f"{budget.over} page{'' if budget.over == 1 else 's'} that {'is a picture was' if budget.over == 1 else 'are pictures were'} "
                         "not read: BALM reads a limited number of picture pages per document.")
    if budget.skipped:
        many = budget.skipped != 1
        out.notes.append(f"{budget.skipped} page{'s' if many else ''} {'are pictures' if many else 'is a picture'} "
                         "and could not be read here: text recognition is not installed on this server, "
                         "and the AI vision model was not allowed to look.")
    if budget.poor:
        many = budget.poor != 1
        out.notes.append(f"The text of {budget.poor} page{'s' if many else ''} was hard to make out, so "
                         "it may hold mistakes. Check it against the original.")


# ------------------------------------------------------------------ PDF
def _pdf_page(pdf, index: int, image_filter, want_picture: Callable[[], bool]):
    """(text layer, the page drawn as a picture or None, missing). Called with
    the pdfium lock held; the picture is a copy that outlives the page."""
    try:
        page = pdf[index]
    except Exception:  # noqa: BLE001 — a page the file promises and does not hold
        return "", None, True
    text, picture = "", None
    try:
        try:
            tp = page.get_textpage()
            try:
                text = clean_text(tp.get_text_bounded() or "")
            finally:
                tp.close()
        except Exception:  # noqa: BLE001
            text = ""
        thin = _alnum(text) < 12
        if not thin and _alnum(text) < 200:
            try:
                thin = any(True for _ in page.get_objects(filter=[image_filter], max_depth=2))
            except Exception:  # noqa: BLE001
                thin = False
        if thin and want_picture():
            try:
                w, h = page.get_size()
                if w > 0 and h > 0:
                    bitmap = page.render(scale=min(OCR_LONG_SIDE / max(w, h), 4.0))
                    picture = bitmap.to_pil().copy()
            except Exception:  # noqa: BLE001 — a page that cannot be drawn keeps its text layer
                picture = None
        elif thin and _alnum(text) < 12:
            picture = False  # a picture page nobody can read: counted by the caller
    finally:
        try:
            page.close()
        except Exception:  # noqa: BLE001
            pass
    return text, picture, False


def _open_pdf(data: bytes, budget: _Budget) -> Opened:
    import pypdfium2 as pdfium
    import pypdfium2.raw as pdfium_c

    start = data.find(b"%PDF-")
    if start > 0:
        data = data[start:]
    with _PDFIUM_LOCK:
        try:
            pdf = pdfium.PdfDocument(data)
            total = len(pdf)
        except pdfium.PdfiumError as exc:
            return _stored_only("pdf", "pdf_locked" if "password" in str(exc).lower() else "pdf_damaged")
        except Exception:  # noqa: BLE001
            return _stored_only("pdf", "pdf_damaged")
    out = Opened(kind="pdf", readable=True, page_count=total)
    texts: list[tuple[str, str]] = []
    chars = absent = 0
    try:
        for i in range(min(total, MAX_PDF_PAGES, max(1, int(budget.ocr.max_pdf_pages)))):
            # The lock is held for one page at a time, and never while a page is
            # being recognised: OCR and the vision model can take minutes.
            with _PDFIUM_LOCK:
                text, picture, missing = _pdf_page(pdf, i, pdfium_c.FPDF_PAGEOBJ_IMAGE, budget.can_read)
            if missing:
                absent += 1
                if absent >= 20:
                    break  # a page count with nothing behind it
                texts.append(("", "none"))
                continue
            absent = 0
            method = "text" if text else "none"
            if picture is False:
                budget.miss()
            elif picture is not None:
                poor, kept = budget.poor, budget.kept
                seen, how = _read_picture(picture, budget)
                if _alnum(seen) >= max(4, 2 * _alnum(text)):
                    text, method = seen, how
                else:
                    # the text layer was kept: the recognised text is not shown
                    budget.poor, budget.kept = poor, kept
            texts.append((text, method))
            chars += len(text)
            if chars > min(MAX_TEXT_CHARS, budget.ocr.max_chars):
                break
    finally:
        with _PDFIUM_LOCK:
            try:
                pdf.close()
            except Exception:  # noqa: BLE001
                pass
    while texts and texts[-1] == ("", "none") and absent:
        texts.pop()  # the promised pages that were not there
        absent -= 1
    if total > len(texts):
        out.notes.append(f"This PDF says it has {total:,} pages; BALM read the first {len(texts):,}.")
    if not texts:
        return _stored_only("pdf", "pdf_damaged")
    _assemble(out, texts)
    _picture_notes(out, budget)
    return out


def render_preview(data: bytes, page: int = 1, long_side: int = PREVIEW_LONG_SIDE) -> bytes | None:
    """PNG of one page of a PDF or one frame of a picture, for showing the
    original beside its text. None when the file is neither, the page does not
    exist, or it cannot be drawn."""
    kind = sniff(data).kind
    index = max(0, int(page) - 1)
    try:
        if kind == "pdf":
            import pypdfium2 as pdfium

            start = data.find(b"%PDF-")
            with _PDFIUM_LOCK:
                pdf = pdfium.PdfDocument(data[start:] if start > 0 else data)
                try:
                    if index >= min(len(pdf), MAX_PDF_PAGES):
                        return None
                    pg = pdf[index]
                    try:
                        w, h = pg.get_size()
                        if w <= 0 or h <= 0:
                            return None
                        return _png(_fit(pg.render(scale=min(long_side / max(w, h), 4.0)).to_pil(), long_side))
                    finally:
                        pg.close()
                finally:
                    pdf.close()
        if KINDS[kind][0] == "image":
            from PIL import Image, ImageOps

            img = Image.open(io.BytesIO(data), formats=list(IMAGE_FORMATS))
            if img.width * img.height > MAX_IMAGE_PIXELS:
                return None
            if index >= min(int(getattr(img, "n_frames", 1) or 1), MAX_IMAGE_FRAMES):
                return None
            img.seek(index)
            if img.width * img.height > MAX_IMAGE_PIXELS:
                return None  # ERRATA E41: every frame is held to the cap, not only the first
            frame = ImageOps.exif_transpose(img.copy()) if index == 0 else img.copy()
            return _png(_fit(frame, long_side))
    except Exception:  # noqa: BLE001 — no preview is not an error
        return None
    return None


# ------------------------------------------------------------------ tables as text
def _rows_text(rows: list[list[str]]) -> str:
    lines = []
    for row in rows:
        cells = [" ".join(str(c).split()) for c in row]
        while cells and not cells[-1]:
            cells.pop()
        if cells:
            lines.append("\t".join(cells))
    return "\n".join(lines)


def _cut_cells(row) -> bool:
    """True when cells with words in them lie past MAX_COLS (ERRATA E41)."""
    return len(row) > MAX_COLS and any(str(c).strip() for c in row[MAX_COLS:])


def _wide_note(out: Opened) -> None:
    """ERRATA E41: a table cut at MAX_COLS is said to be, and the reading is in part."""
    note = f"A table here has more than {MAX_COLS} columns; BALM read the first {MAX_COLS}."
    if note not in out.notes:
        out.notes.append(note)
    out.truncated = True


def _open_delimited(text: str, kind: str) -> Opened:
    sample = [ln for ln in text[:65536].split("\n") if ln.strip()][:30]
    delim = "\t" if kind == "tsv" else ","
    if kind == "csv":
        best = 0
        for cand in (",", ";", "|"):
            try:
                widths = [len(r) for r in csv.reader(sample, delimiter=cand) if r]
            except csv.Error:
                continue
            score = max(set(widths), key=widths.count) if widths else 0
            if score > best:
                best, delim = score, cand
    out = Opened(kind=kind, readable=True)
    rows: list[list[str]] = []
    wide = False
    try:
        for row in csv.reader(io.StringIO(text, newline=""), delimiter=delim):
            if len(rows) >= MAX_ROWS:
                out.notes.append(f"This table has more than {MAX_ROWS:,} rows; BALM read the first {MAX_ROWS:,}.")
                out.truncated = True
                break
            wide = wide or _cut_cells(row)
            rows.append([c.strip() for c in row[:MAX_COLS]])
    except csv.Error:
        cells = [ln.split(delim) for ln in text.split("\n")[:MAX_ROWS]]
        wide = any(_cut_cells(row) for row in cells)
        rows = [[c.strip() for c in row[:MAX_COLS]] for row in cells]
    if wide:
        _wide_note(out)
    out.tables = [rows]
    _assemble(out, [(_rows_text(rows), "text")])
    return out


# ------------------------------------------------------------------ RTF
_RTF_TOKEN = re.compile(r"\\([a-zA-Z]{1,32})(-?\d{1,10})?[ ]?|\\'([0-9a-fA-F]{2})|\\([^a-zA-Z])|([{}])|[\r\n]+|(.)",
                        re.S)
_RTF_SKIP = frozenset((
    "fonttbl", "colortbl", "stylesheet", "info", "pict", "object", "themedata", "colorschememapping",
    "latentstyles", "datastore", "generator", "header", "footer", "headerl", "headerr", "headerf", "footerl",
    "footerr", "footerf", "footnote", "ftnsep", "ftnsepc", "ftncn", "aftnsep", "aftnsepc", "aftncn", "listtable",
    "listoverridetable", "rsidtbl", "xmlnstbl", "mmathPr", "pgdsctbl", "filetbl", "revtbl", "fldinst", "bkmkstart",
    "bkmkend", "xe", "tc", "private", "nonshppict", "shppict", "comment", "annotation", "atnid", "atnauthor",
    "atntime", "atnref", "password", "passwordhash", "panose", "falt", "blipuid", "datafield", "template",
    "operator", "author", "title", "subject", "keywords", "doccomm", "company", "creatim", "revtim", "printim",
    "buptim", "userprops", "wgrffmtfilter", "pnseclvl", "listname", "liststylename", "levelnumbers", "leveltext",
))
_RTF_WORDS = {"par": "\n", "sect": "\n\n", "page": "\n\n", "line": "\n", "tab": "\t", "cell": "\t", "nestcell": "\t",
              "row": "\n", "nestrow": "\n", "emdash": "\u2014", "endash": "\u2013", "emspace": " ", "enspace": " ",
              "qmspace": " ", "bullet": "\u2022", "lquote": "\u2018", "rquote": "\u2019", "ldblquote": "\u201c",
              "rdblquote": "\u201d"}


_RTF_PAIR = re.compile("[\ud800-\udbff][\udc00-\udfff]")
_RTF_LONE_HALF = re.compile("[\ud800-\udfff]")


def rtf_to_text(rtf: str) -> str:
    """The words of an RTF document. Destinations that are not body text (font
    and colour tables, pictures, headers, embedded objects) are skipped; \\'hh
    and \\uN characters are decoded."""
    out: list[str] = []
    stack: list[tuple[int, bool]] = []
    codec = "cp1252"
    m = re.search(r"\\ansicpg(\d{3,5})", rtf[:4096])
    if m:
        try:
            "".encode("cp" + m.group(1))
            codec = "cp" + m.group(1)
        except LookupError:
            pass
    ucskip, ignorable, skip = 1, False, 0
    pending = bytearray()

    def flush():
        if pending:
            out.append(pending.decode(codec, "replace"))
            pending.clear()

    pos, size = 0, len(rtf)
    while pos < size:
        m = _RTF_TOKEN.match(rtf, pos)
        if m is None:
            break
        pos = m.end()
        word, arg, hexv, sym, brace, ch = m.groups()
        if brace:
            flush()
            skip = 0
            if brace == "{":
                if len(stack) > 2000:
                    raise Hostile("rtf nested too deep")
                stack.append((ucskip, ignorable))
            elif stack:
                ucskip, ignorable = stack.pop()
        elif sym:
            flush()
            skip = 0
            if sym == "*":
                ignorable = True
            elif not ignorable:
                if sym == "~":
                    out.append(" ")
                elif sym in "{}\\":
                    out.append(sym)
                elif sym == "_":
                    out.append("-")
                elif sym in "\r\n":
                    out.append("\n")
        elif word:
            flush()
            skip = 0
            if word in _RTF_SKIP:
                ignorable = True
            elif word == "bin" and arg:
                pos += max(0, int(arg))  # raw bytes follow; they are not text
            elif ignorable:
                pass
            elif word in _RTF_WORDS:
                out.append(_RTF_WORDS[word])
            elif word == "uc" and arg:
                ucskip = max(0, min(int(arg), 8))
            elif word == "u" and arg:
                code = int(arg)
                if code < 0:
                    code += 0x10000
                try:
                    out.append(chr(code))
                except (ValueError, OverflowError):
                    pass
                skip = ucskip
        elif hexv:
            if skip > 0:
                skip -= 1
            elif not ignorable:
                pending.append(int(hexv, 16))
        elif ch:
            if skip > 0:
                skip -= 1
            elif not ignorable:
                flush()
                out.append(ch)
    flush()
    # ERRATA E41: a character past U+FFFF (an emoji) is written as two \uN, a
    # UTF-16 surrogate pair: the pair is one character, and a half on its own
    # is dropped (text holding one cannot be stored).
    return _RTF_LONE_HALF.sub("", _RTF_PAIR.sub(
        lambda m: chr(0x10000 + ((ord(m.group()[0]) - 0xD800) << 10) + (ord(m.group()[1]) - 0xDC00)),
        "".join(out)))


# ------------------------------------------------------------------ HTML
_HTML_DROP = frozenset(("script", "style", "noscript", "template", "svg", "math", "iframe", "object", "embed",
                        "applet", "canvas", "audio", "video", "select", "textarea"))
_HTML_BLOCK = frozenset(("p", "div", "section", "article", "header", "footer", "main", "aside", "nav", "h1", "h2",
                         "h3", "h4", "h5", "h6", "ul", "ol", "dl", "dt", "dd", "pre", "blockquote", "table",
                         "thead", "tbody", "tfoot", "tr", "form", "fieldset", "figure", "figcaption", "address",
                         "hr", "caption", "details", "summary", "center"))
_HTML_VOID = frozenset(("br", "hr", "img", "input", "meta", "link", "area", "base", "col", "source", "track",
                        "wbr", "param"))


class _HtmlText(HTMLParser):
    """HTML as plain text. Scripts, styles and embedded objects are dropped; no
    address in the page (pictures, links, frames) is ever followed."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.drop: list[str] = []
        self.dropped = 0
        self.title = ""
        self._in_title = False
        self.rows: list[list[str]] = []
        self.tables: list[list[list[str]]] = []
        self._cell: list[str] | None = None
        self._row: list[str] | None = None
        self._table_depth = 0

    def handle_starttag(self, tag, attrs):
        if self.drop:
            if tag not in _HTML_VOID:
                self.drop.append(tag)
            return
        if tag == "title":
            self._in_title = True
            return
        if tag in _HTML_DROP:
            if tag in ("script", "iframe", "object", "embed", "applet"):
                self.dropped += 1
            if tag not in _HTML_VOID:
                self.drop.append(tag)
            return
        if tag == "br":
            self.parts.append("\n")
        elif tag == "li":
            self.parts.append("\n- ")
        elif tag in ("td", "th"):
            if self._row is not None:
                if self._row or self._cell is not None:
                    self.parts.append("\t")
                self._cell = []
        elif tag == "tr":
            self.parts.append("\n")
            self._row = []
        elif tag == "table":
            self._table_depth += 1
            if self._table_depth == 1:
                self.rows = []
            self.parts.append("\n")
        elif tag in _HTML_BLOCK:
            self.parts.append("\n")

    def handle_startendtag(self, tag, attrs):
        if not self.drop and tag == "br":
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if self.drop:
            if tag in self.drop:
                while self.drop and self.drop.pop() != tag:
                    pass
            return
        if tag == "title":
            self._in_title = False
        elif tag in ("td", "th"):
            if self._row is not None and self._cell is not None:
                self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "tr":
            if self._row is not None and self._table_depth == 1 and any(self._row):
                self.rows.append(self._row[:MAX_COLS])
            self._row = None
            self.parts.append("\n")
        elif tag == "table":
            if self._table_depth == 1 and self.rows and len(self.tables) < 50:
                self.tables.append(self.rows[:MAX_ROWS])
            self._table_depth = max(0, self._table_depth - 1)
            self.parts.append("\n")
        elif tag in _HTML_BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self.drop:
            return
        if self._in_title:
            self.title += data
            return
        if self._cell is not None:
            self._cell.append(data)
        self.parts.append(data)

    def text(self) -> str:
        lines = []
        for line in "".join(self.parts).split("\n"):
            cells = [" ".join(c.split()) for c in line.split("\t")]
            joined = "\t".join(cells).strip()
            lines.append(joined)
        text = "\n".join(lines)
        text = re.sub(r"\n{3,}", "\n\n", text).strip()
        title = " ".join(self.title.split())
        if title and title.lower() not in text[:400].lower():
            text = title + "\n\n" + text
        return text


def html_to_text(markup: str) -> tuple[str, list[list[list[str]]], int]:
    """(text, tables, how many scripts or embedded objects were dropped)."""
    parser = _HtmlText()
    try:
        parser.feed(markup)
        parser.close()
    except Exception:  # noqa: BLE001 — what was read up to a broken tag is kept
        pass
    return parser.text(), parser.tables, parser.dropped


def _html_decode(data: bytes) -> str:
    m = re.search(rb"<meta[^>]+charset=[\"']?\s*([A-Za-z0-9_-]{2,20})", data[:4096], re.I)
    if m and not data.startswith((b"\xef\xbb\xbf", b"\xff\xfe", b"\xfe\xff")):
        try:
            return data.decode(m.group(1).decode("ascii"), "replace")
        except LookupError:
            pass
    return decode_text(data) or data.decode("utf-8", "replace")


def _open_html(data: bytes) -> Opened:
    text, tables, dropped = html_to_text(_html_decode(data))
    out = Opened(kind="html", readable=True, tables=tables)
    if dropped:
        out.notes.append("This web page carried scripts or embedded objects. BALM ignored them; "
                         "nothing in the page was run or fetched.")
    _assemble(out, [(text, "text")])
    return out


# ------------------------------------------------------------------ office: Word, OpenDocument, slides
def _wordml_lines(xml: bytes, cut: list | None = None) -> tuple[list[str], list[list[list[str]]]]:
    """Paragraphs and tables of a WordprocessingML part (document, header) or
    a DrawingML slide, in document order. `cut` gets an entry for each table
    row whose cells with words went past MAX_COLS."""
    lines: list[str] = []
    tables: list[list[list[str]]] = []
    para: list[str] = []
    stack: list[list[list[list[str]]]] = []   # open tables: rows of cells of paragraphs
    in_text = in_run = 0
    # ERRATA E41: a text box's paragraphs sit inside the paragraph the box is
    # anchored in; they join it (depth_p) instead of discarding the words it
    # had. Word writes the box twice (mc:Choice and mc:Fallback): the
    # fallback copy is skipped.
    depth_p = fallback = 0
    for kind, name, value in xml_events(xml):
        if fallback:
            if name == "Fallback":
                fallback += 1 if kind == "start" else -1 if kind == "end" else 0
            continue
        if kind == "start":
            if name == "Fallback":
                fallback = 1
            elif name == "p":
                if depth_p == 0:
                    para = []
                else:
                    para.append("\n")
                depth_p += 1
            elif name == "r":
                in_run += 1
            elif name == "t":
                in_text += 1
            elif name == "tab" and in_run:
                para.append("\t")
            elif name in ("br", "cr") and in_run:
                para.append("\n")
            elif name == "noBreakHyphen" and in_run:
                para.append("-")
            elif name == "tbl":
                stack.append([])
            elif name == "tr" and stack:
                stack[-1].append([])
            elif name == "tc" and stack and stack[-1]:
                stack[-1][-1].append([])
        elif kind == "text":
            if in_text:
                para.append(value)  # type: ignore[arg-type]
        else:
            if name == "t":
                in_text = max(0, in_text - 1)
            elif name == "r":
                in_run = max(0, in_run - 1)
            elif name == "p" and depth_p > 1:
                depth_p -= 1
                para.append("\n")  # the end of a text box's paragraph: the outer one goes on
            elif name == "p":
                depth_p = 0
                text = "".join(para)
                para = []
                if stack and stack[-1] and stack[-1][-1]:
                    stack[-1][-1][-1].append(text)
                else:
                    lines.append(text)
            elif name == "tbl" and stack:
                rows = stack.pop()
                full = [[" ".join(" ".join(p.split()) for p in cell if p.strip()) for cell in row]
                        for row in rows[:MAX_ROWS]]
                if cut is not None:
                    cut.extend(1 for row in full if _cut_cells(row))
                grid = [row[:MAX_COLS] for row in full]
                if stack and stack[-1] and stack[-1][-1]:
                    stack[-1][-1][-1].append(" / ".join(" ".join(c for c in r if c) for r in grid))
                else:
                    lines.append(_rows_text(grid))
                    lines.append("")
                    if len(tables) < 50:
                        tables.append(grid)
    return lines, tables


def _open_docx(data: bytes) -> Opened:
    zf = _Zip(data)
    out = Opened(kind="docx", readable=True)
    parts: list[str] = []
    headers = sorted(n for n in zf.order if re.fullmatch(r"word/header\d*\.xml", n))[:3]
    seen: set[str] = set()
    for name in headers:
        lines, _t = _wordml_lines(zf.read(name, MAX_XML_BYTES))
        text = "\n".join(ln for ln in lines if ln.strip())
        if text and text not in seen:
            seen.add(text)
            parts.append(text)
    wide: list = []
    lines, tables = _wordml_lines(zf.read("word/document.xml", MAX_XML_BYTES), wide)
    body = "\n".join(lines)
    parts = [p for p in parts if p not in body[:2000]]  # a letterhead the body repeats is said once
    parts.append(body)
    for name in ("word/footnotes.xml", "word/endnotes.xml"):
        if zf.has(name):
            notes, _t = _wordml_lines(zf.read(name, MAX_XML_BYTES))
            text = "\n".join(ln for ln in notes if ln.strip())
            if text:
                parts.append(text)
    out.tables = tables
    if wide:
        _wide_note(out)
    _assemble(out, [("\n\n".join(p for p in parts if p.strip()), "text")])
    return out


def _open_pptx(data: bytes) -> Opened:
    zf = _Zip(data)
    slides = sorted((n for n in zf.order if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                    key=lambda n: int(re.search(r"(\d+)\.xml$", n).group(1)))  # type: ignore[union-attr]
    out = Opened(kind="pptx", readable=True, page_count=len(slides))
    texts = []
    for name in slides[:MAX_PDF_PAGES]:
        lines, _t = _wordml_lines(zf.read(name, MAX_XML_BYTES))
        texts.append(("\n".join(ln for ln in lines if ln.strip()), "text"))
    _assemble(out, texts or [("", "text")])
    return out


def _odf_rows(events, *, sheets: bool = False, cut: list | None = None) -> tuple[list[str], list[list[list[str]]]]:
    """Paragraphs and tables of an OpenDocument content.xml, in order. Used for
    text documents, slides and (through the table part) spreadsheets."""
    lines: list[str] = []
    tables: list[list[list[str]]] = []
    para: list[str] = []
    depth_p = 0
    skip = 0
    stack: list[dict] = []   # open tables
    rows_seen = 0
    for kind, name, value in events:
        if kind == "start":
            attrs: dict = value  # type: ignore[assignment]
            if skip or name in ("tracked-changes", "annotation", "forms", "settings", "styles", "automatic-styles"):
                skip += 1
                continue
            if name in ("p", "h"):
                if depth_p == 0:
                    para = []
                depth_p += 1
            elif name == "tab" and depth_p:
                para.append("\t")
            elif name == "line-break" and depth_p:
                para.append("\n")
            elif name == "s" and depth_p:
                try:
                    para.append(" " * max(1, min(int(attrs.get("c") or 1), 100)))
                except ValueError:
                    para.append(" ")
            elif name == "table":
                stack.append({"name": attrs.get("name") or "", "rows": [], "row": None, "cell": None,
                              "row_rep": 1, "cell_rep": 1})
            elif name == "table-row" and stack:
                t = stack[-1]
                t["row"] = []
                try:
                    t["row_rep"] = max(1, min(int(attrs.get("number-rows-repeated") or 1), MAX_REPEAT))
                except ValueError:
                    t["row_rep"] = 1
            elif name in ("table-cell", "covered-table-cell") and stack and stack[-1]["row"] is not None:
                t = stack[-1]
                t["cell"] = []
                try:
                    t["cell_rep"] = max(1, min(int(attrs.get("number-columns-repeated") or 1), MAX_REPEAT))
                except ValueError:
                    t["cell_rep"] = 1
        elif kind == "text":
            if depth_p and not skip:
                para.append(value)  # type: ignore[arg-type]
        else:
            if skip:
                skip -= 1
                continue
            if name in ("p", "h") and depth_p:
                depth_p -= 1
                if depth_p == 0:
                    text = "".join(para)
                    para = []
                    if stack and stack[-1]["cell"] is not None:
                        stack[-1]["cell"].append(text)
                    else:
                        lines.append(text)
            elif name in ("table-cell", "covered-table-cell") and stack and stack[-1]["cell"] is not None:
                t = stack[-1]
                text = " ".join(" ".join(p.split()) for p in t["cell"] if p.strip())
                if len(t["row"]) < MAX_COLS:
                    t["row"].extend([text] * (t["cell_rep"] if not text else min(t["cell_rep"], 8)))
                elif text and cut is not None:
                    cut.append(1)  # ERRATA E41: a cell with words past MAX_COLS
                t["cell"] = None
            elif name == "table-row" and stack and stack[-1]["row"] is not None:
                t = stack[-1]
                if cut is not None and _cut_cells(t["row"]):
                    cut.append(1)
                row = t["row"][:MAX_COLS]
                while row and not row[-1]:
                    row.pop()
                if row and rows_seen < MAX_ROWS:
                    for _ in range(min(t["row_rep"], 20)):
                        t["rows"].append(list(row))
                        rows_seen += 1
                t["row"] = None
            elif name == "table" and stack:
                t = stack.pop()
                if t["rows"]:
                    if sheets and t["name"] and not stack:
                        lines.append(f"Sheet: {t['name']}")
                    lines.append(_rows_text(t["rows"]))
                    lines.append("")
                    if len(tables) < 50:
                        tables.append(t["rows"])
    return lines, tables


def _open_odf(data: bytes, kind: str) -> Opened:
    zf = _Zip(data)
    if not zf.has("content.xml"):
        raise Malformed("no content.xml")
    wide: list = []
    lines, tables = _odf_rows(xml_events(zf.read("content.xml", MAX_XML_BYTES)), sheets=kind == "ods", cut=wide)
    out = Opened(kind=kind, readable=True, tables=tables)
    if wide:
        _wide_note(out)
    _assemble(out, [("\n".join(lines), "text")])
    return out


# ------------------------------------------------------------------ spreadsheets: xlsx
_XLSX_DATE_IDS = frozenset(list(range(14, 23)) + list(range(27, 37)) + list(range(45, 48)) + list(range(50, 59)))


def _is_date_format(code: str) -> bool:
    code = re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', "", code or "")
    return bool(re.search(r"[dmyDMY]", code)) and not re.search(r"[#0?]", code.replace("0.", ""))


def _excel_date(value: str, date1904: bool) -> str | None:
    try:
        number = float(value)
    except ValueError:
        return None
    if not (0 < number < 2958466):
        return None
    base = datetime(1904, 1, 1) if date1904 else datetime(1899, 12, 30)
    when = base + timedelta(days=number)
    if number < 1:
        return when.strftime("%H:%M")
    if abs(number - round(number)) < 1e-9:
        return when.strftime("%Y-%m-%d")
    return when.strftime("%Y-%m-%d %H:%M")


def _col_index(ref: str) -> int:
    n = 0
    for ch in ref:
        if "A" <= ch <= "Z":
            n = n * 26 + (ord(ch) - 64)
        elif "a" <= ch <= "z":
            n = n * 26 + (ord(ch) - 96)
        else:
            break
    return n - 1


def _open_xlsx(data: bytes) -> Opened:
    zf = _Zip(data)
    out = Opened(kind="xlsx", readable=True)
    shared: list[str] = []
    if zf.has("xl/sharedStrings.xml"):
        cur: list[str] | None = None
        in_t = phon = 0
        for kind, name, value in xml_events(zf.read("xl/sharedStrings.xml", MAX_XML_BYTES)):
            if kind == "start":
                if name == "si":
                    cur = []
                elif name == "rPh":
                    phon += 1
                elif name == "t":
                    in_t += 1
            elif kind == "text":
                if in_t and not phon and cur is not None:
                    cur.append(value)  # type: ignore[arg-type]
            else:
                if name == "t":
                    in_t = max(0, in_t - 1)
                elif name == "rPh":
                    phon = max(0, phon - 1)
                elif name == "si" and cur is not None:
                    shared.append("".join(cur))
                    cur = None
    date_styles: set[int] = set()
    if zf.has("xl/styles.xml"):
        custom: dict[int, str] = {}
        in_xfs = False
        index = 0
        for kind, name, value in xml_events(zf.read("xl/styles.xml", MAX_XML_BYTES)):
            if kind == "start":
                attrs: dict = value  # type: ignore[assignment]
                if name == "numFmt":
                    try:
                        custom[int(attrs.get("numFmtId") or -1)] = attrs.get("formatCode") or ""
                    except ValueError:
                        pass
                elif name == "cellXfs":
                    in_xfs, index = True, 0
                elif name == "xf" and in_xfs:
                    try:
                        fmt = int(attrs.get("numFmtId") or 0)
                    except ValueError:
                        fmt = 0
                    if fmt in _XLSX_DATE_IDS or _is_date_format(custom.get(fmt, "")):
                        date_styles.add(index)
                    index += 1
            elif kind == "end" and name == "cellXfs":
                in_xfs = False
    sheets: list[tuple[str, str]] = []   # (name, relationship id)
    date1904 = False
    for kind, name, value in xml_events(zf.read("xl/workbook.xml", MAX_XML_BYTES)):
        if kind == "start":
            attrs = value  # type: ignore[assignment]
            if name == "sheet":
                sheets.append((attrs.get("name") or "", attrs.get("id") or ""))
            elif name == "workbookPr" and str(attrs.get("date1904") or "").lower() in ("1", "true"):
                date1904 = True
    targets: dict[str, str] = {}
    if zf.has("xl/_rels/workbook.xml.rels"):
        for kind, name, value in xml_events(zf.read("xl/_rels/workbook.xml.rels", MAX_XML_BYTES)):
            if kind == "start" and name == "Relationship":
                attrs = value  # type: ignore[assignment]
                target = str(attrs.get("Target") or "")
                targets[str(attrs.get("Id") or "")] = (target.lstrip("/") if target.startswith("/")
                                                       else "xl/" + target)
    parts: list[str] = []
    rows_seen = 0
    wide = False
    for n, (title, rid) in enumerate(sheets[:50], 1):
        path = targets.get(rid) or f"xl/worksheets/sheet{n}.xml"
        if not zf.has(path):
            continue
        rows: list[list[str]] = []
        row: list[str] | None = None
        cell: dict | None = None
        grab = 0
        for kind, name, value in xml_events(zf.read(path, MAX_XML_BYTES)):
            if kind == "start":
                attrs = value  # type: ignore[assignment]
                if name == "row":
                    row = []
                elif name == "c" and row is not None:
                    cell = {"r": attrs.get("r") or "", "t": attrs.get("t") or "", "s": attrs.get("s") or "",
                            "v": []}
                elif name in ("v", "t") and cell is not None:
                    grab += 1
            elif kind == "text":
                if grab and cell is not None:
                    cell["v"].append(value)
            else:
                if name in ("v", "t") and grab:
                    grab -= 1
                elif name == "c" and cell is not None and row is not None:
                    raw = "".join(cell["v"])
                    if cell["t"] == "s":
                        try:
                            raw = shared[int(raw)]
                        except (ValueError, IndexError):
                            raw = ""
                    elif cell["t"] == "b":
                        raw = "TRUE" if raw == "1" else "FALSE"
                    elif cell["t"] in ("", "n") and raw:
                        try:
                            if int(cell["s"] or -1) in date_styles:
                                raw = _excel_date(raw, date1904) or raw
                        except ValueError:
                            pass
                    col = _col_index(cell["r"]) if cell["r"] else len(row)
                    if 0 <= col < MAX_COLS:
                        while len(row) < col:
                            row.append("")
                        if len(row) == col:
                            row.append(raw)
                    elif col >= MAX_COLS and raw.strip():
                        wide = True  # ERRATA E41: said, not cut silently
                    cell = None
                elif name == "row" and row is not None:
                    if any(c.strip() for c in row):
                        if rows_seen >= MAX_ROWS:
                            out.truncated = True
                            break
                        rows.append(row)
                        rows_seen += 1
                    row = None
        if rows:
            parts.append(f"Sheet: {title or n}\n" + _rows_text(rows))
            if len(out.tables) < 50:
                out.tables.append(rows)
        if out.truncated:
            out.notes.append(f"This workbook has more than {MAX_ROWS:,} rows; BALM read the first {MAX_ROWS:,}.")
            break
    if len(sheets) > 50 and not out.truncated:  # (a workbook cut at MAX_ROWS has said so)
        out.notes.append(f"This workbook has {len(sheets)} sheets; BALM read the first 50.")
        out.truncated = True
    if wide:
        _wide_note(out)
    _assemble(out, [("\n\n".join(parts), "text")])
    return out


# ------------------------------------------------------------------ e-mail
def _open_eml(data: bytes, budget: _Budget, depth: int) -> Opened:
    from email import message_from_bytes, policy

    try:
        msg = message_from_bytes(data, policy=policy.default)
    except Exception as exc:  # noqa: BLE001
        raise Malformed("not a readable message") from exc
    out = Opened(kind="eml", readable=True)
    head = []
    for label in ("From", "To", "Cc", "Date", "Subject"):
        try:
            value = msg.get(label)
        except Exception:  # noqa: BLE001 — a header that cannot be parsed is left out
            value = None
        if value:
            head.append(f"{label}: {' '.join(str(value).split())[:500]}")
    body = ""
    try:
        part = msg.get_body(preferencelist=("plain", "html"))
        if part is not None:
            content = part.get_content()
            if isinstance(content, bytes):
                content = decode_text(content) or ""
            body = html_to_text(content)[0] if part.get_content_type() == "text/html" else str(content)
    except Exception:  # noqa: BLE001
        body = ""
    sections = ["\n".join(head), body]
    read = 0
    try:
        attachments = list(msg.iter_attachments())
    except Exception:  # noqa: BLE001
        attachments = []
    for att in attachments[:MAX_ATTACHMENTS]:
        try:
            name = _display_name(str(att.get_filename() or "attachment"))
            payload = att.get_payload(decode=True)
            if payload is None and att.get_content_type() == "message/rfc822":
                payload = att.get_payload(0).as_bytes()
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(payload, (bytes, bytearray)) or not payload or len(payload) > ZIP_MAX_MEMBER:
            continue
        inner = open_document(bytes(payload), ocr=budget.ocr, _budget=budget, _depth=depth + 1)
        if inner.readable and inner.text.strip():
            read += 1
            sections.append(f"Attachment: {name}\n{inner.text}")
            out.tables.extend(inner.tables[:10])
        else:
            sections.append(f"Attachment: {name} (not read: {inner.why_not or 'nothing to read in it'})")
    if len(attachments) > MAX_ATTACHMENTS:
        out.notes.append(f"This message has {len(attachments)} attachments; BALM read the first {MAX_ATTACHMENTS}.")
    if read:
        out.notes.append(f"{read} attachment{'' if read == 1 else 's'} inside this message "
                         f"{'was' if read == 1 else 'were'} read too.")
    _assemble(out, [("\n\n".join(s for s in sections if s.strip()), "text")])
    _picture_notes(out, budget)
    return out


# ------------------------------------------------------------------ health-record exchange files
def _narrative(node: Node) -> str:
    """A C-CDA section's narrative block as plain text: paragraphs and list
    items on their own lines, table rows tab-separated."""
    out: list[str] = []

    def walk(n: Node, depth: int = 0) -> None:
        if depth > 60:
            return
        for item in n.content:
            if isinstance(item, str):
                out.append(item)
                continue
            if item.tag == "br":
                out.append("\n")
            elif item.tag == "tr":
                cells = [c.text() for c in item.kids if c.tag in ("td", "th")]
                out.append("\n" + "\t".join(cells) + "\n")
            elif item.tag in ("paragraph", "item", "caption", "list", "table", "thead", "tbody", "tfoot"):
                out.append("\n")
                walk(item, depth + 1)
                out.append("\n")
            else:
                walk(item, depth + 1)

    walk(node)
    lines = []
    for line in "".join(out).split("\n"):
        joined = "\t".join(" ".join(c.split()) for c in line.split("\t")).strip()
        if joined:
            lines.append(joined)
    return "\n".join(lines)


def hl7_date(value) -> str:
    """"20260314103000-0500" -> "2026-03-14"; "" when it is not a date."""
    m = re.match(r"(\d{4})(\d{2})?(\d{2})?", str(value or ""))
    if not m:
        return ""
    year, month, day = m.group(1), m.group(2) or "", m.group(3) or ""
    try:
        datetime(int(year), int(month or 1), int(day or 1))
    except ValueError:
        return ""
    if not month:
        return ""
    return f"{year}-{month}-{day}" if day else ""


def _open_ccda(data: bytes) -> Opened:
    root = xml_tree(data)
    out = Opened(kind="ccda", readable=True, tree=root)
    lines: list[str] = []
    title = root.kid("title")
    lines.append(title.text() if title is not None and title.text() else "Health record summary")
    when = root.kid("effectiveTime")
    day = hl7_date(when.attrs.get("value")) if when is not None else ""
    if day:
        lines.append(f"Document date: {day}")
    for org in root.walk("representedCustodianOrganization"):
        name = org.kid("name")
        if name is not None and name.text():
            lines.append(f"From: {name.text()}")
        break
    for section in root.walk("section"):
        head = section.kid("title")
        body = section.kid("text")
        text = _narrative(body) if body is not None else ""
        if not text and head is None:
            continue
        lines.append("")
        lines.append((head.text() if head is not None and head.text() else "Section").strip())
        if text:
            lines.append(text)
    _assemble(out, [("\n".join(lines), "text")])
    return out


def fhir_name(res: dict) -> str:
    for key in ("code", "vaccineCode", "medicationCodeableConcept", "type", "class", "category", "name"):
        node = res.get(key)
        if isinstance(node, list) and node:
            node = node[0]
        if isinstance(node, dict):
            if isinstance(node.get("text"), str) and node["text"].strip():
                return node["text"].strip()
            codings = node.get("coding")
            if isinstance(codings, list):
                for c in codings:
                    if isinstance(c, dict) and isinstance(c.get("display"), str) and c["display"].strip():
                        return c["display"].strip()
            if isinstance(node.get("display"), str) and node["display"].strip():
                return node["display"].strip()
        elif isinstance(node, str) and node.strip() and key == "name":
            return node.strip()
    ref = res.get("medicationReference")
    if isinstance(ref, dict) and isinstance(ref.get("display"), str):
        return ref["display"].strip()
    return ""


def fhir_day(res: dict) -> str:
    for key in ("effectiveDateTime", "onsetDateTime", "occurrenceDateTime", "performedDateTime", "authoredOn",
                "recordedDate", "date", "issued"):
        value = res.get(key)
        if isinstance(value, str) and re.match(r"\d{4}-\d{2}-\d{2}", value):
            return value[:10]
    for key in ("period", "effectivePeriod", "performedPeriod"):
        node = res.get(key)
        if isinstance(node, dict) and isinstance(node.get("start"), str) and re.match(r"\d{4}-\d{2}-\d{2}",
                                                                                      node["start"]):
            return node["start"][:10]
    return ""


def fhir_resources(parsed) -> list[dict]:
    """The resources of a FHIR bundle (or the one resource of a single-resource
    file), bounded."""
    if not isinstance(parsed, dict):
        return []
    entries = parsed.get("entry")
    if not isinstance(entries, list):
        return [parsed] if isinstance(parsed.get("resourceType"), str) else []
    out = []
    for ent in entries[:5000]:
        res = ent.get("resource") if isinstance(ent, dict) else None
        if isinstance(res, dict) and isinstance(res.get("resourceType"), str):
            out.append(res)
    return out


def _open_fhir(text: str) -> Opened:
    try:
        parsed = json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise Malformed("not readable JSON") from exc
    out = Opened(kind="fhir", readable=True, data=parsed)
    lines = ["Health record file (FHIR)"]
    for res in fhir_resources(parsed):
        rtype = str(res.get("resourceType"))[:60]
        if rtype == "Patient":
            continue  # who the file is about is not record content
        name = fhir_name(res)
        if not name:
            continue
        bits = [f"{rtype}: {name[:300]}"]
        status = res.get("status")
        if isinstance(status, str) and status:
            bits.append(f"({status[:40]})")
        day = fhir_day(res)
        if day:
            bits.append(day)
        lines.append(" ".join(bits))
    _assemble(out, [("\n".join(lines), "text")])
    return out


def _open_xml(data: bytes) -> Opened:
    """Any other XML: the words between its tags, one element's text per line."""
    lines: list[str] = []
    cur: list[str] = []
    for kind, _name, value in xml_events(data):
        if kind == "text":
            cur.append(value)  # type: ignore[arg-type]
        else:
            text = " ".join("".join(cur).split())
            if text:
                lines.append(text)
            cur = []
    out = Opened(kind="xml", readable=True)
    _assemble(out, [("\n".join(lines), "text")])
    return out


def _open_zip(data: bytes, budget: _Budget, depth: int) -> Opened:
    members, notes = zip_members(data)
    out = Opened(kind="zip", readable=True, notes=notes, page_count=len(members))
    texts = []
    for name, blob in members:
        inner = open_document(blob, ocr=budget.ocr, _budget=budget, _depth=depth + 1)
        if inner.readable and inner.text.strip():
            texts.append((f"File: {name}\n{inner.text}", "text"))
            out.tables.extend(inner.tables[:10])
        else:
            texts.append((f"File: {name} (not read: {inner.why_not or 'nothing to read in it'})", "text"))
    _assemble(out, texts or [("", "text")])
    _picture_notes(out, budget)
    return out


# ------------------------------------------------------------------ the front door
def open_document(data: bytes, *, ocr: Ocr | None = None, _budget: _Budget | None = None,
                  _depth: int = 0) -> Opened:
    """Open a document of any kind and return its text.

    Never raises on the document: a file BALM cannot open comes back
    readable=False with `why_not` (a plain sentence) and `suggestion`."""
    budget = _budget or _Budget(ocr)
    out = _open_any(data, budget, _depth)
    if _budget is None:  # the outermost call: what tesseract read, for a later reading to reuse
        out.recognised = dict(budget.done)
        out.pictures_unread = budget.over + budget.skipped + budget.late + budget.failed
    return out


def _open_any(data: bytes, budget: _Budget, _depth: int) -> Opened:
    kind = sniff(data).kind
    family = KINDS[kind][0]
    if family == "file":
        return _stored_only(kind)
    if _depth > MAX_NEST or (kind == "zip" and _depth > 0):
        return _stored_only(kind, "nested")
    try:
        if kind == "pdf":
            return _open_pdf(data, budget)
        if family == "image":
            out = _open_image(data, kind, budget)
            if out.readable:
                _picture_notes(out, budget)
            return out
        if kind == "docx":
            return _open_docx(data)
        if kind in ("odt", "ods", "odp"):
            return _open_odf(data, kind)
        if kind == "xlsx":
            return _open_xlsx(data)
        if kind == "pptx":
            return _open_pptx(data)
        if kind == "zip":
            return _open_zip(data, budget, _depth)
        if kind == "eml":
            return _open_eml(data, budget, _depth)
        if kind == "html":
            return _open_html(data)
        if kind == "ccda":
            try:
                return _open_ccda(data)
            except Malformed:
                out = _open_html(data)
                out.kind = "ccda"
                return out
        if kind == "xml":
            try:
                return _open_xml(data)
            except Malformed:
                out = _open_html(data)
                out.kind = "xml"
                return out
        text = decode_text(data)
        if text is None:
            return _stored_only("unknown")
        if kind == "rtf":
            out = Opened(kind="rtf", readable=True)
            _assemble(out, [(rtf_to_text(text), "text")])
            return out
        if kind in ("csv", "tsv"):
            return _open_delimited(text, kind)
        if kind == "fhir":
            return _open_fhir(text)
        out = Opened(kind=kind, readable=True)  # text, markdown, json
        _assemble(out, [(text, "text")])
        return out
    except Hostile:
        return _stored_only(kind, "hostile")
    except TooBig:
        return _stored_only(kind, "too_big")
    except Locked:
        return _stored_only(kind, "locked")
    except (Malformed, RecursionError, MemoryError):
        return _stored_only(kind, "damaged")
    except Exception:  # noqa: BLE001 — a document never surfaces a raw error
        return _stored_only(kind, "damaged")
