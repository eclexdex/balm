"""BALM super-loop: a spec-driven, 8-phase agentic engine for medical-case reasoning.

Decision-support only — never autonomous treatment. A human is always assigned (P7 gate),
Class-3 actions are gated, and the confident-wrong guard + escalation arbiter (P6) bias the
loop toward escalation over a confident-but-wrong answer. Runs fully offline in MOCK mode
(each role emits its mock_output) and against a local OpenAI-compatible stack in LIVE mode.
"""
from .engine import RoleSpec, SuperLoop, load_specs, PHASE_ORDER

__all__ = ["RoleSpec", "SuperLoop", "load_specs", "PHASE_ORDER"]
