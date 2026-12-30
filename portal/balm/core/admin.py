"""balm.core.admin — admin API (CONTRACT §5). All routes require role=admin.

What an administrator can do to somebody else's account from the web, and what
not (review finding H1, 2026-11-10):

- change the role, disable or enable the account, sign every device out;
- issue a password-reset link. The administrator is shown that link, so it is
  useless by itself: finishing the reset needs the account's own authenticator
  code or one of its recovery codes (balm.core.auth, "password reset").
- NOT reset somebody's authenticator. A lost authenticator is replaced by its
  owner with a recovery code; when everything is lost the operator recovers
  the account on the host (deploy/account_tool.py).

Every one of these is written to the audit trail with the AFFECTED account as
subject and the administrator as actor (`_audit_on`), so the person finds it,
with the administrator's name, in their own access history. A change and its
audit entry are one transaction (ERRATA E41): when the entry cannot be
written (E33.9: its mirror line fails), the change is not made either.
"""
from __future__ import annotations

import shutil
import sqlite3

from . import ai as ai_mod
from . import audit, db, sessions
from .auth import (
    create_invite,
    issue_reset_link,
    list_invites,
    revoke_invite,
    user_by_id,
)
from .lanes import Route
from .web import BadRequest, NotFoundE, RequestContext, err, ok

DEFAULT_CARD_ORDER = ["imaging", "labs", "genomics", "swarm", "timeline"]


def _require_admin(rc: RequestContext) -> None:
    if rc.user is None or rc.user.role != "admin":
        raise NotFoundE("not found")  # do not reveal admin surface


def _audit_on(rc: RequestContext, action: str, user_id: str, meta: dict | None = None) -> None:
    """An administrator's action on somebody's account: the account is the
    subject, the administrator the actor."""
    audit.record(rc.user.id, action, subject_user_id=user_id, target_type="user",
                 target_id=user_id, meta=meta, ip=rc.ip)


def _deleted(user_id: str) -> bool:
    """A deleted account keeps a scrubbed row; it must never come back."""
    return db.get_db().execute(
        "SELECT 1 FROM user_shredded WHERE user_id=?", (user_id,)).fetchone() is not None


def h_users(rc: RequestContext):
    """`deleted`: the scrubbed row a deleted account leaves behind. The page
    offers nothing for it; it cannot be enabled or given a role."""
    con = db.get_db()
    rows = con.execute(
        "SELECT u.id, u.email, u.display_name, u.role, u.disabled, u.created,"
        " EXISTS(SELECT 1 FROM user_shredded s WHERE s.user_id=u.id) AS deleted"
        " FROM users u ORDER BY u.created"
    ).fetchall()
    return ok({"users": [
        {"id": r["id"], "email": r["email"], "display_name": r["display_name"],
         "role": r["role"], "disabled": bool(r["disabled"]), "deleted": bool(r["deleted"]),
         "created": r["created"]}
        for r in rows
    ]})


def h_set_role(rc: RequestContext):
    uid = rc.path.get("user_id", "")
    body = rc.json()
    role = body.get("role", "")
    if role not in ("member", "clinician", "admin"):
        raise BadRequest("role must be member|clinician|admin")
    if user_by_id(uid) is None or _deleted(uid):
        raise NotFoundE("user")
    con = db.get_db()
    with db.tx(con):
        con.execute("UPDATE users SET role=? WHERE id=?", (role, uid))
        _audit_on(rc, "admin.set_role", uid, {"role": role})
    return ok({"id": uid, "role": role})


def h_disable(rc: RequestContext):
    uid = rc.path.get("user_id", "")
    if user_by_id(uid) is None:
        raise NotFoundE("user")
    con = db.get_db()
    with db.tx(con):
        con.execute("UPDATE users SET disabled=1 WHERE id=?", (uid,))
        sessions.revoke_for_user(uid)
        _audit_on(rc, "admin.disable_user", uid)
    return ok({"id": uid, "disabled": True})


def h_enable(rc: RequestContext):
    uid = rc.path.get("user_id", "")
    if user_by_id(uid) is None or _deleted(uid):
        raise NotFoundE("user")
    con = db.get_db()
    with db.tx(con):
        con.execute("UPDATE users SET disabled=0 WHERE id=?", (uid,))
        _audit_on(rc, "admin.enable_user", uid)
    return ok({"id": uid, "disabled": False})


def h_revoke_sessions(rc: RequestContext):
    uid = rc.path.get("user_id", "")
    if user_by_id(uid) is None:
        raise NotFoundE("user")
    with db.tx():
        n = sessions.revoke_for_user(uid)
        _audit_on(rc, "admin.revoke_sessions", uid, {"count": n})
    return ok({"id": uid, "revoked": n})


def h_reset_link(rc: RequestContext):
    """A one-time link (24 h) for the person to choose a new password. It is
    shown to the administrator, so it only works together with the account's
    authenticator code or a recovery code; an account that has neither is
    refused here (400) and needs the operator."""
    uid = rc.path.get("user_id", "")
    with db.tx():
        token = issue_reset_link(uid)
        _audit_on(rc, "admin.reset_link", uid)
    return ok({"link": f"{rc.settings.public_origin}/reset/{token}",
               "expires_in_h": 24, "needs_second_factor": True})


def h_invites_list(rc: RequestContext):
    return ok({"invites": list_invites()})


def h_invite_create(rc: RequestContext):
    body = rc.json()
    email = str(body.get("email", ""))
    role = str(body.get("role", "member"))
    display_name = body.get("display_name")
    out = create_invite(rc, email, role, display_name)
    # the token is shown ONCE, in this response
    return ok({"email": out["email"], "role": out["role"], "link": out["link"]})


def h_invite_revoke(rc: RequestContext):
    iid = rc.path.get("invite_id", "")
    with db.tx():
        revoke_invite(iid)
        rc.audit("admin.invite_revoke", target_type="invite", target_id=iid)
    return ok({"revoked": iid})


def h_audit_verify(rc: RequestContext):
    res = audit.verify_chain()
    rc.audit("admin.audit_verify", meta={"ok": res.ok, "checked": res.checked})
    return ok({"ok": res.ok, "checked": res.checked,
               "first_bad_seq": res.first_bad_seq})


def h_cards_get(rc: RequestContext):
    """`offered`: what the server offers now. `installed`: every card kind
    this server has, so the admin page lists them from here and a card added
    later is on the sheet without the page being changed. A card left out of
    a saved offering was on that sheet: leaving it out is the admin's choice."""
    from .home import get_offered, valid_kinds

    return ok({"offered": get_offered(rc.app), "installed": valid_kinds(rc.app)})


def h_cards_put(rc: RequestContext):
    from .home import set_offered, valid_kinds

    body = rc.json()
    offered = body.get("offered")
    if not isinstance(offered, list) or not offered:
        raise BadRequest("offered must be a non-empty list")
    known = valid_kinds(rc.app)
    for k in offered:
        if k not in known:
            raise BadRequest(f"unknown card kind {k!r}")
    with db.tx():
        set_offered(rc.app, offered)
        rc.audit("admin.cards_offer", meta={"count": len(offered)})
    return ok({"offered": offered})


def _reach(base: str, path: str) -> str:
    """Probe `base + path` with GET through the egress choke point, 2 s
    timeout (ERRATA E9): gate -> /health/liveliness, litsearch -> /health."""
    if not base:
        return "unset"
    try:
        ai_mod._http_get(base.rstrip("/") + path, timeout=2.0, parse_json=False)
        return "ok"
    except ai_mod.EgressRefused:
        return "refused"
    except ai_mod.AIUnavailable:
        return "down"


def h_health(rc: RequestContext):
    health: dict = {}
    con = db.get_db()
    try:
        con.execute("SELECT 1").fetchone()
        health["db"] = "ok"
    except sqlite3.Error:
        health["db"] = "error"
    try:
        usage = shutil.disk_usage(rc.settings.data_dir)
        health["disk_free_mb"] = int(usage.free // (1024 * 1024))
    except OSError:
        health["disk_free_mb"] = -1
    health["gate"] = _reach(rc.settings.ai_base, "/health/liveliness")
    health["litsearch"] = _reach(rc.settings.lit_base, "/health")
    # Record text that leaves this machine unencrypted is said in words.
    warnings = rc.settings.transport_warnings()
    health["transport"] = {"encrypted": not warnings, "warnings": warnings,
                           "https_required": bool(rc.settings.require_https_egress)}
    anchor = {"mode": rc.settings.anchor_mode}
    try:
        row = con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE"
            " 'anchor%' ORDER BY name LIMIT 1"
        ).fetchone()
        if row is not None:
            latest = con.execute(
                f"SELECT * FROM {row['name']} ORDER BY rowid DESC LIMIT 1"
            ).fetchone()
            anchor["table"] = row["name"]
            if latest is not None:
                keys = latest.keys()
                # to_seq: the newest audit entry the anchor reaches (the
                # page reads "Last anchor #<id> → seq <to_seq>"); the
                # anchor table names its root root_hex (ERRATA E41)
                anchor["latest"] = {
                    k: latest[k] for k in keys if k in ("id", "root", "root_hex", "to_seq",
                                                        "created", "status", "txid", "height")
                }
        else:
            anchor["table"] = None
    except sqlite3.Error:
        anchor["table"] = "error"
    health["anchor"] = anchor
    from . import jobs
    from .upload_sink import UPLOAD_ADMISSION
    def observed(callback):
        try:
            return callback()
        except Exception:
            return {"source_status": "unknown", "observed_at": db.now_iso()}
    health["operations"] = {
        "observed_at": db.now_iso(),
        "jobs": observed(jobs.operational_snapshot),
        "uploads": observed(UPLOAD_ADMISSION.snapshot),
        # Connectivity/catalog metadata is not proof of a loaded/working model.
        "model_readiness": {"source_status": "not_attempted"},
    }
    return ok({"health": health})


def build_routes() -> list[Route]:
    return [
        Route("GET", "/api/admin/users", h_users, role="admin"),
        Route("PUT", "/api/admin/users/{user_id}/role", h_set_role, role="admin"),
        Route("POST", "/api/admin/users/{user_id}/disable", h_disable, role="admin"),
        Route("POST", "/api/admin/users/{user_id}/enable", h_enable, role="admin"),
        Route("POST", "/api/admin/users/{user_id}/revoke-sessions", h_revoke_sessions, role="admin"),
        Route("POST", "/api/admin/users/{user_id}/reset-link", h_reset_link, role="admin"),
        Route("GET", "/api/admin/invites", h_invites_list, role="admin"),
        Route("POST", "/api/admin/invites", h_invite_create, role="admin"),
        Route("DELETE", "/api/admin/invites/{invite_id}", h_invite_revoke, role="admin"),
        Route("GET", "/api/admin/audit/verify", h_audit_verify, role="admin"),
        Route("GET", "/api/admin/cards", h_cards_get, role="admin"),
        Route("PUT", "/api/admin/cards", h_cards_put, role="admin"),
        Route("GET", "/api/admin/health", h_health, role="admin"),
    ]
