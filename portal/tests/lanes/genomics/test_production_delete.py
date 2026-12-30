"""Real account-delete lifecycle witnesses against CORE's landed guards."""
from __future__ import annotations

import threading
import time
from dataclasses import replace

import pytest

from balm.core import auth, crypto, db, jobs, totp
from balm.lanes.genomics import LANE
from balm.lanes.genomics.engine import reader, storage
from balm.lanes.labs import LANE as LABS
from balm.lanes.labs.engine import store
from production_fixture import make_production

from test_production_data import ingest, wait


def credentials(ac):
    secret = totp.generate_secret()  # newly generated synthetic test factor
    auth.set_totp_secret(ac.user["id"], secret)
    return {"password": "correct-horse-battery-9", "code": totp.totp_at(secret, int(time.time()))}


def test_busy_job_refuses_delete_without_shredding_then_cleans_up():
    h = make_production(lanes=[LANE, LABS])
    release = threading.Event()
    started = threading.Event()
    try:
        ac = h.login()
        item = ingest(ac, "SYNBUSY_DELETE")
        def held(ctx):
            started.set()
            if not release.wait(10):
                raise RuntimeError("synthetic_wait_timeout")
            return {"synthetic": True}
        jobs.register("synthetic.held", held)
        jobs.start(h.app)
        jid = jobs.submit("synthetic.held", ac.user["id"], {})
        assert started.wait(3)
        body = credentials(ac)
        response = ac.post("/api/account/delete", json=body)
        assert response.status_code == 409, response.text
        assert response.json()["error"]["code"] == "deletion_busy"
        assert crypto.keyring.has_key(ac.user["id"])
        assert ac.get("/api/genomics/files/" + item["file_id"]).status_code == 200
        release.set()
        assert wait(ac, jid)["status"] == "done"
        response = ac.post("/api/account/delete", json=body)
        assert response.status_code == 200, response.text
        assert not crypto.keyring.has_key(ac.user["id"])
        assert db.get_db().execute("SELECT COUNT(*) FROM genomics_variants WHERE user_id=?",
                                  (ac.user["id"],)).fetchone()[0] == 0
    finally:
        release.set()
        h.close()


def test_failed_hook_rolls_back_all_lane_cleanup_and_preserves_key_session():
    def fail_after_labs_cleanup(uid):
        store.on_user_delete(uid)
        raise RuntimeError("synthetic_cleanup_failure")
    failing_labs = replace(LABS, on_user_delete=fail_after_labs_cleanup)
    h = make_production(lanes=[LANE, failing_labs])
    try:
        ac = h.login()
        item = ingest(ac, "SYNFAILED_DELETE")
        rid = ac.post("/api/labs/manual", json={"panel": "Synthetic retained panel",
            "rows": [{"name": "Glucose", "value": "95", "unit": "mg/dL"}]}).json()["data"]["report_id"]
        response = ac.post("/api/account/delete", json=credentials(ac))
        assert response.status_code == 503, response.text
        assert response.json()["error"]["code"] == "deletion_unavailable"
        assert crypto.keyring.has_key(ac.user["id"])
        assert ac.get("/api/genomics/files/" + item["file_id"]).status_code == 200
        assert ac.get("/api/genomics/variants").json()["data"]["total"] == 1
        assert ac.get("/api/labs/reports/" + rid).json()["data"]["facts"]
        assert ac.get("/api/account/profile").status_code == 200
    finally:
        h.close()


def test_cached_udk_cannot_repopulate_deleted_lane_rows():
    h = make_production(lanes=[LANE, LABS])
    try:
        ac = h.login()
        ingest(ac, "SYNCACHED_DELETE")
        ac.post("/api/labs/manual", json={"rows": [{"name": "Glucose", "value": "95", "unit": "mg/dL"}]})
        uid = ac.user["id"]
        con = db.get_db()
        ukey = crypto.keyring.for_user(uid)
        key = storage.index_key(con, ukey, uid)
        fact = store.all_facts(con, ukey, uid)[0].fact
        assert ac.post("/api/account/delete", json=credentials(ac)).status_code == 200
        with pytest.raises(ValueError, match="account_unavailable"):
            store.save_report(con, ukey, uid, "r_late", source_kind="manual", status="done",
                              job_id=None, payload={"panel": "Synthetic late label"})
        with pytest.raises(ValueError, match="account_unavailable"):
            store.save_facts(con, ukey, uid, "r_late", [fact])
        with pytest.raises(ValueError, match="account_unavailable"):
            store.set_prefs(con, ukey, uid, {"sex": "F"})
        with pytest.raises(ValueError, match="account_unavailable"):
            storage.index_key(con, ukey, uid)
        with pytest.raises(ValueError, match="account_unavailable"):
            storage.insert_variants(con, [("gf_late", uid)], ukey=ukey, key=key,
                                     budget=reader.WorkBudget())
        for table in ("genomics_files", "genomics_variants", "genomics_secrets", "labs_reports", "labs_facts", "labs_prefs"):
            assert con.execute(f"SELECT COUNT(*) FROM {table} WHERE user_id=?", (uid,)).fetchone()[0] == 0
    finally:
        h.close()
