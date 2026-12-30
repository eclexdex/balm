"""intake_gateway.py — R3 permanent spine capability: generalize the records
lane to ANY medical document via one endpoint, POST /intake.

Routing is by MAGIC BYTES, never by extension, never by the caller's
media_type hint (the hint is recorded and cross-checked, nothing more):

  PNG (89 50 4E 47 0D 0A 1A 0A)   -> vision extractor (gate vision model)
  JPEG (FF D8 FF)                 -> vision extractor
  PDF  (%PDF-) with text layer    -> text extractor (pdfminer, existing path)
  PDF  scanned (no text layer)    -> vision extractor (parse.py's no-text-layer
                                     branch rides the SAME registered backend)
  DICOM (128-byte preamble +DICM) -> Orthanc store 127.0.0.1:18899 — stub-
                                     tolerant: Orthanc dark -> park the bytes,
                                     status=staged, the case NEVER fails
  TSV / CSV table                 -> table parser -> pipe-row text
  VCF                             -> variant parser -> existing
                                     ingest_validator path semantics,
                                     INCLUDING the no_op_variant gate
  plain text                      -> text extractor (legacy behavior)

Every text-bearing class converges on the EXISTING fused-voter ->
Observation pipeline: extract.run_vote -> fuse.fuse -> fhirio writes.
Every Observation created through /intake carries a FHIR provenance
extension {doc_id, media_class, extractor, voter_agreement}.

subject_mode=real asserts LOCAL_ALLOWLIST for EVERY model call (GATE2
covenant pattern — see covenant_gate.py, vendored with TODO-converge)
BEFORE any socket opens. DICOM storage makes no model calls; its guard is
loopback-only Orthanc.
"""
from __future__ import annotations

import base64
import binascii
import csv as _csv
import io
import json
import os
import re
import struct
import time
import urllib.request
import uuid
import zlib

import chain as chainmod
import covenant_gate
import extract
import fhirio
import fuse
import net
import ocr_backend
import parse as parsemod

LANE = os.environ.get("RECORDS_LANE", os.path.dirname(os.path.abspath(__file__)))

VISION_MODEL = os.environ.get("INTAKE_VISION_MODEL", "a small local model")
VISION_PROMPT = (
    # B3: no SYNTHETIC hardcode — the covenant/subject_mode rails, not the
    # prompt text, are the synthetic-data boundary (ankle-OCR proved real
    # docs flow through this lane's transport).
    "You are an OCR engine for medical document images. Transcribe "
    "ALL text visible in the image, preserving the reading order of table "
    "rows. Render each table row on one line with cells separated by ' | ' "
    "(name | value | unit | reference range | flag). Copy numbers and units "
    "EXACTLY as printed — never compute, never guess, never normalize. "
    "Output ONLY the transcription, no commentary."
)

PROV_URL = "urn:balm:spine-records:provenance"

MEDIA_LOINC = {"png": "18748-4", "jpeg": "18748-4", "pdf-scan": "18748-4",
               "dicom": "18748-4", "pdf-text": "11502-2", "tsv": "11502-2",
               "csv": "11502-2", "text": "11502-2", "vcf": "11502-2"}


# --------------------------------------------------------------------------
# 1. Magic-byte sniffer
# --------------------------------------------------------------------------

def sniff(data: bytes) -> tuple[str, str]:
    """Return (media_class, signature-note). Class 'pdf' is refined to
    pdf-text / pdf-scan later by the text-layer check; text classes are
    sniffed by structure (VCF header / tab table / csv table)."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png", "PNG magic 89 50 4E 47"
    if data[:3] == b"\xff\xd8\xff":
        return "jpeg", "JPEG magic FF D8 FF"
    if len(data) > 132 and data[128:132] == b"DICM":
        return "dicom", "DICOM explicit preamble (DICM @128)"
    if data[:5] == b"%PDF-" or b"%PDF-" in data[:1024]:
        return "pdf", "PDF magic %PDF-"
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return "unknown", "no known signature, not utf-8 decodable"
    # decodable but mostly control bytes = binary garbage, not a document
    if text:
        printable = sum(1 for c in text if c.isprintable() or c in "\n\r\t")
        if printable / len(text) < 0.5:
            return "unknown", "no known signature; majority non-printable bytes"
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if lines and (lines[0].startswith("##fileformat=VCF")
                  or any(ln.startswith("#CHROM") for ln in lines[:50])):
        return "vcf", "VCF ##fileformat/#CHROM header"
    if len(lines) >= 2:
        first = lines[0]
        if "\t" in first and len(first.split("\t")) >= 2:
            return "tsv", "text: tab-table structure"
        comma_counts = {ln.count(",") for ln in lines[:5]}
        if len(comma_counts) == 1 and comma_counts.pop() >= 1 \
                and all(ln.count(",") >= 1 for ln in lines[:5]):
            return "csv", "text: consistent comma table"
    return "text", "text: no table/VCF structure"


# --------------------------------------------------------------------------
# 2. Vision extractor — the lane's wave-2 ocr_backend, riding the gate
# --------------------------------------------------------------------------

def _vision_base() -> str:
    return os.environ.get("INTAKE_VISION_BASE_URL",
                          os.environ.get("GATE_URL", "http://127.0.0.1:4000/v1"))


def rgb_to_png(width: int, height: int, rgb: bytes) -> bytes:
    """Pure-python RGB buffer -> PNG (no PIL on the the-runtime-host lane venv)."""

    def chunk(tag: bytes, payload: bytes) -> bytes:
        return (struct.pack(">I", len(payload)) + tag + payload
                + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF))

    raw = b"".join(b"\x00" + rgb[y * width * 3:(y + 1) * width * 3]
                   for y in range(height))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


_IMG_OBJ_RE = re.compile(
    rb"<<(/|\s)*Type\s*/XObject[^>]*?/Subtype\s*/Image[^>]*?>>", re.S)


def pdf_embedded_images(data: bytes) -> list[tuple[str, bytes]]:
    """Extract image XObjects from a PDF: FlateDecode DeviceRGB/8 -> PNG,
    DCTDecode -> JPEG passthrough. Documented limit (wave 2): other codecs
    raise. Good enough for scanned-image PDFs (JPEG scans + flate RGB)."""
    out: list[tuple[str, bytes]] = []
    for m in _IMG_OBJ_RE.finditer(data):
        d = m.group(0)
        stream_at = data.find(b"stream", m.end())
        if stream_at < 0:
            continue
        start = stream_at + len(b"stream")
        if data[start:start + 2] == b"\r\n":
            start += 2
        elif data[start:start + 1] in (b"\n", b"\r"):
            start += 1
        end = data.find(b"endstream", start)
        if end < 0:
            continue
        raw = data[start:end]

        def _int(key: bytes, default: int = 0) -> int:
            mm = re.search(key + rb"\s+(\d+)", d)
            return int(mm.group(1)) if mm else default

        w, h = _int(rb"/Width"), _int(rb"/Height")
        if b"/DCTDecode" in d:
            out.append(("image/jpeg", raw))
            continue
        if b"/FlateDecode" not in d or w <= 0 or h <= 0:
            continue
        if b"/DeviceRGB" in d and b"/BitsPerComponent 8" in d:
            try:
                rgb = zlib.decompress(raw)
            except zlib.error:
                continue
            if len(rgb) >= w * h * 3:
                out.append(("image/png", rgb_to_png(w, h, rgb[:w * h * 3])))
        elif b"/DeviceGray" in d and b"/BitsPerComponent 8" in d:
            try:
                g = zlib.decompress(raw)
            except zlib.error:
                continue
            if len(g) >= w * h:
                rgb = bytes(v for px in g[:w * h] for v in (px, px, px))
                out.append(("image/png", rgb_to_png(w, h, rgb)))
    return out


class GateVisionOcr(ocr_backend.OcrBackend):
    """Wave-2 OCR backend: images (and image-only PDFs) -> text via the
    fleet gate's vision model. Zero network beyond the gate; subject_mode
    covenant asserted by the gateway before any call lands here."""

    name = "gate-vision"
    available_flag = True

    def available(self) -> bool:
        return True

    def _to_image_payload(self, data: bytes) -> tuple[str, bytes] | None:
        cls, _ = sniff(data)
        if cls in ("png", "jpeg"):
            mime = "image/png" if cls == "png" else "image/jpeg"
            return mime, data
        if cls == "pdf":
            imgs = pdf_embedded_images(data)
            if imgs:
                return imgs[0]
        return None

    def extract(self, data: bytes) -> str:
        payload = self._to_image_payload(data)
        if payload is None:
            raise ValueError(
                "gate-vision: no decodable image (codec beyond wave-2 scope: "
                "flate RGB/gray + DCTDecode)")
        mime, img = payload
        data_uri = f"data:{mime};base64," + base64.b64encode(img).decode("ascii")
        body = {
            "model": VISION_MODEL,
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": VISION_PROMPT},
                {"type": "image_url", "image_url": {"url": data_uri}},
            ]}],
            "temperature": 0,
            "max_tokens": 2048,
        }
        status, resp = net.http_json(
            "POST", _vision_base() + "/chat/completions", body,
            headers={"Authorization": "Bearer " + os.environ.get("GATE_API_KEY", "")},
            timeout=300)
        if status != 200:
            raise RuntimeError(f"vision gate HTTP {status}: {str(resp)[:300]}")
        msg = resp["choices"][0]["message"]
        content = msg.get("content") or msg.get("reasoning_content") or ""
        # some thinking-capable vision routes wrap output; strip think blocks
        content = re.sub(r"<think>.*?</think>", "", content, flags=re.S).strip()
        return content


def register() -> None:
    """Activate the vision backend in the lane's ocr_backend slot. Call once
    at service start (app.main) — from then on parse_document's scanned-PDF
    branch AND /intake image routing share one backend."""
    ocr_backend.register_backend(GateVisionOcr())


# --------------------------------------------------------------------------
# 3. DICOM -> Orthanc (stub-tolerant; case never fails)
# --------------------------------------------------------------------------

ORTHCANC_URL = os.environ.get("INTAKE_ORTHCANC_URL", "http://127.0.0.1:18899")


def store_dicom(data: bytes, case_id: str, doc_id: str) -> dict:
    """POST /instances to Orthanc. Loopback guard is LOCAL to this function
    (net.py's frozen door stays byte-identical). Any failure -> park bytes +
    status staged; never raises."""
    from urllib.parse import urlparse
    u = urlparse(ORTHCANC_URL)
    if (u.hostname or "") not in ("127.0.0.1", "localhost"):
        return {"status": "staged", "reason": "orthanc url non-loopback; refused",
                "parked_path": _park(data, doc_id)}
    port = u.port or (443 if u.scheme == "https" else 80)
    net.log_connection(u.hostname, port)
    try:
        req = urllib.request.Request(
            ORTHCANC_URL + "/instances", data=data,
            headers={"Content-Type": "application/dicom"}, method="POST")
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = json.loads(resp.read() or b"{}")
            return {"status": "stored", "orthanc_id": body.get("ID"),
                    "orthanc_parent_patient": body.get("ParentPatient")}
    except Exception as e:  # dark/rejecting Orthanc -> stage, never fail
        return {"status": "staged", "reason": f"orthanc unreachable/rejected: {type(e).__name__}",
                "parked_path": _park(data, doc_id)}


def _park(data: bytes, doc_id: str) -> str:
    park = os.path.join(LANE, "state", "dicom-park")
    os.makedirs(park, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", doc_id)
    path = os.path.join(park, f"{safe}_{int(time.time())}.dcm")
    with open(path, "wb") as f:
        f.write(data)
    return path


# --------------------------------------------------------------------------
# 4. Table parser (TSV/CSV -> pipe rows, the parse.py row shape)
# --------------------------------------------------------------------------

def table_to_text(text: str, delim: str) -> str:
    rows = list(_csv.reader(io.StringIO(text), delimiter=delim))
    rows = [r for r in rows if any(c.strip() for c in r)]
    out = []
    for r in rows:
        out.append(" | ".join(c.strip() for c in r))
    return "\n".join(out) + "\n"


# --------------------------------------------------------------------------
# 5. VCF -> variant parser -> ingest_validator path (no_op_variant gate)
# --------------------------------------------------------------------------

def parse_vcf(text: str) -> dict:
    """Deterministic VCF parse + the ingest_validator no-op gate semantics.

    TODO-CONVERGE (validator): the canonical balm.ingest_validator lives in
    ~/BALM (out of bounds for this lane); until the runtime exposes it as a
    service or shared lib, this parser applies the SAME gate the core ships
    (spine-canary-fix, 2026-11-03: REF==ALT is decidable from the notation
    alone and REFUSES with reason 'no_op_variant: ...' BEFORE anything
    downstream) and emits verdicts in the core's IngestVerdict shape so the
    handoff is a drop-in when the canonical validator is reachable.
    ERRATA-1 §4 stands: validator-pass is NOT proof of change."""
    variants: list[dict] = []
    rejected: list[dict] = []
    for line in text.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        cols = line.split("\t")
        if len(cols) < 5:
            continue
        chrom, pos, _id, ref, alt = cols[0], cols[1], cols[2], cols[3].upper(), cols[4].upper()
        try:
            pos_i = int(pos)
        except ValueError:
            continue
        contig = chrom if chrom.startswith("chr") else f"chr{chrom}"
        vid = f"{contig}:g.{pos_i}{ref}>{alt}"
        verdict = {"ok": True, "kind": "g", "contig": contig, "position": pos_i,
                   "reason": "", "ref_check": "skipped", "expected_ref": None,
                   "found_ref": None, "fasta": None,
                   "source": "intake_gateway.vcf"}
        if ref == alt:
            verdict["ok"] = False
            verdict["reason"] = (
                f"no_op_variant: '{vid}' claims REF '{ref}' > ALT '{alt}' - "
                f"identical alleles describe no change")
            rejected.append({"variant": vid, "verdict": verdict})
        else:
            variants.append({"vid": vid, "contig": contig, "position": pos_i,
                             "ref": ref, "alt": alt, "id": _id or None,
                             "verdict": verdict})
    return {"variants": variants, "rejected": rejected}


# --------------------------------------------------------------------------
# 6. Provenance on Observations
# --------------------------------------------------------------------------

def provenance_extension(doc_id: str, media_class: str, extractor: str,
                         voter_agreement: str) -> dict:
    def ext(url: str, value: str) -> dict:
        return {"url": f"{PROV_URL}:{url}", "valueString": value}
    return {"url": PROV_URL, "extension": [
        ext("doc_id", doc_id), ext("media_class", media_class),
        ext("extractor", extractor), ext("voter_agreement", voter_agreement)]}


# --------------------------------------------------------------------------
# 7. The gateway pipeline
# --------------------------------------------------------------------------

def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def degraded_extraction(chain, review_dir: str, ingest_log: str, lock,
                        case_id: str, patient_ref: str, ingest_id: str,
                        doc_label: str, doc_text: str, err: Exception,
                        media_class: str, extractor: str, mode: str,
                        pages: int, doc_type_loinc: str, meta: dict,
                        filename: str = "") -> tuple[int, dict]:
    """VOTER-FAIL shared degraded path for /intake and /ingest.

    Both voters unreachable (dead gate, hub 503, 200-with-error-body) is a
    data-integrity state, not a case failure: the document is RETAINED
    (Binary + DocumentReference docStatus=preliminary — FHIR-native 'not
    final'), flagged voter_unreachable on the review surface (the lane's
    needs-human-attention bucket), logged vote_failed on the chain, and
    returned 201 + status=queued_for_reextraction — the lane's DICOM-staged
    degraded-accept precedent. Never a silent 201, never a dropped
    connection, never marked fully-extracted. Re-extraction affordance:
    re-ingest the document (no requeue worker exists in this lane)."""
    err_cls = type(err).__name__
    chain.log(case_id, "vote_failed", {
        "ingest_id": ingest_id, "doc_id": doc_label,
        "stage": "extract.run_vote", "error_class": err_cls,
        "detail": str(err)[:200], "status": "queued_for_reextraction"})
    effective = parsemod.detect_collected_datetime(doc_text)
    binary_id = fhirio.create_binary(doc_text.encode(),
                                     "text/plain; charset=utf-8")
    dr = fhirio.create_document_reference(
        case_id, patient_ref, filename or doc_label, binary_id,
        "text/plain; charset=utf-8", doc_type_loinc, ingest_id, effective,
        doc_status="preliminary")
    chain.log(case_id, "documentreference_created", {
        "ingest_id": ingest_id, "doc_ref": f"DocumentReference/{dr['id']}",
        "binary": f"Binary/{binary_id}", "mode": mode,
        "doc_status": "preliminary"})
    entry = {"name": doc_label,
             "reason": f"voter_unreachable: {err_cls}",
             "doc_id": doc_label, "stage": "extract.run_vote",
             "reextraction": "re-ingest this document to retry extraction"}
    os.makedirs(review_dir, exist_ok=True)
    with lock:
        with open(os.path.join(review_dir, f"{case_id}.jsonl"), "a",
                  encoding="utf-8") as f:
            f.write(json.dumps({
                "ingest_id": ingest_id, "case_id": case_id, "ts": _now(),
                **entry}, default=str) + "\n")
    chain.log(case_id, "review_flagged", {
        "ingest_id": ingest_id, "count": 1, "names": [doc_label],
        "reasons": ["voter_unreachable"],
        "status": "queued_for_reextraction"})
    _append_ingest_log(ingest_log, lock, ingest_id, case_id, 0, 1,
                       status="queued_for_reextraction")
    body = {
        **meta, "media_class": media_class, "extractor": extractor,
        "mode": mode, "pages": pages,
        "document_reference": f"DocumentReference/{dr['id']}",
        "observations": [], "confirmed_count": 0,
        "provisional_count": 0, "needs_review_count": 1,
        "items": [], "provisional": [], "review": [entry],
        "status": "queued_for_reextraction", "degraded": True,
        "degraded_reason": f"voter_unreachable: {err_cls}",
    }
    return 201, body


def process_intake(case_id: str, patient_ref: str, subject_mode: str,
                   doc_id: str, data: bytes, filename: str,
                   media_hint: str, chain, review_dir: str,
                   ingest_log: str, lock, doc_type: str = "") -> tuple[int, dict]:
    """Full /intake pipeline minus HTTP/auth. Returns (http_status, body).
    Callable in-process (tests/probe_intake.py) for socket-audit proofs."""
    ingest_id = "II-" + time.strftime("%Y%m%d") + "-" + uuid.uuid4().hex[:4]
    cls, sig = sniff(data)

    hint_mismatch = bool(media_hint and media_hint not in
                         ("", "application/octet-stream") and
                         not _hint_compatible(media_hint, cls))
    chain.log(case_id, "intake_received", {
        "ingest_id": ingest_id, "doc_id": doc_id, "filename": filename or "<body>",
        "bytes": len(data), "subject_mode": subject_mode,
        "media_sniff": cls, "media_signature": sig,
        "media_hint": media_hint or None, "hint_mismatch": hint_mismatch})

    # ---- covenant: real subjects assert LOCAL_ALLOWLIST before ANY model call
    endpoints = {"llm_gate": extract.GATE_URL, "vision": _vision_base()}
    report = covenant_gate.assert_model_endpoints(subject_mode, endpoints,
                                                  covenant_gate.load_allowlist(LANE))
    chain.log(case_id, "covenant_checked", {"ingest_id": ingest_id, **{
        k: v for k, v in report.items()}})
    if not report["ok"]:
        v = report["violation"]
        chain.log(case_id, "covenant_refused", {
            "ingest_id": ingest_id, "doc_id": doc_id, **v})
        return 403, {"error": "covenant_refused", "ingest_id": ingest_id,
                     "doc_id": doc_id, "detail": (
                         f"real-subject covenant: {v['endpoint']} endpoint {v['url']} "
                         f"resolves to {v['host']}, which is not in LOCAL_ALLOWLIST "
                         f"{v['allowlist']}; refusing before any connection is opened"),
                     "host": v["host"], "allowlist": v["allowlist"]}

    meta = {"ingest_id": ingest_id, "doc_id": doc_id, "case_id": case_id,
            "patient_ref": patient_ref, "subject_mode": subject_mode,
            "media_sniff": {"class": cls, "signature": sig,
                            "hint": media_hint or None,
                            "hint_mismatch": hint_mismatch}}

    # ---- DICOM: store to Orthanc, no observations, case never fails
    if cls == "dicom":
        stored = store_dicom(data, case_id, doc_id)
        ev = "dicom_stored" if stored["status"] == "stored" else "dicom_staged"
        chain.log(case_id, ev, {"ingest_id": ingest_id, "doc_id": doc_id,
                                **{k: v for k, v in stored.items() if k != "orthanc_parent_patient"}})
        return 201, {**meta, "media_class": "dicom",
                     "extractor": "orthanc-store", "status": stored["status"],
                     "orthanc": stored, "pages": 1,
                     "document_reference": None, "observations": [],
                     "confirmed_count": 0, "needs_review_count": 0,
                     "items": [], "review": []}

    # ---- VCF: deterministic validator path (no model call)
    if cls == "vcf":
        text = parsemod.normalize_text(data.decode("utf-8", "replace"))
        parsed_vcf = parse_vcf(text)
        observation_ids = []
        items = []
        binary_id = fhirio.create_binary(text.encode(), "text/plain; charset=utf-8")
        dr = fhirio.create_document_reference(
            case_id, patient_ref, doc_id, binary_id, "text/plain; charset=utf-8",
            MEDIA_LOINC["vcf"], ingest_id, None)
        chain.log(case_id, "documentreference_created", {
            "ingest_id": ingest_id, "doc_ref": f"DocumentReference/{dr['id']}",
            "binary": f"Binary/{binary_id}", "mode": "vcf"})
        for v in parsed_vcf["variants"]:
            item = {"type": "finding", "name": v["vid"],
                    "value": f"{v['ref']}>{v['alt']}", "unit": None,
                    "ref_range": None, "flag": None,
                    "provenance": {"doc_id": doc_id, "media_class": "vcf",
                                   "extractor": "ingest_validator-handoff",
                                   "voter_agreement": "deterministic:no_op_gate+validator_shape"}}
            obs = fhirio.observation_resource(case_id, patient_ref, item,
                                              dr["id"], ingest_id, None)
            obs["extension"] = [provenance_extension(
                doc_id, "vcf", "ingest_validator-handoff",
                "deterministic:no_op_gate+validator_shape")]
            created = fhirio.create_observation(obs)
            observation_ids.append(f"Observation/{created['id']}")
            items.append(item)
            chain.log(case_id, "variant_validated", {
                "ingest_id": ingest_id, "variant": v["vid"],
                "observation": f"Observation/{created['id']}",
                "verdict": v["verdict"],
                "errata1_note": "validator-pass is not proof of change"})
        for r in parsed_vcf["rejected"]:
            chain.log(case_id, "variant_refused", {
                "ingest_id": ingest_id, "doc_id": doc_id, **r})
        _append_ingest_log(ingest_log, lock, ingest_id, case_id,
                           len(items), 0)
        return 201, {**meta, "media_class": "vcf",
                     "extractor": "ingest_validator-handoff", "mode": "vcf",
                     "pages": 1, "document_reference": f"DocumentReference/{dr['id']}",
                     "observations": observation_ids, "confirmed_count": len(items),
                     "needs_review_count": 0, "items": items, "review": [],
                     "rejected": parsed_vcf["rejected"],
                     "errata1_note": "validator-pass is not proof of change (ERRATA-1 §4)"}

    if cls == "unknown":
        return 415, {**meta, "error": "unsupported_media",
                     "detail": f"no known signature: {sig}"}

    # ---- text-bearing classes: converge on the fused-voter pipeline
    if cls == "pdf":
        parsed = parsemod.parse_document(data, filename)  # scanned rides gate-vision
        if not parsed["text"]:
            return 422, {**meta, "error": "no text extractable",
                         "mode": parsed["mode"], "media_class": "pdf-scan",
                         "detail": "no text layer and vision backend could not extract"}
        media_class = "pdf-text" if parsed["has_text_layer"] else "pdf-scan"
        extractor = ("pdf-textlayer" if parsed["has_text_layer"]
                     else f"ocr:{'gate-vision'}")
        doc_text, pages, mode = parsed["text"], parsed["pages"], parsed["mode"]
    elif cls in ("png", "jpeg"):
        backend = ocr_backend.get_ocr_backend()
        if not backend.available():
            return 422, {**meta, "error": "no vision backend available"}
        try:
            doc_text = parsemod.normalize_text(backend.extract(data))
        except Exception as e:
            return 422, {**meta, "error": "vision extraction failed",
                         "detail": str(e)[:300]}
        media_class, extractor, pages, mode = cls, "vision:" + getattr(
            backend, "name", "ocr"), 1, "ocr:" + getattr(backend, "name", "ocr")
    elif cls in ("tsv", "csv"):
        doc_text = table_to_text(data.decode("utf-8", "replace"),
                                 "\t" if cls == "tsv" else ",")
        media_class, extractor, pages, mode = cls, f"table:{cls}", 1, f"table-{cls}"
    else:  # plain text
        doc_text = parsemod.normalize_text(data.decode("utf-8", "replace"))
        media_class, extractor, pages, mode = "text", "text", 1, "text"

    chain.log(case_id, "intake_routed", {
        "ingest_id": ingest_id, "doc_id": doc_id, "media_class": media_class,
        "extractor": extractor, "chars": len(doc_text)})

    # VOTER-FAIL: a voter outage (exception / hub 503 / 200 error-body)
    # degrades the intake — never a silent drop, never fully-extracted.
    try:
        votes = extract.run_vote(doc_text)
    except Exception as e:
        return degraded_extraction(
            chain, review_dir, ingest_log, lock, case_id, patient_ref,
            ingest_id, doc_id, doc_text, e, media_class, extractor, mode,
            pages, DOC_TYPE_LOINC_OVERRIDE.get(doc_type)
            or MEDIA_LOINC.get(media_class, "11502-2"), meta,
            filename=filename)
    chain.log(case_id, "vote_completed", {
        "ingest_id": ingest_id,
        "voters": [{"model": v["model"], "items": len(v["items"])} for v in votes]})
    conflicts = parsemod.detect_row_conflicts(doc_text)
    fused = fuse.fuse(votes, doc_text, forced_review_names=conflicts,
                      deterministic_items=parsemod.detect_radiology_axes(
                          doc_text))
    effective = parsemod.detect_collected_datetime(doc_text)
    agreement = f"{len(votes)}/{len(votes)} fused-vote confirmed"
    # NEGCTRL-FIX (F-T2): evidence-class gate. A vision-native raw image
    # (/intake png/jpeg) carries NO DICOM provenance and no report
    # context — at this lane boundary a printed figure/illustration is
    # indistinguishable from a real clinical still. Voter agreement over
    # OCR'd image text is agreement about what is PRINTED, not evidence
    # the source is a medical record. Observations extracted directly
    # from such sources are PRELIMINARY max, never CONFIRMED/final.
    # Scanned report PDFs (pdf-scan) keep finaling; a figure page inside
    # a PDF is covered by the fuse-level negative_control dissent block.
    nc_cap = media_class in ("png", "jpeg")
    if nc_cap:
        agreement += (" | evidence-class cap: vision-native image "
                      "(not DICOM-derived) = PRELIMINARY max")

    binary_id = fhirio.create_binary(doc_text.encode(), "text/plain; charset=utf-8")
    dr = fhirio.create_document_reference(
        case_id, patient_ref, doc_id, binary_id, "text/plain; charset=utf-8",
        DOC_TYPE_LOINC_OVERRIDE.get(doc_type) or MEDIA_LOINC.get(media_class, "11502-2"),
        ingest_id, effective)
    chain.log(case_id, "documentreference_created", {
        "ingest_id": ingest_id, "doc_ref": f"DocumentReference/{dr['id']}",
        "binary": f"Binary/{binary_id}", "mode": mode})

    observation_ids = []
    items = []
    for item in fused["confirmed"]:
        # NEGCTRL-FIX (F-T2): status explicit — nc_cap holds fused-vote
        # items from vision-native images at preliminary even at 2/2.
        obs = fhirio.observation_resource(
            case_id, patient_ref, item, dr["id"], ingest_id, effective,
            status="preliminary" if nc_cap else "final")
        obs["extension"] = [provenance_extension(doc_id, media_class,
                                                 extractor, agreement)]
        created = fhirio.create_observation(obs)
        observation_ids.append(f"Observation/{created['id']}")
        entry = {**item, "provenance": {
            "doc_id": doc_id, "media_class": media_class,
            "extractor": extractor, "voter_agreement": agreement}}
        if nc_cap:
            entry["status"] = "preliminary"
        items.append(entry)
        log_payload = {
            "ingest_id": ingest_id, "observation": f"Observation/{created['id']}",
            "name": item["name"], "value": item.get("value"), "unit": item.get("unit"),
            "provenance": {"doc_id": doc_id, "media_class": media_class,
                           "extractor": extractor, "voter_agreement": agreement}}
        if nc_cap:
            log_payload["status"] = "preliminary"
        chain.log(case_id, "observation_created", log_payload)

    # RECORDS-FIX B2/B3: single-attestation-by-design radiology-axis items
    # -> preliminary Observations with explicit attestation provenance
    # (flagged honest review bucket; never silently dropped)
    provisional_items = fused.get("provisional", [])
    for item in provisional_items:
        attestation = item.get(
            "_attestation",
            "1/2 single-attestation-by-design (qualitative axis)")
        obs = fhirio.observation_resource(case_id, patient_ref, item,
                                          dr["id"], ingest_id, effective,
                                          status="preliminary")
        obs["extension"] = [provenance_extension(doc_id, media_class,
                                                 extractor, attestation)]
        created = fhirio.create_observation(obs)
        observation_ids.append(f"Observation/{created['id']}")
        items.append({**item, "provenance": {
            "doc_id": doc_id, "media_class": media_class,
            "extractor": extractor, "voter_agreement": attestation,
            "status": "preliminary"}})
        chain.log(case_id, "observation_created", {
            "ingest_id": ingest_id, "observation": f"Observation/{created['id']}",
            "name": item["name"], "value": item.get("value"),
            "status": "preliminary",
            "provenance": {"doc_id": doc_id, "media_class": media_class,
                           "extractor": extractor, "voter_agreement": attestation}})

    review_items = fused["review"]
    if review_items:
        import os as _os
        _os.makedirs(review_dir, exist_ok=True)
        path = _os.path.join(review_dir, f"{case_id}.jsonl")
        with lock:
            with open(path, "a", encoding="utf-8") as f:
                for r in review_items:
                    f.write(json.dumps({
                        "ingest_id": ingest_id, "case_id": case_id, "ts": _now(),
                        **r}, default=str) + "\n")
        chain.log(case_id, "review_flagged", {
            "ingest_id": ingest_id, "count": len(review_items),
            "names": [r["name"] for r in review_items],
            "reasons": sorted({r["reason"].split(":")[0] for r in review_items})})

    # NEGCTRL-FIX (F-T2): counts report what was actually FINALed. Under
    # the evidence-class cap, fused-vote items exist but are preliminary —
    # they count as provisional, never as confirmed.
    final_count = 0 if nc_cap else len(fused["confirmed"])
    prelim_count = len(provisional_items) + (
        len(fused["confirmed"]) if nc_cap else 0)
    _append_ingest_log(ingest_log, lock, ingest_id, case_id,
                       final_count, len(review_items))
    body = {
        **meta, "media_class": media_class, "extractor": extractor,
        "mode": mode, "pages": pages,
        "document_reference": f"DocumentReference/{dr['id']}",
        "observations": observation_ids,
        "confirmed_count": final_count,
        "provisional_count": prelim_count,
        "needs_review_count": len(review_items),
        "items": items,
        "provisional": provisional_items,
        "review": review_items,
    }
    if nc_cap:
        body["evidence_class_cap"] = "vision_native_image_preliminary_max"
    return 201, body


DOC_TYPE_LOINC_OVERRIDE = {"lab": "11502-2", "pathology": "60591-5",
                           "imaging": "18748-4"}


def _append_ingest_log(ingest_log: str, lock, ingest_id: str, case_id: str,
                       confirmed: int, review: int,
                       status: str | None = None) -> None:
    # VOTER-FAIL: status key only on degraded rows — normal rows unchanged.
    row = {
        "ingest_id": ingest_id, "case_id": case_id, "confirmed": confirmed,
        "review": review, "ts": _now()}
    if status:
        row["status"] = status
    with lock:
        with open(ingest_log, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")


_HINT_MAP = {"image/png": "png", "image/jpeg": "jpeg", "image/jpg": "jpeg",
             "application/pdf": "pdf", "application/dicom": "dicom",
             "text/tab-separated-values": "tsv", "text/csv": "csv",
             "text/plain": "text", "text/vcard": "vcf", "text/vcf": "vcf",
             "application/vnd.github.vc+json": "vcf"}


def _hint_compatible(hint: str, cls: str) -> bool:
    h = hint.lower().split(";")[0].strip()
    return _HINT_MAP.get(h, h.rstrip("/").split("/")[-1] if "/" in h else h) == cls


# --------------------------------------------------------------------------
# 8. HTTP surface (called from app.py do_POST)
# --------------------------------------------------------------------------

def handle_intake(handler, qs, body, content_type, chain, review_dir,
                  ingest_log, lock):
    """POST /intake — bearer auth reuses the lane's authed(). Multipart
    (file + fields) or raw body + query params."""
    from app import authed, unauthorized  # lane-local, avoids a second copy
    if not authed(handler):
        return unauthorized(handler)

    case_id = qs.get("case_id", [""])[0]
    patient_ref = qs.get("patient_ref", [""])[0]
    subject_mode = qs.get("subject_mode", ["synthetic"])[0]
    doc_id = qs.get("doc_id", [""])[0]
    media_hint = qs.get("media_type", [""])[0]
    doc_type = qs.get("doc_type", [""])[0]
    filename = ""
    data = body

    if content_type.startswith("multipart/form-data"):
        from app import _multipart
        fields, fbytes, filename = _multipart(body, content_type)
        if fbytes is not None:
            data = fbytes
        case_id = fields.get("case_id", case_id)
        patient_ref = fields.get("patient_ref", patient_ref)
        subject_mode = fields.get("subject_mode", subject_mode or "synthetic")
        doc_id = fields.get("doc_id", doc_id)
        media_hint = fields.get("media_type", media_hint)
        doc_type = fields.get("doc_type", doc_type)
    elif content_type.startswith("application/json"):
        try:
            j = json.loads(body.decode("utf-8"))
            doc_text = j.pop("text", None)
            b64 = j.pop("data_base64", None)
            case_id = j.get("case_id", case_id)
            patient_ref = j.get("patient_ref", patient_ref)
            subject_mode = j.get("subject_mode", subject_mode)
            doc_id = j.get("doc_id", doc_id)
            media_hint = j.get("media_type", media_hint)
            doc_type = j.get("doc_type", doc_type)
            if b64:
                data = base64.b64decode(b64)
            elif doc_text is not None:
                data = doc_text.encode("utf-8")
        except (json.JSONDecodeError, binascii.Error, ValueError):
            pass

    import re as _re
    if not case_id or not patient_ref or not doc_id:
        _respond(handler, 400, {"error": "case_id, patient_ref and doc_id required"})
        return
    if not _re.fullmatch(r"Patient/[A-Za-z0-9\-]{1,64}", patient_ref):
        _respond(handler, 400, {"error": "patient_ref must be Patient/<id>"})
        return
    if subject_mode not in ("synthetic", "real"):
        _respond(handler, 400, {"error": "subject_mode must be synthetic|real"})
        return

    status, result = process_intake(
        case_id, patient_ref, subject_mode, doc_id, data, filename,
        media_hint, chain, review_dir, ingest_log, lock, doc_type)
    _respond(handler, status, result)


def _respond(handler, code: int, obj: dict) -> None:
    body = json.dumps(obj, default=str).encode()
    handler.send_response(code)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)
