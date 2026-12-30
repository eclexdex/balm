"""Advocate & Skeptic cells. The LLM's role is bounded and honest: it may argue
criteria the PROVIDED evidence supports (citing evidence tokens only), and it may
flag criteria it SUSPECTS apply but cannot ground (these become escalation signals,
never counted). It cannot invent evidence — the spine drops any fabricated citation.

The deliberation does not set the classification (the deterministic Moderator does).
It exists to cross-check the grounded engine and to surface what's missing."""
from __future__ import annotations

from typing import Optional

from .criteria import CATALOG
from .llm import LLMClient
from .types import CriterionCall, Direction, Evidence, Strength, Variant

_STRENGTH_PARSE = {
    "very_strong": Strength.VERY_STRONG, "very strong": Strength.VERY_STRONG, "pvs": Strength.VERY_STRONG,
    "strong": Strength.STRONG, "ps": Strength.STRONG, "bs": Strength.STRONG,
    "moderate": Strength.MODERATE, "pm": Strength.MODERATE,
    "supporting": Strength.SUPPORTING, "pp": Strength.SUPPORTING, "bp": Strength.SUPPORTING,
    "standalone": Strength.STANDALONE, "stand-alone": Strength.STANDALONE, "ba": Strength.STANDALONE,
}


def _parse_strength(s: Optional[str], default: Strength) -> Strength:
    if not s:
        return default
    return _STRENGTH_PARSE.get(str(s).strip().lower().replace("-", "_"), default)


def _evidence_block(pool: list[Evidence]) -> tuple[str, dict[str, str]]:
    lines, token_map = [], {}
    for i, e in enumerate(pool, 1):
        tok = f"E{i}"
        token_map[tok] = e.id
        lines.append(f"{tok}: {e.field} = {e.value}  [source {e.source}]")
    return "\n".join(lines) or "(none)", token_map


def _catalog_for(direction: Direction) -> str:
    return "\n".join(
        f"{c.code} ({c.default_strength.value}): {c.definition}"
        for c in CATALOG.values() if c.direction == direction
    )


_SYS = (
    "You are a {role} cell in a multi-agent ACMG/AMP variant-classification deliberation. "
    "Argue ONLY for {dir} criteria. Rules: (1) cite ONLY the evidence tokens (E1, E2, ...) "
    "provided — never invent a value or a citation; (2) put a criterion under \"calls\" ONLY if "
    "the listed evidence directly supports it; (3) if you believe a criterion likely applies but "
    "the needed data is NOT in the evidence, put it under \"suspected\" (do not fabricate evidence "
    "for it); (4) output STRICT JSON only."
)

_USER = (
    "Variant: {variant} (gene {gene}).\n\n"
    "EVIDENCE (cite these tokens only):\n{evidence}\n\n"
    "{dir} criteria you may argue:\n{catalog}\n\n"
    "Return JSON exactly:\n"
    "{{\"calls\": [{{\"code\": \"PM2\", \"strength\": \"supporting\", \"evidence\": [\"E1\"], "
    "\"rationale\": \"...\"}}], "
    "\"suspected\": [{{\"code\": \"PS3\", \"strength\": \"strong\", \"why\": \"needs functional assay\"}}]}}"
)


def run_cell(
    client: LLMClient, role: str, direction: Direction, model: str, variant: Variant, pool: list[Evidence]
) -> list[CriterionCall]:
    evidence_text, token_map = _evidence_block(pool)
    dir_word = "PATHOGENIC" if direction == Direction.PATHOGENIC else "BENIGN"
    system = _SYS.format(role=role, dir=dir_word)
    user = _USER.format(
        variant=variant.query_id, gene=variant.gene or "unknown",
        evidence=evidence_text, dir=dir_word, catalog=_catalog_for(direction),
    )
    data = client.chat_json(model, system, user, role=role)
    out: list[CriterionCall] = []

    for c in (data.get("calls") or []):
        code = str(c.get("code", "")).strip()
        if not code:
            continue
        from .criteria import get as _get
        try:
            default_strength = _get(code).default_strength
        except KeyError:
            continue
        ids = [token_map[t] for t in (c.get("evidence") or []) if t in token_map]
        out.append(CriterionCall(
            code=code, direction=direction,
            strength=_parse_strength(c.get("strength"), default_strength),
            applies=True, evidence_ids=ids,
            rationale=str(c.get("rationale", "")), proposed_by=role,
        ))

    for c in (data.get("suspected") or []):
        code = str(c.get("code", "")).strip()
        if not code:
            continue
        from .criteria import get as _get
        try:
            default_strength = _get(code).default_strength
        except KeyError:
            continue
        out.append(CriterionCall(
            code=code, direction=direction,
            strength=_parse_strength(c.get("strength"), default_strength),
            applies=True, evidence_ids=[],  # ungrounded → spine surfaces, never counts
            rationale="SUSPECTED (ungrounded): " + str(c.get("why", "")),
            proposed_by=f"{role}-suspected",
        ))
    return out
