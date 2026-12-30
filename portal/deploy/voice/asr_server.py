#!/usr/bin/env python3
"""BALM speech-to-text adapter: one small loopback service in front of a local
speech model, for the microphones on BALM's onboarding and Interview pages.

It speaks exactly the contract balm/core/onboard_voice.py sends and reads:

  GET  /health         -> 200 {"ok": true, "backend": ..., "model": ...}
  POST /v1/transcribe  {"audio_b64": <16-bit mono PCM WAV, base64>,
                        "mime": "audio/wav", "sample_rate": 16000,
                        "language": "en"}
                       -> 200 {"text": "..."}
                       -> 200 {"busy": true}   one clip is being worked on and
                                               the short queue is full: BALM
                                               tells the person to try again
                       -> 400 / 413 {"error": "..."}  not a WAV within limits

Rules this file keeps (pinned by tests/core/test_onboard_asr_server.py):
  * Loopback only. It refuses to start on any other address and refuses a
    request that does not come from this machine.
  * Standard library only, plus the speech runtime that is installed. The
    runtime is imported (or its program started) when the service starts,
    never at import of this file.
  * Audio stays in memory. Nothing here writes a clip to disk, in any
    setting: faster-whisper is handed the samples, whisper.cpp reads the WAV
    from standard input. (Keeping a clip is BALM's own, encrypted, opt-in
    feature: BALM_ONBOARD_RETAIN_AUDIO. This service has no part in it.)
  * No transcript text in any log line. A request logs its outcome, the clip
    length and the time taken.
  * One transcription at a time. A few more may wait; beyond that the answer
    is {"busy": true} at once.
  * Only a 16-bit mono PCM WAV, 8 to 48 kHz, within the length limit. Anything
    else is refused before the model sees it.

Runtimes (BALM_ASR_BACKEND = auto | faster_whisper | whisper_cpp):
  faster_whisper  the primary one. Model folder: <BALM_ASR_MODEL_DIR>/<BALM_ASR_MODEL>/
                  holding model.bin, config.json, tokenizer.json and a
                  vocabulary file. CPU, compute type int8 unless set.
  whisper_cpp     the whisper.cpp command-line program. Model file:
                  <BALM_ASR_MODEL_DIR>/ggml-<BALM_ASR_MODEL>.bin. The program
                  must accept audio on standard input ("-f -").
"auto" takes the first that is usable, in that order. At start (and with
--check) the service says in plain words what it found and what is missing.

Settings (environment; see deploy/README-DEPLOY.md "Speech to text"):
  BALM_ASR_HOST=127.0.0.1  BALM_ASR_PORT=8711  BALM_ASR_BACKEND=auto
  BALM_ASR_MODEL_DIR=/opt/balm-asr/models  BALM_ASR_MODEL=base.en
  BALM_ASR_COMPUTE_TYPE=int8  BALM_ASR_THREADS=<cpus, at most 4>
  BALM_ASR_LANGUAGE=en  BALM_ASR_MAX_SECONDS=30  BALM_ASR_QUEUE=2
  BALM_ASR_QUEUE_WAIT_S=8  BALM_ASR_TIMEOUT_S=20  BALM_ASR_WHISPER_CPP_BIN=
"""
from __future__ import annotations

import argparse
import array
import base64
import binascii
import io
import ipaddress
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import wave
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

TARGET_RATE = 16000
RATE_MIN, RATE_MAX = 8000, 48000
MAX_SECONDS_CAP = 60.0
BACKENDS = ("faster_whisper", "whisper_cpp")
FW_MODEL_FILES = ("model.bin", "config.json", "tokenizer.json")
FW_VOCAB_FILES = ("vocabulary.txt", "vocabulary.json")
CPP_NAMES = ("whisper-cli", "whisper-cpp", "main")
LANG_RE = re.compile(r"[a-z]{2,3}")
MODEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
NOISE_RE = re.compile(r"\[[^\]\n]{0,40}\]|\([^)\n]{0,40}\)")  # [BLANK_AUDIO], (silence)


class ConfigError(Exception):
    """A setting that cannot be used. The message is plain words."""


class NotUsable(Exception):
    """A runtime that is not there, with the plain reason."""


class BadAudio(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# ------------------------------------------------------------------ settings
def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _number(env: dict, name: str, default: float, lo: float, hi: float, whole: bool = False):
    raw = env.get(name, "")
    if raw == "":
        return int(default) if whole else default
    try:
        value = int(raw) if whole else float(raw)
    except ValueError:
        raise ConfigError(f"{name} must be a number, got {raw!r}") from None
    if not lo <= value <= hi:
        raise ConfigError(f"{name} must be between {lo:g} and {hi:g}, got {raw!r}")
    return value


@dataclass(frozen=True)
class Settings:
    host: str = "127.0.0.1"
    port: int = 8711
    backend: str = "auto"
    model_dir: str = "/opt/balm-asr/models"
    model: str = "base.en"
    compute_type: str = "int8"
    threads: int = 4
    language: str = "en"
    max_seconds: float = 30.0
    queue: int = 2
    queue_wait_s: float = 8.0
    timeout_s: float = 20.0
    whisper_cpp_bin: str = ""

    @classmethod
    def from_env(cls, env=None) -> "Settings":
        env = dict(os.environ if env is None else env)
        host = env.get("BALM_ASR_HOST", "") or "127.0.0.1"
        if not is_loopback(host):
            raise ConfigError(
                f"BALM_ASR_HOST={host!r} is not a loopback address. This service only "
                "listens on this machine (127.0.0.1, ::1 or localhost).")
        backend = (env.get("BALM_ASR_BACKEND", "") or "auto").strip().lower()
        if backend not in ("auto", *BACKENDS):
            raise ConfigError("BALM_ASR_BACKEND must be auto, faster_whisper or whisper_cpp, "
                              f"got {backend!r}")
        model = env.get("BALM_ASR_MODEL", "") or "base.en"
        if not MODEL_RE.fullmatch(model):
            raise ConfigError("BALM_ASR_MODEL must be a plain model name such as base.en "
                              "(letters, digits, dot, dash, underscore)")
        language = (env.get("BALM_ASR_LANGUAGE", "") or "en").strip().lower()
        if not LANG_RE.fullmatch(language):
            raise ConfigError("BALM_ASR_LANGUAGE must be a language code such as en")
        compute = env.get("BALM_ASR_COMPUTE_TYPE", "") or "int8"
        if not re.fullmatch(r"[a-z0-9_]{1,24}", compute):
            raise ConfigError("BALM_ASR_COMPUTE_TYPE must be a CTranslate2 compute type such as int8")
        return cls(
            host=host,
            port=_number(env, "BALM_ASR_PORT", 8711, 1, 65535, whole=True),
            backend=backend,
            model_dir=env.get("BALM_ASR_MODEL_DIR", "") or "/opt/balm-asr/models",
            model=model,
            compute_type=compute,
            threads=_number(env, "BALM_ASR_THREADS", min(4, os.cpu_count() or 1), 1, 64, whole=True),
            language=language,
            max_seconds=_number(env, "BALM_ASR_MAX_SECONDS", 30.0, 1.0, MAX_SECONDS_CAP),
            queue=_number(env, "BALM_ASR_QUEUE", 2, 0, 16, whole=True),
            queue_wait_s=_number(env, "BALM_ASR_QUEUE_WAIT_S", 8.0, 0.0, 60.0),
            timeout_s=_number(env, "BALM_ASR_TIMEOUT_S", 20.0, 1.0, 120.0),
            whisper_cpp_bin=env.get("BALM_ASR_WHISPER_CPP_BIN", "") or "",
        )

    @property
    def max_body(self) -> int:
        """The largest request body that could hold a clip within the limit
        (48 kHz, 16-bit, base64, plus the JSON around it)."""
        return int((self.max_seconds + 1) * RATE_MAX * 2 * 4 / 3) + 4096


# --------------------------------------------------------------------- audio
@dataclass
class Clip:
    samples: array.array   # signed 16-bit, mono, at TARGET_RATE
    seconds: float


def to_16k(samples: array.array, rate: int) -> array.array:
    """Linear resampling to 16 kHz. BALM's page records at 16 kHz already, so
    this only runs for another client; it is plain, not studio grade."""
    if rate == TARGET_RATE or not samples:
        return samples
    n_out = int(len(samples) * TARGET_RATE / rate)
    out = array.array("h", bytes(2 * n_out))
    step = rate / TARGET_RATE
    last = len(samples) - 1
    for i in range(n_out):
        pos = i * step
        j = int(pos)
        a = samples[j]
        b = samples[j + 1] if j < last else a
        out[i] = int(a + (b - a) * (pos - j))
    return out


def read_clip(body: dict, max_seconds: float) -> Clip:
    """The request's audio as 16 kHz samples, or BadAudio with a plain reason."""
    b64 = body.get("audio_b64")
    if not isinstance(b64, str) or not b64:
        raise BadAudio("audio_b64 must be a base64 string")
    mime = body.get("mime", "audio/wav")
    if mime not in ("audio/wav", "audio/x-wav", "audio/wave"):
        raise BadAudio("only audio/wav is accepted")
    try:
        data = base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError):
        raise BadAudio("audio_b64 is not valid base64") from None
    message = "audio must be a 16-bit mono PCM WAV clip"
    if len(data) < 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise BadAudio(message)
    try:
        with wave.open(io.BytesIO(data), "rb") as w:
            channels, width, rate = w.getnchannels(), w.getsampwidth(), w.getframerate()
            compression = w.getcomptype()
            frames = min(w.getnframes(), max(0, (len(data) - 44) // 2))
            pcm = w.readframes(frames)
    except (wave.Error, EOFError, ValueError, OverflowError):
        raise BadAudio(message) from None
    if channels != 1 or width != 2 or compression != "NONE" or not RATE_MIN <= rate <= RATE_MAX:
        raise BadAudio(message)
    declared = body.get("sample_rate")
    if declared is not None and (isinstance(declared, bool) or declared != rate):
        raise BadAudio("sample_rate does not match the WAV header")
    seconds = (len(pcm) // 2) / float(rate)
    if seconds > max_seconds + 0.5:
        raise BadAudio(f"audio clip too long (max {max_seconds:g} seconds)", 413)
    samples = array.array("h")
    samples.frombytes(pcm[: len(pcm) // 2 * 2])
    if sys.byteorder == "big":
        samples.byteswap()
    return Clip(to_16k(samples, rate), seconds)


def wav_bytes(samples: array.array) -> bytes:
    """A 16 kHz mono WAV in memory (what whisper.cpp reads on standard input)."""
    out = io.BytesIO()
    pcm = array.array("h", samples)
    if sys.byteorder == "big":
        pcm.byteswap()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(TARGET_RATE)
        w.writeframes(pcm.tobytes())
    return out.getvalue()


def tidy(text: str) -> str:
    """One line of words: engine markers such as [BLANK_AUDIO] dropped."""
    return re.sub(r"\s+", " ", NOISE_RE.sub(" ", text)).strip()


# ------------------------------------------------------------------ backends
class FakeBackend:
    """For tests only: says a fixed thing. Never chosen by settings."""

    name = "fake"

    def __init__(self, text: str = "synthetic words", delay_s: float = 0.0, fail: bool = False):
        self.text, self.delay_s, self.fail = text, delay_s, fail
        self.calls: list[tuple[int, str]] = []
        self.model = "fake"

    def load(self) -> None:
        return None

    def transcribe(self, samples: array.array, language: str) -> str:
        self.calls.append((len(samples), language))
        if self.delay_s:
            time.sleep(self.delay_s)
        if self.fail:
            raise RuntimeError("synthetic backend failure")
        return self.text


class FasterWhisperBackend:
    """faster-whisper (CTranslate2) on the CPU. Samples go in as an array in
    memory; no file is written and nothing is fetched from the network."""

    name = "faster_whisper"

    def __init__(self, settings: Settings):
        self.settings = settings
        self.model = settings.model
        self.path = Path(settings.model_dir) / settings.model
        self._model = None
        self._np = None

    def check(self) -> None:
        missing = [n for n in FW_MODEL_FILES if not (self.path / n).is_file()]
        if not any((self.path / n).is_file() for n in FW_VOCAB_FILES):
            missing.append("vocabulary.txt (or vocabulary.json)")
        if missing:
            raise NotUsable(f"model folder {self.path} is missing: {', '.join(missing)}")
        try:
            import faster_whisper  # noqa: F401
            import numpy  # noqa: F401
        except ImportError as e:
            raise NotUsable(f"the Python that runs this service ({sys.executable}) cannot "
                            f"import it: {e}") from None

    def load(self) -> None:
        self.check()
        os.environ.setdefault("HF_HUB_OFFLINE", "1")  # a folder on disk; never a download
        import numpy
        from faster_whisper import WhisperModel

        self._np = numpy
        self._model = WhisperModel(str(self.path), device="cpu",
                                   compute_type=self.settings.compute_type,
                                   cpu_threads=self.settings.threads)

    def transcribe(self, samples: array.array, language: str) -> str:
        np = self._np
        audio = np.frombuffer(samples.tobytes(), dtype=np.int16).astype(np.float32) / 32768.0
        segments, _info = self._model.transcribe(
            audio, language=language, beam_size=5, vad_filter=False,
            condition_on_previous_text=False, without_timestamps=True)
        return " ".join(str(segment.text).strip() for segment in segments)


class WhisperCppBackend:
    """The whisper.cpp command-line program. The clip is a 16 kHz WAV written
    to the program's standard input; no file is made."""

    name = "whisper_cpp"

    def __init__(self, settings: Settings):
        self.settings = settings
        self.model = settings.model
        self.model_file = Path(settings.model_dir) / f"ggml-{settings.model}.bin"
        self.program = ""

    def find_program(self) -> str:
        wanted = self.settings.whisper_cpp_bin
        if wanted:
            found = shutil.which(wanted) or (wanted if os.access(wanted, os.X_OK) else "")
            if not found:
                raise NotUsable(f"BALM_ASR_WHISPER_CPP_BIN={wanted!r} is not a program that can be run")
            return found
        for name in CPP_NAMES:
            found = shutil.which(name)
            if found:
                return found
        raise NotUsable("no whisper.cpp program found (looked for "
                        f"{', '.join(CPP_NAMES)} on PATH; set BALM_ASR_WHISPER_CPP_BIN)")

    def check(self) -> None:
        self.program = self.find_program()
        if not self.model_file.is_file():
            raise NotUsable(f"model file {self.model_file} is missing")

    def load(self) -> None:
        self.check()

    def transcribe(self, samples: array.array, language: str) -> str:
        done = subprocess.run(
            [self.program, "-m", str(self.model_file), "-f", "-", "-l", language,
             "-t", str(self.settings.threads), "-nt", "-np"],
            input=wav_bytes(samples), capture_output=True, timeout=self.settings.timeout_s,
            check=False)
        if done.returncode != 0:
            raise RuntimeError(
                f"whisper.cpp exited {done.returncode}. If this is the first clip, this build "
                "may not read audio from standard input (-f -): use a newer build, or faster-whisper")
        return done.stdout.decode("utf-8", "replace")


def describe_backends(settings: Settings) -> list[tuple[str, object | None, str]]:
    """[(name, backend or None, plain words)] for every runtime, in order."""
    rows = []
    for name, cls in (("faster_whisper", FasterWhisperBackend), ("whisper_cpp", WhisperCppBackend)):
        backend = cls(settings)
        try:
            backend.check()
            where = backend.path if name == "faster_whisper" else f"{backend.program} with {backend.model_file}"
            rows.append((name, backend, f"usable ({where})"))
        except NotUsable as e:
            rows.append((name, None, f"not usable: {e}"))
    return rows


def pick_backend(settings: Settings):
    """The runtime to use, or NotUsable listing what is missing for each."""
    rows = describe_backends(settings)
    wanted = BACKENDS if settings.backend == "auto" else (settings.backend,)
    for name, backend, _words in rows:
        if name in wanted and backend is not None:
            return backend
    lines = [f"  {name}: {words}" for name, _b, words in rows if name in wanted]
    raise NotUsable("no speech runtime can be used on this machine.\n" + "\n".join(lines))


# --------------------------------------------------------------------- queue
class Gate:
    """One transcription at a time; at most `waiting` more may wait, each for
    at most `wait_s` seconds. Everyone else is told "busy" at once."""

    def __init__(self, waiting: int, wait_s: float):
        self.waiting, self.wait_s = waiting, wait_s
        self._lock = threading.Lock()
        self._count = threading.Lock()
        self._inside = 0

    def enter(self) -> bool:
        with self._count:
            if self._inside >= 1 + self.waiting:
                return False
            self._inside += 1
        if self._lock.acquire(timeout=self.wait_s):
            return True
        with self._count:
            self._inside -= 1
        return False

    def leave(self) -> None:
        self._lock.release()
        with self._count:
            self._inside -= 1

    @property
    def busy(self) -> bool:
        return self._lock.locked()


# -------------------------------------------------------------------- server
def log(line: str) -> None:
    print(f"balm-asr: {line}", file=sys.stderr, flush=True)


class Handler(BaseHTTPRequestHandler):
    server_version = "balm-asr"
    sys_version = ""

    def log_message(self, format, *args):  # noqa: A002 - the base class's name
        return None  # request lines are logged by _done(), without any text

    def _send(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _local(self) -> bool:
        if is_loopback(self.client_address[0].split("%")[0]):
            return True
        self._send(403, {"error": "this service answers this machine only"})
        return False

    def do_GET(self):  # noqa: N802 - http.server's name
        if not self._local():
            return
        if self.path.split("?", 1)[0] != "/health":
            self._send(404, {"error": "not found"})
            return
        app = self.server.app
        self._send(200, {"ok": True, "backend": app.backend.name, "model": app.backend.model,
                         "busy": app.gate.busy})

    def do_POST(self):  # noqa: N802
        if not self._local():
            return
        if self.path.split("?", 1)[0] != "/v1/transcribe":
            self._send(404, {"error": "not found"})
            return
        app = self.server.app
        started = time.monotonic()
        try:
            length = int(self.headers.get("Content-Length") or "")
        except ValueError:
            self._send(411, {"error": "Content-Length is required"})
            return
        if length > app.settings.max_body:
            self._send(413, {"error": f"audio clip too long (max {app.settings.max_seconds:g} seconds)"})
            app.done("too_large", 0.0, started)
            return
        try:
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError("not an object")
        except (ValueError, UnicodeDecodeError):
            self._send(400, {"error": "the request must be a JSON object"})
            app.done("bad_request", 0.0, started)
            return
        language = body.get("language", app.settings.language)
        if not isinstance(language, str) or not LANG_RE.fullmatch(language):
            self._send(400, {"error": "language must be a code such as en"})
            app.done("bad_request", 0.0, started)
            return
        try:
            clip = read_clip(body, app.settings.max_seconds)
        except BadAudio as e:
            self._send(e.status, {"error": str(e)})
            app.done("too_large" if e.status == 413 else "bad_audio", 0.0, started)
            return
        del body
        if not clip.samples:
            self._send(200, {"text": ""})
            app.done("empty", clip.seconds, started)
            return
        if not app.gate.enter():
            self._send(200, {"busy": True})
            app.done("busy", clip.seconds, started)
            return
        try:
            text = tidy(app.backend.transcribe(clip.samples, language))
        except Exception as e:  # noqa: BLE001 - any runtime failure is one plain 500
            self._send(500, {"error": "transcription failed"})
            app.done(f"failed:{type(e).__name__}", clip.seconds, started)
            return
        finally:
            app.gate.leave()
        self._send(200, {"text": text})
        app.done("ok" if text else "no_words", clip.seconds, started)


@dataclass
class App:
    settings: Settings
    backend: object
    gate: Gate

    def done(self, outcome: str, seconds: float, started: float) -> None:
        log(f"transcribe outcome={outcome} audio_ms={int(seconds * 1000)} "
            f"took_ms={int((time.monotonic() - started) * 1000)}")


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class Server6(Server):
    address_family = socket.AF_INET6


def make_server(settings: Settings, backend) -> Server:
    """A server bound to the loopback address in `settings` (not yet serving)."""
    if not is_loopback(settings.host):
        raise ConfigError("this service only listens on this machine")
    cls = Server6 if ":" in settings.host else Server
    server = cls((settings.host, settings.port), Handler)
    server.app = App(settings, backend, Gate(settings.queue, settings.queue_wait_s))
    return server


def warm_up(backend, language: str) -> float:
    """One second of silence through the model, so the first real clip is not
    the one that pays for loading. Returns the seconds it took."""
    started = time.monotonic()
    backend.transcribe(array.array("h", bytes(2 * TARGET_RATE)), language)
    return time.monotonic() - started


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="BALM speech-to-text adapter (loopback only)")
    parser.add_argument("--check", action="store_true",
                        help="say which runtimes and models are usable, then exit")
    args = parser.parse_args(argv)
    try:
        settings = Settings.from_env()
    except ConfigError as e:
        log(f"cannot start: {e}")
        return 2
    for name, _backend, words in describe_backends(settings):
        log(f"{name}: {words}")
    try:
        backend = pick_backend(settings)
    except NotUsable as e:
        log(f"cannot start: {e}")
        return 2
    if args.check:
        log(f"would use {backend.name} with model {settings.model}")
        return 0
    try:
        backend.load()
        took = warm_up(backend, settings.language)
    except Exception as e:  # noqa: BLE001 - say it plainly and stop
        log(f"cannot start: {backend.name} did not load or run: {type(e).__name__}: {e}")
        return 2
    log(f"{backend.name} ready (model {settings.model}, warm-up {took:.1f} s)")
    try:
        server = make_server(settings, backend)
    except OSError as e:
        log(f"cannot start: {settings.host}:{settings.port} is not free ({e})")
        return 2
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=server.shutdown, daemon=True).start())
    log(f"listening on http://{settings.host}:{settings.port} (this machine only); "
        f"clips up to {settings.max_seconds:g} s, one at a time, {settings.queue} may wait")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
