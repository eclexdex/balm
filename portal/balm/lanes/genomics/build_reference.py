"""Deploy-time genomics reference builder: ClinVar subset + MANE + HGNC -> SQLite.

Two modes:
  --source-dir DIR   build from tiny hand-made fixture files (tests, offline).
  (default)          download public sources (urllib, deploy machine only).

NEVER run the download mode in tests (CONTRACT §0: full downloads happen in
deploy-time build scripts only). Output: --out (default
<data_dir>/genomics_reference.sqlite; BALM_GENOMICS_REF overrides).

Fixture formats (TSV, first line = header):
  clinvar.tsv  chrom pos ref alt rsid gene significance hgvs_c hgvs_p review
  mane.tsv     gene acc kind [ensembl]
  hgnc.tsv     symbol hgnc_id name [aliases comma-sep]
  seqs.tsv     acc gene kind mrna cds_start [cds_end|auto] [protein|auto]
"""
from __future__ import annotations

import argparse
import csv
import gzip
import io
import os
import sqlite3
import sys
import urllib.request
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS gen_ref_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS gen_ref_genes(symbol TEXT PRIMARY KEY, hgnc_id TEXT,
  name TEXT, mane_select TEXT, mane_plus TEXT);
CREATE TABLE IF NOT EXISTS gen_ref_alias(alias TEXT, symbol TEXT,
  PRIMARY KEY(alias, symbol));
CREATE TABLE IF NOT EXISTS gen_ref_transcripts(acc TEXT PRIMARY KEY, acc_base TEXT,
  gene TEXT, kind TEXT, ensembl TEXT);
CREATE INDEX IF NOT EXISTS gen_ref_tx_gene ON gen_ref_transcripts(gene);
CREATE TABLE IF NOT EXISTS gen_ref_seqs(acc TEXT PRIMARY KEY, acc_base TEXT, gene TEXT,
  kind TEXT, mrna TEXT, protein TEXT, cds_start INTEGER, cds_end INTEGER);
CREATE TABLE IF NOT EXISTS gen_ref_clinvar(chrom TEXT, pos INTEGER, ref TEXT, alt TEXT,
  rsid TEXT, gene TEXT, significance TEXT, hgvs_c TEXT, hgvs_p TEXT, review TEXT,
  PRIMARY KEY(chrom, pos, ref, alt));
CREATE INDEX IF NOT EXISTS gen_ref_cv_rsid ON gen_ref_clinvar(rsid);
CREATE INDEX IF NOT EXISTS gen_ref_cv_gene ON gen_ref_clinvar(gene);
"""

# Deploy-time sources (public; download only on the deploy machine).
URL_CLINVAR = "https://ftp.ncbi.nlm.nih.gov/pub/clinvar/tab_delimited/variant_summary.txt.gz"
URL_MANE = "https://ftp.ncbi.nlm.nih.gov/refseq/MANE/MANE_human/current/MANE_summary.fixed.tsv.gz"
URL_HGNC = "https://ftp.ebi.ac.uk/pub/databases/genenames/hgnc/tsv/hgnc_complete_set.txt"

CODON_TABLE = {}
_B = "TCAG"
_AAS = "FFLLSSSSYY**CC*WLLLLPPPPHHQQRRRRIIIMTTTTNNKKSSRRVVVVAAAADDEEGGGG"
for _i, _a in enumerate(_B):
    for _j, _b in enumerate(_B):
        for _k, _c in enumerate(_B):
            CODON_TABLE[_a + _b + _c] = _AAS[16 * _i + 4 * _j + _k]


def translate_cds(cds: str) -> str:
    aa = []
    for i in range(0, len(cds) - 2, 3):
        a = CODON_TABLE.get(cds[i:i + 3], "X")
        aa.append(a)
        if a == "*":
            break
    return "".join(aa)


def open_ref(path: str) -> sqlite3.Connection:
    con = sqlite3.connect(path)
    con.executescript(SCHEMA)
    return con


def _write_rows(con: sqlite3.Connection, genes, aliases, tx, seqs, clinvar,
                sources: dict[str, str]) -> None:
    with con:
        con.executemany("INSERT OR REPLACE INTO gen_ref_genes VALUES(?,?,?,?,?)", genes)
        con.executemany("INSERT OR REPLACE INTO gen_ref_alias VALUES(?,?)", aliases)
        con.executemany("INSERT OR REPLACE INTO gen_ref_transcripts VALUES(?,?,?,?,?)", tx)
        con.executemany("INSERT OR REPLACE INTO gen_ref_seqs VALUES(?,?,?,?,?,?,?,?)", seqs)
        con.executemany("INSERT OR REPLACE INTO gen_ref_clinvar VALUES(?,?,?,?,?,?,?,?,?,?)",
                        clinvar)
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        for k, v in {"built_at": now, **sources}.items():
            con.execute("INSERT OR REPLACE INTO gen_ref_meta VALUES(?,?)", (k, v))


# ---------------------------------------------------------------- fixture mode
def build_from_source_dir(source_dir: str, out_path: str) -> dict:
    def read_tsv(name: str, required: bool = True):
        p = os.path.join(source_dir, name)
        if not os.path.exists(p):
            if required:
                raise FileNotFoundError(p)
            return []
        with open(p, newline="") as f:
            return list(csv.DictReader(f, delimiter="\t"))

    genes, aliases, tx, seqs = [], [], [], []
    mane_acc: dict[str, tuple[str, str]] = {}
    for r in read_tsv("mane.tsv", required=False):
        gene = r["gene"].upper()
        mane_acc[gene] = (r["acc"], r.get("kind") or "mane_select")
        tx.append((r["acc"], r["acc"].split(".")[0], gene,
                   r.get("kind") or "mane_select", r.get("ensembl") or None))
    for r in read_tsv("hgnc.tsv", required=False):
        sym = r["symbol"].upper()
        mane = mane_acc.get(sym, (None, None))
        genes.append((sym, r.get("hgnc_id") or "", r.get("name") or "",
                      mane[0], None))
        for a in filter(None, (r.get("aliases") or "").split(",")):
            aliases.append((a.strip().upper(), sym))
    for sym, (acc, _kind) in mane_acc.items():
        if sym not in {g[0] for g in genes}:
            genes.append((sym, "", "", acc, None))
    for r in read_tsv("seqs.tsv", required=False):
        mrna = r["mrna"].upper()
        cds_start = int(r["cds_start"])
        cds_end = int(r["cds_end"]) if r.get("cds_end") not in (None, "", ".") \
            else cds_start + (len(mrna) - cds_start) // 3 * 3
        protein = r.get("protein")
        if not protein or protein == ".":
            protein = translate_cds(mrna[cds_start:cds_end])
        seqs.append((r["acc"], r["acc"].split(".")[0], r["gene"].upper(),
                     r.get("kind") or "mane_select", mrna, protein, cds_start, cds_end))
        if r["gene"].upper() not in {g[0] for g in genes}:
            genes.append((r["gene"].upper(), "", "", r["acc"], None))
    clinvar = []
    for r in read_tsv("clinvar.tsv", required=False):
        clinvar.append((r["chrom"], int(r["pos"]), r["ref"].upper(), r["alt"].upper(),
                        (r.get("rsid") or "").lower(), r["gene"].upper(),
                        r["significance"], r.get("hgvs_c") or None,
                        r.get("hgvs_p") or None, r.get("review") or ""))
    con = open_ref(out_path)
    _write_rows(con, genes, aliases, tx, seqs, clinvar,
                {"sources": f"fixtures:{os.path.basename(source_dir)}"})
    con.close()
    return {"genes": len(genes), "transcripts": len(tx), "seqs": len(seqs),
            "clinvar": len(clinvar), "out": out_path}


# ---------------------------------------------------------------- network mode
def _download(url: str, timeout: int = 120) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "balm-deploy/0.1"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def build_from_network(out_path: str, *, clinvar_p_lp_only: bool = True,
                       max_clinvar: int | None = None) -> dict:
    """Deploy-time download. Kept deliberately simple; fail loud on any error."""
    import json

    raw = _download(URL_CLINVAR)
    text = gzip.decompress(raw).decode("utf-8", errors="replace")
    rdr = csv.DictReader(io.StringIO(text), delimiter="\t")
    clinvar = []
    seen = set()
    for r in rdr:
        sig = (r.get("ClinicalSignificance") or "")
        if clinvar_p_lp_only and not (
                "pathogenic" in sig.lower() or "drug response" in sig.lower()):
            continue
        if (r.get("Assembly") or "") != "GRCh38":
            continue
        pos = r.get("Start") or r.get("PositionVCF")
        ref, alt = r.get("ReferenceAlleleVCF") or "", r.get("AlternateAlleleVCF") or ""
        if not (pos and pos.isdigit() and ref and alt):
            continue
        for i, alt_i in enumerate(alt.split(",")):
            key = (r["Chromosome"], int(pos), ref, alt_i)
            if key in seen:
                continue
            seen.add(key)
            clinvar.append((r["Chromosome"], int(pos), ref, alt_i,
                            (r.get("RSID (dbSNP)") or "").lower(),
                            (r.get("GeneSymbol") or "").upper(), sig,
                            (r.get("HGVS_c.") or None), (r.get("HGVS_p.") or None),
                            (r.get("ReviewStatus") or "")))
            if max_clinvar and len(clinvar) >= max_clinvar:
                break
        if max_clinvar and len(clinvar) >= max_clinvar:
            break
    mane = []
    text = gzip.decompress(_download(URL_MANE)).decode("utf-8", errors="replace")
    rdr = csv.DictReader(io.StringIO(text), delimiter="\t")
    for r in rdr:
        sym = (r.get("symbol") or "").upper()
        acc = r.get("RefSeq_nuc") or ""
        if sym and acc:
            mane.append((acc, acc.split(".")[0], sym, "mane_select",
                         r.get("Ensembl_nuc") or None))
    hgnc = []
    text = _download(URL_HGNC).decode("utf-8", errors="replace")
    rdr = csv.DictReader(io.StringIO(text), delimiter="\t")
    for r in rdr:
        sym = (r.get("symbol") or "").upper()
        if not sym:
            continue
        hgnc.append((sym, r.get("hgnc_id") or "", r.get("name") or ""))
    genes = [(s, h, n, None, None) for s, h, n in hgnc]
    tx_by_gene = {t[2]: t for t in mane}
    genes = [(s, h, n, tx_by_gene[s][0] if s in tx_by_gene else None, None)
             for s, h, n in hgnc]
    con = open_ref(out_path)
    _write_rows(con, genes, [], mane, [], clinvar,
                {"sources": json.dumps({"clinvar": URL_CLINVAR, "mane": URL_MANE,
                                        "hgnc": URL_HGNC})})
    con.close()
    return {"genes": len(genes), "transcripts": len(mane), "seqs": 0,
            "clinvar": len(clinvar), "out": out_path}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--source-dir", help="fixture directory (offline/tests)")
    ap.add_argument("--data-dir", default=os.environ.get("BALM_DATA_DIR") or ".")
    ap.add_argument("--out", default=None)
    ap.add_argument("--max-clinvar", type=int, default=None)
    a = ap.parse_args(argv)
    out = a.out or os.environ.get("BALM_GENOMICS_REF") or os.path.join(
        a.data_dir, "genomics_reference.sqlite")
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
    if a.source_dir:
        stats = build_from_source_dir(a.source_dir, out)
    else:
        stats = build_from_network(out, max_clinvar=a.max_clinvar)
    print(f"genomics reference built: {stats}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
