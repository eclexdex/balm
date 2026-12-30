"""ERRATA E18: AIClient.vision() takes several pictures in ONE request (the
connected image read sends every slice of a series together). One picture
still goes out exactly as before. No network: the choke point's POST is
replaced by a recorder; the bytes are invented."""
from __future__ import annotations

import base64
import json

import pytest

from balm.core import ai
from balm.core import db as db_mod
from balm.testing import FakeAI


@pytest.fixture()
def wire(core, monkeypatch):
    """(client, bodies, user_id): every model call's JSON body is recorded."""
    from core_conftest import mkuser

    settings = core["settings"]
    monkeypatch.setattr(ai, "_SETTINGS", settings)
    bodies: list[dict] = []

    def post(url, *, json_body=None, headers=None, timeout=30.0, local_only=False):
        bodies.append({"url": url, "body": json_body, "timeout": timeout})
        return ai._GateData({"model": json_body["model"],
                             "choices": [{"message": {"content": "{\"normal\": true}"},
                                          "finish_reason": "stop"}],
                             "usage": {"prompt_tokens": 18600, "completion_tokens": 40}}, None)

    monkeypatch.setattr(ai, "_http_post", post)
    return ai.AIClient(settings), bodies, mkuser()


def _last_audit():
    row = db_mod.get_db().execute(
        "SELECT action, meta_json FROM audit_log ORDER BY seq DESC LIMIT 1").fetchone()
    return row["action"], json.loads(row["meta_json"])


def _png(i: int) -> bytes:
    return b"\x89PNG-invented-" + bytes([65 + i]) * (40 + i)


def test_several_pictures_go_in_one_request_in_order_with_their_captions(wire):
    client, bodies, uid = wire
    pictures = [(f"Picture {i + 1} of 3", _png(i)) for i in range(3)]
    res = client.vision(pictures, "read the series", purpose="imaging_read", user_id=uid)
    assert res.text == '{"normal": true}' and res.tokens_in == 18600
    assert len(bodies) == 1, "one request for the whole series"
    body = bodies[0]["body"]
    assert bodies[0]["url"].endswith("/v1/chat/completions")
    # unchanged pins: the 512k alias, thinking off, no fallbacks, the E17 limit and deadline
    assert body["model"] == "chat-model-longctx" == ai.MODELS["vision"]
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    assert body["disable_fallbacks"] is True
    assert body["max_tokens"] == ai.MAX_OUTPUT_TOKENS == 32768
    assert 0 < bodies[0]["timeout"] <= ai.MODEL_TIMEOUT_S == 600.0
    assert len(body["messages"]) == 1 and body["messages"][0]["role"] == "user"
    parts = body["messages"][0]["content"]
    assert [p["type"] for p in parts] == ["text", "text", "image_url", "text", "image_url", "text", "image_url"]
    assert parts[0]["text"] == "read the series"
    assert [p["text"] for p in parts[1::2]] == ["Picture 1 of 3", "Picture 2 of 3", "Picture 3 of 3"]
    for i, part in enumerate(parts[2::2]):
        url = part["image_url"]["url"]
        assert url.startswith("data:image/png;base64,")
        assert base64.b64decode(url.split(",", 1)[1]) == _png(i)
    action, meta = _last_audit()
    assert action == "ai.call" and meta["purpose"] == "imaging_read" and meta["ok"] is True
    assert meta["tokens_in"] == 18600


def test_pictures_without_captions_are_just_pictures(wire):
    client, bodies, uid = wire
    client.vision([_png(0), bytearray(_png(1)), ("", _png(2))], "three views", purpose="t", user_id=uid)
    parts = bodies[0]["body"]["messages"][0]["content"]
    assert [p["type"] for p in parts] == ["text", "image_url", "image_url", "image_url"]


def test_one_picture_is_sent_exactly_as_before(wire):
    client, bodies, uid = wire
    client.vision(_png(0), "describe", purpose="unit.vision", user_id=uid)
    client.vision([_png(0)], "describe", purpose="unit.vision", user_id=uid)
    one, listed = (b["body"] for b in bodies)
    assert one == listed
    assert one["messages"] == [{"role": "user", "content": [
        {"type": "text", "text": "describe"},
        {"type": "image_url",
         "image_url": {"url": "data:image/png;base64," + base64.b64encode(_png(0)).decode()}}]}]


def test_a_request_over_the_size_bound_is_refused_before_anything_is_sent(wire, monkeypatch):
    client, bodies, uid = wire
    monkeypatch.setattr(ai, "MAX_REQUEST_BYTES", 4000)
    with pytest.raises(ai.AIUnavailable, match="too large"):
        client.vision([("Picture 1 of 2", b"x" * 2000), ("Picture 2 of 2", b"y" * 2000)], "p",
                      purpose="imaging_read", user_id=uid)
    assert bodies == [], "base64 would take the 4,000 raw bytes past the bound: nothing was encoded or sent"
    action, meta = _last_audit()
    assert action == "ai.call" and meta["ok"] is False and meta["purpose"] == "imaging_read"
    # just under the bound goes through
    client.vision([b"x" * 1000, b"y" * 1000], "p", purpose="imaging_read", user_id=uid)
    assert len(bodies) == 1


@pytest.mark.parametrize("bad", [[], ["not bytes"], [("caption", "not bytes")], [(1, b"png")], [None]])
def test_anything_that_is_not_a_picture_is_refused(wire, bad):
    client, bodies, uid = wire
    with pytest.raises(ValueError):
        client.vision(bad, "p", purpose="t", user_id=uid)
    assert bodies == []


def test_the_vision_pin_is_still_enforced_for_several_pictures(wire):
    import dataclasses

    client, bodies, uid = wire
    other = ai.AIClient(dataclasses.replace(client.settings, ai_vision_model="some-other-model"))
    with pytest.raises(ai.EgressRefused):
        other.vision([_png(0), _png(1)], "p", purpose="t", user_id=uid)
    assert bodies == []


def test_the_fake_client_takes_the_same_call():
    """The shared fake is unchanged: it accepts a list of (caption, PNG) pairs
    and records how many pictures the call carried in `png_len`."""
    fake = FakeAI()
    fake.add_script('{"normal": true}')
    res = fake.vision([("Picture 1 of 2", b"a"), ("Picture 2 of 2", b"b")], "p", purpose="t", user_id="u")
    assert res.text == '{"normal": true}' and fake.calls[0]["png_len"] == 2
