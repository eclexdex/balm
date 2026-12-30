"""net.py — the ONLY outbound-network door in this runtime.

Every runtime HTTP call goes through http_json(), which:
  1. asserts the host is 127.0.0.1 (loopback only), and
  2. appends every (host, port) to <state>/connections.log for audit.

Allowed runtime endpoints (frozen): gate 127.0.0.1:4000, Medplum
127.0.0.1:18800. Anything else raises before a socket is opened.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse

_ALLOWED_HOSTS = {"127.0.0.1", "localhost"}
_ALLOWED_PORTS = {4000, 18800}

_CONN_LOG = os.environ.get("RECORDS_CONN_LOG", "state/connections.log")


def log_connection(host: str, port: int) -> None:
    try:
        os.makedirs(os.path.dirname(_CONN_LOG) or ".", exist_ok=True)
        with open(_CONN_LOG, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} {host}:{port}\n")
    except OSError:
        pass


def assert_allowed(url: str) -> None:
    u = urlparse(url)
    host = u.hostname or ""
    port = u.port or (443 if u.scheme == "https" else 80)
    if u.scheme not in ("http", "https"):
        raise ValueError(f"net: non-http scheme rejected: {url}")
    if host not in _ALLOWED_HOSTS or port not in _ALLOWED_PORTS:
        raise ValueError(
            f"net: BLOCKED non-allowed endpoint {host}:{port} "
            f"(allowed: 127.0.0.1:4000 gate, 127.0.0.1:18800 medplum)")


def http_json(method: str, url: str, body: dict | None = None,
              headers: dict | None = None, timeout: int = 60,
              raw_body: bytes | None = None,
              content_type: str = "application/json") -> tuple[int, object]:
    assert_allowed(url)
    u = urlparse(url)
    log_connection(u.hostname, u.port or (443 if u.scheme == "https" else 80))
    data = raw_body if raw_body is not None else (
        json.dumps(body).encode() if body is not None else None)
    hdrs = dict(headers or {})
    if data is not None and "Content-Type" not in hdrs:
        hdrs["Content-Type"] = content_type
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = resp.read()
            try:
                return resp.status, json.loads(payload) if payload else {}
            except json.JSONDecodeError:
                return resp.status, payload
    except urllib.error.HTTPError as e:
        payload = e.read()
        try:
            return e.code, json.loads(payload) if payload else {}
        except json.JSONDecodeError:
            return e.code, payload
