"""The speech-to-text adapter (deploy/voice/asr_server.py), with fake runtimes.

No model, no speech program and no network beyond 127.0.0.1 on a port the
test owns. The contract is checked from both ends: the request body is built
by balm.core.onboard_voice and the reply is read by it, and one test runs the
real BALM route against the adapter through the real egress choke point.
Synthetic audio and synthetic words only.
"""
from __future__ import annotations

import array
import ast
import base64
import dataclasses
import http.client
import importlib.util
import io
import json
import os
import struct
import sys
import threading
import time
import types
import wave
from pathlib import Path

import pytest

from balm.core import onboard_voice as ov

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "deploy/voice/asr_server.py"
WORDS = "kingfisher9026 twice a day"
WAV_MARKER = b"ASRADAPTERMARKER51C2"


def load_module():
    spec = importlib.util.spec_from_file_location("balm_asr_server_under_test", SOURCE)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


asr = load_module()


def wav(seconds=1.0, rate=16000, channels=1, width=2, marker=WAV_MARKER) -> bytes:
    n = int(seconds * rate)
    body = (marker + bytes(max(0, n * width * channels - len(marker))))[: n * width * channels]
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(width)
        w.setframerate(rate)
        w.writeframes(body)
    return out.getvalue()


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


class Running:
    def __init__(self, backend, **settings):
        self.settings = dataclasses.replace(asr.Settings(), port=0, **settings)
        self.backend = backend
        self.server = asr.make_server(self.settings, backend)
        self.port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def request(self, method, path, body=None, raw=None, headers=None):
        con = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        con.request(method, path, body=data, headers=headers or {})
        r = con.getresponse()
        text = r.read()
        con.close()
        try:
            return r.status, json.loads(text)
        except ValueError:
            return r.status, text

    def transcribe(self, clip=None, **over):
        body = ov._asr_body(clip if clip is not None else wav(), 16000)
        body.update(over)
        return self.request("POST", "/v1/transcribe", body)

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


@pytest.fixture
def running(request):
    made = []

    def start(backend=None, **settings):
        r = Running(backend if backend is not None else asr.FakeBackend(WORDS), **settings)
        made.append(r)
        return r

    yield start
    for r in made:
        r.close()


# ------------------------------------------------------------------ contract
def test_it_answers_exactly_the_contract_the_relay_sends_and_reads(running, capfd):
    r = running()
    status, health = r.request("GET", "/health")
    assert status == 200 and health == {"ok": True, "backend": "fake", "model": "fake", "busy": False}
    # the body the relay builds, the reply the relay reads
    status, reply = r.transcribe()
    assert status == 200 and reply == {"text": WORDS}
    assert ov._asr_text(reply) == ("ok", WORDS)
    assert r.backend.calls == [(16000, "en")]  # one second at 16 kHz, in memory
    # an engine marker is not words; silence is the relay's "unclear", not an error
    r.backend.text = " [BLANK_AUDIO] (silence) "
    status, reply = r.transcribe()
    assert status == 200 and reply == {"text": ""} and ov._asr_text(reply) == ("unclear", "")
    # no transcript text in any log line; what is logged is outcome and timing
    _out, err = capfd.readouterr()
    assert WORDS not in err and "kingfisher" not in err
    lines = [line for line in err.splitlines() if "transcribe" in line]
    assert len(lines) == 2 and "outcome=ok" in lines[0] and "audio_ms=1000" in lines[0]
    assert "outcome=no_words" in lines[1]


def test_the_real_route_reaches_the_adapter_through_the_egress_choke_point(running, monkeypatch):
    """BALM's own /api/onboard/transcribe, real HTTP to the adapter on loopback."""
    from balm import testing
    from balm.testing import make_harness

    r = running()
    settings_class = testing.Settings

    def configured(**kwargs):
        settings = settings_class(**kwargs)
        return dataclasses.replace(settings, asr_base=r.base,
                                   ai_allowlist=tuple(settings.ai_allowlist) + (f"127.0.0.1:{r.port}",))

    monkeypatch.setattr(testing, "Settings", configured)
    ov._reset_caches()
    h = make_harness()
    try:
        member = h.login("member")
        cap = member.get("/api/onboard/voice").json()["data"]
        assert cap["asr"] == {"available": True, "reason": None} and cap["cloud"] is False
        got = member.post("/api/onboard/transcribe", json={"audio_b64": b64(wav(1.5)), "sample_rate": 16000})
        assert got.status_code == 200, got.text
        assert got.json()["data"] == {"outcome": "ok", "text": WORDS, "kept": False}
        assert r.backend.calls == [(24000, "en")]
        # a full queue is "try again", and the engine is still offered afterwards
        r.server.app.gate = asr.Gate(0, 0.0)
        assert r.server.app.gate.enter() is True  # someone else is being transcribed
        busy = member.post("/api/onboard/transcribe", json={"audio_b64": b64(wav(1.0))})
        assert busy.status_code == 503 and busy.json()["error"]["message"] == "voice_unavailable:engine_busy"
        r.server.app.gate.leave()
        assert member.get("/api/onboard/voice").json()["data"]["asr"]["available"] is True
        assert member.post("/api/onboard/transcribe", json={"audio_b64": b64(wav(1.0))}).status_code == 200
    finally:
        h.close()
        ov._reset_caches()


@pytest.mark.parametrize("body,status", [
    ({}, 400), ({"audio_b64": 7}, 400), ({"audio_b64": "not base64 !!"}, 400),
    ({"audio_b64": b64(b"plain bytes, not a recording at all" * 3)}, 400),
    ({"audio_b64": b64(wav(channels=2))}, 400), ({"audio_b64": b64(wav(width=1))}, 400),
    ({"audio_b64": b64(wav(rate=4000))}, 400), ({"audio_b64": b64(wav(rate=96000, seconds=0.2))}, 400),
    ({"audio_b64": b64(wav()), "mime": "audio/webm"}, 400),
    ({"audio_b64": b64(wav()), "sample_rate": 8000}, 400),
    ({"audio_b64": b64(wav()), "language": "English please"}, 400),
    ({"audio_b64": b64(wav(seconds=31))}, 413),
])
def test_only_a_wav_within_the_limits_reaches_the_model(running, body, status):
    r = running()
    got, reply = r.request("POST", "/v1/transcribe", body)
    assert got == status and "error" in reply
    assert r.backend.calls == []


def test_other_requests_are_refused_plainly(running):
    r = running(max_seconds=2.0)
    assert r.request("GET", "/v1/transcribe")[0] == 404
    assert r.request("POST", "/health", {})[0] == 404
    assert r.request("POST", "/v1/transcribe", raw=b"[1, 2]")[0] == 400
    assert r.request("POST", "/v1/transcribe", raw=b"{not json")[0] == 400
    # a body that could not be a clip within the limit is refused before it is read
    assert r.request("POST", "/v1/transcribe", raw=b"x", headers={"Content-Length": str(10 ** 8)})[0] == 413
    assert r.transcribe(wav(seconds=3))[0] == 413
    # no samples at all: no words, and the model is not woken for it
    assert r.transcribe(wav(seconds=0)) == (200, {"text": ""})
    assert r.backend.calls == []


def test_a_failing_runtime_is_one_plain_500_and_the_next_clip_still_runs(running, capfd):
    r = running(asr.FakeBackend(WORDS, fail=True))
    status, reply = r.transcribe()
    assert status == 500 and reply == {"error": "transcription failed"}
    r.backend.fail = False
    assert r.transcribe() == (200, {"text": WORDS})  # the gate was released
    assert "outcome=failed:RuntimeError" in capfd.readouterr().err


# ---------------------------------------------------------------------- queue
def test_one_at_a_time_a_short_queue_then_busy(running):
    slow = asr.FakeBackend(WORDS, delay_s=0.6)
    r = running(slow, queue=1, queue_wait_s=5.0)
    results = []

    def go():
        results.append(r.transcribe())

    threads = [threading.Thread(target=go) for _ in range(3)]
    for t in threads:
        t.start()
        time.sleep(0.1)  # 1st runs, 2nd waits, 3rd finds the queue full
    for t in threads:
        t.join(timeout=10)
    assert sorted(json.dumps(x[1], sort_keys=True) for x in results) == sorted(
        [json.dumps({"busy": True}), json.dumps({"text": WORDS}), json.dumps({"text": WORDS})])
    assert all(status == 200 for status, _ in results)
    assert len(slow.calls) == 2  # the busy one never reached the model


def test_gate_counts_runner_and_waiters_and_gives_up_after_the_wait():
    gate = asr.Gate(1, 0.05)
    assert gate.enter() is True and gate.busy is True
    assert gate.enter() is False  # waited 0.05 s for the runner, then gave up
    gate.leave()
    assert gate.busy is False and gate.enter() is True
    gate.leave()
    none_wait = asr.Gate(0, 5.0)
    assert none_wait.enter() is True
    started = time.monotonic()
    assert none_wait.enter() is False and time.monotonic() - started < 1.0  # at once, no wait
    none_wait.leave()


# ------------------------------------------------------------------- settings
def test_it_listens_on_this_machine_only():
    for host in ("0.0.0.0", "runtime.internal", "example.test", "::", ""):
        if host == "":
            assert asr.Settings.from_env({"BALM_ASR_HOST": ""}).host == "127.0.0.1"
            continue
        with pytest.raises(asr.ConfigError, match="loopback"):
            asr.Settings.from_env({"BALM_ASR_HOST": host})
        with pytest.raises(asr.ConfigError):
            asr.make_server(dataclasses.replace(asr.Settings(), host=host, port=0), asr.FakeBackend())
    for host in ("127.0.0.1", "localhost", "::1", "127.0.0.9"):
        assert asr.Settings.from_env({"BALM_ASR_HOST": host}).host == host
    assert asr.is_loopback("10.0.0.5") is False and asr.is_loopback("127.0.0.1") is True


def test_settings_defaults_and_plain_refusals():
    s = asr.Settings.from_env({})
    assert (s.host, s.port, s.backend, s.model_dir, s.model, s.compute_type, s.language) == (
        "127.0.0.1", 8711, "auto", "/opt/balm-asr/models", "base.en", "int8", "en")
    assert 1 <= s.threads <= 4 and s.max_seconds == 30.0 and s.queue == 2
    got = asr.Settings.from_env({"BALM_ASR_PORT": "8799", "BALM_ASR_MODEL": "small.en",
                                 "BALM_ASR_BACKEND": "whisper_cpp", "BALM_ASR_MAX_SECONDS": "45"})
    assert (got.port, got.model, got.backend, got.max_seconds) == (8799, "small.en", "whisper_cpp", 45.0)
    for bad in ({"BALM_ASR_PORT": "http"}, {"BALM_ASR_PORT": "70000"}, {"BALM_ASR_BACKEND": "cloud"},
                {"BALM_ASR_MODEL": "../../etc/passwd"}, {"BALM_ASR_MAX_SECONDS": "600"},
                {"BALM_ASR_LANGUAGE": "English"}, {"BALM_ASR_QUEUE": "-1"},
                {"BALM_ASR_COMPUTE_TYPE": "int8; rm"}):
        with pytest.raises(asr.ConfigError):
            asr.Settings.from_env(bad)


# ------------------------------------------------------------------- runtimes
def fw_model_dir(tmp_path, files=asr.FW_MODEL_FILES + ("vocabulary.txt",)):
    folder = tmp_path / "models" / "base.en"
    folder.mkdir(parents=True)
    for name in files:
        (folder / name).write_bytes(b"synthetic placeholder, not a model")
    return tmp_path / "models"


def test_faster_whisper_is_given_samples_in_memory_on_the_cpu_in_int8(tmp_path, monkeypatch):
    np = pytest.importorskip("numpy")
    seen = {}

    class WhisperModel:
        def __init__(self, path, **kw):
            seen["init"] = (path, kw)

        def transcribe(self, audio, **kw):
            seen["audio"], seen["kw"] = audio, kw
            return iter([types.SimpleNamespace(text=" " + WORDS + " "), types.SimpleNamespace(text="again")]), None

    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=WhisperModel))
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    settings = dataclasses.replace(asr.Settings(), model_dir=str(fw_model_dir(tmp_path)), threads=3)
    backend = asr.pick_backend(settings)
    assert backend.name == "faster_whisper"  # the primary runtime when both could be used
    backend.load()
    assert seen["init"] == (str(tmp_path / "models" / "base.en"),
                            {"device": "cpu", "compute_type": "int8", "cpu_threads": 3})
    assert os.environ["HF_HUB_OFFLINE"] == "1"  # a folder on disk, never a download
    samples = array.array("h", [0, 16384, -32768, 32767])
    text = backend.transcribe(samples, "en")
    assert text == WORDS + " again"
    assert seen["audio"].dtype == np.float32 and seen["audio"].tolist() == [0.0, 0.5, -1.0, 32767 / 32768]
    assert seen["kw"]["language"] == "en" and seen["kw"]["without_timestamps"] is True
    assert asr.warm_up(backend, "en") >= 0 and len(seen["audio"]) == 16000  # one second of silence


def test_faster_whisper_says_plainly_what_is_missing(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=object))
    partial = dataclasses.replace(asr.Settings(), backend="faster_whisper",
                                  model_dir=str(fw_model_dir(tmp_path, files=("config.json",))))
    with pytest.raises(asr.NotUsable) as missing:
        asr.pick_backend(partial)
    for name in ("model.bin", "tokenizer.json", "vocabulary.txt"):
        assert name in str(missing.value)
    assert "config.json" not in str(missing.value).split("missing:")[1]
    # the folder is whole but this Python cannot import the runtime
    whole = tmp_path / "second"
    whole.mkdir()
    settings = dataclasses.replace(asr.Settings(), backend="faster_whisper", model_dir=str(fw_model_dir(whole)))
    monkeypatch.setitem(sys.modules, "faster_whisper", None)
    with pytest.raises(asr.NotUsable, match="cannot import"):
        asr.pick_backend(settings)


def fake_program(tmp_path, reply=WORDS, code=0):
    """A stand-in for the whisper.cpp program: reads the WAV from standard
    input, records what it was given, prints a transcript."""
    seen = tmp_path / "seen.json"
    program = tmp_path / "whisper-cli"
    program.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        "data = sys.stdin.buffer.read()\n"
        f"open({str(seen)!r}, 'w').write(json.dumps({{'argv': sys.argv[1:], 'bytes': len(data), 'riff': data[:4].decode('latin-1'), 'rate': int.from_bytes(data[24:28], 'little')}}))\n"
        f"print('[BLANK_AUDIO]')\nprint({reply!r})\n"
        f"sys.exit({code})\n")
    program.chmod(0o755)
    return program, seen


def test_whisper_cpp_reads_the_clip_from_standard_input_and_no_file_is_made(tmp_path, monkeypatch):
    program, seen = fake_program(tmp_path)
    models = tmp_path / "models"
    models.mkdir()
    (models / "ggml-base.en.bin").write_bytes(b"synthetic placeholder, not a model")
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    monkeypatch.setenv("TMPDIR", str(work))
    monkeypatch.setitem(sys.modules, "faster_whisper", None)
    settings = dataclasses.replace(asr.Settings(), model_dir=str(models), whisper_cpp_bin=str(program),
                                   threads=2)
    backend = asr.pick_backend(settings)  # auto: faster-whisper is not there, so the program is used
    assert backend.name == "whisper_cpp"
    backend.load()
    clip = asr.read_clip({"audio_b64": b64(wav(seconds=0.5, rate=48000))}, 30.0)
    assert len(clip.samples) == 8000 and clip.seconds == 0.5  # resampled to 16 kHz in memory
    assert asr.tidy(backend.transcribe(clip.samples, "en")) == WORDS
    got = json.loads(seen.read_text())
    assert got["argv"] == ["-m", str(models / "ggml-base.en.bin"), "-f", "-", "-l", "en", "-t", "2", "-nt", "-np"]
    assert got["riff"] == "RIFF" and got["rate"] == 16000 and got["bytes"] == 44 + 2 * 8000
    assert list(work.iterdir()) == []  # the clip never touched the disk
    # a program that fails says so; the message names the standard-input need
    other = tmp_path / "failing"
    other.mkdir()
    failing, _ = fake_program(other, code=3)
    bad = asr.WhisperCppBackend(dataclasses.replace(settings, whisper_cpp_bin=str(failing)))
    bad.load()
    with pytest.raises(RuntimeError, match="standard input"):
        bad.transcribe(clip.samples, "en")
    assert list(work.iterdir()) == []


def test_with_no_runtime_it_says_what_is_missing_for_each_and_does_not_start(tmp_path, monkeypatch, capfd):
    monkeypatch.setitem(sys.modules, "faster_whisper", None)
    monkeypatch.setenv("PATH", str(tmp_path))
    for name in ("BALM_ASR_HOST", "BALM_ASR_PORT", "BALM_ASR_BACKEND", "BALM_ASR_WHISPER_CPP_BIN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("BALM_ASR_MODEL_DIR", str(tmp_path / "nothing-here"))
    assert asr.main(["--check"]) == 2
    assert asr.main([]) == 2
    err = capfd.readouterr().err
    assert "faster_whisper: not usable: model folder" in err and "model.bin" in err
    assert "whisper_cpp: not usable: no whisper.cpp program found" in err
    assert "cannot start: no speech runtime can be used on this machine" in err
    monkeypatch.setenv("BALM_ASR_HOST", "0.0.0.0")
    assert asr.main(["--check"]) == 2
    assert "not a loopback address" in capfd.readouterr().err


def test_check_reports_the_usable_runtime_without_serving(tmp_path, monkeypatch, capfd):
    program, _seen = fake_program(tmp_path)
    models = tmp_path / "models"
    models.mkdir()
    (models / "ggml-base.en.bin").write_bytes(b"placeholder")
    monkeypatch.setitem(sys.modules, "faster_whisper", None)
    for name, value in (("BALM_ASR_MODEL_DIR", str(models)), ("BALM_ASR_WHISPER_CPP_BIN", str(program)),
                        ("BALM_ASR_BACKEND", "auto"), ("BALM_ASR_HOST", "127.0.0.1")):
        monkeypatch.setenv(name, value)
    assert asr.main(["--check"]) == 0
    err = capfd.readouterr().err
    assert "whisper_cpp: usable" in err and "would use whisper_cpp with model base.en" in err


# ---------------------------------------------------------------------- audio
def test_resampling_and_wav_round_trip():
    tone = array.array("h", [int(10000 * ((i % 48) / 24 - 1)) for i in range(48000)])
    out = asr.to_16k(tone, 48000)
    assert len(out) == 16000 and max(out) <= 10000 and min(out) >= -10000
    assert asr.to_16k(tone, 16000) is tone
    up = asr.to_16k(array.array("h", [0, 1000]), 8000)
    assert list(up) == [0, 500, 1000, 1000]
    data = asr.wav_bytes(array.array("h", [1, -2, 3]))
    assert data[:4] == b"RIFF" and struct.unpack("<I", data[24:28])[0] == 16000
    with wave.open(io.BytesIO(data)) as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getnframes()) == (1, 2, 3)
    # a header that claims more frames than the data holds cannot inflate the clip
    lying = bytearray(wav(seconds=0.25))
    struct.pack_into("<I", lying, 40, 10 ** 9)
    assert asr.read_clip({"audio_b64": b64(bytes(lying))}, 30.0).seconds <= 0.26


def test_source_uses_only_the_standard_library_and_never_writes_audio():
    tree = ast.parse(SOURCE.read_text())
    top = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            top.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            top.add((node.module or "").split(".")[0])
    assert top <= set(sys.stdlib_module_names), top - set(sys.stdlib_module_names)
    code = SOURCE.read_text().split('"""', 2)[2]
    import re

    for forbidden in ("tempfile", "NamedTemporaryFile", "mkstemp", "write_bytes", "write_text",
                      "https://", "urllib", "requests", "create_connection"):
        assert forbidden not in code, forbidden
    assert re.findall(r"(?<![.\w])open\(", code) == []  # wave.open() on an in-memory buffer only
    assert code.count("http://") == 1  # only the "listening on" log line
    # the runtimes are imported inside the class that needs them, never at import
    assert "faster_whisper" not in top and "numpy" not in top


# ----------------------------------------------------------- unit + release
def test_unit_runs_the_adapter_shut_off_from_the_records_and_the_network():
    import configparser

    parsed = configparser.ConfigParser(interpolation=None, strict=False)
    parsed.read(ROOT / "deploy/systemd/balm-asr.service")
    service = parsed["Service"]
    assert service["ExecStart"] == "/opt/balm-asr/venv/bin/python /opt/balm/current/deploy/voice/asr_server.py"
    assert service["ExecStartPre"].endswith("deploy/voice/asr_server.py --check")
    # its own optional settings file; never the portal's (keys and paths live there)
    assert service["EnvironmentFile"] == "-/etc/balm/asr.env"
    assert "balm.env" not in (ROOT / "deploy/systemd/balm-asr.service").read_text().split("[Unit]")[1]
    # the records, the keys and the backups are not visible to the speech process at all
    for path in ("/var/lib/balm", "/etc/balm", "/var/backups/balm"):
        assert f"-{path}" in service["InaccessiblePaths"].split()
    # this machine only, in and out
    assert service["IPAddressDeny"] == "any" and service["IPAddressAllow"] == "localhost"
    assert service["LimitCORE"] == "0" and service["NoNewPrivileges"] == "yes"
    assert service["ProtectSystem"] == "strict" and service["PrivateTmp"] == "yes"
    assert service["CapabilityBoundingSet"] == "" and service["MemorySwapMax"] == "0"
    assert service["User"] == "balm" and service["UMask"] == "0077"
    # a missing runtime or model is said once (exit 2), not looped
    assert service["RestartPreventExitStatus"] == "2" and service["Restart"] == "on-failure"
    assert parsed["Install"]["WantedBy"] == "multi-user.target"


def test_the_adapter_the_unit_and_the_pages_ship_in_the_release():
    from deploy import release

    listed = [line for line in (ROOT / "deploy/release-paths.txt").read_text().splitlines()
              if line and not line.startswith("#")]
    for name in ("deploy/voice/asr_server.py", "deploy/systemd/balm-asr.service",
                 "static/shell/onboard_mic.js", "static/shell/onboard_mic_worklet.js",
                 "static/shell/onboard_steps.js", "static/shell/onboard.css"):
        assert listed.count(name) == 1, name
        assert release.allowed(name), name
        assert (ROOT / name).is_file(), name
    readme = (ROOT / "deploy/README-DEPLOY.md").read_text()
    section = readme.split("## Speech to text", 1)[1]
    # what the operator copies, where it goes, the settings, the unit and the one-line check
    for needle in ("pip download faster-whisper", "/opt/balm-asr/models/base.en", "model.bin", "tokenizer.json",
                   "--no-index --find-links /opt/balm-asr/wheels faster-whisper", "asr_server.py --check",
                   "systemctl enable --now balm-asr", "curl -fsS http://127.0.0.1:8711/health",
                   'BALM_ASR_BASE="http://127.0.0.1:8711"', "127.0.0.1:8711", "BALM_ONBOARD_RETAIN_AUDIO",
                   "BALM_ASR_MODEL", "BALM_ASR_QUEUE", "whisper.cpp", "Not verified"):
        assert needle in section, needle
    # every setting the adapter reads is in the README's table, and nothing else is claimed
    read = set(__import__("re").findall(r"BALM_ASR_[A-Z_]+", SOURCE.read_text()))
    assert read <= set(__import__("re").findall(r"BALM_ASR_[A-Z_]+", section)), read
