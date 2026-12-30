"""Build a stratified, expert-reviewed (>=2 star) ClinVar benchmark from MyVariant.info.

Samples each significance class across several random query offsets (the default order
clusters by gene), seeded for reproducibility. Writes data/benchmark.jsonl (one
{query_id, expected_class} per line). The classifier never sees expected_class; the
eval re-derives ground truth from ClinVar at run time.

  python scripts/build_benchmark.py --per-class 40 --seed 42
"""
from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

import httpx

BASE = "https://myvariant.info/v1/query"
ROOT = Path(__file__).resolve().parent.parent
REVIEW_2STAR = ('("reviewed by expert panel" OR "practice guideline" OR '
                '"criteria provided, multiple submitters, no conflicts")')
CLASSES = {
    "pathogenic": "Pathogenic",
    "likely_pathogenic": "Likely pathogenic",
    "benign": "Benign",
    "likely_benign": "Likely benign",
    "uncertain": "Uncertain significance",
}


def _query(sig: str, size: int, frm: int) -> dict:
    q = f'clinvar.rcv.clinical_significance:"{sig}" AND clinvar.rcv.review_status:{REVIEW_2STAR}'
    return httpx.get(BASE, params={"q": q, "size": size, "from": frm,
                                   "fields": "_id,dbsnp.rsid", "assembly": "hg38"}, timeout=120).json()


def fetch_pool(sig: str, rng: random.Random, batches: int = 5, bsize: int = 250) -> list[str]:
    total = min(_query(sig, 1, 0).get("total", 0), 9500)
    if total <= bsize:
        offsets = [0]
    else:
        space = list(range(0, total - bsize, bsize))
        offsets = sorted(rng.sample(space, min(batches, len(space))))
    ids: list[str] = []
    for off in offsets:
        for h in _query(sig, bsize, off).get("hits", []):
            ds = h.get("dbsnp")
            rsid = ds.get("rsid") if isinstance(ds, dict) else None
            qid = rsid or h.get("_id")
            if qid:
                ids.append(qid)
    return ids


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-class", type=int, default=40)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", default=str(ROOT / "data" / "benchmark.jsonl"))
    a = ap.parse_args()
    rng = random.Random(a.seed)

    seen: set[str] = set()
    rows: list[dict] = []
    for key, sig in CLASSES.items():
        pool = fetch_pool(sig, rng)
        rng.shuffle(pool)
        picked = []
        for qid in pool:
            if qid in seen:
                continue
            seen.add(qid)
            picked.append(qid)
            if len(picked) >= a.per_class:
                break
        rows.extend({"query_id": q, "expected_class": key} for q in picked)
        print(f"{key:18} pool={len(pool):4d} sampled={len(picked)}")

    out = Path(a.out)
    out.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    print(f"wrote {len(rows)} variants -> {out}")


if __name__ == "__main__":
    main()
