"""Consent scopes: require, allows/revokes, versioning (§3)."""
from __future__ import annotations

import pytest

from balm.core import audit, consent
from balm.core.consent import ConsentRequired
from balm.core.web import _RCProxy  # duck-typed rc
from core_conftest import mkuser


class RC:
    def __init__(self, uid):
        self.user = type("U", (), {"id": uid})()


def test_require_raises_when_not_allowed(core):
    uid = mkuser()
    rc = RC(uid)
    with pytest.raises(ConsentRequired) as ei:
        consent.require(rc, "swarm")
    assert ei.value.scope == "swarm"


def test_allow_then_require_passes_then_revoke(core):
    uid = mkuser()
    consent.set_consent(uid, "swarm", True, actor_id=uid)
    consent.require(RC(uid), "swarm")
    consent.set_consent(uid, "swarm", False, actor_id=uid)
    with pytest.raises(ConsentRequired):
        consent.require(RC(uid), "swarm")


def test_store_default_allowed_others_not(core):
    uid = mkuser()
    consent.set_defaults_for_user(uid)
    all_c = consent.get_all(uid)
    assert all_c["store"] is True
    assert all_c["ai_processing"] is False
    assert all_c["literature"] is False
    assert all_c["swarm"] is False
    assert all_c["share_clinician"] is False


def test_allow_revoke_audited_and_versioned(core):
    uid = mkuser()
    consent.set_consent(uid, "literature", True, actor_id=uid)
    consent.set_consent(uid, "literature", False, actor_id=uid)
    consent.set_consent(uid, "literature", True, actor_id=uid)
    events = consent.events_for(uid)
    lit = [e for e in events if e["scope"] == "literature"]
    assert [e["allowed"] for e in lit] == [True, False, True]  # versioned
    con = audit.db.get_db()
    actions = [
        r["action"]
        for r in con.execute(
            "SELECT action FROM audit_log WHERE action LIKE 'consent.%'"
        )
    ]
    assert "consent.allow" in actions and "consent.revoke" in actions


def test_unknown_scope_rejected(core):
    uid = mkuser()
    with pytest.raises(ValueError):
        consent.set_consent(uid, "definitely_not_a_scope", True)
    with pytest.raises(ValueError):
        consent.is_allowed(uid, "nope")


def test_rc_consent_control_wrapper(core):
    from balm.core.web import ConsentControl

    uid = mkuser()
    cc = ConsentControl(uid)
    assert cc.allowed("store") is False  # no defaults applied for raw user
    cc.set("ai_processing", True)
    assert cc.allowed("ai_processing") is True
    with pytest.raises(ConsentRequired):
        cc.require("swarm")


def test_rc_proxy_shape():
    p = _RCProxy("u_x")
    assert p.user.id == "u_x"
