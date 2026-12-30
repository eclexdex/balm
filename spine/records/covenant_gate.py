"""covenant_gate.py — LOCAL_ALLOWLIST assertion for the intake gateway.

VENDORED from GATE2: ~/balm-suite/spine/runtime/runtime/covenant.py
(ANKLE-GATE round 4, spine-runtime). The lane cannot import across lane dirs
(one .venv per lane, frozen boundaries per CONTRACT-SPINE.md), so the helper
is copied with byte-faithful semantics: hostport() scheme-default port
expansion, exact host:port membership (a hostname that merely RESOLVES to
loopback is still refused — the covenant checks what is configured, not what
DNS says today), CovenantViolation raised BEFORE any HTTP client call.

DEFAULT_ALLOWLIST mirrors spine-runtime cfg.json "local_allowlist" verbatim
(verified 2026-11-03: ['127.0.0.1:4000', 'runtime.internal:8004', '127.0.0.1:8090']).

TODO-CONVERGE (GATE2): when the spine grows a shared library or the runtime
exposes covenant as a service, delete this copy and import the single
canonical helper. Until then the allowlist SOURCE stays operator-editable in
ONE shape: env INTAKE_LOCAL_ALLOWLIST (comma-separated, replaces) — same
semantics as GATE2's RUNTIME_LOCAL_ALLOWLIST — else
intake_allowlist.json in the lane, else DEFAULT_ALLOWLIST below.
"""
from __future__ import annotations

import json
import os
from typing import Iterable, Optional
from urllib.parse import urlsplit

DEFAULT_ALLOWLIST = ("127.0.0.1:4000", "runtime.internal:8004", "127.0.0.1:8090")


class CovenantViolation(Exception):
    """Raised at an egress site when a real-subject case would reach a
    non-allowlisted endpoint. Raised BEFORE any connection is opened."""

    def __init__(self, endpoint: str, url: str, host: str, allowlist: Iterable[str]):
        self.endpoint, self.url, self.host = endpoint, url, host
        self.allowlist = sorted(str(a) for a in allowlist)
        super().__init__(
            f"real-subject covenant: {endpoint} endpoint {url} resolves to {host}, which is not in "
            f"LOCAL_ALLOWLIST {self.allowlist}; refusing before any connection is opened")


def _norm(entry: str) -> str:
    return str(entry).strip().lower().rstrip("/")


def hostport(url: str) -> Optional[str]:
    """URL -> "host:port" with scheme-default ports expanded; None if unparseable."""
    try:
        parts = urlsplit(str(url))
    except ValueError:
        return None
    if not parts.hostname:
        return None
    try:
        port = parts.port
    except ValueError:
        return None
    if port is None:
        port = 443 if parts.scheme == "https" else 80
    host = parts.hostname.strip("[]").lower()
    return f"{host}:{port}"


def assert_endpoint(endpoint_name: str, url: str, allowlist: Iterable[str]) -> str:
    """Raise CovenantViolation unless url's host:port is allowlisted. Returns the matched host:port."""
    allowed = {_norm(a) for a in allowlist if str(a).strip()}
    hp = hostport(url)
    if hp is None or hp not in allowed:
        raise CovenantViolation(endpoint_name, str(url), hp or "<unparseable>", allowed)
    return hp


def load_allowlist(lane_dir: str) -> list[str]:
    """One frozen list per process start (GATE2 settings pattern):
    env INTAKE_LOCAL_ALLOWLIST (replaces) else lane/intake_allowlist.json
    else DEFAULT_ALLOWLIST."""
    env_allow = os.environ.get("INTAKE_LOCAL_ALLOWLIST", "")
    if env_allow.strip():
        return [h for h in (x.strip() for x in env_allow.split(",")) if h]
    path = os.path.join(lane_dir, "intake_allowlist.json")
    try:
        raw = json.loads(open(path, encoding="utf-8").read())
        if isinstance(raw.get("local_allowlist"), list) and raw["local_allowlist"]:
            return [str(h).strip() for h in raw["local_allowlist"] if str(h).strip()]
    except (OSError, ValueError, AttributeError):
        pass
    return list(DEFAULT_ALLOWLIST)


def assert_model_endpoints(subject_mode: str, endpoints: dict, allowlist: Iterable[str]) -> dict:
    """Intake preflight (mirrors GATE2 assert_case_endpoints): for
    subject_mode=real, EVERY model endpoint (llm gate, vision) must be
    allowlisted or we refuse before any socket opens. Synthetic mode asserts
    nothing (synthetic behavior unchanged by the covenant). Returns a report
    dict for the chain event."""
    report = {"subject_mode": subject_mode, "ok": True, "checked": {}, "violation": None}
    if subject_mode != "real":
        report["note"] = "synthetic: covenant allowlist not asserted (unchanged behavior)"
        return report
    allow = list(allowlist)
    report["allowlist"] = allow
    for name, url in endpoints.items():
        try:
            report["checked"][name] = assert_endpoint(name, url, allow)
        except CovenantViolation as e:
            report["checked"][name] = f"BLOCKED:{e.host}"
            if report["ok"]:
                report["ok"] = False
                report["violation"] = {"endpoint": name, "url": e.url, "host": e.host,
                                       "allowlist": e.allowlist}
    return report
