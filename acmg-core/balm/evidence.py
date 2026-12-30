"""Evidence retrieval (the Researcher role). Queries MyVariant.info — which
aggregates ClinVar, gnomAD, and dbNSFP (REVEL/CADD/AlphaMissense) — and turns the
response into immutable Evidence atoms. Disk-cached, so a node runs offline-first
once its variants are warmed (Edge mode). This layer NEVER interprets — it only
fetches and records.

NOTE: FIELD_MAP json-paths are best-effort and are being confirmed against the
`balm-acmg-constants` workflow (myvariant-api finding). Reconcile before relying."""
from __future__ import annotations

import json
import time
import urllib.parse
from pathlib import Path
from typing import Any, Optional

import httpx

from .config import CONFIG, Config
from .scribe import Scribe
from .types import Evidence

# dotted json-path -> human description. The fields ACMG needs.
# popmax (gnomAD v2/v3) and grpmax (v4) both pulled — whichever the index exposes.
FIELD_MAP: dict[str, str] = {
    "gnomad_genome.af.af": "gnomAD genome overall allele frequency",
    "gnomad_genome.af.af_popmax": "gnomAD genome popmax allele frequency",
    "gnomad_genome.af.af_grpmax": "gnomAD genome grpmax allele frequency",
    "gnomad_genome.an.an": "gnomAD genome total allele number",
    "gnomad_exome.af.af": "gnomAD exome overall allele frequency",
    "gnomad_exome.af.af_popmax": "gnomAD exome popmax allele frequency",
    "gnomad_exome.af.af_grpmax": "gnomAD exome grpmax allele frequency",
    "gnomad_exome.an.an": "gnomAD exome total allele number",
    "dbnsfp.revel.score": "REVEL score",
    "cadd.phred": "CADD phred",
    "cadd.consequence": "CADD molecular consequence",
    "snpeff.ann.effect": "snpEff predicted effect",
    "snpeff.ann.feature_id": "snpEff transcript id (for PVS1)",
    "snpeff.ann.hgvs_c": "snpEff cDNA HGVS (for PVS1)",
    "snpeff.ann.hgvs_p": "snpEff protein HGVS (for PVS1)",
    "_id": "MyVariant variant key (hg38 coordinate)",
    "dbnsfp.alphamissense.score": "AlphaMissense score (display-only)",
    "dbnsfp.alphamissense.pred": "AlphaMissense class (display-only)",
    "dbnsfp.genename": "gene symbol (dbNSFP)",
    "snpeff.ann.genename": "gene symbol (snpEff)",
    "dbsnp.gene.symbol": "gene symbol (dbSNP)",
    "clinvar.rcv.clinical_significance": "ClinVar clinical significance",
    "clinvar.rcv.review_status": "ClinVar review status",
    "clinvar.gold_stars": "ClinVar gold stars",
}

# Subset treated as ground-truth-only (read at eval time, never given to the classifier).
TRUTH_FIELDS = {
    "clinvar.rcv.clinical_significance",
    "clinvar.rcv.review_status",
    "clinvar.gold_stars",
}

# gnomAD exposes no popmax/grpmax — we compute it as the max over continental
# populations (excluding sex/subcontinental splits).
POP_KEYS = {"af_afr", "af_amr", "af_asj", "af_eas", "af_fin", "af_nfe", "af_sas", "af_oth", "af_ami", "af_mid"}

# ClinVar review_status string -> star rating (no gold_stars field is returned).
_REVIEW_STARS = {
    "practice guideline": 4,
    "reviewed by expert panel": 3,
    "criteria provided, multiple submitters, no conflicts": 2,
    "criteria provided, conflicting classifications": 1,
    "criteria provided, conflicting interpretations": 1,
    "criteria provided, conflicting interpretations of pathogenicity": 1,
    "criteria provided, single submitter": 1,
    "no assertion criteria provided": 0,
    "no assertion provided": 0,
    "no classification provided": 0,
    "no classifications from unflagged records": 0,
}


def review_stars(rs) -> int:
    return _REVIEW_STARS.get(str(rs).strip().lower(), 0) if rs else 0


def _to_float(v) -> Optional[float]:
    try:
        if isinstance(v, list):
            nums = [x for x in (_to_float(i) for i in v) if x is not None]
            return max(nums) if nums else None
        return float(v)
    except (TypeError, ValueError):
        return None


def _popmax(afd) -> Optional[float]:
    if not isinstance(afd, dict):
        return None
    vals = [_to_float(v) for k, v in afd.items() if k in POP_KEYS]
    vals = [v for v in vals if v is not None]
    return max(vals) if vals else None


def _normalize(raw: Any) -> Any:
    """MyVariant returns a LIST when an id (esp. an rsID) maps to multiple variant
    records. Collapse to the single richest hit (preferring ClinVar/gnomAD coverage).
    NOTE: rsIDs can be ambiguous across alleles — production should query by HGVS."""
    if raw is None:
        return None
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, list):
        if not raw:
            return {"_notfound": True}

        def score(d: Any) -> int:
            if not isinstance(d, dict):
                return -1
            s = len(d)
            if "clinvar" in d:
                s += 1000
            if "gnomad_genome" in d or "gnomad_exome" in d:
                s += 500
            return s

        best = max(raw, key=score)
        if isinstance(best, dict):
            best = dict(best)
            best["_n_hits"] = len(raw)
        return best
    return None


def dig(d: Any, dotted: str) -> Any:
    """Walk a dotted path. If a list is hit, descend into the first element that
    carries the next key (MyVariant returns lists for multi-submission records)."""
    cur = d
    for part in dotted.split("."):
        if cur is None:
            return None
        if isinstance(cur, list):
            nxt = None
            for el in cur:
                if isinstance(el, dict) and part in el:
                    nxt = el[part]
                    break
            cur = nxt
        elif isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
    return cur


class EvidenceRetriever:
    def __init__(self, scribe: Optional[Scribe] = None, cfg: Config = CONFIG):
        self.cfg = cfg
        self.scribe = scribe
        self._client = httpx.Client(timeout=30.0)

    def _cache_path(self, variant_id: str) -> Path:
        safe = urllib.parse.quote(variant_id, safe="")
        return self.cfg.cache_dir / f"{safe}.json"

    def _raw(self, variant_id: str) -> Optional[dict]:
        cp = self._cache_path(variant_id)
        if cp.exists():
            return _normalize(json.loads(cp.read_text(encoding="utf-8")))
        if self.cfg.offline:
            return None
        url = f"{self.cfg.evidence_base.rstrip('/')}/variant/{urllib.parse.quote(variant_id, safe='')}"
        resp = self._client.get(url, params={"assembly": self.cfg.assembly})
        if resp.status_code == 404:
            cp.write_text(json.dumps({"_notfound": True}), encoding="utf-8")
            return {"_notfound": True}
        resp.raise_for_status()
        data = resp.json()
        cp.write_text(json.dumps(data), encoding="utf-8")
        return _normalize(data)

    def _url(self, variant_id: str) -> str:
        return f"{self.cfg.evidence_base.rstrip('/')}/variant/{variant_id}"

    def fetch(self, variant_id: str) -> list[Evidence]:
        """Return the Evidence atoms the classifier is allowed to reason over
        (TRUTH_FIELDS are withheld)."""
        raw = self._raw(variant_id)
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        out: list[Evidence] = []
        if not raw or raw.get("_notfound"):
            if self.scribe:
                self.scribe.log("evidence_fetch", {"variant": variant_id, "status": "not_found", "n": 0})
            return out
        for path in FIELD_MAP:
            if path in TRUTH_FIELDS:
                continue
            val = dig(raw, path)
            if val is not None:
                out.append(
                    Evidence(source="myvariant.info", field=path, value=val,
                             query=variant_id, retrieved_at=now, url=self._url(variant_id))
                )
        # Computed popmax atoms (gnomAD has no popmax field of its own).
        for prefix in ("gnomad_genome", "gnomad_exome"):
            pm = _popmax(dig(raw, f"{prefix}.af"))
            if pm is not None:
                out.append(Evidence(source="myvariant.info", field=f"{prefix}.af.popmax_computed",
                                    value=pm, query=variant_id, retrieved_at=now, url=self._url(variant_id)))
        if self.scribe:
            self.scribe.log(
                "evidence_fetch",
                {"variant": variant_id, "status": "ok", "n": len(out),
                 "n_hits": raw.get("_n_hits", 1), "fields": [e.field for e in out]},
            )
        return out

    def clinvar_truth(self, variant_id: str) -> Optional[dict]:
        """Ground-truth label for evaluation only. NOT visible to the classifier.
        Picks the highest-reviewed RCV as ClinVar's authoritative classification."""
        raw = self._raw(variant_id)
        if not raw or raw.get("_notfound"):
            return None
        cv = raw.get("clinvar")
        if not isinstance(cv, dict):
            return None
        rcv = cv.get("rcv")
        entries = rcv if isinstance(rcv, list) else ([rcv] if isinstance(rcv, dict) else [])
        best, best_stars = None, -1
        for e in entries:
            if not isinstance(e, dict):
                continue
            st = review_stars(e.get("review_status"))
            if st > best_stars:
                best, best_stars = e, st
        if best is None:
            return None
        return {
            "clinical_significance": best.get("clinical_significance"),
            "review_status": best.get("review_status"),
            "gold_stars": best_stars,
        }
