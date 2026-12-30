"""ERRATA E41, group account-audit (bug hunt of 24 November 2026).

- An account export that cannot be built yet waits in the queue, not in one
  of the two job workers (there are only two, for every job of every
  person), and one person has at most one export being built and one
  waiting. Asking again answers with the one that waits, never with the one
  being built: its list of stored files was taken before whatever the
  person stored since.
- An administrator's change and its audit entry are one transaction: when
  the entry cannot be written (its mirror line fails), the change is not
  made either (E33.9).
- The Health tab is told which audit entry the newest anchor reaches.
- The Users tab is told which accounts were deleted; a deleted account's
  role cannot be changed.

Synthetic data only.
"""
from __future__ import annotations

import io
import threading
import time
import zipfile
from contextlib import contextmanager

import pytest

from balm.core import account_export, audit, auth, db, jobs, totp
from balm.lanes.account import LANE as ACCOUNT_LANE
from balm.lanes.anchor import LANE as ANCHOR_LANE
from balm.testing import make_harness

PW = "correct-horse-battery-9"
QUICK = "t.e41_quick"


def until(check, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.02)
    return check()


def wait_job(job_id: str, uid: str, timeout: float = 15.0):
    until(lambda: jobs.get(job_id, uid).status in ("done", "failed"), timeout)
    return jobs.get(job_id, uid)


def start_export(member) -> str:
    r = member.post("/api/account/export", json={})
    assert r.status_code == 202, r.text
    return r.json()["data"]["job_id"]


@pytest.fixture()
def held_build(harness, monkeypatch):
    """Every archive build waits at its start until `release` is set: a build
    as long as the test needs (a large account takes minutes). Set up after
    the harness and taken down before it, so no build is left waiting."""
    state = {"entered": threading.Event(), "release": threading.Event(), "who": []}
    real = account_export.write_archive

    def waits(app, user, sink, **kw):
        state["who"].append(user["id"])
        state["entered"].set()
        state["release"].wait(30)
        return real(app, user, sink, **kw)

    monkeypatch.setattr(account_export, "write_archive", waits)
    try:
        yield state
    finally:
        state["release"].set()


# ======================================================= exports and workers
def test_asking_again_answers_with_the_export_that_waits_and_never_with_the_one_being_built(harness, held_build):
    """Was test_asking_again_while_an_export_is_made_answers_with_that_export.
    "Start export" pressed again (after switching tabs, in a second tab, a
    double click): the export that still waits is the answer, and it is built
    later, so it is whole. One that is being built is never the answer: one
    more is queued, and the person has one being built and one waiting."""
    m = harness.login("member", email="member1@synthetic.test")
    uid = m.user["id"]
    con = db.get_db()

    def exports() -> int:
        return con.execute("SELECT COUNT(*) FROM jobs WHERE user_id=? AND kind='account.export'",
                           (uid,)).fetchone()[0]

    def starts() -> int:
        return len([r for r in audit.for_subject(uid, limit=50) if r["action"] == "account.export_start"])

    jobs.stop()  # no worker takes anything for now: the export waits in the queue
    pressed = [start_export(m) for _ in range(4)]
    first = pressed[0]
    assert pressed == [first] * 4, "the export that still waits, not three more copies"
    assert (exports(), starts()) == (1, 1), "one export was started, so the history says so once"
    jobs.start()
    assert held_build["entered"].wait(10), "the export is being built"
    assert jobs.running_now(first)
    again = [start_export(m) for _ in range(3)]
    second = again[0]
    assert second != first, "the export being built is not handed back"
    assert again == [second] * 3, "one more waits, not three"
    assert jobs.get(second, uid).status == "queued"
    assert (exports(), starts()) == (2, 2), "one being built and one waiting, each in the history once"
    held_build["release"].set()
    assert wait_job(first, uid).status == "done"
    assert wait_job(second, uid).status == "done"
    assert until(lambda: not jobs.running_now(second))
    # finished exports do not stand in the way of a fresh one
    fresh = start_export(m)
    assert fresh not in (first, second)
    assert wait_job(fresh, uid).status == "done"


def test_an_export_asked_for_while_one_is_built_holds_what_was_stored_since(harness, monkeypatch):
    """The reviewer's case. A person stores a file and starts an export;
    while it is built they store a second file and press "Start export"
    again (a second tab, or back on My data, where the card starts idle).
    The first archive listed the stored files before the second one was
    there. Handed back as the answer, it was a copy without that file, on
    the card that says to make an export before deleting the account."""
    m = harness.login("member", email="member1@synthetic.test")
    uid = m.user["id"]
    blobs = harness.app.state.blobs
    blobs.put(uid, "records_doc", b"first synthetic document", mime="application/pdf", name_hint="first.pdf")
    listed, release = threading.Event(), threading.Event()
    real = account_export._add_stored_files

    def after_listing(*a, **kw):
        out = real(*a, **kw)  # the stored files are in the archive now
        listed.set()
        release.wait(30)
        return out

    monkeypatch.setattr(account_export, "_add_stored_files", after_listing)
    try:
        first = start_export(m)
        assert listed.wait(10), "the first archive has taken its stored files"
        blobs.put(uid, "records_doc", b"second synthetic document", mime="application/pdf", name_hint="second.pdf")
        again = start_export(m)
    finally:
        release.set()
    assert wait_job(first, uid).status == "done"
    assert wait_job(again, uid).status == "done"

    def stored(job_id: str) -> list[str]:
        got = m.get(f"/api/account/export/{job_id}")
        assert got.status_code == 200, got.text
        names = zipfile.ZipFile(io.BytesIO(got.content)).namelist()
        return [doc for doc in ("first.pdf", "second.pdf") if any(n.endswith(doc) for n in names)]

    assert stored(again) == ["first.pdf", "second.pdf"], "the export just asked for holds what was stored before asking"
    assert again != first
    assert stored(first) == ["first.pdf"], "built before the second file was stored: why it is not the answer"


def test_an_export_that_must_wait_waits_in_the_queue_and_holds_no_worker(harness, held_build):
    """The case of the bug hunt: while one archive is built, a second export
    took the other worker and sat in it waiting for the build, so every other
    job of every other account waited too (labs intake, records reads,
    Swarm runs). Now it waits in the queue and the worker serves the rest."""
    jobs.register(QUICK, lambda ctx: {"ok": True})
    try:
        one = harness.login("member", email="member1@synthetic.test")
        two = harness.login("member", email="member2@synthetic.test")
        three = harness.login("member", email="member3@synthetic.test")
        first = start_export(one)
        assert held_build["entered"].wait(10)
        second = start_export(two)
        time.sleep(0.6)  # time enough for the free worker to take the second export, as it used to
        quick = jobs.submit(QUICK, three.user["id"], {})
        assert wait_job(quick, three.user["id"], timeout=5).status == "done", \
            "another person's work runs while an archive is being built"
        assert jobs.get(second, two.user["id"]).status == "queued", "the second export waits in the queue"
        assert start_export(two) == second, "asked again while it waits: the same export"
        assert held_build["who"] == [one.user["id"]], "the second archive is not started before the first ends"
        held_build["release"].set()
        assert wait_job(first, one.user["id"]).status == "done"
        assert wait_job(second, two.user["id"]).status == "done"
        assert held_build["who"] == [one.user["id"], two.user["id"]]
    finally:
        held_build["release"].set()
        jobs._HANDLERS.pop(QUICK, None)


def test_a_build_that_finds_another_being_built_hands_its_job_back_at_once(harness):
    """Two exports taken by the two workers at the same moment (at a start
    with two waiting, say): the one that finds the build taken gives its
    worker back instead of waiting there."""
    m = harness.login("member", email="member1@synthetic.test")
    user = auth.user_by_id(m.user["id"])
    assert account_export.can_build() is True
    assert account_export._BUILDING.acquire(blocking=False)  # another archive is being built
    try:
        assert account_export.can_build() is False
        started = time.monotonic()
        with pytest.raises(jobs.Later):
            account_export.build_file(harness.app, user, "j_e41_waits")
        assert time.monotonic() - started < 1.0, "it does not wait for the other build"
        folder = account_export.archive_path(harness.settings.data_dir, user["id"], "j_e41_waits").parent
        assert not folder.exists() or list(folder.iterdir()) == [], "nothing is left on disk"
    finally:
        account_export._BUILDING.release()
    assert account_export.can_build() is True
    assert account_export.build_file(harness.app, user, "j_e41_after")["not_included"] == 0
    assert account_export.can_build() is True


def test_a_job_that_cannot_start_yet_goes_back_to_the_queue_and_frees_its_worker(harness):
    uid = harness.login("member", email="member1@synthetic.test").user["id"]
    gate = {"open": True}
    tries: list[str] = []

    def one_at_a_time(ctx):
        tries.append(ctx.job_id)
        if len(tries) == 1:
            ctx.progress(10, "collecting")
            gate["open"] = False  # meanwhile another job took the step it needs
        if not gate["open"]:  # checked by the handler itself, as build_file takes its lock
            raise jobs.Later()
        return {"ok": True}

    one_at_a_time.can_start = lambda: gate["open"]
    jobs.register("t.e41_later", one_at_a_time)
    jobs.register(QUICK, lambda ctx: {"ok": True})
    try:
        jid = jobs.submit("t.e41_later", uid, {})
        assert until(lambda: len(tries) == 1)
        assert until(lambda: jobs.get(jid, uid).status == "queued"), jobs.get(jid, uid)
        job = jobs.get(jid, uid)
        assert (job.status, job.progress, job.error, job.result) == ("queued", 0, None, None)
        row = db.get_db().execute("SELECT progress_stage FROM jobs WHERE id=?", (jid,)).fetchone()
        assert row["progress_stage"] is None
        quick = jobs.submit(QUICK, uid, {})
        assert wait_job(quick, uid, timeout=5).status == "done", "the worker was given back"
        time.sleep(0.6)
        assert len(tries) == 1, "no worker takes it again while it cannot start"
        gate["open"] = True
        assert wait_job(jid, uid).status == "done"
        assert len(tries) == 2
    finally:
        jobs._HANDLERS.pop("t.e41_later", None)
        jobs._HANDLERS.pop(QUICK, None)


def test_a_broken_start_check_holds_only_its_own_kind(harness):
    uid = harness.login("member", email="member1@synthetic.test").user["id"]

    def never(ctx):
        return {"ran": True}

    def broken():
        raise RuntimeError("synthetic: the check itself fails")

    never.can_start = broken
    jobs.register("t.e41_broken_check", never)
    jobs.register(QUICK, lambda ctx: {"ok": True})
    try:
        held = jobs.submit("t.e41_broken_check", uid, {})
        quick = jobs.submit(QUICK, uid, {})
        assert wait_job(quick, uid, timeout=5).status == "done"
        assert jobs.get(held, uid).status == "queued"
    finally:
        jobs._HANDLERS.pop("t.e41_broken_check", None)
        jobs._HANDLERS.pop(QUICK, None)
        with db.tx() as con:
            con.execute("UPDATE jobs SET status='failed' WHERE kind='t.e41_broken_check'")


def test_a_running_row_that_nothing_builds_does_not_keep_a_person_from_a_new_export(harness):
    """A build whose end could not be written stays `running` until the next
    start. It must not stand for "the export being made" for ever."""
    m = harness.login("member", email="member1@synthetic.test")
    uid = m.user["id"]
    jobs.stop()  # no worker takes anything for now
    stuck = jobs.submit("account.export", uid, {})
    con = db.get_db()
    with db.tx(con):
        con.execute("UPDATE jobs SET status='running' WHERE id=?", (stuck,))
    try:
        first = start_export(m)
        assert first != stuck
        assert start_export(m) == first, "still waiting in the queue: the same export"
        jobs.start()  # the workers come back (no restart: the stuck row stays as it is)
        assert wait_job(first, uid).status == "done", "a stuck row does not hold the next build"
        assert jobs.get(stuck, uid).status == "running"
    finally:
        with db.tx(con):
            con.execute("UPDATE jobs SET status='failed', error='interrupted' WHERE id=?", (stuck,))


# ========================================== admin changes and their audit
@contextmanager
def mirror_cannot_be_written(monkeypatch, tmp_path):
    """The audit mirror's folder is gone (a full disk, a quota or an I/O error
    act alike): every audit entry fails before its row is written."""
    with monkeypatch.context() as mp:
        mp.setattr(audit, "_MIRROR_DIR", tmp_path / "gone")
        yield


def account_state(uid: str) -> dict:
    con = db.get_db()
    user = con.execute("SELECT role, disabled FROM users WHERE id=?", (uid,)).fetchone()
    count = lambda sql: con.execute(sql, (uid,)).fetchone()[0]  # noqa: E731
    return {
        "role": user["role"],
        "disabled": user["disabled"],
        "sessions_ended": count("SELECT COUNT(*) FROM sessions WHERE user_id=? AND revoked=1"),
        "reset_links": count("SELECT COUNT(*) FROM login_challenges WHERE user_id=?"),
        "history": count("SELECT COUNT(*) FROM audit_log WHERE subject_user_id=?"),
    }


ADMIN_CHANGES = {
    "role": ("PUT", "/api/admin/users/{uid}/role", {"role": "clinician"}),
    "disable": ("POST", "/api/admin/users/{uid}/disable", {}),
    "enable": ("POST", "/api/admin/users/{uid}/enable", {}),
    "revoke-sessions": ("POST", "/api/admin/users/{uid}/revoke-sessions", {}),
    "reset-link": ("POST", "/api/admin/users/{uid}/reset-link", {}),
}


@pytest.mark.parametrize("change", sorted(ADMIN_CHANGES))
def test_an_admin_change_whose_audit_entry_cannot_be_written_is_not_made(harness, monkeypatch, tmp_path, change):
    """The bug hunt's case: the mirror cannot grow; PUT role answered 500 and
    yet the role was changed, with no entry in the person's history."""
    admin = harness.admin()
    m = harness.login("member", email="member1@synthetic.test")
    uid = m.user["id"]
    if change == "enable":
        assert admin.post(f"/api/admin/users/{uid}/disable", json={}).status_code == 200
    method, path, body = ADMIN_CHANGES[change]
    call = admin.put if method == "PUT" else admin.post
    before = account_state(uid)
    with mirror_cannot_be_written(monkeypatch, tmp_path):
        refused = call(path.format(uid=uid), json=body)
    assert refused.status_code == 500, refused.text
    assert account_state(uid) == before, "the change was made without its entry in the history"
    # with the mirror back the same change is made, and written down once
    done = call(path.format(uid=uid), json=body)
    assert done.status_code == 200, done.text
    assert account_state(uid)["history"] == before["history"] + 1
    assert audit.verify_chain().ok


def test_an_invite_withdrawal_or_card_offering_whose_audit_entry_fails_is_not_made(monkeypatch, tmp_path):
    h = make_harness(lanes=[ACCOUNT_LANE])
    try:
        admin = h.admin()
        made = admin.post("/api/admin/invites", json={"email": "invitee@synthetic.test", "role": "member"})
        assert made.status_code == 200, made.text
        invite = next(i for i in admin.get("/api/admin/invites").json()["data"]["invites"]
                      if i["email"] == "invitee@synthetic.test")
        con = db.get_db()
        offered = lambda: con.execute(  # noqa: E731
            "SELECT value_json FROM app_config WHERE key='cards_offered'").fetchone()
        assert offered() is None
        with mirror_cannot_be_written(monkeypatch, tmp_path):
            withdraw = admin.delete(f"/api/admin/invites/{invite['id']}")
            cards = admin.put("/api/admin/cards", json={"offered": ["account"]})
        assert (withdraw.status_code, cards.status_code) == (500, 500)
        assert con.execute("SELECT revoked FROM invites WHERE id=?", (invite["id"],)).fetchone()[0] == 0
        assert offered() is None
        assert admin.delete(f"/api/admin/invites/{invite['id']}").status_code == 200
        assert admin.put("/api/admin/cards", json={"offered": ["account"]}).status_code == 200
        assert con.execute("SELECT revoked FROM invites WHERE id=?", (invite["id"],)).fetchone()[0] == 1
        assert offered() is not None
        assert audit.verify_chain().ok
    finally:
        h.close()


# ======================================================== the Health tab
def test_the_health_tab_is_told_which_entry_the_newest_anchor_reaches():
    h = make_harness(lanes=[ANCHOR_LANE])
    try:
        admin = h.admin()
        h.login("member", email="member1@synthetic.test")
        assert admin.post("/api/anchor/run", json={}).status_code == 200
        newest = admin.get("/api/anchor/anchors?limit=1").json()["data"]["anchors"][0]
        latest = admin.get("/api/admin/health").json()["data"]["health"]["anchor"]["latest"]
        assert latest["to_seq"] == newest["to_seq"] and latest["to_seq"] >= 1
        assert latest["root_hex"] == newest["root_hex"] and len(latest["root_hex"]) == 64
        assert (latest["id"], latest["status"]) == (newest["id"], newest["status"])
    finally:
        h.close()


# ========================================================= the Users tab
def delete_own_account(member) -> None:
    secret = totp.generate_secret()
    auth.set_totp_secret(member.user["id"], secret)
    code = totp.totp_at(secret, (int(time.time()) // 30 + 1) * 30)
    r = member.post("/api/account/delete", json={"password": PW, "code": code})
    assert r.status_code == 200, r.text


def test_the_users_list_marks_a_deleted_account_whose_role_cannot_be_changed(harness):
    admin = harness.admin()
    gone = harness.login("member", email="member3@synthetic.test")
    kept = harness.login("member", email="member4@synthetic.test")
    gone_id, kept_id = gone.user["id"], kept.user["id"]
    delete_own_account(gone)
    users = {u["id"]: u for u in admin.get("/api/admin/users").json()["data"]["users"]}
    assert (users[gone_id]["deleted"], users[gone_id]["disabled"]) == (True, True)
    assert (users[kept_id]["deleted"], users[kept_id]["disabled"]) == (False, False)
    assert users[admin.user["id"]]["deleted"] is False
    before = audit.for_subject(gone_id, limit=50)
    r = admin.put(f"/api/admin/users/{gone_id}/role", json={"role": "admin"})
    assert r.status_code == 404, r.text
    assert auth.user_by_id(gone_id)["role"] == "member", "a deleted account never becomes an administrator"
    assert audit.for_subject(gone_id, limit=50) == before
    # a disabled account that was not deleted keeps every action it had
    assert admin.post(f"/api/admin/users/{kept_id}/disable", json={}).status_code == 200
    users = {u["id"]: u for u in admin.get("/api/admin/users").json()["data"]["users"]}
    assert (users[kept_id]["deleted"], users[kept_id]["disabled"]) == (False, True)
    assert admin.put(f"/api/admin/users/{kept_id}/role", json={"role": "clinician"}).status_code == 200
    assert admin.post(f"/api/admin/users/{kept_id}/enable", json={}).status_code == 200
