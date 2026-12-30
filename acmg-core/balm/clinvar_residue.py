"""ClinVar same-amino-acid-change evidence for PS1 (a different variant producing the
SAME protein change is already an established pathogenic variant). Queries MyVariant for
variants at the same gene+residue+ref+alt, self-excluded, requiring P/LP at >=2 stars.

CIRCULARITY WARNING: this evidence is ClinVar-derived, so any *yield/concordance* gain on a
ClinVar-truth benchmark is partly self-referential. Use the benchmark to validate SAFETY
(confident-wrong on benign variants — meaningful) and validate yield on a NON-ClinVar set."""
from __future__ import annotations

import json
import re
import time
import urllib.parse
from pathlib import Path
from typing import Optional

import httpx

from .config import CONFIG, Config
from .evidence import review_stars
from .scribe import Scribe
from .types import Evidence

_AA3TO1 = {
    "Ala": "A", "Arg": "R", "Asn": "N", "Asp": "D", "Cys": "C", "Gln": "Q", "Glu": "E",
    "Gly": "G", "His": "H", "Ile": "I", "Leu": "L", "Lys": "K", "Met": "M", "Phe": "F",
    "Pro": "P", "Ser": "S", "Thr": "T", "Trp": "W", "Tyr": "Y", "Val": "V",
}


def parse_protein(hgvs_p) -> Optional[tuple[str, int, str]]:
    """p.Arg175His -> ('R', 175, 'H'). Missense only."""
    m = re.match(r"p\.([A-Z][a-z]{2})(\d+)([A-Z][a-z]{2})$", str(hgvs_p or ""))
    if not m:
        return None
    ref, alt = _AA3TO1.get(m.group(1)), _AA3TO1.get(m.group(3))
    if not ref or not alt or ref == alt:
        return None
    return (ref, int(m.group(2)), alt)


def _sig_is_pathogenic(sig) -> bool:
    s = ",".join(map(str, sig)) if isinstance(sig, list) else str(sig)
    s = s.lower()
    return "pathogenic" in s and "benign" not in s and "conflict" not in s


class ResidueRetriever:
    def __init__(self, scribe: Optional[Scribe] = None, cfg: Config = CONFIG):
        self.cfg = cfg
        self.scribe = scribe
        self._client = httpx.Client(timeout=30.0)

    def _cache(self, key: str) -> Path:
        return self.cfg.cache_dir / f"ps1_{urllib.parse.quote(key, safe='')}.json"

    def fetch(self, gene: Optional[str], hgvs_p, self_id) -> list[Evidence]:
        """Emit a clinvar.same_aa_pathogenic atom iff a DIFFERENT variant with the same
        protein change is P/LP at >=2 stars."""
        parsed = parse_protein(hgvs_p)
        if not gene or parsed is None:
            return []
        ref, pos, alt = parsed
        key = f"{gene.upper()}:{ref}{pos}{alt}"
        cp = self._cache(key)
        if cp.exists():
            data = json.loads(cp.read_text(encoding="utf-8"))
        elif self.cfg.offline:
            return []
        else:
            q = f"dbnsfp.genename:{gene} AND dbnsfp.aa.pos:{pos} AND dbnsfp.aa.ref:{ref} AND dbnsfp.aa.alt:{alt}"
            try:
                r = self._client.get(f"{self.cfg.evidence_base.rstrip('/')}/query",
                                     params={"q": q, "size": 50, "assembly": self.cfg.assembly,
                                             "fields": "_id,clinvar.rcv.clinical_significance,clinvar.rcv.review_status"})
                r.raise_for_status()
                data = r.json()
                cp.write_text(json.dumps(data), encoding="utf-8")
            except Exception as e:  # noqa: BLE001
                if self.scribe:
                    self.scribe.log("ps1_error", {"key": key, "error": str(e)})
                return []

        best = None
        for hit in data.get("hits", []):
            if hit.get("_id") == self_id:  # self-exclusion (same genomic variant)
                continue
            cv = hit.get("clinvar")
            rcv = (cv or {}).get("rcv")
            entries = rcv if isinstance(rcv, list) else ([rcv] if isinstance(rcv, dict) else [])
            for e in entries:
                if not isinstance(e, dict):
                    continue
                stars = review_stars(e.get("review_status"))
                if stars >= 2 and _sig_is_pathogenic(e.get("clinical_significance")):
                    if best is None or stars > best[1]:
                        best = (hit.get("_id"), stars, e.get("clinical_significance"))
        if best is None:
            return []
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        val = {"variant": best[0], "stars": best[1], "significance": best[2], "aa_change": f"{ref}{pos}{alt}"}
        if self.scribe:
            self.scribe.log("ps1_fetch", {"key": key, "support": val})
        return [Evidence(source="clinvar/myvariant", field="clinvar.same_aa_pathogenic", value=val,
                         query=key, retrieved_at=now, url=f"{self.cfg.evidence_base}/query?q={urllib.parse.quote(key)}")]
