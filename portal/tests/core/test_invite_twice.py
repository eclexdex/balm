"""A second invite to one address, or an invite for an address that has an
account, is refused before anything is used up (ERRATA E37).

It used to fail with a 500 after the invite was marked used, and the
password just chosen was lost. All addresses here are invented."""
from __future__ import annotations

import pytest

from balm.core import db
from balm.testing import make_harness

PW = "Synthetic-Garden-4471"


@pytest.fixture
def h():
    harness = make_harness()
    yield harness
    harness.close()


def anon(h, method, path, *, json=None):
    kw = {"json": json} if method != "get" else {}
    return getattr(h.client, method)(path, headers={"Origin": h.settings.public_origin}, **kw)


def invite(admin, email):
    r = admin.post("/api/admin/invites", json={"email": email, "role": "member"})
    assert r.status_code == 200, r.text
    return r.json()["data"]["link"].rsplit("/", 1)[1]


def accept(h, token):
    return anon(h, "post", "/api/auth/invite/accept", json={"token": token, "password": PW})


def test_a_second_invite_to_one_address_is_withdrawn_when_the_first_is_used(h):
    admin = h.admin()
    t1 = invite(admin, "member.one@example.test")
    t2 = invite(admin, "member.one@example.test")  # the admin sent it again
    assert accept(h, t1).status_code == 200
    # the other link now says why it cannot be used, before the form and on submit
    peek = anon(h, "get", f"/api/auth/invite/{t2}")
    assert peek.status_code == 404 and peek.json()["error"]["rule"] == "invite_revoked"
    r = accept(h, t2)
    assert r.status_code == 400 and r.json()["error"]["rule"] == "invite_revoked"
    assert db.get_db().execute("SELECT COUNT(*) FROM users WHERE email=?",
                               ("member.one@example.test",)).fetchone()[0] == 1


def test_an_invite_for_an_address_with_an_account_is_refused_and_nothing_is_used_up(h):
    admin = h.admin()
    assert accept(h, invite(admin, "member.two@example.test")).status_code == 200
    r = admin.post("/api/admin/invites", json={"email": " Member.Two@Example.TEST ", "role": "member"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "account_exists"
    # an invite made before the account existed (an older one) is refused without a 500
    con = db.get_db()
    with db.tx(con):
        con.execute("UPDATE invites SET used=0, revoked=0 WHERE email=?", ("member.two@example.test",))
    tok = None
    row = con.execute("SELECT id FROM invites WHERE email=?", ("member.two@example.test",)).fetchone()
    assert row is not None
    # make a fresh usable link for that address straight in the table
    import hashlib
    import secrets
    tok = secrets.token_urlsafe(32)
    with db.tx(con):
        con.execute("UPDATE invites SET token_hash=? WHERE id=?",
                    (hashlib.sha256(tok.encode()).hexdigest(), row["id"]))
    peek = anon(h, "get", f"/api/auth/invite/{tok}")
    assert peek.status_code == 404 and peek.json()["error"]["rule"] == "account_exists"
    r = accept(h, tok)
    assert r.status_code == 400 and r.json()["error"]["rule"] == "account_exists"
    assert con.execute("SELECT used FROM invites WHERE id=?", (row["id"],)).fetchone()["used"] == 0
