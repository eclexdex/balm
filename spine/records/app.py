"""app.py — LEAD-RECORDS records ingest bridge, 127.0.0.1:18915 (frozen).

POST /ingest   multipart/form-data (file + case_id + patient_ref [+ doc_type])
               or text/plain body with ?case_id=&patient_ref= query params
               -> parse -> fused gate vote -> FHIR writes + EzraChain append
GET  /review?case_id=...   flagged (needs_review) items with source spans
GET  /healthz              liveness + chain head
GET  /chain/verify         verify lane chain
Auth: Authorization: Bearer $RECORDS_TOKEN (all non-healthz routes).
"""
from __future__ import annotations

import json
import os
import re
import secrets
import sys
import threading
import time
import uuid
from email.parser import BytesParser
from email.policy import default as email_default
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

import chain as chainmod
import extract
import fhirio
import fuse
import intake_gateway
import parse as parsemod

PORT = int(os.environ.get("RECORDS_PORT", "18915"))
LANE = os.environ.get("RECORDS_LANE", os.path.dirname(os.path.abspath(__file__)))
STATE = os.path.join(LANE, "state")
CHAIN_FILE = os.path.join(LANE, "chain", "chain.jsonl")
REVIEW_DIR = os.path.join(STATE, "review")
INGEST_LOG = os.path.join(STATE, "ingests.jsonl")

os.makedirs(REVIEW_DIR, exist_ok=True)
os.makedirs(os.path.join(LANE, "chain"), exist_ok=True)
CHAIN = chainmod.LaneChain(CHAIN_FILE)
_WRITE_LOCK = threading.Lock()

DOC_TYPE_LOINC = {"lab": "11502-2", "pathology": "60591-5", "imaging": "18748-4"}


def authed(handler) -> bool:
    token = os.environ.get("RECORDS_TOKEN", "")
    hdr = handler.headers.get("Authorization", "")
    if not token or hdr != f"Bearer {token}":
        return False
    return True


def unauthorized(handler):
    handler.send_response(401)
    handler.send_header("Content-Type", "application/json")
    handler.end_headers()
    handler.wfile.write(b'{"error":"unauthorized"}')


def _multipart(payload: bytes, content_type: str) -> tuple[dict, bytes | None, str]:
    """Return (fields, file_bytes|None, filename)."""
    header = b"Content-Type: " + content_type.encode()
    msg = BytesParser(policy=email_default).parsebytes(
        header + b"\r\nMIME-Version: 1.0\r\n\r\n" + payload)
    fields: dict = {}
    file_bytes = None
    filename = ""
    for part in msg.iter_parts():
        name = part.get_param("name", header="content-disposition")
        fn = part.get_filename()
        data = part.get_payload(decode=True) or b""
        if fn:
            file_bytes, filename = data, fn
        elif name:
            fields[name] = data.decode("utf-8", "replace")
    return fields, file_bytes, filename


def do_ingest(handler, qs, body, content_type):
    if not authed(handler):
        return unauthorized(handler)
    case_id = qs.get("case_id", [""])[0]
    patient_ref = qs.get("patient_ref", [""])[0]
    doc_type = qs.get("doc_type", ["lab"])[0]
    filename = ""
    if content_type.startswith("multipart/form-data"):
        fields, data, filename = _multipart(body, content_type)
        if data is None:
            data = body
        case_id = fields.get("case_id", case_id)
        patient_ref = fields.get("patient_ref", patient_ref)
        doc_type = fields.get("doc_type", doc_type)
    else:
        data = body
    if not case_id or not patient_ref:
        handler.send_response(400)
        handler.send_header("Content-Type", "application/json")
        handler.end_headers()
        handler.wfile.write(json.dumps(
            {"error": "case_id and patient_ref required"}).encode())
        return
    if not re.fullmatch(r"Patient/[A-Za-z0-9\-]{1,64}", patient_ref):
        handler.send_response(400)
        handler.send_header("Content-Type", "application/json")
        handler.end_headers()
        handler.wfile.write(json.dumps(
            {"error": "patient_ref must be Patient/<id>"}).encode())
        return

    ingest_id = "RI-" + time.strftime("%Y%m%d") + "-" + uuid.uuid4().hex[:4]
    CHAIN.log(case_id, "ingest_received", {
        "ingest_id": ingest_id, "filename": filename or "<text>",
        "bytes": len(data), "doc_type": doc_type, "patient_ref": patient_ref})

    parsed = parsemod.parse_document(data, filename)
    if not parsed["text"]:
        handler.send_response(422)
        handler.send_header("Content-Type", "application/json")
        handler.end_headers()
        handler.wfile.write(json.dumps({
            "error": "no text layer; OCR arrives in wave 2 (ocr_backend)",
            "ingest_id": ingest_id, "mode": parsed["mode"]}).encode())
        return

    try:
        votes = extract.run_vote(parsed["text"])
    except Exception as e:
        # VOTER-FAIL: voter outage degrades the ingest (doc retained,
        # queued_for_reextraction) — never a silent drop or dead socket.
        st, result = intake_gateway.degraded_extraction(
            CHAIN, REVIEW_DIR, INGEST_LOG, _WRITE_LOCK, case_id, patient_ref,
            ingest_id, filename or f"{ingest_id}.txt", parsed["text"], e,
            "text", parsed["mode"], parsed["mode"], parsed["pages"],
            DOC_TYPE_LOINC.get(doc_type, "11502-2"),
            {"ingest_id": ingest_id, "case_id": case_id,
             "patient_ref": patient_ref},
            filename=filename)
        body_out = json.dumps(result, default=str).encode()
        handler.send_response(st)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(body_out)))
        handler.end_headers()
        handler.wfile.write(body_out)
        return
    CHAIN.log(case_id, "vote_completed", {
        "ingest_id": ingest_id,
        "voters": [{"model": v["model"], "items": len(v["items"])} for v in votes]})
    conflicts = parsemod.detect_row_conflicts(parsed["text"])
    fused = fuse.fuse(votes, parsed["text"], forced_review_names=conflicts,
                      deterministic_items=parsemod.detect_radiology_axes(
                          parsed["text"]))

    effective = parsemod.detect_collected_datetime(parsed["text"])
    content_type_store = "text/plain; charset=utf-8"

    # DocumentReference for the source doc
    binary_id = fhirio.create_binary(parsed["text"].encode(), content_type_store)
    dr = fhirio.create_document_reference(
        case_id, patient_ref, filename or f"{ingest_id}.txt", binary_id,
        content_type_store, DOC_TYPE_LOINC.get(doc_type, "11502-2"),
        ingest_id, effective)
    CHAIN.log(case_id, "documentreference_created", {
        "ingest_id": ingest_id, "doc_ref": f"DocumentReference/{dr['id']}",
        "binary": f"Binary/{binary_id}", "mode": parsed["mode"]})

    observation_ids = []
    for item in fused["confirmed"]:
        obs = fhirio.observation_resource(
            case_id, patient_ref, item, dr["id"], ingest_id, effective)
        created = fhirio.create_observation(obs)
        observation_ids.append(f"Observation/{created['id']}")
        CHAIN.log(case_id, "observation_created", {
            "ingest_id": ingest_id, "observation": f"Observation/{created['id']}",
            "name": item["name"], "value": item.get("value"), "unit": item.get("unit")})

    # RECORDS-FIX B2/B3: single-attestation-by-design radiology-axis items
    # become preliminary Observations (flagged, never silently dropped,
    # never silently confirmed)
    provisional_items = fused.get("provisional", [])
    for item in provisional_items:
        obs = fhirio.observation_resource(
            case_id, patient_ref, item, dr["id"], ingest_id, effective,
            status="preliminary")
        created = fhirio.create_observation(obs)
        observation_ids.append(f"Observation/{created['id']}")
        CHAIN.log(case_id, "observation_created", {
            "ingest_id": ingest_id, "observation": f"Observation/{created['id']}",
            "name": item["name"], "value": item.get("value"),
            "status": "preliminary",
            "attestation": item.get("_attestation", "1/2 single-attestation")})

    review_items = fused["review"]
    if review_items:
        review_path = os.path.join(REVIEW_DIR, f"{case_id}.jsonl")
        with _WRITE_LOCK:
            with open(review_path, "a", encoding="utf-8") as f:
                for r in review_items:
                    f.write(json.dumps({
                        "ingest_id": ingest_id, "case_id": case_id,
                        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                        **r}, default=str) + "\n")
        CHAIN.log(case_id, "review_flagged", {
            "ingest_id": ingest_id, "count": len(review_items),
            "names": [r["name"] for r in review_items],
            "reasons": sorted({r["reason"].split(":")[0] for r in review_items})})

    result = {
        "ingest_id": ingest_id,
        "case_id": case_id,
        "patient_ref": patient_ref,
        "mode": parsed["mode"],
        "pages": parsed["pages"],
        "document_reference": f"DocumentReference/{dr['id']}",
        "observations": observation_ids,
        "confirmed_count": len(fused["confirmed"]),
        "needs_review_count": len(review_items),
        "provisional_count": len(provisional_items),
        "items": fused["confirmed"],
        "provisional": provisional_items,
        "review": review_items,
    }
    with _WRITE_LOCK:
        with open(INGEST_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps({
                "ingest_id": ingest_id, "case_id": case_id,
                "confirmed": len(fused["confirmed"]),
                "provisional": len(provisional_items),
                "review": len(review_items),
                "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}) + "\n")
    body_out = json.dumps(result, default=str).encode()
    handler.send_response(201)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body_out)))
    handler.end_headers()
    handler.wfile.write(body_out)


def do_review(handler, qs):
    if not authed(handler):
        return unauthorized(handler)
    case_id = qs.get("case_id", [""])[0]
    if not case_id:
        handler.send_response(400)
        handler.send_header("Content-Type", "application/json")
        handler.end_headers()
        handler.wfile.write(b'{"error":"case_id required"}')
        return
    path = os.path.join(REVIEW_DIR, f"{case_id}.jsonl")
    items = []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    items.append(json.loads(line))
    body = json.dumps({"case_id": case_id, "count": len(items),
                       "items": items}, default=str).encode()
    handler.send_response(200)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


class Handler(BaseHTTPRequestHandler):
    server_version = "spine-records/1.0"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send_json(self, code, obj):
        body = json.dumps(obj, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        qs = parse_qs(u.query)
        if u.path == "/healthz":
            head = chainmod.LaneChain.head(CHAIN_FILE)
            return self._send_json(200, {
                "ok": True, "lane": "lead-records",
                "chain_head": head, "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ")})
        if u.path == "/chain/verify":
            ok, msg = chainmod.LaneChain.verify(CHAIN_FILE)
            return self._send_json(200 if ok else 500, {"ok": ok, "detail": msg})
        if u.path == "/review":
            return do_review(self, qs)
        self._send_json(404, {"error": "not found"})

    def do_POST(self):
        u = urlparse(self.path)
        qs = parse_qs(u.query)
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length) if length else b""
        if u.path == "/ingest":
            return do_ingest(self, qs, body, self.headers.get("Content-Type", ""))
        if u.path == "/intake":
            # R3 intake adapter: magic-byte routing, any medical document.
            return intake_gateway.handle_intake(
                self, qs, body, self.headers.get("Content-Type", ""),
                CHAIN, REVIEW_DIR, INGEST_LOG, _WRITE_LOCK)
        self._send_json(404, {"error": "not found"})


def main():
    intake_gateway.register()  # wave-2 vision backend for /intake + scanned PDFs
    ThreadingHTTPServer.allow_reuse_address = True
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"spine-records listening on 127.0.0.1:{PORT}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
