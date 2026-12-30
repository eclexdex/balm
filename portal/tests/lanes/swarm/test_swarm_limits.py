"""The limits a deeper swarm run leans on are settings, checked at start (ERRATA E26).

Per-call output limit and deadline: one pair for each model role (chat, vision,
reason), because the gate sets them per model deployment. A caller that passes
no limit asks for its role's ceiling, so raising a setting is all it takes to
use a raised gate limit. Synthetic text only; the HTTP layer is replaced."""
from __future__ import annotations

import pytest

from balm.core import ai as ai_mod
from balm.core import config as config_mod
from balm.core.config import ENV_DEFAULTS, ConfigError, Settings

GATE = "http://ai-gate.test:8443"
NAMES = [f"BALM_AI_{role}_{what}" for role in ("CHAT", "VISION", "REASON") for what in ("MAX_OUTPUT_TOKENS", "TIMEOUT_S")]


def settings(**over):
    return Settings(env="test", ai_base=GATE, ai_allowlist=("ai-gate.test:8443",), **over)


@pytest.fixture
def wire(monkeypatch):
    """Replace the one outbound POST: record what each model call asked for."""
    sent = []

    def post(url, *, json_body=None, headers=None, timeout=30.0, local_only=False):
        sent.append({"model": json_body["model"], "max_tokens": json_body["max_tokens"], "timeout": timeout})
        return ai_mod._GateData({"model": json_body["model"], "choices": [{"message": {"content": "synthetic"}}],
                                 "usage": {"prompt_tokens": 3, "completion_tokens": 2}}, None)

    monkeypatch.setattr(ai_mod, "_http_post", post)
    monkeypatch.setattr(ai_mod, "_audit_call", lambda *a, **k: None)

    def client(**over):
        s = settings(**over)
        monkeypatch.setattr(ai_mod, "_SETTINGS", s)
        return ai_mod.AIClient(s)
    return client, sent


def ask(client):
    client.chat([{"role": "user", "content": "SYNTHETIC"}], purpose="probe", user_id="u_synthetic")
    client.chat([{"role": "user", "content": "SYNTHETIC"}], role="reason", purpose="probe", user_id="u_synthetic")
    client.vision(b"PNG", "synthetic", purpose="probe", user_id="u_synthetic")


def test_defaults_are_todays_gate_ceiling_for_every_role(wire):
    client, sent = wire
    ask(client())
    assert [c["max_tokens"] for c in sent] == [32768, 32768, 32768]
    assert all(599.0 < c["timeout"] <= 600.0 for c in sent)
    s = Settings()
    assert [getattr(s, f"ai_{role}_max_output_tokens") for role in config_mod.AI_ROLES] == [32768] * 3
    assert [getattr(s, f"ai_{role}_timeout_s") for role in config_mod.AI_ROLES] == [600] * 3
    assert config_mod.AI_ROLES == ("chat", "vision", "reason")


def test_each_role_follows_its_own_pair_of_settings(wire):
    client, sent = wire
    # the reasoning model has no output cap at the gate and 1,800-second timeouts: its pair can be raised today
    ask(client(ai_reason_max_output_tokens=65536, ai_reason_timeout_s=1800))
    assert [(c["max_tokens"], round(c["timeout"])) for c in sent] == [(32768, 600), (65536, 1800), (32768, 600)]
    sent.clear()
    # when the gate's text and picture limits are raised, setting them is all it takes
    ask(client(ai_chat_max_output_tokens=65536, ai_chat_timeout_s=1800, ai_vision_max_output_tokens=40000,
               ai_vision_timeout_s=900))
    assert [(c["max_tokens"], round(c["timeout"])) for c in sent] == [(65536, 1800), (32768, 600), (40000, 900)]
    sent.clear()
    # a setting below the default is honoured too (a gate that allows less)
    ask(client(ai_chat_max_output_tokens=8000, ai_chat_timeout_s=120))
    assert (sent[0]["max_tokens"], round(sent[0]["timeout"])) == (8000, 120)


def test_an_explicit_limit_is_respected_and_never_exceeds_the_roles_ceiling(wire):
    client, sent = wire
    c = client(ai_reason_max_output_tokens=65536)
    c.chat([{"role": "user", "content": "x"}], role="reason", max_tokens=10 ** 6, purpose="probe", user_id="u")
    c.chat([{"role": "user", "content": "x"}], role="reason", max_tokens=128, purpose="probe", user_id="u")
    c.chat([{"role": "user", "content": "x"}], max_tokens=10 ** 6, purpose="probe", user_id="u")
    c.chat([{"role": "user", "content": "x"}], max_tokens=128, purpose="probe", user_id="u")
    # the reason floor of 4,000 stays; chat keeps a small explicit value
    assert [x["max_tokens"] for x in sent] == [65536, 4000, 32768, 128]
    assert ai_mod.output_ceiling(object(), "reason") == ai_mod.MAX_OUTPUT_TOKENS, "a stand-in without the fields"
    assert ai_mod.call_timeout_s(object(), "chat") == ai_mod.MODEL_TIMEOUT_S


def test_values_are_checked_at_start():
    for role in config_mod.AI_ROLES:
        for bad in (0, 3999, 1_048_577, "65536", 65536.0, True, None):
            with pytest.raises(ConfigError, match=f"ai_{role}_max_output_tokens must be a whole number from 4000 to 1048576"):
                settings(**{f"ai_{role}_max_output_tokens": bad}).validate_for_start()
        for bad in (0, 29, 7201, "600", 600.0, None):
            with pytest.raises(ConfigError, match=f"ai_{role}_timeout_s must be a whole number from 30 to 7200"):
                settings(**{f"ai_{role}_timeout_s": bad}).validate_for_start()
        settings(**{f"ai_{role}_max_output_tokens": 4000, f"ai_{role}_timeout_s": 7200}).validate_for_start()


def test_the_six_limits_are_read_from_the_environment_and_listed_before_the_web_lookup(monkeypatch):
    names = [name for name, _default in ENV_DEFAULTS]
    assert [n for n in names if n.startswith("BALM_AI_") and n.endswith(("_MAX_OUTPUT_TOKENS", "_TIMEOUT_S"))] == NAMES
    swarm = ["BALM_SWARM_RUN_TOKENS", "BALM_SWARM_MAX_ROUNDS", "BALM_SWARM_REFEREE_RUNS",
             "BALM_SWARM_PARALLEL_CHAT", "BALM_SWARM_PARALLEL_REASON", "BALM_SWARM_TOURNAMENT_ROWS"]
    at = names.index("BALM_IMAGING_PICTURE_READS")
    assert names[at + 1:at + 13] == NAMES + swarm and names[at + 13] == "BALM_WEBLOOKUP_BASE"
    assert dict(ENV_DEFAULTS)["BALM_SWARM_TOURNAMENT_ROWS"] == "6"
    for bad in (-1, 7, "6", 6.0, None):
        with pytest.raises(ConfigError, match="swarm_tournament_rows must be a whole number from 0 to 6"):
            settings(swarm_tournament_rows=bad).validate_for_start()
    settings(swarm_tournament_rows=0).validate_for_start()
    assert [dict(ENV_DEFAULTS)[n] for n in NAMES] == ["32768", "600"] * 3
    for name in names:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("BALM_ENV", "test")
    monkeypatch.setenv("BALM_AI_REASON_MAX_OUTPUT_TOKENS", " 65536 ")
    monkeypatch.setenv("BALM_AI_REASON_TIMEOUT_S", "1800")
    s = Settings.from_env()
    assert (s.ai_reason_max_output_tokens, s.ai_reason_timeout_s) == (65536, 1800)
    assert (s.ai_chat_max_output_tokens, s.ai_chat_timeout_s, s.ai_vision_max_output_tokens) == (32768, 600, 32768)
    monkeypatch.setenv("BALM_AI_CHAT_TIMEOUT_S", "ten minutes")
    with pytest.raises(ConfigError, match="BALM_AI_CHAT_TIMEOUT_S must be a whole number"):
        Settings.from_env()
    monkeypatch.setenv("BALM_AI_CHAT_TIMEOUT_S", "10")
    with pytest.raises(ConfigError, match="ai_chat_timeout_s must be a whole number from 30 to 7200"):
        Settings.from_env()


def test_the_env_example_ships_the_reasoning_models_higher_limits_and_says_what_they_depend_on():
    from pathlib import Path
    root = Path(config_mod.__file__).resolve().parents[2]
    text = (root / "deploy" / "balm.env.example").read_text(encoding="utf-8")
    assert 'BALM_AI_REASON_MAX_OUTPUT_TOKENS="65536"' in text and 'BALM_AI_REASON_TIMEOUT_S="1800"' in text
    assert 'BALM_AI_CHAT_MAX_OUTPUT_TOKENS="32768"' in text and 'BALM_AI_CHAT_TIMEOUT_S="600"' in text
    assert 'BALM_SWARM_RUN_TOKENS="16000000"' in text and 'BALM_SWARM_PARALLEL_REASON="3"' in text
    assert "limits that sit on the" in text and "AFTER the gate's" in text
    readme = (root / "deploy" / "README-DEPLOY.md").read_text(encoding="utf-8")
    for line in ("## Model-call limits and the Swarm review", "| `BALM_AI_REASON_TIMEOUT_S` | 600 | 30 to 7200 |",
                 "| `BALM_SWARM_PARALLEL_CHAT` | 3 | 1 to 3 |", "not on BALM's key"):
        assert line in readme, line
