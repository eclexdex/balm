"""gnomAD regional missense constraint (Samocha 2017) retriever for PM1.

RMC lives in gnomAD v2 (GRCh37) but the regions carry AMINO-ACID coordinates
(aa_start/aa_stop), so PM1 maps the variant's protein position (parsed from snpEff
hgvs_p) into a region with NO genomic liftover. Each constrained region becomes one
content-addressed Evidence atom the spine can re-verify. Cached per gene."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Optional

import httpx

from .config import CONFIG, Config
from .scribe import Scribe
from .types import Evidence

_API = "https://gnomad.broadinstitute.org/api"
_QUERY = ('{gene(gene_symbol:"%s",reference_genome:GRCh37){'
          'gnomad_v2_regional_missense_constraint{regions{aa_start aa_stop obs_exp p_value}}}}')


def _aanum(s) -> Optional[int]:
    m = re.search(r"(\d+)", str(s or ""))
    return int(m.group(1)) if m else None


class RegionalConstraintRetriever:
    def __init__(self, scribe: Optional[Scribe] = None, cfg: Config = CONFIG):
        self.cfg = cfg
        self.scribe = scribe
        self._client = httpx.Client(timeout=30.0)

    def _cache(self, gene: str) -> Path:
        return self.cfg.cache_dir / f"rmc_{gene.upper()}.json"

    def _raw(self, gene: str) -> Optional[dict]:
        cp = self._cache(gene)
        if cp.exists():
            return json.loads(cp.read_text(encoding="utf-8"))
        if self.cfg.offline:
            return None
        r = self._client.post(_API, json={"query": _QUERY % gene.upper()},
                              headers={"Content-Type": "application/json"})
        r.raise_for_status()
        data = r.json()
        cp.write_text(json.dumps(data), encoding="utf-8")
        return data

    def fetch(self, gene: Optional[str]) -> list[Evidence]:
        if not gene:
            return []
        try:
            raw = self._raw(gene)
        except Exception as e:  # noqa: BLE001 — RMC is optional; never fail the case on it
            if self.scribe:
                self.scribe.log("rmc_error", {"gene": gene, "error": str(e)})
            return []
        regs = ((((raw or {}).get("data") or {}).get("gene") or {})
                .get("gnomad_v2_regional_missense_constraint") or {}).get("regions") or []
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        out: list[Evidence] = []
        for rg in regs:
            a, b = _aanum(rg.get("aa_start")), _aanum(rg.get("aa_stop"))
            oe = rg.get("obs_exp")
            if a is None or b is None or oe is None:
                continue
            val = {"aa_lo": min(a, b), "aa_hi": max(a, b), "obs_exp": oe, "p_value": rg.get("p_value")}
            out.append(Evidence(source="gnomad.broadinstitute.org/rmc", field="gnomad_rmc_region",
                                value=val, query=gene.upper(), retrieved_at=now,
                                url=f"{_API} (RMC {gene.upper()})"))
        if self.scribe:
            self.scribe.log("rmc_fetch", {"gene": gene, "n_regions": len(out)})
        return out
