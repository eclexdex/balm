"""Local genomics reference DB (ClinVar subset + MANE + HGNC) built at deploy time.

The SQLite file (default <data_dir>/genomics_reference.sqlite, override with
BALM_GENOMICS_REF) is built by balm/lanes/genomics/build_reference.py. Tests
build it from tiny hand-made fixtures. When the DB is missing the lane still
works: annotations come back with reference unavailable (never a crash).
"""
from __future__ import annotations

import os
import sqlite3
import threading
from dataclasses import dataclass
from functools import lru_cache

SIGNIFICANCE_ORDER = {
    "Pathogenic": 4, "Likely pathogenic": 3, "Uncertain significance": 2,
    "Likely benign": 1, "Benign": 0, "Drug response": 2,
}


def default_ref_path(data_dir: str | None = None) -> str:
    env = os.environ.get("BALM_GENOMICS_REF")
    if env:
        return env
    base = data_dir or os.environ.get("BALM_DATA_DIR") or "."
    return os.path.join(base, "genomics_reference.sqlite")


class ReferenceUnavailable(Exception):
    pass


@dataclass
class RefStatus:
    available: bool
    path: str
    built_at: str | None = None
    clinvar_count: int = 0
    gene_count: int = 0


class RefDB:
    """Read-only accessor; safe to cache per path (deploy-built, immutable)."""

    def __init__(self, path: str):
        self.path = path
        self._local = threading.local()
        self.available = os.path.exists(path)
        if self.available:
            try:
                con = self._con()
                row = con.execute("SELECT value FROM gen_ref_meta WHERE key='built_at'").fetchone()
                self.built_at = row["value"] if row else None
                row = con.execute("SELECT COUNT(*) c FROM gen_ref_clinvar").fetchone()
                self.clinvar_count = row["c"]
                row = con.execute("SELECT COUNT(*) c FROM gen_ref_genes").fetchone()
                self.gene_count = row["c"]
            except sqlite3.Error:
                self.available = False

    def _con(self) -> sqlite3.Connection:
        con = getattr(self._local, "con", None)
        if con is None:
            con = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True)
            con.row_factory = sqlite3.Row
            self._local.con = con
        return con

    def status(self) -> dict:
        if not self.available:
            return {"available": False, "path": self.path}
        return {"available": True, "path": self.path, "built_at": self.built_at,
                "clinvar_count": self.clinvar_count, "gene_count": self.gene_count}

    # ---------------------------------------------------------------- ClinVar
    def clinvar_by_variant(self, chrom: str, pos: int, ref: str, alt: str) -> dict | None:
        if not self.available:
            return None
        row = self._con().execute(
            "SELECT * FROM gen_ref_clinvar WHERE chrom=? AND pos=? AND ref=? AND alt=?",
            (chrom, pos, ref.upper(), alt.upper())).fetchone()
        return dict(row) if row else None

    def clinvar_by_rsid(self, rsid: str) -> list[dict]:
        if not self.available or not rsid:
            return []
        rows = self._con().execute(
            "SELECT * FROM gen_ref_clinvar WHERE rsid=? ORDER BY gene", (rsid.lower(),)).fetchall()
        return [dict(r) for r in rows]

    # ---------------------------------------------------------------- genes
    def gene(self, symbol: str) -> dict | None:
        """Exact symbol, else alias (HGNC previous/alias)."""
        if not self.available or not symbol:
            return None
        con = self._con()
        row = con.execute("SELECT * FROM gen_ref_genes WHERE symbol=?", (symbol.upper(),)).fetchone()
        if row is None:
            row = con.execute("SELECT g.* FROM gen_ref_genes g JOIN gen_ref_alias a"
                              " ON a.symbol=g.symbol WHERE a.alias=?",
                              (symbol.upper(),)).fetchone()
        return dict(row) if row else None

    def genes_by_symbol_prefix(self, prefix: str, limit: int = 20) -> list[dict]:
        if not self.available or not prefix:
            return []
        rows = self._con().execute(
            "SELECT * FROM gen_ref_genes WHERE symbol LIKE ? ORDER BY symbol LIMIT ?",
            (prefix.upper() + "%", limit)).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------- RX7 check_variant adapter API
    def check_transcript(self, symbol: str | None, accession: str | None) -> dict:
        sel = self.mane_select(symbol) if symbol else None
        out = {"mane_select": sel["mane_select"] if sel else None,
               "mane_select_ensembl": sel["ensembl_select"] if sel else None,
               "release": "local ref db"}
        if not accession:
            out["status"] = "not_reported" if sel else "unknown_gene"
            return out
        base = accession.split(".")[0]
        row = None
        if self.available:
            row = self._con().execute(
                "SELECT * FROM gen_ref_transcripts WHERE acc_base=?", (base,)).fetchone()
        if row is None:
            out["status"] = "non_mane_transcript"
            return out
        sym = row["gene"]
        if symbol and sym != symbol.upper():
            out.update(status="transcript_of_other_gene", transcript_gene=sym)
            return out
        kind = row["kind"]
        same_version = not accession or row["acc"] == accession or "." not in accession
        out["status"] = kind if same_version else f"{kind}_other_version"
        out["matched"] = row["acc"]
        return out

    def seq_for(self, symbol: str | None, accession: str | None = None) -> dict | None:
        if not self.available:
            return None
        con = self._con()
        row = None
        if accession:
            row = con.execute("SELECT * FROM gen_ref_seqs WHERE acc_base=?",
                              (accession.split(".")[0],)).fetchone()
        elif symbol:
            row = con.execute("SELECT * FROM gen_ref_seqs WHERE gene=? ORDER BY kind",
                              (symbol.upper(),)).fetchone()
        if row is None:
            return None
        return {"transcript": row["acc"], "gene": row["gene"], "mrna": row["mrna"],
                "protein_seq": row["protein"], "protein": row["protein"],
                "cds_start": row["cds_start"], "cds_end": row["cds_end"]}

    def mane_select(self, symbol: str | None) -> dict | None:
        if not self.available or not symbol:
            return None
        row = self._con().execute(
            "SELECT * FROM gen_ref_transcripts WHERE gene=? AND kind='mane_select'",
            (symbol.upper(),)).fetchone()
        if row is None:
            g = self.gene(symbol)
            if g and g.get("mane_select"):
                return {"mane_select": g["mane_select"], "ensembl_select": None}
            return None
        return {"mane_select": row["acc"], "ensembl_select": None}


@lru_cache(maxsize=8)
def get_ref(path: str) -> RefDB:
    return RefDB(path)
