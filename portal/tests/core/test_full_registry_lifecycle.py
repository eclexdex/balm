"""Synthetic full-registry production lifecycle regression witnesses (no sockets)."""
from dataclasses import replace
from contextlib import contextmanager
from pathlib import Path
import json
import re
import runpy
import subprocess
import threading
import time

import pytest
from starlette.testclient import TestClient

from balm import lanes
from balm.core import audit, auth, crypto, db, jobs, totp
from balm.core.web import create_app
from balm.lanes.watch import engine as watch
from balm.testing import make_harness


WATCH_ITEM = {"title": "Synthetic lifecycle item", "category": "other", "cadence_n": 1,
              "cadence_unit": "m", "anchor_date": "2026-01-01", "note": "Synthetic only"}


@pytest.fixture
def production():
    h = make_harness(lanes=lanes.load_lanes())
    try:
        h.client.__exit__(None, None, None)
        h.settings = replace(h.settings, env="prod", public_origin="https://lifecycle.fixture.test",
                             ai_base="", lit_base="", ai_key_file="")
        h.app = create_app(h.settings, lanes=lanes.load_lanes())
        h.app.state.ai, h.app.state.lit = h.fake_ai, h.fake_lit
        h.client = TestClient(h.app, base_url=h.settings.public_origin)
        h.client.__enter__()
        assert [lane.id for lane in h.app.state.lanes] == lanes.ENABLED
        assert h.settings.env == "prod"
        yield h
    finally:
        h.close()


def credentials(ac):
    factor = totp.generate_secret()  # disposable synthetic factor only
    auth.set_totp_secret(ac.user["id"], factor)
    return {"password": "correct-horse-battery-9", "code": totp.totp_at(factor, int(time.time()))}


def watch_counts(uid):
    return {table: db.get_db().execute(f"SELECT count(*) FROM {table} WHERE user_id=?", (uid,)).fetchone()[0]
            for table in ("watch_items", "watch_events")}


def test_prod_delete_physically_cleans_watch_and_preserves_tenant(production):
    owner, other = production.login(), production.login()
    for ac in (owner, other):
        response = ac.post("/api/watch/items", json=WATCH_ITEM)
        assert response.status_code == 200, response.text
        iid = response.json()["data"]["item"]["id"]
        assert ac.post(f"/api/watch/items/{iid}/done", json={"done_date": "2026-01-02"}).status_code == 200
    uid = owner.user["id"]
    assert watch_counts(uid) == {"watch_items": 1, "watch_events": 1}
    before = watch_counts(other.user["id"])
    result = owner.post("/api/account/delete", json=credentials(owner))
    assert result.status_code == 200, result.text
    assert result.json()["data"]["deleted"] is True
    assert not crypto.keyring.has_key(uid)
    assert owner.get("/api/auth/session").status_code == 401
    assert watch_counts(other.user["id"]) == before
    assert watch_counts(uid) == {"watch_items": 0, "watch_events": 0}


@pytest.mark.parametrize("state", ["deleted", "disabled"])
def test_cached_watch_writer_refuses_dead_owner(production, state):
    owner = production.login()
    uid = owner.user["id"]
    cached = watch.Store(uid, db.get_db(), crypto.keyring.for_user(uid))
    if state == "deleted":
        assert owner.post("/api/account/delete", json=credentials(owner)).status_code == 200
    else:
        db.get_db().execute("UPDATE users SET disabled=1 WHERE id=?", (uid,))
    with pytest.raises(crypto.KeyShredded):
        cached.create(WATCH_ITEM)
    assert watch_counts(uid) == {"watch_items": 0, "watch_events": 0}


def test_real_inflight_watch_http_cannot_write_after_delete(production, monkeypatch):
    owner = production.login()
    uid = owner.user["id"]
    acquired, release = threading.Event(), threading.Event()
    original = watch.Store.create
    responses, errors = [], []

    def paused(store, body):
        if store.uid == uid:
            assert store.ukey is not None  # actual rc.ukey and _store already acquired
            acquired.set()
            assert release.wait(10), "synthetic synchronization timeout"
        return original(store, body)

    def request():
        try:
            responses.append(owner.post("/api/watch/items", json=WATCH_ITEM))
        except Exception as exc:
            errors.append(exc)

    monkeypatch.setattr(watch.Store, "create", paused)
    thread = threading.Thread(target=request, name="synthetic-late-watch")
    thread.start()
    try:
        assert acquired.wait(5)
        result = owner.post("/api/account/delete", json=credentials(owner))
        assert result.status_code == 200, result.text
        assert not crypto.keyring.has_key(uid)
        assert owner.get("/api/auth/session").status_code == 401
        release.set()
        thread.join(10)
        assert not thread.is_alive()
        assert not errors, errors
        assert len(responses) == 1
        assert responses[0].status_code != 200, responses[0].text
        assert watch_counts(uid) == {"watch_items": 0, "watch_events": 0}
    finally:
        release.set()
        thread.join(10)
        assert not thread.is_alive()


def test_production_watch_demo_refused_before_insert(production):
    owner = production.login()
    response = owner.post("/api/watch/demo-seed", json={"force": True})
    assert watch_counts(owner.user["id"]) == {"watch_items": 0, "watch_events": 0}
    assert response.status_code == 403, response.text
    assert response.json()["error"]["code"] == "demo_disabled"


# Independent inventory, not imported from the cleanup implementation. Both
# denormalized owners and indirect children are populated below. No guesses
# about ownership from an id/author column or a lane prefix at delete time.
OWNED_TABLES = {
    table: "user_id" for table in (
        "imaging_studies", "imaging_series", "imaging_instances", "imaging_frames",
        "imaging_notes", "imaging_drafts", "imaging_concordance", "labs_reports",
        "labs_facts", "labs_prefs", "labs_secrets", "meds_secrets", "imaging_secrets",
        "insights_secrets", "advocacy_secrets", "library_secrets",
        "genomics_files", "genomics_variants",
        "genomics_rna_sets", "genomics_comparisons", "genomics_pgx_reports", "genomics_secrets",
        "swarm_runs", "meds_list", "meds_adherence", "meds_checks", "meds_lookups",
        "library_items", "library_notes",
        "case_cases", "case_steps", "case_links", "case_notes", "case_sheets",
        "visit_visits", "visit_attachments", "visit_followups", "interview_sessions",
        "interview_turns", "records_atlas", "records_atlas_vectors", "records_documents", "records_items", "trials_saved",
        "trials_case_links", "watch_items", "watch_events", "proof_pack_downloads",
        "insights_runs", "insights_flags", "insights_explains", "careteam_people",
        "careteam_allows", "careteam_packs", "litteam_runs", "onboard_tune_state",
        "onboard_tune_snapshots", "onboard_tune_reminders", "timeline_events",
        "advocacy_profile", "advocacy_requests", "advocacy_items", "advocacy_letters",
        "advocacy_log", "ask_desk", "ask_turns", "onboard_flow_progress", "helper_threads", "helper_support",
    )
}
OWNED_TABLES["interview_reviews"] = "owner_id"
# sharing one interview with one named clinician (security review M1)
OWNED_TABLES["interview_allows"] = "owner_id"
OWNED_TABLES["interview_looks"] = "owner_id"
for private_table in ("interview_conversation_link", "interview_conversation_receipts", "interview_conversation_next"):
    OWNED_TABLES[private_table] = "user_id"
OWNED_TABLES["interview_share_codes"] = "user_id"
OWNED_TABLES["interview_share_notice"] = "user_id"


def populate_all_owned_tables(uid):
    """Explicit synthetic storage fixtures; valid FKs and owner-sealed values.

    These exercise physical cleanup, not readers. Behavioral writer witnesses
    separately use real Store methods and their real per-row AADs.
    """
    con = db.get_db()
    key = crypto.keyring.for_user(uid)
    now = db.now_iso()
    rid = lambda table: f"synthetic_{table}_{uid}"
    enc = key.seal_json({"synthetic": True}, f"lifecycle_fixture:{uid}")
    stamp = {"created": now, "updated": now}
    rows = {
        # Security review H5: clinical columns are sealed. The old plain columns
        # hold their blank (or the row's own id, where they are NOT NULL UNIQUE)
        # and the database refuses anything else; each lane that tags values
        # has a key table (<lane>_secrets), cleaned up like the rest.
        "imaging_studies": dict(study_uid=rid("imaging_studies"), facts_enc=enc, uid_tag=enc[:16], created=now, meta_enc=enc),
        "imaging_series": dict(study_id=rid("imaging_studies"), series_uid=rid("imaging_series"), modality="", facts_enc=enc, uid_tag=enc[:16], created=now, meta_enc=enc),
        "imaging_instances": dict(series_id=rid("imaging_series"), sop_uid=rid("imaging_instances"), facts_enc=enc, uid_tag=enc[:16], dicom_blob=rid("blob"), created=now, meta_enc=enc),
        "imaging_secrets": dict(index_key_enc=enc),
        "labs_secrets": dict(index_key_enc=enc),
        "meds_secrets": dict(index_key_enc=enc),
        "imaging_frames": dict(instance_id=rid("imaging_instances"), frame=0, blob_id=rid("blob"), created=now),
        "imaging_notes": dict(study_id=rid("imaging_studies"), note_enc=enc, **stamp),
        "imaging_drafts": dict(study_id=rid("imaging_studies"), draft_enc=enc, created=now),
        "imaging_concordance": dict(study_id=rid("imaging_studies"), result_enc=enc, created=now),
        "labs_reports": dict(source_kind="manual", status="done", payload_enc=enc, created=now),
        "labs_facts": dict(report_id=rid("labs_reports"), group_key="", facts_enc=enc, payload_enc=enc, **stamp),
        "labs_prefs": dict(payload_enc=enc, updated=now),
        "genomics_files": dict(kind="vcf", name="", blob_id=rid("blob"), payload_enc=enc, **stamp),
        "genomics_variants": dict(file_id=rid("genomics_files"), payload_enc=enc),
        "genomics_rna_sets": dict(name="", units="", samples="[]", blob_id=rid("blob"), payload_enc=enc, created=now),
        "genomics_comparisons": dict(set_id=rid("genomics_rna_sets"), group_a="[]", group_b="[]", blob_id=rid("blob"), payload_enc=enc, created=now),
        "genomics_pgx_reports": dict(table_version="synthetic", n_actionable=0, blob_id=rid("blob"), created=now),
        "genomics_secrets": dict(index_key_enc=enc),
        "swarm_runs": dict(status="held", payload_enc=enc, **stamp),
        "meds_list": dict(start_day="", days_enc=enc, detail_enc=enc, created_day="2026-01-01", updated_day="2026-01-01"),
        "meds_adherence": dict(med_id=rid("meds_list"), day=rid("meds_adherence"), day_enc=enc, day_tag=enc[:16]),
        "meds_checks": dict(day="2026-01-03", body_enc=enc),
        "meds_lookups": dict(tag=rid("tag"), day="2026-01-03", body_enc=enc),
        "library_items": dict(doc_id=rid("library_items"), facts_enc=enc, doc_tag=enc[:16], meta_enc=enc, **stamp),
        "insights_secrets": dict(index_key_enc=enc),
        "advocacy_secrets": dict(index_key_enc=enc),
        "library_secrets": dict(index_key_enc=enc),
        "library_notes": dict(item_id=rid("library_items"), body_enc=enc, **stamp),
        "case_cases": dict(created_by=uid, meta_enc=enc, **stamp),
        "case_steps": dict(case_id=rid("case_cases"), n=1, meta_enc=enc, updated=now),
        "case_links": dict(case_id=rid("case_cases"), step_n=1, kind="labs", ref_id="", facts_enc=enc, meta_enc=enc, created=now),
        "case_notes": dict(case_id=rid("case_cases"), body_enc=enc, **stamp),
        "case_sheets": dict(case_id=rid("case_cases"), version=1, payload_enc=enc, created=now),
        "visit_visits": dict(visit_date="", facts_enc=enc, detail_enc=enc, **stamp),
        "visit_attachments": dict(visit_id=rid("visit_visits"), blob_id=rid("blob"), created=now),
        "visit_followups": dict(visit_id=rid("visit_visits"), due="", facts_enc=enc, text_enc=enc, **stamp),
        "interview_conversation_link": dict(body_enc=enc),
        "interview_conversation_next": dict(body_enc=enc),
        "interview_conversation_receipts": dict(slot=rid("call"), body_enc=enc),
        "interview_sessions": dict(sess_enc=enc, **stamp),
        "interview_turns": dict(session_id=rid("interview_sessions"), idx=0, turn_enc=enc, created=now),
        "interview_reviews": dict(session_id=rid("interview_sessions"), rev_enc=enc, created=now),
        "interview_allows": dict(session_id=rid("interview_sessions"), recipient_id=rid("recipient"), consent_mark=0, created=now, expires=now),
        "interview_looks": dict(seq=int(uid[2:], 16) % 10**9),
        "interview_share_codes": dict(code_tag=rid("code_tag"), code_enc=enc, created=now),
        "interview_share_notice": dict(reason="named_person"),
        "records_atlas": dict(body_enc=enc),
        "records_atlas_vectors": dict(item_id=rid("records_documents"), prefix_enc=enc, full_enc=enc),
        "records_documents": dict(blob_id=rid("blob"), doc_kind="pdf", meta_enc=enc, **stamp),
        "records_items": dict(kind="problem", status="", facts_enc=enc, document_id=rid("records_documents"), payload_enc=enc, **stamp),
        "trials_saved": dict(data_enc=enc, **stamp),
        "trials_case_links": dict(saved_id=rid("trials_saved"), data_enc=enc, created=now),
        "watch_items": dict(category="other", anchor_date="", facts_enc=enc, cadence_n=1, cadence_unit="m", detail_enc=enc, **stamp),
        "watch_events": dict(item_id=rid("watch_items"), done_date="", facts_enc=enc, note_enc=enc, created=now),
        "proof_pack_downloads": dict(job_id=rid("job"), blob_id=rid("blob"), downloaded_at=now),
        "insights_runs": dict(computed_at=now, input_hash="", facts_enc=enc, n_flags=1, payload_enc=enc),
        "insights_flags": dict(kind="", facts_enc=enc, payload_enc=enc, **stamp),
        "insights_explains": dict(group_key="", facts_enc=enc, group_tag=enc[:16], model="synthetic", payload_enc=enc, created=now),
        "careteam_people": dict(detail_enc=enc, **stamp),
        "careteam_allows": dict(person_id=rid("careteam_people"), allowed_on="2026-01-01", expires_on="2027-01-01", detail_enc=enc, **stamp),
        "careteam_packs": dict(allow_id=rid("careteam_allows"), person_id=rid("careteam_people"), status="ready", detail_enc=enc, **stamp),
        "litteam_runs": dict(status="draft", payload_enc=enc, **stamp),
        "onboard_tune_state": dict(prefs_enc=enc, applied_at=now, updated=now),
        "onboard_tune_snapshots": dict(seq=1, snap_enc=enc, created=now),
        "onboard_tune_reminders": dict(rkey="synthetic", watch_item_id=rid("watch_items"), status="active", **stamp),
        "timeline_events": dict(card="watch", kind="done", occurred_at="", occurred_enc=enc, title_enc=enc,
                                ref_type="watch_item", ref_id=rid("watch_items"), created=now),
        "advocacy_profile": dict(detail_enc=enc, updated=now),
        "advocacy_requests": dict(kind="access", status="requested", facts_enc=enc,
                                  detail_enc=enc, **stamp),
        "advocacy_items": dict(origin="manual", gap_key=rid("advocacy_items"), kind="", facts_enc=enc,
                               gap_tag=enc[:16], request_id=rid("advocacy_requests"), detail_enc=enc, **stamp),
        "advocacy_letters": dict(request_id=rid("advocacy_requests"), kind="request",
                                 letter_date="", facts_enc=enc, body_enc=enc, **stamp),
        "advocacy_log": dict(request_id=rid("advocacy_requests"), kind="sent", day="", facts_enc=enc,
                             detail_enc=enc, created=now),
        "ask_desk": dict(body_enc=enc),
        "ask_turns": dict(thread_id=rid("ask_thread"), outcome="answered", created=now, body_enc=enc),
        "onboard_flow_progress": dict(step="consult", data_enc=enc, updated=now),
        "helper_threads": dict(created=now, updated=now, body_enc=enc),
        "helper_support": dict(created=now, updated=now, status="open", unread=0, body_enc=enc),
    }
    assert rows.keys() == OWNED_TABLES.keys()
    no_id = {"interview_conversation_link", "interview_conversation_next", "interview_conversation_receipts", "ask_desk", "records_atlas", "records_atlas_vectors", "labs_prefs", "genomics_secrets", "labs_secrets", "meds_secrets", "imaging_secrets", "insights_secrets", "advocacy_secrets", "library_secrets", "proof_pack_downloads", "onboard_tune_state", "onboard_tune_reminders", "genomics_variants", "timeline_events", "advocacy_profile", "onboard_flow_progress", "interview_looks", "interview_share_codes", "interview_share_notice"}
    with db.tx(con):
        for table, values in rows.items():
            values = {OWNED_TABLES[table]: uid, **values}
            if table not in no_id:
                values["id"] = rid(table)
            con.execute(f"INSERT INTO {table}({','.join(values)}) VALUES({','.join('?' for _ in values)})", tuple(values.values()))
    assert con.execute("PRAGMA foreign_key_check").fetchall() == []


def owned_snapshot(uid):
    con = db.get_db()
    return {table: [tuple(row) for row in con.execute(f"SELECT * FROM {table} WHERE {owner}=? ORDER BY rowid", (uid,))]
            for table, owner in OWNED_TABLES.items()}


def test_full_registry_populated_owner_erased_other_tenant_and_audit_retained(production):
    owner, other = production.login(), production.login()
    uid = owner.user["id"]
    for ac in (owner, other):
        populate_all_owned_tables(ac.user["id"])
    con = db.get_db()
    actual_owned = set()
    for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'"):
        name = row[0]
        if name.startswith(tuple(lane + "_" for lane in lanes.ENABLED + ["litteam", "onboard"])):
            columns = {r[1] for r in con.execute(f"PRAGMA table_info({name})")}
            if columns & {"user_id", "owner_id"}:
                actual_owned.add(name)
    assert actual_owned == OWNED_TABLES.keys(), "new owned schema requires explicit cleanup and population coverage"
    before = owned_snapshot(uid)
    assert all(len(rows) == 1 for rows in before.values())
    # The deleting account authored/referenced things owned by the other
    # tenant: those are NOT grounds to erase that tenant's rows.
    con.execute("UPDATE case_cases SET created_by=? WHERE user_id=?", (uid, other.user["id"]))
    con.execute("UPDATE records_items SET entered_by=? WHERE user_id=?", (uid, other.user["id"]))
    # (what a link points at is sealed: the other tenant's link points at the
    # deleting account's record inside its own sealed facts)
    from balm.lanes import atrest
    other_link = con.execute("SELECT id FROM case_links WHERE user_id=?", (other.user["id"],)).fetchone()["id"]
    con.execute("UPDATE case_links SET facts_enc=? WHERE id=? AND user_id=?",
                (atrest.seal(crypto.keyring.for_user(other.user["id"]), "case", "links", other.user["id"],
                             other_link, {"ref_id": f"synthetic_labs_reports_{uid}"}),
                 other_link, other.user["id"]))
    other_before = owned_snapshot(other.user["id"])
    con.execute("INSERT INTO trials_trials(nct_id,title,created,updated) VALUES('NCT00000001','Synthetic shared catalog',?,?)", (db.now_iso(), db.now_iso()))
    con.execute("INSERT INTO trials_meta(key,value) VALUES('synthetic','shared')")
    con.execute("INSERT INTO anchor_anchors(from_seq,to_seq,root_hex,payload_hex,mode,status,created) VALUES(1,1,?,'','prepare','prepared',?)", ("0" * 64, db.now_iso()))
    shared_before = {table: [tuple(r) for r in con.execute(f"SELECT * FROM {table}")]
                     for table in ("trials_trials", "trials_meta", "anchor_anchors", "consent_events", "audit_log")}
    response = owner.post("/api/account/delete", json=credentials(owner))
    assert response.status_code == 200, response.text
    assert response.json()["data"]["deleted"] is True
    assert not crypto.keyring.has_key(uid)
    assert owner.get("/api/auth/session").status_code == 401
    login = production.client.post("/api/auth/login", json={"email": owner.user["email"], "password": "correct-horse-battery-9"},
                                   headers={"Origin": production.settings.public_origin})
    assert login.status_code == 401
    assert owned_snapshot(other.user["id"]) == other_before
    for table in ("trials_trials", "trials_meta", "anchor_anchors", "consent_events"):
        assert [tuple(r) for r in con.execute(f"SELECT * FROM {table}")] == shared_before[table]
    current_audit = [tuple(r) for r in con.execute("SELECT * FROM audit_log ORDER BY seq")]
    assert current_audit[:len(shared_before["audit_log"])] == shared_before["audit_log"]
    assert con.execute("SELECT 1 FROM audit_log WHERE action='account.delete' AND subject_user_id=?", (uid,)).fetchone()
    assert audit.verify_chain().ok
    assert con.execute("PRAGMA foreign_key_check").fetchall() == []
    after = owned_snapshot(uid)
    assert {table: len(rows) for table, rows in after.items()} == dict.fromkeys(OWNED_TABLES, 0)


def test_full_registry_failed_hook_rolls_back_every_owner_table_and_factor(production):
    owner, other = production.login(), production.login()
    uid = owner.user["id"]
    populate_all_owned_tables(uid)
    populate_all_owned_tables(other.user["id"])
    before, other_before = owned_snapshot(uid), owned_snapshot(other.user["id"])
    original = production.app.state.lanes[-1]
    held_tx = []
    def broken(user_id):
        held_tx.append(db.get_db().in_transaction)
        original.on_user_delete(user_id)
        raise RuntimeError("synthetic private hook failure")
    production.app.state.lanes[-1] = replace(original, on_user_delete=broken)
    body = credentials(owner)
    try:
        response = owner.post("/api/account/delete", json=body)
        assert response.status_code == 503, response.text
        assert response.json()["error"]["code"] == "deletion_unavailable"
        assert "private" not in response.text
        assert held_tx == [True]
        assert owned_snapshot(uid) == before
        assert owned_snapshot(other.user["id"]) == other_before
        assert crypto.keyring.has_key(uid)
        assert not auth.user_by_id(uid)["disabled"]
        assert owner.get("/api/auth/session").status_code == 200
    finally:
        production.app.state.lanes[-1] = original
    # Same factor remains usable: failed hook rolled its consumption back too.
    assert owner.post("/api/account/delete", json=body).status_code == 200
    assert not any(owned_snapshot(uid).values())


def test_full_registry_running_job_keeps_owner_data_until_release(production):
    owner = production.login()
    uid = owner.user["id"]
    populate_all_owned_tables(uid)
    before = owned_snapshot(uid)
    acquired, release = threading.Event(), threading.Event()
    def held(ctx):
        acquired.set()
        assert release.wait(10), "synthetic job timeout"
        return {"synthetic": True}
    jobs.register("synthetic.lifecycle_hold", held)
    jid = jobs.submit("synthetic.lifecycle_hold", uid, {})
    try:
        assert acquired.wait(5)
        body = credentials(owner)
        response = owner.post("/api/account/delete", json=body)
        assert response.status_code == 409, response.text
        assert response.json()["error"]["code"] == "deletion_busy"
        assert owned_snapshot(uid) == before
        assert crypto.keyring.has_key(uid)
        assert owner.get("/api/auth/session").status_code == 200
        release.set()
        deadline = time.monotonic() + 5
        while jobs.get(jid, uid).status == "running" and time.monotonic() < deadline:
            time.sleep(0.01)
        assert jobs.get(jid, uid).status == "done"
        assert owner.post("/api/account/delete", json=body).status_code == 200
        assert not any(owned_snapshot(uid).values())
    finally:
        release.set()


_SCENARIOS = runpy.run_path(str(Path(__file__).parents[1] / "lanes/lifecycle_writers.py"))
WRITERS, writer_action = _SCENARIOS["WRITERS"], _SCENARIOS["writer_action"]


@pytest.mark.parametrize("writer", WRITERS)
@pytest.mark.parametrize("state", ["disabled", "shredded"])
def test_enabled_lane_cached_writers_reject_inactive_owner(production, writer, state):
    ac = production.login()
    uid = ac.user["id"]
    writer_action(production, ac, writer)()  # actual valid-write positive control
    action = writer_action(production, ac, writer)
    if state == "disabled":
        db.get_db().execute("UPDATE users SET disabled=1 WHERE id=?", (uid,))
    else:
        crypto.keyring.shred(uid)
    before = owned_snapshot(uid)
    expected = ValueError if writer.startswith(("labs.", "genomics.")) else crypto.KeyShredded
    with pytest.raises(expected) as caught:
        action()
    if expected is ValueError:
        assert str(caught.value) == "account_unavailable"
    assert owned_snapshot(uid) == before, writer


@pytest.mark.parametrize("writer", WRITERS)
def test_lane_owner_guard_is_inside_the_write_transaction(production, monkeypatch, writer):
    """Change owner AFTER setup, immediately on entering the lane write tx.

    Pre-entry/session/Store-constructor checks cannot satisfy this witness.
    Core keyring/blob/timeline guards are real and unmodified.
    """
    import inspect
    ac = production.login()
    uid = ac.user["id"]
    action = writer_action(production, ac, writer)
    before = owned_snapshot(uid)
    original_tx = db.tx
    entered = []
    lane = writer.split(".")[0]
    def at_boundary(con=None):
        frame = inspect.currentframe()
        assert frame is not None and frame.f_back is not None
        caller = frame.f_back
        own = f"/balm/lanes/{lane}/" in caller.f_code.co_filename
        @contextmanager
        def transaction():
            with original_tx(con) as current:
                if own:
                    entered.append(current.in_transaction)
                    current.execute("UPDATE users SET disabled=1 WHERE id=?", (uid,))
                yield current
        return transaction()
    monkeypatch.setattr(db, "tx", at_boundary)
    expected = ValueError if writer.startswith(("labs.", "genomics.")) else crypto.KeyShredded
    with pytest.raises(expected) as caught:
        action()
    if expected is ValueError:
        assert str(caught.value) == "account_unavailable"
    assert entered and all(entered), writer
    assert owned_snapshot(uid) == before, writer


def run_watch_ui(board, label):
    root = Path(__file__).resolve().parents[2]
    node = "node"
    command = [node, "--test", "tests/lanes/watch/production_page.test.mjs"]
    result = subprocess.run(command, cwd=root, env={"WATCH_BOARD_JSON": json.dumps(board)},
                            capture_output=True, text=True, timeout=30)
    logs = root / "tmp/PROD-LIFECYCLE-FIX-SOL"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / f"watch-ui-{label}.log").write_text(result.stdout + result.stderr)
    assert result.returncode == 0, result.stdout + result.stderr
    # The page tests skip themselves when no board is supplied (a plain
    # `node --test`). Here one always is, so a skip would be a silent pass.
    counts = dict(re.findall(r"(?m)^\S+ (pass|skipped) (\d+)$", result.stdout))
    assert counts.get("skipped") == "0" and int(counts.get("pass", "0")) >= 8, result.stdout


def test_real_production_api_payload_mounts_without_demo_control(production):
    owner = production.login()
    response = owner.get("/api/watch/board")
    assert response.status_code == 200, response.text
    board = response.json()["data"]
    assert board["demo_enabled"] is False
    assert watch_counts(owner.user["id"]) == {"watch_items": 0, "watch_events": 0}
    # Real API refusal even with no store consent, force flag and populated account.
    no_consent = production.login(consents=())
    for ac in (owner, no_consent):
        for body in ({}, {"force": True}, {"force": False}):
            refused = ac.post("/api/watch/demo-seed", json=body)
            assert refused.status_code == 403
            assert refused.json()["error"]["code"] == "demo_disabled"
            assert watch_counts(ac.user["id"]) == {"watch_items": 0, "watch_events": 0}
    run_watch_ui(board, "prod")


def test_real_test_demo_remains_explicitly_synthetic_with_capability():
    h = make_harness(lanes=lanes.load_lanes())
    try:
        owner = h.login()
        board = owner.get("/api/watch/board").json()["data"]
        assert board["demo_enabled"] is True
        run_watch_ui(board, "test")
        response = owner.post("/api/watch/demo-seed", json={})
        assert response.status_code == 200
        assert response.json()["data"]["seeded"] == 5
        items = owner.get("/api/watch/items").json()["data"]["items"]
        assert len(items) == 5
        assert all(item["title"].startswith("Demo (synthetic):") for item in items)
        assert owner.post("/api/watch/demo-seed", json={}).json()["data"]["seeded"] == 0
    finally:
        h.close()


def test_full_registry_demo_route_inventory_and_prod_meds_no_fake_dataset(production):
    demo_routes = [(lane.id, route.method, route.path) for lane in production.app.state.lanes
                   for route in lane.routes if any(word in route.path.lower() for word in ("demo", "seed", "fixture", "sample"))]
    assert demo_routes == [("watch", "POST", "demo-seed")], "new demo surface needs explicit production refusal coverage"
    # The Medications interaction check ships no dataset at all (the developer
    # fakes are gone): it reports only what looked-up sources say, and a server
    # that was not given the web-lookup settings says so.
    from pathlib import Path
    from balm.lanes.meds import engine as meds_engine, interactions
    assert not hasattr(meds_engine, "dataset_for") and not hasattr(meds_engine, "load_dataset")
    assert list(Path(meds_engine.__file__).parent.glob("*.json")) == []
    assert interactions.web_client().state() == {
        "available": False, "reason": "web lookup is not set up on this server"}