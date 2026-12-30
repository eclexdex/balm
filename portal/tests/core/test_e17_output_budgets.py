"""ERRATA E17: the models think before they answer, so the callers the first
real-case mock found cut off - swarm seats, planner, referee, grader, the imaging
read, the report check and the lab vote - never ask for less than the gate's
ceiling. Synthetic text only; FakeAI, no network."""
from __future__ import annotations

import ast
from pathlib import Path

from balm.core import ai
from balm.lanes.labs.engine import modelvoter
from balm.testing import FakeAI

ROOT = Path(ai.__file__).resolve().parents[2]
# Every model call in these files belongs to one of the callers named above.
GUARDED = (
    "balm/lanes/swarm/engine/run.py",
    "balm/lanes/imaging/jobs.py",
    "balm/lanes/imaging/routes.py",
    "balm/lanes/labs/engine/modelvoter.py",
)
CEILING_NAMES = {"MAX_OUTPUT_TOKENS", "SEAT_MAX_TOKENS"}


def _model_calls(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr in ("chat", "vision")):
            yield node


def test_named_callers_never_pass_a_smaller_explicit_limit():
    seen = 0
    for rel in GUARDED:
        for call in _model_calls(ROOT / rel):
            seen += 1
            for kw in call.keywords:
                if kw.arg != "max_tokens":
                    continue
                name = kw.value.attr if isinstance(kw.value, ast.Attribute) else getattr(kw.value, "id", None)
                assert name in CEILING_NAMES, f"{rel}:{call.lineno} passes an explicit max_tokens below the ceiling"
    assert seen >= 6, "the guard must be looking at real call sites"


def test_swarm_ceiling_is_the_clients_ceiling():
    from balm.lanes.swarm.engine import run
    assert run.SEAT_MAX_TOKENS == ai.MAX_OUTPUT_TOKENS == 32768


def test_lab_vote_asks_for_the_ceiling_on_both_voters():
    fake = FakeAI()
    fake.add_script('[{"name": "Potassium", "value": "4.1", "unit": "mmol/L"}]')
    rows = modelvoter.chat_rows(fake, "Potassium 4.1 mmol/L (synthetic)", purpose="labs.vote", user_id="u_synthetic")
    assert len(rows) == 1
    fake.add_script('[{"name": "Sodium", "value": "140", "unit": "mmol/L"}]')
    rows = modelvoter.vision_rows(fake, b"synthetic png bytes", purpose="labs.vote", user_id="u_synthetic")
    assert len(rows) == 1
    assert [c["max_tokens"] for c in fake.calls] == [32768, 32768]


def test_fake_ai_scripted_failures_are_the_real_clients_exceptions():
    fake = FakeAI()
    fake.add_script("slow", fail="timeout")
    fake.add_script("cut", fail="truncated", tokens_out=32768)
    fake.add_script("down", fail=True)
    caught = []
    for _ in range(3):
        try:
            fake.chat([], purpose="t", user_id="u")
        except ai.AIUnavailable as e:
            caught.append(e)
    assert [type(e) for e in caught] == [ai.AITimeout, ai.AITruncated, ai.AIUnavailable]
    assert [e.code for e in caught] == ["ai_timeout", "ai_truncated", "ai_unavailable"]
    assert caught[1].tokens_out == 32768
