"""The Moderator — DETERMINISTIC. Applies BA1 override + the ClinGen Bayesian
point sum to the spine-verified, countable criteria. No LLM judgment enters here:
this is the auditable arithmetic the whole design hangs on."""
from __future__ import annotations

from .clinical_constants import classify_points, signed_points
from .types import Classification, CriterionCall, Direction, ModeratorVerdict, Strength


def _base(code: str) -> str:
    return code.split("_")[0]


def moderate(countable: list[CriterionCall]) -> ModeratorVerdict:
    # BA1 is an absolute stand-alone override → Benign, regardless of other points.
    ba1 = [c for c in countable if _base(c.code) == "BA1"]
    if ba1:
        return ModeratorVerdict(
            applied=ba1,
            total_points=signed_points(Direction.BENIGN, Strength.STANDALONE),
            classification=Classification.BENIGN,
            rule_trace="BA1 stand-alone benign override → Benign (other criteria not tallied).",
        )

    total = sum(signed_points(c.direction, c.strength) for c in countable)
    cls = classify_points(total)
    parts = [
        f"{c.code}({c.direction.value[:4]}/{c.strength.value})={signed_points(c.direction, c.strength):+d}"
        for c in countable
    ]
    trace = (" + ".join(parts) if parts else "(no countable criteria)") + f" ⇒ total {total:+d} ⇒ {cls.value}"
    return ModeratorVerdict(applied=list(countable), total_points=total, classification=cls, rule_trace=trace)
