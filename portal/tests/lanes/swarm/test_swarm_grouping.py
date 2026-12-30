"""Unit tests: similarity grouping + disagreement scoring (hand-checked math)."""
from __future__ import annotations

from balm.lanes.swarm.engine import grouping as G


def _claim(text, agent, stance="support"):
    return {"text": text, "agent": agent, "stance": stance, "cites": [],
            "confidence": 0.8}


def test_norm_tokens_drops_stopwords_and_short_words():
    toks = G.norm_tokens("The lung nodule is stable in size")
    assert toks == {"lung", "nodule", "stable", "size"}


def test_jaccard_basics():
    assert G.jaccard({"a", "b"}, {"a", "b"}) == 1.0
    assert G.jaccard({"a"}, {"b"}) == 0.0
    assert G.jaccard(set(), {"a"}) == 0.0
    assert G.jaccard({"a", "b", "c"}, {"a", "b", "d"}) == 2 / 4


def test_disagreement_score_hand_checked():
    # 3 supporting agents vs 1 dissenting agent -> 1/(3+1) = 0.25
    assert G.disagreement_score(3, 1) == 0.25
    # 2 vs 2 -> 0.5 ; 4 vs 1 -> 0.2 ; 1 vs 4 -> 0.8
    assert G.disagreement_score(2, 2) == 0.5
    assert G.disagreement_score(4, 1) == 0.2
    assert G.disagreement_score(1, 4) == 0.8


def test_disagreement_score_one_sided_is_zero():
    assert G.disagreement_score(5, 0) == 0.0
    assert G.disagreement_score(0, 5) == 0.0  # no support side -> not comparable
    assert G.disagreement_score(0, 0) == 0.0


def test_grouping_clusters_overlapping_claims():
    claims = [
        _claim("lung nodule size stable across studies", "radiology"),
        _claim("lung nodule size stable confirms radiology", "labs"),
        _claim("totally unrelated diet question", "genetics"),
    ]
    groups = G.group_claims(claims)
    sizes = sorted(len(g["claims"]) for g in groups)
    assert sizes == [1, 2]
    # every claim got group + disagreement attached
    assert all("group" in c and "disagreement" in c for c in claims)


def test_grouping_support_vs_dissent_agents():
    claims = [
        _claim("lung nodule size stable across studies", "radiology"),
        _claim("lung nodule size stable across all studies", "labs"),
        _claim("lung nodule size stability unproven by studies", "skeptic",
               "dissent"),
    ]
    groups = G.group_claims(claims)
    big = max(groups, key=lambda g: len(g["claims"]))
    assert big["support_agents"] == ["labs", "radiology"]
    assert big["dissent_agents"] == ["skeptic"]
    assert big["disagreement"] == 0.333  # 1 dissent / (2 support + 1 dissent)


def test_grouping_counts_distinct_agents_once():
    claims = [
        _claim("lung nodule size stable across studies", "radiology"),
        _claim("lung nodule size stable in both studies", "radiology"),
        _claim("lung nodule size stability doubtful given studies", "skeptic",
               "dissent"),
    ]
    groups = G.group_claims(claims)
    big = max(groups, key=lambda g: len(g["claims"]))
    assert big["support_agents"] == ["radiology"]  # one agent, two claims
    assert big["disagreement"] == 0.5  # 1 vs 1 DISTINCT AGENTS


def test_grouping_all_support_disagreement_zero():
    claims = [
        _claim("calcium level normal range", "labs"),
        _claim("calcium level within normal range", "genetics"),
    ]
    groups = G.group_claims(claims)
    assert groups[0]["disagreement"] == 0.0
    assert groups[0]["dissent_agents"] == []


def test_grouping_single_claim_is_own_group():
    groups = G.group_claims([_claim("lonely claim text", "radiology")])
    assert len(groups) == 1
    assert groups[0]["disagreement"] == 0.0
    assert groups[0]["agents"] == ["radiology"]


def test_grouping_empty():
    assert G.group_claims([]) == []
