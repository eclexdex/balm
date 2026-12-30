"""balm.core.onboard_flow — first-login onboarding state machine (ONB-FLOW).

The server owns the truth: ``users.onboarding_state`` (core migration v4 in
balm/core/db.py). New accounts start at ``art``; accounts that existed when v4
ran were backfilled to ``done`` (existing users are not onboards).

    art -> consult -> tune -> done        (linear; ``done`` is terminal)

Clients move forward one step at a time (``advance``) or skip the remainder
(``skip`` -> done). Nothing moves backwards and nothing ever leaves ``done``.
Only admin|member accounts walk it: clinician (care-team) logins report
``done`` because the consult/tuning is about the user's own records.

Each stage is made of screens (``STEPS``), so a person who leaves comes back
to the screen they were on:

    art:     welcome
    consult: consent -> questions       (questions ends with "keep what you typed")
    tune:    record  -> setup

The stage stays in ``users.onboarding_state``. The screen inside the stage,
and what the person has typed so far, live in ``onboard_flow_progress`` (one
row per user: a plain step name and one value sealed under the user's key).
The row is deleted in the same transaction that moves the account to
``done``, and with the account. A stored step that does not belong to the
current stage reads as that stage's first step.

HTTP (mounted by balm.core.web.create_app; session + CSRF + Origin like every
core write):
    GET  /api/onboard/state    -> {state, next, skippable, steps, step,
                               step_next, step_prev, flow}
    POST /api/onboard/step     {"to": "<step>"} -> the state payload +
                               {changed}; one screen forward or back inside
                               the current stage; to == current is a no-op;
                               anything else -> 409 invalid_transition
    POST /api/onboard/advance  {"to": "<state>"} -> {state, next, skippable,
                               steps, changed}; to == current is a retry-safe
                               no-op (changed false, no audit); any other
                               target that is not the next step -> 409
                               invalid_transition (error.state = current)
    POST /api/onboard/skip     -> {..., state: "done", changed}

Every real change writes ONE audit event in the same transaction as the
UPDATE: ``onboard.advance`` meta {from, to} / ``onboard.skip`` meta {from} /
``onboard.step`` meta {stage, from, to}.

Sibling onboarding lanes (ONB-VOICE balm.core.onboard_voice, ONB-TUNE
balm.core.onboard_tune) expose ``build_routes() -> list[Route]`` with full
paths under /api/onboard/; ``build_routes()`` here mounts them (see
``SIBLING_MODULES``). A sibling that is absent is skipped; one that fails to
import or offers an unsafe route is dropped with a loud stderr line — it can
never take the platform (or the spine's own routes) down.
"""
from __future__ import annotations

import importlib
import sys
import threading

from starlette.responses import JSONResponse

from . import audit, crypto, db
from .lanes import Route
from .web import ApiError, BadRequest, NotFoundE, RequestContext, ok

STATES: tuple[str, ...] = ("art", "consult", "tune", "done")
FIRST = STATES[0]
DONE = STATES[-1]
NEXT: dict[str, str] = {s: STATES[i + 1] for i, s in enumerate(STATES[:-1])}
ONBOARD_ROLES = frozenset({"admin", "member"})

# The screens inside each stage, in order. ``done`` has none.
STEPS: dict[str, tuple[str, ...]] = {
    "art": ("welcome",),
    "consult": ("consent", "questions"),
    "tune": ("record", "setup"),
    "done": (),
}
ALL_STEPS: frozenset[str] = frozenset(x for seq in STEPS.values() for x in seq)

# Saved progress. Plaintext: the user id, a step name from ALL_STEPS and a
# timestamp. Everything the person typed is in data_enc, sealed under their key.
PREFIX = "onboard_flow"
PROGRESS_TABLE = "onboard_flow_progress"
MIGRATIONS: list[tuple[int, object]] = [
    (1, """
CREATE TABLE onboard_flow_progress(
  user_id TEXT PRIMARY KEY,
  step TEXT NOT NULL DEFAULT '',
  data_enc BLOB,
  updated TEXT NOT NULL)"""),
]
_SCHEMA_LOCK = threading.Lock()

NAMESPACE = "/api/onboard/"
SIBLING_MODULES: tuple[str, ...] = ("balm.core.onboard_voice", "balm.core.onboard_tune")
# filled by build_routes(): {module: "absent" | "mounted N" | "dropped: <why>"}
MOUNT_REPORT: dict[str, str] = {}


class InvalidTransition(ApiError):
    """409: the requested target is not the next step from the current one."""

    def __init__(self, current: str, to: str):
        super().__init__(
            "invalid_transition", 409,
            f"onboarding cannot move from {current} to {to}",
        )
        self.current = current
        self.to = to


# ------------------------------------------------------- saved progress
def _table_present(con) -> bool:
    return con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (PROGRESS_TABLE,)
    ).fetchone() is not None


def ensure_schema(con=None) -> None:
    """Create the progress table when this database lacks it (it is normally
    made at startup; this heals a database opened before the module was
    imported). Must not be called inside a transaction."""
    con = con or db.get_db()
    db.register_migrations(PREFIX, MIGRATIONS)  # idempotent
    if _table_present(con):
        return
    with _SCHEMA_LOCK:
        if not _table_present(con):
            db.run_migrations(con)


def _aad(user_id: str) -> str:
    return f"onboard_flow_progress:{user_id}"


def effective_step(state: str, stored: str | None) -> str | None:
    """The screen a person in ``state`` is on. A stored step from another
    stage (or none, or one this build does not know) is the stage's first."""
    steps = STEPS.get(state, ())
    if not steps:
        return None
    return stored if stored in steps else steps[0]


def _stored_step(con, user_id: str) -> str | None:
    if not _table_present(con):
        return None
    row = con.execute(
        f"SELECT step FROM {PROGRESS_TABLE} WHERE user_id=?", (user_id,)).fetchone()
    return row["step"] if row is not None else None


def load_data(user_id: str, ukey, con=None) -> dict:
    """What onboarding has saved for this person ({} when nothing, or when
    the value cannot be opened: saved progress is a convenience, never a
    reason to fail a request)."""
    con = con or db.get_db()
    if not _table_present(con):
        return {}
    row = con.execute(
        f"SELECT data_enc FROM {PROGRESS_TABLE} WHERE user_id=?", (user_id,)).fetchone()
    if row is None or row["data_enc"] is None:
        return {}
    try:
        data = ukey.open_json(row["data_enc"], _aad(user_id))
    except (ValueError, crypto.CryptoError):
        return {}
    return data if isinstance(data, dict) else {}


def save_data(user_id: str, ukey, data: dict, con=None) -> None:
    """Seal ``data`` as this person's saved progress (the step is untouched)."""
    con = con or db.get_db()
    ensure_schema(con)
    blob = ukey.seal_json(data, _aad(user_id))
    with db.tx(con):
        crypto.require_active_user(user_id, con)
        con.execute(
            f"INSERT INTO {PROGRESS_TABLE}(user_id, step, data_enc, updated)"
            " VALUES(?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET"
            " data_enc=excluded.data_enc, updated=excluded.updated",
            (user_id, "", blob, db.now_iso()),
        )


def clear_progress(user_id: str, con=None) -> int:
    """Delete this person's saved progress. Returns the number of rows."""
    con = con or db.get_db()
    if not _table_present(con):
        return 0
    with db.tx(con):
        return con.execute(
            f"DELETE FROM {PROGRESS_TABLE} WHERE user_id=?", (user_id,)).rowcount


def on_user_delete(user_id: str) -> int:
    """Account-delete hygiene: the sealed value is unreadable once the key is
    shredded; this also removes the row (called by onboard_tune's hook)."""
    return clear_progress(user_id)


# ------------------------------------------------------------------ reads
def state_of(user_row) -> str:
    """Effective onboarding state for a users row (sqlite3.Row or dict).

    Fail-open for UX, never a security gate: a missing row, a row without the
    column, or a value this build does not know (e.g. written by a newer
    build, then rolled back) reads as ``done`` so nobody is trapped in a
    broken onboarding."""
    if user_row is None:
        return DONE
    try:
        if user_row["role"] not in ONBOARD_ROLES:
            return DONE
        value = user_row["onboarding_state"]
    except (IndexError, KeyError):
        return DONE
    return value if value in STATES else DONE


def _row(con, user_id: str):
    row = con.execute(
        "SELECT id, role, onboarding_state FROM users WHERE id=?", (user_id,)
    ).fetchone()
    if row is None:
        raise NotFoundE("user")
    return row


def get_state(user_id: str) -> str:
    """Current effective state for ``user_id`` (NotFoundE if no such user)."""
    return state_of(_row(db.get_db(), user_id))


def describe(state: str) -> dict:
    """The stage part of the GET /api/onboard/state payload for ``state``."""
    return {
        "state": state,
        "next": NEXT.get(state),
        "skippable": state != DONE,
        "steps": list(STATES),
    }


def describe_step(state: str, stored: str | None) -> dict:
    """The screen part of the payload: where the person is inside the stage."""
    steps = STEPS.get(state, ())
    step = effective_step(state, stored)
    i = steps.index(step) if step in steps else -1
    return {
        "step": step,
        "step_next": steps[i + 1] if 0 <= i < len(steps) - 1 else None,
        "step_prev": steps[i - 1] if i > 0 else None,
        "flow": [{"stage": s, "steps": list(STEPS[s])} for s in STATES if STEPS[s]],
    }


def describe_for(user_id: str) -> dict:
    """The full GET /api/onboard/state payload for ``user_id``."""
    con = db.get_db()
    state = state_of(_row(con, user_id))
    return {**describe(state), **describe_step(state, _stored_step(con, user_id))}


# ----------------------------------------------------------------- writes
def advance(user_id: str, to: str, *, actor_id: str | None = None,
            ip: str | None = None) -> dict:
    """Move ``user_id`` one step forward to ``to``.

    Returns describe(state) + {"changed": bool}. ``to`` equal to the current
    state is an idempotent no-op (a retried POST after a lost response).
    Raises BadRequest for an unknown state name, InvalidTransition (409) for
    any target that is not exactly the next step, NotFoundE for no user."""
    if not isinstance(to, str) or to not in STATES:
        raise BadRequest("to must be one of " + "|".join(STATES))
    con = db.get_db()
    # BEGIN IMMEDIATE: read-check-write is serialized against every other
    # writer, and the audit append joins this transaction (one change, one
    # event, atomically).
    with db.tx(con):
        current = state_of(_row(con, user_id))
        if to == current:
            changed = False
        elif NEXT.get(current) == to:
            crypto.require_active_user(user_id, con)
            con.execute(
                "UPDATE users SET onboarding_state=? WHERE id=?", (to, user_id)
            )
            if to == DONE:
                _forget(con, user_id)
            audit.record(actor_id or user_id, "onboard.advance",
                         subject_user_id=user_id,
                         meta={"from": current, "to": to}, ip=ip)
            changed = True
        else:
            raise InvalidTransition(current, to)
    return {**describe(to), "changed": changed}


def _forget(con, user_id: str) -> None:
    """Inside the transaction that ends onboarding: drop what was saved along
    the way (the answers the person did not keep go with it)."""
    if _table_present(con):
        con.execute(f"DELETE FROM {PROGRESS_TABLE} WHERE user_id=?", (user_id,))


def set_step(user_id: str, to: str, *, actor_id: str | None = None,
             ip: str | None = None) -> dict:
    """Move ``user_id`` one screen forward or back inside the current stage.

    Returns describe_for() + {"changed": bool}. ``to`` equal to the current
    screen is a no-op. Raises BadRequest for a name that is not a step,
    InvalidTransition (409) for a step of another stage or one that is not
    next to the current one, NotFoundE for no user."""
    if not isinstance(to, str) or to not in ALL_STEPS:
        raise BadRequest("to must be one of " + "|".join(sorted(ALL_STEPS)))
    con = db.get_db()
    ensure_schema(con)
    with db.tx(con):
        state = state_of(_row(con, user_id))
        steps = STEPS.get(state, ())
        current = effective_step(state, _stored_step(con, user_id))
        if to == current:
            changed = False
        elif (to in steps and current in steps
              and abs(steps.index(to) - steps.index(current)) == 1):
            crypto.require_active_user(user_id, con)
            con.execute(
                f"INSERT INTO {PROGRESS_TABLE}(user_id, step, data_enc, updated)"
                " VALUES(?,?,NULL,?) ON CONFLICT(user_id) DO UPDATE SET"
                " step=excluded.step, updated=excluded.updated",
                (user_id, to, db.now_iso()),
            )
            audit.record(actor_id or user_id, "onboard.step",
                         subject_user_id=user_id,
                         meta={"stage": state, "from": current, "to": to}, ip=ip)
            changed = True
        else:
            raise InvalidTransition(current or state, to)
        out = {**describe(state), **describe_step(state, to)}
    return {**out, "changed": changed}


def skip(user_id: str, *, actor_id: str | None = None,
         ip: str | None = None) -> dict:
    """The user chose to skip the rest: any state -> done (idempotent)."""
    con = db.get_db()
    with db.tx(con):
        current = state_of(_row(con, user_id))
        changed = current != DONE
        if changed:
            crypto.require_active_user(user_id, con)
            con.execute(
                "UPDATE users SET onboarding_state=? WHERE id=?", (DONE, user_id)
            )
            _forget(con, user_id)
            audit.record(actor_id or user_id, "onboard.skip",
                         subject_user_id=user_id, meta={"from": current}, ip=ip)
    return {**describe(DONE), "changed": changed}


# --------------------------------------------------------------- handlers
def h_state(rc: RequestContext):
    return ok(describe_for(rc.user.id))


def h_step(rc: RequestContext):
    to = rc.json().get("to")
    if not isinstance(to, str):
        raise BadRequest("to must be one of " + "|".join(sorted(ALL_STEPS)))
    try:
        return ok(set_step(rc.user.id, to, ip=rc.ip))
    except InvalidTransition as e:
        return JSONResponse(
            {"ok": False, "error": {"code": e.code, "message": e.message,
                                    "state": get_state(rc.user.id), "step": e.current}},
            status_code=e.status,
        )


def h_advance(rc: RequestContext):
    to = rc.json().get("to")
    if not isinstance(to, str):
        raise BadRequest("to must be one of " + "|".join(STATES))
    try:
        return ok(advance(rc.user.id, to, ip=rc.ip))
    except InvalidTransition as e:
        # standard error envelope + the server's current state, so a stale
        # tab can resync without a second round-trip
        return JSONResponse(
            {"ok": False, "error": {"code": e.code, "message": e.message,
                                    "state": e.current}},
            status_code=e.status,
        )


def h_skip(rc: RequestContext):
    rc.json()  # a body, if any, must still be a JSON object
    return ok(skip(rc.user.id, ip=rc.ip))


# ----------------------------------------------------------------- routes
def _own_routes() -> list[Route]:
    return [
        Route("GET", "/api/onboard/state", h_state, role="member"),
        Route("POST", "/api/onboard/advance", h_advance, role="member"),
        Route("POST", "/api/onboard/skip", h_skip, role="member"),
        Route("POST", "/api/onboard/step", h_step, role="member"),
    ]


def _drop(what: str, why: str) -> None:
    print(f"balm.onboard: DROPPING {what}: {why}", file=sys.stderr)


def _sibling_routes(taken: set[tuple[str, str]]) -> list[Route]:
    out: list[Route] = []
    for modname in SIBLING_MODULES:
        try:
            mod = importlib.import_module(modname)
        except ModuleNotFoundError as e:
            if e.name == modname:
                MOUNT_REPORT[modname] = "absent"  # sibling lane not landed
                continue
            MOUNT_REPORT[modname] = f"dropped: import failed: {e}"
            _drop(modname, f"import failed: {e}")
            continue
        except Exception as e:  # noqa: BLE001 — a sibling bug must not kill boot
            MOUNT_REPORT[modname] = f"dropped: import failed: {type(e).__name__}"
            _drop(modname, f"import failed: {type(e).__name__}: {e}")
            continue
        builder = getattr(mod, "build_routes", None)
        if not callable(builder):
            MOUNT_REPORT[modname] = "dropped: no build_routes()"
            _drop(modname, "module has no build_routes()")
            continue
        try:
            result = builder()
        except Exception as e:  # noqa: BLE001
            MOUNT_REPORT[modname] = f"dropped: build_routes failed: {type(e).__name__}"
            _drop(modname, f"build_routes() failed: {type(e).__name__}: {e}")
            continue
        if not isinstance(result, (list, tuple)):
            MOUNT_REPORT[modname] = "dropped: build_routes() did not return a list"
            _drop(modname, "build_routes() must return a list of Route")
            continue
        mounted = 0
        for r in result:
            if not isinstance(r, Route):
                _drop(f"{modname} {r!r:.60}", "not a balm.core.lanes.Route")
                continue
            what = f"{modname} {r.method} {r.path}"
            if not r.path.startswith(NAMESPACE):
                _drop(what, f"path outside {NAMESPACE}")
                continue
            if not r.auth:
                _drop(what, "onboarding routes are post-login only (auth=False)")
                continue
            key = (r.method.upper(), r.path)
            if key in taken:
                _drop(what, "collides with an already-mounted route")
                continue
            taken.add(key)
            out.append(r)
            mounted += 1
        MOUNT_REPORT[modname] = f"mounted {mounted}"
    return out


def build_routes() -> list[Route]:
    """Spine routes first (they win any collision), then sibling routes."""
    MOUNT_REPORT.clear()
    own = _own_routes()
    taken = {(r.method, r.path) for r in own}
    return own + _sibling_routes(taken)


# registered at import so startup (create_app lifespan) creates the table;
# ensure_schema() heals any later registry reset.
db.register_migrations(PREFIX, MIGRATIONS)
