"""The chat helper under a slow literature service (ERRATA E41, amended at
acceptance): a turn that did the work ends in an answer. Every value here is
invented."""
from __future__ import annotations

import json

import pytest

from balm import lanes
from balm.core import ai as ai_mod
from balm.lanes.helper import engine
from balm.lanes.helper import routes as helper_routes
from balm.testing import make_harness

STATUS = {"tool": "my_status", "args": {}}
SEARCH = {"tool": "search_literature", "args": {"query": "metformin diet"}}


@pytest.fixture()
def h():
    harness = make_harness(lanes=lanes.load_lanes())
    yield harness
    harness.close()


def chat(ac, text):
    return ac.post("/api/helper/chat", json={"messages": [{"role": "user", "content": text}]})


def script(h, *steps):
    for s in steps:
        h.fake_ai.add_script(json.dumps(s), purpose=engine.PURPOSE)


def helper_calls(h):
    return [c for c in h.fake_ai.calls if c["method"] == "chat" and c["purpose"] == engine.PURPOSE]


# ------------------------------------------------------- the model is asked twice for its answer
def test_a_model_that_names_a_tool_after_the_limit_is_asked_once_more_and_answers(h):
    ac = h.login("member")
    script(h, *([STATUS] * (engine.MAX_STEPS + 1)), {"reply": "Here is what I found."})
    out = chat(ac, "Check everything").json()["data"]
    assert out["reply"] == "Here is what I found."
    assert len(out["steps"]) == engine.MAX_STEPS, "the tool named after the limit was not run"
    calls = helper_calls(h)
    assert len(calls) == engine.MAX_STEPS + 2
    last = calls[-1]["messages"][-1]
    assert last["role"] == "user" and last["content"] == engine.NO_MORE_TOOLS + engine.FORCE_REPLY
    # the model's roles still alternate: no two instructions in a row
    roles = [m["role"] for m in calls[-1]["messages"][1:]]
    assert all(a != b for a, b in zip(roles, roles[1:]))


def test_a_model_that_never_answers_is_told_plainly_and_asked_no_third_time(h):
    ac = h.login("member")
    script(h, *([STATUS] * (engine.MAX_STEPS + 2)))
    r = chat(ac, "Check everything")
    assert r.status_code == 200, r.text
    out = r.json()["data"]
    assert out["reply"].startswith("I ran out of time")
    assert len(out["steps"]) == engine.MAX_STEPS and len(helper_calls(h)) == engine.MAX_STEPS + 2


def test_a_tool_that_does_not_exist_is_still_named_as_such(h):
    ac = h.login("member")
    script(h, {"tool": "read_minds", "args": {}}, {"reply": "I cannot do that."})
    assert chat(ac, "Read my mind").json()["data"]["reply"] == "I cannot do that."
    told = helper_calls(h)[1]["messages"][-1]["content"]
    assert "There is no tool called 'read_minds'" in told and engine.NO_MORE_TOOLS not in told


# ------------------------------------------------------- the turn's time goes inside a model call
def test_an_answer_that_times_out_after_tools_ran_keeps_the_steps(h):
    ac = h.login("member")
    script(h, STATUS)
    h.fake_ai.add_script("too slow", purpose=engine.PURPOSE, fail="timeout")
    r = chat(ac, "Check everything")
    assert r.status_code == 200, r.text
    out = r.json()["data"]
    assert out["reply"].startswith("I ran out of time")
    assert [s["tool"] for s in out["steps"]] == ["my_status"]


def test_a_model_that_times_out_before_any_tool_is_still_an_error(h):
    ac = h.login("member")
    h.fake_ai.add_script("too slow", purpose=engine.PURPOSE, fail="timeout")
    r = chat(ac, "Hello")
    assert r.status_code == 503 and r.json()["error"]["code"] == "ai_timeout"


def test_a_model_that_is_down_after_tools_ran_is_still_an_error(h):
    ac = h.login("member")
    script(h, STATUS)
    h.fake_ai.add_script("gate down", purpose=engine.PURPOSE, fail=True)
    assert chat(ac, "Check everything").status_code == 503


# ------------------------------------------------------- one slow literature search to a turn
def test_after_a_search_that_failed_the_turn_does_not_search_again(h):
    ac = h.login("member")
    h.fake_lit.fail_next = True
    script(h, SEARCH, SEARCH, {"reply": "Without papers: eat regular meals."})
    out = chat(ac, "What should I eat with metformin?").json()["data"]
    assert out["reply"].startswith("Without papers")
    assert len(h.fake_lit.calls) == 1, "the second search went out"
    assert "not run again in this turn" in helper_calls(h)[2]["messages"][-1]["content"]
    assert out["steps"][1]["summary"] == "left out another literature search: it is slow just now"


def test_after_a_slow_search_the_turn_does_not_search_again(h, monkeypatch):
    monkeypatch.setattr(helper_routes, "LIT_SLOW_S", -1.0)  # every search counts as slow
    ac = h.login("member")
    script(h, SEARCH, SEARCH, {"reply": "One paper says regular meals help."})
    out = chat(ac, "What should I eat with metformin?").json()["data"]
    assert len(h.fake_lit.calls) == 1
    assert [s["type"] for s in out["sources"]].count("paper") == len(h.fake_lit.hits), "the first search's papers stay"
    assert "not run again in this turn" in helper_calls(h)[2]["messages"][-1]["content"]


def test_a_quick_search_can_be_followed_by_another(h):
    ac = h.login("member")
    script(h, SEARCH, {"tool": "search_literature", "args": {"query": "metformin vitamin B12"}},
           {"reply": "Two searches, both quick."})
    assert chat(ac, "What should I eat with metformin?").json()["data"]["reply"].startswith("Two searches")
    assert len(h.fake_lit.calls) == 2


def test_the_next_turn_may_search_again(h):
    ac = h.login("member")
    h.fake_lit.fail_next = True
    script(h, SEARCH, {"reply": "Without papers."})
    assert chat(ac, "What should I eat with metformin?").status_code == 200
    script(h, SEARCH, {"reply": "With papers now."})
    out = chat(ac, "And now?").json()["data"]
    assert len(h.fake_lit.calls) == 2 and any(s["type"] == "paper" for s in out["sources"])


def test_the_real_clients_search_takes_the_timeout_the_helper_sends():
    import inspect
    assert "timeout" in inspect.signature(ai_mod.LitClient.search).parameters
