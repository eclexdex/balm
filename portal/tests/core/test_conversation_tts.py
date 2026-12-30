"""The text-to-speech adapter (deploy/voice/tts_server.py).

Checked from both ends of BALM's contract: the request body is built by
balm.core.onboard_voice._tts_body and the reply is read by ov._tts_audio.
First with a fake engine (no program, no model), then with the real eSpeak
NG program when this machine has it. Synthetic text only; no network beyond
127.0.0.1 on a port the test owns; nothing is written to disk.
"""
from __future__ import annotations

import base64
import dataclasses
import http.client
import importlib.util
import io
import json
import os
import shutil
import subprocess  # noqa: F401  (kept for parity with the asr test harness)
import sys
import threading
import time
import wave
from pathlib import Path

import pytest

from balm.core import onboard_voice as ov

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "deploy/voice/tts_server.py"
WORDS = "Please keep track of my appointment."
MARKER = b"TTSADAPTERMARKER9A41"


def load_module():
    assert SOURCE.is_file(), f"missing {SOURCE}"
    spec = importlib.util.spec_from_file_location("balm_tts_server_under_test", SOURCE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


tts = load_module()


def wav_bytes(payload: bytes, rate: int = 22050) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(payload)
    return out.getvalue()


class FakeEngine:
    """For tests only: a fixed WAV. Never chosen by settings."""

    name = "fake"

    def __init__(self, delay_s: float = 0.0, fail: bool = False,
                 oversize: bool = False, garbage: bool = False):
        self.delay_s, self.fail = delay_s, fail
        self.oversize, self.garbage = oversize, garbage
        self.calls: list[str] = []

    def check(self) -> None:
        return None

    def speak(self, text: str) -> bytes:
        self.calls.append(text)
        if self.delay_s:
            time.sleep(self.delay_s)
        if self.fail:
            raise RuntimeError("synthetic engine failure")
        if self.oversize:
            # a structurally valid WAV that is simply too big for BALM
            return (b"RIFF" + (tts.MAX_WAV_BYTES + 100).to_bytes(4, "little") + b"WAVE"
                    + b"\x00" * (tts.MAX_WAV_BYTES + 1 - 12))
        if self.garbage:
            return b"not audio at all"
        return wav_bytes(MARKER + b"\x01\x00" * 22050)  # one second


class Running:
    def __init__(self, engine, **settings):
        self.settings = dataclasses.replace(tts.Settings(), port=0, **settings)
        self.engine = engine
        self.server = tts.make_server(self.settings, engine)
        self.port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def request(self, method, path, body=None, raw=None, headers=None):
        con = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        con.request(method, path, body=data, headers=headers or {})
        r = con.getresponse()
        text = r.read()
        con.close()
        try:
            return r.status, json.loads(text)
        except ValueError:
            return r.status, text

    def speak(self, text=WORDS, **over):
        body = ov._tts_body(text)
        body.update(over)
        return self.request("POST", "/v1/speak", body)

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


@pytest.fixture
def running(request):
    made = []

    def start(engine=None, **settings):
        r = Running(engine if engine is not None else FakeEngine(), **settings)
        made.append(r)
        return r

    yield start
    for r in made:
        r.close()


# ------------------------------------------------------------------ contract
def test_it_answers_exactly_the_contract_the_relay_sends_and_reads(running, capfd):
    r = running()
    status, health = r.request("GET", "/health")
    assert status == 200 and health["ok"] is True and health["backend"] == "fake"
    # the body the relay builds, the reply the relay reads
    status, reply = r.speak()
    assert status == 200 and "audio_b64" in reply
    got = ov._tts_audio(reply)
    assert got is not None, reply
    audio = base64.b64decode(got[0])
    assert got[1] == "audio/wav" and audio[:4] == b"RIFF" and audio[8:12] == b"WAVE"
    assert MARKER in audio
    assert r.engine.calls == [WORDS]  # exactly the words asked for, once
    # no text in any log line; what is logged is outcome and timing
    _out, err = capfd.readouterr()
    assert WORDS not in err and "appointment" not in err
    assert any("speak" in line and "outcome=ok" in line for line in err.splitlines())


def test_the_real_route_shape_is_what_the_relay_posts(running):
    r = running()
    assert ov._tts_body("hello") == {"text": "hello", "format": "wav"}
    status, reply = r.request("POST", "/v1/speak", ov._tts_body("hello"))
    assert status == 200 and ov._tts_audio(reply) is not None
    assert r.engine.calls == ["hello"]


# -------------------------------------------------------------------- limits
@pytest.mark.parametrize("body,status", [
    ({}, 400),
    ({"text": 7}, 400),
    ({"text": "   "}, 400),
    ({"text": WORDS, "format": "mp3"}, 400),
    ({"text": "x" * 1001}, 413),  # over the default max chars
    ([WORDS], 400),
])
def test_only_a_bounded_text_request_reaches_the_engine(running, body, status):
    r = running()
    got, reply = r.request("POST", "/v1/speak", body)
    assert got == status and "error" in reply
    assert r.engine.calls == []


def test_other_requests_are_refused_plainly(running):
    r = running()
    assert r.request("GET", "/v1/speak")[0] == 404
    assert r.request("POST", "/health", {})[0] == 404
    assert r.request("POST", "/v1/speak", raw=b"[1, 2]")[0] == 400
    assert r.request("POST", "/v1/speak", raw=b"{not json")[0] == 400
    # a body that could not be a bounded text is refused before it is read
    assert r.request("POST", "/v1/speak", raw=b"x",
                     headers={"Content-Length": str(10 ** 8)})[0] == 413


def test_engine_failure_is_one_plain_500_and_the_next_call_still_runs(running, capfd):
    r = running(FakeEngine(fail=True))
    status, reply = r.speak()
    assert status == 500 and reply == {"error": "speech synthesis failed"}
    r.engine.fail = False
    assert r.speak()[0] == 200  # the gate was released
    assert "outcome=failed:RuntimeError" in capfd.readouterr().err


def test_oversize_or_garbage_engine_output_is_refused(running):
    r = running(FakeEngine(oversize=True))
    assert r.speak() == (413, {"error": "speech clip too large"})
    r.engine = FakeEngine(garbage=True)
    r.server.app.backend = r.engine
    status, reply = r.speak()
    assert status == 500 and reply == {"error": "speech synthesis failed"}
    assert r.speak() == r.speak()  # still serving afterwards


# ---------------------------------------------------------------------- gate
def test_one_at_a_time_a_short_queue_then_busy():
    slow = FakeEngine(delay_s=0.4)
    r = Running(slow, queue=1, queue_wait_s=5.0)
    results = []
    try:
        def go():
            results.append(r.speak())

        threads = [threading.Thread(target=go) for _ in range(3)]
        for t in threads:
            t.start()
            time.sleep(0.1)  # 1st runs, 2nd waits, 3rd finds the queue full
        for t in threads:
            t.join(timeout=10)
        ok = [x for x in results if x[0] == 200]
        busy = [x for x in results if x[0] == 503]
        assert len(ok) == 2 and len(busy) == 1
        assert busy[0][1] == {"error": "engine busy"}
        assert slow.calls and all(c == WORDS for c in slow.calls)
    finally:
        r.close()


# ------------------------------------------------------------------ settings
def test_it_refuses_to_listen_anywhere_but_loopback():
    with pytest.raises(tts.ConfigError):
        tts.Settings.from_env({"BALM_TTS_HOST": "0.0.0.0"})
    with pytest.raises(tts.ConfigError):
        tts.Settings.from_env({"BALM_TTS_VOICE": "English please"})
    assert tts.Settings.from_env({"BALM_TTS_HOST": "127.0.0.1"}).voice == "en"


# ------------------------------------------------------------- real eSpeak NG
ESPEAK = os.environ.get("BALM_TTS_BIN") or shutil.which("espeak-ng") or "/opt/homebrew/bin/espeak-ng"


def test_prompt_does_not_appear_in_process_arguments(monkeypatch):
    engine = tts.EspeakNgBackend(dataclasses.replace(tts.Settings(), bin=ESPEAK))
    def check(args, **kw):
        assert WORDS not in args
        assert kw['input']==WORDS.encode('utf-8') and '--stdin' in args
        raise subprocess.TimeoutExpired(args,1)
    monkeypatch.setattr(subprocess, 'run', check)
    with pytest.raises(RuntimeError, match='longer'):
        engine.speak(WORDS)


@pytest.mark.skipif(not (os.access(ESPEAK, os.X_OK) and os.path.exists(ESPEAK)),
                    reason="no eSpeak NG program on this machine")
def test_the_real_espeak_ng_speaks_on_this_machine():
    """The real program, real subprocess, no mock: stock English on CPU."""
    settings = dataclasses.replace(tts.Settings(), port=0, bin=ESPEAK)
    engine = tts.EspeakNgBackend(settings)
    engine.check()  # raises NotUsable with plain words if anything is missing
    r = Running(engine)
    try:
        started = time.monotonic()
        status, reply = r.speak(WORDS)
        took = time.monotonic() - started
        assert status == 200 and "error" not in reply, reply
        got = ov._tts_audio(reply)
        assert got is not None and got[1] == "audio/wav"
        audio = base64.b64decode(got[0])
        with wave.open(io.BytesIO(audio), "rb") as w:
            assert w.getnchannels() == 1 and w.getsampwidth() == 2
            assert w.getframerate() >= 8000
            seconds = w.getnframes() / w.getframerate()
        assert 0.5 < seconds < 30.0 and took < 15.0
        print(f"\nreal espeak-ng: {seconds:.2f}s of audio in {took * 1000:.0f} ms")
    finally:
        r.close()
