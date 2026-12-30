"""Freshly generated synthetic legacy DBs, never operator DB copies.

The registry fixture selects historical SQL versions, not an authorizer shim.
All new SQL is registered/run by the real core migration runner and all UDKs
are created by the normal synthetic harness keyring.
"""
from __future__ import annotations

import json
import secrets
import sqlite3
from dataclasses import replace

import pytest
from starlette.testclient import TestClient

from balm.core import crypto, db, jobs
from balm.core.web import create_app
from balm.lanes.genomics import LANE
from balm.lanes.genomics.engine import storage
from balm.lanes.genomics.routes import MIGRATIONS
from balm.lanes.labs import LANE as LABS
from balm.lanes.labs.engine import store as labs_store
from balm.testing import make_harness


def _scan(root, marker):
    from pathlib import Path
    return [str(p) for p in Path(root).rglob("*")
            if p.is_file() and marker.encode() in p.read_bytes()]


@pytest.fixture
def legacy(monkeypatch, request):
    # A private fresh DB must genuinely start with the historical schema even
    # when earlier modules registered the current lane versions in this process.
    monkeypatch.setattr(db, "_REGISTRY", {"": list(db.CORE_MIGRATIONS)})
    old_genomics = replace(LANE, migrations=MIGRATIONS[:8], on_startup=None, jobs={})
    old_labs = replace(LABS, migrations=labs_store.MIGRATIONS[:3], on_startup=None, jobs={})
    h = make_harness(lanes=[old_genomics, old_labs])
    jobs.stop()
    ac = h.login()
    uid = ac.user["id"]
    ukey = crypto.keyring.for_user(uid)
    marker = "SYNLEGACY" + secrets.token_hex(12)
    scenario = getattr(request, "param", None)
    con = db.get_db()
    with db.tx(con):
        con.execute("INSERT INTO genomics_files(id,user_id,kind,name,blob_id,sample,status,meta,created,updated)"
                    " VALUES('gf_legacy',?,'vcf',?,'synthetic_blob',?,'ready',?,'2026-01-01','2026-01-01')",
                    (uid, marker + ".vcf", marker + "_sample",
                     "{" if scenario == "bad_json" else json.dumps({"source": marker + "_meta"})))
        con.execute("INSERT INTO genomics_variants(id,file_id,user_id,chrom,pos,ref,alt,rsid,gene,"
                    "zygosity,genotype,annotation) VALUES(42,'gf_legacy',?,'1',123,'A','G',?,?,'het','0/1',?)",
                    (uid, marker + "_rsid", marker + "_gene", json.dumps({"significance": "Pathogenic"})))
        con.execute("INSERT INTO genomics_rna_sets(id,user_id,name,units,blob_id,n_genes,n_samples,"
                    "samples,warnings,created) VALUES('gr_legacy',?,?,'TPM','synthetic_rna',1,2,?,?,'2026-01-01')",
                    (uid, marker + ".tsv", json.dumps([marker + "_a", marker + "_b"]), json.dumps([marker + "_warning"])))
        con.execute("INSERT INTO genomics_comparisons(id,user_id,set_id,group_a,group_b,n_genes,n_sig,"
                    "blob_id,created) VALUES('gc_legacy',?,'gr_legacy',?,?,1,0,'synthetic_comparison','2026-01-01')",
                    (uid, json.dumps([marker + "_a"]), json.dumps([marker + "_b"])))
        # A valid old labs payload can be missing the redundant panel field;
        # migration must preserve the legacy label, not just NULL the column.
        payload = {"name_raw": "Glucose", "value_raw": "95"}
        if scenario == "conflicting_panel":
            payload["panel"] = "Synthetic conflicting label"
        enc = (b"corrupt synthetic ciphertext" if scenario == "labs_corrupt"
               else ukey.seal_json(payload, f"labs:fact:{uid}:f_legacy"))
        con.execute("INSERT INTO labs_facts(id,user_id,report_id,group_key,panel,created,updated,payload_enc)"
                    " VALUES('f_legacy',?,'r_legacy','glu_serum',?,'2026-01-01','2026-01-01',?)",
                    (uid, marker + "_panel", enc))
    assert _scan(h.settings.data_dir, marker), "fixture must actually reproduce legacy plaintext"
    db.register_migrations("genomics", MIGRATIONS)
    db.register_migrations("labs", [(ver, sql) for ver, sql in labs_store.MIGRATIONS])
    # Exercises the real prefix authorizer; no SQL authorizer is disabled here.
    db.run_migrations(con)
    try:
        yield h, ac, con, ukey, marker
    finally:
        h.close()


def test_additive_migration_preserves_ids_and_content_idempotently(legacy):
    h, ac, con, ukey, marker = legacy
    assert storage.migrate_at_rest() is True
    assert labs_store.migrate_at_rest() is True
    row = con.execute("SELECT * FROM genomics_variants WHERE id=42").fetchone()
    value = storage.open_variant(ukey, row)
    assert value["rsid"] == marker + "_rsid"
    assert value["gene"] == marker + "_gene"
    assert value["genotype"] == "0/1" and value["annotation"]["significance"] == "Pathogenic"
    assert all(row[field] is None for field in storage.VARIANT_FIELDS)
    for table, field, expected in (("files", "name", marker + ".vcf"),
                                   ("rna_sets", "samples", [marker + "_a", marker + "_b"]),
                                   ("comparisons", "group_a", [marker + "_a"])):
        r = con.execute(f"SELECT * FROM genomics_{table}").fetchone()
        assert storage.open_record(ukey, table, r)[field] == expected
    fact = con.execute("SELECT * FROM labs_facts WHERE id='f_legacy'").fetchone()
    assert fact["panel"] is None
    assert ukey.open_json(fact["payload_enc"], f"labs:fact:{ac.user['id']}:f_legacy")["panel"] == marker + "_panel"
    snapshots = {table: [tuple(r) for r in con.execute(f"SELECT * FROM {table}")]
                 for table in ("genomics_files", "genomics_variants", "genomics_rna_sets",
                               "genomics_comparisons", "genomics_secrets", "labs_facts")}
    assert storage.migrate_at_rest() is False
    assert labs_store.migrate_at_rest() is False
    db.run_migrations(con)
    for table, before in snapshots.items():
        assert [tuple(r) for r in con.execute(f"SELECT * FROM {table}")] == before
    assert _scan(h.settings.data_dir, marker) == []  # DB AND pre-migration WAL frames
    assert crypto.keyring.has_key(ac.user["id"])
    assert con.execute("SELECT version FROM schema_migrations WHERE prefix='genomics' ORDER BY version").fetchall()[-1][0] == 10


def test_real_startup_runs_migration_before_jobs(legacy, monkeypatch):
    h, ac, con, ukey, marker = legacy
    original = jobs.start
    called = []

    def witness_start(app):
        assert con.execute("SELECT COUNT(*) FROM genomics_files WHERE payload_enc IS NULL").fetchone()[0] == 0
        assert con.execute("SELECT COUNT(*) FROM labs_facts WHERE panel IS NOT NULL").fetchone()[0] == 0
        called.append(True)
        return original(app)

    monkeypatch.setattr(jobs, "start", witness_start)
    app = create_app(h.settings, lanes=[LANE, LABS])
    with TestClient(app):
        assert called == [True]
        assert storage.open_record(ukey, "files", con.execute("SELECT * FROM genomics_files").fetchone())["name"] == marker + ".vcf"


@pytest.mark.parametrize(("legacy", "failure"), [(s, s) for s in
                         ("bad_json", "missing_key", "shredded_key", "orphan_variant")],
                         indirect=["legacy"])
def test_genomics_migration_fail_closed_without_record_loss(legacy, failure):
    h, ac, con, ukey, marker = legacy
    if failure == "missing_key":
        con.execute("DELETE FROM user_keys WHERE user_id=?", (ac.user["id"],))
    elif failure == "shredded_key":
        crypto.keyring.shred(ac.user["id"])
    elif failure == "orphan_variant":
        con.execute("DELETE FROM genomics_files")
    before = [tuple(r) for r in con.execute("SELECT * FROM genomics_variants")]
    with pytest.raises(storage.StorageMigrationError, match="^genomics_migration_failed$"):
        storage.migrate_at_rest()
    assert [tuple(r) for r in con.execute("SELECT * FROM genomics_variants")] == before
    if failure in ("missing_key", "shredded_key"):
        assert not crypto.keyring.has_key(ac.user["id"])


@pytest.mark.parametrize("legacy", ["labs_corrupt", "conflicting_panel"], indirect=True)
def test_labs_corrupt_legacy_ciphertext_aborts_startup(legacy, monkeypatch):
    h, ac, con, ukey, marker = legacy
    called = []
    original_start = jobs.start
    def witness(app):
        called.append(True)
        return original_start(app)
    monkeypatch.setattr(jobs, "start", witness)
    before = [tuple(r) for r in con.execute("SELECT * FROM labs_facts")]
    with pytest.raises(RuntimeError, match="^labs_migration_failed$"):
        with TestClient(create_app(h.settings, lanes=[LANE, LABS])):
            pytest.fail("startup must fail")
    assert called == []
    assert [tuple(r) for r in con.execute("SELECT * FROM labs_facts")] == before
