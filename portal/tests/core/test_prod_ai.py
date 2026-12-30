"""AI/voice production routing and per-hop egress witnesses; MockTransport only."""
from __future__ import annotations

import json
from dataclasses import replace

import httpx
import pytest

from balm.core import ai, audit, security
from balm.core.config import ConfigError, ENV_DEFAULTS, Settings
from balm.testing import FakeAI


@pytest.fixture
def wire(core, monkeypatch):
    settings = replace(core["settings"], ai_base="http://gate.test:8443", lit_base="http://lit.test:8443",
                       ai_allowlist=("gate.test:8443", "lit.test:8443", "127.0.0.1:18881"))
    ai.configure(settings)
    calls, options = [], []
    replies = []
    real = httpx.Client
    def handler(request):
        calls.append(request)
        if replies:
            response = replies.pop(0)
            if isinstance(response, Exception):
                raise response
            return response
        model = json.loads(request.content).get("model") if request.content else None
        return httpx.Response(200, json={"model": model, "choices": [{"message": {"content": "SYNTHETIC answer", "reasoning": "not vision content"}}],
                                         "data": [{"embedding": [0.1]}]})
    def factory(*args, **kwargs):
        options.append(dict(kwargs))
        kwargs["transport"] = httpx.MockTransport(handler)
        return real(*args, **kwargs)
    monkeypatch.setattr(ai.httpx, "Client", factory)
    return settings, calls, replies, options


def test_vision_localmodel_thinking_off_and_distinct_roles(wire):
    settings, calls, _, _ = wire
    client = ai.AIClient(settings)
    result = client.vision(b"SYNTHETIC PNG", "SYNTHETIC clinical question", purpose="probe.vision", user_id="u_probe")
    body = json.loads(calls[-1].content)
    assert result.model == body["model"] == "chat-model-longctx"
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    assert body["messages"][0]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")
    client.chat([{"role": "user", "content": "SYNTHETIC"}], role="reason", purpose="probe.reason", user_id="u_probe")
    body = json.loads(calls[-1].content)
    assert body["model"] == "reasoning-model" and body["max_tokens"] >= 4000
    client.embed(["SYNTHETIC"], purpose="probe.embed", user_id="u_probe")
    assert json.loads(calls[-1].content)["model"] == "embedding-model"
    assert "SYNTHETIC clinical question" not in str(audit.for_subject("u_probe"))
    assert FakeAI().vision(b"x", "synthetic", purpose="t", user_id="u").model == "chat-model-longctx"


@pytest.mark.parametrize("role", ["cloud-model", "vision", "embed", "http://external.test/model"])
def test_unknown_or_nonchat_roles_never_fall_back(wire, role):
    settings, calls, _, _ = wire
    with pytest.raises(ValueError):
        ai.AIClient(settings).chat([], role=role, purpose="probe.role", user_id="u_probe")
    assert calls == []


@pytest.mark.parametrize("url", [
    "ftp://gate.test:8443/x", "http://name:password@gate.test:8443/x",
    "http://gate.test:bad/x", "http://gate.test:8443\\@external.test/x",
    "http://gate.test:8443/\nheader", "//gate.test:8443/x",
])
def test_malformed_destinations_fail_before_transport(wire, url):
    _, calls, _, _ = wire
    with pytest.raises((ai.AIUnavailable, ai.EgressRefused)):
        ai._http_post(url, json_body={})
    assert calls == []


def test_every_redirect_hop_is_gated_and_environment_proxy_disabled(wire):
    settings, calls, replies, options = wire
    replies.extend([httpx.Response(307, headers={"Location": "http://lit.test:8443/second"}),
                    httpx.Response(307, headers={"Location": "http://external.test:443/steal"})])
    with pytest.raises(ai.EgressRefused):
        ai._http_post(settings.ai_base + "/start", json_body={"synthetic": True})
    assert [r.url.host for r in calls] == ["gate.test", "lit.test"]
    assert options[0]["trust_env"] is False


def test_cross_origin_redirect_does_not_forward_authorization(wire):
    settings, calls, replies, _ = wire
    replies.append(httpx.Response(307, headers={"Location": "http://lit.test:8443/second"}))
    ai._http_post(settings.ai_base + "/start", headers={"Authorization": "Synthetic-test-marker"})
    assert "authorization" in calls[0].headers
    assert "authorization" not in calls[1].headers


def test_voice_redirect_remains_loopback_even_when_remote_allowlisted(wire):
    settings, calls, replies, _ = wire
    ai.configure(replace(settings, asr_base="http://127.0.0.1:18881/asr"))
    replies.append(httpx.Response(307, headers={"Location": settings.ai_base + "/steal"}))
    with pytest.raises(ai.EgressRefused):
        ai._http_post("http://127.0.0.1:18881/asr/v1/transcribe", json_body={"synthetic": True})
    assert len(calls) == 1


def test_remote_message_images_refused_before_engine_can_fetch(wire):
    settings, calls, _, _ = wire
    messages = [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "http://external.test/image.png"}}]}]
    with pytest.raises(ai.EgressRefused):
        ai.AIClient(settings).chat(messages, purpose="probe.image", user_id="u_probe")
    assert calls == []


def test_voice_settings_defaults_and_env(monkeypatch):
    for name, _ in ENV_DEFAULTS:
        monkeypatch.delenv(name, raising=False)
    s = Settings(env="test")
    assert s.asr_base == s.tts_base == ""
    assert s.onboard_retain_audio is False
    assert s.forwarded_allow_ips == ()
    monkeypatch.setenv("BALM_ENV", "test")
    monkeypatch.setenv("BALM_ASR_BASE", "http://127.0.0.1:18881/asr")
    monkeypatch.setenv("BALM_TTS_BASE", "http://localhost:18881/tts")
    monkeypatch.setenv("BALM_ONBOARD_RETAIN_AUDIO", "1")
    monkeypatch.setenv("BALM_AI_ALLOWLIST", "127.0.0.1:18881,localhost:18881")
    monkeypatch.setenv("BALM_FORWARDED_ALLOW_IPS", "127.0.0.1,::1")
    s = Settings.from_env()
    assert s.asr_base.endswith("/asr") and s.tts_base.endswith("/tts")
    assert s.onboard_retain_audio is True
    assert s.forwarded_allow_ips == ("127.0.0.1", "::1")


@pytest.mark.parametrize("base", [
    "http://cloud.test:18881/asr", "ftp://127.0.0.1:18881/asr", "http://127.0.0.1:18881/asr?url=x",
    "http://name@127.0.0.1:18881/asr", "http://127.0.0.1:18881/asr#fragment", "http://127.0.0.1:bad/asr",
])
def test_voice_nonlocal_or_ambiguous_config_rejected(base):
    s = replace(Settings(env="test"), asr_base=base, ai_allowlist=("cloud.test:18881", "127.0.0.1:18881"))
    with pytest.raises(ConfigError):
        s.validate_for_start()


@pytest.mark.parametrize("trusted", [("*",), ("localhost",), ("not-a-peer",)])
def test_proxy_wildcards_and_hostname_trust_refused(trusted):
    with pytest.raises(ConfigError):
        replace(Settings(env="test"), forwarded_allow_ips=trusted).validate_for_start()


@pytest.mark.parametrize("base,allow,expected", [
    ("", (), "microphone=()"),
    ("http://127.0.0.1:18881/asr", ("127.0.0.1:18881",), "microphone=(self)"),
    ("http://127.0.0.1:18881/asr", (), "microphone=()"),
    ("http://cloud.test:18881/asr", ("cloud.test:18881",), "microphone=()"),
])
def test_mic_permission_requires_configured_allowlisted_local_asr(harness, base, allow, expected):
    from starlette.testclient import TestClient
    # This tests the middleware in isolation; invalid settings must never allow mic.
    s = replace(harness.settings, asr_base=base, ai_allowlist=allow)
    async def synthetic(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"synthetic"})
    client = TestClient(security.SecurityMiddleware(synthetic, s))
    try:
        response = client.get("/onboard")
    finally:
        client.close()
    assert expected in response.headers["permissions-policy"]
    assert "camera=()" in response.headers["permissions-policy"]
    assert "connect-src 'self'" in response.headers["content-security-policy"]


@pytest.mark.parametrize("returned", [None, "a small local model", "chat-model", "cloud-model"])
def test_vision_missing_or_wrong_model_fails_closed(wire, returned):
    settings, calls, replies, _ = wire
    replies.append(httpx.Response(200, json={"model": returned, "choices": [{"message": {"content": "not trustworthy"}}]}))
    with pytest.raises(ai.AIUnavailable):
        ai.AIClient(settings).vision(b"SYNTHETIC", "question", purpose="probe.pin", user_id="u_probe")
    assert len(calls) == 1


def test_role_pins_and_fallbacks_disabled_on_every_ai_call(wire):
    settings, calls, _, _ = wire
    client = ai.AIClient(settings)
    client.chat([], purpose="probe.chat", user_id="u_probe")
    client.chat([], role="reason", purpose="probe.reason", user_id="u_probe")
    client.embed(["synthetic"], purpose="probe.embed", user_id="u_probe")
    client.vision(b"synthetic", "question", purpose="probe.vision", user_id="u_probe")
    bodies = [json.loads(request.content) for request in calls]
    assert [body["model"] for body in bodies] == ["chat-model", "reasoning-model", "embedding-model", "chat-model-longctx"]
    assert all(body["disable_fallbacks"] is True for body in bodies)
    assert calls[-1].headers["cache-control"] == "no-cache"


def test_role_pins_are_explicit_validated_env(monkeypatch):
    monkeypatch.setenv("BALM_ENV", "test")
    # an existing production env file (both pins on the 512k alias) keeps starting
    monkeypatch.setenv("BALM_AI_CHAT_MODEL", "chat-model-longctx")
    monkeypatch.setenv("BALM_AI_VISION_MODEL", "chat-model-longctx")
    settings = Settings.from_env()
    assert settings.ai_chat_model == settings.ai_vision_model == "chat-model-longctx"
    for name in ("BALM_AI_CHAT_MODEL", "BALM_AI_VISION_MODEL"):
        monkeypatch.setenv(name, "http://cloud.test/model")
        with pytest.raises(ConfigError):
            Settings.from_env()
        monkeypatch.setenv(name, "chat-model-longctx")
    # ERRATA E17: text chat defaults to chat-model; vision does not follow it
    monkeypatch.setenv("BALM_AI_CHAT_MODEL", "chat-model")
    assert Settings.from_env().ai_chat_model == "chat-model"
    monkeypatch.delenv("BALM_AI_CHAT_MODEL")
    monkeypatch.delenv("BALM_AI_VISION_MODEL")
    defaults = Settings.from_env()
    assert (defaults.ai_chat_model, defaults.ai_vision_model) == ("chat-model", "chat-model-longctx")
    assert dict(ENV_DEFAULTS)["BALM_AI_CHAT_MODEL"] == "chat-model"
    monkeypatch.setenv("BALM_AI_VISION_MODEL", "chat-model")
    with pytest.raises(ConfigError):
        Settings.from_env()


def test_existing_env_file_chat_pin_still_routes_to_the_512k_alias(wire):
    settings, calls, _, _ = wire
    legacy = replace(settings, ai_chat_model="chat-model-longctx")
    ai.configure(legacy)
    result = ai.AIClient(legacy).chat([], purpose="probe.legacy", user_id="u_probe")
    assert result.model == json.loads(calls[-1].content)["model"] == "chat-model-longctx"
    unknown = replace(settings, ai_chat_model="a small local model")
    ai.configure(unknown)
    with pytest.raises(ai.EgressRefused):
        ai.AIClient(unknown).chat([], purpose="probe.legacy", user_id="u_probe")


def test_vision_empty_content_does_not_substitute_reasoning(wire):
    settings, _, replies, _ = wire
    replies.append(httpx.Response(200, json={"model": "chat-model-longctx", "choices": [{"message": {"content": "", "reasoning": "do not expose"}}]}))
    with pytest.raises(ai.AIUnavailable):
        ai.AIClient(settings).vision(b"synthetic", "question", purpose="probe.empty", user_id="u_probe")


def test_voice_requires_separate_explicit_allowlist_entry():
    with pytest.raises(ConfigError):
        replace(Settings(env="test"), asr_base="http://127.0.0.1:18881/asr").validate_for_start()
