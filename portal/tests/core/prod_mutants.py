"""PROD-CORE-SOL guard mutants, ONLY on private owned-code overlays.

Run from the workspace with env -u PYTHONPATH PYTHONDONTWRITEBYTECODE=1
.venv/bin/python tests/core/prod_mutants.py. No network, delegation or git writes.
A kill requires pytest exit 1, actual assertion/test failures, and ZERO errors.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / "tmp/PROD-CORE-SOL/mutants"
PYTHON = ROOT / ".venv/bin/python"
M: list[dict[str, Any]] = []
P = "tests/core/test_prod_"


def add(name, module, old, new, tests, *, every=False):
    M.append(dict(name=name, module=module, old=old, new=new, tests=tests, every=every))


add("bookkeeping_dml", "db", 'ok = _name_ok(arg1) or (arg1 in _SCHEMA_TABLES and _trigger is None)', 'ok = _name_ok(arg1) or arg1 == "schema_migrations" or (arg1 in _SCHEMA_TABLES and _trigger is None)', [P + "migrations.py::test_action_guard_absence_is_observable"])
add("index_target", "db", 'ok = _name_ok(arg2) and (_index_ok(arg1) or autoindex)', 'ok = _index_ok(arg1) or autoindex', [P + "migrations.py::test_action_guard_absence_is_observable"])
add("trigger_target", "db", 'ok = _name_ok(arg1) and _name_ok(arg2)', 'ok = _name_ok(arg1)', [P + "migrations.py::test_action_guard_absence_is_observable"])
add("deferred_core_read", "db", 'ok = _trigger is None or _name_ok(arg1)', 'ok = True', [P + "migrations.py::test_ref7_lane_objects_cannot_target_core"])
add("deferred_compile", "db", '                    _validate_lane_objects(con, prefix)', '                    pass', [P + "migrations.py::test_ref7_lane_objects_cannot_target_core"])
add("reindex_target", "db", 'ok = _index_ok(arg1) and _name_ok(indexes.get(arg1))', 'ok = _index_ok(arg1)', [P + "migrations.py::test_lane_scope_and_function_denials"])
add("index_lane_namespace", "db", 'name.startswith("idx_" + prefix + "_")', 'name.startswith("idx_")', ["tests/core/test_corefix_d.py::test_lane_migration_foreign_idx_name_denied"])
add("own_alter_compat", "db", 'ok = arg1 == "main" and _name_ok(arg2)', 'ok = False', [P + "migrations.py::test_ref3_own_alter_functions_indexes_triggers_and_views_work"])
add("function_allowlist", "db", 'ok = name in _LANE_FUNCTIONS or (altering and name in _ALTER_FUNCTIONS)', 'ok = True', [P + "migrations.py::test_lane_scope_and_function_denials"])
add("internal_function_scope", "db", '(altering and name in _ALTER_FUNCTIONS)', '(name in _ALTER_FUNCTIONS)', [P + "migrations.py::test_action_guard_absence_is_observable"])
add("sequence_update_scope", "db", 'if altering and action == sqlite3.SQLITE_UPDATE and arg1 == "sqlite_sequence" and arg2 == "name":', 'if action == sqlite3.SQLITE_UPDATE and arg1 == "sqlite_sequence" and arg2 == "name":', [P + "migrations.py::test_action_guard_absence_is_observable"])
add("alter_destination_snapshot", "db", 'if prefix and _protected_schema(con, prefix) != protected:', 'if False:', [P + "migrations.py::test_own_alter_cannot_rename_into_foreign_namespace"])
M.append(dict(name="guard_definitions_and_targets", module="db", function="assert_core_triggers", body='def assert_core_triggers(con=None):\n    con = con or get_db()\n    con.executescript(_AUDIT_TRIGGER_SQL)\n', tests=[P + "migrations.py::test_ref4_shadowed_and_noop_guards_restored"]))
M.append(dict(name="guard_absence", module="db", function="assert_core_triggers", body='def assert_core_triggers(con=None):\n    return\n', tests=[P + "migrations.py::test_ref4_absent_guards_healed"]))
add("recursive_trigger_pragma", "db", 'con.execute("PRAGMA recursive_triggers=ON")', 'con.execute("PRAGMA recursive_triggers=OFF")', [P + "migrations.py::test_recursive_trigger_layer_is_present"])
add("insert_prev_link", "db", '  OR NEW.prev_hash IS NOT COALESCE(', '  OR 0 AND NEW.prev_hash IS NOT COALESCE(', ["tests/core/test_qcfix.py::TestQC1AuditReplaceBypass::test_continuity_trigger_rejects_bad_prev_hash_and_gaps"])
add("mirror_corruption", "audit", '        return VerifyResult(False, 0, from_seq)\n    prev_hash =', '        pass\n    prev_hash =', [P + "audit.py::test_ref8_mirror_tampering_never_skipped[corrupt_tail]"])
add("mirror_duplicate", "audit", 'if seq in mirror:', 'if False:', [P + "audit.py::test_ref8_mirror_tampering_never_skipped[duplicate]"])
add("mirror_missing", "audit", 'if line is None or line != canonical(full):', 'if line is not None and line != canonical(full):', [P + "audit.py::test_ref8_mirror_tampering_never_skipped[missing_line]"])
add("mirror_deleted_tail", "audit", 'if mirror_only:', 'if False:', [P + "audit.py::test_ref8_mirror_tampering_never_skipped[db_tail_deleted]"])
add("mirror_sequence_type", "audit", 'if type(seq) is not int or seq < 1:', 'if seq is None:', [P + "audit.py::test_ref8_mirror_tampering_never_skipped[negative_seq]", P + "audit.py::test_ref8_mirror_tampering_never_skipped[bool_seq]"])
add("chain_previous_link", "audit", 'if row["seq"] != expected_seq or row["prev_hash"] != prev_hash:', 'if row["seq"] != expected_seq:', [P + "audit.py::test_recomputed_row_and_mirror_cannot_hide_broken_link"])
add("proxy_server_boundary", "cli", 'proxy_headers=False,', 'proxy_headers=True,', [P + "security.py::test_qs1_server_never_implicitly_trusts_forwarding"])
add("proxy_peer_trust", "security", 'if not networks or not any(address in n for n in networks):', 'if not networks:', [P + "security.py::test_qs1_forwarded_chain_requires_explicit_trusted_peer"])
add("proxy_chain_direction", "security", 'for address in reversed(chain):', 'for address in chain:', [P + "security.py::test_qs1_forwarded_chain_requires_explicit_trusted_peer"])
add("password_policy_bound", "auth", 'if len(password) > MAX_PASSWORD_LEN:', 'if False:', [P + "security.py::test_qs3_existing_password_guards"])
add("password_login_bound", "auth", 'if not isinstance(body.get("password"), str) or len(password) > MAX_PASSWORD_LEN:', 'if False:', [P + "security.py::test_qs3_password_bound_applies_before_login_argon2"])
add("password_verify_bound", "auth", 'if not isinstance(password, str) or len(password) > MAX_PASSWORD_LEN:', 'if False:', [P + "security.py::test_verify_password_never_hashes_oversized_input"])
add("password_whitespace", "auth", 'if not low.strip():', 'if False:', [P + "security.py::test_qs3_existing_password_guards"])
add("password_doubled_roots", "auth", 'if len(root) >= 4 and low.count(root) >= 2:', 'if False:', [P + "security.py::test_qs3_existing_password_guards"])
M.append(dict(name="reset_atomic_consumption", module="auth", transform="reset_nonatomic", tests=[P + "security.py::test_qs4_reset_password_update_failure_does_not_burn_link"]))
add("reset_weak_policy", "auth", '    check_password_policy(password, email=user_row["email"])', '    pass', ["tests/core/test_qcfix.py::test_qs4_weak_password_does_not_burn_reset_link"])
add("totp_atomic_replay", "auth", ' AND totp_step_used<? AND totp_enrolled=? AND disabled=0', ' AND ?>0 AND totp_enrolled=? AND disabled=0', [P + "security.py::test_totp_replay_claim_is_atomic"])
M.append(dict(name="enroll_step_consumption", module="auth", transform="enroll_no_claim", tests=[P + "security.py::test_enroll_confirm_records_used_totp_step"]))
add("recovery_single_use", "auth", 'UPDATE recovery_codes SET used=1 WHERE id=? AND used=0', 'UPDATE recovery_codes SET used=0 WHERE id=? AND used=0', [P + "security.py::test_qs2_casefolded_recovery_remains_single_use"])
add("csrf_token_match", "security", 'hmac.compare_digest(token.encode("utf-8"), session_row["csrf"].encode("utf-8"))', 'hmac.compare_digest(token.encode("utf-8"), token.encode("utf-8"))', ["tests/core/test_web.py::test_post_with_wrong_csrf_is_403"])
add("origin_match", "security", 'if origin != settings.public_origin:', 'if False:', ["tests/core/test_web.py::test_preauth_endpoints_bound_to_origin_only"])
add("request_error_redaction", "web", 'logging.getLogger("balm.error").error("request_failed")', '__import__("traceback").print_exc()', [P + "security.py::test_production_errors_and_unknown_paths_never_log_content"])
add("unmatched_path_redaction", "security", 'or "<unmatched>"', 'or scope.get("path", "?")', [P + "security.py::test_production_errors_and_unknown_paths_never_log_content"])
add("job_error_redaction", "jobs", '        except Exception:  # db not ready yet; never dump exception/request values\n            print("balm.jobs worker: claim_failed", file=sys.stderr)', '        except Exception as e:\n            print(str(e), file=sys.stderr)', [P + "security.py::test_job_claim_error_never_logs_exception_values"])
M.append(dict(name="api_404_envelope", module="web", function="_http_exception", body='async def _http_exception(request, exc):\n    return Response("Not Found", status_code=exc.status_code, media_type="text/plain")\n', tests=[P + "security.py::test_qs7_api_404_always_json"]))
add("multipart_completion", "web", 'if not parser.finished:', 'if False:', [P + "security.py::test_qs6_truncated_batch_never_accepts_completed_prefix"])
add("multipart_wire_cap", "web", 'if wire_size > cap + JSON_MAX_BYTES:', 'if False:', [P + "security.py::test_qs6_wire_budget_stops_stream_before_spooling_entire_body"])
add("multipart_file_cap", "web", 'if total > cap:', 'if False:', [P + "security.py::test_qs6_file_budget_is_independent_of_wire_overhead"])
add("ai_role_no_fallback", "ai", 'if role not in ("chat", "reason"):', 'if False:', [P + "ai.py::test_unknown_or_nonchat_roles_never_fall_back"])
M.append(dict(name="egress_redirect_hops", module="ai", transform="redirect_ungated", tests=[P + "ai.py::test_every_redirect_hop_is_gated_and_environment_proxy_disabled"]))
add("egress_no_environment_proxy", "ai", 'trust_env=False', 'trust_env=True', [P + "ai.py::test_every_redirect_hop_is_gated_and_environment_proxy_disabled"])
add("voice_redirect_loopback", "ai", 'if local_only and not is_local_voice_base(current):', 'if False:', [P + "ai.py::test_voice_redirect_remains_loopback_even_when_remote_allowlisted"])
add("redirect_credential_scope", "ai", 'if urlsplit(destination)[:2] != urlsplit(current)[:2]:', 'if False:', [P + "ai.py::test_cross_origin_redirect_does_not_forward_authorization"])
add("egress_http_schemes", "config", 'parts.scheme not in ("http", "https") or not host', 'False or not host', [P + "ai.py::test_malformed_destinations_fail_before_transport"])
add("egress_userinfo", "config", 'or parts.username is not None or parts.password is not None or parts.fragment', 'or parts.fragment', [P + "ai.py::test_malformed_destinations_fail_before_transport"])
add("vision_thinking_off", "ai", '"chat_template_kwargs": {"enable_thinking": False}', '"chat_template_kwargs": {"enable_thinking": True}', [P + "ai.py::test_vision_localmodel_thinking_off_and_distinct_roles"])
add("model_fallbacks_disabled", "ai", '"disable_fallbacks": True', '"disable_fallbacks": False', [P + "ai.py::test_role_pins_and_fallbacks_disabled_on_every_ai_call"], every=True)
M.append(dict(name="response_model_identity", module="ai", function="_check_response_model", body='def _check_response_model(data, model):\n    return\n', tests=[P + "ai.py::test_vision_missing_or_wrong_model_fails_closed"]))
add("vision_cache_bypass", "ai", '"Cache-Control": "no-cache"', '"Cache-Control": "max-age=3600"', [P + "ai.py::test_role_pins_and_fallbacks_disabled_on_every_ai_call"])
add("vision_no_reasoning_substitute", "ai", 'text = msg.get("content") or ""  # vision thinking is OFF, never substitute reasoning', 'text = msg.get("content") or msg.get("reasoning") or ""', [P + "ai.py::test_vision_empty_content_does_not_substitute_reasoning"])
add("remote_media_egress", "ai", 'if part.get("type") != "image_url" or not image.startswith("data:image/"):', 'if False:', [P + "ai.py::test_remote_message_images_refused_before_engine_can_fetch"])
add("model_pin_config", "config", 'if self.ai_chat_model not in CHAT_MODEL_PINS:', 'if False:', [P + "ai.py::test_role_pins_are_explicit_validated_env"])
add("mic_locality", "security", 'self.local_mic = (is_local_voice_base(settings.asr_base)', 'self.local_mic = (bool(settings.asr_base)', [P + "ai.py::test_mic_permission_requires_configured_allowlisted_local_asr"])
add("mic_allowlist", "security", 'and host_port_of(settings.asr_base) in {h.lower() for h in settings.ai_allowlist})', ')', [P + "ai.py::test_mic_permission_requires_configured_allowlisted_local_asr"])
add("voice_config_loopback", "config", 'not is_local_voice_base(base) or host_port_of(base) not in allow', 'host_port_of(base) not in allow', [P + "ai.py::test_voice_nonlocal_or_ambiguous_config_rejected"])
add("voice_config_allowlist", "config", 'not is_local_voice_base(base) or host_port_of(base) not in allow', 'not is_local_voice_base(base)', [P + "ai.py::test_voice_requires_separate_explicit_allowlist_entry"])
add("crypto_tombstone", "crypto", 'if user is None or shredded is not None:', 'if user is None:', [P + "crypto.py::test_shred_cannot_race_first_key_creation"])
M.append(dict(name="crypto_creation_race", module="crypto", transform="crypto_nonatomic", tests=[P + "crypto.py::test_shred_cannot_race_first_key_creation"]))
for module, writer in (("blobs", "blob"), ("timeline", "timeline"), ("jobs", "job")):
    add("stale_key_" + writer, module, '            crypto.require_active_user(user_id, con)' if module == "blobs" else '        crypto.require_active_user(user_id, con)', '            pass' if module == "blobs" else '        pass', [P + f"crypto.py::test_stale_request_key_cannot_repopulate_after_shred[{writer}]"])
add("job_claim_disabled", "jobs", " WHERE j.status='queued' AND u.disabled=0", " WHERE j.status='queued'", [P + "lifecycle.py::test_dead_user_cannot_submit_or_claim_queued_job[disabled]"])
add("job_claim_shredded", "jobs", '            " AND NOT EXISTS (SELECT 1 FROM user_shredded s WHERE s.user_id=j.user_id)"', '            ""', [P + "lifecycle.py::test_dead_user_cannot_submit_or_claim_queued_job[shredded]"])
add("delete_running_jobs", "auth", 'if con.execute("SELECT 1 FROM jobs WHERE user_id=? AND status=\'running\'", (rc.user.id,)).fetchone():', 'if False:', [P + "lifecycle.py::test_running_job_blocks_delete_until_worker_releases_cached_key"])
add("delete_hook_failure", "auth", 'raise ApiError("deletion_unavailable", 503, "account cleanup unavailable; retry later") from None', 'pass', [P + "lifecycle.py::test_cleanup_hook_failure_rolls_back_before_shred"])
add("delete_hook_transaction", "auth", '    with db.tx(con):\n        # A worker owns', '    if True:\n        # A worker owns', [P + "lifecycle.py::test_cleanup_hook_failure_rolls_back_before_shred"])
add("startup_before_workers", "web", '        for lane in lanes:\n            if lane.on_startup:\n                lane.on_startup()\n        # Data-at-rest backfills must complete before queued work can read\n        # legacy rows. A failed startup hook must not leave workers running.\n        jobs_mod.start(app_ref["app"])', '        jobs_mod.start(app_ref["app"])\n        for lane in lanes:\n            if lane.on_startup:\n                lane.on_startup()', [P + "lifecycle.py::test_startup_backfill_precedes_worker_start", P + "lifecycle.py::test_failed_backfill_never_starts_workers"])
add("hashed_sessions", "sessions", 'return hashlib.sha256(sid.encode("utf-8")).hexdigest()', 'return sid', ["tests/core/test_qcfix.py::TestAtRestMigration::test_new_sessions_never_store_cookie_value"])
add("blob_user_isolation", "blobs", 'if row is None or row["user_id"] != user_id:', 'if row is None:', ["tests/core/test_web.py::test_404_not_403_for_other_users_objects"])
add("audit_free_text", "audit", '_META_VAL_RE = re.compile(r"^[A-Za-z0-9_.:\\-]{1,64}$")', '_META_VAL_RE = re.compile(r"^.*$", re.S)', ["tests/core/test_audit.py::test_meta_value_rules"])


def function_node(source, name):
    matches = [n for n in ast.walk(ast.parse(source)) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name]
    if len(matches) != 1:
        raise ValueError(f"function target {name} not unique")
    return matches[0]


def replace_function(source, name, text):
    node = function_node(source, name)
    lines = source.splitlines(keepends=True)
    indent = " " * node.col_offset
    replacement = "\n".join(indent + line if line else line for line in text.strip().splitlines()) + "\n"
    return "".join(lines[:node.lineno - 1]) + replacement + "".join(lines[node.end_lineno:])


def transform(source, name):
    if name == "redirect_ungated":
        return source.replace('            _check_allowed(current)\n', '').replace('                _check_allowed(destination)\n', '')
    if name == "enroll_no_claim":
        node = function_node(source, "h_enroll_confirm")
        text = ast.unparse(node).replace('okv = _verify_user_totp(user_row[\'id\'], get_totp_secret(user_row), code, enrolling=True)', 'okv, _ = totp.verify(get_totp_secret(user_row), code)')
        if text == ast.unparse(node):
            raise ValueError("enrollment target missing")
        return replace_function(source, "h_enroll_confirm", text)
    if name == "reset_nonatomic":
        node = function_node(source, "h_reset_accept")
        with_node = next(n for n in node.body if isinstance(n, ast.With))
        index = next(i for i, n in enumerate(with_node.body) if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call) and getattr(n.value.func, "id", "") == "_consume_challenge")
        moved = with_node.body[index:index + 2]
        del with_node.body[index:index + 2]
        node.body[node.body.index(with_node):node.body.index(with_node)] = moved
        return replace_function(source, "h_reset_accept", ast.unparse(node))
    if name == "crypto_nonatomic":
        return replace_function(source, "for_user", '''def for_user(self, user_id):
    con = db.get_db()
    if con.execute("SELECT 1 FROM user_shredded WHERE user_id=?", (user_id,)).fetchone():
        raise KeyShredded("shredded")
    row = con.execute("SELECT wrapped FROM user_keys WHERE user_id=?", (user_id,)).fetchone()
    if row is None:
        with db.tx(con):
            row = con.execute("SELECT wrapped FROM user_keys WHERE user_id=?", (user_id,)).fetchone()
            if row is None:
                udk = os.urandom(_KEY)
                con.execute("INSERT INTO user_keys(user_id,wrapped,created) VALUES(?,?,?)", (user_id, _wrap_master(udk, f"udk:{user_id}"), db.now_iso()))
                return UserKey(udk)
    return UserKey(_unwrap_master(row["wrapped"], f"udk:{user_id}"))
''')
    raise ValueError("unknown transformation")


def snapshot(destination):
    (destination / "balm/core").mkdir(parents=True)
    (destination / "tests/core").mkdir(parents=True)
    (destination / "tmp").mkdir()
    for path in (ROOT / "balm/core").glob("*.py"):
        if not path.name.startswith("onboard_"):
            shutil.copy2(path, destination / "balm/core" / path.name)
    for path in (ROOT / "tests/core").glob("*.py"):
        if not path.name.startswith("test_onboard_"):
            shutil.copy2(path, destination / "tests/core" / path.name)
    for rel in ("balm/__init__.py", "balm/testing.py"):
        shutil.copy2(ROOT / rel, destination / rel)
    # Read-only import fallback for excluded onboarding modules and sibling lanes.
    # No sibling source is copied or mutated.
    for rel, fallback in (("balm/__init__.py", ROOT / "balm"), ("balm/core/__init__.py", ROOT / "balm/core")):
        with (destination / rel).open("a") as stream:
            stream.write(f"\n__path__.append({str(fallback)!r})\n")
    shutil.copy2(ROOT / "tmp/PROD-CORE-SOL/offline_wall.py", destination / "offline_wall.py")
    with (destination / "offline_wall.py").open("a") as stream:
        stream.write('\ndef pytest_sessionstart(session):\n    import balm.core.db\n    from pathlib import Path\n    assert Path(balm.core.db.__file__).resolve().parent == Path(__file__).resolve().parent / "balm/core"\n')
    (destination / "pytest.ini").write_text("[pytest]\npythonpath = .\n")


def run(destination, node_ids, label) -> dict[str, Any]:
    xml_path = WORK / f"{label}.xml"
    command = [str(PYTHON), "-m", "pytest", *node_ids, "-q", "-p", "no:cacheprovider", "-p", "offline_wall", "--tb=no", "-c", str(destination / "pytest.ini"), f"--junitxml={xml_path}"]
    env = {"PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1", "TMPDIR": str(destination / "tmp"), "HOME": str(destination / "tmp")}
    proc = subprocess.run(command, cwd=destination, env=env, capture_output=True, text=True, timeout=120)
    (WORK / f"{label}.log").write_text(proc.stdout + proc.stderr)
    suites = ET.parse(xml_path).getroot().iter("testsuite") if xml_path.exists() else []
    counts = {name: 0 for name in ("tests", "failures", "errors", "skipped")}
    for suite in suites:
        for key in counts:
            counts[key] += int(suite.get(key, 0))
    return dict(exit_code=proc.returncode, counts=counts, command=command, cwd=str(destination), log=str(WORK / f"{label}.log"))


def main():
    WORK.mkdir(parents=True, exist_ok=True)
    owned = sorted(p for p in (ROOT / "balm/core").glob("*.py") if not p.name.startswith("onboard_"))
    before = {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in owned}
    (WORK / "source-hashes.json").write_text(json.dumps(before, indent=2) + "\n")
    selected = sys.argv[1:]
    mutants = [m for m in M if not selected or m["name"] in selected]
    control = WORK / "tree-control"
    if control.exists():
        shutil.rmtree(control)
    snapshot(control)
    controls = [P + name + ".py" for name in ("migrations", "audit", "security", "ai", "lifecycle", "crypto")]
    controls += sorted({node for m in mutants for node in m["tests"] if not node.startswith(P)})
    baseline = run(control, controls, "control")
    print("CONTROL", json.dumps(baseline, sort_keys=True), flush=True)
    if baseline["exit_code"] != 0 or baseline["counts"]["errors"] or baseline["counts"]["failures"]:
        return 2
    results = []
    for number, mutant in enumerate(mutants, 1):
        name = mutant["name"]
        destination = WORK / f"tree-{number:03d}-{name}"
        if destination.exists():
            shutil.rmtree(destination)
        shutil.copytree(control, destination)
        path = destination / "balm/core" / (mutant["module"] + ".py")
        try:
            source = path.read_text()
            if "transform" in mutant:
                changed = transform(source, mutant["transform"])
            elif "function" in mutant:
                changed = replace_function(source, mutant["function"], mutant["body"])
            else:
                hits = source.count(mutant["old"])
                if not hits or (hits != 1 and not mutant["every"]):
                    raise ValueError(f"target hits={hits}")
                changed = source.replace(mutant["old"], mutant["new"])
            if changed == source:
                raise ValueError("mutant made no change")
            ast.parse(changed)
            path.write_text(changed)
            result = run(destination, mutant["tests"], name)
            result.update(name=name, module=mutant["module"], mutation_sha256=hashlib.sha256(changed.encode()).hexdigest())
            result["status"] = "KILLED" if result["exit_code"] == 1 and result["counts"]["failures"] > 0 and result["counts"]["errors"] == 0 else "ALIVE" if result["exit_code"] == 0 else "INVALID"
        except Exception as exc:
            result = dict(name=name, status="INVALID", error=str(exc))
        results.append(result)
        print(name, result["status"], result.get("exit_code"), result.get("counts"), flush=True)
        (WORK / "results.json").write_text(json.dumps(dict(control=baseline, mutants=results), indent=2) + "\n")
    after = {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in owned}
    stable = before == after
    totals = dict(total=len(results), killed=sum(r["status"] == "KILLED" for r in results), alive=sum(r["status"] == "ALIVE" for r in results), invalid=sum(r["status"] == "INVALID" for r in results), source_unchanged=stable)
    (WORK / "summary.json").write_text(json.dumps(totals, indent=2) + "\n")
    print(json.dumps(totals, sort_keys=True))
    return 0 if stable and totals["killed"] == totals["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
