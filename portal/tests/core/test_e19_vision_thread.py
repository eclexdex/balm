"""ERRATA E19: AIClient.vision() carries a conversation. A VisionThread given in
place of the pictures is sent whole on every call (system text, each kept turn
with its pictures and the reply to it, then the new turn) with thinking on. The
plain call is unchanged. No network: the choke point's POST is replaced by a
recorder; the picture bytes are invented."""
from __future__ import annotations

import base64

import pytest

from balm.core import ai
from balm.testing import FakeAI

JPEG = b"\xff\xd8\xff\xe0-invented-jpeg"
PNG = b"\x89PNG-invented-png"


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
                             "choices": [{"message": {"content": f"reply {len(bodies)}"},
                                          "finish_reason": "stop"}],
                             "usage": {"prompt_tokens": 9000, "completion_tokens": 300}}, None)

    monkeypatch.setattr(ai, "_http_post", post)
    return ai.AIClient(settings), bodies, mkuser()


def _url(data: bytes, kind: str) -> dict:
    return {"type": "image_url",
            "image_url": {"url": f"data:image/{kind};base64," + base64.b64encode(data).decode()}}


def test_a_thread_is_sent_whole_on_every_call_with_thinking_on(wire):
    client, bodies, uid = wire
    thread = ai.VisionThread(system="standing instructions")
    thread.show([("Series 1, picture 4 of 9", JPEG), ("Series 1, picture 5 of 9", JPEG + b"2")],
                lead="Series 1: 2 of its 9 slices.")
    first = client.vision(thread, "What lies under the marker?", purpose="imaging_read_look", user_id=uid)
    assert first.text == "reply 1"
    body = bodies[0]["body"]
    # the pins are the plain call's: the 512k alias, no fallbacks, the E17 limit and deadline
    assert body["model"] == "chat-model-longctx" == ai.MODELS["vision"]
    assert body["disable_fallbacks"] is True and body["max_tokens"] == ai.MAX_OUTPUT_TOKENS
    assert 0 < bodies[0]["timeout"] <= ai.MODEL_TIMEOUT_S
    assert body["chat_template_kwargs"] == {"enable_thinking": True}
    assert body["messages"] == [
        {"role": "system", "content": "standing instructions"},
        {"role": "user", "content": [
            {"type": "text", "text": "Series 1: 2 of its 9 slices."},
            {"type": "text", "text": "Series 1, picture 4 of 9"}, _url(JPEG, "jpeg"),
            {"type": "text", "text": "Series 1, picture 5 of 9"}, _url(JPEG + b"2", "jpeg"),
            {"type": "text", "text": "What lies under the marker?"}]}]
    # the client does not change the thread: the caller keeps the turn once it has the reply
    assert thread.turns == [] and len(thread) == 2
    thread.keep("What lies under the marker?", first.text)
    assert len(thread) == 0 and thread.lead == ""
    # a turn without pictures is plain text; the earlier turn goes again, pictures included
    client.vision(thread, "Which series next?", purpose="imaging_read_choose", user_id=uid)
    again = bodies[1]["body"]["messages"]
    assert again[:2] == body["messages"]
    assert again[2:] == [{"role": "assistant", "content": "reply 1"},
                         {"role": "user", "content": "Which series next?"}]
    thread.keep("Which series next?", "reply 2")
    thread.show([PNG])
    client.vision(thread, "And this one?", purpose="imaging_read_look", user_id=uid)
    last = bodies[2]["body"]["messages"]
    assert [m["role"] for m in last] == ["system", "user", "assistant", "user", "assistant", "user"]
    assert last[-1]["content"] == [_url(PNG, "png"), {"type": "text", "text": "And this one?"}]


def test_a_failed_turn_is_dropped_and_the_thread_is_as_it_was(wire):
    client, bodies, uid = wire
    thread = ai.VisionThread(system="s", thinking=False)
    thread.show([JPEG])
    thread.keep("q1", "a1")
    before = thread.outline()
    thread.show([JPEG, JPEG], lead="next series")
    assert thread.outline()[-1] == {"role": "user", "text": "next series", "pictures": 2}
    thread.drop()
    assert thread.outline() == before == [
        {"role": "system", "text": "s", "pictures": 0}, {"role": "user", "text": "q1", "pictures": 1},
        {"role": "assistant", "text": "a1", "pictures": 0}]
    assert thread.picture_bytes == len(JPEG)
    client.vision(thread, "q2", purpose="t", user_id=uid)
    assert bodies[0]["body"]["chat_template_kwargs"] == {"enable_thinking": False}, "the thread says"
    assert bool(thread) is True and bool(ai.VisionThread()) is True, "an empty thread is still a thread"


def test_a_thread_without_system_text_or_pictures_is_a_text_conversation(wire):
    client, bodies, uid = wire
    client.vision(ai.VisionThread(), "hello", purpose="t", user_id=uid)
    assert bodies[0]["body"]["messages"] == [{"role": "user", "content": "hello"}]


def test_a_thread_too_large_for_one_request_is_refused_before_anything_is_sent(wire, monkeypatch):
    client, bodies, uid = wire
    thread = ai.VisionThread(system="s")
    thread.show([b"x" * 1500])
    thread.keep("q1", "a1")
    thread.show([b"y" * 1500])
    monkeypatch.setattr(ai, "MAX_REQUEST_BYTES", 3600)
    with pytest.raises(ai.AIUnavailable, match="too large"):
        client.vision(thread, "q2", purpose="imaging_read_look", user_id=uid)
    assert bodies == [], "the kept turn's picture counts against the bound too"
    thread.drop()
    client.vision(thread, "q2", purpose="imaging_read_look", user_id=uid)
    assert len(bodies) == 1


def test_the_plain_call_is_unchanged_and_a_jpeg_is_labelled_as_one(wire):
    client, bodies, uid = wire
    client.vision([("Picture 1", JPEG), PNG], "describe these", purpose="unit.vision", user_id=uid)
    body = bodies[0]["body"]
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    assert body["messages"] == [{"role": "user", "content": [
        {"type": "text", "text": "describe these"}, {"type": "text", "text": "Picture 1"},
        _url(JPEG, "jpeg"), _url(PNG, "png")]}]
    with pytest.raises(ValueError):
        client.vision([], "no pictures", purpose="t", user_id=uid)
    with pytest.raises(ValueError):
        ai.VisionThread().show(["not bytes"])


def test_the_fake_client_takes_a_thread_as_it_takes_pictures():
    """The shared fake is unchanged: `png_len` is the number of pictures staged
    for the turn, and iterating the thread yields them."""
    fake = FakeAI()
    fake.add_script("seen")
    thread = ai.VisionThread(system="s").show([("Series 1, picture 1 of 2", JPEG), ("Series 1, picture 2 of 2", JPEG)])
    res = fake.vision(thread, "q", purpose="imaging_read_look", user_id="u")
    assert res.text == "seen" and fake.calls[0]["png_len"] == 2 and fake.calls[0]["prompt"] == "q"
    assert list(thread) == [("Series 1, picture 1 of 2", JPEG), ("Series 1, picture 2 of 2", JPEG)]
    thread.keep("q", res.text)
    fake.vision(thread, "text only", purpose="imaging_read_choose", user_id="u")
    assert fake.calls[1]["png_len"] == 0
