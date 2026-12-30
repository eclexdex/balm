"""Covenant-as-code (ANKLE-GATE round 4, BRIEF-ANKLE-GATE.md).

A case that carries subject_mode=real is real-person data. The covenant: real PHI can never
silently ride a non-local endpoint. This module enforces it IN CODE, not convention:

  - BEFORE any LLM/vision/embedding/rerank call (engine preflight at run start, ahead of every
    phase worker) and AGAIN at every egress site (gate probe, BALM child env, literature query),
    the endpoint's host:port must be in LOCAL_ALLOWLIST or the case halts with a gate record.
  - The assertion precedes the HTTP client call: a violation never opens a socket, never emits
    a token, never sends a byte. Tests prove this with a counting stub (zero connections).
  - Allowlist membership is exact host:port (scheme-default ports expanded). A hostname that
    resolves to 127.0.0.1 but is not written as an allowlisted host:port is REFUSED - the
    covenant checks what is configured, not what DNS happens to say today.

Where the allowlist lives: cfg.json "local_allowlist" (ship default below) or the env var
RUNTIME_LOCAL_ALLOWLIST (comma-separated, replaces the file). An operator adds a host by editing
cfg.json and restarting the service (run.sh restart) - nothing else can open the gate.

The release defaults are examples, not evidence of local routing. Configure and verify
all destinations for each installation, including the literature service. Queries can
carry subject-derived content even when a model is not called. Network policy and control
of the named endpoints are separate requirements from the string checks here.

Consent and UDS-bound services are not model endpoints: consent (:18910) carries subject_ref
only, and a Unix-socket transport (settings *_uds) is local by construction (a filesystem path,
not network egress).
"""
from __future__ import annotations

from urllib.parse import urlsplit
from typing import Iterable, Optional

DEFAULT_ALLOWLIST = ("127.0.0.1:4000", "127.0.0.1:8090")

# Scopes a real-subject consent must allow (mirrors spine-consent REAL_CASE_REQUIRED; the
# runtime re-verifies independently so it never trusts a single boolean from another service).
REAL_REQUIRED_SCOPES = ("real_self", "genome_analysis", "literature", "results_display")


class CovenantViolation(Exception):
    """Raised at an egress site when a real-subject case would reach a non-allowlisted endpoint."""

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


def model_endpoints(s) -> dict:
    """Every AI-egress endpoint this settings object can reach: the LLM gate plus any configured
    vision/embedding/rerank base URLs (None = not configured = nothing to assert)."""
    eps = {"llm_gate": s.gate_base_url}
    for name in ("vision_base_url", "embedding_base_url", "rerank_base_url"):
        u = getattr(s, name, None)
        if u:
            eps[name] = u
    return eps


def assert_case_endpoints(s, subject_mode: str) -> dict:
    """Engine preflight: for subject_mode=real, every model endpoint must be allowlisted.
    Synthetic mode asserts nothing (synthetic behavior is unchanged by the covenant).
    Returns a report dict for the chain event; ok=False carries the first violation."""
    report = {"subject_mode": subject_mode, "ok": True, "checked": {}, "violation": None}
    if subject_mode != "real":
        report["note"] = "synthetic: covenant allowlist not asserted (unchanged behavior)"
        return report
    allow = list(getattr(s, "local_allowlist", None) or DEFAULT_ALLOWLIST)
    report["allowlist"] = allow
    for name, url in model_endpoints(s).items():
        try:
            report["checked"][name] = assert_endpoint(name, url, allow)
        except CovenantViolation as e:
            report["checked"][name] = f"BLOCKED:{e.host}"
            if report["ok"]:
                report["ok"] = False
                report["violation"] = {"endpoint": name, "url": e.url, "host": e.host,
                                       "allowlist": e.allowlist}
    return report
