"""balm.core.logs — redacted request logging.

One line per request: method, route TEMPLATE (never the concrete path),
status, ms, hashed user id. Never bodies, queries, filenames or values.
"""
from __future__ import annotations

import hashlib
import hmac
import logging


def hash_user_id(user_id: str | None) -> str:
    from . import crypto

    key = crypto.secret("log-user")
    return hmac.new(key, (user_id or "anon").encode(), hashlib.sha256).hexdigest()[:12]


log = logging.getLogger("balm.req")
log.addHandler(logging.NullHandler())
_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "CONNECT"})


def configure_request_logging() -> None:
    """One local message-only sink, installed by the serving entrypoints.

    Do not configure root/HTTP-client debug logging or raw Uvicorn access logs.
    Repeated initialization replaces this owned logger's sink, not duplicates it.
    """
    sink = logging.StreamHandler()
    sink.setFormatter(logging.Formatter("%(message)s"))
    log.handlers[:] = [sink]
    log.setLevel(logging.INFO)
    log.propagate = False


def request_line(method: str, template: str, status: int, ms: int, user_id: str | None) -> None:
    from .crypto import CryptoError

    # HTTP methods are client-controlled, unlike the router-owned template.
    # Unknown extension methods must not become log injection/high-cardinality labels.
    method = method if method in _METHODS else "?"
    try:
        user_hash = hash_user_id(user_id)
    except CryptoError:
        # A failed key source is NOT an anonymous/healthy identity. Logging in
        # middleware's finally block must not replace the original response.
        user_hash = "unavailable"
    log.info(
        "%s %s %s %dms user=%s",
        method,
        template,
        status,
        ms,
        user_hash,
    )
