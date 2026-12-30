"""gnomAD v4 filtering allele frequency (faf95) — the ClinGen-mandated metric for
BA1/BS1 (the lower bound of the 95% CI of the grpmax AF; safer than the popmax point
estimate because it won't over-call benign on an inflated small-subpopulation estimate).
Variant-level gnomAD GraphQL (joint exome+genome), cached per variant. SNV/MNV only
(non-SNV ids have no clean gnomAD variantId -> caller falls back to popmax)."""
from __future__ import annotations

import json
import re
import time
import urllib.parse
from pathlib import Path
from typing import Optional

import httpx

from .config import CONFIG, Config
from .scribe import Scribe
from .types import Evidence

_API = "https://gnomad.broadinstitute.org/api"
_Q = '{variant(variantId:"%s",dataset:gnomad_r4){joint{faf95{popmax popmax_population}}}}'


def myvariant_to_gnomad_id(myvariant_id) -> Optional[str]:
    m = re.match(r"chr([\w]+):g\.(\d+)([ACGT]+)>([ACGT]+)", str(myvariant_id or ""), re.I)
    return f"{m.group(1)}-{m.group(2)}-{m.group(3).upper()}-{m.group(4).upper()}" if m else None


class FilteringAFRetriever:
    def __init__(self, scribe: Optional[Scribe] = None, cfg: Config = CONFIG):
        self.cfg = cfg
        self.scribe = scribe
        self._client = httpx.Client(timeout=30.0)

    def _cache(self, gvid: str) -> Path:
        return self.cfg.cache_dir / f"faf_{urllib.parse.quote(gvid, safe='')}.json"

    def fetch(self, myvariant_id) -> list[Evidence]:
        gvid = myvariant_to_gnomad_id(myvariant_id)
        if not gvid:
            return []
        cp = self._cache(gvid)
        if cp.exists():
            data = json.loads(cp.read_text(encoding="utf-8"))
        elif self.cfg.offline:
            return []
        else:
            try:
                r = self._client.post(_API, json={"query": _Q % gvid}, headers={"Content-Type": "application/json"})
                r.raise_for_status()
                data = r.json()
                cp.write_text(json.dumps(data), encoding="utf-8")
            except Exception as e:  # noqa: BLE001 — optional; fall back to popmax
                if self.scribe:
                    self.scribe.log("faf_error", {"vid": gvid, "error": str(e)})
                return []
        faf = ((((data or {}).get("data") or {}).get("variant") or {}).get("joint") or {}).get("faf95") or {}
        val = faf.get("popmax")
        if val is None:
            return []
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        return [Evidence(source="gnomad.broadinstitute.org/faf95", field="gnomad.faf95", value=val,
                         query=gvid, retrieved_at=now, url=f"{_API} (faf95 {gvid})")]
