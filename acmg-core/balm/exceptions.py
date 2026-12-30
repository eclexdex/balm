"""ClinGen BA1 exception list loader (balm/reference/ba1_exceptions.json). A variant on this
list is exempted from BA1/BS1 — high allele frequency does not imply benign for
common recessive / reduced-penetrance / founder variants (Ghosh 2018)."""
from __future__ import annotations

import json
from typing import Iterable

from pathlib import Path

_PATH = Path(__file__).resolve().parent / "reference" / "ba1_exceptions.json"


def _load() -> set[str]:
    ids: set[str] = set()
    data = json.loads(_PATH.read_text(encoding="utf-8"))
    for e in data.get("variants", []):
        for key in ("rsid", "hgvs", "clinvar_id"):
            if e.get(key):
                ids.add(str(e[key]).lower())
    return ids


BA1_EXCEPTION_IDS = _load()


def is_ba1_exception(identifiers: Iterable) -> bool:
    return any(i is not None and str(i).lower() in BA1_EXCEPTION_IDS for i in identifiers)
