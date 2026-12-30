"""ERRATA E17 follow-up: no caller anywhere under balm/ asks the AI client for
less output than its default. The models think before they answer and the
thinking is spent from the same budget, so a small explicit limit (lit team 700,
interview 400, insights 800, genomics explain 4,000) now ends the call as
ai_truncated. Synthetic text only; FakeAI, no network."""
from __future__ import annotations

import ast
import json
from pathlib import Path

from balm.core import ai
from balm.lanes.litteam import engine as team_engine
from balm.lanes.litteam.privacy import redact_query
from balm.testing import FakeAI, FakeLit, make_harness

ROOT = Path(ai.__file__).resolve().parents[2]
# The client itself and its test double define the default; everything else calls it.
DEFINES_THE_DEFAULT = {"balm/core/ai.py", "balm/testing.py"}
# The only names a caller may pass as max_tokens: the client's ceiling or an alias of it.
CEILING_NAMES = {"MAX_OUTPUT_TOKENS", "SEAT_MAX_TOKENS"}


def _model_calls(tree: ast.AST):
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr in ("chat", "vision")):
            yield node


def test_no_caller_under_balm_passes_an_output_limit_below_the_default():
    calls, offenders = 0, []
    for path in sorted((ROOT / "balm").rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        if rel in DEFINES_THE_DEFAULT:
            continue
        for call in _model_calls(ast.parse(path.read_text(encoding="utf-8"))):
            calls += 1
            for kw in call.keywords:
                if kw.arg is None:  # **kwargs could smuggle a limit in
                    offenders.append(f"{rel}:{call.lineno} passes **kwargs to a model call")
                elif kw.arg == "max_tokens":
                    name = kw.value.attr if isinstance(kw.value, ast.Attribute) else getattr(kw.value, "id", None)
                    if name not in CEILING_NAMES:
                        offenders.append(f"{rel}:{call.lineno} passes an explicit max_tokens")
    assert calls >= 12, "the guard must be looking at the real call sites"
    assert offenders == []


def test_every_alias_of_the_ceiling_is_the_ceiling():
    from balm.lanes.swarm.engine import run as swarm_run
    assert swarm_run.SEAT_MAX_TOKENS == ai.MAX_OUTPUT_TOKENS == 32768


def test_lit_team_turns_take_the_default_and_the_run_budget_fits_seven_full_replies():
    fake, lit = FakeAI(), FakeLit()
    reply = {"message": "The synthetic excerpt reports no measured effect [E1].", "citations": ["E1"]}
    for index in range(team_engine.MAX_TURNS):
        obj = dict(reply)
        if index in (4, 5):
            obj.update(approve=True, challenge="The synthetic design may be incomplete.", issues=[])
        if index == 4:
            obj["attempted_refutation"] = True
        if index == 5:
            obj["grade"] = "moderate"
        # a turn that thinks at length: far past the old 700-token limit
        fake.add_script(json.dumps(obj), tokens_in=4000, tokens_out=20000)
    safe = redact_query("What is the evidence for metformin in diabetes?")
    out = team_engine.TeamRunner(ai=fake, lit=lit).run("u_synthetic", safe, {})
    chats = [c for c in fake.calls if c["method"] == "chat"]
    assert len(chats) == team_engine.MAX_TURNS == 7
    assert {c["max_tokens"] for c in chats} == {ai.MAX_OUTPUT_TOKENS}
    assert len(out["transcript"]) == 7, "168,000 reported tokens is inside the run budget"
    assert not hasattr(team_engine, "MAX_TOKENS")
    # seven replies at the ceiling fit; the bound is still a bound
    assert 7 * ai.MAX_OUTPUT_TOKENS < team_engine.MAX_RUN_TOKENS < 8 * ai.MAX_OUTPUT_TOKENS + 59_100


def test_interview_question_takes_the_default():
    from balm.lanes.interview import LANE, routes
    assert not hasattr(routes, "AI_MAX_TOKENS")
    h = make_harness(lanes=[LANE])
    try:
        member = h.login("member")
        h.fake_ai.add_script(json.dumps({"question": "What brings you in today?", "complete": False}))
        r = member.post("/api/interview/sessions", json={"topic": "new patient history"})
        assert r.status_code == 200, r.text
        assert r.json()["data"]["question"]["source"] == "ai"
        chats = [c for c in h.fake_ai.calls if c["method"] == "chat"]
        assert [c["purpose"] for c in chats] == ["interview.question"]
        assert chats[0]["max_tokens"] == ai.MAX_OUTPUT_TOKENS
    finally:
        h.close()
