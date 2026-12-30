"""LEAD-CONSENT — BALM spine consent custody API (FastAPI). Bind 127.0.0.1:18910 only (run.sh).

Endpoints
  GET  /health                         integrity + counts (no secrets)
  POST /consent                        JSON + Bearer CONSENT_TOKEN  -> 201 {consent_id, hash, record, superseded}
                                       form (from /sign) + one-time ticket -> 201 HTML receipt
  GET  /consent?subject_ref=...        [current record per consent_id] (contract schema)
  GET  /consent/{cid}                  current record (contract schema)
  GET  /consent/{cid}/history          every appended version (revocation never edits)
  POST /consent/{cid}/revoke           Bearer; optional {"reason": subject_request|clinician_withdrawal|administrative}
  GET  /gate/intake_complete?subject_ref=...   {"intake_complete": bool, "reason": str}
  POST /sign/link                      Bearer; {"subject_ref"} -> 201 {url, ticket_id, expires_ts}
  GET  /sign?subject_ref=...&t=...     e-sign page (needs a signing-link ticket, or a Bearer header)
Secrets: CONSENT_TOKEN from env only (run.sh sources SPINE-CREDS.env); never logged, never rendered.
"""
from __future__ import annotations

import hmac
import json
import logging
import os
import time
import urllib.parse
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import pages
from .store import (CustodyError, Store, Tickets, validate_subject, validate_subject_format,
                    validate_subject_mode)

VERSION = "0.1.0"
LANE = Path(os.environ.get("CONSENT_LANE", str(Path(__file__).resolve().parent.parent)))
_TOKEN = os.environ.get("CONSENT_TOKEN", "")
if len(_TOKEN) < 16:
    raise RuntimeError("CONSENT_TOKEN missing or too short in environment; refusing to start (fail-closed)")
SYNTHETIC_ONLY = os.environ.get("CONSENT_SYNTHETIC_ONLY", "1") != "0"
TICKET_TTL_S = int(os.environ.get("CONSENT_TICKET_TTL_S", "1800"))
MAX_BODY = 16 * 1024
ALLOWED_HOSTS = [h.strip() for h in os.environ.get("CONSENT_ALLOWED_HOSTS", "127.0.0.1,localhost").split(",") if h.strip()]

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("spine-consent")

store = Store(LANE, synthetic_only=SYNTHETIC_ONLY)
tickets = Tickets(_TOKEN)

app = FastAPI(title="BALM spine consent custody (LEAD-CONSENT)", version=VERSION,
              docs_url=None, redoc_url=None)  # Swagger/ReDoc pull CDN assets -> disabled
app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)


@app.middleware("http")
async def _headers_and_log(request: Request, call_next):
    t0 = time.monotonic()
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Cache-Control", "no-store")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    if resp.headers.get("content-type", "").startswith("text/html"):
        resp.headers.setdefault("Content-Security-Policy", pages.CSP)
        resp.headers.setdefault("X-Frame-Options", "DENY")
    # path only: never the query string (signing tickets) or headers (bearer)
    log.info("%s %s -> %s %.1fms", request.method, request.url.path, resp.status_code,
             (time.monotonic() - t0) * 1000)
    return resp


# ----------------------------------------------------------------------------- helpers
def _bearer_ok(request: Request) -> bool:
    scheme, _, cred = request.headers.get("authorization", "").partition(" ")
    cred = cred.strip()
    return scheme.lower() == "bearer" and bool(cred) and hmac.compare_digest(cred.encode(), _TOKEN.encode())


def _unauth() -> JSONResponse:
    return JSONResponse({"error": "unauthorized", "detail": "Bearer CONSENT_TOKEN required"},
                        status_code=401, headers={"WWW-Authenticate": 'Bearer realm="spine-consent"'})


def _jerr(err: CustodyError) -> JSONResponse:
    return JSONResponse({"error": err.code, "detail": err.detail}, status_code=err.status)


_TITLES = {401: "Signing link needed", 409: "Already signed", 413: "Too large",
           422: "Please check the form", 503: "Consent service unavailable"}


def _herr(err: CustodyError, back_url: str | None = None) -> HTMLResponse:
    return HTMLResponse(pages.error_page(err.status, _TITLES.get(err.status, "Error"), err.detail, back_url),
                        status_code=err.status)


async def _body(request: Request) -> bytes:
    try:
        if int(request.headers.get("content-length") or 0) > MAX_BODY:
            raise CustodyError(413, "too_large", f"body exceeds {MAX_BODY} bytes")
    except ValueError:
        raise CustodyError(400, "bad_request", "invalid content-length")
    body = await request.body()
    if len(body) > MAX_BODY:
        raise CustodyError(413, "too_large", f"body exceeds {MAX_BODY} bytes")
    return body


def _json_obj(body: bytes, allowed: set) -> dict:
    try:
        data = json.loads(body) if body.strip() else {}
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise CustodyError(422, "invalid_json", "body is not valid JSON")
    if not isinstance(data, dict):
        raise CustodyError(422, "invalid_json", "body must be a JSON object")
    unknown = sorted(set(data) - allowed)
    if unknown:
        raise CustodyError(422, "unknown_fields", f"unknown field(s) {unknown}; allowed {sorted(allowed)}")
    return data


def _render(rec: dict, signer: str, superseded: list) -> tuple:
    return (pages.receipt_html(rec, signer, SYNTHETIC_ONLY, superseded).encode("utf-8"),
            pages.receipt_pdf(rec, signer, superseded))


# ----------------------------------------------------------------------------- routes
@app.get("/health")
def health():
    st = store.state()
    return {"service": "spine-consent", "version": VERSION, "ok": st.ok, "errors": st.errors[:5],
            "synthetic_only": SYNTHETIC_ONLY, "ledger_lines": len(st.records), "consents": len(st.latest),
            "active": sum(1 for r in st.latest.values() if r["status"] == "active"),
            "chain_events": len(st.events), "chain_head": st.chain_head}


@app.post("/consent")
async def post_consent(request: Request):
    ctype = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if ctype == "application/x-www-form-urlencoded":
        return await _form_sign(request)
    if not _bearer_ok(request):
        return _unauth()
    if ctype != "application/json":
        return JSONResponse({"error": "unsupported_media_type",
                             "detail": "use application/json (API) or the /sign form"}, status_code=415)
    try:
        data = _json_obj(await _body(request),
                         {"subject_ref", "scope", "allowed", "signer_name", "esign_ack", "subject_mode"})
        res = await run_in_threadpool(
            lambda: store.create(subject_ref=data.get("subject_ref"), allowed=data.get("allowed"),
                                 scope=data.get("scope"), signer_name=data.get("signer_name"),
                                 esign_ack=data.get("esign_ack"), channel="api",
                                 subject_mode=data.get("subject_mode") or "synthetic", render=_render))
    except CustodyError as err:
        return _jerr(err)
    rec = res["record"]
    return JSONResponse({"consent_id": rec["consent_id"], "hash": rec["hash"], "record": rec,
                         "superseded": [r["consent_id"] for r in res["superseded"]]}, status_code=201)


async def _form_sign(request: Request):
    try:
        body = await _body(request)
        form = urllib.parse.parse_qs(body.decode("utf-8"), keep_blank_values=True, max_num_fields=20)
    except CustodyError as err:
        return _herr(err)
    except (UnicodeDecodeError, ValueError):
        return _herr(CustodyError(422, "bad_form", "The form could not be read."))

    def one(k: str) -> str:
        v = form.get(k) or [""]
        return v[0]

    subject_ref, ticket = one("subject_ref"), one("t")
    mode = one("subject_mode") or "synthetic"
    back = pages.sign_url(subject_ref, ticket, mode) if subject_ref and ticket else None
    try:
        validate_subject_format(subject_ref)
        validate_subject_mode(mode)
        if not ticket:
            raise CustodyError(401, "ticket_required", "This form must be opened from a signing link.")
        tid = tickets.check(ticket, subject_ref)
        res = await run_in_threadpool(
            lambda: store.create(subject_ref=subject_ref, allowed=form.get("allowed", []), scope=None,
                                 signer_name=one("signer_name"), esign_ack=(one("esign_ack") == "yes"),
                                 channel="esign_form", ticket_id=tid, subject_mode=mode, render=_render))
    except CustodyError as err:
        return _herr(err, back if err.status == 422 else None)
    return HTMLResponse(res["html_bytes"].decode("utf-8"), status_code=201)


@app.get("/consent")
def list_consents(subject_ref: str = ""):
    try:
        if not subject_ref:
            raise CustodyError(422, "subject_ref_required",
                               "GET /consent requires ?subject_ref=Patient/<id> (no bulk listing)")
        validate_subject_format(subject_ref)
        return store.for_subject(subject_ref)
    except CustodyError as err:
        return _jerr(err)


@app.get("/consent/{cid}")
def get_consent(cid: str):
    try:
        return store.get(cid)
    except CustodyError as err:
        return _jerr(err)


@app.get("/consent/{cid}/history")
def get_history(cid: str):
    try:
        return store.history(cid)
    except CustodyError as err:
        return _jerr(err)


@app.post("/consent/{cid}/revoke")
async def revoke(cid: str, request: Request):
    if not _bearer_ok(request):
        return _unauth()
    try:
        data = _json_obj(await _body(request), {"reason"})
        rv, old = await run_in_threadpool(store.revoke, cid, data.get("reason", "subject_request"))
    except CustodyError as err:
        return _jerr(err)
    return {"consent_id": cid, "hash": rv["hash"], "revoked_version_hash": old["hash"], "record": rv}


@app.get("/gate/intake_complete")
def gate_intake_complete(subject_ref: str = "", subject_mode: str = "synthetic"):
    try:
        validate_subject_format(subject_ref)
        validate_subject_mode(subject_mode)
    except CustodyError as err:
        return JSONResponse({"intake_complete": False, "reason": err.detail}, status_code=422)
    try:
        ok, reason = store.gate(subject_ref, subject_mode)
    except Exception as exc:  # noqa: BLE001 - a gate never fails open
        log.exception("gate error")
        return JSONResponse({"intake_complete": False,
                             "reason": f"consent service error ({exc.__class__.__name__}); failing closed"},
                            status_code=500)
    return {"intake_complete": ok, "reason": reason}


@app.post("/sign/link")
async def post_sign_link(request: Request):
    if not _bearer_ok(request):
        return _unauth()
    try:
        data = _json_obj(await _body(request), {"subject_ref", "subject_mode"})
        subject_ref = validate_subject(data.get("subject_ref"), SYNTHETIC_ONLY)
        mode = validate_subject_mode(data.get("subject_mode") or "synthetic")
        ticket, tid, exp = await run_in_threadpool(store.issue_link, subject_ref, tickets, TICKET_TTL_S, "api_link")
    except CustodyError as err:
        return _jerr(err)
    return JSONResponse({"url": pages.sign_url(subject_ref, ticket, mode), "ticket_id": tid,
                         "expires_ts": exp, "subject_mode": mode}, status_code=201)


@app.get("/sign", response_class=HTMLResponse)
def get_sign(request: Request, subject_ref: str = "", t: str = "", m: str = ""):
    try:
        validate_subject(subject_ref, SYNTHETIC_ONLY)
        mode = validate_subject_mode(m or "synthetic")
        if t:
            tid = tickets.check(t, subject_ref)
            used_by = store.ticket_used(tid)
            if used_by:
                raise CustodyError(409, "ticket_used", f"This signing link was already used. Consent {used_by} is on file.")
            ticket = t
        elif _bearer_ok(request):
            ticket, _tid, _exp = store.issue_link(subject_ref, tickets, TICKET_TTL_S, "bearer_page")
        else:
            raise CustodyError(401, "ticket_required",
                               "Open this page from your signing link (it carries a one-time code). "
                               "Ask the clinic for a new link.")
    except CustodyError as err:
        return _herr(err)
    return HTMLResponse(pages.sign_form(subject_ref, ticket, time.strftime("%Y-%m-%d", time.gmtime()),
                                        SYNTHETIC_ONLY, mode))
