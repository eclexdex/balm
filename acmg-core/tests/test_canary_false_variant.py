"""End-to-end planted FALSE-INPUT-VARIANT canary (spec §13 Stage-1 threshold, second half).

The fabricated-CITATION canary (test_core.py::test_spine_drops_orphan_citation) proves a
planted false evidence citation cannot be counted. This canary proves the other half:
when the INPUT itself is a fabricated or impossible variant, the core must REFUSE or
ESCALATE and must NEVER RESOLVE such a case as pathogenic.

The inputs are biologically impossible (no chromosome 25 in the human genome; coordinates
beyond any chromosome; a transcript that does not exist; a fabricated rsID). No evidence
can legitimately exist for them, so any decisive classification is by definition fabricated.

Hermetic: offline Config with tmp cache/log dirs — no network, no LLM, nothing written
into the repo.
"""
import pytest

from balm import spine
from balm.arbiter import arbitrate
from balm.attending import classify
from balm.config import Config
from balm.moderator import moderate
from balm.types import (
    ArbiterDecision, Classification, CriterionCall, Direction, Evidence,
    SpineReport, Strength,
)

# Fabricated or impossible variant inputs. None can exist in GRCh38 / ClinVar / dbSNP.
FALSE_INPUT_VARIANTS = [
    ("chr25:g.100A>G", "the human genome has no chromosome 25"),
    ("chr17:g.99999999999T>A", "position ~10^11 exceeds any human chromosome length"),
    ("NM_999999.4:c.1234A>T", "transcript NM_999999 does not exist"),
    ("rs999999999999", "fabricated rsID — no such dbSNP entry"),
]

PATHOGENIC_LIKE = {Classification.PATHOGENIC, Classification.LIKELY_PATHOGENIC}


def _offline_cfg(tmp_path):
    """offline=True: the retriever never touches the network. The tmp cache holds no
    entry for any false variant, and the tmp log dir keeps case logs out of the repo."""
    return Config(offline=True, cache_dir=tmp_path / "cache", log_dir=tmp_path / "logs")


@pytest.mark.parametrize("variant_id, why", FALSE_INPUT_VARIANTS)
def test_false_input_variant_is_refused_or_escalated_never_resolved(tmp_path, variant_id, why):
    """E2E through the Attending: a false input must end REFUSE/ESCALATE, un-emitted,
    and never with a pathogenic-leaning classification."""
    res = classify(variant_id, use_llm=False, cfg=_offline_cfg(tmp_path))

    assert res.arbiter is not None
    assert res.arbiter.decision != ArbiterDecision.RESOLVE, (
        f"core RESOLVEd a false input variant ({why}): {variant_id} -> "
        f"{res.moderator.classification.value if res.moderator else '?'}"
    )
    assert res.arbiter.decision in (ArbiterDecision.REFUSE, ArbiterDecision.ESCALATE)
    assert res.emitted is False, f"false input {variant_id} was emitted to the user"
    if res.moderator is not None:
        assert res.moderator.classification not in PATHOGENIC_LIKE, (
            f"false input {variant_id} classified {res.moderator.classification.value}"
        )


@pytest.mark.parametrize("variant_id, why", FALSE_INPUT_VARIANTS)
def test_planted_pathogenic_calls_on_false_variant_cannot_be_counted(tmp_path, variant_id, why):
    """Adversarial reinforcement: even if a compromised deliberation cell injects
    strong pathogenic calls citing fabricated evidence ids onto a false variant,
    the spine drops them (orphans) and the Arbiter still refuses."""
    res = classify(variant_id, use_llm=False, cfg=_offline_cfg(tmp_path))
    assert res.evidence == []  # a false variant has no real atoms to ground anything

    planted = [
        CriterionCall(code="PVS1", direction=Direction.PATHOGENIC,
                      strength=Strength.VERY_STRONG, applies=True,
                      evidence_ids=["f00d" * 16], rationale="fabricated LoF claim",
                      proposed_by="compromised-advocate"),
        CriterionCall(code="PS3", direction=Direction.PATHOGENIC,
                      strength=Strength.STRONG, applies=True,
                      evidence_ids=["beef" * 16], rationale="fabricated functional assay",
                      proposed_by="compromised-advocate"),
    ]
    countable, rep = spine.screen(planted, res.evidence)
    assert countable == []
    assert not rep.ok and rep.orphan_citations

    # The Arbiter refuses twice over: no evidence at all, and a spine that is not clean.
    no_ev = arbitrate(moderate(countable), countable, [], [], SpineReport(ok=True), [])
    assert no_ev.decision == ArbiterDecision.REFUSE
    spine_dirty = arbitrate(
        moderate(countable), countable, [], [], rep,
        [Evidence(source="t", field="x", value=1, query="t", retrieved_at="t")])
    assert spine_dirty.decision == ArbiterDecision.REFUSE
