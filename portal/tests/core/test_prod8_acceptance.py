"""Bounded PROD8 offline lifecycle acceptance witnesses, synthetic data only.

The original paused-request witness asserted only !=200. Characterize the
actual late HTTP500 separately from subsequent auth401, and exercise cached
writers after *successful account deletion* rather than key-only shredding.
"""
from dataclasses import replace
from pathlib import Path
import runpy
import threading
import time
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from balm import lanes
from balm.core import ai, audit, auth, crypto, db, jobs, totp
from balm.core.web import create_app
from balm.lanes.watch import engine as watch
from balm.testing import make_harness


ITEM = {"title": "Synthetic PROD8 lifecycle item", "category": "other", "cadence_n": 1,
        "cadence_unit": "m", "anchor_date": "2026-01-01", "note": "Synthetic only"}
WRITER_ACTION = runpy.run_path(str(Path(__file__).parents[1] / "lanes/lifecycle_writers.py"))["writer_action"]


def writer_action(h, account, name):
    if name != "genomics.index_key":
        return WRITER_ACTION(h, account, name)
    # Processing is coming soon; preserve the real cached-writer/deletion
    # proof with existing encrypted data, not a production HTTP positive.
    from balm.lanes.genomics.engine import storage
    seed = runpy.run_path(str(Path(__file__).with_name("test_alpha_intake.py")))["seed_existing_genomics"]
    seed(SimpleNamespace(app=h.app), {"user_id": account.user["id"]})
    con, uid = db.get_db(), account.user["id"]
    key = crypto.keyring.for_user(uid)
    return lambda: storage.index_key(con, key, uid)


@pytest.fixture
def prod8():
    loaded = lanes.load_lanes()
    assert len(loaded) == 21
    assert [lane.id for lane in loaded] == lanes.ENABLED
    h = make_harness(lanes=loaded)
    try:
        h.client.__exit__(None, None, None)
        h.settings = replace(h.settings, env="prod", public_origin="https://prod8-core.fixture.test",
                             ai_base="", lit_base="", ai_key_file="", ai_allowlist=(),
                             asr_base="", tts_base="", upload_max_mb=512)
        h.app = create_app(h.settings, lanes=lanes.load_lanes())
        h.client = TestClient(h.app, base_url=h.settings.public_origin)
        h.client.__enter__()
        assert h.app.state.settings.env == "prod"
        assert [lane.id for lane in h.app.state.lanes] == lanes.ENABLED
        assert type(h.app.state.ai) is ai.AIClient and type(h.app.state.lit) is ai.LitClient
        # This suite submits no jobs. Quiesce real idle dispatcher polling so
        # its short SQLite transactions cannot race the intentionally
        # nonwaiting deletion checkpoint; don't weaken the late-writer proof.
        jobs.stop()
        assert not any(thread.is_alive() for thread in jobs._THREADS)
        yield h
    finally:
        h.close()


def delete_credentials(account):
    factor = totp.generate_secret()
    auth.set_totp_secret(account.user["id"], factor)
    return {"password": "correct-horse-battery-9", "code": totp.totp_at(factor, int(time.time()))}


def owner_rows(uid):
    con = db.get_db()
    result = {}
    for row in con.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
        name = row[0]
        assert name.replace("_", "").isalnum()
        columns = {col[1] for col in con.execute(f"PRAGMA table_info({name})")}
        column = "user_id" if "user_id" in columns else "owner_id" if "owner_id" in columns else None
        if column:
            result[name] = [tuple(r) for r in con.execute(f"SELECT * FROM {name} WHERE {column}=? ORDER BY rowid", (uid,))]
    return result


def test_paused_http_is_current_safe_500_not_subsequent_auth_401(prod8, monkeypatch):
    owner, other = prod8.login(), prod8.login()
    uid, other_uid = owner.user["id"], other.user["id"]
    assert owner.post("/api/watch/items", json=ITEM).status_code == 200
    assert other.post("/api/watch/items", json=ITEM).status_code == 200
    before_other = owner_rows(other_uid)
    acquired, release = threading.Event(), threading.Event()
    responses, errors = [], []
    original = watch.Store.create

    def paused(store, body):
        if store.uid == uid:
            assert store.ukey is not None
            assert crypto.keyring.has_key(uid)
            acquired.set()
            assert release.wait(15), "synthetic synchronization timeout"
        return original(store, body)

    def request():
        try:
            responses.append(owner.post("/api/watch/items", json=ITEM))
        except Exception as exc:
            errors.append(type(exc).__name__)

    monkeypatch.setattr(watch.Store, "create", paused)
    thread = threading.Thread(target=request, name="prod8-synthetic-paused-request")
    thread.start()
    try:
        assert acquired.wait(5)
        deleted = owner.post("/api/account/delete", json=delete_credentials(owner))
        assert deleted.status_code == 200, deleted.text
        assert deleted.json()["data"]["deleted"] is True
        assert not crypto.keyring.has_key(uid)
        assert owner.get("/api/auth/session").status_code == 401
        release.set()
        thread.join(10)
        assert not thread.is_alive()
        assert errors == []
        assert len(responses) == 1
        late = responses[0]
        assert late.status_code == 500  # current core mapping, NOT late auth401
        assert late.json()["error"]["code"] == "internal"
        assert "KeyShredded" not in late.text and "Synthetic" not in late.text
        assert db.get_db().execute("SELECT count(*) FROM watch_items WHERE user_id=?", (uid,)).fetchone()[0] == 0
        assert db.get_db().execute("SELECT count(*) FROM watch_events WHERE user_id=?", (uid,)).fetchone()[0] == 0
        assert owner_rows(other_uid) == before_other
        assert other.get("/api/auth/session").status_code == 200
        assert other.post("/api/watch/items", json=ITEM).status_code == 200
        assert audit.verify_chain().ok
    finally:
        release.set()
        thread.join(10)
        assert not thread.is_alive()


@pytest.mark.parametrize("writer", ["watch.create", "records.add_document", "labs.save_report", "genomics.index_key"])
def test_cached_writers_after_successful_full_account_delete(prod8, writer):
    owner, other = prod8.login(), prod8.login()
    uid, other_uid = owner.user["id"], other.user["id"]
    writer_action(prod8, owner, writer)()  # real successful write control
    cached = writer_action(prod8, owner, writer)
    writer_action(prod8, other, writer)()
    before_other = owner_rows(other_uid)
    deleted = owner.post("/api/account/delete", json=delete_credentials(owner))
    assert deleted.status_code == 200
    assert deleted.json()["data"]["deleted"] is True
    assert not crypto.keyring.has_key(uid)
    assert owner.get("/api/auth/session").status_code == 401
    before_owner = owner_rows(uid)
    expected = ValueError if writer.startswith(("labs.", "genomics.")) else crypto.KeyShredded
    with pytest.raises(expected) as caught:
        cached()
    if expected is ValueError:
        assert str(caught.value) == "account_unavailable"
    assert owner_rows(uid) == before_owner
    assert owner_rows(other_uid) == before_other
    assert audit.verify_chain().ok


def test_full_delete_keeps_all18_and_cleans_existing_encrypted_genomics(prod8):
    from balm.lanes.genomics.engine import storage
    seed = runpy.run_path(str(Path(__file__).with_name("test_alpha_intake.py")))["seed_existing_genomics"]
    owner, other = prod8.login(), prod8.login()
    uid, other_uid = owner.user["id"], other.user["id"]
    own_ids = seed(SimpleNamespace(app=prod8.app), {"user_id": uid})
    seed(SimpleNamespace(app=prod8.app), {"user_id": other_uid})
    con = db.get_db()
    tables = ("files", "variants", "rna_sets", "comparisons", "pgx_reports", "secrets")
    for table in tables:
        assert con.execute("SELECT COUNT(*) FROM genomics_" + table + " WHERE user_id=?", (uid,)).fetchone()[0] > 0
    assert other.get("/api/genomics/files/" + own_ids["file"]).status_code == 404
    assert owner.get("/api/genomics/export").status_code == 200
    lane = next(lane for lane in prod8.app.state.lanes if lane.id == "genomics")
    assert lane.on_user_delete is storage.on_user_delete and lane.export and lane.on_startup
    before_other = owner_rows(other_uid)
    deleted = owner.post("/api/account/delete", json=delete_credentials(owner))
    assert deleted.status_code == 200 and deleted.json()["data"]["deleted"] is True
    assert not crypto.keyring.has_key(uid) and owner.get("/api/auth/session").status_code == 401
    for table in tables:
        assert con.execute("SELECT COUNT(*) FROM genomics_" + table + " WHERE user_id=?", (uid,)).fetchone()[0] == 0
    assert owner_rows(other_uid) == before_other and other.get("/api/auth/session").status_code == 200
    assert len(prod8.app.state.lanes) == 21 and audit.verify_chain().ok
