# ---------------------------------------------------------------------------
# VENDORED COPY of lanes/l4-swarm/attending/config.py for the standalone case runtime.
# Source sha256: 5dec533a32d15ba79d0f9c0412b483704feb6acd16e0fb863d752111cf3b0203
# ---------------------------------------------------------------------------
"""Loop-guard config: max_wetlab_rounds + escalation triggers (spec section 4)."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import List


@dataclass
class SwarmConfig:
    max_wetlab_rounds: int = 3
    escalate_to_human_on: List[str] = field(
        default_factory=lambda: ["gate_fail", "ambiguity", "novel_resistance"])

    @classmethod
    def from_json(cls, path: Path | str) -> "SwarmConfig":
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(max_wetlab_rounds=int(raw.get("max_wetlab_rounds", 3)),
                   escalate_to_human_on=list(raw.get("escalate_to_human_on",
                                                     ["gate_fail", "ambiguity", "novel_resistance"])))
