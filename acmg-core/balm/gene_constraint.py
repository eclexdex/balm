"""gnomAD gene-constraint retriever (pLI, LOEUF) via the public GraphQL API.
Grounds the simplified PVS1: 'is LOF a plausible disease mechanism for this gene?'.
Cached by gene symbol (offline-first)."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Optional

import httpx

from .config import CONFIG, Config
from .scribe import Scribe
from .types import Evidence

_API = "https://gnomad.broadinstitute.org/api"
_QUERY = """
query GeneConstraint($symbol: String!) {
  gene(gene_symbol: $symbol, reference_genome: GRCh38) {
    gnomad_constraint { pli oe_lof_upper mis_z oe_mis_upper }
  }
}
"""


class GeneConstraintRetriever:
    def __init__(self, scribe: Optional[Scribe] = None, cfg: Config = CONFIG):
        self.cfg = cfg
        self.scribe = scribe
        self._client = httpx.Client(timeout=30.0)

    def _cache_path(self, gene: str) -> Path:
        return self.cfg.cache_dir / f"gene_{gene.upper()}.json"

    def _raw(self, gene: str) -> Optional[dict]:
        cp = self._cache_path(gene)
        if cp.exists():
            return json.loads(cp.read_text(encoding="utf-8"))
        if self.cfg.offline:
            return None
        resp = self._client.post(
            _API, json={"query": _QUERY, "variables": {"symbol": gene.upper()}},
            headers={"Content-Type": "application/json"},
        )
        resp.raise_for_status()
        data = resp.json()
        cp.write_text(json.dumps(data), encoding="utf-8")
        return data

    def fetch(self, gene: Optional[str]) -> list[Evidence]:
        if not gene:
            return []
        try:
            raw = self._raw(gene)
        except Exception as e:  # noqa: BLE001 — constraint is optional; never fail the case on it
            if self.scribe:
                self.scribe.log("gene_constraint_error", {"gene": gene, "error": str(e)})
            return []
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        out: list[Evidence] = []
        con = (((raw or {}).get("data") or {}).get("gene") or {}).get("gnomad_constraint") or {}
        for key, field in (
            ("pli", "gnomad_constraint.pli"),
            ("oe_lof_upper", "gnomad_constraint.loeuf"),
            ("mis_z", "gnomad_constraint.mis_z"),
            ("oe_mis_upper", "gnomad_constraint.oe_mis_upper"),
        ):
            val = con.get(key)
            if val is not None:
                out.append(Evidence(source="gnomad.broadinstitute.org", field=field, value=val,
                                    query=gene.upper(), retrieved_at=now, url=f"{_API} (gene {gene.upper()})"))
        if self.scribe:
            self.scribe.log("gene_constraint_fetch", {"gene": gene, "n": len(out)})
        return out
