"""balm.core.security — session + CSRF/Origin enforcement + response headers.

Every non-GET/HEAD request needs header X-BALM-CSRF equal to the session's
CSRF token AND an Origin equal to public_origin (pre-auth endpoints — login,
totp, invite accept, enroll confirm, reset accept — have no session token yet,
so they are bound to the Origin check alone).
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import time

from starlette.concurrency import run_in_threadpool

from . import logs, sessions
from .config import host_port_of, is_local_voice_base

COOKIE_NAME = "__Host-balm_s"
# F-CORE-1: Safari (and the cookie spec) refuse Secure/__Host- cookies on
# plain-http origins, so dev demos on http://127.0.0.1 could never keep a
# session. In BALM_ENV=dev the app mints a non-prefixed, non-Secure cookie
# (still HttpOnly + SameSite=Strict + Path=/). Prod and test keep __Host-.
DEV_COOKIE_NAME = "balm_s"
# One source of truth for migration reads and host-only Path=/ deletions.
COOKIE_NAMES = (COOKIE_NAME, DEV_COOKIE_NAME)


def cookie_name_for(settings) -> str:
    """The cookie name this deployment SETS."""
    return DEV_COOKIE_NAME if settings.env == "dev" else COOKIE_NAME


def cookie_names_for(settings) -> tuple[str, ...]:
    """Every session cookie name this deployment may have left in a browser:
    its own first, then the other. Used to CLEAR cookies (sign-out, account
    deletion, a new sign-in). Which names a session is READ from is
    session_cookie_names below.
    """
    preferred = cookie_name_for(settings)
    return (preferred,) + tuple(name for name in COOKIE_NAMES if name != preferred)


def session_cookie_names(settings) -> tuple[str, ...]:
    """The cookie names a session is read from.

    Outside development that is the `__Host-` cookie and nothing else. The
    prefix is the protection: a browser only accepts such a cookie from this
    exact host over https, so no sibling host and no plain-http page can plant
    one. Reading the unprefixed name as well would hand that protection back.
    Development (BALM_ENV=dev, plain http) sets the unprefixed cookie, so it
    reads that one first and the prefixed one after it. Only a live session
    of an enabled user wins; if both are live the deployment's own name wins
    regardless of wire order, and the two are never mixed.
    """
    if settings.env == "dev":
        return cookie_names_for(settings)
    return (COOKIE_NAME,)

# endpoints reachable before authentication; Origin still enforced
AUTH_EXEMPT = {
    "/api/auth/login",
    "/api/auth/totp",
    "/api/auth/invite/accept",
    "/api/auth/enroll/confirm",
    "/api/auth/reset/accept",
}

# Housekeeping that must not wait for a sign-in (balm.core.auth.housekeep:
# an account export nobody fetched is cleared after an hour). Any request
# starts it once this many seconds have passed since the last run, the health
# probe's included, after that request has been answered.
HOUSEKEEP_EVERY_S = 300

RESPONSE_HEADERS = [
    ("Content-Security-Policy",
     "default-src 'self'; img-src 'self' blob: data:; style-src 'self'; "
     "script-src 'self'; connect-src 'self'; frame-ancestors 'none'; "
     "base-uri 'none'; form-action 'self'"),
    ("Strict-Transport-Security", "max-age=63072000; includeSubDomains"),
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "no-referrer"),
    ("Permissions-Policy", "camera=(), microphone=(), geolocation=()"),
]


def client_ip(scope: dict, settings) -> str:
    """Socket peer unless an explicitly trusted proxy appends a valid XFF chain.

    Uvicorn proxy processing stays off. Walk right to left to the first
    untrusted address; client-supplied left prefixes never win. Ambiguous or
    oversized headers fall back to the actual peer, not an attacker value.
    """
    client = scope.get("client")
    peer = client[0] if client else ""
    try:
        address = ipaddress.ip_address(peer)
        networks = tuple(ipaddress.ip_network(p, strict=False) for p in settings.forwarded_allow_ips)
    except ValueError:
        return peer
    if not networks or not any(address in n for n in networks):
        return peer
    values = [v for k, v in scope.get("headers", []) if k.lower() == b"x-forwarded-for"]
    if len(values) != 1 or len(values[0]) > 4096:
        return peer
    parts = values[0].decode("latin-1").split(",")
    if len(parts) > 32:
        return peer
    try:
        chain = [ipaddress.ip_address(p.strip()) for p in parts]
    except ValueError:
        return peer
    for address in reversed(chain):
        if not any(address in n for n in networks):
            return str(address)
    return str(chain[0])


def check_csrf_origin(scope: dict, session_row, settings) -> tuple[bool, str]:
    """Returns (ok, reason) for a write request. Enforces Origin always;
    CSRF token whenever a valid session exists (except AUTH_EXEMPT paths)."""
    headers = {k.decode("latin-1").lower(): v.decode("latin-1")
               for k, v in scope.get("headers", [])}
    origin = headers.get("origin", "")
    if origin != settings.public_origin:
        return (False, "origin")
    path = scope.get("path", "")
    if path in AUTH_EXEMPT:
        return (True, "")
    if session_row is None:
        return (False, "no-session")  # endpoint will 401; CSRF moot
    token = headers.get("x-balm-csrf", "")
    if not token or len(token) > 512 or not hmac.compare_digest(token.encode("utf-8"), session_row["csrf"].encode("utf-8")):
        return (False, "csrf")
    return (True, "")


class SecurityMiddleware:
    """Pure ASGI middleware: session attach, CSRF/Origin gate, response
    headers, request logging. Never touches bodies/queries."""

    def __init__(self, app, settings):
        self.app = app
        self.settings = settings
        # Only permits a human-controlled same-origin browser prompt; never
        # auto-allows microphone access or changes connect-src to an engine.
        self.local_mic = any(is_local_voice_base(base)
                             and host_port_of(base) in {h.lower() for h in settings.ai_allowlist}
                             for base in (settings.asr_base, getattr(settings, 'interview_speech_base', '')))
        self._housekeep_due = time.monotonic() + HOUSEKEEP_EVERY_S

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http",):
            await self.app(scope, receive, send)
            return
        t0 = time.monotonic()
        scope.setdefault("balm", {})["client_ip"] = client_ip(scope, self.settings)
        # Preserve every Cookie line; a dict would silently drop all but the
        # last. Keep duplicate values too, so an expired value cannot shadow
        # a live one. Dict insertion order implements the name preference.
        candidates = {name: [] for name in session_cookie_names(self.settings)}
        for key, value in scope.get("headers", []):
            if key.lower() != b"cookie":
                continue
            for part in value.decode("latin-1").split(";"):
                name, _, candidate = part.strip().partition("=")
                if candidate and name in candidates:
                    candidates[name].append(candidate)
        sid = None
        session_row = None
        user_row = None
        if any(candidates.values()):
            # ERRATA E41: in the handlers' thread pool, never on the event loop.
            # Looking a session up slides its idle deadline, a write that waits
            # for the database's write lock (a stored file is written and
            # synced inside its transaction, so that can take seconds); on the
            # loop, that wait held up every request of the server.
            sid, session_row, user_row = await run_in_threadpool(self._find_session, candidates)
        scope.setdefault("balm", {})
        scope["balm"]["session"] = session_row
        scope["balm"]["user"] = user_row
        scope["balm"]["sid"] = sid

        method = scope.get("method", "GET")
        blocked_reason = None
        if method not in ("GET", "HEAD", "OPTIONS"):
            ok, reason = check_csrf_origin(scope, session_row, self.settings)
            if not ok and not (reason == "no-session"):
                blocked_reason = "csrf"

        status_holder = {"status": 0}

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                status_holder["status"] = message["status"]
                headers_list = list(message.get("headers", []))
                headers_list.extend(
                    (k.encode("latin-1"),
                     ("camera=(), microphone=(self), geolocation=()" if k == "Permissions-Policy" and self.local_mic else v).encode("latin-1"))
                    for k, v in RESPONSE_HEADERS
                )
                path = scope.get("path", "")
                if path == "/api" or path.startswith("/api/"):
                    headers_list.append((b"cache-control", b"no-store"))
                message = dict(message)
                message["headers"] = headers_list
            await send(message)

        if blocked_reason is not None:
            from starlette.responses import JSONResponse

            body = {"ok": False, "error": {"code": "csrf", "message": blocked_reason}}
            resp = JSONResponse(body, status_code=403)
            await resp(scope, receive, send_wrapper)
            self._log(scope, t0, 403, user_row)
            return

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            self._log(scope, t0, status_holder["status"], user_row)
            await self._housekeep()

    def _find_session(self, candidates: dict) -> tuple:
        """(cookie value, session row, user row) of the first live session of
        an enabled user among the cookie values, in the order of preference;
        (None, None, None) when there is none."""
        for values in candidates.values():
            for candidate in values:
                row = sessions.get_valid(
                    candidate, idle_s=self.settings.session_idle_s,
                    abs_s=self.settings.session_abs_s,
                )
                if row is None:
                    continue
                user = sessions.user_for_session(row)
                if user is None or user["disabled"]:
                    continue
                return candidate, row, user
        return None, None, None

    async def _housekeep(self) -> None:
        """Run the periodic clean-up when it is due. One run at a time (the
        next due time is set before it starts), in the handlers' thread pool,
        and never an error for the request that happened to start it."""
        if time.monotonic() < self._housekeep_due:
            return
        self._housekeep_due = time.monotonic() + HOUSEKEEP_EVERY_S
        try:
            from starlette.concurrency import run_in_threadpool

            from . import auth  # late: auth imports web, web imports this module

            await run_in_threadpool(auth.housekeep)
        except Exception:  # noqa: BLE001 — nothing of it may reach the request or a log
            logging.getLogger("balm.error").error("housekeep_failed")

    def _log(self, scope, t0, status, user_row):
        route = scope.get("route")
        template = getattr(route, "path", None) or "<unmatched>"
        ms = int((time.monotonic() - t0) * 1000)
        uid = user_row["id"] if user_row is not None else None
        logs.request_line(scope.get("method", "?"), template, status, ms, uid)
