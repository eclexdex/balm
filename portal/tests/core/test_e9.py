"""ERRATA E9 + ANCHOR-request tests (CORE-C continuation).

Item 1: CLI blob-verify / audit-verify / print-env (subprocess + in-process).
Item 2: pre-auth POST ordering (Origin enforced, CSRF skipped) — the
        property already held; these tests prove and pin it.
Item 3: admin health probes are GETs (/health/liveliness, /health) through
        the egress choke point with a 2 s timeout.
Item 4: idempotent register_migrations + Settings anchor_arc_url/
        anchor_woc_base with allowlist gating outside prepare mode.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from http_gate import loopback_server

from balm.core import ai as ai_mod
from balm.core import audit as audit_mod
from balm.core import blobs as blobs_mod
from balm.core import cli as cli_mod
from balm.core import crypto as crypto_mod
from balm.core import db as db_mod
from balm.core.config import ENV_DEFAULTS, ConfigError, Settings

ROOT = Path(__file__).resolve().parents[2]

PREAUTH_POSTS = (
    ("/api/auth/login", {"email": "a@x.test", "password": "wrong-password-1"}),
    ("/api/auth/totp", {"challenge": "nope", "code": "000000"}),
    ("/api/auth/invite/accept",
     {"token": "nope", "password": "wrong-password-1", "display_name": "A"}),
)


def _cli_env(core) -> dict:
    """Clean env for CLI subprocesses: only our BALM_* vars set."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("BALM_")}
    env["BALM_ENV"] = "test"
    env["BALM_MASTER_KEY_FILE"] = str(core["key"])
    return env


def _run_cli(core, *argv):
    return subprocess.run(
        [sys.executable, "-m", "balm.core.cli", *argv],
        cwd=str(ROOT), env=_cli_env(core), capture_output=True, text=True,
        timeout=120,
    )


# ============================================================== item 1: CLI
def test_print_env_lists_every_from_env_var(capsys):
    assert cli_mod.main(["print-env"]) == 0
    out = capsys.readouterr().out
    assert out.splitlines() == [f"{name}={default}" for name, default in ENV_DEFAULTS]
    # no secret-looking values: key entries are paths
    line = {l.split("=", 1)[0]: l.split("=", 1)[1] for l in out.splitlines()}
    assert line["BALM_MASTER_KEY_FILE"] == "/etc/balm/master.key"
    assert line["BALM_AI_KEY_FILE"] == ""


def test_env_defaults_table_is_from_env_surface(monkeypatch):
    """Every name print-env advertises is actually read by Settings.from_env."""
    for name, _default in ENV_DEFAULTS:
        monkeypatch.delenv(name, raising=False)
    vals = {
        "BALM_ENV": "test",
        "BALM_DATA_DIR": "/tmp/e9-data",
        "BALM_MASTER_KEY_FILE": "/tmp/e9.key",
        "BALM_BIND_HOST": "e9host.test",
        "BALM_BIND_PORT": "9999",
        "BALM_PUBLIC_ORIGIN": "http://pub.e9.test:1",
        "BALM_AI_BASE": "http://ai.e9.test:2",
        "BALM_AI_KEY_FILE": "/tmp/e9-ai.key",
        "BALM_LIT_BASE": "http://lit.e9.test:3",
        "BALM_AI_ALLOWLIST": "ai.e9.test:2,lit.e9.test:3,arc.e9.test:4,woc.e9.test:5",
        "BALM_ANCHOR_MODE": "testnet",
        "BALM_ANCHOR_ARC_URL": "http://arc.e9.test:4",
        "BALM_ANCHOR_WOC_BASE": "http://woc.e9.test:5",
        "BALM_UPLOAD_MAX_MB": "3",
        "BALM_SESSION_IDLE_S": "99",
        "BALM_SESSION_ABS_S": "98",
    }
    for k, v in vals.items():
        monkeypatch.setenv(k, v)
    s = Settings.from_env()
    assert s.env == "test"
    assert s.data_dir == "/tmp/e9-data"
    assert s.master_key_file == "/tmp/e9.key"
    assert s.bind_host == "e9host.test"
    assert s.bind_port == 9999
    assert s.public_origin == "http://pub.e9.test:1"
    assert s.ai_base == "http://ai.e9.test:2"
    assert s.ai_key_file == "/tmp/e9-ai.key"
    assert s.lit_base == "http://lit.e9.test:3"
    assert s.ai_allowlist == ("ai.e9.test:2", "lit.e9.test:3",
                              "arc.e9.test:4", "woc.e9.test:5")
    assert s.anchor_mode == "testnet"
    assert s.anchor_arc_url == "http://arc.e9.test:4"
    assert s.anchor_woc_base == "http://woc.e9.test:5"
    assert s.upload_max_mb == 3
    assert s.session_idle_s == 99
    assert s.session_abs_s == 98


def test_blob_verify_ok_and_foreign_user(core):
    from core_conftest import mkuser

    uid = mkuser()
    store = blobs_mod.BlobStore(str(core["data"]))
    data = b"synthetic imaging bytes for e9 \x00\x01\x02"
    ref = store.put(uid, "dicom", data, mime="application/octet-stream",
                    name_hint="synthetic.dcm")

    p = _run_cli(core, "blob-verify", "--data-dir", str(core["data"]),
                 "--user", uid, "--blob-id", ref.id)
    assert p.returncode == 0, p.stderr
    assert p.stdout == f"{hashlib.sha256(data).hexdigest()} {len(data)}\n"

    # another user's blob id -> NotFound semantics -> exit 3 (never data)
    other = mkuser()
    p = _run_cli(core, "blob-verify", "--data-dir", str(core["data"]),
                 "--user", other, "--blob-id", ref.id)
    assert p.returncode == 3
    assert p.stdout == ""


def test_blob_verify_tampered_ciphertext_exit_3(core):
    from core_conftest import mkuser

    uid = mkuser()
    store = blobs_mod.BlobStore(str(core["data"]))
    ref = store.put(uid, "doc", b"synthetic doc", mime="text/plain")

    path = core["data"] / "blobs" / ref.id[:2] / ref.id[2:4] / f"{ref.id}.bin"
    raw = bytearray(path.read_bytes())
    raw[len(raw) // 2] ^= 0xFF  # flip one ciphertext byte
    path.write_bytes(bytes(raw))

    p = _run_cli(core, "blob-verify", "--data-dir", str(core["data"]),
                 "--user", uid, "--blob-id", ref.id)
    assert p.returncode == 3
    assert p.stdout == ""  # no hash line, and never any plaintext
    assert p.stderr.strip() != ""


def test_blob_verify_hash_mismatch_exit_3(core, capsys, monkeypatch):
    """Stored sha256 disagrees with the decrypted plaintext -> exit 3
    (the plaintext hash and size are still printed)."""
    from core_conftest import mkuser

    monkeypatch.setenv("BALM_ENV", "test")
    monkeypatch.setenv("BALM_MASTER_KEY_FILE", str(core["key"]))
    for name, _default in ENV_DEFAULTS:  # no stray BALM_* influences the CLI
        if name not in ("BALM_ENV", "BALM_MASTER_KEY_FILE"):
            monkeypatch.delenv(name, raising=False)
    uid = mkuser()
    store = blobs_mod.BlobStore(str(core["data"]))
    data = b"synthetic report body"
    ref = store.put(uid, "report", data, mime="text/plain")

    ukey = crypto_mod.keyring.for_user(uid)
    bad_meta = ukey.seal_json({"sha256": "0" * 64, "name": None},
                              f"blobmeta:{ref.id}")
    con = db_mod.get_db()
    con.execute("UPDATE blobs SET meta_enc=? WHERE id=?", (bad_meta, ref.id))

    rc = cli_mod.main(["blob-verify", "--data-dir", str(core["data"]),
                       "--user", uid, "--blob-id", ref.id])
    out = capsys.readouterr().out
    assert rc == 3
    assert out == f"{hashlib.sha256(data).hexdigest()} {len(data)}\n"


def test_audit_verify_ok_and_tampered(core):
    from core_conftest import mkuser

    uid = mkuser()
    for i in range(3):
        audit_mod.record(uid, "test.ping", subject_user_id=uid,
                         meta={"i": i})

    p = _run_cli(core, "audit-verify", "--data-dir", str(core["data"]))
    assert p.returncode == 0, p.stderr
    assert p.stdout == "ok=true checked=3 first_bad_seq=-\n"

    # tamper row 2 (bypass the append-only trigger from a side connection)
    db_path = str(core["data"] / "balm.db")
    side = sqlite3.connect(db_path)
    side.execute("DROP TRIGGER audit_no_update")
    side.execute("UPDATE audit_log SET actor_id='tamper' WHERE seq=2")
    side.commit()
    side.close()

    p = _run_cli(core, "audit-verify", "--data-dir", str(core["data"]))
    assert p.returncode == 1
    assert p.stdout == "ok=false checked=1 first_bad_seq=2\n"


# =================================================== item 2: auth ordering
def test_preauth_posts_without_origin_are_403(harness):
    """E9: the three pre-auth POSTs skip CSRF but MUST pass Origin."""
    for path, body in PREAUTH_POSTS:
        r = harness.client.post(path, json=body, headers={})
        assert r.status_code == 403, path
        assert r.json()["error"]["code"] == "csrf", path


def test_preauth_posts_with_origin_skip_csrf(harness):
    """Correct Origin alone (no CSRF token, no session) reaches the handler."""
    for path, body in PREAUTH_POSTS:
        r = harness.client.post(
            path, json=body, headers={"Origin": harness.settings.public_origin})
        assert r.status_code != 403, path  # middleware let it through
        # handler answered on its own terms (401 bad creds / 400 bad token)
        assert r.status_code in (400, 401), (path, r.status_code)


def test_other_posts_still_need_both(harness):
    """Every non-pre-auth POST needs Origin AND CSRF (and a session)."""
    u = harness.login("member")
    # Origin ok, CSRF missing -> 403
    r = u.raw_post("/api/auth/logout",
                   headers={"Cookie": f"__Host-balm_s={u.sid}",
                            "Origin": harness.settings.public_origin})
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf"
    # both present -> passes the middleware gate
    r = u.post("/api/auth/logout")
    assert r.status_code == 200


# ================================================== item 3: health probes
def test_health_probes_get_paths_and_timeout(harness, monkeypatch):
    """GET /health/liveliness (gate) and GET /health (litsearch) through the
    choke point with a 2 s timeout, via a fake transport at that seam."""
    seen = []

    def fake_get(url, *, headers=None, timeout=30.0, parse_json=True):
        seen.append({"url": url, "timeout": timeout,
                     "parse_json": parse_json})
        return {}

    monkeypatch.setattr(ai_mod, "_http_get", fake_get)
    admin = harness.login("admin")
    r = admin.get("/api/admin/health")
    assert r.status_code == 200
    health = r.json()["data"]["health"]
    assert health["gate"] == "ok" and health["litsearch"] == "ok"
    base_ai = harness.settings.ai_base.rstrip("/")
    base_lit = harness.settings.lit_base.rstrip("/")
    assert seen == [
        {"url": base_ai + "/health/liveliness", "timeout": 2.0,
         "parse_json": False},
        {"url": base_lit + "/health", "timeout": 2.0, "parse_json": False},
    ]


class _ProbeTarget(BaseHTTPRequestHandler):
    sleep_s = 0.0

    def log_message(self, *a):  # quiet
        pass

    def do_GET(self):
        _ProbeTarget.seen.append(self.command + " " + self.path)
        if _ProbeTarget.sleep_s:
            time.sleep(_ProbeTarget.sleep_s)
        if self.path == "/health/liveliness":
            body = b"lively"  # plain text on purpose: probes accept any 2xx
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        body = json.dumps({"ok": True}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):  # the probe must never POST
        self.send_response(405)
        self.end_headers()


@pytest.fixture()
def probe(core):
    _ProbeTarget.seen = []
    _ProbeTarget.sleep_s = 0.0
    with loopback_server(_ProbeTarget) as srv:
        port = srv.server_address[1]
        hp = f"127.0.0.1:{port}"
        ai_mod.configure(Settings(
            env="test", data_dir=str(core["data"]),
            master_key_file=str(core["key"]),
            ai_base=f"http://{hp}", lit_base=f"http://{hp}",
            ai_allowlist=(hp,), public_origin="http://testserver",
        ))
        yield {"hp": hp, "base": f"http://{hp}"}


def test_http_get_enforces_allowlist(probe):
    with pytest.raises(ai_mod.EgressRefused):
        ai_mod._http_get("http://definitely-not-allowed.test:8443/health")
    sibling = int(probe["hp"].split(":")[1]) + 1
    with pytest.raises(ai_mod.EgressRefused):
        ai_mod._http_get(f"http://127.0.0.1:{sibling}/health")


def test_reach_uses_get_and_accepts_plain_text(probe):
    from balm.core import admin as admin_mod

    assert admin_mod._reach(probe["base"], "/health/liveliness") == "ok"
    assert admin_mod._reach(probe["base"], "/health") == "ok"
    assert [s for s in _ProbeTarget.seen if "/health" in s] == [
        "GET /health/liveliness", "GET /health",
    ]


def test_reach_times_out_at_2s(probe):
    from balm.core import admin as admin_mod

    _ProbeTarget.sleep_s = 5.0
    t0 = time.monotonic()
    assert admin_mod._reach(probe["base"], "/health/liveliness") == "down"
    elapsed = time.monotonic() - t0
    assert 1.5 < elapsed < 4.0  # ~2 s budget, not the 5 s server delay


# ============================== item 4: migrations + anchor settings
def test_register_migrations_idempotent(core):
    steps = [
        (1, "CREATE TABLE e9idempotent_things (id TEXT PRIMARY KEY)"),
        (2, "CREATE TABLE e9idempotent_more (id TEXT PRIMARY KEY)"),
    ]
    db_mod.register_migrations("e9idempotent", steps)
    db_mod.register_migrations("e9idempotent", steps)  # exact same registration again
    db_mod.register_migrations("e9idempotent", [steps[0]])  # subset again: still no-op
    assert db_mod._REGISTRY["e9idempotent"] == steps  # no duplicates, order kept

    db_mod.run_migrations()
    con = db_mod.get_db()
    rows = con.execute(
        "SELECT version FROM schema_migrations WHERE prefix='e9idempotent'"
        " ORDER BY version"
    ).fetchall()
    assert [r["version"] for r in rows] == [1, 2]
    # re-running migrations after the duplicate registration is also a no-op
    db_mod.run_migrations()
    rows = con.execute(
        "SELECT version FROM schema_migrations WHERE prefix='e9idempotent'"
        " ORDER BY version"
    ).fetchall()
    assert [r["version"] for r in rows] == [1, 2]


def test_register_migrations_conflicting_sql_raises(core):
    db_mod.register_migrations(
        "e9conflict", [(1, "CREATE TABLE e9conflict_a (id TEXT PRIMARY KEY)")]
    )
    with pytest.raises(ValueError, match="migration conflict"):
        db_mod.register_migrations(
            "e9conflict",
            [
                (2, "CREATE TABLE e9conflict_b (id TEXT PRIMARY KEY)"),
                (1, "CREATE TABLE e9conflict_a (x INTEGER)"),  # same version, new sql
            ],
        )
    # the failed call registered nothing at all (atomic)
    assert db_mod._REGISTRY["e9conflict"] == [
        (1, "CREATE TABLE e9conflict_a (id TEXT PRIMARY KEY)")
    ]


def test_anchor_egress_allowlist_gating():
    base = dict(env="test", data_dir="/tmp/e9x", master_key_file="/tmp/e9k",
                public_origin="http://testserver")
    arc = "http://arc.e9.test:9443"
    woc = "http://woc.e9.test:9444"

    # prepare mode: never checked (offline anchoring only)
    Settings(**base, anchor_mode="prepare", anchor_arc_url=arc,
             anchor_woc_base=woc).validate_for_start()

    # broadcasting modes: every configured anchor endpoint must be allowlisted
    with pytest.raises(ConfigError, match="anchor_arc_url"):
        Settings(**base, anchor_mode="testnet", anchor_arc_url=arc,
                 anchor_woc_base=woc).validate_for_start()
    with pytest.raises(ConfigError, match="anchor_woc_base"):
        Settings(**base, anchor_mode="mainnet", anchor_arc_url=arc,
                 anchor_woc_base=woc,
                 ai_allowlist=("arc.e9.test:9443",)).validate_for_start()
    # both allowlisted (or unset) -> fine in every mode
    allow = ("arc.e9.test:9443", "woc.e9.test:9444")
    Settings(**base, anchor_mode="mainnet", anchor_arc_url=arc,
             anchor_woc_base=woc, ai_allowlist=allow).validate_for_start()
    Settings(**base, anchor_mode="testnet",
             ai_allowlist=allow).validate_for_start()


def test_anchor_fields_default_and_env(monkeypatch):
    s = Settings(env="test", data_dir="/tmp/e9x", master_key_file="/tmp/e9k",
                 public_origin="http://testserver")
    assert s.anchor_arc_url == "" and s.anchor_woc_base == ""
    monkeypatch.setenv("BALM_ANCHOR_ARC_URL", "http://arc.e9.test:9443")
    monkeypatch.setenv("BALM_ANCHOR_WOC_BASE", "http://woc.e9.test:9444")
    monkeypatch.setenv("BALM_ANCHOR_MODE", "prepare")
    monkeypatch.setenv("BALM_ENV", "test")
    s2 = Settings.from_env()
    assert s2.anchor_arc_url == "http://arc.e9.test:9443"
    assert s2.anchor_woc_base == "http://woc.e9.test:9444"
    assert s2.anchor_mode == "prepare"  # prepare: egress not checked
