"""Consent custody core: append-only ledger + EzraChain anchoring + verify-on-read.

Files (all inside the lane):
  ledger/consents.jsonl   one consent-record VERSION per line, contract schema exactly:
      {"consent_id","subject_ref","scope","allowed","signed_ts","method","status","hash","prev","pdf_path"}
      v1 of a consent: status "active", prev = 64 zeros.  Revocation = a NEW line (v2) with
      status "revoked", prev = hash of v1, every other field unchanged.  Lines are never edited.
  chain/chain.jsonl       EzraChain (contract format). Every ledger line is anchored, in order, by a
      consent_allowed / consent_revoked event whose payload.record_hash == that line's hash.
  artifacts/<cid>.html|pdf  signed receipt copies (sha256 pinned in the consent_allowed payload).
  ledger/.custody.lock    flock: writers exclusive, readers shared (multi-thread + multi-process safe).

Every read re-reads and re-verifies both files (no cache to drift from disk). Any integrity fault
fails CLOSED: writes are refused (503) and the intake gate answers false.
"""
from __future__ import annotations

import base64
import contextlib
import fcntl
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from .disclosure import DISCLOSURE_SHA256, DISCLOSURE_VERSION
from .ezra import EzraChain, GENESIS, append_bytes, canon_hash, read_jsonl, verify_detail

# ANKLE-GATE round 4 (BRIEF-ANKLE-GATE.md): subject_mode synthetic|real. The scope GRAMMAR gains
# "real_self" (offered ONLY to real-subject registrations; a synthetic subject cannot allow it).
# The synthetic intake predicate is byte-for-byte unchanged; the real predicate additionally
# requires real_self plus every analysis/display scope a real spine case exercises.
SCOPES = ("interview", "genome_analysis", "literature", "results_display", "real_self")
SYNTHETIC_SCOPES = ("interview", "genome_analysis", "literature", "results_display")
SUBJECT_MODES = ("synthetic", "real")
REAL_CASE_REQUIRED = ("real_self", "genome_analysis", "literature", "results_display")
RECORD_KEYS = ("consent_id", "subject_ref", "scope", "allowed", "signed_ts", "method",
               "status", "hash", "prev", "pdf_path")
IMMUTABLE = ("consent_id", "subject_ref", "scope", "allowed", "signed_ts", "method", "pdf_path")
STATUSES = ("active", "revoked")
REVOKE_REASONS = ("subject_request", "clinician_withdrawal", "administrative")
ZERO = GENESIS  # "0"*64
ALLOW_EVENT, REVOKE_EVENT, LINK_EVENT = "consent_allowed", "consent_revoked", "sign_link_issued"

CID_RE = re.compile(r"^CN-\d{8}-[0-9a-f]{4}$")
SUBJECT_RE = re.compile(r"^Patient/([A-Za-z0-9\-.]{1,64})$")           # FHIR id grammar
SYN_ID_RE = re.compile(r"^SYN-[A-Za-z0-9\-.]{1,60}$")
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
NAME_RE = re.compile(r"^[ -~]{2,80}$")                                   # printable ASCII only


class CustodyError(Exception):
    def __init__(self, status: int, code: str, detail: str):
        super().__init__(detail)
        self.status, self.code, self.detail = status, code, detail


def iso(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


# ----------------------------------------------------------------------------- validation
def validate_subject_format(subject_ref) -> str:
    if not isinstance(subject_ref, str) or not SUBJECT_RE.match(subject_ref):
        raise CustodyError(422, "invalid_subject_ref",
                           "subject_ref must be 'Patient/<id>' (FHIR id: 1-64 of [A-Za-z0-9-.])")
    return subject_ref


def validate_subject(subject_ref, synthetic_only: bool) -> str:
    validate_subject_format(subject_ref)
    pid = SUBJECT_RE.match(subject_ref).group(1)
    if synthetic_only and not (SYN_ID_RE.match(pid) or UUID_RE.match(pid)):
        raise CustodyError(422, "synthetic_only",
                           "synthetic-only mode: Patient id must be SYN-* (fixture) or a "
                           "Medplum-assigned UUID of a SYN- registered subject")
    return subject_ref


def canon_scopes(values, field_name: str) -> list:
    if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
        raise CustodyError(422, f"invalid_{field_name}", f"{field_name} must be a list of scope strings")
    bad = sorted(set(values) - set(SCOPES))
    if bad:
        raise CustodyError(422, f"invalid_{field_name}", f"unknown scope(s) {bad}; allowed {list(SCOPES)}")
    if len(set(values)) != len(values):
        raise CustodyError(422, f"invalid_{field_name}", f"duplicate scope in {field_name}")
    return [s for s in SCOPES if s in values]  # canonical enum order -> deterministic hash


def validate_subject_mode(subject_mode) -> str:
    if subject_mode not in SUBJECT_MODES:
        raise CustodyError(422, "invalid_subject_mode",
                           f"subject_mode must be one of {list(SUBJECT_MODES)} (default synthetic)")
    return subject_mode


def validate_signer(name, synthetic_only: bool, subject_mode: str = "synthetic") -> str:
    if not isinstance(name, str):
        raise CustodyError(422, "invalid_signer_name", "signer_name (typed signature) is required")
    name = " ".join(name.split())
    if not NAME_RE.match(name):
        raise CustodyError(422, "invalid_signer_name", "signer_name must be 2-80 printable ASCII characters")
    # ANKLE-GATE: the SYN-prefix fixture rule protects the synthetic lane. A real subject signing
    # their own consent (subject_mode=real) types their own name - imposing SYN- would force a lie
    # onto the exact record that must be truthful.
    if synthetic_only and subject_mode != "real" and not name.startswith("SYN"):
        raise CustodyError(422, "synthetic_only",
                           "synthetic-only mode: the typed signature must start with 'SYN' (no real names)")
    return name


def record_shape_error(rec: dict) -> Optional[str]:
    if set(rec) != set(RECORD_KEYS):
        return f"key set {sorted(rec)} != contract {sorted(RECORD_KEYS)}"
    if not (isinstance(rec["consent_id"], str) and CID_RE.match(rec["consent_id"])):
        return "consent_id is not CN-<yyyymmdd>-<4hex>"
    if not (isinstance(rec["subject_ref"], str) and SUBJECT_RE.match(rec["subject_ref"])):
        return "subject_ref is not Patient/<id>"
    for f in ("scope", "allowed"):
        v = rec[f]
        if not (isinstance(v, list) and all(isinstance(s, str) for s in v)):
            return f"{f} is not a list of strings"
        if [s for s in SCOPES if s in v] != v:
            return f"{f} has unknown/duplicate/non-canonical scopes"
    if not rec["allowed"] or not set(rec["allowed"]) <= set(rec["scope"]):
        return "allowed must be a non-empty subset of scope"
    if not (isinstance(rec["signed_ts"], str) and TS_RE.match(rec["signed_ts"])):
        return "signed_ts is not ISO-8601 UTC"
    if rec["method"] != "esign":
        return "method must be 'esign'"
    if rec["status"] not in STATUSES:
        return "status must be active|revoked"
    if not (isinstance(rec["hash"], str) and HEX64.match(rec["hash"])
            and isinstance(rec["prev"], str) and HEX64.match(rec["prev"])):
        return "hash/prev must be sha256 hex"
    if rec["pdf_path"] is not None and not isinstance(rec["pdf_path"], str):
        return "pdf_path must be str|null"
    return None


def finalize(body: dict) -> dict:
    """Contract key order; hash = sha256(canonical JSON of all fields except hash)."""
    core = {k: body[k] for k in RECORD_KEYS if k != "hash"}
    h = canon_hash(core)
    return {k: (h if k == "hash" else core[k]) for k in RECORD_KEYS}


# ----------------------------------------------------------------------------- tickets
def _b64e(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def ticket_id_for(nonce: str) -> str:
    return hashlib.sha256(("balm-consent-ticket:" + nonce).encode()).hexdigest()[:32]


class Tickets:
    """Single-use, subject-bound, expiring signing capabilities.

    A browser form cannot carry `Authorization: Bearer`, and embedding CONSENT_TOKEN in a page
    would leak it. Instead a bearer holder mints a ticket: HMAC-SHA256 under a key DERIVED from
    CONSENT_TOKEN (the token itself never leaves the server). Single use is enforced by the chain:
    a ticket_id that already appears in a consent_allowed payload is rejected.
    """

    def __init__(self, token: str):
        self._key = hmac.new(token.encode(), b"balm-spine/consent/sign-ticket/v1", hashlib.sha256).digest()

    def mint(self, subject_ref: str, ttl_s: int) -> tuple:
        nonce = secrets.token_urlsafe(18)
        exp = int(time.time()) + int(ttl_s)
        body = _b64e(json.dumps({"e": exp, "n": nonce, "s": subject_ref},
                                separators=(",", ":"), sort_keys=True).encode())
        sig = _b64e(hmac.new(self._key, body.encode(), hashlib.sha256).digest())
        return f"{body}.{sig}", ticket_id_for(nonce), iso(exp)

    def check(self, ticket, subject_ref: str) -> str:
        if not isinstance(ticket, str) or not ticket or len(ticket) > 512 or ticket.count(".") != 1:
            raise CustodyError(401, "bad_ticket", "This signing link is missing or malformed. Ask for a new link.")
        body, sig = ticket.split(".")
        want = _b64e(hmac.new(self._key, body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(want, sig):
            raise CustodyError(401, "bad_ticket", "This signing link is not valid. Ask for a new link.")
        try:
            data = json.loads(_b64d(body))
            exp, nonce, subj = int(data["e"]), str(data["n"]), data["s"]
        except Exception:  # noqa: BLE001
            raise CustodyError(401, "bad_ticket", "This signing link is not valid. Ask for a new link.")
        if subj != subject_ref:
            raise CustodyError(401, "bad_ticket", "This signing link was issued for a different subject.")
        if exp < time.time():
            raise CustodyError(401, "ticket_expired", "This signing link has expired. Ask for a new link.")
        return ticket_id_for(nonce)


# ----------------------------------------------------------------------------- audit
@dataclass
class State:
    ok: bool
    errors: list
    records: list = field(default_factory=list)
    events: list = field(default_factory=list)
    chain_head: str = ZERO
    latest: dict = field(default_factory=dict)        # cid -> latest version
    versions: dict = field(default_factory=dict)      # cid -> [versions]
    by_subject: dict = field(default_factory=dict)    # subject_ref -> [cid] (allow order)
    recorded: dict = field(default_factory=dict)      # record hash -> (chain ts, event, payload)
    used_tickets: dict = field(default_factory=dict)  # ticket_id -> consent_id


def audit(ledger_path: Path | str, chain_path: Path | str) -> State:
    errors: list = []
    ok_chain, _n, head, err = verify_detail(chain_path)
    if not ok_chain:
        errors.append(f"chain: {err}")
    try:
        events = read_jsonl(chain_path)
    except Exception as e:  # noqa: BLE001
        events = []
        errors.append(f"chain unreadable: {e.__class__.__name__}")
    lp = Path(ledger_path)
    try:
        records = read_jsonl(lp)
        if lp.exists() and lp.stat().st_size and not lp.read_bytes().endswith(b"\n"):
            errors.append("ledger: does not end with newline (truncated append?)")
    except Exception as e:  # noqa: BLE001
        records = []
        errors.append(f"ledger unreadable: {e.__class__.__name__}")

    st = State(ok=False, errors=errors, records=records, events=events, chain_head=head)
    for i, rec in enumerate(records, 1):
        shape = record_shape_error(rec)
        if shape:
            errors.append(f"ledger line {i}: {shape}")
            continue
        if canon_hash({k: v for k, v in rec.items() if k != "hash"}) != rec["hash"]:
            errors.append(f"ledger line {i}: hash mismatch (record tampered)")
            continue
        cid = rec["consent_id"]
        prior = st.latest.get(cid)
        if prior is None:
            if rec["prev"] != ZERO:
                errors.append(f"ledger line {i}: first version of {cid} must have prev = 64 zeros")
            if rec["status"] != "active":
                errors.append(f"ledger line {i}: first version of {cid} must be active")
            st.by_subject.setdefault(rec["subject_ref"], []).append(cid)
        else:
            if rec["prev"] != prior["hash"]:
                errors.append(f"ledger line {i}: {cid} prev does not point at its previous version")
            if not (prior["status"] == "active" and rec["status"] == "revoked"):
                errors.append(f"ledger line {i}: {cid} illegal transition {prior['status']}->{rec['status']}")
            changed = [k for k in IMMUTABLE if rec[k] != prior[k]]
            if changed:
                errors.append(f"ledger line {i}: {cid} changed {changed} across versions (edit, not revocation)")
        st.latest[cid] = rec
        st.versions.setdefault(cid, []).append(rec)

    anchors = [ev for ev in events if ev.get("event") in (ALLOW_EVENT, REVOKE_EVENT)]
    if len(anchors) != len(records):
        errors.append(f"anchor count mismatch: {len(anchors)} consent events vs {len(records)} ledger lines")
    for j, (ev, rec) in enumerate(zip(anchors, records), 1):
        p = ev.get("payload") or {}
        if p.get("record_hash") != rec.get("hash"):
            errors.append(f"anchor {j}: chain record_hash != ledger line hash ({rec.get('consent_id')})")
        want = ALLOW_EVENT if rec.get("status") == "active" else REVOKE_EVENT
        if ev.get("event") != want:
            errors.append(f"anchor {j}: event {ev.get('event')} does not match record status {rec.get('status')}")
        if not (ev.get("case_id") == rec.get("consent_id") == p.get("consent_id")):
            errors.append(f"anchor {j}: case_id/payload consent_id != ledger consent_id")
        st.recorded[rec.get("hash")] = (ev.get("ts"), ev.get("event"), p)
        if ev.get("event") == ALLOW_EVENT and p.get("ticket_id"):
            st.used_tickets[p["ticket_id"]] = rec.get("consent_id")
    st.ok = not errors
    return st


# ----------------------------------------------------------------------------- store
class Store:
    def __init__(self, lane: Path | str, synthetic_only: bool = True):
        self.lane = Path(lane)
        self.ledger_path = self.lane / "ledger" / "consents.jsonl"
        self.chain = EzraChain(self.lane / "chain" / "chain.jsonl")
        self.artifacts = self.lane / "artifacts"
        self.lock_path = self.lane / "ledger" / ".custody.lock"
        self.synthetic_only = synthetic_only
        for d in (self.ledger_path.parent, self.chain.path.parent, self.artifacts):
            d.mkdir(parents=True, exist_ok=True)

    @contextlib.contextmanager
    def _lock(self, exclusive: bool):
        fd = os.open(self.lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    def state(self) -> State:
        with self._lock(False):
            return audit(self.ledger_path, self.chain.path)

    def _writable_state(self) -> State:  # caller holds the exclusive lock
        st = audit(self.ledger_path, self.chain.path)
        if not st.ok:
            raise CustodyError(503, "integrity_fault",
                               "consent custody halted (fail-closed): " + "; ".join(st.errors[:3]))
        return st

    def _readable_state(self) -> State:
        st = self.state()
        if not st.ok:
            raise CustodyError(503, "integrity_fault",
                               "consent custody integrity fault: " + "; ".join(st.errors[:3]))
        return st

    def _new_cid(self, st: State, t: float) -> str:
        day = time.strftime("%Y%m%d", time.gmtime(t))
        for _ in range(64):
            cid = f"CN-{day}-{secrets.token_hex(2)}"
            if (cid not in st.latest and not (self.artifacts / f"{cid}.pdf").exists()
                    and not (self.artifacts / f"{cid}.html").exists()):
                return cid
        raise CustodyError(503, "id_space_crowded",
                           "could not allocate a unique CN-<yyyymmdd>-<4hex> id in 64 tries")

    def _write_artifact(self, path: Path, data: bytes) -> None:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o640)  # never overwrite
        try:
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view):]
            os.fsync(fd)
        finally:
            os.close(fd)

    def _append_record(self, rec: dict) -> None:
        append_bytes(self.ledger_path, (json.dumps(rec, default=str) + "\n").encode("utf-8"))

    def _append_revocation(self, old: dict, reason: str, superseded_by: Optional[str] = None) -> dict:
        body = {k: old[k] for k in RECORD_KEYS if k != "hash"}
        body["status"], body["prev"] = "revoked", old["hash"]
        rv = finalize(body)
        self._append_record(rv)
        self.chain.append(rv["consent_id"], REVOKE_EVENT, {
            "consent_id": rv["consent_id"], "subject_ref": rv["subject_ref"], "status": "revoked",
            "record_hash": rv["hash"], "record_prev": rv["prev"], "revokes_hash": old["hash"],
            "reason": reason, "superseded_by": superseded_by})
        return rv

    # -- writes ---------------------------------------------------------------
    def create(self, *, subject_ref, allowed, scope=None, signer_name=None, esign_ack=None,
               channel: str, ticket_id: Optional[str] = None, subject_mode: str = "synthetic",
               render: Callable[[dict, str, list], tuple]) -> dict:
        subject_mode = validate_subject_mode(subject_mode)
        subject_ref = validate_subject(subject_ref, self.synthetic_only)
        # ANKLE-GATE: scope offered depends on who is signing. Synthetic fixtures are offered the
        # four contract scopes only; a real subject is additionally offered real_self (the scope a
        # real-mode case cannot start without). A synthetic registration can never allow real_self.
        default_scope = list(SCOPES) if subject_mode == "real" else list(SYNTHETIC_SCOPES)
        scope_c = canon_scopes(default_scope if scope is None else scope, "scope")
        if subject_mode != "real" and "real_self" in scope_c:
            raise CustodyError(422, "real_scope_misuse",
                               "real_self is offered only to real-subject registrations (subject_mode=real)")
        allowed_c = canon_scopes(allowed if allowed is not None else [], "allowed")
        if not allowed_c:
            raise CustodyError(422, "nothing_allowed",
                               "nothing allowed: select at least one scope (declining needs no record)")
        if not set(allowed_c) <= set(scope_c):
            raise CustodyError(422, "invalid_allowed", "allowed must be a subset of scope")
        signer = validate_signer(signer_name, self.synthetic_only, subject_mode)
        if esign_ack is not True:
            raise CustodyError(422, "esign_ack_required",
                               "esign_ack must be true (agreement to sign electronically)")
        with self._lock(True):
            st = self._writable_state()
            if ticket_id and ticket_id in st.used_tickets:
                raise CustodyError(409, "ticket_used",
                                   f"This signing link was already used. Consent {st.used_tickets[ticket_id]} is on file.")
            t = time.time()
            cid = self._new_cid(st, t)
            prior_active = [c for c in st.by_subject.get(subject_ref, []) if st.latest[c]["status"] == "active"]
            rec = finalize({"consent_id": cid, "subject_ref": subject_ref, "scope": scope_c,
                            "allowed": allowed_c, "signed_ts": iso(t), "method": "esign",
                            "status": "active", "prev": ZERO,
                            "pdf_path": str(self.artifacts / f"{cid}.pdf")})
            html_bytes, pdf_bytes = render(rec, signer, prior_active)
            html_path = self.artifacts / f"{cid}.html"
            self._write_artifact(html_path, html_bytes)
            self._write_artifact(Path(rec["pdf_path"]), pdf_bytes)
            self._append_record(rec)
            self.chain.append(cid, ALLOW_EVENT, {
                "consent_id": cid, "subject_ref": subject_ref, "status": "active",
                "scope": scope_c, "allowed": allowed_c,
                "record_hash": rec["hash"], "record_prev": rec["prev"],
                "channel": channel, "ticket_id": ticket_id,
                "disclosure_version": DISCLOSURE_VERSION, "disclosure_sha256": DISCLOSURE_SHA256,
                "signature_sha256": sha256_bytes(f"{cid}|{signer}".encode()),
                "artifacts": {"html": {"path": str(html_path), "sha256": sha256_bytes(html_bytes)},
                              "pdf": {"path": rec["pdf_path"], "sha256": sha256_bytes(pdf_bytes)}},
                "supersedes": prior_active})
            # One operative consent per subject: the newest signature supersedes older active ones.
            superseded = [self._append_revocation(st.latest[c], "superseded", superseded_by=cid)
                          for c in prior_active]
            return {"record": rec, "superseded": superseded, "html_bytes": html_bytes}

    def revoke(self, cid: str, reason: str = "subject_request") -> tuple:
        if reason not in REVOKE_REASONS:
            raise CustodyError(422, "invalid_reason", f"reason must be one of {list(REVOKE_REASONS)}")
        if not isinstance(cid, str) or not CID_RE.match(cid):
            raise CustodyError(404, "not_found", "unknown consent_id")
        with self._lock(True):
            st = self._writable_state()
            old = st.latest.get(cid)
            if old is None:
                raise CustodyError(404, "not_found", "unknown consent_id")
            if old["status"] == "revoked":
                raise CustodyError(409, "already_revoked", f"{cid} is already revoked")
            return self._append_revocation(old, reason), old

    def issue_link(self, subject_ref: str, tickets: Tickets, ttl_s: int, via: str) -> tuple:
        subject_ref = validate_subject(subject_ref, self.synthetic_only)
        with self._lock(True):
            self._writable_state()
            ticket, tid, exp = tickets.mint(subject_ref, ttl_s)
            # case_id for pre-consent events = subject_ref (no consent_id exists yet).
            self.chain.append(subject_ref, LINK_EVENT, {"subject_ref": subject_ref, "ticket_id": tid,
                                                        "expires_ts": exp, "issued_via": via})
            return ticket, tid, exp

    # -- reads ----------------------------------------------------------------
    def ticket_used(self, tid: str) -> Optional[str]:
        return self._readable_state().used_tickets.get(tid)

    def get(self, cid: str) -> dict:
        rec = self._readable_state().latest.get(cid)
        if rec is None:
            raise CustodyError(404, "not_found", "unknown consent_id")
        return rec

    def history(self, cid: str) -> dict:
        st = self._readable_state()
        if cid not in st.versions:
            raise CustodyError(404, "not_found", "unknown consent_id")
        out = []
        for n, rec in enumerate(st.versions[cid], 1):
            ts, ev, p = st.recorded.get(rec["hash"], (None, None, {}))
            item = {"version": n, "recorded_ts": ts, "event": ev, "record": rec}
            if ev == REVOKE_EVENT:
                item["reason"] = p.get("reason")
                item["superseded_by"] = p.get("superseded_by")
            out.append(item)
        return {"consent_id": cid, "versions": out}

    def for_subject(self, subject_ref: str) -> list:
        st = self._readable_state()
        return [st.latest[c] for c in st.by_subject.get(subject_ref, [])]

    def gate(self, subject_ref: str, subject_mode: str = "synthetic") -> tuple:
        """Contract predicate (FSM P0->P1).

        synthetic (default, unchanged): consent exists, status active, genome_analysis in allowed.
        real (ANKLE-GATE round 4): additionally requires real_self + every analysis/display scope
        a real spine case exercises (REAL_CASE_REQUIRED). The runtime passes subject_mode=real for
        cases created with subject_mode=real; the synthetic lane never does, so its behavior,
        bytes and reasons are unchanged.
        """
        subject_mode = validate_subject_mode(subject_mode)
        st = self.state()
        if not st.ok:
            return False, "consent custody integrity fault (fail-closed): " + st.errors[0]
        cids = st.by_subject.get(subject_ref, [])
        if not cids:
            return False, f"no consent on file for {subject_ref}"
        active = [st.latest[c] for c in cids if st.latest[c]["status"] == "active"]
        if not active:
            return False, f"consent {cids[-1]} was revoked; no active consent for {subject_ref}"
        op = active[-1]  # newest active signature is operative
        if subject_mode == "real":
            required = REAL_CASE_REQUIRED
            missing = [s for s in required if s not in op["allowed"]]
            if missing:
                return False, (f"active consent {op['consent_id']} does not allow the real-subject "
                               f"scopes a real case requires (missing: {', '.join(missing)}; allowed: "
                               f"{', '.join(op['allowed'])})")
            return True, (f"active consent {op['consent_id']} allows the real-subject scopes "
                          f"({', '.join(required)})")
        if "genome_analysis" not in op["allowed"]:
            return False, (f"active consent {op['consent_id']} does not allow genome_analysis "
                           f"(allowed: {', '.join(op['allowed'])})")
        return True, f"active consent {op['consent_id']} allows genome_analysis"
