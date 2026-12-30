"""ERRATA E8: lane table prefix = lane id, and reference tables live elsewhere.

Proves, against the real app:
1. A fresh create_app with the genomics lane enabled registers fine — no
   "must start with prefix" rejection raised or logged anywhere — and the
   /api/genomics routes are served (401 anonymous, 200 member).
2. Every gen_* table in the CORE app DB carries the genomics_ prefix; the
   core DB contains ZERO gen_ref_* tables.
3. build_reference.py writes gen_ref_* ONLY into the separate
   <data_dir>/genomics_reference.sqlite (a different file from the app DB),
   and building it leaves the app DB untouched.
4. core's register_migrations dedupe works: this module spins a SECOND
   harness in the same pytest process (our old request to CORE, now fixed).
"""
import logging
import os
import re
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from balm.core import db as db_mod  # noqa: E402
from balm.lanes.genomics import LANE, build_reference  # noqa: E402
from balm.lanes.genomics.engine.reference import default_ref_path  # noqa: E402
from balm.lanes.genomics.routes import MIGRATIONS  # noqa: E402
from balm.testing import make_harness  # noqa: E402

REFDATA = str(Path(__file__).parent / "refdata")
LANE_TABLES = {"genomics_files", "genomics_variants", "genomics_rna_sets",
               "genomics_comparisons", "genomics_pgx_reports", "genomics_secrets"}


def _tables(path: str) -> set[str]:
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return {r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
    finally:
        con.close()


def test_lane_migrations_pass_core_prefix_validation():
    from balm.core.db import validate_migrations

    validate_migrations("genomics", MIGRATIONS)  # raises ValueError if not


def test_create_app_no_prefix_drop_and_routes_served(caplog):
    with caplog.at_level(logging.DEBUG):
        h = make_harness(lanes=[LANE])  # second harness in this process, on purpose
    try:
        # nothing create_app emitted rejects the lane's tables
        assert "must start with prefix" not in caplog.text
        assert "gen_ref" not in caplog.text

        # routes really mounted and served
        assert h.client.get("/api/genomics/files").status_code == 401  # auth, not 404
        ac = h.login()
        assert ac.get("/api/genomics/files").status_code == 200
        assert ac.get("/api/genomics/variants").status_code == 200

        # core app DB: lane tables present, every declared table prefixed, and
        # nothing uses a wrong gen* prefix (the E8 near-miss) or gen_ref_*
        db_path = db_mod.get_db().execute("PRAGMA database_list").fetchone()[2]
        tables = _tables(db_path)
        declared = {m.group(1) for _ver, sql in MIGRATIONS
                    for m in re.finditer(
                        r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?\"?(\w+)\"?", sql, re.I)}
        assert declared == LANE_TABLES
        assert declared <= tables, sorted(declared - tables)
        assert all(t.startswith("genomics_") for t in declared)
        bad_gen = {t for t in tables
                   if t.startswith("gen") and not t.startswith("genomics_")}
        assert not bad_gen, sorted(bad_gen)  # e.g. the old gen_files / gen_ref_*

        # reference tables live ONLY in the separate reference sqlite file
        ref_path = default_ref_path(h.settings.data_dir)
        assert os.path.abspath(ref_path) != os.path.abspath(db_path)
        assert not os.path.exists(ref_path)  # nothing built it behind our back
        build_reference.build_from_source_dir(REFDATA, ref_path)
        assert os.path.exists(ref_path)
        rtables = _tables(ref_path)
        assert {"gen_ref_meta", "gen_ref_genes", "gen_ref_alias",
                "gen_ref_transcripts", "gen_ref_seqs",
                "gen_ref_clinvar"} <= rtables
        # building the reference did NOT add anything to the app DB
        tables_after = _tables(db_path)
        assert not any(t.startswith("gen_ref") for t in tables_after)
        assert tables_after == tables
    finally:
        h.close()
