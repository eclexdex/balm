"""Gene-calibrated BS1 maxAF table loader (balm/reference/gene_maxaf.json). A variant whose
filtering AF is >= the gene's maxAF (and < BA1) is too common for the disease -> a
CALIBRATED BS1 the Arbiter may resolve, vs the crude default which escalates."""
from __future__ import annotations

import json
from typing import Optional

from pathlib import Path

_PATH = Path(__file__).resolve().parent / "reference" / "gene_maxaf.json"


def _load() -> dict[str, dict]:
    data = json.loads(_PATH.read_text(encoding="utf-8"))
    return {g.upper(): v for g, v in data.get("genes", {}).items()}


GENE_MAXAF: dict[str, dict] = _load()


def gene_maxaf(gene: Optional[str]) -> Optional[dict]:
    """Return {maxAF, inheritance, disease} for a calibrated gene, else None."""
    return GENE_MAXAF.get(gene.upper()) if gene else None
