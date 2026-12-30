"""provenance_bridge.py — BALM S2-L1b: every FHIR write through this bridge is appended
to a lane-local hash-chained JSONL log whose record format MIRRORS Ezra's
(~/BALM/balm/scribe.py, read-only reference — never written to), and is linked from a
FHIR Provenance resource via entity.identifier (value = the log entry's hash).

Record format (identical algorithm to Ezra):
  record = {case_id, ts, event, payload, prev, hash}
  hash   = sha256(json.dumps(record_without_hash, sort_keys=True, default=str))
  prev   = previous record's hash, "GENESIS" for the first.

Auth: durable client-credentials (client-credentials-s2.json, 0600; token cached in
.cc-token.json, 0600, refreshed automatically). Stdlib only.

CLI:  python3 provenance_bridge.py verify   -> verify chain + Ezra cross-verify
      python3 provenance_bridge.py head     -> print chain head
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

GENESIS = "GENESIS"
LANE = Path(__file__).resolve().parent
LOG_PATH = LANE / "logs" / "fhir-writes.jsonl"
CREDS_PATH = LANE / "client-credentials-s2.json"
TOKEN_PATH = LANE / ".cc-token.json"
CASE_ID = "balm-l1-casestore"


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _hash(rec: dict) -> str:
    return hashlib.sha256(json.dumps(rec, sort_keys=True, default=str).encode()).hexdigest()


def canonical_sha256(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


class EzraChain:
    """Lane-local append-only log in Ezra's exact format (mirrors scribe.py)."""

    def __init__(self, path: Path, case_id: str = CASE_ID):
        self.path = Path(path)
        self.case_id = case_id
        self._prev = self._tail_hash()

    def _tail_hash(self) -> str:
        if not self.path.exists():
            return GENESIS
        last = GENESIS
        with self.path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        last = json.loads(line)["hash"]
                    except Exception:
                        pass
        return last

    def log(self, event: str, payload: Any) -> dict:
        rec = {"case_id": self.case_id, "ts": _now(), "event": event,
               "payload": payload, "prev": self._prev}
        rec["hash"] = _hash(rec)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, default=str) + "\n")
        self._prev = rec["hash"]
        return rec

    @staticmethod
    def verify_chain(path: Path) -> bool:
        prev = GENESIS
        p = Path(path)
        if not p.exists():
            return True
        with p.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                claimed = rec.pop("hash")
                if rec.get("prev") != prev:
                    return False
                if _hash(rec) != claimed:
                    return False
                prev = claimed
        return True

    @staticmethod
    def chain_head(path: Path) -> str:
        p = Path(path)
        if not p.exists():
            return GENESIS
        head = GENESIS
        with p.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        head = json.loads(line)["hash"]
                    except Exception:
                        pass
        return head


class ProvenanceBridge:
    """FHIR write-through with Ezra-format attestation + Provenance link."""

    def __init__(self, creds_path: Path = CREDS_PATH, log_path: Path = LOG_PATH):
        creds = json.load(open(creds_path))
        if oct(os.stat(creds_path).st_mode & 0o777) != "0o600":
            os.chmod(creds_path, 0o600)
        self.client_id = creds["client_id"]
        self.client_secret = creds["client_secret"]
        self.token_endpoint = creds["token_endpoint"]
        self.fhir_base = creds["fhir_base"]
        self.chain = EzraChain(log_path)
        self._at = None
        self._at_exp = 0.0

    # -- auth -------------------------------------------------------------
    def _token(self) -> str:
        if self._at and time.time() < self._at_exp:
            return self._at
        try:
            t = json.load(open(TOKEN_PATH))
            if t.get("access_token") and time.time() < t.get("_exp", 0) - 60:
                self._at, self._at_exp = t["access_token"], t["_exp"]
                return self._at
        except Exception:
            pass
        form = urllib.parse.urlencode({"grant_type": "client_credentials",
                                       "client_id": self.client_id,
                                       "client_secret": self.client_secret}).encode()
        req = urllib.request.Request(self.token_endpoint, data=form,
                                     headers={"Content-Type": "application/x-www-form-urlencoded"})
        with urllib.request.urlopen(req, timeout=30) as r:
            t = json.loads(r.read().decode())
        t["_exp"] = time.time() + t.get("expires_in", 3600)
        json.dump(t, open(TOKEN_PATH, "w"), indent=1)
        os.chmod(TOKEN_PATH, 0o600)
        self._at, self._at_exp = t["access_token"], t["_exp"]
        return self._at

    # -- raw FHIR ---------------------------------------------------------
    def fhir(self, method: str, path: str, body=None):
        data = json.dumps(body).encode() if body is not None else None
        hdr = {"Authorization": "Bearer " + self._token(),
               "Content-Type": "application/fhir+json"}
        req = urllib.request.Request(self.fhir_base + "/" + path, data=data,
                                     headers=hdr, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read().decode())
            except Exception:
                return e.code, {}

    # -- attested write ---------------------------------------------------
    def write(self, resource: dict, method: str = "POST", resource_id: str | None = None,
              detail: str = "") -> dict:
        """POST/PUT a resource; on success: append Ezra-format entry, then create a
        Provenance linking log-hash <-> written resource. The Provenance creation is
        itself logged (event fhir.audit) but does not recurse further."""
        rt = resource["resourceType"]
        path = f"{rt}/{resource_id}" if method == "PUT" else rt
        status, resp = self.fhir(method, path, resource)
        if status not in (200, 201):
            return {"ok": False, "status": status, "response": resp}
        entry = self.chain.log("fhir.write", {
            "method": method, "resourceType": rt,
            "id": resp["id"], "vid": resp.get("meta", {}).get("versionId"),
            "sha256": canonical_sha256(resource),
            "actor": "ClientApplication/" + self.client_id,
            "detail": detail,
        })
        ref = f"{rt}/{resp['id']}"
        prov = {
            "resourceType": "Provenance",
            "recorded": _now(),
            "activity": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/provenance-activity",
                                     "code": "data-collection"}]},
            "agent": [{"type": {"text": "provenance-bridge"},
                       "who": {"reference": "ClientApplication/" + self.client_id}}],
            # FHIR R4: Provenance.target is 0..* Reference (a list); entity.role is a code
            # (derivation|revision|quotation|source|removal); the Ezra log entry is identified
            # by its sha256 on entity.what.identifier (identifier-only Reference).
            "target": [{"reference": ref}],
            "entity": [{"role": "source",
                        "what": {"identifier": {"system": "urn:balm:ezra-log-entry-sha256",
                                                "value": entry["hash"]},
                                 "display": "BALM Ezra-format log entry"}}],
            # R4 Provenance has no `description` element (Medplum rejects unknown elements);
            # carry the hash as reason text, which is a valid CodeableConcept 0..*.
            "reason": [{"text": "balm-ezra-hash:" + entry["hash"]}],
        }
        pstatus, prov_resp = self.fhir("POST", "Provenance", prov)
        audit = self.chain.log("fhir.audit", {
            "provenance_id": prov_resp.get("id"), "target": ref,
            "log_entry_hash": entry["hash"], "provenance_status": pstatus,
        }) if pstatus in (200, 201) else None
        return {"ok": True, "status": status, "resource": resp,
                "log_entry": entry, "provenance_id": prov_resp.get("id") if pstatus in (200, 201) else None,
                "provenance_status": pstatus,
                "provenance_error": None if pstatus in (200, 201) else prov_resp,
                "audit_entry": audit}


def main(argv):
    if len(argv) > 1 and argv[1] == "verify":
        ok = EzraChain.verify_chain(LOG_PATH)
        print("lane verify_chain:", ok)
        try:
            sys.path.insert(0, str(Path(os.environ.get("BALM_HOME", Path.home() / "BALM")).expanduser()))
            from balm.scribe import Scribe  # read-only import; nothing in ~/BALM is written
            print("Ezra Scribe.verify_chain on lane log:", Scribe.verify_chain(LOG_PATH))
        except Exception as e:
            print("Ezra cross-verify unavailable:", e)
        return 0 if ok else 1
    print("chain head:", EzraChain.chain_head(LOG_PATH))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
