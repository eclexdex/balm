"""Core data types. The Evidence object is the atom of the verification spine:
immutable, sourced, content-addressed. Nothing downstream may assert a fact that
does not trace back to one of these."""
from __future__ import annotations

import hashlib
import json
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field


class Direction(str, Enum):
    PATHOGENIC = "pathogenic"
    BENIGN = "benign"


class Strength(str, Enum):
    STANDALONE = "standalone"   # BA1 only
    VERY_STRONG = "very_strong"
    STRONG = "strong"
    MODERATE = "moderate"
    SUPPORTING = "supporting"


class Classification(str, Enum):
    PATHOGENIC = "pathogenic"
    LIKELY_PATHOGENIC = "likely_pathogenic"
    VUS = "uncertain_significance"
    LIKELY_BENIGN = "likely_benign"
    BENIGN = "benign"


def content_hash(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


class Evidence(BaseModel):
    """One sourced fact. Frozen + content-addressed: its id IS the hash of its
    content, so a CriterionCall that cites an id either matches a real Evidence
    object or it is an orphan (caught by the spine)."""
    model_config = {"frozen": True}

    source: str           # e.g. "myvariant.info"
    field: str            # dotted path, e.g. "gnomad_genome.af.af_grpmax"
    value: Any            # the raw value, uninterpreted
    query: str            # the exact query that produced it
    retrieved_at: str     # ISO-8601 UTC
    url: Optional[str] = None

    @property
    def id(self) -> str:
        return content_hash(
            {"source": self.source, "field": self.field, "value": self.value, "query": self.query}
        )


class CriterionCall(BaseModel):
    """A single ACMG criterion assertion by a deliberation cell."""
    code: str                                  # "PM2", "BS1", "PP3"...
    direction: Direction
    strength: Strength
    applies: bool                              # the cell's claim
    evidence_ids: list[str] = Field(default_factory=list)
    rationale: str = ""
    proposed_by: str = ""                      # which cell / model produced it


class ModeratorVerdict(BaseModel):
    applied: list[CriterionCall] = Field(default_factory=list)
    total_points: int = 0
    classification: Classification = Classification.VUS
    rule_trace: str = ""


class ArbiterDecision(str, Enum):
    RESOLVE = "resolve"      # competent + confident → surface the classification
    ESCALATE = "escalate"    # beyond this node's competence → send up the lattice
    REFUSE = "refuse"        # cannot responsibly answer → say so


class ArbiterVerdict(BaseModel):
    decision: ArbiterDecision
    competence_ok: bool
    reasons: list[str] = Field(default_factory=list)
    points_to_nearest_boundary: Optional[int] = None
    escalate_to: Optional[str] = None


class Variant(BaseModel):
    query_id: str                              # HGVS or rsID as supplied
    gene: Optional[str] = None
    note: Optional[str] = None                 # non-authoritative hint; NEVER used as truth


class SpineReport(BaseModel):
    ok: bool
    orphan_citations: list[str] = Field(default_factory=list)     # cited ids with no Evidence
    unsupported_calls: list[str] = Field(default_factory=list)    # calls dropped for thin/absent backing
    notes: list[str] = Field(default_factory=list)


class CaseResult(BaseModel):
    variant: Variant
    evidence: list[Evidence] = Field(default_factory=list)
    advocate_calls: list[CriterionCall] = Field(default_factory=list)
    skeptic_calls: list[CriterionCall] = Field(default_factory=list)
    moderator: Optional[ModeratorVerdict] = None
    arbiter: Optional[ArbiterVerdict] = None
    spine: Optional[SpineReport] = None
    clinvar_truth: Optional[dict] = None       # pulled at eval time; NOT seen by the classifier
    emitted: bool = False                      # whether a classification was actually surfaced
