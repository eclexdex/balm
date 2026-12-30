"""Swarm grouping + disagreement scoring.

Claims are grouped by token-similarity (deterministic single-link clustering,
Jaccard >= SIM_THRESHOLD). Per group: support_agents vs dissent_agents (the
distinct agents on each side); disagreement = dissent / (support + dissent)
in 0..1, 0.0 when only one side is present. This is plain math over the kept
claims — hand-checkable on fixtures (see tests).
"""
from __future__ import annotations

import re

SIM_THRESHOLD = 0.34

_STOP = {
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "with",
    "is", "are", "was", "were", "be", "been", "at", "by", "this", "that",
    "it", "its", "as", "not", "no", "than", "then", "there", "their", "his",
    "her", "they", "we", "you", "i", "but", "from", "has", "have", "had",
    "does", "do", "did", "can", "could", "may", "might", "will", "would",
    "should", "must", "also", "any", "all", "more", "most", "less", "least",
    "these", "those", "such", "very", "into", "over", "than", "then",
}


def norm_tokens(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", str(text or "").lower())
    return {w for w in words if len(w) >= 2 and w not in _STOP}


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    if inter == 0:
        return 0.0
    return inter / len(a | b)


def group_claims(claims: list[dict]) -> list[dict]:
    """Single-link clustering over pairwise Jaccard. Each claim dict gains
    `group` (int id) and `disagreement` (0..1, its group's score). Groups are
    returned largest-first, then by first claim order (stable)."""
    n = len(claims)
    toks = [norm_tokens(c.get("text", "")) for c in claims]
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    for i in range(n):
        for j in range(i + 1, n):
            if jaccard(toks[i], toks[j]) >= SIM_THRESHOLD:
                union(i, j)

    groups: dict[int, list[int]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)

    # order roots by first member index for stability
    ordered = sorted(groups.items(), key=lambda kv: kv[1][0])
    out: list[dict] = []
    for gid, (root, members) in enumerate(ordered):
        support: set[str] = set()
        dissent: set[str] = set()
        for i in members:
            (dissent if claims[i].get("stance") == "dissent" else support).add(
                str(claims[i].get("agent", "")))
        support.discard("")
        dissent.discard("")
        score = disagreement_score(len(support), len(dissent))
        for i in members:
            claims[i]["group"] = gid
            claims[i]["disagreement"] = score
        out.append({
            "id": gid,
            "claims": [claims[i] for i in members],
            "agents": sorted(support | dissent),
            "support_agents": sorted(support),
            "dissent_agents": sorted(dissent),
            "disagreement": score,
        })
    out.sort(key=lambda g: (-len(g["claims"]), g["id"]))
    return out


def disagreement_score(support: int, dissent: int) -> float:
    """support/dissent = counts of DISTINCT AGENTS on each side. Both sides
    must be present, else 0.0 (no disagreement observable)."""
    support = max(0, int(support))
    dissent = max(0, int(dissent))
    if support == 0 or dissent == 0:
        return 0.0
    return round(dissent / (support + dissent), 3)
