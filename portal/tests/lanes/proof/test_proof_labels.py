"""Every row of the Proof log carries the server's plain name for its action:
the same words the access history on the Account page shows."""
from __future__ import annotations

from balm.core import audit as core_audit
from balm.lanes.account import engine as account_engine


def _rows(ac):
    r = ac.get("/api/proof/audit")
    assert r.status_code == 200, r.text
    return r.json()["data"]["events"]


def test_each_row_carries_the_name_the_account_page_shows(harness, member):
    uid = member.user["id"]
    core_audit.record(uid, "labs.view", subject_user_id=uid)
    core_audit.record(uid, "auth.login_ok", subject_user_id=uid)
    rows = _rows(member)
    assert {"labs.view", "auth.login_ok"} <= {e["action"] for e in rows}
    for e in rows:
        assert e["label"] == account_engine.label_for(e["action"]), e["action"]
    named = {e["action"]: e["label"] for e in rows}
    for action in ("labs.view", "auth.login_ok"):
        assert named[action] == account_engine.ACTION_LABELS[action]
        assert " · " not in named[action] and "." not in named[action].split()[0]
    # the code is still on the row: the page keeps it one hover away
    assert all(e["action"] and "seq" in e and "hash" in e for e in rows)


def test_the_name_does_not_need_the_account_card_to_be_switched_on(harness_solo):
    ac = harness_solo.login("member")
    uid = ac.user["id"]
    core_audit.record(uid, "labs.view", subject_user_id=uid)
    rows = _rows(ac)
    assert [e["label"] for e in rows if e["action"] == "labs.view"] == [
        account_engine.ACTION_LABELS["labs.view"]]
