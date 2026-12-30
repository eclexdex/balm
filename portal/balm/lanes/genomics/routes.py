"""DNA/RNA Engine lane routes + jobs (CONTRACT §8 genomics)."""
from __future__ import annotations

import csv
import io
import json
import math
import os
import re
import secrets
from datetime import datetime, timezone

from balm.core import audit as audit_mod
from balm.core import consent as consent_mod
from balm.core import db as db_mod
from balm.core import docread
from balm.core import jobs as jobs_mod
from balm.core import timeline as timeline_mod
from balm.core.ai import AIUnavailable
from balm.core.blobs import BlobNotFound
from balm.core.config import ENV_DEFAULTS
from balm.core.lanes import CardSpec, Lane, Route
from balm.core.web import ApiError, NotFoundE, BadRequest, ok, raw

from .availability import capability, require_available
from .engine import annotate as annotate_mod
from .engine import ingest, pgx, rna as rna_mod, seqtools, storage
from .engine.reader import IngestLimit, WorkBudget, sniff_kind
from .engine.reference import default_ref_path, get_ref

KINDS = {"vcf": "VCF", "maf": "MAF", "t23": "23andMe", "ancestry": "AncestryDNA",
         "fasta": "FASTA", "fastq": "FASTQ", "unknown": "unknown"}
VARIANT_LIMIT_CAP = 500
SEQ_INPUT_CAP = 2 * 1024 * 1024  # 2 MB of sequence per call

# A gene symbol: letters, digits and inner hyphens, starting with a letter,
# twenty characters at most, and no run of six or more digits (a date or a
# record number is not a gene). It is the only text about a finding that may
# reach the literature service.
GENE_SYMBOL_MAX = 20
_GENE_SYMBOL = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)*")
_LONG_NUMBER = re.compile(r"[0-9]{6,}")
LIT_QUERY_NO_GENE = "variant pharmacogenomics"

# What a spreadsheet would run as a formula when it opens an exported file.
_CSV_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")
_CSV_PLAIN_NUMBER = re.compile(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_CSV_ONLY_SIGNS = re.compile(r"[+-]+")


def gene_symbol(text) -> str | None:
    """`text` when it has the shape of a gene symbol, else None."""
    if not isinstance(text, str):
        return None
    text = text.strip()
    if (not text or len(text) > GENE_SYMBOL_MAX or not _GENE_SYMBOL.fullmatch(text)
            or _LONG_NUMBER.search(text)):
        return None
    return text


def literature_query(symbol: str | None) -> str:
    """The whole text of the literature search behind an explanation: a gene
    symbol and one fixed word, or two fixed words. Nothing else of a finding
    (position, change, result, file, person) has a way into it."""
    return f"{symbol} pharmacogenomics" if symbol else LIT_QUERY_NO_GENE


def csv_cell(value):
    """One cell of an exported CSV. Text that a spreadsheet would run as a
    formula (it starts with = + - @, a tab or a carriage return) gets a
    leading apostrophe, so it is shown as text. Two kinds of cell stay as
    they are, because they cannot be formulas: a plain number with its sign,
    and a cell made only of plus and minus signs ("-" is how an inserted or
    deleted base is written)."""
    if value is None:
        return ""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    text = str(value)
    if (text.startswith(_CSV_FORMULA_START) and not _CSV_PLAIN_NUMBER.fullmatch(text)
            and not _CSV_ONLY_SIGNS.fullmatch(text)):
        return "'" + text
    return text

MIGRATIONS = [
    (1, """
    CREATE TABLE genomics_files(
      id TEXT PRIMARY KEY, user_id TEXT NOT NULL, kind TEXT NOT NULL,
      name TEXT NOT NULL, blob_id TEXT NOT NULL, sample TEXT,
      status TEXT NOT NULL DEFAULT 'parsing', meta TEXT NOT NULL DEFAULT '{}',
      created TEXT NOT NULL, updated TEXT NOT NULL)
    """),
    (2, """
    CREATE TABLE genomics_variants(
      id INTEGER PRIMARY KEY AUTOINCREMENT, file_id TEXT NOT NULL,
      user_id TEXT NOT NULL, chrom TEXT, pos INTEGER, ref TEXT, alt TEXT,
      rsid TEXT, gene TEXT, hgvs_c TEXT, hgvs_p TEXT, zygosity TEXT,
      phased INTEGER, genotype TEXT, significance TEXT, impact TEXT,
      consequence TEXT, vaf REAL, depth INTEGER, symbolic INTEGER,
      filter TEXT, annotation TEXT)
    """),
    (3, "CREATE INDEX genomics_var_file ON genomics_variants(user_id, file_id)"),
    (4, "CREATE INDEX genomics_var_gene ON genomics_variants(user_id, gene)"),
    (5, "CREATE INDEX genomics_var_locus ON genomics_variants(user_id, chrom, pos)"),
    (6, """
    CREATE TABLE genomics_rna_sets(
      id TEXT PRIMARY KEY, user_id TEXT NOT NULL, name TEXT NOT NULL,
      units TEXT NOT NULL, blob_id TEXT NOT NULL, n_genes INTEGER, n_samples INTEGER,
      samples TEXT NOT NULL, warnings TEXT, created TEXT NOT NULL)
    """),
    (7, """
    CREATE TABLE genomics_comparisons(
      id TEXT PRIMARY KEY, user_id TEXT NOT NULL, set_id TEXT NOT NULL,
      group_a TEXT NOT NULL, group_b TEXT NOT NULL, n_genes INTEGER, n_sig INTEGER,
      blob_id TEXT NOT NULL, created TEXT NOT NULL)
    """),
    (8, """
    CREATE TABLE genomics_pgx_reports(
      id TEXT PRIMARY KEY, user_id TEXT NOT NULL, table_version TEXT NOT NULL,
      n_actionable INTEGER NOT NULL, blob_id TEXT NOT NULL, created TEXT NOT NULL)
    """),
    (9, storage.MIGRATION),
    (10, storage.SEALED_GUARDS),
]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _refdb(rc):
    return get_ref(default_ref_path(rc.settings.data_dir))


def _file_row(rc, file_id: str):
    row = rc.db.execute(
        "SELECT * FROM genomics_files WHERE id=? AND user_id=?", (file_id, rc.user.id)
    ).fetchone()
    if row is None:
        raise NotFoundE("no such file")
    return storage.open_record(rc.ukey, "files", row)


def _json_field(row, key: str, default):
    raw = row[key] if not isinstance(row, dict) else row.get(key)
    if not raw:
        return default
    try:
        return json.loads(raw)
    except ValueError:
        return default


# ------------------------------------------------------------------ upload/job
def h_upload(rc):
    require_available(rc.settings)
    consent_mod.require(rc, "store")
    files = rc.files()
    if not files:
        raise BadRequest("no file uploaded")
    up = files[0]
    created = []
    for up in files[:5]:
        # the type kept with the stored file is what its bytes say it is (one
        # of docread's fixed kinds), never the text the browser declared
        blob = rc.blobs.put(rc.user.id, "genomics", up.data,
                            mime=docread.sniff(up.data).mime,
                            name_hint=up.filename)
        file_id = "gf_" + secrets.token_hex(8)
        sample = (rc.query.get("sample") or "").strip() or None
        with db_mod.tx(rc.db):
            storage.require_active(rc.db, rc.user.id)
            enc = storage.seal_record(rc.ukey, "files", rc.user.id, file_id,
                                      {"name": up.filename[:200], "sample": sample, "meta": {}})
            rc.db.execute(
                "INSERT INTO genomics_files(id, user_id, kind, name, blob_id, sample,"
                " status, meta, created, updated, payload_enc)"
                " VALUES(?,?,?,'',?,NULL,'parsing','{}',?,?,?)",
                (file_id, rc.user.id, "unknown", blob.id, _now(), _now(), enc))
        job_id = rc.jobs.submit("genomics.parse", rc.user.id,
                                {"file_id": file_id, "upload_cap_bytes": rc.settings.upload_max_mb * 1024 * 1024})
        rc.audit("genomics.upload", target_type="genomics_file", target_id=file_id,
                 meta={"size": len(up.data)})
        created.append({"file_id": file_id, "job_id": job_id, "name": up.filename[:200]})
    return ok({"files": created}, status=201)


def _data_dir() -> str:
    """Derive the app data dir from the shared DB location (no core privates)."""
    con = db_mod.get_db()
    row = con.execute("PRAGMA database_list").fetchone()
    path = row[2] if row and len(row) > 2 else ""
    return os.path.dirname(os.path.abspath(path)) if path else "."


def _upload_cap_bytes() -> int:
    """settings.upload_max_mb for a job thread.

    Settings.from_env() re-validates prod key files, which a worker thread must
    not do; core's ENV_DEFAULTS (the table from_env() itself reads through, and
    that `python -m balm.core.cli print-env` prints per E9) is the drift-free
    source for the one number we need. Core already enforces this cap at upload
    time; the job-side check is defense-in-depth so an oversized blob can never
    be decrypted into memory for parsing.
    """
    default = dict(ENV_DEFAULTS)["BALM_UPLOAD_MAX_MB"]
    return int(os.environ.get("BALM_UPLOAD_MAX_MB", default)) * 1024 * 1024


def job_parse(ctx):
    # JobContext has no Settings field. Use the SAME real app binding that
    # core jobs._services() uses; never payload/env/client-supplied flags.
    app = jobs_mod._APP
    require_available(getattr(getattr(app, "state", None), "settings", None))
    file_id = ctx.payload.get("file_id", "")
    con = db_mod.get_db()
    row = con.execute("SELECT * FROM genomics_files WHERE id=? AND user_id=?",
                      (file_id, ctx.user_id)).fetchone()
    if row is None:
        raise RuntimeError("genomics_file_unavailable")
    budget = WorkBudget()
    try:
        if not consent_mod.is_allowed(ctx.user_id, "store"):
            raise ValueError("consent_required")
        row = storage.open_record(ctx.ukey, "files", row)
        data_dir = _data_dir()
        refdb = get_ref(default_ref_path(data_dir))
        key = storage.index_key(con, ctx.ukey, ctx.user_id)
        with db_mod.tx(con):
            storage.require_active(con, ctx.user_id)
            con.execute("DELETE FROM genomics_variants WHERE file_id=? AND user_id=?",
                        (file_id, ctx.user_id))
            con.execute("UPDATE genomics_files SET status='parsing' WHERE id=? AND user_id=?",
                        (file_id, ctx.user_id))
        # Decrypt and parse in memory only, never spool plaintext to disk.
        blob_meta = ctx.blobs.meta(ctx.user_id, row["blob_id"])
        cap = min(_upload_cap_bytes(), ctx.payload.get("upload_cap_bytes", _upload_cap_bytes()))
        if blob_meta.size > cap:
            raise IngestLimit("genomics_upload_budget")
        data = ctx.blobs.get(ctx.user_id, row["blob_id"])
        if len(data) > cap:
            raise IngestLimit("genomics_upload_budget")
        ctx.progress(5, "parsing decrypted file (in memory)")
        kind = sniff_kind(data, budget=budget)
        meta = {"sniffed": kind}
        if kind == "vcf":
            res = ingest.ingest_vcf(data, con, file_id=file_id,
                                    user_id=ctx.user_id, refdb=refdb,
                                    sample=row["sample"], progress=ctx.progress,
                                    ukey=ctx.ukey, index_key=key, budget=budget)
            row["sample"] = res.get("sample") or row["sample"]
        elif kind == "maf":
            res = ingest.ingest_maf(data, con, file_id=file_id, user_id=ctx.user_id,
                                    refdb=refdb, progress=ctx.progress, ukey=ctx.ukey,
                                    index_key=key, budget=budget)
        elif kind in ("t23", "ancestry"):
            res = ingest.ingest_consumer(data, con, kind=kind, file_id=file_id,
                                         user_id=ctx.user_id, refdb=refdb,
                                         progress=ctx.progress, ukey=ctx.ukey,
                                         index_key=key, budget=budget)
        elif kind in ("fasta", "fastq"):
            res = ingest.ingest_fasta(data, kind=kind, budget=budget)
        else:
            raise ValueError("unrecognized genomic file format")
        meta.update(res)
        count = res.get("variants", 0)
        budget.check()
        enc = storage.seal_record(ctx.ukey, "files", ctx.user_id, file_id,
                                  {"name": row["name"], "sample": row["sample"], "meta": meta})
        with db_mod.tx(con):
            storage.require_active(con, ctx.user_id)
            updated = con.execute("UPDATE genomics_files SET status='ready',kind=?,payload_enc=?,"
                                  "updated=? WHERE id=? AND user_id=?",
                                  (kind, enc, _now(), file_id, ctx.user_id))
            if updated.rowcount != 1:
                raise ValueError("genomics_file_unavailable")
            audit_mod.record(ctx.user_id, "genomics.ingest", subject_user_id=ctx.user_id,
                             target_type="genomics_file", target_id=file_id,
                             meta={"variants": count, "kind": kind})
            timeline_mod.emit(ctx.user_id, card="genomics", kind="file_ingested",
                              occurred_at=_now(),
                              title=f"Genomic file ingested: {row['name'][:60]}"
                                    + (f" ({count} variants)" if count else ""),
                              ref_type="genomics_file", ref_id=file_id)
        ctx.progress(100, "done")
    except Exception as exc:
        code = exc.code if isinstance(exc, IngestLimit) else "genomics_parse_failed"
        _fail_file(con, file_id, ctx.user_id, ctx.ukey, str(exc), code)
        if isinstance(exc, IngestLimit):
            raise
        raise RuntimeError(code) from None
    return {"file_id": file_id, "kind": kind, "variants": count, "meta": meta}


def _fail_file(con, file_id, user_id, ukey, message, code):
    with db_mod.tx(con):
        storage.require_active(con, user_id)
        con.execute("DELETE FROM genomics_variants WHERE file_id=? AND user_id=?",
                    (file_id, user_id))
        row = con.execute("SELECT * FROM genomics_files WHERE id=? AND user_id=?",
                          (file_id, user_id)).fetchone()
        if row is None:
            return
        old = storage.open_record(ukey, "files", row)
        enc = storage.seal_record(ukey, "files", user_id, file_id,
                                  {"name": old["name"], "sample": old["sample"],
                                   "meta": {"error": message[:300], "error_code": code}})
        con.execute("UPDATE genomics_files SET status='failed',payload_enc=?,updated=?"
                    " WHERE id=? AND user_id=?", (enc, _now(), file_id, user_id))


# ------------------------------------------------------------------ files
def h_files(rc):
    rows = rc.db.execute(
        "SELECT * FROM genomics_files"
        " WHERE user_id=? ORDER BY created DESC", (rc.user.id,)).fetchall()
    out = []
    for r in rows:
        d = storage.open_record(rc.ukey, "files", r)
        out.append(d)
    return ok({"files": out})


def h_file_detail(rc):
    row = _file_row(rc, rc.path["file_id"])
    n = rc.db.execute("SELECT COUNT(*) c FROM genomics_variants WHERE file_id=?",
                      (row["id"],)).fetchone()["c"]
    d = dict(row)
    d["variant_count"] = n
    return ok({"file": d})


def h_file_delete(rc):
    row = _file_row(rc, rc.path["file_id"])
    with db_mod.tx(rc.db):
        storage.require_active(rc.db, rc.user.id)
        rc.db.execute("DELETE FROM genomics_variants WHERE file_id=? AND user_id=?",
                      (row["id"], rc.user.id))
        rc.db.execute("DELETE FROM genomics_files WHERE id=? AND user_id=?",
                      (row["id"], rc.user.id))
    rc.blobs.delete(rc.user.id, row["blob_id"])
    rc.audit("genomics.delete_file", target_type="genomics_file", target_id=row["id"],
             meta={"status": row["status"]})
    timeline_mod.remove(rc.user.id, card="genomics", ref_type="genomics_file",
                        ref_id=row["id"])
    return ok({"deleted": row["id"]})


def h_job_status(rc):
    try:
        job = rc.jobs.get(rc.path["job_id"], rc.user.id)
    except Exception:
        raise NotFoundE("no such job")
    return ok({"job": {"id": job.id, "kind": job.kind, "status": job.status,
                       "progress": job.progress, "error": job.error}})


# ------------------------------------------------------------------ variants
_ZYG = {"hom_ref", "het", "hom_alt", "hemizygous", "no_call", "unknown", "hom", ""}


def h_variants(rc):
    q = "SELECT * FROM genomics_variants WHERE user_id=?"
    args: list = [rc.user.id]
    p = rc.query
    key = storage.index_key(rc.db, rc.ukey, rc.user.id)
    if p.get("file_id"):
        q += " AND file_id=?"
        args.append(p["file_id"])
    if p.get("gene"):
        q += " AND gene_tag=?"
        args.append(storage.tag(key, "gene", p["gene"].upper()))
    if p.get("significance"):
        q += " AND significance_tag=?"
        args.append(storage.tag(key, "significance", p["significance"]))
    if p.get("zygosity"):
        z = p["zygosity"]
        if z not in _ZYG:
            raise BadRequest(f"bad zygosity filter {z!r}")
        q += " AND zygosity_tag=?"
        args.append(storage.tag(key, "zygosity", z))
    if p.get("impact"):
        q += " AND impact_tag=?"
        args.append(storage.tag(key, "impact", p["impact"].upper()))
    mv = None
    if p.get("min_vaf"):
        try:
            mv = float(p["min_vaf"])
        except ValueError:
            raise BadRequest("min_vaf must be a number")
        if not math.isfinite(mv) or not 0 <= mv <= 1:
            raise BadRequest("min_vaf must be between zero and one")
    try:
        offset = max(0, int(p.get("offset", 0)))
        limit = min(VARIANT_LIMIT_CAP, max(1, int(p.get("limit", 100))))
    except ValueError:
        raise BadRequest("offset/limit must be integers")
    # Stable ingestion/id order replaces plaintext coordinate ordering. Exact
    # equality filters remain indexed; range filtering authenticates ciphertext
    # in bounded work instead of persisting a clinical numeric index.
    if mv is None:
        total = rc.db.execute("SELECT COUNT(*) c FROM (" + q + ")", args).fetchone()["c"]
        rows = rc.db.execute(q + " ORDER BY id LIMIT ? OFFSET ?", args + [limit, offset])
        out = [_variant_out(r, rc.ukey) for r in rows]
    else:
        total = 0
        out = []
        budget = WorkBudget(max_seconds=2.0)
        try:
            for r in rc.db.execute(q + " ORDER BY id", args):
                budget.record()
                value = _variant_out(r, rc.ukey)
                if value["vaf"] is None or value["vaf"] < mv:
                    continue
                if offset <= total < offset + limit:
                    out.append(value)
                total += 1
        except IngestLimit:
            raise ApiError("genomics_query_budget", 413) from None
    rc.audit("genomics.view", target_type="genomics_variants",
             meta={"rows": len(out), "total": total})
    return ok({"variants": out, "total": total, "offset": offset, "limit": limit})


def _variant_out(r, ukey) -> dict:
    return storage.open_variant(ukey, r)


def h_variant_detail(rc):
    row = rc.db.execute("SELECT * FROM genomics_variants WHERE id=? AND user_id=?",
                        (rc.path["variant_id"], rc.user.id)).fetchone()
    if row is None:
        raise NotFoundE("no such variant")
    out = _variant_out(row, rc.ukey)
    refdb = _refdb(rc)
    ann = annotate_mod.annotate(
        refdb, chrom=out["chrom"], pos=out["pos"], ref=out["ref"], alt=out["alt"],
        rsid=out["rsid"] or "", gene=out["gene"], hgvs_c=out["hgvs_c"],
        hgvs_p=out["hgvs_p"])
    out["annotation_detail"] = ann
    rc.audit("genomics.view", target_type="genomics_variant",
             target_id=str(row["id"]), meta={"rows": 1})
    return ok({"variant": out})


# ------------------------------------------------------------------ PGx
def h_pgx_run(rc):
    require_available(rc.settings)
    consent_mod.require(rc, "store")
    key = storage.index_key(rc.db, rc.ukey, rc.user.id)
    tags = [storage.tag(key, "gene", gene) for gene in pgx.GENES]
    rows = rc.db.execute(
        "SELECT * FROM genomics_variants WHERE user_id=? AND gene_tag IN ("
        + ",".join("?" for _ in tags) + ")", (rc.user.id, *tags))
    calls = []
    budget = WorkBudget(max_seconds=2.0, max_records=100_000)
    try:
        for r in rows:
            budget.record()
            value = _variant_out(r, rc.ukey)
            if value["rsid"]:
                calls.append(value)
    except IngestLimit:
        raise ApiError("genomics_query_budget", 413) from None
    build = None
    for r in rc.db.execute(
            "SELECT * FROM genomics_files WHERE user_id=? AND kind='vcf' LIMIT 1",
            (rc.user.id,)):
        build = storage.open_record(rc.ukey, "files", r)["meta"].get("build")
        break
    report = pgx.pgx_report(calls, build=build)
    payload = json.dumps(report, ensure_ascii=True).encode()
    blob = rc.blobs.put(rc.user.id, "genomics_pgx", payload, mime="application/json",
                        name_hint="pgx-report.json")
    report_id = "gp_" + secrets.token_hex(8)
    with db_mod.tx(rc.db):
        storage.require_active(rc.db, rc.user.id)
        rc.db.execute(
            "INSERT INTO genomics_pgx_reports(id, user_id, table_version, n_actionable,"
            " blob_id, created) VALUES(?,?,?,?,?,?)",
            (report_id, rc.user.id, report["table_version"], len(report["actionable"]),
             blob.id, _now()))
    rc.audit("genomics.pgx_run", target_type="genomics_pgx", target_id=report_id,
             meta={"actionable": len(report["actionable"]),
                   "markers": min(len(calls), 9999)})
    timeline_mod.emit(rc.user.id, card="genomics", kind="pgx_report",
                      occurred_at=_now(),
                      title="Pharmacogenomics report: "
                            f"{len(report['actionable'])} actionable gene(s)",
                      ref_type="genomics_pgx", ref_id=report_id)
    return ok({"report_id": report_id, "report": report}, status=201)


def h_pgx_latest(rc):
    row = rc.db.execute(
        "SELECT * FROM genomics_pgx_reports WHERE user_id=? ORDER BY created DESC LIMIT 1",
        (rc.user.id,)).fetchone()
    if row is None:
        raise NotFoundE("no stored pharmacogenomics report")
    data = rc.blobs.get(rc.user.id, row["blob_id"])
    return ok({"report_id": row["id"], "created": row["created"],
               "report": json.loads(data.decode())})


def _drop_blob(rc, blob_id) -> None:
    if blob_id:
        try:
            rc.blobs.delete(rc.user.id, blob_id)
        except BlobNotFound:
            pass


def h_pgx_delete(rc):
    """DELETE /api/genomics/pgx/{report_id} — remove a stored
    pharmacogenomics report. Deleting your own data needs no consent and
    works while the card itself is not available."""
    row = rc.db.execute(
        "SELECT id, blob_id FROM genomics_pgx_reports WHERE id=? AND user_id=?",
        (rc.path["report_id"], rc.user.id)).fetchone()
    if row is None:
        raise NotFoundE("no such report")
    with db_mod.tx(rc.db):
        storage.require_active(rc.db, rc.user.id)
        rc.db.execute("DELETE FROM genomics_pgx_reports WHERE id=? AND user_id=?",
                      (row["id"], rc.user.id))
    _drop_blob(rc, row["blob_id"])
    rc.audit("genomics.pgx_delete", target_type="genomics_pgx", target_id=row["id"],
             meta={"reports": 1})
    timeline_mod.remove(rc.user.id, card="genomics", ref_type="genomics_pgx",
                        ref_id=row["id"])
    return ok({"deleted": row["id"]})


def h_pgx_delete_all(rc):
    """DELETE /api/genomics/pgx — remove every stored pharmacogenomics
    report (each run stores one and the page shows the newest, so deleting
    only that one would bring an older one back). No consent needed."""
    rows = rc.db.execute(
        "SELECT id, blob_id FROM genomics_pgx_reports WHERE user_id=?",
        (rc.user.id,)).fetchall()
    with db_mod.tx(rc.db):
        storage.require_active(rc.db, rc.user.id)
        rc.db.execute("DELETE FROM genomics_pgx_reports WHERE user_id=?", (rc.user.id,))
    for row in rows:
        _drop_blob(rc, row["blob_id"])
        timeline_mod.remove(rc.user.id, card="genomics", ref_type="genomics_pgx",
                            ref_id=row["id"])
    rc.audit("genomics.pgx_delete", target_type="genomics_pgx_reports",
             meta={"reports": len(rows)})
    return ok({"deleted": len(rows)})


# ------------------------------------------------------------------ RNA
def h_rna_upload(rc):
    require_available(rc.settings)
    consent_mod.require(rc, "store")
    files = rc.files()
    if not files:
        raise BadRequest("no matrix uploaded")
    up = files[0]
    units = (rc.query.get("units") or "TPM").upper()
    try:
        mat = rna_mod.parse_matrix(up.data, units=units)
    except IngestLimit as exc:
        raise ApiError(exc.code, 413) from None
    except (UnicodeDecodeError, csv.Error):
        raise BadRequest("matrix must be valid UTF-8 CSV/TSV") from None
    except ValueError as e:
        raise BadRequest(f"bad matrix: {e}")
    if not mat.genes:
        raise BadRequest("matrix has no gene rows")
    payload = json.dumps({"genes": mat.genes, "samples": mat.samples,
                          "values": mat.values, "units": mat.units,
                          "sep": mat.sep, "warnings": mat.warnings},
                         ensure_ascii=True).encode()
    blob = rc.blobs.put(rc.user.id, "genomics_rna", payload, mime="application/json",
                        name_hint=up.filename[:200])
    set_id = "gr_" + secrets.token_hex(8)
    with db_mod.tx(rc.db):
        storage.require_active(rc.db, rc.user.id)
        enc = storage.seal_record(rc.ukey, "rna_sets", rc.user.id, set_id,
                                  {"name": up.filename[:200], "units": mat.units,
                                   "samples": mat.samples, "warnings": mat.warnings[:20]})
        rc.db.execute(
            "INSERT INTO genomics_rna_sets(id, user_id, name, units, blob_id, n_genes,"
            " n_samples, samples, warnings, created, payload_enc)"
            " VALUES(?,?,'','',?,?,?,'[]',NULL,?,?)",
            (set_id, rc.user.id, blob.id, len(mat.genes), len(mat.samples), _now(), enc))
    rc.audit("genomics.rna_upload", target_type="genomics_rna_set", target_id=set_id,
             meta={"genes": len(mat.genes), "samples": len(mat.samples)})
    timeline_mod.emit(rc.user.id, card="genomics", kind="rna_dataset",
                      occurred_at=_now(),
                      title=f"RNA dataset added: {up.filename[:60]} "
                            f"({len(mat.genes)} genes x {len(mat.samples)} samples)",
                      ref_type="genomics_rna_set", ref_id=set_id)
    return ok({"set_id": set_id, "units": mat.units, "genes": len(mat.genes),
               "samples": mat.samples, "warnings": mat.warnings[:20]}, status=201)


def _rna_set(rc, set_id: str):
    row = rc.db.execute("SELECT * FROM genomics_rna_sets WHERE id=? AND user_id=?",
                        (set_id, rc.user.id)).fetchone()
    if row is None:
        raise NotFoundE("no such RNA dataset")
    row = storage.open_record(rc.ukey, "rna_sets", row)
    data = json.loads(rc.blobs.get(rc.user.id, row["blob_id"]).decode())
    mat = rna_mod.RnaMatrix(genes=data["genes"], samples=data["samples"],
                            values={k: v for k, v in data["values"].items()},
                            units=data["units"], sep=data.get("sep", "\t"),
                            warnings=data.get("warnings", []))
    return row, mat


def h_rna_list(rc):
    rows = rc.db.execute(
        "SELECT * FROM genomics_rna_sets"
        " WHERE user_id=? ORDER BY created DESC", (rc.user.id,)).fetchall()
    out = [storage.open_record(rc.ukey, "rna_sets", r) for r in rows]
    return ok({"datasets": out})


def h_rna_detail(rc):
    row, mat = _rna_set(rc, rc.path["set_id"])
    try:
        top_n = min(100, max(1, int(rc.query.get("top", 20))))
    except ValueError:
        top_n = 20
    comps = rc.db.execute(
        "SELECT * FROM genomics_comparisons"
        " WHERE set_id=? AND user_id=? ORDER BY created DESC",
        (row["id"], rc.user.id)).fetchall()
    return ok({"set": row,
               "top": mat.top_n(top_n),
               "warnings": mat.warnings[:20],
               "comparisons": [storage.open_record(rc.ukey, "comparisons", c) for c in comps]})


def h_rna_compare(rc):
    require_available(rc.settings)
    consent_mod.require(rc, "store")
    body = rc.json()
    set_id = body.get("dataset_id", "")
    group_a = body.get("group_a") or []
    group_b = body.get("group_b") or []
    if not isinstance(group_a, list) or not isinstance(group_b, list):
        raise BadRequest("group_a/group_b must be arrays of sample names")
    if len(group_a) < 2 or len(group_b) < 2:
        raise BadRequest("each group needs at least 2 samples for a t-test")
    row, mat = _rna_set(rc, set_id)
    try:
        comp = rna_mod.compare_groups(mat, group_a, group_b)
    except ValueError as e:
        raise BadRequest(str(e))
    sig = sum(1 for c in comp if c.padj < 0.05 and abs(c.log2fc) >= 1)
    payload = json.dumps({"gene": [c.gene for c in comp],
                          "mean_a": [c.mean_a for c in comp],
                          "mean_b": [c.mean_b for c in comp],
                          "log2fc": [c.log2fc for c in comp],
                          "t": [c.t for c in comp], "df": [c.df for c in comp],
                          "pvalue": [c.pvalue for c in comp],
                          "padj": [c.padj for c in comp]}, ensure_ascii=True).encode()
    blob = rc.blobs.put(rc.user.id, "genomics_rna_cmp", payload,
                        mime="application/json", name_hint="comparison.json")
    comp_id = "gc_" + secrets.token_hex(8)
    with db_mod.tx(rc.db):
        storage.require_active(rc.db, rc.user.id)
        if rc.db.execute("SELECT 1 FROM genomics_rna_sets WHERE id=? AND user_id=?",
                         (set_id, rc.user.id)).fetchone() is None:
            raise NotFoundE("no such RNA dataset")
        enc = storage.seal_record(rc.ukey, "comparisons", rc.user.id, comp_id,
                                  {"group_a": group_a, "group_b": group_b})
        rc.db.execute(
            "INSERT INTO genomics_comparisons(id, user_id, set_id, group_a, group_b,"
            " n_genes, n_sig, blob_id, created, payload_enc)"
            " VALUES(?,?,?,'[]','[]',?,?,?,?,?)",
            (comp_id, rc.user.id, set_id, len(comp), sig, blob.id, _now(), enc))
    rc.audit("genomics.rna_compare", target_type="genomics_rna_set",
             target_id=set_id, meta={"genes": len(comp), "sig": sig})
    timeline_mod.emit(rc.user.id, card="genomics", kind="rna_comparison",
                      occurred_at=_now(),
                      title=f"RNA comparison: {group_a[0]}… vs {group_b[0]}… "
                            f"({sig} significant genes)",
                      ref_type="genomics_rna_cmp", ref_id=comp_id)
    out = [c.__dict__ for c in comp[:100]]
    return ok({"comparison_id": comp_id, "n_genes": len(comp), "n_sig": sig,
               "rows": out, "table": json.loads(payload.decode())}, status=201)


def h_rna_comparison(rc):
    row = rc.db.execute("SELECT * FROM genomics_comparisons WHERE id=? AND user_id=?",
                        (rc.path["comparison_id"], rc.user.id)).fetchone()
    if row is None:
        raise NotFoundE("no such comparison")
    row = storage.open_record(rc.ukey, "comparisons", row)
    data = json.loads(rc.blobs.get(rc.user.id, row["blob_id"]).decode())
    rows = [dict(zip(("gene", "mean_a", "mean_b", "log2fc", "t", "df", "pvalue", "padj"),
                     (data["gene"][i], data["mean_a"][i], data["mean_b"][i],
                      data["log2fc"][i], data["t"][i], data["df"][i],
                      data["pvalue"][i], data["padj"][i])))
            for i in range(len(data["gene"]))]
    return ok({"comparison": row,
               "rows": rows[:200], "n_genes": len(rows)})


def h_rna_comparison_delete(rc):
    """DELETE /api/genomics/rna/comparisons/{comparison_id} — remove one
    stored comparison (no consent needed to delete)."""
    row = rc.db.execute(
        "SELECT id, blob_id FROM genomics_comparisons WHERE id=? AND user_id=?",
        (rc.path["comparison_id"], rc.user.id)).fetchone()
    if row is None:
        raise NotFoundE("no such comparison")
    with db_mod.tx(rc.db):
        storage.require_active(rc.db, rc.user.id)
        rc.db.execute("DELETE FROM genomics_comparisons WHERE id=? AND user_id=?",
                      (row["id"], rc.user.id))
    _drop_blob(rc, row["blob_id"])
    rc.audit("genomics.rna_compare_delete", target_type="genomics_rna_cmp",
             target_id=row["id"])
    timeline_mod.remove(rc.user.id, card="genomics", ref_type="genomics_rna_cmp",
                        ref_id=row["id"])
    return ok({"deleted": row["id"]})


def h_rna_delete(rc):
    """DELETE /api/genomics/rna/datasets/{set_id} — remove an RNA dataset,
    every comparison made from it and their stored files (no consent needed
    to delete)."""
    row = rc.db.execute(
        "SELECT id, blob_id FROM genomics_rna_sets WHERE id=? AND user_id=?",
        (rc.path["set_id"], rc.user.id)).fetchone()
    if row is None:
        raise NotFoundE("no such RNA dataset")
    comps = rc.db.execute(
        "SELECT id, blob_id FROM genomics_comparisons WHERE set_id=? AND user_id=?",
        (row["id"], rc.user.id)).fetchall()
    with db_mod.tx(rc.db):
        storage.require_active(rc.db, rc.user.id)
        rc.db.execute("DELETE FROM genomics_comparisons WHERE set_id=? AND user_id=?",
                      (row["id"], rc.user.id))
        rc.db.execute("DELETE FROM genomics_rna_sets WHERE id=? AND user_id=?",
                      (row["id"], rc.user.id))
    for comp in comps:
        _drop_blob(rc, comp["blob_id"])
        timeline_mod.remove(rc.user.id, card="genomics", ref_type="genomics_rna_cmp",
                            ref_id=comp["id"])
    _drop_blob(rc, row["blob_id"])
    rc.audit("genomics.rna_delete", target_type="genomics_rna_set", target_id=row["id"],
             meta={"comparisons": len(comps)})
    timeline_mod.remove(rc.user.id, card="genomics", ref_type="genomics_rna_set",
                        ref_id=row["id"])
    return ok({"deleted": row["id"], "comparisons_deleted": len(comps)})


# ------------------------------------------------------------------ sequence tools
def h_seq(rc):
    require_available(rc.settings)
    body = rc.json()
    tool = body.get("tool", "")
    seq = body.get("sequence", "")
    if len(seq) > SEQ_INPUT_CAP:
        raise BadRequest(f"sequence too large (cap {SEQ_INPUT_CAP} bytes)")
    if not seq.strip():
        raise BadRequest("sequence required")
    try:
        if tool == "revcomp":
            return ok({"tool": tool, "result": seqtools.revcomp(seq)})
        if tool == "translate":
            frame = int(body.get("frame", 1))
            return ok({"tool": tool, "frame": frame,
                       "result": seqtools.translate(seq, frame=frame)})
        if tool == "six_frames":
            return ok({"tool": tool, "frames": seqtools.six_frames(seq)})
        if tool == "orfs":
            min_aa = int(body.get("min_aa", 30))
            return ok({"tool": tool,
                       "orfs": [o.__dict__ for o in seqtools.find_orfs(seq, min_aa=min_aa)]})
        if tool == "gc":
            return ok({"tool": tool, "gc": round(seqtools.gc_content(seq), 6),
                       "length": len(seq.strip())})
        if tool == "codon_usage":
            return ok({"tool": tool, **seqtools.codon_usage(seq)})
    except ValueError as e:
        raise BadRequest(str(e))
    raise BadRequest(f"unknown tool {tool!r}")


# ------------------------------------------------------------------ AI explain
def h_explain(rc):
    require_available(rc.settings)
    consent_mod.require(rc, "ai_processing")
    consent_mod.require(rc, "literature")
    body = rc.json()
    refdb = _refdb(rc)
    variant = None
    if body.get("variant_id"):
        row = rc.db.execute("SELECT * FROM genomics_variants WHERE id=? AND user_id=?",
                            (body["variant_id"], rc.user.id)).fetchone()
        if row is None:
            raise NotFoundE("no such variant")
        variant = _variant_out(row, rc.ukey)
    asked = body.get("gene")
    if asked is not None and not isinstance(asked, str):
        raise BadRequest("gene must be a gene symbol")
    asked = (asked or "").strip()
    if asked:
        # A gene named in the request goes into the prompt and the literature
        # search, so it has to be a gene symbol and nothing more.
        symbol = gene_symbol(asked)
        if symbol is None:
            raise BadRequest("gene must be a gene symbol: letters, digits and hyphens,"
                             " such as BRCA1")
        gene = symbol
    else:
        # The gene of a stored variant is the file's own text: it is shown and
        # explained as it is, and searched for only when it is a gene symbol.
        gene = str((variant or {}).get("gene") or "").strip()
        symbol = gene_symbol(gene)
    if not variant and not gene:
        raise BadRequest("variant_id or gene required")
    # The finding itself and nothing that identifies the account, the file or
    # the row it is stored in.
    finding = ({k: variant.get(k) for k in storage.VARIANT_FIELDS} if variant
               else {"gene": gene})
    context = json.dumps(finding, ensure_ascii=True)
    prompt = (
        "Explain this genomic finding for a patient in plain language. Cover what the"
        " gene does, what the variant means, and what follow-up is typical. The finding"
        f" is from the person's own genomic data. Finding: {context[:4000]}")
    try:
        res = rc.ai.chat(
            [{"role": "user", "content": prompt}],
            # no output limit of its own: 4,000 was the reasoning model's floor,
            # and its thinking alone can use that up (ERRATA E17)
            role="reason", purpose="genomics.explain",
            user_id=rc.user.id)
    except AIUnavailable:
        rc.audit("genomics.explain", meta={"ok": False, "variant": "yes" if variant else "no"})
        return ok({"degraded": True,
                   "message": "AI assistance is unavailable right now; "
                              "the genomic data itself is unaffected.",
                   "ai_draft": False, "citations": []}, status=200)
    try:
        lit = rc.lit.search(literature_query(symbol),
                            k=5, user_id=rc.user.id, purpose="genomics.explain")
        degraded_lit = False
    except AIUnavailable:
        lit = []
        degraded_lit = True
    rc.audit("genomics.explain", meta={"ok": True, "lit": not degraded_lit,
                                       "variant": "yes" if variant else "no"})
    return ok({
        "ai_draft": True, "model": res.model,
        "explanation": res.text,
        "degraded_lit": degraded_lit,
        "citations": [c.__dict__ for c in lit],
        "subject": {"gene": gene, "variant_id": (variant or {}).get("id")},
    })


# ------------------------------------------------------------------ export + summary
def _variants_csv(rc) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["id", "file_id", "chrom", "pos", "ref", "alt", "rsid", "gene",
                "hgvs_c", "hgvs_p", "zygosity", "significance", "impact", "vaf"])
    rows = rc.db.execute(
        "SELECT * FROM genomics_variants WHERE user_id=? ORDER BY id", (rc.user.id,))
    fields = ["id", "file_id", "chrom", "pos", "ref", "alt", "rsid", "gene",
              "hgvs_c", "hgvs_p", "zygosity", "significance", "impact", "vaf"]
    for r in rows:
        value = _variant_out(r, rc.ukey)
        w.writerow([csv_cell(value[k]) for k in fields])
    return buf.getvalue().encode()


def export_lane(rc) -> dict[str, bytes]:
    files: dict[str, bytes] = {"variants.csv": _variants_csv(rc)}
    row = rc.db.execute(
        "SELECT * FROM genomics_pgx_reports WHERE user_id=? ORDER BY created DESC LIMIT 1",
        (rc.user.id,)).fetchone()
    if row is not None:
        files["pgx-report.json"] = rc.blobs.get(rc.user.id, row["blob_id"])
    rna_rows = rc.db.execute(
        "SELECT * FROM genomics_rna_sets"
        " WHERE user_id=?", (rc.user.id,)).fetchall()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["id", "name", "units", "n_genes", "n_samples", "created"])
    for r in rna_rows:
        value = storage.open_record(rc.ukey, "rna_sets", r)
        w.writerow([csv_cell(value[k])
                    for k in ("id", "name", "units", "n_genes", "n_samples", "created")])
    files["rna-datasets.csv"] = buf.getvalue().encode()
    rc.audit("genomics.export", meta={"files": len(files)})
    return files


def h_export(rc):
    files = export_lane(rc)
    body = files["variants.csv"]
    return raw(body, "text/csv", download_name="balm-genomics-variants.csv")


def summary(rc) -> dict:
    if getattr(rc.settings, "env", None) not in ("dev", "test"):
        value = capability(rc.settings)
        return {"rows": value["rows"], "badge": {"text": value["badge"], "tone": "hold"},
                "source": value["source"], "as_of": None}
    db = rc.db
    key = storage.index_key(db, rc.ukey, rc.user.id)
    files = db.execute("SELECT COUNT(*) c FROM genomics_files WHERE user_id=?",
                       (rc.user.id,)).fetchone()["c"]
    variants = db.execute("SELECT COUNT(*) c FROM genomics_variants WHERE user_id=?",
                          (rc.user.id,)).fetchone()["c"]
    plp = db.execute(
        "SELECT COUNT(*) c FROM genomics_variants WHERE user_id=? AND significance_tag IN (?,?)",
        (rc.user.id, storage.tag(key, "significance", "Pathogenic"),
         storage.tag(key, "significance", "Likely pathogenic"))).fetchone()["c"]
    pgx_n = db.execute(
        "SELECT n_actionable FROM genomics_pgx_reports WHERE user_id=?"
        " ORDER BY created DESC LIMIT 1", (rc.user.id,)).fetchone()
    rna_n = db.execute("SELECT COUNT(*) c FROM genomics_rna_sets WHERE user_id=?",
                       (rc.user.id,)).fetchone()["c"]
    as_of = db.execute("SELECT updated FROM genomics_files WHERE user_id=?"
                       " ORDER BY updated DESC LIMIT 1", (rc.user.id,)).fetchone()
    return {
        "rows": [
            {"label": "Genomic files", "value": str(files)},
            {"label": "Variants", "value": str(variants)},
            {"label": "Pathogenic / likely pathogenic", "value": str(plp)},
            {"label": "PGx actionable genes", "value": str(pgx_n["n_actionable"] if pgx_n else 0)},
            {"label": "RNA datasets", "value": str(rna_n)},
        ],
        # plain words on the home tile (it used to read "2 P/LP")
        "badge": ({"text": (f"{plp} finding{'' if plp == 1 else 's'} to discuss"
                            if plp else "nothing flagged"),
                   "tone": "hold" if plp else "pass"}
                  if variants else None),
        "source": "genomics lane",
        "as_of": as_of["updated"] if as_of else _now(),
    }


def h_availability(rc):
    return ok(capability(rc.settings))


# Trusted server metadata is checked before parsing by the core adapter. The
# same guard remains at every direct entry (including queued/replayed work).
for _producer in (h_upload, h_rna_upload, h_rna_compare, h_pgx_run, h_seq, h_explain):
    _producer._availability_check = require_available


LANE = Lane(
    id="genomics",
    title="DNA/RNA Engine",
    card=CardSpec(kind="genomics", title="DNA/RNA Engine", summary=summary),
    routes=[
        Route("GET", "/availability", h_availability),
        Route("POST", "/upload", h_upload, upload=True),
        Route("GET", "/files", h_files),
        Route("GET", "/files/{file_id}", h_file_detail),
        Route("DELETE", "/files/{file_id}", h_file_delete),
        Route("GET", "/jobs/{job_id}", h_job_status),
        Route("GET", "/variants", h_variants),
        Route("GET", "/variants/{variant_id}", h_variant_detail),
        Route("POST", "/pgx/run", h_pgx_run),
        Route("GET", "/pgx", h_pgx_latest),
        Route("DELETE", "/pgx", h_pgx_delete_all),
        Route("DELETE", "/pgx/{report_id}", h_pgx_delete),
        Route("POST", "/rna/upload", h_rna_upload, upload=True),
        Route("GET", "/rna/datasets", h_rna_list),
        Route("GET", "/rna/datasets/{set_id}", h_rna_detail),
        Route("DELETE", "/rna/datasets/{set_id}", h_rna_delete),
        Route("POST", "/rna/compare", h_rna_compare),
        Route("GET", "/rna/comparisons/{comparison_id}", h_rna_comparison),
        Route("DELETE", "/rna/comparisons/{comparison_id}", h_rna_comparison_delete),
        Route("POST", "/seq", h_seq),
        Route("POST", "/explain", h_explain),
        Route("GET", "/export", h_export),
    ],
    migrations=MIGRATIONS,
    jobs={"genomics.parse": job_parse},
    on_startup=storage.migrate_at_rest,
    export=export_lane,
    on_user_delete=storage.on_user_delete,
)
