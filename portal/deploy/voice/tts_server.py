#!/usr/bin/env python3
"""BALM text-to-speech adapter: one small loopback service in front of a
local speech-synthesis program, for the spoken replies on BALM's onboarding
and Interview pages.

It speaks exactly the contract balm/core/onboard_voice.py sends and reads:

  GET  /health         -> 200 {"ok": true, "backend": ..., "voice": ...,
                               "busy": ...}
  POST /v1/speak       {"text": "...", "format": "wav"}
                       -> 200 {"audio_b64": <16-bit mono PCM WAV, base64>}
                       -> 400 / 413 {"error": "..."}  text outside limits
                       -> 503 {"error": "engine busy"}  queue full

Rules this file keeps (mirroring deploy/voice/asr_server.py):
  * Loopback only. It refuses to start on any other address and refuses a
    request that does not come from this machine.
  * Standard library only. The synthesis program (eSpeak NG by default) is
    found and started per request, never at import of this file, and never
    with a shell: text goes on standard input and never into process arguments.
  * Audio stays in memory. The program writes its WAV to standard output;
    nothing here writes a clip to disk, in any setting.
  * No spoken text in any log line. A request logs its outcome, the text
    length and the time taken.
  * One synthesis at a time. A few more may wait; beyond that the answer is
    a plain 503 and BALM falls back to showing the words.

Settings (environment; see deploy/README-DEPLOY.md "Text to speech"):
  BALM_TTS_HOST=127.0.0.1  BALM_TTS_PORT=8712  BALM_TTS_VOICE=en
  BALM_TTS_BIN=            (else espeak-ng on PATH, else /opt/homebrew/bin)
  BALM_TTS_MAX_CHARS=1000  BALM_TTS_TIMEOUT_S=15  BALM_TTS_QUEUE=2
  BALM_TTS_QUEUE_WAIT_S=8
"""
from __future__ import annotations

import argparse
import base64
import dataclasses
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
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# What balm.core.onboard_voice will accept back (MAX_TTS_BYTES) and send (its
# own text cap); the adapter keeps both ends inside the same bounds.
MAX_WAV_BYTES = 3_000_000
VOICE_RE = re.compile(r"[a-z]{2,3}(-[a-z0-9]+)*")


class ConfigError(Exception):
    """A setting that can not be used. The message is plain words."""


class NotUsable(Exception):
    """A program that is not there, with the plain reason."""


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


@dataclasses.dataclass(frozen=True)
class Settings:
    host: str = "127.0.0.1"
    port: int = 8712
    voice: str = "en"
    bin: str = ""
    max_chars: int = 1000
    timeout_s: float = 15.0
    queue: int = 2
    queue_wait_s: float = 8.0

    @classmethod
    def from_env(cls, env=None) -> "Settings":
        env = dict(os.environ if env is None else env)
        host = env.get("BALM_TTS_HOST", "") or "127.0.0.1"
        if not is_loopback(host):
            raise ConfigError(
                f"BALM_TTS_HOST={host!r} is not a loopback address. This service only "
                "listens on this machine (127.0.0.1, ::1 or localhost).")
        voice = (env.get("BALM_TTS_VOICE", "") or "en").strip().lower()
        if not VOICE_RE.fullmatch(voice):
            raise ConfigError("BALM_TTS_VOICE must be a plain voice name such as en")
        return cls(
            host=host,
            port=_number(env, "BALM_TTS_PORT", 8712, 1, 65535, whole=True),
            voice=voice,
            bin=env.get("BALM_TTS_BIN", "") or "",
            max_chars=_number(env, "BALM_TTS_MAX_CHARS", 1000, 1, 5000, whole=True),
            timeout_s=_number(env, "BALM_TTS_TIMEOUT_S", 15.0, 1.0, 60.0),
            queue=_number(env, "BALM_TTS_QUEUE", 2, 0, 16, whole=True),
            queue_wait_s=_number(env, "BALM_TTS_QUEUE_WAIT_S", 8.0, 0.0, 60.0),
        )

    @property
    def max_body(self) -> int:
        """The largest request body that could hold a bounded text (UTF-8 is
        at most four bytes per character, plus the JSON around it)."""
        return self.max_chars * 4 + 1024


# -------------------------------------------------------------------- engine
class EspeakNgBackend:
    """eSpeak NG on the CPU. Text goes to stdin (never process arguments); the WAV
    comes back on standard output. No file is written and nothing is fetched
    from the network."""

    name = "espeak_ng"

    def __init__(self, settings: Settings):
        self.settings = settings
        self.voice = settings.voice
        self.model = settings.voice  # what /health reports
        self.program = ""

    def find_program(self) -> str:
        wanted = self.settings.bin
        if wanted:
            found = shutil.which(wanted) or (wanted if os.access(wanted, os.X_OK) else "")
            if not found:
                raise NotUsable(f"BALM_TTS_BIN={wanted!r} is not a program that can be run")
            return found
        found = shutil.which("espeak-ng") or shutil.which("espeak")
        if found:
            return found
        fallback = "/opt/homebrew/bin/espeak-ng"
        if os.access(fallback, os.X_OK):
            return fallback
        raise NotUsable("no eSpeak NG program found (looked for espeak-ng and espeak "
                        "on PATH and at /opt/homebrew/bin/espeak-ng; set BALM_TTS_BIN)")

    def check(self) -> None:
        self.program = self.find_program()

    def speak(self, text: str) -> bytes:
        """The spoken text as a WAV in memory, or an exception in plain words."""
        self.check()
        try:
            done = subprocess.run(
                [self.program, "-v", self.voice, "--stdout", "--stdin"],
                input=text.encode('utf-8'), capture_output=True,
                timeout=self.settings.timeout_s, check=False)
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"synthesis took longer than {self.settings.timeout_s:g} s") from None
        if done.returncode != 0:
            raise RuntimeError(f"speech engine exited with status {done.returncode}")
        return fix_wav_sizes(done.stdout)


def fix_wav_sizes(audio: bytes) -> bytes:
    """A WAV whose RIFF and data sizes are the truth. eSpeak NG streams a
    placeholder size (0x7ffffxxx) because it does not know the length ahead;
    every reader that trusts the header then believes a multi-gigabyte clip.
    The chunks themselves (format included) are kept exactly as they came."""
    if len(audio) < 44 or audio[:4] != b"RIFF" or audio[8:12] != b"WAVE":
        raise RuntimeError("the synthesis program did not return a WAV")
    fmt = b""
    pos, data = 12, None
    while pos + 8 <= len(audio):
        cid, size = audio[pos:pos + 4], int.from_bytes(audio[pos + 4:pos + 8], "little")
        body = audio[pos + 8:pos + 8 + size]
        if cid == b"fmt ":
            fmt = audio[pos:pos + 8 + size]
        elif cid == b"data":
            data = body  # a streamed size may lie; the file holds the truth
            break
        pos += 8 + size + (size & 1)
    if data is None or not fmt:
        raise RuntimeError("the synthesis program did not return a WAV with fmt and data")
    payload = fmt + b"data" + len(data).to_bytes(4, "little") + data
    header = b"RIFF" + (len(payload) + 4).to_bytes(4, "little") + b"WAVE"
    return header + payload


class Oversized(Exception):
    """The engine produced more audio than BALM will take back."""


# --------------------------------------------------------------------- gate
class Gate:
    """One synthesis at a time; at most `waiting` more may wait, each for at
    most `wait_s` seconds. Everyone else is told "busy" at once."""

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
    print(f"balm-tts: {line}", file=sys.stderr, flush=True)


def tidy(text: str) -> str:
    """One bounded string of words: control characters dropped, whitespace
    collapsed, length capped. What is spoken is what was asked, minus noise."""
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", " ", text.replace("\r", " "))
    return re.sub(r"\s+", " ", text).strip()


class Handler(BaseHTTPRequestHandler):
    server_version = "balm-tts"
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
        self._send(200, {"ok": True, "backend": app.backend.name, "voice": app.settings.voice,
                         "busy": app.gate.busy})

    def do_POST(self):  # noqa: N802
        if not self._local():
            return
        if self.path.split("?", 1)[0] != "/v1/speak":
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
            self._send(413, {"error": f"text too long (max {app.settings.max_chars} characters)"})
            app.done("too_large", 0, started)
            return
        try:
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError("not an object")
        except (ValueError, UnicodeDecodeError):
            self._send(400, {"error": "the request must be a JSON object"})
            app.done("bad_request", 0, started)
            return
        text = body.get("text")
        if not isinstance(text, str) or not text.strip():
            self._send(400, {"error": "text must be a non-empty string"})
            app.done("bad_request", 0, started)
            return
        text = tidy(text)
        if len(text) > app.settings.max_chars:
            self._send(413, {"error": f"text too long (max {app.settings.max_chars} characters)"})
            app.done("too_long", len(text), started)
            return
        fmt = body.get("format", "wav")
        if fmt != "wav":
            self._send(400, {"error": "only format wav is supported"})
            app.done("bad_request", len(text), started)
            return
        if not app.gate.enter():
            self._send(503, {"error": "engine busy"})
            app.done("busy", len(text), started)
            return
        try:
            audio = app.backend.speak(text)
            if len(audio) < 44 or audio[:4] != b"RIFF" or audio[8:12] != b"WAVE":
                raise RuntimeError("the engine did not return a WAV")
            if len(audio) > MAX_WAV_BYTES:
                raise Oversized()
        except Oversized:
            self._send(413, {"error": "speech clip too large"})
            app.done("too_large_audio", len(text), started)
            return
        except Exception as e:  # noqa: BLE001 - any engine failure is one plain 500
            self._send(500, {"error": "speech synthesis failed"})
            app.done(f"failed:{type(e).__name__}", len(text), started)
            return
        finally:
            app.gate.leave()
        self._send(200, {"audio_b64": base64.b64encode(audio).decode("ascii"), "mime": "audio/wav"})
        app.done("ok", len(text), started)


@dataclasses.dataclass
class App:
    settings: Settings
    backend: object
    gate: Gate

    def done(self, outcome: str, chars: int, started: float) -> None:
        log(f"speak outcome={outcome} text_chars={chars} "
            f"took_ms={int((time.monotonic() - started) * 1000)}")


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    app: "App"  # set by make_server(); the handler reads it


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


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="BALM text-to-speech adapter (loopback only)")
    parser.add_argument("--check", action="store_true",
                        help="say which synthesis program is usable, then exit")
    args = parser.parse_args(argv)
    try:
        settings = Settings.from_env()
    except ConfigError as e:
        log(f"cannot start: {e}")
        return 2
    backend = EspeakNgBackend(settings)
    try:
        backend.check()
    except NotUsable as e:
        log(f"cannot start: {e}")
        return 2
    if args.check:
        log(f"would use {backend.name} voice {settings.voice} at {backend.program}")
        return 0
    try:
        server = make_server(settings, backend)
    except OSError as e:
        log(f"cannot start: {settings.host}:{settings.port} is not free ({e})")
        return 2
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=server.shutdown, daemon=True).start())
    log(f"listening on http://{settings.host}:{settings.port} (this machine only); "
        f"voice {settings.voice}, text up to {settings.max_chars} characters, "
        f"one at a time, {settings.queue} may wait")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
