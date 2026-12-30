"""Ranking core, vendored from Robin (arXiv:2505.13400 §4.1) and made self-contained.

Robin ranks hypotheses by a tournament of pairwise LLM-judge comparisons fed into a
Bradley-Terry-Luce model (Hunter 2004 MM iteration — dependency-free, provably convergent),
and stabilizes stochastic analysis via consensus-over-trajectories (§2.1.2). Both are folded
into the BALM super-loop's P5 so the loop owns its ranking with no external Robin import.
Stdlib-only.
"""
from __future__ import annotations

import itertools
import math
import random
from collections import defaultdict
from dataclasses import dataclass
from typing import Iterable, Optional


@dataclass(frozen=True)
class Verdict:
    winner_id: str
    loser_id: str
    judge: str = ""
    rationale: str = ""


@dataclass(frozen=True)
class RankedItem:
    item_id: str
    name: str
    strength: float  # log-strength (β)
    rank: int


@dataclass(frozen=True)
class ConsensusFinding:
    entity: str
    direction: str
    agreement: float
    n_trajectories: int


def make_pairs(item_ids: list[str], rng: random.Random,
               full_threshold: int = 25, sampled_pairs: int = 300) -> list[tuple[str, str]]:
    """Unordered pairs to judge: full round-robin if N<=25, else 300 sampled pairs."""
    all_pairs = list(itertools.combinations(item_ids, 2))
    if len(item_ids) <= full_threshold or sampled_pairs >= len(all_pairs):
        return all_pairs
    return rng.sample(all_pairs, sampled_pairs)


def btl_strengths(item_ids: list[str], verdicts: Iterable[Verdict],
                  max_iter: int = 500, tol: float = 1e-9) -> dict[str, float]:
    """Fit BTL strengths p_i (>0, mean-normalized) via MM iteration with +1 Laplace smoothing."""
    idx = {x: k for k, x in enumerate(item_ids)}
    n = len(item_ids)
    if n == 0:
        return {}
    wins = [0.0] * n
    pair_n: dict[tuple[int, int], float] = {}
    for v in verdicts:
        if v.winner_id not in idx or v.loser_id not in idx:
            continue
        i, j = idx[v.winner_id], idx[v.loser_id]
        wins[i] += 1.0
        a, b = (i, j) if i < j else (j, i)
        pair_n[(a, b)] = pair_n.get((a, b), 0.0) + 1.0
    smoothed_wins = [w + 1.0 for w in wins]
    p = [1.0] * n
    for _ in range(max_iter):
        new_p = [0.0] * n
        for i in range(n):
            denom = 0.0
            for j in range(n):
                if i == j:
                    continue
                a, b = (i, j) if i < j else (j, i)
                nij_eff = pair_n.get((a, b), 0.0) + (2.0 / n)
                denom += nij_eff / (p[i] + p[j])
            new_p[i] = smoothed_wins[i] / denom if denom > 0 else p[i]
        mean = sum(new_p) / n
        if mean > 0:
            new_p = [x / mean for x in new_p]
        delta = max(abs(new_p[k] - p[k]) for k in range(n))
        p = new_p
        if delta < tol:
            break
    return {item_ids[k]: p[k] for k in range(n)}


def rank(item_ids: list[str], names: dict[str, str], verdicts: Iterable[Verdict]) -> list[RankedItem]:
    """Sorted RankedItem list (rank 1 = strongest), reporting log-strength β."""
    strengths = btl_strengths(item_ids, list(verdicts))
    ordered = sorted(item_ids, key=lambda x: strengths[x], reverse=True)
    return [
        RankedItem(item_id=i, name=names.get(i, i),
                   strength=round(math.log(strengths[i]), 6) if strengths.get(i, 0) > 0 else 0.0,
                   rank=r)
        for r, i in enumerate(ordered, start=1)
    ]


@dataclass(frozen=True)
class _Finding:
    entity: str
    direction: str


@dataclass(frozen=True)
class Trajectory:
    index: int
    findings: list  # list[_Finding]


def consensus(trajectories: list[Trajectory], min_agreement: float = 0.5) -> list[ConsensusFinding]:
    """Keep findings recurring across >= min_agreement of trajectories (dominant direction per entity)."""
    n = len(trajectories)
    if n == 0:
        return []
    votes: dict[str, dict[str, set]] = defaultdict(lambda: defaultdict(set))
    for t in trajectories:
        for f in t.findings:
            votes[f.entity][f.direction].add(t.index)
    out: list[ConsensusFinding] = []
    for entity, dirs in votes.items():
        best_dir, best_set = max(dirs.items(), key=lambda kv: len(kv[1]))
        agreement = len(best_set) / n
        if agreement >= min_agreement:
            out.append(ConsensusFinding(entity=entity, direction=best_dir,
                                        agreement=round(agreement, 3), n_trajectories=n))
    out.sort(key=lambda c: c.agreement, reverse=True)
    return out


# --- Convenience: turn a list of candidate dicts + judge verdicts into a ranking summary ----

def rank_candidates(candidates: list[dict], verdicts: list[Verdict],
                    id_key: str = "id", name_key: str = "name") -> dict:
    """Rank candidate hypotheses for a P5 role. `candidates` are dicts; `verdicts` are
    pairwise judge outcomes referencing candidate ids. Returns a JSON-able ranking block."""
    ids = [str(c.get(id_key, k)) for k, c in enumerate(candidates)]
    names = {str(c.get(id_key, k)): str(c.get(name_key) or c.get("hypothesis") or c.get(id_key, k))
             for k, c in enumerate(candidates)}
    ranked = rank(ids, names, verdicts)
    return {
        "ranked": [{"rank": r.rank, "name": r.name, "log_strength": r.strength} for r in ranked],
        "top_hypothesis": ranked[0].name if ranked else None,
        "n_candidates": len(ids),
        "n_verdicts": len(verdicts),
    }
