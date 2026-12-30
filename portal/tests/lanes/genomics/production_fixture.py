"""Real prod/full18 custody fixtures; never enable unavailable HTTP producers.

Synthetic pre-existing encrypted records are populated using the actual direct
engines. This is not a production processing acceptance or DNA-model witness.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import secrets
import shutil
import tempfile

from starlette.testclient import TestClient

from balm import lanes as lanes_pkg
from balm.core import ai, audit, auth, consent, crypto, db, jobs, onboard_tune, sessions, web
from balm.core.config import Settings
from balm.lanes.genomics import routes
from balm.lanes.genomics.engine import ingest, pgx, rna, storage
from balm.lanes.genomics.engine.reference import default_ref_path, get_ref


@dataclass
class Account:
    production: Production
    user: dict
    sid: str
    csrf: str

    @property
    def settings(self):
        return self.production.settings

    def _headers(self):
        return {"Cookie": f"__Host-balm_s={self.sid}", "X-BALM-CSRF": self.csrf,
                "Origin": self.settings.public_origin}

    def get(self, path, **kwargs):
        return self.production.client.get(path, headers=self._headers(), **kwargs)

    def post(self, path, **kwargs):
        return self.production.client.post(path, headers=self._headers(), **kwargs)

    def put(self, path, **kwargs):
        return self.production.client.put(path, headers=self._headers(), **kwargs)

    def delete(self, path, **kwargs):
        return self.production.client.delete(path, headers=self._headers(), **kwargs)


class Production:
    def __init__(self, lanes=None):
        db.register_migrations(onboard_tune.PREFIX, onboard_tune.MIGRATIONS)
        self.saved_registry = {name: list(entries) for name, entries in db._REGISTRY.items()}
        self.old_app, self.old_handlers = jobs._APP, dict(jobs._HANDLERS)
        self.tmpdir = Path(tempfile.mkdtemp(prefix="synthetic-genomics-production-"))
        key = self.tmpdir / "generated-synthetic-master.key"
        key.write_bytes(secrets.token_bytes(32))
        key.chmod(0o400)
        self.settings = Settings(env="prod", data_dir=str(self.tmpdir / "data"), master_key_file=str(key),
                                 public_origin="https://genomics-custody.fixture.test", ai_base="", lit_base="",
                                 ai_key_file="", ai_allowlist=(), asr_base="", tts_base="")
        overrides = {lane.id: lane for lane in lanes or []}
        installed = [overrides.get(lane.id, lane) for lane in lanes_pkg.load_lanes()]
        self.app = web.create_app(self.settings, lanes=installed)
        assert [lane.id for lane in self.app.state.lanes] == lanes_pkg.ENABLED
        assert len(installed) == 21
        assert type(self.app.state.ai) is ai.AIClient and type(self.app.state.lit) is ai.LitClient
        self.client = TestClient(self.app, base_url=self.settings.public_origin)
        self.client.__enter__()
        jobs.stop()
        assert not any(thread.is_alive() for thread in jobs._THREADS)

    def login(self, role="member"):
        user = dict(auth._create_user("synthetic-" + secrets.token_hex(8) + "@genomics.fixture.test",
                                     role, "Synthetic custody account", "correct-horse-battery-9"))
        db.get_db().execute("UPDATE users SET totp_enrolled=1 WHERE id=?", (user["id"],))
        for scope in consent.SCOPES:
            consent.set_consent(user["id"], scope, True, actor_id=user["id"])
        session = sessions.create(user["id"], idle_s=self.settings.session_idle_s, abs_s=self.settings.session_abs_s)
        crypto.keyring.for_user(user["id"])
        return Account(self, user, session["id"], session["csrf"])

    def close(self):
        self.client.__exit__(None, None, None)
        jobs.stop()
        assert not any(thread.is_alive() for thread in jobs._THREADS)
        db.close_all()
        jobs._APP = self.old_app
        jobs._HANDLERS.clear()
        jobs._HANDLERS.update(self.old_handlers)
        db._REGISTRY.clear()
        db._REGISTRY.update(self.saved_registry)
        shutil.rmtree(self.tmpdir)


def make_production(lanes=None):
    return Production(lanes)


def seed_genome(ac, body, name):
    """Actual encrypted-engine fixture, distinct from the unavailable POST."""
    uid, con = ac.user["id"], db.get_db()
    ukey = crypto.keyring.for_user(uid)
    blob = ac.production.app.state.blobs.put(uid, "genomics", body, mime="text/plain", name_hint=name)
    fid = "gf_" + secrets.token_hex(8)
    with db.tx(con):
        storage.require_active(con, uid)
        sealed = storage.seal_record(ukey, "files", uid, fid, {"name": name, "sample": None, "meta": {}})
        con.execute("INSERT INTO genomics_files(id,user_id,kind,name,blob_id,sample,status,meta,created,updated,payload_enc)"
                    " VALUES(?,?,'vcf','',?,NULL,'parsing','{}',?,?,?)",
                    (fid, uid, blob.id, db.now_iso(), db.now_iso(), sealed))
    result = ingest.ingest_vcf(body, con, file_id=fid, user_id=uid,
                              refdb=get_ref(default_ref_path(ac.settings.data_dir)), ukey=ukey,
                              index_key=storage.index_key(con, ukey, uid))
    sealed = storage.seal_record(ukey, "files", uid, fid, {"name": name, "sample": result["sample"], "meta": result})
    with db.tx(con):
        storage.require_active(con, uid)
        con.execute("UPDATE genomics_files SET payload_enc=?,status='ready' WHERE id=? AND user_id=?", (sealed, fid, uid))
    # Persist a REAL queued owner job for read/foreign404/deletion coverage. It
    # is not run or labelled done; production replay must refuse that work.
    jid = jobs.submit("genomics.parse", uid, {"file_id": fid})
    return {"file_id": fid, "job_id": jid, "name": name}


def seed_rna(ac, body, name):
    uid, con = ac.user["id"], db.get_db()
    ukey = crypto.keyring.for_user(uid)
    matrix = rna.parse_matrix(body)
    payload = json.dumps({"genes": matrix.genes, "samples": matrix.samples, "values": matrix.values,
                          "units": matrix.units, "sep": matrix.sep, "warnings": matrix.warnings}).encode()
    blob = ac.production.app.state.blobs.put(uid, "genomics_rna", payload, mime="application/json", name_hint=name)
    sid = "gr_" + secrets.token_hex(8)
    with db.tx(con):
        storage.require_active(con, uid)
        sealed = storage.seal_record(ukey, "rna_sets", uid, sid,
                    {"name": name, "units": matrix.units, "samples": matrix.samples, "warnings": matrix.warnings})
        con.execute("INSERT INTO genomics_rna_sets(id,user_id,name,units,blob_id,n_genes,n_samples,samples,warnings,created,payload_enc)"
                    " VALUES(?,?,'','',?,?,?,'[]',NULL,?,?)",
                    (sid, uid, blob.id, len(matrix.genes), len(matrix.samples), db.now_iso(), sealed))
    return sid


def seed_comparison(ac, sid, group_a, group_b):
    uid, con = ac.user["id"], db.get_db()
    ukey = crypto.keyring.for_user(uid)
    rc = web.RequestContext(None, settings=ac.settings, app=ac.production.app,
                            user=web.User(uid, ac.user["email"], ac.user["display_name"], ac.user["role"]))
    row, matrix = routes._rna_set(rc, sid)
    values = rna.compare_groups(matrix, group_a, group_b)
    payload = json.dumps({key: [getattr(value, key) for value in values]
                         for key in ("gene", "mean_a", "mean_b", "log2fc", "t", "df", "pvalue", "padj")}).encode()
    blob = ac.production.app.state.blobs.put(uid, "genomics_rna_cmp", payload, mime="application/json", name_hint="synthetic-comparison.json")
    cid = "gc_" + secrets.token_hex(8)
    sig = sum(1 for value in values if value.padj < 0.05 and abs(value.log2fc) >= 1)
    with db.tx(con):
        storage.require_active(con, uid)
        sealed = storage.seal_record(ukey, "comparisons", uid, cid, {"group_a": group_a, "group_b": group_b})
        con.execute("INSERT INTO genomics_comparisons(id,user_id,set_id,group_a,group_b,n_genes,n_sig,blob_id,created,payload_enc)"
                    " VALUES(?,?,?,'[]','[]',?,?,?,?,?)", (cid, uid, sid, len(values), sig, blob.id, db.now_iso(), sealed))
    return cid


def seed_pgx(ac):
    uid, con = ac.user["id"], db.get_db()
    ukey = crypto.keyring.for_user(uid)
    calls = [storage.open_variant(ukey, row) for row in con.execute("SELECT * FROM genomics_variants WHERE user_id=?", (uid,))]
    report = pgx.pgx_report(calls)
    blob = ac.production.app.state.blobs.put(uid, "genomics_pgx", json.dumps(report).encode(),
                                           mime="application/json", name_hint="synthetic-pgx.json")
    rid = "gp_" + secrets.token_hex(8)
    with db.tx(con):
        storage.require_active(con, uid)
        con.execute("INSERT INTO genomics_pgx_reports(id,user_id,table_version,n_actionable,blob_id,created) VALUES(?,?,?,?,?,?)",
                    (rid, uid, report["table_version"], len(report["actionable"]), blob.id, db.now_iso()))
    return rid
