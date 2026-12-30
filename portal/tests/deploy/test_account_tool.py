"""deploy/account_tool.py recover: the operator's last-resort account recovery.

Run as a real child process against a real (synthetic) portal database while
the portal's own process has it open, the way an operator runs it on the host.
"""
import os
from pathlib import Path
import re
import subprocess
import sys
import time

import pytest

from balm.core import audit as audit_mod
from balm.core import auth as auth_mod
from balm.core import db, totp as totp_mod
from balm.testing import make_harness

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "deploy/account_tool.py"
PW = "correct-horse-battery-9"
NEW_PW = "sturdy-signal-canyon-42"
EMAIL = "locked-out@example.test"


@pytest.fixture()
def h():
    harness = make_harness()
    yield harness
    harness.close()


def post(h, path, body):
    return h.client.post(path, json=body, headers={"Origin": h.settings.public_origin})


def enroll(h, email=EMAIL):
    admin = h.login("admin")
    link = admin.post("/api/admin/invites", json={"email": email, "role": "member",
                                                 "display_name": "Synthetic Person"}).json()["data"]["link"]
    d = post(h, "/api/auth/invite/accept", {"token": link.rsplit("/", 1)[1], "password": PW,
                                            "display_name": "Synthetic Person"}).json()["data"]
    r = post(h, "/api/auth/enroll/confirm", {"enroll_token": d["enroll_token"],
                                             "code": totp_mod.totp_at(d["secret"], (int(time.time()) // 30 - 1) * 30)})
    assert r.status_code == 200, r.text
    return auth_mod.user_by_email(email)["id"], d["secret"]


def tool(h, *args, origin="https://balm.example.com"):
    env = {"PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1",
           "BALM_MASTER_KEY_FILE": h.settings.master_key_file, "BALM_PUBLIC_ORIGIN": origin,
           "TMPDIR": os.environ.get("TMPDIR", "/tmp")}
    return subprocess.run([sys.executable, str(TOOL), *args, "--data-dir", h.settings.data_dir],
                          cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)


def recoveries(uid):
    return db.get_db().execute(
        "SELECT * FROM audit_log WHERE subject_user_id=? AND action='operator.account_recovery'", (uid,)).fetchall()


def test_without_confirm_it_is_a_dry_run_that_changes_nothing(h):
    uid, secret = enroll(h)
    before = tuple(auth_mod.user_by_id(uid))
    result = tool(h, "recover", "--email", EMAIL)
    assert result.returncode == 0, result.stderr
    assert "DRY RUN: nothing was changed." in result.stdout and "/reset/" not in result.stdout
    assert "authenticator set up: yes" in result.stdout and "unused recovery codes: 10" in result.stdout
    assert tuple(auth_mod.user_by_id(uid)) == before and not recoveries(uid)
    assert post(h, "/api/auth/login", {"email": EMAIL, "password": PW}).status_code == 200
    # nothing about the account's secrets is printed
    for private in (secret, before[4], PW):
        assert str(private) not in result.stdout + result.stderr


def test_confirm_recovers_the_account_and_prints_one_working_link(h):
    uid, secret = enroll(h)
    device = h.login("member", email=EMAIL)
    result = tool(h, "recover", "--email", EMAIL, "--hours", "2", "--confirm")
    assert result.returncode == 0, result.stderr
    links = re.findall(r"https://balm\.example\.test/reset/([A-Za-z0-9_\-]{30,})", result.stdout)
    assert len(links) == 1 and "works once, for 2 hour(s)" in result.stdout
    token = links[0]
    # the old way in is gone and every device is out
    assert device.get("/api/auth/session").status_code == 401
    assert post(h, "/api/auth/login", {"email": EMAIL, "password": PW}).status_code == 401
    # audited under the account by the tool's own process, and the chain with its mirror still holds
    entry = recoveries(uid)
    assert len(entry) == 1 and entry[0]["actor_id"] is None
    assert audit_mod.verify_chain().ok
    # the printed link does what it says
    assert h.client.get(f"/api/auth/reset/{token}").json()["data"]["kind"] == "recover"
    assert post(h, "/api/auth/reset/accept", {"token": token, "password": NEW_PW}).status_code == 200
    r = post(h, "/api/auth/login", {"email": EMAIL, "password": NEW_PW})
    assert r.status_code == 200 and r.json()["data"]["step"] == "enroll"
    assert r.json()["data"]["secret"] != secret
    # the token is stored hashed: the database does not hold what was printed
    stored = [row[0] for row in db.get_db().execute("SELECT token_hash FROM login_challenges")]
    assert token not in stored


def test_it_refuses_plainly_and_changes_nothing(h):
    uid, _secret = enroll(h)
    before = tuple(auth_mod.user_by_id(uid))
    for args in (("recover", "--email", "nobody@example.test", "--confirm"),
                 ("recover", "--user-id", "u_nobody", "--confirm"),
                 ("recover", "--email", EMAIL, "--hours", "0", "--confirm"),
                 ("recover", "--email", EMAIL, "--hours", "999", "--confirm")):
        result = tool(h, *args)
        assert result.returncode == 1 and result.stderr.startswith("REFUSED: "), (args, result.stderr)
        assert "nothing was changed" in result.stderr and "/reset/" not in result.stdout
    # a disabled account is an administrator's decision; the tool does not undo it
    h.login("admin").post(f"/api/admin/users/{uid}/disable")
    result = tool(h, "recover", "--user-id", uid, "--confirm")
    assert result.returncode == 1 and "disabled" in result.stderr
    h.login("admin").post(f"/api/admin/users/{uid}/enable")
    assert tuple(auth_mod.user_by_id(uid)) == before and not recoveries(uid)
    # usage errors
    assert subprocess.run([sys.executable, str(TOOL), "recover", "--confirm"], capture_output=True, timeout=60).returncode == 2
    result = subprocess.run([sys.executable, str(TOOL), "recover", "--email", EMAIL, "--data-dir", "relative/path"],
                            capture_output=True, text=True, timeout=60, cwd=ROOT)
    assert result.returncode == 1 and "absolute" in result.stderr


def test_it_will_not_touch_a_database_the_portal_has_not_started_on(tmp_path):
    import sqlite3

    data = tmp_path / "data"
    (data / "audit").mkdir(parents=True)
    with sqlite3.connect(data / "balm.db") as con:
        con.execute("CREATE TABLE unrelated(x)")
    key = tmp_path / "master.key"
    key.write_bytes(os.urandom(32))
    key.chmod(0o400)
    env = {"PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1", "BALM_MASTER_KEY_FILE": str(key)}
    result = subprocess.run([sys.executable, str(TOOL), "recover", "--email", EMAIL, "--confirm", "--data-dir", str(data)],
                            cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
    assert result.returncode == 1 and "not a BALM database" in result.stderr
    with sqlite3.connect(data / "balm.db") as con:
        assert [r[0] for r in con.execute("SELECT name FROM sqlite_master")] == ["unrelated"]


def test_the_kit_wrapper_and_the_release_list():
    wrapper = ROOT / "deploy/account-recover.sh"
    result = subprocess.run(["bash", str(wrapper), "--dry-run"], capture_output=True, text=True, timeout=30, cwd=ROOT)
    assert result.returncode == 0 and result.stdout.startswith("DRY-RUN: ")
    text = wrapper.read_text()
    assert 'account_tool.py" recover "$@"' in text and "load_env" in text
    shipped = (ROOT / "deploy/release-paths.txt").read_text().splitlines()
    for name in ("deploy/account-recover.sh", "deploy/account_tool.py", "static/shell/reset.html", "static/shell/reset.js"):
        assert name in shipped, name
    # the release policy refuses file names that look like they hold secrets
    from deploy import release
    for name in ("deploy/account-recover.sh", "deploy/account_tool.py", "static/shell/reset.html", "static/shell/reset.js"):
        assert release.allowed(name), name
