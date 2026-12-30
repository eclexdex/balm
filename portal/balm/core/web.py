"""balm.core.web — Starlette app factory + RequestContext (CONTRACT §4).

create_app(settings, lanes=None) mounts lane routes, core API routes, static
files and the /home, /app/<id>, /login, /invite/<token> HTML routes (serving
the LOOK shell files when present, placeholders before LOOK lands).
Handlers are SYNC functions run in Starlette's threadpool.
"""
from __future__ import annotations

import json
import logging
import os
import re
import stat
import unicodedata
import zoneinfo
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

from anyio.lowlevel import checkpoint
from python_multipart.multipart import parse_options_header
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers, UploadFile
from starlette.exceptions import HTTPException
from starlette.formparsers import (
    MultiPartException, MultiPartParser, _user_safe_decode,
)
from starlette.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
)
from starlette.routing import Mount, Route as SRoute
from starlette.staticfiles import NotModifiedResponse, StaticFiles

from . import audit as audit_mod
from . import ai as ai_mod
from . import blobs as blobs_mod
from . import consent as consent_mod
from . import crypto as crypto_mod
from . import db as db_mod
from . import jobs as jobs_mod
from . import timeline as timeline_mod
from .config import Settings
from .lanes import Lane, Route, role_at_least
from .security import COOKIE_NAME, SecurityMiddleware, cookie_name_for, cookie_names_for
from .upload_sink import (
    UPLOAD_ADMISSION, MemoryBudget, MemoryUploadBuffer, UploadBatch,
    UploadBusy, UploadMemoryLimit,
)

ROOT = Path(__file__).resolve().parents[2]
STATIC_DIR = ROOT / "static"
JSON_MAX_BYTES = 1024 * 1024  # 1 MB JSON body cap


# ------------------------------------------------------------------ errors
class ApiError(Exception):
    def __init__(self, code: str, status: int, message: str = ""):
        self.code, self.status, self.message = code, status, message
        super().__init__(message or code)


class BadRequest(ApiError):
    def __init__(self, msg="bad request"):
        super().__init__("bad_request", 400, msg)


class AuthRequired(ApiError):
    def __init__(self, msg="authentication required"):
        super().__init__("auth_required", 401, msg)


class Forbidden(ApiError):
    def __init__(self, msg="forbidden"):
        super().__init__("forbidden", 403, msg)


class ReauthFailed(ApiError):
    """A signed-in person failed a re-check of who they are (current password
    or authenticator code) on an Account action. The session is still good, so
    this is 403 `reauth_failed`, never 401: 401 means "sign in again" and sends
    the browser to /login (kit api()), which would throw the form away."""

    def __init__(self, msg="that did not match; nothing was changed"):
        super().__init__("reauth_failed", 403, msg)


class ReauthLocked(ApiError):
    """Too many failed re-checks (ReauthFailed) for one person in a short
    time: further re-checks are refused for a while, before the password or
    code is looked at. 429 `reauth_locked`, never 401: the session is still
    good and stays, and the browser stays on the page (kit api())."""

    def __init__(self, msg="too many wrong tries; try again later"):
        super().__init__("reauth_locked", 429, msg)


class NotFoundE(ApiError):
    def __init__(self, msg="not found"):
        super().__init__("not_found", 404, msg)


class TooLarge(ApiError):
    def __init__(self, msg="too large"):
        super().__init__("too_large", 413, msg)


class RateLimited(ApiError):
    def __init__(self, msg="rate limited"):
        super().__init__("rate_limited", 429, msg)


# --------------------------------------------------------------- responses
class _JSONReply(JSONResponse):
    """A JSON reply that one lone surrogate cannot break. JSON text cut in the
    middle of an emoji carries half a character ("\\ud83d"); Python keeps it,
    and it cannot be written as UTF-8. Such a character is sent as U+FFFD,
    so one stored string never makes a whole list answer 500."""

    def render(self, content) -> bytes:
        text = json.dumps(content, ensure_ascii=False, allow_nan=False, indent=None, separators=(",", ":"))
        try:
            return text.encode("utf-8")
        except UnicodeEncodeError:
            return re.sub(r"[\ud800-\udfff]", "\ufffd", text).encode("utf-8")


def ok(data=None, status: int = 200) -> JSONResponse:
    return _JSONReply({"ok": True, "data": data}, status_code=status)


def err(code: str, status: int, message: str = "") -> JSONResponse:
    return JSONResponse(
        {"ok": False, "error": {"code": code, "message": message}},
        status_code=status,
    )


# A download's name can come from a person (an uploaded file's name, a title).
# It is never put into the header as it is.
DOWNLOAD_NAME_MAX = 150
_NAME_NOT_PLAIN = re.compile(r"[^A-Za-z0-9._ -]+")
_NAME_PLAIN_EXT = re.compile(r"[A-Za-z0-9]{1,10}")


def content_disposition(name) -> str:
    """`Content-Disposition: attachment` for a download called `name`, the way
    the Visits card does it (RFC 6266). Control and invisible characters (line
    breaks, direction overrides) and path separators are dropped first. Inside
    the quotes goes a fallback of plain letters, digits, dot, dash, underscore
    and space; when that is not the whole name, the real name follows
    percent-encoded as UTF-8 in filename*. Neither form can hold a quote, a
    semicolon, a backslash or a line break, so a name cannot end the
    parameter, add another one or start another header, and a name outside
    Latin-1 no longer fails the response. A plain name gives exactly the
    header it always gave."""
    text = "".join(ch for ch in unicodedata.normalize("NFC", str(name or ""))
                   if unicodedata.category(ch)[0] != "C")
    text = " ".join(text.replace("/", "_").replace("\\", "_").split())
    clean = text.lstrip(". ")[:DOWNLOAD_NAME_MAX].rstrip(". ") or "download"
    stem, dot, ext = clean.rpartition(".")
    if not dot or not _NAME_PLAIN_EXT.fullmatch(ext):
        stem, ext = clean, ""
    plain = _NAME_NOT_PLAIN.sub("_", stem).strip("_. ") or "download"
    if ext:
        plain += "." + ext
    header = f'attachment; filename="{plain}"'
    if plain != clean:
        header += f"; filename*=UTF-8''{quote(clean, safe='')}"
    return header


def raw(data: bytes, mime: str, *, download_name: str | None = None) -> Response:
    headers = {}
    if download_name:
        headers["Content-Disposition"] = content_disposition(download_name)
    return Response(bytes(data), media_type=mime, headers=headers)


# ------------------------------------------------------- the person's day
# The kit's api()/upload() send the browser's IANA zone name in this header so
# "today" on the server is the person's calendar day, not the UTC day (in the
# evening in the Americas the UTC date is already tomorrow). It is a display
# hint only: validated against the zone database, never stored, never logged,
# and anything unknown or malformed falls back to UTC.
TZ_HEADER = "x-balm-tz"
_TZ_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_+\-]*(?:/[A-Za-z0-9_+\-]+){0,2}")


@lru_cache(maxsize=1)
def _known_zones() -> frozenset:
    try:
        return frozenset(zoneinfo.available_timezones())
    except Exception:  # noqa: BLE001 — no zone database on this host
        return frozenset()


def clean_tz(name) -> str:
    """A known IANA zone name, or "UTC" for anything else."""
    if not isinstance(name, str):
        return "UTC"
    name = name.strip()
    if not name or len(name) > 64 or not _TZ_NAME.fullmatch(name):
        return "UTC"
    return name if name in _known_zones() else "UTC"


def local_today(tz: str = "UTC", *, now: datetime | None = None) -> str:
    """Calendar day (YYYY-MM-DD) in zone `tz` (UTC when unknown). `now` is an
    aware datetime for tests; the clock is read once per call."""
    moment = now if now is not None else datetime.now(timezone.utc)
    name = clean_tz(tz)
    if name != "UTC":
        try:
            return moment.astimezone(zoneinfo.ZoneInfo(name)).date().isoformat()
        except Exception:  # noqa: BLE001 — zone file unreadable: fall back
            pass
    return moment.astimezone(timezone.utc).date().isoformat()


def today_for(rc) -> str:
    """The calendar day of whoever is behind `rc`: rc.local_today() for a
    RequestContext, the UTC day for a duck-typed context that has none (jobs,
    tests). Lanes call this instead of reading the UTC clock for "today"."""
    fn = getattr(rc, "local_today", None)
    return fn() if callable(fn) else local_today("UTC")


# ---------------------------------------------------------------- context
@dataclass
class User:
    id: str
    email: str
    display_name: str
    role: str


@dataclass
class Upload:
    field: str
    filename: str
    mime: str
    data: bytes


class _UploadParser(MultiPartParser):
    def __init__(self, *args, file_cap, **kwargs):
        super().__init__(*args, **kwargs)
        self.finished = False
        self._file_cap = file_cap
        self._file_bytes = 0
        self._memory = MemoryBudget(file_cap)

    def on_headers_finished(self):
        # Starlette 1.10.0 has no sink factory. Preserve its header/UploadFile
        # semantics, replacing ONLY the SpooledTemporaryFile allocation.
        _, options = parse_options_header(self._current_part.content_disposition)
        try:
            self._current_part.field_name = _user_safe_decode(options[b"name"], self._charset)
        except KeyError:
            raise MultiPartException("missing multipart field name") from None
        if b"filename" in options:
            self._current_files += 1
            if self._current_files > self.max_files:
                raise MultiPartException("too many multipart files")
            file = MemoryUploadBuffer(self._memory)
            # Upstream types this BinaryIO inventory for its default spool.
            self._files_to_close_on_error.append(file)  # type: ignore[arg-type]
            self._current_part.file = UploadFile(
                file=file, size=0,
                filename=_user_safe_decode(options[b"filename"], self._charset),
                headers=Headers(raw=self._current_part.item_headers),
            )
        else:
            self._current_fields += 1
            if self._current_fields > self.max_fields:
                raise MultiPartException("too many multipart fields")
            self._current_part.file = None

    def on_part_data(self, data, start, end):
        if self._current_part.file is not None:
            # Check before queuing ANY writes, across all files in the batch.
            self._file_bytes += end - start
            if self._file_bytes > self._file_cap:
                raise UploadMemoryLimit()
        super().on_part_data(data, start, end)

    def on_end(self):
        self.finished = True


UPLOAD_BUSY_MESSAGE = ("BALM is taking in other uploads right now. Nothing was saved. "
                       "Wait a minute and try again.")


def _declared_length(request) -> int | None:
    """The request's Content-Length as a number, or None when it has none
    (or one that is not a plain count, which then reserves the whole allowance)."""
    raw = request.headers.get("content-length")
    if raw is None or not raw.strip().isdigit():
        return None
    return int(raw.strip())


async def _parse_uploads(request, settings) -> UploadBatch:
    if not request.headers.get("content-type", "").lower().startswith("multipart/form-data"):
        raise BadRequest("multipart data required")
    cap = settings.upload_max_mb * 1024 * 1024
    limit = cap + JSON_MAX_BYTES
    wire_size = 0
    # ERRATA E38: reserve what the request says it will send; the body is held
    # to that (a body longer than its Content-Length is refused).
    declared = _declared_length(request)
    if declared is not None and declared > limit:
        raise TooLarge("multipart body exceeds upload limit")
    reserve = limit if declared is None else declared
    try:
        lease = await UPLOAD_ADMISSION.acquire_wait(reserve)
    except UploadBusy:
        raise ApiError("upload_busy", 503, UPLOAD_BUSY_MESSAGE) from None
    parser = None
    transferred = False

    async def bounded_stream():
        nonlocal wire_size
        async for chunk in request.stream():
            wire_size += len(chunk)
            if wire_size > reserve:
                raise TooLarge("multipart body exceeds upload limit")
            # Bound python-multipart's pending-write copies even when the ASGI
            # server delivers one large frame. Checkpoint for cancellation and
            # fairness: in-memory UploadFile.write otherwise never suspends.
            for start in range(0, len(chunk), 64 * 1024):
                yield chunk[start:start + 64 * 1024]
                await checkpoint()

    try:
        parser = _UploadParser(request.headers, bounded_stream(), file_cap=cap,
                               max_files=100, max_fields=100, max_part_size=JSON_MAX_BYTES)
        form = await parser.parse()
        # A truncated stream may finalize without on_end; accepting its
        # completed prefix would silently accept a partial batch.
        if not parser.finished:
            raise BadRequest("incomplete multipart data")
        files = []
        total = 0
        for name, value in form.multi_items():
            if isinstance(value, UploadFile):
                data = await value.read(cap - total + 1)
                total += len(data)
                if total > cap:
                    raise TooLarge("upload exceeds configured limit")
                files.append(Upload(name, value.filename or "", value.content_type or "", data))
        batch = UploadBatch(files, lease)
        transferred = True
        return batch
    except UploadMemoryLimit:
        raise TooLarge("upload exceeds configured limit") from None
    except MultiPartException:
        raise BadRequest("invalid multipart data") from None
    finally:
        # FormData contains only completed parts. Close the parser's complete
        # inventory, including rejected/unfinished parts, on every exit. These
        # memory-only closes cannot suspend or be interrupted by cancellation.
        if parser is not None:
            for file in parser._files_to_close_on_error:
                file.close()
        if not transferred:
            lease.release()


class _RCProxy:
    """Duck-typed rc for consent.require(rc, scope)."""

    def __init__(self, user_id: str):
        self.user = User(user_id, "", "", "member")


class ConsentControl:
    """rc.consent — thin per-user wrapper over balm.core.consent."""

    def __init__(self, user_id: str):
        self._uid = user_id

    def require(self, scope: str) -> None:
        consent_mod.require(_RCProxy(self._uid), scope)

    def allowed(self, scope: str) -> bool:
        return consent_mod.is_allowed(self._uid, scope)

    def get_all(self) -> dict:
        return consent_mod.get_all(self._uid)

    def set(self, scope: str, allowed: bool) -> None:
        consent_mod.set_consent(self._uid, scope, allowed, actor_id=self._uid)


class JobsFacade:
    def __init__(self, app):
        self._app = app

    def submit(self, kind: str, user_id: str, payload: dict) -> str:
        return jobs_mod.submit(kind, user_id, payload)

    def get(self, job_id: str, user_id: str):
        return jobs_mod.get(job_id, user_id)


class RequestContext:
    """Everything a sync handler needs (CONTRACT §4)."""

    def __init__(self, request, *, settings: Settings, app, user: User | None = None,
                 files: list[Upload] | None = None, body: bytes = b"",
                 tz: str | None = None):
        self.request = request
        self.settings = settings
        self.app = app
        self._user = user
        self._files = files or []
        self._body = body
        self._ukey = None
        self._cookies: list[tuple] = []
        # `tz` lets a context built without a request (home tile summaries)
        # carry the caller's zone; otherwise it is read from the request.
        self._tz = clean_tz(tz) if tz is not None else None

    # ---- identity / services
    @property
    def user(self) -> User:
        if self._user is None:
            raise AuthRequired()
        return self._user

    @property
    def ukey(self):
        if self._ukey is None:
            self._ukey = crypto_mod.keyring.for_user(self.user.id)
        return self._ukey

    @property
    def db(self):
        return db_mod.get_db()

    @property
    def blobs(self) -> blobs_mod.BlobStore:
        return self.app.state.blobs

    @property
    def ai(self):
        return self.app.state.ai

    @property
    def lit(self):
        return self.app.state.lit

    @property
    def jobs(self) -> JobsFacade:
        return JobsFacade(self.app)

    @property
    def timeline(self):
        return timeline_mod

    @property
    def consent(self) -> ConsentControl:
        return ConsentControl(self.user.id)

    def audit(self, action: str, *, target_type: str | None = None,
              target_id: str | None = None, meta: dict | None = None) -> None:
        audit_mod.record(
            self.user.id, action,
            subject_user_id=self.user.id,
            target_type=target_type, target_id=target_id, meta=meta,
            ip=self.ip,
        )

    # ---- request data
    def json(self) -> dict:
        if self.request is None:
            raise BadRequest("no request in this context")
        if not self._body:
            return {}
        try:
            parsed = json.loads(self._body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise BadRequest("invalid JSON body")
        if not isinstance(parsed, dict):
            raise BadRequest("JSON body must be an object")
        return parsed

    @property
    def query(self) -> dict:
        if self.request is None:
            return {}
        return dict(self.request.query_params)

    @property
    def path(self) -> dict:
        if self.request is None:
            return {}
        return dict(self.request.path_params)

    def files(self) -> list[Upload]:
        return list(self._files)

    @property
    def ip(self) -> str:
        if self.request is None:
            return ""
        return self.request.scope.get("balm", {}).get("client_ip", "")

    # ---- the person's day
    @property
    def tz(self) -> str:
        """The browser's IANA time zone (header X-BALM-TZ), validated; "UTC"
        when absent, unknown or malformed."""
        if self._tz is None:
            raw = None
            if self.request is not None:
                try:
                    raw = self.request.headers.get(TZ_HEADER)
                except Exception:  # noqa: BLE001 — duck-typed test requests
                    raw = None
            self._tz = clean_tz(raw)
        return self._tz

    def local_today(self) -> str:
        """Today's date (YYYY-MM-DD) where the person is; the UTC date when
        their zone is unknown."""
        return local_today(self.tz)

    # ---- cookies (applied by the endpoint adapter)
    def set_session_cookie(self, sid: str, max_age: int) -> None:
        # F-CORE-1: dev deployments get a non-__Host- cookie (see security.py)
        self._cookies.append(("set", cookie_name_for(self.settings), sid, max_age))
        for name in cookie_names_for(self.settings)[1:]:
            self._cookies.append(("del", name, None, 0))

    def delete_session_cookie(self) -> None:
        # Logout/account deletion must also clear any migration fallback.
        for name in cookie_names_for(self.settings):
            self._cookies.append(("del", name, None, 0))

    def _apply_cookies(self, response: Response) -> None:
        secure = self.settings.env != "dev"  # F-CORE-1: no Secure flag in dev
        for op, name, value, max_age in self._cookies:
            if op == "set":
                response.set_cookie(
                    name, value, max_age=max_age, secure=secure, httponly=True,
                    samesite="strict", path="/",
                )
            else:
                # Match the old host-only cookie, not the current env: __Host-
                # expiry still requires Secure + Path=/ and no Domain. Plain
                # HTTP may reject it; validate-then-fallback handles that jar.
                response.delete_cookie(name, path="/", domain=None,
                                       secure=(name == COOKIE_NAME),
                                       httponly=True, samesite="strict")


# --------------------------------------------------------------- endpoint
def _map_exception(e: Exception) -> Response:
    from starlette.requests import ClientDisconnect
    from .ai import AIUnavailable
    from .blobs import BlobNotFound
    from .consent import ConsentRequired
    from .jobs import JobNotFound

    if isinstance(e, ApiError):
        return err(e.code, e.status, e.message)
    if isinstance(e, ClientDisconnect):
        return err("client_disconnected", 400, "request disconnected before completion")
    if isinstance(e, ConsentRequired):
        return err("consent_required", 409, e.scope)
    if isinstance(e, (BlobNotFound, JobNotFound)):
        return err("not_found", 404, "not found")
    if isinstance(e, AIUnavailable):
        # ERRATA E17: a timeout says it timed out and a cut-off reply says it was
        # cut off (ai_timeout / ai_truncated); everything else stays ai_unavailable.
        from .ai import ERROR_MESSAGES
        code = getattr(e, "code", "ai_unavailable")
        if code not in ERROR_MESSAGES:
            code = "ai_unavailable"
        return err(code, 503, ERROR_MESSAGES[code])
    if isinstance(e, audit_mod.AuditMetaError):
        return err("bad_request", 400, "invalid audit metadata")
    if isinstance(e, crypto_mod.CryptoError):
        logging.getLogger("balm.error").error("request_crypto_failure")
        return err("internal", 500, "crypto failure")
    # Exception messages/tracebacks often quote clinical input, filenames,
    # SQL parameters or tokens. Never emit them, including in dev logs.
    logging.getLogger("balm.error").error("request_failed")
    return err("internal", 500, "unexpected error")


def make_endpoint(handler, *, settings: Settings, app_ref: dict, role: str,
                  upload: bool, require_auth: bool = True):
    """Build an async Starlette endpoint that runs a SYNC lane/core handler in
    the threadpool. `app_ref` is a late-bound {'app': Starlette} cell."""

    async def endpoint(request):
        app = app_ref["app"]
        balm = request.scope.setdefault("balm", {})
        user_row = balm.get("user")
        user = (
            User(user_row["id"], user_row["email"], user_row["display_name"],
                 user_row["role"])
            if user_row is not None else None
        )
        files: list[Upload] = []
        body = b""
        rc = None
        try:
            if require_auth:
                if user is None:
                    return err("auth_required", 401, "sign in")
                if not role_at_least(user.role, role):
                    return err("forbidden", 403, "insufficient role")
            availability_check = getattr(handler, "_availability_check", None)
            if callable(availability_check):
                availability_check(settings)
            if upload:
                files = await _parse_uploads(request, settings)
                balm["files"] = files
            else:
                ctype = request.headers.get("content-type", "")
                if "multipart/form-data" in ctype:
                    return err("bad_request", 400,
                               "multipart only allowed on upload routes")
                buf = bytearray()
                async for chunk in request.stream():
                    buf.extend(chunk)
                    if len(buf) > JSON_MAX_BYTES:
                        return err("too_large", 413, "JSON body exceeds 1 MB")
                body = bytes(buf)
                balm["body"] = body
            rc = RequestContext(request, settings=settings, app=app, user=user,
                                files=files, body=body)
            if isinstance(files, UploadBatch):
                response = await run_in_threadpool(files.run, handler, rc)
            else:
                response = await run_in_threadpool(handler, rc)
            if not isinstance(response, Response):
                response = ok(response)  # plain dict -> {"ok": true, "data": ...}
        except Exception as e:  # noqa: BLE001 — mapped below
            response = _map_exception(e)
        finally:
            if isinstance(files, UploadBatch):
                files.close()
        if isinstance(response, Response) and rc is not None and rc._cookies:
            rc._apply_cookies(response)
        return response

    return endpoint


# ------------------------------------------------------------- HTML shell
_PLACEHOLDER_APP = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>BALM</title><link rel="stylesheet" href="/static/kit/balm.css"></head>
<body class="page"><main class="card"><div class="card-body">
<h1 class="card-head">BALM</h1><p class="muted">Shell not installed yet.</p>
</div></main><script type="module" src="/static/shell/home.js"></script></body></html>"""

_PLACEHOLDER_LOGIN = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>BALM — sign in</title><link rel="stylesheet" href="/static/kit/balm.css"></head>
<body class="page"><main class="card"><div class="card-body">
<h1 class="card-head">BALM</h1><p class="muted">Sign-in shell not installed yet.</p>
</div></main><script type="module" src="/static/shell/login.js"></script></body></html>"""


def _revalidated(response: Response, scope) -> Response:
    """`Cache-Control: no-cache` on a file response: the browser may keep its
    copy but must ask before using it, and the ETag / Last-Modified validators
    FileResponse already sets answer 304 when nothing changed. Without it
    browsers guess a freshness lifetime from Last-Modified and keep running
    the previous release's JS and CSS after a deploy."""
    response.headers["Cache-Control"] = "no-cache"
    if scope.get("method") in ("GET", "HEAD") and response.status_code == 200:
        if _CONDITIONAL.is_not_modified(response.headers, Headers(scope=scope)):
            return NotModifiedResponse(response.headers)
    return response


# Starlette's If-None-Match / If-Modified-Since comparison, reused for the
# shell pages (which are not served through the /static mount).
_CONDITIONAL = StaticFiles(directory=None, check_dir=False)


class RevalidatedStaticFiles(StaticFiles):
    """/static: every file is revalidated on use (see _revalidated)."""

    def file_response(self, full_path, stat_result, scope, status_code=200):
        return _revalidated(
            FileResponse(full_path, status_code=status_code, stat_result=stat_result),
            scope)


def _serve_shell(name: str, placeholder: str):
    async def endpoint(request):
        p = STATIC_DIR / "shell" / name
        try:
            st = os.stat(p)
        except OSError:
            st = None
        if st is not None and stat.S_ISREG(st.st_mode):
            # stat_result up front: FileResponse only sets its validators
            # (ETag, Last-Modified) at construction when it is given one.
            return _revalidated(FileResponse(p, stat_result=st), request.scope)
        return HTMLResponse(placeholder, headers={"Cache-Control": "no-cache"})

    return endpoint


def _root_redirect(request):
    sess = request.scope.get("balm", {}).get("session")
    return RedirectResponse("/home" if sess is not None else "/login", status_code=302)


# A wrong or outdated address typed into the browser: plain words and a way
# back, in the sign-in page's look. No inline script or style (CSP); "/" sends
# a signed-in person to their home and anyone else to sign-in.
_NOT_FOUND_PAGE = """<!doctype html>
<html lang="en" data-theme="system"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>BALM — Page not found</title>
<link rel="stylesheet" href="/static/kit/v4.css">
<link rel="stylesheet" href="/static/kit/balm.css">
<link rel="icon" href="/static/kit/mark.svg" type="image/svg+xml"></head>
<body><main class="login-wrap"><div class="login-card">
<div class="login-brand"><img class="mark" src="/static/kit/mark.svg" alt="" width="30" height="30"><span class="word">BALM</span></div>
<h1>We could not find that page</h1>
<p class="login-alt muted">The address may be mistyped, or the page may have moved. Nothing has happened to your records.</p>
<a class="btn btn-primary" href="/">Go to your home page</a>
</div></main></body></html>"""


async def _http_exception(request, exc):
    path = request.scope.get("path", "")
    if path == "/api" or path.startswith("/api/"):
        code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "bad_request")
        message = "not found" if exc.status_code == 404 else "request rejected"
        return err(code, exc.status_code, message)
    if (exc.status_code == 404 and request.scope.get("method") in ("GET", "HEAD")
            and not path.startswith("/static/")
            and "text/html" in request.headers.get("accept", "")):
        return HTMLResponse(_NOT_FOUND_PAGE, status_code=404,
                            headers={"Cache-Control": "no-store"})
    return Response("Not Found" if exc.status_code == 404 else "Request rejected",
                    status_code=exc.status_code, media_type="text/plain")


# ---------------------------------------------------------------- factory
def create_app(settings: Settings, lanes=None) -> Starlette:
    settings.validate_for_start()
    Path(settings.data_dir).mkdir(parents=True, exist_ok=True)
    # crypto FIRST: the at-rest migrations (core v3, QC-4/QC-5/QL-3) seal
    # pre-fix rows under the master key while they run.
    crypto_mod.configure(settings.master_key_file)
    db_mod.open(str(Path(settings.data_dir) / "balm.db"))
    audit_mod.configure(settings.data_dir)
    ai_mod.configure(settings)

    if lanes is None:
        from balm import lanes as lanes_pkg

        lanes = lanes_pkg.load_lanes()
    lanes = list(lanes)

    from . import admin as admin_mod
    from . import auth as auth_mod
    from . import home as home_mod
    from . import onboard_flow as onboard_mod

    app_ref: dict = {"app": None}
    starlette_routes = []

    def add(route: Route):
        starlette_routes.append(
            SRoute(
                route.path,
                make_endpoint(route.handler, settings=settings, app_ref=app_ref,
                              role=route.role, upload=route.upload,
                              require_auth=route.auth),
                methods=[route.method],
            )
        )

    for r in auth_mod.build_routes():
        add(r)
    for r in admin_mod.build_routes():
        add(r)
    for r in home_mod.build_routes():
        add(r)
    # LIT-TEAM-A: session-authenticated /api/lit/team-chat* only.
    from .lit_team import build_routes as lit_team_routes
    for r in lit_team_routes():
        add(r)
    # ONB-FLOW: /api/onboard/* (spine state machine + sibling onboarding
    # lanes' build_routes(), namespace-guarded in balm/core/onboard_flow.py)
    for r in onboard_mod.build_routes():
        add(r)

    for lane in lanes:
        if lane.migrations:
            db_mod.register_migrations(lane.id, lane.migrations)

    # lane routes (Starlette copies the routes list at construction, so every
    # route is added before the app is built)
    for lane in lanes:
        for r in lane.routes:
            add(Route(r.method, "/api/" + lane.id + "/" + r.path.lstrip("/"),
                      r.handler, role=r.role, upload=r.upload))

    starlette_routes.append(SRoute("/", _root_redirect, methods=["GET"]))
    starlette_routes.append(SRoute("/onboard", _serve_shell("app.html", _PLACEHOLDER_APP), methods=["GET"]))
    starlette_routes.append(
        SRoute("/home", _serve_shell("app.html", _PLACEHOLDER_APP), methods=["GET"])
    )
    # F-ORCH-3 / QG-R13: /admin serves the app shell on direct load too
    # (role enforcement stays on /api/admin/* server-side; the shell's
    # client router renders the admin console).
    starlette_routes.append(
        SRoute("/admin", _serve_shell("app.html", _PLACEHOLDER_APP), methods=["GET"])
    )
    starlette_routes.append(
        SRoute("/app/{lane_id}", _serve_shell("app.html", _PLACEHOLDER_APP),
               methods=["GET"])
    )
    starlette_routes.append(
        SRoute("/login", _serve_shell("login.html", _PLACEHOLDER_LOGIN),
               methods=["GET"])
    )
    starlette_routes.append(
        SRoute("/invite/{token}", _serve_shell("login.html", _PLACEHOLDER_LOGIN),
               methods=["GET"])
    )
    # The password-reset page (a link from an administrator or the operator).
    starlette_routes.append(
        SRoute("/reset/{token}", _serve_shell("reset.html", _PLACEHOLDER_LOGIN),
               methods=["GET"])
    )
    starlette_routes.append(
        Mount("/static", app=RevalidatedStaticFiles(directory=str(STATIC_DIR),
                                                    check_dir=False))
    )

    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def lifespan(_app):
        db_mod.run_migrations()
        # A pre-v9 migration run has no retirement queue. Once v9 is
        # registered as applied, a missing table is an error, not an empty queue.
        if db_mod.get_db().execute(
            "SELECT 1 FROM schema_migrations WHERE prefix='' AND version=9"
        ).fetchone():
            _app.state.blobs.sweep_retired()
        # A card this server has not had before goes on saved homes and into
        # a saved offering, once (balm.core.home.admit_new_cards).
        home_mod.admit_new_cards_at_startup(app_ref["app"])
        for lane in lanes:
            if lane.on_startup:
                lane.on_startup()
        # Data-at-rest backfills must complete before queued work can read
        # legacy rows. A failed startup hook must not leave workers running.
        jobs_mod.start(app_ref["app"])
        yield
        jobs_mod.stop()

    app = Starlette(routes=starlette_routes, lifespan=lifespan,
                    exception_handlers={HTTPException: _http_exception})
    app_ref["app"] = app
    app.state.settings = settings
    if settings.conversations_config:
        from balm.lanes.interview.appointments import configure
        app.state.appointments = configure(settings)
    app.state.ai = ai_mod.AIClient(settings)
    app.state.lit = ai_mod.LitClient(settings)
    app.state.blobs = blobs_mod.BlobStore(str(settings.data_dir))
    app.state.lanes = lanes
    app.state.lane_jobs = {k: h for lane in lanes for k, h in lane.jobs.items()}

    jobs_mod.register("account.export", auth_mod.export_job_handler)

    app.add_middleware(SecurityMiddleware, settings=settings)
    return app
