"""Ingest service: decrypted in-memory bytes -> streamed parse -> batched insert.

Bounded memory by design: the source bytes BlobStore.get() returns are wrapped
in a fresh io.BytesIO per parser call (reader.open_binary; gzip streams via
gzip.GzipFile over the same BytesIO) and read line-by-line, NEVER written to
disk (CONTRACT §3: plaintext must not touch disk — no spool files, no temps).
Variants are inserted in batches; a 200 MB VCF parses in well under the 500 MB
RSS gate (measured in tests/lanes/genomics/test_memory.py).
"""
from __future__ import annotations

import sqlite3
from functools import wraps
from typing import BinaryIO, Iterable

from balm.core import db

from . import annotate as annotate_mod
from . import consumer as consumer_mod
from . import fasta as fasta_mod
from . import mafparse, pgx, storage, vcfparse
from .reader import WorkBudget, iter_lines, sniff_kind
from .reference import RefDB

BATCH = 2000


def _insert_variants(con, rows, *, ukey, index_key, budget):
    storage.insert_variants(con, rows, ukey=ukey, key=index_key, budget=budget)


def _clean_partial_on_error(fn):
    @wraps(fn)
    def guarded(source, con, *, file_id, user_id, **kwargs):
        try:
            return fn(source, con, file_id=file_id, user_id=user_id, **kwargs)
        except Exception:
            with db.tx(con):
                con.execute("DELETE FROM genomics_variants WHERE file_id=? AND user_id=?",
                            (file_id, user_id))
            raise
    return guarded


@_clean_partial_on_error
def ingest_vcf(source, con: sqlite3.Connection, *, file_id: str, user_id: str,
               refdb: RefDB, sample: str | None = None,
               include_filtered: bool = False, progress=None, ukey=None,
               index_key=None, budget=None) -> dict:
    budget = budget or WorkBudget()
    rdr = vcfparse.VCFReader(source, sample=sample, include_filtered=include_filtered,
                             budget=budget)
    if rdr.meta["version"] and not vcfparse.vcf_version_ok(rdr.meta["version"]):
        raise vcfparse.VCFParseError(
            f"unsupported VCF version {rdr.meta['version']} (supported: 4.1-4.3)")

    def base_of(v: vcfparse.Variant):
        return (v.chrom, v.pos, v.ref, v.alt, v.rsid, v.gene, v.hgvs_c, v.hgvs_p,
                v.zygosity, v.phased, v.genotype, None, v.impact, v.consequence,
                v.vaf, v.depth, v.symbolic, v.filter)

    out = _stream_insert(rdr, base_of, con, file_id=file_id, user_id=user_id,
                         refdb=refdb, meta=dict(rdr.meta), stats=rdr.stats,
                         progress=progress, ukey=ukey, index_key=index_key, budget=budget)
    out["sample"] = rdr.sample
    return out


@_clean_partial_on_error
def ingest_maf(source, con: sqlite3.Connection, *, file_id: str, user_id: str,
               refdb: RefDB, progress=None, ukey=None, index_key=None, budget=None) -> dict:
    budget = budget or WorkBudget()
    def base_of(v: mafparse.MafVariant):
        return (v.chrom, v.pos, v.ref, v.alt, v.rsid, v.gene, v.hgvs_c, v.hgvs_p,
                "unknown", False, "", None, v.impact, v.variant_class, v.vaf, None,
                False, "PASS")

    return _stream_insert(mafparse.parse_maf(source, budget=budget), base_of, con, file_id=file_id,
                          user_id=user_id, refdb=refdb, meta={"kind": "maf"},
                          stats={}, progress=progress, ukey=ukey, index_key=index_key,
                          budget=budget)


@_clean_partial_on_error
def ingest_consumer(source, con: sqlite3.Connection, *, file_id: str, user_id: str,
                    refdb: RefDB, kind: str, build: str | None = None, progress=None,
                    ukey=None, index_key=None, budget=None) -> dict:
    budget = budget or WorkBudget()
    it = (consumer_mod.parse_23andme(source, budget=budget) if kind == "t23"
          else consumer_mod.parse_ancestry(source, budget=budget))
    n = 0
    batch: list[tuple] = []
    seen: set[tuple] = set()

    def flush():
        if batch:
            _insert_variants(con, batch, ukey=ukey, index_key=index_key, budget=budget)
            batch.clear()

    for c in it:
        n += 1
        if c.rsid in seen:
            continue
        seen.add(c.rsid)
        pm = annotate_mod._pgx_marker_lookup(c.rsid, c.chrom, c.pos)
        cv_hits = refdb.clinvar_by_rsid(c.rsid)
        cv = cv_hits[0] if cv_hits else None
        known = pm or cv
        gene = pm["gene"] if pm else (cv["gene"] if cv else None)
        ref = (known or {}).get("ref", "")
        alt = (known or {}).get("alt", "")
        significance = "Drug response" if pm else None
        zyg = annotate_mod.resolve_zygosity(c.genotype, ref, alt) if known else c.zygosity
        ann = annotate_mod.annotate(refdb, chrom=c.chrom, pos=c.pos, ref=ref, alt=alt,
                                    rsid=c.rsid, gene=gene)
        batch.append((file_id, user_id, c.chrom, c.pos, ref, alt, c.rsid, gene,
                      None, None, zyg, False, c.genotype, significance, None, None,
                      None, None, False, None,
                      {"significance": ann.get("significance"),
                       "gene_resolved": gene,
                       "letters_zygosity": c.zygosity}))
        if len(batch) >= BATCH:
            flush()
        if progress and n % 50000 == 0:
            progress(min(95, n // 20000), "parsing consumer genotypes")
    flush()
    budget.check()
    return {"variants": len(seen), "records": n, "kind": kind,
            "vendor": consumer_mod.consumer_meta(source, budget=budget)
            if hasattr(source, "read") or isinstance(source, (str, bytes)) else {}}


def ingest_fasta(source, *, kind: str, budget=None) -> dict:
    budget = budget or WorkBudget()
    summary = fasta_mod.summarize_fasta(source, budget=budget) if kind == "fasta" \
        else fasta_mod.summarize_fastq(source, budget=budget)
    budget.check()
    gc_frac = summary.total_gc / summary.total_acgt if summary.total_acgt else 0.0
    return {"kind": kind, "records": summary.records, "total_bases": summary.total_bases,
            "gc_content": round(gc_frac, 6), "n_count": summary.n_count,
            "first_ids": summary.first_ids}


def _stream_insert(iterator, base_of, con: sqlite3.Connection, *, file_id, user_id,
                   refdb: RefDB, meta: dict, stats: dict, progress=None,
                   ukey=None, index_key=None, budget=None) -> dict:
    budget = budget or WorkBudget()
    n = 0
    batch: list[tuple] = []

    def flush():
        if batch:
            _insert_variants(con, batch, ukey=ukey, index_key=index_key, budget=budget)
            batch.clear()

    for item in iterator:
        n += 1
        v = list(base_of(item))
        ann = annotate_mod.annotate(refdb, chrom=v[0], pos=v[1], ref=v[2], alt=v[3],
                                    rsid=v[4] or "", gene=v[5], hgvs_c=v[6], hgvs_p=v[7])
        if ann.get("gene"):
            v[5] = ann["gene"]  # resolved gene beats a missing/CSQ gene
        batch.append(tuple((file_id, user_id) + tuple(v) + (
            {"significance": ann.get("significance"), "review": ann.get("review"),
             "gene_resolved": ann.get("gene"), "pgx_marker": ann.get("pgx_marker")},)))
        if len(batch) >= BATCH:
            flush()
        if progress and n % 50000 == 0:
            progress(min(95, n // 20000), "parsing variants")
    flush()
    budget.check()
    out = dict(meta)
    out["stats"] = {k: val for k, val in stats.items() if isinstance(val, (int, float, str, bool))}
    out["variants"] = n
    return out
