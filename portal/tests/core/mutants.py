#!/usr/bin/env python
"""Mutation kit for CORE guards (CONTRACT acceptance gate).

Each mutant patches ONE guard in a private cp -R copy of balm/ + tests/core
(never in place), runs the tests that exercise the guard against the copy,
and expects the suite to FAIL (mutant killed). Run:

    .venv/bin/python tests/core/mutants.py
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORK = Path(__file__).resolve().parents[1] / ".mutants-work"

VENV_PY = ROOT / ".venv" / "bin" / "python"

# (name, guard, relative file, old, new, pytest node ids)
MUTANTS = [
    (
        "csrf-token",
        "CSRF check",
        "balm/core/security.py",
        'if not token or not hmac.compare_digest(token, session_row["csrf"]):',
        "if False:",
        ["tests/core/test_web.py::test_post_without_csrf_is_403",
         "tests/core/test_web.py::test_post_with_wrong_csrf_is_403"],
    ),
    (
        "origin-check",
        "Origin check",
        "balm/core/security.py",
        "if origin != settings.public_origin:",
        "if False:",
        ["tests/core/test_web.py::test_missing_or_wrong_origin_is_403"],
    ),
    (
        "totp-replay",
        "TOTP replay",
        "balm/core/totp.py",
        "if step <= last_used_step:",
        "if False:",
        ["tests/core/test_auth.py::test_totp_replay_rejected"],
    ),
    (
        "lockout",
        "lockout",
        "balm/core/auth.py",
        'if _fail_count("acct", email) >= ACCT_MAX_FAILS:',
        "if False:",
        ["tests/core/test_auth.py::test_lockout_after_5_failures"],
    ),
    (
        "ip-throttle",
        "IP throttle",
        "balm/core/auth.py",
        "if rc.ip and _fail_count(\"ip\", rc.ip) >= IP_MAX_FAILS:",
        "if False:",
        ["tests/core/test_auth.py::test_ip_throttle_30_per_15min"],
    ),
    (
        "blob-ownership",
        "ownership check",
        "balm/core/blobs.py",
        'if row is None or row["user_id"] != user_id:',
        "if row is None:",
        ["tests/core/test_web.py::test_404_not_403_for_other_users_objects",
         "tests/core/test_blobs.py::test_other_user_is_404_not_403"],
    ),
    (
        "aad-binding",
        "AAD binding",
        "balm/core/crypto.py",
        "return self._aes.decrypt(nonce, ct, aad.encode(\"utf-8\"))",
        "return self._aes.decrypt(nonce, ct, None)",
        ["tests/core/test_crypto.py::test_seal_open_roundtrip",
         "tests/core/test_crypto.py::test_open_rejects_wrong_aad"],
    ),
    (
        "egress-allowlist",
        "allowlist",
        "balm/core/ai.py",
        "if hp not in allowlist():",
        "if False:",
        ["tests/core/test_ai.py::test_non_allowlisted_host_refused",
         "tests/core/test_ai.py::test_allowlisted_host_wrong_port_refused",
         "tests/core/test_ai.py::test_redirect_to_non_allowlisted_host_refused"],
    ),
    (
        "audit-trigger",
        "audit trigger",
        "balm/core/db.py",
        "CREATE TRIGGER audit_no_update BEFORE UPDATE ON audit_log",
        "CREATE TRIGGER audit_no_update BEFORE UPDATE ON audit_log WHEN 1=0",
        ["tests/core/test_audit.py::test_triggers_block_update_and_delete"],
    ),
    (
        "meta-validator",
        "meta validator",
        "balm/core/audit.py",
        "if isinstance(v, str) and _META_VAL_RE.match(v):",
        "if isinstance(v, str) or _META_VAL_RE.match(v):",
        ["tests/core/test_audit.py::test_meta_value_rules"],
    ),
    (
        "session-expiry",
        "session expiry",
        "balm/core/sessions.py",
        "if now - last_seen > timedelta(seconds=idle_s):",
        "if False:",
        ["tests/core/test_auth.py::test_session_idle_and_abs_expiry"],
    ),
    (
        "invite-single-use",
        "invite single-use",
        "balm/core/auth.py",
        "if row is None or row[\"used\"] or row[\"revoked\"]:\n        return None\n    if datetime.now(timezone.utc) >= datetime.fromisoformat(row[\"expires\"]):\n        return None\n    with db.tx(con):\n        cur = con.execute(\n            \"UPDATE invites SET used=1 WHERE id=? AND used=0\", (row[\"id\"],)\n        )\n        if cur.rowcount != 1:\n            return None\n    return row",
        "if row is None:\n        return None\n    if datetime.now(timezone.utc) >= datetime.fromisoformat(row[\"expires\"]):\n        return None\n    with db.tx(con):\n        cur = con.execute(\n            \"UPDATE invites SET used=1 WHERE id=?\", (row[\"id\"],)\n        )\n        if cur.rowcount != 1:\n            return None\n    return row",
        ["tests/core/test_auth.py::test_consume_invite_is_atomically_single_use",
         "tests/core/test_auth.py::test_invite_single_use"],
    ),
    (
        "role-check",
        "role check",
        "balm/core/web.py",
        "if not role_at_least(user.role, role):",
        "if False:",
        ["tests/core/test_web.py::test_role_gates"],
    ),
    (
        "json-cap",
        "JSON body cap",
        "balm/core/web.py",
        "if len(buf) > JSON_MAX_BYTES:",
        "if False:",
        ["tests/core/test_web.py::test_json_body_cap_1mb"],
    ),
    (
        "upload-cap",
        "upload cap",
        "balm/core/web.py",
        "if total > cap:",
        "if False:",
        ["tests/core/test_web.py::test_upload_cap"],
    ),
    # ---- CORE-C continuation (ERRATA E9 + ANCHOR requests) ----
    (
        "blob-verify-hash",
        "blob-verify hash check",
        "balm/core/cli.py",
        "return 0 if meta.sha256 == digest else 3",
        "return 0",
        ["tests/core/test_e9.py::test_blob_verify_hash_mismatch_exit_3"],
    ),
    (
        "preauth-origin",
        "Origin on pre-auth POST",
        "balm/core/security.py",
        '    origin = headers.get("origin", "")\n'
        "    if origin != settings.public_origin:\n"
        '        return (False, "origin")\n'
        '    path = scope.get("path", "")\n'
        "    if path in AUTH_EXEMPT:\n"
        '        return (True, "")',
        '    path = scope.get("path", "")\n'
        "    if path in AUTH_EXEMPT:\n"
        '        return (True, "")\n'
        '    origin = headers.get("origin", "")\n'
        "    if origin != settings.public_origin:\n"
        '        return (False, "origin")',
        ["tests/core/test_e9.py::test_preauth_posts_without_origin_are_403",
         "tests/core/test_web.py::test_preauth_endpoints_bound_to_origin_only"],
    ),
    (
        "migration-conflict",
        "migration conflict raise",
        "balm/core/db.py",
        'raise ValueError(\n'
        '                    f"migration conflict: prefix {prefix!r} version {version} "\n'
        '                    "registered twice with different SQL"\n'
        "                )",
        "pass  # mutant: conflict silently ignored",
        ["tests/core/test_e9.py::test_register_migrations_conflicting_sql_raises"],
    ),
    (
        "anchor-egress",
        "anchor egress gate",
        "balm/core/config.py",
        'if self.anchor_mode == "prepare":\n            return',
        "if False:\n            return",
        ["tests/core/test_e9.py::test_anchor_egress_allowlist_gating"],
    ),
    (
        "health-probe-path",
        "health probe GET path",
        "balm/core/admin.py",
        '_reach(rc.settings.ai_base, "/health/liveliness")',
        '_reach(rc.settings.ai_base, "/health")',
        ["tests/core/test_e9.py::test_health_probes_get_paths_and_timeout"],
    ),
    # ---- CORE-FIX-D continuation (at-rest + degrade + new routes) ----
    (
        "replace-bypass",
        "audit_insert_guard continuity (QC-1)",
        "balm/core/db.py",
        "WHEN NEW.seq <> (SELECT COALESCE(MAX(seq), 0) + 1 FROM audit_log)\n"
        "  OR NEW.prev_hash IS NOT COALESCE(\n"
        "        (SELECT hash FROM audit_log WHERE seq = NEW.seq - 1),\n"
        "        '0000000000000000000000000000000000000000000000000000000000000000'\n"
        "     )",
        "WHEN 0",
        ["tests/core/test_corefix_d.py::test_replace_attack_blocked_by_"
         "continuity_guard",
         "tests/core/test_qcfix.py::TestQC1AuditReplaceBypass"
         "::test_insert_or_replace_is_blocked"],
    ),
    (
        "tail-deletion",
        "mirror-only tail diff (QC-2/QC-9)",
        "balm/core/audit.py",
        "mirror_only = {s for s in mirror if s >= from_seq} - db_seqs",
        "mirror_only = set()",
        ["tests/core/test_qcfix.py::TestQC2QC9MirrorDivergence"
         "::test_deleted_tail_row_detected",
         "tests/core/test_qcfix.py::TestQC2QC9MirrorDivergence"
         "::test_ghost_mirror_line_detected"],
    ),
    (
        "trigger-drop",
        "lane migration authorizer (QC-3)",
        "balm/core/db.py",
        "return sqlite3.SQLITE_DENY",
        "return sqlite3.SQLITE_OK",
        ["tests/core/test_qcfix.py::TestQC3LaneMigrationsCannotDropCoreGuards"
         "::test_drop_trigger_via_lane_migration_denied",
         "tests/core/test_qcfix.py::TestQC3LaneMigrationsCannotDropCoreGuards"
         "::test_lane_write_to_core_table_denied"],
    ),
    (
        "session-hash",
        "session id hashing at rest (QC-4)",
        "balm/core/sessions.py",
        'hashlib.sha256(sid.encode("utf-8")).hexdigest()',
        "sid",
        ["tests/core/test_qcfix.py::TestAtRestMigration"
         "::test_new_sessions_never_store_cookie_value"],
    ),
    (
        "totp-at-rest",
        "TOTP secret sealing (QC-5)",
        "balm/core/auth.py",
        'crypto.master_seal(secret.encode("ascii"), f"totp:{user_id}")',
        'secret.encode("ascii")',
        ["tests/core/test_qcfix.py::TestAtRestMigration"
         "::test_new_users_totp_sealed"],
    ),
    (
        "ai-base-degrade",
        "ConfigError -> AIUnavailable wrap (F-ORCH-7)",
        "balm/core/ai.py",
        'raise AIUnavailable(f"AI base URL is not configured: {e}") from None',
        "raise e",
        ["tests/core/test_qcfix.py::test_forch7_unconfigured_ai_degrades_cleanly",
         "tests/core/test_corefix_d.py::test_forch7_unparseable_ai_base_"
         "degrades_cleanly"],
    ),
    (
        "admin-route",
        "/admin shell route (F-ORCH-3)",
        "balm/core/web.py",
        'SRoute("/admin", _serve_shell("app.html", _PLACEHOLDER_APP),'
        ' methods=["GET"])',
        'SRoute("/admin-missing", _serve_shell("app.html", _PLACEHOLDER_APP),'
        ' methods=["GET"])',
        ["tests/core/test_qcfix.py::test_forch3_admin_page_served"],
    ),
    (
        "invite-peek",
        "invite peek 404 gate (F-UX-2)",
        "balm/core/auth.py",
        "    if invite is None:\n        return _invite_unusable(rc, token)",
        "    if False:\n        return _invite_unusable(rc, token)",
        ["tests/core/test_corefix_d.py::test_invite_peek_live_then_consumed_"
         "then_bogus",
         "tests/core/test_corefix_d.py::test_invite_peek_revoked_invite_is_404"],
    ),
    (
        "idx-reindex",
        "idx_<lane>_ REINDEX allow (INSIGHTS-C)",
        "balm/core/db.py",
        'arg1.startswith("idx_" + prefix + "_")',
        'arg1.startswith("idx_X_" + prefix + "_")',
        ["tests/core/test_corefix_d.py"
         "::test_lane_migration_idx_prefixed_index_allowed"],
    ),
    # ---- the sign-in code step: attempt limit + a wrong code keeps the challenge ----
    (
        "code-pause",
        "sign-in code pause",
        "balm/core/auth.py",
        "        if wait_s > 0:\n            raise _code_locked(wait_s)\n"
        "        _record_fail(CODE_KIND, user_id)",
        "        if False:\n            raise _code_locked(wait_s)\n"
        "        _record_fail(CODE_KIND, user_id)",
        ["tests/core/test_signin_code_limit.py"
         "::test_five_wrong_codes_pause_the_code_step_for_the_account"],
    ),
    (
        "code-count-first",
        "try counted first",
        "balm/core/auth.py",
        "    with db.tx(con):  # BEGIN IMMEDIATE: tries are taken one at a time",
        "    if True:",
        ["tests/core/test_signin_code_limit.py"
         "::test_tries_side_by_side_cannot_take_more_than_five"],
    ),
    (
        "code-clear",
        "password clears codes",
        "balm/core/auth.py",
        "    _clear_acct_fails(email)\n    if not row[\"totp_enrolled\"]:",
        "    _clear_acct_fails(email)\n    _code_passed(row[\"id\"])\n"
        "    if not row[\"totp_enrolled\"]:",
        ["tests/core/test_signin_code_limit.py"
         "::test_a_right_password_alone_does_not_clear_wrong_codes"],
    ),
    (
        "code-pause-hidden",
        "pause tells no email",
        "balm/core/auth.py",
        "    if not verify_password(row[\"password_hash\"], password):\n"
        "        _uniform_fail(rc, email, \"bad_credentials\")\n"
        "    _clear_acct_fails(email)",
        "    if _code_wait_s(row[\"id\"]) > 0:\n"
        "        raise _code_locked(_code_wait_s(row[\"id\"]))\n"
        "    if not verify_password(row[\"password_hash\"], password):\n"
        "        _uniform_fail(rc, email, \"bad_credentials\")\n"
        "    _clear_acct_fails(email)",
        ["tests/core/test_signin_code_limit.py"
         "::test_a_known_and_an_unknown_email_get_the_same_answer_at_the_password_step"],
    ),
    (
        "code-retry",
        "challenge kept",
        "balm/core/auth.py",
        "    ch = _peek_challenge(challenge, (\"totp\", \"enroll\"))",
        "    ch = _consume_challenge(challenge, (\"totp\", \"enroll\"))",
        ["tests/core/test_signin_code_limit.py"
         "::test_a_wrong_code_keeps_the_challenge_for_another_try"],
    ),
    (
        "code-spend",
        "challenge spent once",
        "balm/core/auth.py",
        "            if not _drop_challenge(challenge):\n"
        "                raise AuthRequired(\"invalid or expired challenge\")",
        "            if False:\n"
        "                raise AuthRequired(\"invalid or expired challenge\")",
        ["tests/core/test_signin_code_limit.py"
         "::test_a_wrong_code_keeps_the_challenge_for_another_try"],
    ),
    (
        "reauth-count-first",
        "re-check counted first",
        "balm/core/auth.py",
        "for kind in REAUTH_KINDS + (REAUTH_TRY,)),",
        "for kind in REAUTH_KINDS),",
        ["tests/core/test_reauth_limit.py"
         "::test_wrong_rechecks_sent_side_by_side_are_looked_at_five_times_at_most"],
    ),
]


def fresh_copy(rundir: Path) -> None:
    if rundir.exists():
        shutil.rmtree(rundir)
    rundir.mkdir(parents=True)
    shutil.copytree(ROOT / "balm", rundir / "balm")
    shutil.copytree(ROOT / "tests" / "core", rundir / "tests" / "core")
    shutil.copy(ROOT / "pyproject.toml", rundir / "pyproject.toml")


def apply_mutant(rundir: Path, rel: str, old: str, new: str) -> None:
    p = rundir / rel
    src = p.read_text(encoding="utf-8")
    n = src.count(old)
    if n != 1:
        raise SystemExit(f"mutant target not unique ({n} hits) in {rel}: {old[:60]!r}")
    p.write_text(src.replace(old, new), encoding="utf-8")


def run_tests(rundir: Path, node_ids: list[str]) -> tuple[int, str]:
    proc = subprocess.run(
        [str(VENV_PY), "-m", "pytest", "-q", "--no-header", "-p", "no:cacheprovider",
         *node_ids],
        cwd=rundir,
        capture_output=True,
        text=True,
        timeout=420,
        env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(rundir),
             "TMPDIR": str(rundir / "tmp"), "HOME": str(rundir / "tmp")},
    )
    tail = (proc.stdout + proc.stderr).strip().splitlines()
    return proc.returncode, tail[-1] if tail else ""


def main() -> int:
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / "tmp").mkdir(exist_ok=True)
    results = []
    for i, (name, guard, rel, old, new, node_ids) in enumerate(MUTANTS, 1):
        rundir = WORK / f"run-{i:02d}-{name}"
        fresh_copy(rundir)
        (rundir / "tmp").mkdir(exist_ok=True)
        try:
            apply_mutant(rundir, rel, old, new)
        except SystemExit as e:
            results.append((name, guard, "PATCH-ERROR", str(e)))
            continue
        rc, summary = run_tests(rundir, node_ids)
        # pytest exit 4/5 or a "no match" line = the kill test itself failed
        # to collect — that proves nothing about the mutant. Never count it.
        if rc in (4, 5) or "no match in any of" in (summary or ""):
            status = "COLLECT-ERROR"
        else:
            status = "KILLED" if rc != 0 else "ALIVE"
        results.append((name, guard, status, summary))
        shutil.rmtree(rundir, ignore_errors=True)
        print(f"{name:20s} {guard:18s} {status:7s} {summary}")

    alive = [r for r in results if r[2] != "KILLED"]
    print()
    print(f"{'mutant':20s} {'guard':18s} {'result':7s}")
    print("-" * 55)
    for name, guard, status, _ in results:
        print(f"{name:20s} {guard:18s} {status:7s}")
    print("-" * 55)
    print(f"total={len(results)} killed={len(results) - len(alive)} alive={len(alive)}")
    return 1 if alive else 0


if __name__ == "__main__":
    sys.exit(main())
