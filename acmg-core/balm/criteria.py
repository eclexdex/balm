"""ACMG criteria catalog loader. Source of truth is balm/reference/acmg_criteria.json
(Richards 2015, verified). Provides lookup + the MVP-grounded subset."""
from __future__ import annotations

import json
from pathlib import Path


from .types import Direction, Strength

_PATH = Path(__file__).resolve().parent / "reference" / "acmg_criteria.json"

_STRENGTH = {
    "very_strong": Strength.VERY_STRONG,
    "strong": Strength.STRONG,
    "moderate": Strength.MODERATE,
    "supporting": Strength.SUPPORTING,
    "standalone": Strength.STANDALONE,
}


class Criterion:
    __slots__ = ("code", "direction", "default_strength", "definition", "data_needed", "mvp_grounded", "hub_grounded")

    def __init__(self, d: dict):
        self.code: str = d["code"]
        self.direction = Direction(d["direction"])
        self.default_strength = _STRENGTH[d["default_strength"]]
        self.definition: str = d["definition"]
        self.data_needed: str = d["data_needed"]
        self.mvp_grounded: bool = bool(d.get("mvp_grounded", False))
        self.hub_grounded: bool = bool(d.get("hub_grounded", False))


def _load() -> dict[str, Criterion]:
    data = json.loads(_PATH.read_text(encoding="utf-8"))
    return {c["code"]: Criterion(c) for c in data["criteria"]}


CATALOG: dict[str, Criterion] = _load()
EDGE_GROUNDED_CODES = {code for code, c in CATALOG.items() if c.mvp_grounded}
HUB_GROUNDED_CODES = {code for code, c in CATALOG.items() if c.hub_grounded}
# Spine counts any code groundable at any tier; the engine only EMITS hub codes in hub mode.
GROUNDED_CODES = EDGE_GROUNDED_CODES | HUB_GROUNDED_CODES


def get(code: str) -> Criterion:
    # Tolerate strength suffixes like "PM2_supporting" / "PVS1_strong".
    return CATALOG[code.split("_")[0]]


def catalog_brief(grounded_only: bool = False) -> str:
    """Compact catalog text for LLM prompts."""
    lines = []
    for code, c in CATALOG.items():
        if grounded_only and not c.mvp_grounded:
            continue
        lines.append(f"{code} ({c.direction.value}, {c.default_strength.value}): {c.definition}")
    return "\n".join(lines)
