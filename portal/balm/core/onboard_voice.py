"""balm.core.onboard_voice — ONB-VOICE: the onboarding consult channel.

Transport + agent loop for the first-login consult (art -> consult -> tune ->
done, ONB-FLOW). The browser module static/shell/onboard_consult.js talks to
the two routes below; the questions themselves come from ONB-SCRIPT's module
balm.core.onboard_profile when it is importable (guarded), else from the small
built-in FallbackScript in this file (marked ``script: "fallback"`` on every
reply so nobody mistakes it for the canonical script).

HTTP (mounted by balm.core.onboard_flow.build_routes() through its
SIBLING_MODULES list; session + CSRF + Origin like every core write):

  GET  /api/onboard/voice -> can THIS server take voice right now, and if not,
       why: {asr:{available,reason}, tts:{available,reason}, consent, retention,
       limits, script, cloud:false}
  POST /api/onboard/turn  -> one consult turn (request/response: see h_turn)
  POST /api/onboard/transcribe -> one spoken clip turned into words and
       nothing else: {audio_b64, sample_rate?, retain_audio?} ->
       {outcome ok|unclear, text, kept}. The consult does not move: the page
       puts the words in the answer box, the person edits them and sends.
  GET  /api/onboard/progress -> what is saved for this person: how far the
       questions got, the finished profile, and the draft entries built from
       what they typed (see draft_entries)
  POST /api/onboard/drafts {decisions:{id: kept|left}} -> records which draft
       entries the person kept, so a reload does not offer them twice

Covenants enforced here (each one is pinned by tests/core/test_onboard_voice.py):
  * LOCAL ENGINES ONLY. ASR/TTS bases must be loopback hosts (127.0.0.0/8, ::1,
    localhost) AND pass the core egress allowlist: every engine request goes
    through balm.core.ai._http_post/_http_get, the single egress choke point.
    A cloud URL is refused before any byte is sent. No engine -> voice reports
    "unavailable" with a reason and typing keeps working (fail closed).
  * THE CONSULT STATE IS SEALED, NEVER PLAIN. The state (script position + the
    schema-only profile so far) is sealed under the user's UDK, AAD-bound to the
    user id, and round-tripped by the client as the opaque ``session`` token.
    Works across uvicorn workers and restarts; another user's token is a 404.
    The same state, plus the words the person typed for each question, is also
    saved in their onboarding progress row (balm.core.onboard_flow, sealed
    under the same key) so that leaving and coming back resumes, and so the
    typed medicines, problems and past events can be offered back as draft
    entries. A turn with no ``session`` resumes from that row; ``action:
    "start"`` starts over. The relay adds nothing to the client-held token:
    the typed words it keeps for the drafts are in that row only.
    Saving needs the ``store`` consent (every reply says ``saved``); the row is
    deleted when onboarding ends. Nothing is written to a card here: the page
    posts each entry the person confirms to that card's own route.
  * AUDIO IS NEVER PERSISTED BY DEFAULT. Clip bytes live in request-local
    variables only. Retention needs BOTH the operator flag
    BALM_ONBOARD_RETAIN_AUDIO=1 (default off) AND retain_audio=true on the turn;
    then the clip is an encrypted blob (kind onboard_audio, store consent).
  * Only canonical Profile fields (SCHEMA_KEYS) enter the sealed state, the
    profile_delta and the final profile. Audit meta never carries answer text.
  * Voice (ASR/TTS) runs a model over the user's own words: it requires the
    ai_processing consent (CONTRACT §3, safest reading). Typing never does.

Audit actions emitted (meta charset [A-Za-z0-9_.:-]{1,64}, no free text):
  onboard.consult_start  {src, n_questions}
  onboard.turn           {step, mode text|voice, outcome, n}
  onboard.asr            {outcome, latency_ms, audio_ms, retained}
  onboard.tts            {outcome, latency_ms}
  onboard.consult_done   {src, answered, skipped}
  onboard.keep           {kept, left}

Local engine wire contract (a speech model's real api.py was unreadable from the
seat that wrote this; only _asr_body/_asr_text/_tts_body/_tts_audio know the
wire shape — adapt those four if the real engine differs):
  ASR  POST {BALM_ASR_BASE}/v1/transcribe
         {"audio_b64": <16-bit mono PCM WAV>, "mime": "audio/wav",
          "sample_rate": 16000, "language": "en"}
       -> {"text": "...", "confidence": 0..1 (optional)}
          or {"busy": true} when the engine has too much queued (the person
          is told to try again; the engine is not marked down)
  TTS  POST {BALM_TTS_BASE}/v1/speak {"text": "...", "format": "wav"}
       -> {"audio_b64": <WAV>, "mime": "audio/wav"}
  both GET {base}/health -> any 2xx = up
"""
from __future__ import annotations

import base64
import binascii
import copy
import hashlib
import importlib
import io
import json
import re
import secrets
import sqlite3
import sys
import threading
import time
import wave
from collections import deque
from dataclasses import dataclass
from typing import Any, Protocol


from . import ai as ai_mod
from . import crypto
from . import db as db_mod
from . import onboard_flow
from . import onboard_read
from .config import Settings, is_local_voice_base
from .consent import ConsentRequired
from .lanes import Route
from .web import (ApiError, BadRequest, NotFoundE, RateLimited, RequestContext, TooLarge, ok,
                  today_for)

# ------------------------------------------------------------- constants
SCHEMA_VERSION = 1
# ONB-SCRIPT's canonical Profile JSON fields (cross-lane contract, wave brief).
SCHEMA_KEYS: tuple[str, ...] = (
    "version", "conditions", "medications", "worries", "history_notes",
    "comfort", "focus_cards", "reminders",
)
LIST_KEYS: tuple[str, ...] = (
    "conditions", "medications", "worries", "history_notes", "focus_cards", "reminders",
)
COMFORT_KEYS: tuple[str, ...] = ("tone", "reading_level")
TONES: tuple[str, ...] = ("plain", "clinical")
READING_MIN, READING_MAX = 4, 12

SAMPLE_RATE = 16000          # what the browser module sends
MIN_AUDIO_S = 0.25           # shorter = an accidental tap, never sent to ASR
MAX_AUDIO_S = 20.0           # web.py JSON cap is 1 MB -> ~23 s of 16 kHz PCM16 in base64
MAX_AUDIO_BYTES = 700_000
MAX_TEXT = 2000              # what the consult script itself takes (its topic tags)
# A typed answer is kept whole up to this (ERRATA E37: answers were cut at
# 2,000 characters without a word). The script is given the first MAX_TEXT
# characters for its topic tags; the entries are read from all of it.
ANSWER_MAX = 20_000
ASR_TEXT_MAX = 2000
MAX_TTS_BYTES = 3_000_000
LOW_CONFIDENCE = 0.35

TOKEN_PREFIX = "ocs1."
TOKEN_MAX = 96_000
CONSULT_TTL_S = 6 * 3600
HIST_MAX = 8
SAVED_TTL_S = 30 * 86400     # saved progress older than this starts over
# Questions answered with a date: step id -> is a year alone enough?
DATE_STEPS: dict[str, bool] = {"history_date": True, "reminder_date": False}
DATE_HELP = "I could not read that as a date. Pick a day, or type it like 2024-03-12."
DATE_PAST = "That day has passed. Pick today or a later day."
RESUMED = "Welcome back. Here is where you left off."

ASR_PATH = "/v1/transcribe"
TTS_PATH = "/v1/speak"
HEALTH_PATH = "/health"
ASR_TIMEOUT_S = 25.0
TTS_TIMEOUT_S = 20.0
HEALTH_TIMEOUT_S = 1.5
HEALTH_CACHE_S = 15.0

AUDIO_TURNS_PER_MIN = 20     # per user per worker; protects the local engine
TURNS_PER_MIN = 120

ACTIONS = ("start", "answer", "skip", "back", "repeat")
REQUEST_KEYS = frozenset({
    "session", "action", "text", "choice", "audio_b64", "sample_rate",
    "want_audio", "retain_audio",
})
TRANSCRIBE_KEYS = frozenset({"audio_b64", "sample_rate", "retain_audio"})
# Machine reasons the client maps to plain words (onboard_mic.js COPY).
REASONS = ("not_configured", "not_local", "not_allowlisted", "unreachable",
           "consent_required", "rate_limited", "bad_reply", "engine_busy")

_META_SAFE = re.compile(r"[^A-Za-z0-9_.:\-]")
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u2028-\u202e\ufeff]")


# ---------------------------------------------------------------- config
@dataclass(frozen=True)
class VoiceConfig:
    asr_base: str
    tts_base: str
    retain_allowed: bool


def voice_config(settings: Settings) -> VoiceConfig:
    """Use the startup-validated frozen Settings only; empty means text-only.

    Call-time environment reads would disagree with CORE's allowlist and
    Permissions-Policy decision. Engine adapter fidelity remains an operator gate.
    """
    return VoiceConfig(
        asr_base=settings.asr_base.rstrip("/"),
        tts_base=settings.tts_base.rstrip("/"),
        retain_allowed=settings.onboard_retain_audio is True,
    )


def local_problem(base: str) -> str | None:
    """None when ``base`` is an http(s) URL on a loopback host; else a reason.
    This runs BEFORE the core allowlist, so a cloud speech URL is refused even
    if an operator allowlisted it by mistake (hard covenant: no cloud STT/TTS)."""
    if not base:
        return "not_configured"
    return None if is_local_voice_base(base) else "not_local"


# ------------------------------------------------------------ egress
class _VoiceDown(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


_HEALTH: dict[str, tuple[float, str | None]] = {}
_HEALTH_LOCK = threading.Lock()


def _remember(base: str, status: str | None) -> None:
    with _HEALTH_LOCK:
        _HEALTH[base] = (time.monotonic(), status)


def _reset_caches() -> None:
    """Test hook: forget engine health + rate windows + the script cache."""
    with _HEALTH_LOCK:
        _HEALTH.clear()
    _AUDIO_RL.clear()
    _TURN_RL.clear()
    _SCRIPT_CACHE.update({"script": None, "checked": 0.0, "why": ""})


def _post_local(base: str, path: str, body: dict, timeout: float) -> dict:
    """POST to a LOCAL engine through the core choke point (balm.core.ai)."""
    problem = local_problem(base)
    if problem:
        raise _VoiceDown(problem)
    try:
        return ai_mod._http_post(base + path, json_body=body, timeout=timeout, local_only=True)
    except ai_mod.EgressRefused:
        raise _VoiceDown("not_allowlisted") from None
    except ai_mod.AIUnavailable:
        raise _VoiceDown("unreachable") from None
    except AssertionError:  # the choke point asserts a JSON object reply
        raise _VoiceDown("bad_reply") from None


def engine_status(base: str) -> str | None:
    """None = engine up; else a REASONS code. Cached HEALTH_CACHE_S seconds."""
    problem = local_problem(base)
    if problem:
        return problem
    now = time.monotonic()
    with _HEALTH_LOCK:
        hit = _HEALTH.get(base)
        if hit is not None and now - hit[0] < HEALTH_CACHE_S:
            return hit[1]
    try:
        ai_mod._http_get(base + HEALTH_PATH, timeout=HEALTH_TIMEOUT_S, parse_json=False, local_only=True)
        status = None
    except ai_mod.EgressRefused:
        status = "not_allowlisted"
    except ai_mod.AIUnavailable:
        status = "unreachable"
    _remember(base, status)
    return status


# ------------------------------------------------------------------- ASR
@dataclass
class AsrResult:
    outcome: str            # ok | unclear | garbage | unavailable | busy
    text: str = ""
    reason: str | None = None
    latency_ms: int = 0


def _asr_body(wav: bytes, sample_rate: int) -> dict:
    return {
        "audio_b64": base64.b64encode(wav).decode("ascii"),
        "mime": "audio/wav",
        "sample_rate": int(sample_rate),
        "language": "en",
    }


def clean_text(s: str, limit: int = MAX_TEXT) -> str:
    """Drop control/bidi characters, collapse whitespace, cap length."""
    s = _CTRL.sub(" ", s.replace("\r", "\n"))
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n{2,}", "\n", s).strip()
    return s[:limit]


def _asr_text(data) -> tuple[str, str]:
    """(outcome, text) from an engine reply. Anything off-contract is
    'garbage'; empty / low-confidence / letterless speech is 'unclear'."""
    if not isinstance(data, dict):
        return "garbage", ""
    raw = data.get("text", data.get("transcript"))
    if not isinstance(raw, str) or len(raw) > ASR_TEXT_MAX * 2:
        return "garbage", ""
    if raw:
        bad = len(_CTRL.findall(raw)) + raw.count("\ufffd")
        if bad / len(raw) > 0.2:
            return "garbage", ""
    text = clean_text(raw, ASR_TEXT_MAX)
    conf = data.get("confidence")
    if isinstance(conf, bool) or (conf is not None and not isinstance(conf, (int, float))):
        return "garbage", ""
    if not text or not re.search(r"[^\W_]", text):
        return "unclear", ""
    if conf is not None and conf < LOW_CONFIDENCE:
        return "unclear", ""
    return "ok", text


def transcribe(cfg: VoiceConfig, wav: bytes, sample_rate: int) -> AsrResult:
    t0 = time.monotonic()
    try:
        data = _post_local(cfg.asr_base, ASR_PATH, _asr_body(wav, sample_rate), ASR_TIMEOUT_S)
    except _VoiceDown as e:
        if e.reason != "bad_reply":
            _remember(cfg.asr_base, e.reason)
            return AsrResult("unavailable", reason=e.reason,
                             latency_ms=int((time.monotonic() - t0) * 1000))
        data = None
    _remember(cfg.asr_base, None)
    if isinstance(data, dict) and data.get("busy") is True:
        # The engine is up and has too much queued. Not a failure of the
        # engine: nobody else is told it is down.
        return AsrResult("busy", reason="engine_busy",
                         latency_ms=int((time.monotonic() - t0) * 1000))
    outcome, text = _asr_text(data)
    return AsrResult(outcome, text, None, int((time.monotonic() - t0) * 1000))


# ------------------------------------------------------------------- TTS
@dataclass
class TtsResult:
    outcome: str            # ok | unavailable | off
    audio_b64: str | None = None
    mime: str | None = None
    reason: str | None = None
    latency_ms: int = 0


def _tts_body(text: str) -> dict:
    return {"text": text, "format": "wav"}


def _tts_audio(data) -> tuple[str, str] | None:
    """(audio_b64, mime) when the reply is a bounded, real WAV; else None."""
    if not isinstance(data, dict) or not isinstance(data.get("audio_b64"), str):
        return None
    b64 = data["audio_b64"]
    if len(b64) > MAX_TTS_BYTES * 4 // 3 + 4:
        return None
    try:
        audio = base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError):
        return None
    if len(audio) < 44 or audio[:4] != b"RIFF" or audio[8:12] != b"WAVE":
        return None
    return base64.b64encode(audio).decode("ascii"), "audio/wav"


def synthesize(cfg: VoiceConfig, text: str) -> TtsResult:
    t0 = time.monotonic()
    try:
        data = _post_local(cfg.tts_base, TTS_PATH, _tts_body(text), TTS_TIMEOUT_S)
    except _VoiceDown as e:
        if e.reason != "bad_reply":
            _remember(cfg.tts_base, e.reason)
        return TtsResult("unavailable", reason=e.reason,
                         latency_ms=int((time.monotonic() - t0) * 1000))
    got = _tts_audio(data)
    ms = int((time.monotonic() - t0) * 1000)
    if got is None:
        return TtsResult("unavailable", reason="bad_reply", latency_ms=ms)
    _remember(cfg.tts_base, None)
    return TtsResult("ok", got[0], got[1], None, ms)


# ------------------------------------------------------------------ audio
def decode_audio(b64) -> bytes:
    if not isinstance(b64, str) or not b64:
        raise BadRequest("audio_b64 must be a base64 string")
    if len(b64) > MAX_AUDIO_BYTES * 4 // 3 + 4:
        raise TooLarge("audio clip too long (max 20 seconds)")
    try:
        data = base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError):
        raise BadRequest("audio_b64 is not valid base64") from None
    if len(data) > MAX_AUDIO_BYTES:
        raise TooLarge("audio clip too long (max 20 seconds)")
    return data


def parse_wav(data: bytes) -> tuple[int, float]:
    """(sample_rate, seconds) of a 16-bit mono PCM WAV, else BadRequest."""
    msg = "audio must be a 16-bit mono PCM WAV clip"
    if len(data) < 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise BadRequest(msg)
    try:
        with wave.open(io.BytesIO(data), "rb") as w:
            ch, width, rate = w.getnchannels(), w.getsampwidth(), w.getframerate()
            frames, comp = w.getnframes(), w.getcomptype()
    except (wave.Error, EOFError, ValueError, OverflowError):
        raise BadRequest(msg) from None
    if ch != 1 or width != 2 or comp != "NONE" or not 8000 <= rate <= 48000:
        raise BadRequest(msg)
    frames = min(frames, max(0, (len(data) - 44) // 2))  # a lying header can't inflate it
    seconds = frames / float(rate)
    if seconds > MAX_AUDIO_S + 0.5:
        raise TooLarge("audio clip too long (max 20 seconds)")
    return rate, seconds


# ------------------------------------------------------------ rate limits
class _Window:
    def __init__(self, limit: int, per_s: float):
        self.limit, self.per_s = limit, per_s
        self._hits: dict[str, deque] = {}
        self._lock = threading.Lock()

    def hit(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            q = self._hits.setdefault(key, deque())
            while q and now - q[0] > self.per_s:
                q.popleft()
            if len(q) >= self.limit:
                return False
            q.append(now)
            if len(self._hits) > 5000:  # bound memory: drop idle keys
                for k in [k for k, v in self._hits.items() if not v][:2500]:
                    del self._hits[k]
            return True

    def clear(self) -> None:
        with self._lock:
            self._hits.clear()


_AUDIO_RL = _Window(AUDIO_TURNS_PER_MIN, 60.0)
_TURN_RL = _Window(TURNS_PER_MIN, 60.0)


# ---------------------------------------------------------------- profile
def blank_profile() -> dict:
    return {
        "version": SCHEMA_VERSION, "conditions": [], "medications": [], "worries": [],
        "history_notes": [], "comfort": {"tone": "plain", "reading_level": 6},
        "focus_cards": [], "reminders": [],
    }


def schema_only(profile) -> dict:
    """Keep ONLY canonical Profile fields (drops any local-only/raw extras)."""
    if not isinstance(profile, dict):
        return {}
    out = {k: copy.deepcopy(profile[k]) for k in SCHEMA_KEYS if k in profile}
    if isinstance(out.get("comfort"), dict):
        out["comfort"] = {k: out["comfort"][k] for k in COMFORT_KEYS if k in out["comfort"]}
    return out


def profile_delta(before: dict, after: dict) -> dict:
    """{key: new full value} for every canonical key whose value changed.
    Clients apply it by per-key replacement (idempotent)."""
    b, a = schema_only(before), schema_only(after)
    out = {}
    for k in SCHEMA_KEYS:
        if k in a and json.dumps(a[k], sort_keys=True) != json.dumps(b.get(k), sort_keys=True):
            out[k] = a[k]
    return out


def validate_profile(p) -> list[str]:
    """Problems with ``p`` against the canonical v1 shape ([] = valid). Used
    by the fallback + tests; ONB-SCRIPT's validator is canonical when present."""
    probs: list[str] = []
    if not isinstance(p, dict):
        return ["profile is not an object"]
    extra = set(p) - set(SCHEMA_KEYS)
    if extra:
        probs.append(f"unknown keys {sorted(extra)}")
    if p.get("version") != SCHEMA_VERSION:
        probs.append("version must be 1")
    for k in LIST_KEYS:
        if not isinstance(p.get(k), list):
            probs.append(f"{k} must be a list")
    c = p.get("comfort")
    if not isinstance(c, dict):
        probs.append("comfort must be an object")
    else:
        if c.get("tone") not in TONES:
            probs.append("comfort.tone must be plain|clinical")
        rl = c.get("reading_level")
        if isinstance(rl, bool) or not isinstance(rl, int) or not READING_MIN <= rl <= READING_MAX:
            probs.append("comfort.reading_level must be an int 4-12")
    return probs


# --------------------------------------------------------- fallback script
# Card focus for the fallback only (ONB-SCRIPT's derive_focus is canonical).
WORRY_TAGS: tuple[tuple[str, str], ...] = (
    ("cancer", r"cancer|tumou?r|chemo"),
    ("heart", r"heart|cardi|chest|blood pressure"),
    ("memory", r"memory|forget|dementia|confus"),
    ("pain", r"pain|hurt|ache|sore"),
    ("sleep", r"sleep|insomnia|tired|fatigue"),
)
WORRY_FOCUS: dict[str, tuple[str, ...]] = {
    "cancer": ("imaging", "labs"), "heart": ("labs", "meds"), "memory": ("visit", "careteam"),
    "pain": ("meds", "visit"), "sleep": ("meds", "watch"),
}
CONDITION_FOCUS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (r"cancer|tumou?r|lymphoma|leuk|melanoma", ("imaging", "labs")),
    (r"diabet|sugar|a1c", ("labs", "meds")),
    (r"heart|cardi|hypertens|blood pressure|cholest", ("labs", "meds")),
    (r"kidney|renal|liver", ("labs",)),
    (r"asthma|copd|lung", ("meds", "imaging")),
    (r"gene|brca|lynch|hereditary", ("genomics",)),
)
NEGATIVE = frozenset({
    "none", "no", "nothing", "nope", "n/a", "na", "not really", "no thanks",
    "i don't know", "i dont know", "not sure", "nothing else",
})
SKIP_WORDS = frozenset({"skip", "skip it", "skip this", "skip this one", "pass", "next"})
MAX_ITEMS = 12
ITEM_MAX = 80


def _worry_tag(item: str) -> str:
    low = item.lower()
    for tag, pat in WORRY_TAGS:
        if re.search(pat, low):
            return tag
    return item[:ITEM_MAX]


def derive_focus_fallback(conditions, worries, medications) -> list[str]:
    """Worried-first ordering: worries, then conditions, then meds."""
    out: list[str] = []

    def add(cards):
        for c in cards:
            if c not in out:
                out.append(c)

    for w in worries:
        add(WORRY_FOCUS.get(str(w).lower(), ()))
    for c in conditions:
        for pat, cards in CONDITION_FOCUS:
            if re.search(pat, str(c).lower()):
                add(cards)
    if medications:
        add(("meds",))
    return out[:6]


def split_items(text: str, item_max: int = ITEM_MAX) -> list[str]:
    parts = re.split(r"[,;\n]+|\s+and\s+|\s*&\s*", text, flags=re.IGNORECASE)
    out: list[str] = []
    seen: set[str] = set()
    for p in parts:
        item = p.strip(" .!?\t\"'").strip()
        if not item or item.lower() in NEGATIVE:
            continue
        item = item[:item_max]
        if item.lower() in seen:
            continue
        seen.add(item.lower())
        out.append(item)
        if len(out) >= MAX_ITEMS:
            break
    return out


def is_skip_word(text: str) -> bool:
    return text.strip(" .!?").lower() in SKIP_WORDS


def _opt(label: str, value) -> dict:
    return {"label": label, "value": value}


FALLBACK_QUESTIONS: tuple[dict, ...] = (
    {"id": "conditions", "kind": "list", "field": "conditions",
     "text": "What health problems do you have? You can name more than one. Or say none.",
     "options": ()},
    {"id": "medications", "kind": "list", "field": "medications",
     "text": "What medicines do you take? Just the names are fine.",
     "options": ()},
    {"id": "history", "kind": "list", "field": "history_notes",
     "text": "Is there a big health event we should know about? Like a surgery, or the date of a scan.",
     "options": ()},
    {"id": "worries", "kind": "list", "field": "worries",
     "text": "What worries you most about your health right now? You can pick or type.",
     "options": (_opt("Cancer", "cancer"), _opt("My heart", "heart"), _opt("Memory", "memory"),
                 _opt("Pain", "pain"), _opt("Sleep", "sleep"))},
    {"id": "tone", "kind": "choice", "field": "tone",
     "text": "How should BALM talk to you? Pick one.",
     "options": (_opt("Plain words", "plain"), _opt("Medical words are OK", "clinical"))},
    {"id": "reading", "kind": "choice", "field": "reading_level",
     "text": "Which of these is easiest for you to read? Pick one.",
     "options": (_opt("Your blood test looks normal.", 4),
                 _opt("Your blood test results are in the normal range.", 8),
                 _opt("Your complete blood count is within reference intervals.", 12))},
)

CHOICE_WORDS: dict[str, tuple[str, ...]] = {
    "plain": ("plain", "simple", "easy", "normal words", "regular"),
    "clinical": ("medical", "clinical", "doctor", "technical", "science"),
}
ORDINALS = (("1", "first", "1st"), ("2", "second", "2nd"), ("3", "third", "3rd"))
NUMBER_WORDS = ("one", "two", "three")


class ConsultScript(Protocol):
    """What the relay needs from a consult script (FallbackScript implements
    it; an ONB-SCRIPT adapter must too). States are JSON-serializable dicts."""

    source: str

    def opening(self) -> str: ...
    def closing(self, st: dict) -> str: ...
    def start(self) -> dict: ...
    def question(self, st: dict) -> dict | None: ...
    def answer(self, st: dict, *, text: str | None = None, choice=None) -> tuple[dict, str, str]: ...
    def skip(self, st: dict) -> tuple[dict, str]: ...
    def profile(self, st: dict) -> dict: ...


class FallbackScript:
    """Six-question mock consult (deterministic). State: {"i": index, "p": profile}."""

    source = "fallback"

    def __init__(self, questions: tuple[dict, ...] = FALLBACK_QUESTIONS):
        self.questions = questions

    # -- copy (4th-grade wording; reading level pinned by tests)
    def opening(self) -> str:
        return (f"Hi! I will ask you {len(self.questions)} short questions, one at a time. "
                "This helps BALM fit you. Your answers stay in your BALM. "
                "You can skip any question.")

    def closing(self, st) -> str:
        return "All done. Thank you! Next, BALM will set up your home page for you."

    # -- machine
    def start(self) -> dict:
        return {"i": 0, "p": blank_profile()}

    def question(self, st) -> dict | None:
        i = int(st.get("i", 0))
        if i >= len(self.questions):
            return None
        q = self.questions[i]
        return {
            "id": q["id"], "index": i + 1, "total": len(self.questions), "text": q["text"],
            "options": [dict(o) for o in q["options"]], "multi": q["kind"] == "list",
        }

    def _match_choice(self, q: dict, text: str | None, choice) -> object | None:
        opts = q["options"]
        if choice is not None:
            for o in opts:
                if str(o["value"]) == str(choice):
                    return o["value"]
            return None
        low = (text or "").strip().lower().strip(" .!?")
        for o in opts:
            if low == o["label"].lower().strip(" .!?") or low == str(o["value"]):
                return o["value"]
        for idx, words in enumerate(ORDINALS[: len(opts)]):
            if re.search(r"\b(" + "|".join(words) + r")\b", low):
                return opts[idx]["value"]
        # a bare number word only counts on its own ("two", "option two"),
        # never inside a phrase like "the second one"
        m = re.fullmatch(r"(?:number |option |the )?(one|two|three)", low)
        if m and NUMBER_WORDS.index(m.group(1)) < len(opts):
            return opts[NUMBER_WORDS.index(m.group(1))]["value"]
        for o in opts:
            for w in CHOICE_WORDS.get(str(o["value"]), ()):
                if w in low:
                    return o["value"]
        return None

    def answer(self, st, *, text: str | None = None, choice=None) -> tuple[dict, str, str]:
        i = int(st["i"])
        q = self.questions[i]
        p = copy.deepcopy(st["p"])
        if q["kind"] == "list":
            if choice is not None:
                label = next((o["label"] for o in q["options"] if str(o["value"]) == str(choice)), None)
                if label is None:
                    return st, "Sorry, that is not one of the choices.", "unclear"
                text = label
            items = split_items(text or "")
            if q["id"] == "worries":
                items = list(dict.fromkeys(_worry_tag(x) for x in items))
            p[q["field"]] = items
            if items:
                shown = ", ".join(items[:3]) + (" and more" if len(items) > 3 else "")
                ack = f"Thank you. Got it: {shown}."
            else:
                ack = "Okay, none for now."
        else:
            value = self._match_choice(q, text, choice)
            if value is None:
                return st, "Sorry, I did not get that. Please pick one of the choices.", "unclear"
            p["comfort"][q["field"]] = value
            ack = "Okay. I will keep that in mind."
        p["focus_cards"] = derive_focus_fallback(p["conditions"], p["worries"], p["medications"])
        return {"i": i + 1, "p": p}, ack, "answered"

    def skip(self, st) -> tuple[dict, str]:
        return {"i": int(st["i"]) + 1, "p": copy.deepcopy(st["p"])}, "That is okay. We can skip that one."

    def profile(self, st) -> dict:
        return copy.deepcopy(st["p"])


FALLBACK = FallbackScript()
SCRIPT_MODULE = "balm.core.onboard_profile"
_SCRIPT_CACHE: dict = {"script": None, "checked": 0.0, "why": ""}
_SCRIPT_LOCK = threading.Lock()


def _adapt_profile_module(mod) -> tuple[ConsultScript | None, str]:
    """Wrap ONB-SCRIPT's module when it offers the consult API this relay
    needs; None (with a reason) when it does not (yet)."""
    wrap = getattr(mod, "consult_script", None)  # optional explicit factory
    if callable(wrap):
        script: Any = wrap()
        need = ("start", "question", "answer", "skip", "profile", "opening", "closing")
        if all(callable(getattr(script, n, None)) for n in need):
            if not getattr(script, "source", None):
                script.source = "onboard_profile"
            return script, ""
        return None, "consult_script() lacks the turn API"
    return None, "no consult_script() factory"


def load_script() -> ConsultScript:
    """ONB-SCRIPT's consult when importable + compatible, else FALLBACK.
    Never raises: a broken sibling module degrades to the fallback loudly."""
    now = time.monotonic()
    with _SCRIPT_LOCK:
        cached = _SCRIPT_CACHE["script"]
        if cached is not None and (cached is not FALLBACK or now - _SCRIPT_CACHE["checked"] < 30):
            return cached
        script: ConsultScript = FALLBACK
        why = ""
        try:
            mod = importlib.import_module(SCRIPT_MODULE)
            adapted, why = _adapt_profile_module(mod)
            if adapted is not None:
                script = adapted
        except ModuleNotFoundError as e:
            why = "absent" if e.name == SCRIPT_MODULE else f"import failed: {e}"
        except Exception as e:  # noqa: BLE001 — a sibling bug must not kill the consult
            why = f"import failed: {type(e).__name__}"
        if script is FALLBACK and why not in ("", "absent", _SCRIPT_CACHE["why"]):
            print(f"balm.onboard_voice: using fallback script ({why})", file=sys.stderr)
        _SCRIPT_CACHE.update({"script": script, "checked": now, "why": why})
        return script


# ------------------------------------------------------------ sealed state
def _aad(user_id: str) -> str:
    return f"onboard.consult:v1:{user_id}"


def seal_state(rc: RequestContext, state: dict) -> str:
    blob = rc.ukey.seal_json(state, _aad(rc.user.id))
    return TOKEN_PREFIX + base64.urlsafe_b64encode(blob).decode("ascii").rstrip("=")


def open_state(rc: RequestContext, token) -> dict:
    """The consult state behind ``token`` — 404 for anything that is not a
    live token sealed for THIS user (foreign, forged, stale, malformed)."""
    gone = NotFoundE("consult not found; start again")
    if not isinstance(token, str) or not token.startswith(TOKEN_PREFIX) or len(token) > TOKEN_MAX:
        raise gone
    raw = token[len(TOKEN_PREFIX):]
    try:
        blob = base64.b64decode(raw + "=" * (-len(raw) % 4), altchars=b"-_", validate=True)
        state = rc.ukey.open_json(blob, _aad(rc.user.id))
    except (binascii.Error, ValueError, UnicodeDecodeError, crypto.CryptoError):
        raise gone from None
    if not isinstance(state, dict) or state.get("v") != 1 or not isinstance(state.get("st"), dict):
        raise gone
    if not isinstance(state.get("t0"), int) or time.time() - state["t0"] > CONSULT_TTL_S:
        raise NotFoundE("consult expired; start again")
    return state


# --------------------------------------------------------------- typed dates
_MONTHS = {name: i + 1 for i, name in enumerate((
    "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december"))}
_MONTHS.update({name[:3]: n for name, n in list(_MONTHS.items())})
_MONTHS["sept"] = 9


def _iso(year: int, month: int, day: int) -> str | None:
    import datetime

    try:
        d = datetime.date(year, month, day)
    except ValueError:
        return None
    return d.isoformat() if d.year >= 1900 else None


def normalize_date(text: str, *, year_ok: bool) -> str | None:
    """A date typed the way people type one -> ``YYYY-MM-DD`` (or ``YYYY``
    when ``year_ok`` and no day was given). None when it is not a date this
    can read with certainty: nothing is guessed (a month and day with no year
    is not a date). Slashes are read month first (3/12/2024 = March 12)."""
    t = re.sub(r"(?<=\d)(?:st|nd|rd|th)\b", "", text.strip().lower())
    t = re.sub(r"\s+", " ", re.sub(r"[.,]", " ", t)).strip()
    t = re.sub(r"^(?:in|on|around|about) ", "", t)
    m = re.fullmatch(r"(\d{4})", t)
    if m:
        return t if year_ok and 1900 <= int(t) <= 9999 else None
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", t)
    if m:
        return _iso(int(m[1]), int(m[2]), int(m[3]))
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", t)
    if m:
        return _iso(int(m[3]), int(m[1]), int(m[2]))
    m = re.fullmatch(r"([a-z]+) (\d{1,2}) (\d{4})", t)
    if m and m[1] in _MONTHS:
        return _iso(int(m[3]), _MONTHS[m[1]], int(m[2]))
    m = re.fullmatch(r"(\d{1,2}) (?:of )?([a-z]+) (\d{4})", t)
    if m and m[2] in _MONTHS:
        return _iso(int(m[3]), _MONTHS[m[2]], int(m[1]))
    m = re.fullmatch(r"([a-z]+) (\d{4})", t)
    if m and m[1] in _MONTHS and year_ok and 1900 <= int(m[2]) <= 9999:
        return m[2]
    return None


# ------------------------------------------------------------ saved progress
# What the row holds (sealed): {"v": 1, "consult": {"state": <the relay state
# the token carries>, "raw": {question id: the words typed}, "at": epoch},
# "drafts": {"decided": {draft id: "kept" | "left"}}}.
DRAFT_SOURCES: tuple[tuple[str, str, str, int], ...] = (
    # question id, draft kind, the card it would be saved to, the card's own cap
    ("medications", "medicine", "meds", 200),
    ("conditions", "problem", "records", 512),
    ("history", "visit", "visit", 300),
)
DRAFT_ID_RE = re.compile(r"^(?:medicine|problem|allergy|visit)-[0-9a-f]{12}$")
DECISIONS = ("kept", "left")
# Every entry a person decides is remembered (ERRATA E37: only the last 64
# were, so a long list offered the rest again).
MAX_DECISIONS = 5000


def _keeps_words(q: dict) -> bool:
    """Is this a question whose typed answer is the person's own record
    (a list of things, or a date), not a choice about how BALM behaves?"""
    return bool(q.get("multi")) or q.get("id") in DATE_STEPS


def _saved(rc) -> dict:
    data = onboard_flow.load_data(rc.user.id, rc.ukey)
    return data if data.get("v") == 1 else {}


def _saved_consult(data: dict, script) -> tuple[dict, dict] | None:
    """(relay state, typed words) from saved progress, or None when there is
    nothing usable: no row, another script, too old, or a state the script
    no longer accepts."""
    consult = data.get("consult")
    if not isinstance(consult, dict):
        return None
    state, raw, at = consult.get("state"), consult.get("raw"), consult.get("at")
    if (not isinstance(state, dict) or state.get("v") != 1 or not isinstance(state.get("st"), dict)
            or state.get("src") != script.source or not isinstance(at, int)
            or time.time() - at > SAVED_TTL_S):
        return None
    try:
        script.question(state["st"])
    except Exception:  # noqa: BLE001 - a state from an older script: start over
        return None
    raw = {k: v for k, v in (raw or {}).items() if isinstance(k, str) and isinstance(v, str)} \
        if isinstance(raw, dict) else {}
    return state, raw


def _save_progress(rc, state: dict, *, raw_set: tuple[str, str] | None = None,
                   raw_drop: str | None = None, reset: bool = False) -> bool:
    """Save the consult so far. False (and nothing written) when the person
    has not allowed ``store`` or the row could not be written: saving is a
    convenience and never fails a turn. The reply says which."""
    if not rc.consent.allowed("store"):
        return False
    try:
        con = db_mod.get_db()
        with db_mod.tx(con):  # read-modify-write of the one row, serialized
            old = _saved(rc)
            data = {} if reset else old
            consult = data.get("consult") if isinstance(data.get("consult"), dict) else {}
            raw = dict(consult.get("raw") or {}) if isinstance(consult.get("raw"), dict) else {}
            if raw_set is not None:
                raw[raw_set[0]] = raw_set[1][:ANSWER_MAX]
            if raw_drop is not None:
                raw.pop(raw_drop, None)
            drafts = data.get("drafts") if isinstance(data.get("drafts"), dict) else {"decided": {}}
            if reset:  # an entry already saved to its card stays saved across a start-over (ERRATA E41)
                drafts = {"decided": {k: v for k, v in _decided(old).items() if v == "kept"}}
            row = {"v": 1, "consult": {"state": state, "raw": raw, "at": int(time.time())},
                   "drafts": drafts}
            if isinstance(data.get("read"), dict):  # kept: it says which answers it read
                row["read"] = data["read"]
            onboard_flow.save_data(rc.user.id, rc.ukey, row, con)
        return True
    except (sqlite3.Error, crypto.CryptoError, ValueError):
        print("balm.onboard_voice: progress not saved", file=sys.stderr)
        return False


def _draft_targets(app) -> dict[str, bool]:
    """Which cards a draft could be saved to on THIS server."""
    loaded = {getattr(lane, "id", None)
              for lane in (getattr(getattr(app, "state", None), "lanes", None) or [])}
    return {card: card in loaded for _q, _kind, card, _cap in DRAFT_SOURCES}


def draft_id(kind: str, text: str) -> str:
    return f"{kind}-" + hashlib.sha256((kind + "\x00" + text.lower()).encode("utf-8")).hexdigest()[:12]


def draft_entries(raw: dict, answered, *, targets: dict | None = None,
                  decided: dict | None = None, read: dict | None = None) -> list[dict]:
    """The words a person typed, as entries they can keep.

    Medicines -> the Medications card, health problems and allergies ->
    Records, a past event -> a Visit. One entry per thing named, in the
    person's own words (onboard_read: the local model's read, checked
    against those words, or the rules). Only questions that were answered
    (not skipped) count, and only cards this server has. Each entry carries
    the decision already recorded for it, if any, and ``ticked``: whether the
    review starts with it ticked (a model read, checked; never a rules read,
    which cannot tell one name with a comma from a list).

    A past event gets the date written beside it in the answer; the answer to
    "when was that?" is used only when exactly one event was named (it was
    put on every event before, ERRATA E37)."""
    answered = set(answered or ())
    decided = decided or {}
    if read is None:
        read = {"entries": onboard_read.rule_read(raw, answered), "by": {}}
    by = read.get("by") or {}
    entries_of = read.get("entries") or {}
    out: list[dict] = []
    seen: set[str] = set()
    when = raw.get("history_date") if "history_date" in answered else None
    when = normalize_date(when, year_ok=True) if isinstance(when, str) else None
    for qid, _kind, _card, _cap in DRAFT_SOURCES:
        if qid not in answered or not isinstance(raw.get(qid), str):
            continue
        items = [e for e in (entries_of.get(qid) or []) if isinstance(e, dict)]
        visits = [e for e in items if e.get("kind") == "visit"]
        for e in items:
            kind, text = e.get("kind"), e.get("text")
            card = onboard_read.KIND_CARD.get(kind)
            if card is None or not isinstance(text, str) or not text.strip():
                continue
            if targets is not None and not targets.get(card):
                continue
            text = text.strip()[:onboard_read.KIND_CAP[kind]]
            did = draft_id(kind, text)
            if did in seen:
                continue
            seen.add(did)
            entry = {"id": did, "kind": kind, "card": card, "text": text,
                     "decision": decided.get(did) if decided.get(did) in DECISIONS else None,
                     "ticked": by.get(qid) == "model", "read_by": by.get(qid) or "rules"}
            if kind == "visit":
                said = e.get("said_date")
                own = normalize_date(said, year_ok=True) if isinstance(said, str) else None
                if own is None and isinstance(said, str):
                    # "the spring of 2015", "late 2018": the date or year written in it (ERRATA E41)
                    inside = onboard_read._date_of(said)
                    own = normalize_date(inside, year_ok=True) if inside else None
                if own is None and len(visits) == 1:
                    own = when
                entry["date"] = own if own and len(own) == 10 else None
                entry["year"] = own[:4] if own else None
            out.append(entry)
    return out


# ------------------------------------------------- reading answers into entries
# The stamp on a stored read. One stored by an older reader has none (or a
# lower one): its entries were not checked the way the reader checks them now
# ("2.5 mg" passed as "25 mg"), so it is read again (ERRATA E41).
READ_V = 2
_READ_LOCKS = tuple(threading.Lock() for _ in range(64))


def _read_lock(user_id: str) -> threading.Lock:
    """One reader at a time per person (two tabs open the review at once)."""
    return _READ_LOCKS[int(hashlib.sha256(user_id.encode()).hexdigest()[:8], 16) % len(_READ_LOCKS)]


def _read_key(raw: dict, answered) -> str:
    """Which answers a stored read is a read of."""
    qids = [q for q, *_ in DRAFT_SOURCES if q in set(answered or ())]
    body = json.dumps({q: raw.get(q) for q in qids}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _read_ids(read: dict, raw: dict, answered) -> set[str]:
    return {d["id"] for d in draft_entries(raw, answered, read=read)}


def _reread_wanted(rc, read: dict, raw: dict, answered, decided: dict) -> bool:
    """A stored read is read again only when the model can now do better, or
    an older reader stored it (READ_V), and nothing has been decided about
    its entries yet (a person who kept one must not be offered a second
    wording of it)."""
    if read.get("v") == READ_V:
        if all(v == "model" for v in (read.get("by") or {}).values()):
            return False
        if not rc.consent.allowed("ai_processing"):
            return False
    return not (_read_ids(read, raw, answered) & set(decided))


def _read_answers(rc, raw: dict, answered) -> dict:
    """{key, entries, by, at}: the local model's read when the person has
    allowed AI processing, else (or when it fails) the rules'."""
    entries, by, used_ai = None, {}, False
    if rc.consent.allowed("ai_processing"):
        used_ai = True
        try:
            entries, by = onboard_read.model_read(rc.ai, raw, answered, user_id=rc.user.id)
        except Exception:  # noqa: BLE001 - any failure: the rules read, and a later visit tries again
            entries, by = None, {}
    rules = onboard_read.rule_read(raw, answered)
    if entries is None:
        entries = rules
    for q in rules:
        by.setdefault(q, "rules")
        entries.setdefault(q, rules[q])
    n = sum(len(v) for v in entries.values())
    rc.audit("onboard.read", meta={"model": sum(1 for v in by.values() if v == "model"),
                                   "rules": sum(1 for v in by.values() if v == "rules"),
                                   "entries": n, "ai": used_ai})
    return {"v": READ_V, "key": _read_key(raw, answered), "entries": entries, "by": by,
            "at": int(time.time())}


def _current_read(rc, data: dict, raw: dict, answered) -> dict:
    """The stored read of these answers, read (and stored) first when there
    is none, it is of other words, or the model can now do better."""
    decided = (data.get("drafts") or {}).get("decided") if isinstance(data.get("drafts"), dict) else {}
    decided = decided if isinstance(decided, dict) else {}
    read = data.get("read")
    key = _read_key(raw, answered)
    if (isinstance(read, dict) and read.get("key") == key
            and not _reread_wanted(rc, read, raw, answered, decided)):
        return read
    if not any(q in set(answered or ()) for q, *_ in DRAFT_SOURCES):
        return {"key": key, "entries": {}, "by": {}, "at": int(time.time())}
    fresh = _read_answers(rc, raw, answered)
    if rc.consent.allowed("store"):
        con = db_mod.get_db()
        try:
            with db_mod.tx(con):
                now = _saved(rc)
                if now:
                    old = now.get("read")
                    # Another window kept entries of the stored read while this one
                    # waited for the model: that read stays (ERRATA E41).
                    if (isinstance(old, dict) and old.get("key") == key
                            and _read_ids(old, raw, answered) & set(_decided(now))):
                        return old
                    now["read"] = fresh
                    onboard_flow.save_data(rc.user.id, rc.ukey, now, con)
        except (sqlite3.Error, crypto.CryptoError, ValueError):
            print("balm.onboard_voice: read not saved", file=sys.stderr)
    return fresh


# ---------------------------------------------------------------- handlers
def _meta_id(s, fallback: str) -> str:
    v = _META_SAFE.sub("_", str(s))[:64]
    return v or fallback


def emergency_notice(text) -> dict | None:
    """The emergency notice for one typed or spoken answer (ERRATA E41): Ask's
    fixed rules (balm.lanes.ask.emergency, no model), shown when a sign is
    happening now. {level: "now", categories, headline, lines}, or None."""
    from balm.lanes.ask import emergency  # lazy: core imports no lane at start

    got = emergency.check(text) if isinstance(text, str) and text.strip() else None
    if not got or got.get("level") != "now":
        return None
    return {"level": "now", "categories": list(got.get("categories") or []),
            "headline": str(got.get("headline") or ""), "lines": [str(x) for x in got.get("lines") or []]}


def notice_words(notice: dict) -> str:
    """The notice as the reply says it first: the headline, then each line."""
    return " ".join(x for x in [notice.get("headline"), *notice.get("lines", [])] if x)


def _review_notice(said: dict) -> dict | None:
    """One notice for the review, over every answer that shows a sign now."""
    now = [v for v in said.values() if emergency_notice(v)]
    if not now:
        return None
    return emergency_notice("\n".join(now)) or emergency_notice(now[0])


def _check_body(body: dict) -> None:
    extra = set(body) - REQUEST_KEYS
    if extra:
        raise BadRequest(f"unknown fields: {', '.join(sorted(extra))}")
    if body.get("session") is not None and not isinstance(body["session"], str):
        raise BadRequest("session must be a string")
    action = body.get("action")
    if action is not None and action not in ACTIONS:
        raise BadRequest("action must be one of " + "|".join(ACTIONS))
    for k in ("want_audio", "retain_audio"):
        if k in body and not isinstance(body[k], bool):
            raise BadRequest(f"{k} must be true or false")
    if body.get("text") is not None and not isinstance(body["text"], str):
        raise BadRequest("text must be a string")
    ch = body.get("choice")
    if ch is not None and (isinstance(ch, bool) or not isinstance(ch, (str, int))):
        raise BadRequest("choice must be a string or integer")
    sr = body.get("sample_rate")
    if sr is not None and (isinstance(sr, bool) or not isinstance(sr, int)):
        raise BadRequest("sample_rate must be an integer")
    given = [k for k in ("text", "choice", "audio_b64") if body.get(k) is not None]
    if len(given) > 1:
        raise BadRequest("send ONE of text, choice or audio_b64")


def _progress(script, st: dict, state: dict) -> dict:
    q = script.question(st)
    total = int(q["total"]) if q else int(state.get("total") or 0)
    return {
        "index": int(q["index"]) if q else total,
        "total": total,
        "answered": list(state.get("ans", [])),
        "skipped": list(state.get("skp", [])),
    }


def _known_down(base: str) -> str | None:
    """A cached 'down' verdict (no network) so a dead engine costs no wait."""
    with _HEALTH_LOCK:
        hit = _HEALTH.get(base)
    if hit is not None and hit[1] is not None and time.monotonic() - hit[0] < HEALTH_CACHE_S:
        return hit[1]
    return None


def h_voice(rc: RequestContext):
    """GET /api/onboard/voice — capability report (never touches user data).

    ``retention``: ``allowed`` is the operator's BALM_ONBOARD_RETAIN_AUDIO; a
    clip is kept only when that is on AND the request asks (``retain_audio``).
    ``default`` is what happens when the request does not ask: never kept."""
    cfg = voice_config(rc.settings)
    consent_ok = rc.consent.allowed("ai_processing")
    asr = engine_status(cfg.asr_base)
    tts = engine_status(cfg.tts_base)
    if not consent_ok:
        asr = asr or "consent_required"
        tts = tts or "consent_required"
    return ok({
        "asr": {"available": asr is None, "reason": asr},
        "tts": {"available": tts is None, "reason": tts},
        "consent": {"ai_processing": consent_ok},
        "retention": {"default": False, "allowed": cfg.retain_allowed},
        "limits": {"min_audio_s": MIN_AUDIO_S, "max_audio_s": MAX_AUDIO_S,
                   "sample_rate": SAMPLE_RATE, "max_text": ANSWER_MAX},
        "script": load_script().source,
        "cloud": False,
    })


def h_turn(rc: RequestContext):
    """POST /api/onboard/turn — one consult turn.

    Request: {session?, action?, text? | choice? | audio_b64? (+sample_rate),
              want_audio?, retain_audio?}   (unknown fields -> 400)
             No session and no action: pick up the saved consult where it
             stopped (outcome "resumed"), or start one. action "start": start
             over.
    Reply:   {session, reply_text, reply_audio_b64, reply_audio_mime, heard,
              outcome, question, progress, profile_delta, done, profile,
              voice:{asr, tts, reason}, script, saved, noted, emergency}
             question.input is "date" for a question answered with a date
             (question.year_ok: a year alone will do; question.min: the
             earliest day accepted), else "text". ``saved``: this consult is
             saved on the server for a later visit. ``noted``: the person's
             own words for the answer just taken, one per thing named.
             ``emergency``: Ask's notice when the answer shows a sign that is
             happening now ({level, categories, headline, lines}), else null;
             reply_text then starts with its headline and lines (ERRATA E41).
    Errors:  400 bad body / 404 foreign-forged-expired session / 409
             consent_required (voice without ai_processing) / 413 clip too long /
             429 rate_limited / 503 ai_unavailable "voice_unavailable:<reason>"
             (local ASR down — the client falls back to typing; state unchanged).
    """
    body = rc.json()
    _check_body(body)
    uid = rc.user.id
    if not _TURN_RL.hit(uid):
        raise RateLimited("too many turns; slow down")
    script = load_script()
    token = body.get("session")
    has_answer = any(body.get(k) is not None for k in ("text", "choice", "audio_b64"))
    action = body.get("action") or ("answer" if has_answer else ("repeat" if token else "start"))
    if has_answer and action != "answer":
        raise BadRequest(f"action {action!r} takes no answer")
    if action == "answer" and not has_answer:
        raise BadRequest("send text, choice or audio_b64 to answer")
    want_audio = bool(body.get("want_audio", False))
    cfg = voice_config(rc.settings)

    if action == "start" or not token:
        if action not in ("start", "repeat"):
            raise BadRequest("start a consult first (no session)")
        if body.get("action") != "start":
            resumed = _resume(rc, script, cfg, want_audio)
            if resumed is not None:
                return resumed
        return _start(rc, script, cfg, want_audio)

    state = open_state(rc, token)
    if state.get("src") != script.source:
        raise NotFoundE("consult script changed; start again")
    st0 = state["st"]
    q = script.question(st0)
    mode, heard, asr_outcome, outcome = "text", None, "off", ""
    st1, ack = st0, ""
    noted: list[str] | None = None
    raw_set: tuple[str, str] | None = None
    raw_drop: str | None = None
    notice: dict | None = None

    if q is None and action != "back":  # finished: idempotent replay of the final reply
        return _reply(rc, script, cfg, state, st0, reply=script.closing(st0),
                      outcome="done", heard=None, asr="off", delta={},
                      want_audio=want_audio)
    if q is None:  # "back" from the summary screen reopens the last question
        q = {"id": "done", "options": []}

    if action == "repeat":
        outcome, ack = "repeat", ""
    elif action == "back":
        hist = state.get("hist") or []
        if hist:
            prev = hist.pop()
            st1 = prev["st"]
            state["ans"], state["skp"] = prev["ans"], prev["skp"]
            outcome, ack = "back", "Okay, let us go back."
        else:
            outcome, ack = "back_none", "This is the first question."
    elif action == "skip":
        st1, ack = script.skip(st0)
        outcome = "skipped"
    else:  # answer
        text, choice = body.get("text"), body.get("choice")
        if body.get("audio_b64") is not None:
            mode = "voice"
            asr_outcome, text = _voice_answer(rc, cfg, body)
            if asr_outcome != "ok":
                outcome = "unclear"
                ack = "Sorry, I did not catch that. Try again, or type your answer."
            else:
                heard = text
        if not outcome:
            if text is not None:
                text = clean_text(text, ANSWER_MAX)
                if not text:
                    raise BadRequest("empty answer (use action skip to skip)")
                # every typed or spoken answer meets the emergency rules first (ERRATA E41)
                notice = emergency_notice(text)
            if text is not None and is_skip_word(text):
                st1, ack = script.skip(st0)
                outcome = "skipped"
            else:
                if choice is not None and str(choice) not in {str(o["value"]) for o in q["options"]}:
                    raise BadRequest("choice is not an option of this question")
                dated = text is not None and q["id"] in DATE_STEPS
                if dated:
                    iso = normalize_date(text, year_ok=DATE_STEPS[q["id"]])
                    if iso is not None and q["id"] == "reminder_date" and iso < today_for(rc):
                        outcome, ack = "unclear", DATE_PAST
                    elif iso is not None:
                        text = iso
                if not outcome:
                    # the script takes the first MAX_TEXT characters (its topic
                    # tags); the whole answer is what is kept and read
                    told = text[:MAX_TEXT] if text is not None else None
                    st1, ack, outcome = script.answer(st0, text=told, choice=choice)
                    if dated and outcome == "unclear":
                        ack = DATE_HELP

    if outcome == "answered" and _keeps_words(q):
        if text is None:  # a choice on a list question: keep its label
            text = next((str(o["label"]) for o in q["options"]
                         if str(o["value"]) == str(body.get("choice"))), None)
        if text:
            raw_set = (str(q["id"]), text)
            # The answer as given (ERRATA E37: it was shown cut at every
            # comma and "and"); the review reads it into separate entries.
            noted = [text] if (not q.get("multi") or onboard_read.rule_items(text, str(q["id"]))) else []
    elif outcome == "skipped":
        raw_drop = str(q["id"])

    if outcome in ("answered", "skipped"):
        hist = state.setdefault("hist", [])
        hist.append({"st": st0, "ans": list(state.get("ans", [])),
                     "skp": list(state.get("skp", []))})
        # at least one step back for every question, so the first is in reach (ERRATA E41)
        del hist[:-max(HIST_MAX, int(state.get("total") or 0))]
        bucket = "ans" if outcome == "answered" else "skp"
        others = "skp" if bucket == "ans" else "ans"
        state[bucket] = [x for x in state.get(bucket, []) if x != q["id"]] + [q["id"]]
        state[others] = [x for x in state.get(others, []) if x != q["id"]]
        state["n"] = int(state.get("n", 0)) + 1

    delta = profile_delta(script.profile(st0), script.profile(st1))
    nq = script.question(st1)
    if nq is None:
        reply = (ack + " " if ack else "") + script.closing(st1)
    else:
        reply = (ack + " " if ack else "") + nq["text"]
    if notice is not None:  # said first, before the routine words
        reply = notice_words(notice) + " " + reply
    state["st"] = st1
    rc.audit("onboard.turn", target_type="onboard_consult", target_id=state["cid"],
             meta={"step": _meta_id(q["id"], "step"), "mode": mode,
                   "outcome": outcome, "n": int(state.get("n", 0))})
    if nq is None:
        rc.audit("onboard.consult_done", target_type="onboard_consult",
                 target_id=state["cid"],
                 meta={"src": _meta_id(script.source, "script"),
                       "answered": len(state.get("ans", [])),
                       "skipped": len(state.get("skp", []))})
    return _reply(rc, script, cfg, state, st1, reply=reply, outcome=outcome,
                  heard=heard, asr=asr_outcome, delta=delta, want_audio=want_audio,
                  noted=noted, raw_set=raw_set, raw_drop=raw_drop, emergency=notice)


def _start(rc, script, cfg, want_audio):
    st = script.start()
    q = script.question(st)
    state = {"v": 1, "cid": secrets.token_hex(8), "src": script.source,
             "t0": int(time.time()), "st": st, "hist": [], "ans": [], "skp": [], "n": 0,
             "total": q["total"] if q else 0}
    rc.audit("onboard.consult_start", target_type="onboard_consult", target_id=state["cid"],
             meta={"src": _meta_id(script.source, "script"),
                   "n_questions": int(q["total"]) if q else 0})
    reply = script.opening() + (" " + q["text"] if q else "")
    delta = profile_delta({}, script.profile(st))
    return _reply(rc, script, cfg, state, st, reply=reply, outcome="started", heard=None,
                  asr="off", delta=delta, want_audio=want_audio, reset=True)


def _resume(rc, script, cfg, want_audio):
    """The saved consult, picked up where it stopped; None when there is
    nothing worth resuming (nothing saved, or no question answered yet)."""
    got = _saved_consult(_saved(rc), script)
    if got is None:
        return None
    state, _raw = got
    if int(state.get("n", 0)) < 1:
        return None
    state["t0"] = int(time.time())  # a fresh token lifetime for this visit
    st = state["st"]
    q = script.question(st)
    reply = RESUMED + " " + (q["text"] if q else script.closing(st))
    return _reply(rc, script, cfg, state, st, reply=reply, outcome="resumed", heard=None,
                  asr="off", delta=profile_delta({}, script.profile(st)),
                  want_audio=want_audio)


def _voice_clip(rc, cfg: VoiceConfig, body: dict) -> tuple[str, str | None, bool]:
    """Decode + validate + transcribe one clip. Returns (asr outcome, text,
    kept). Raises ConsentRequired / RateLimited / BadRequest / TooLarge / 503."""
    if not rc.consent.allowed("ai_processing"):
        raise ConsentRequired("ai_processing")
    if not _AUDIO_RL.hit(rc.user.id):
        raise RateLimited("voice needs a short rest; please type for now")
    wav = decode_audio(body.get("audio_b64"))
    rate, seconds = parse_wav(wav)
    if body.get("sample_rate") is not None and body["sample_rate"] != rate:
        raise BadRequest("sample_rate does not match the WAV header")
    retained = False
    if body.get("retain_audio") is True and cfg.retain_allowed:
        rc.consent.require("store")
        rc.blobs.put(rc.user.id, "onboard_audio", wav, mime="audio/wav")
        retained = True
    if seconds < MIN_AUDIO_S:
        res = AsrResult("unclear", reason="too_short")
    elif local_problem(cfg.asr_base) or _known_down(cfg.asr_base):
        res = AsrResult("unavailable", reason=local_problem(cfg.asr_base) or _known_down(cfg.asr_base))
    else:
        res = transcribe(cfg, wav, rate)
    del wav
    rc.audit("onboard.asr", meta={"outcome": res.outcome, "latency_ms": res.latency_ms,
                                  "audio_ms": int(seconds * 1000), "retained": retained})
    if res.outcome in ("unavailable", "busy"):
        raise ApiError("ai_unavailable", 503, f"voice_unavailable:{res.reason}")
    return res.outcome, (res.text if res.outcome == "ok" else None), retained


def _voice_answer(rc, cfg: VoiceConfig, body: dict) -> tuple[str, str | None]:
    outcome, text, _kept = _voice_clip(rc, cfg, body)
    return outcome, text


def h_transcribe(rc: RequestContext):
    """POST /api/onboard/transcribe — one spoken clip, turned into words.

    Request: {audio_b64 (16-bit mono PCM WAV), sample_rate?, retain_audio?}
    Reply:   {outcome: "ok" | "unclear", text, kept}
    The consult does not move and nothing about the answer is saved: the page
    shows the words in the answer box for the person to edit and send. The
    clip goes to the local speech engine only and is dropped after the call,
    unless the operator allows keeping clips AND this request asks (``kept``).
    Errors: as the voice path of /turn (400, 409 consent_required, 413, 429,
    503 "voice_unavailable:<reason>")."""
    body = rc.json()
    extra = set(body) - TRANSCRIBE_KEYS
    if extra:
        raise BadRequest(f"unknown fields: {', '.join(sorted(extra))}")
    if "retain_audio" in body and not isinstance(body["retain_audio"], bool):
        raise BadRequest("retain_audio must be true or false")
    sr = body.get("sample_rate")
    if sr is not None and (isinstance(sr, bool) or not isinstance(sr, int)):
        raise BadRequest("sample_rate must be an integer")
    if not _TURN_RL.hit(rc.user.id):
        raise RateLimited("too many turns; slow down")
    outcome, text, kept = _voice_clip(rc, voice_config(rc.settings), body)
    return ok({"outcome": "ok" if outcome == "ok" else "unclear",
               "text": text or "", "kept": kept})


def h_progress(rc: RequestContext):
    """GET /api/onboard/progress — what is saved for this person.

    {consult: {saved, answered, done, index, total, profile}, said: {question
     id: the words typed}, drafts: [...], targets: {card: bool}, store, ai,
     emergency}.
    ``profile`` (schema only) is there once the questions are finished.
    ``said`` holds the person's own words for the questions they answered, so
    the review can show what they said instead of a label. ``drafts``: see
    draft_entries. ``emergency``: one notice when any answer shows a sign
    that is happening now, shown first on the review (ERRATA E41), else null."""
    script = load_script()
    targets = _draft_targets(rc.app)
    out = {"consult": {"saved": False, "answered": 0, "done": False, "index": 0,
                       "total": 0, "profile": None},
           "said": {}, "drafts": [], "targets": targets,
           "store": rc.consent.allowed("store"), "ai": rc.consent.allowed("ai_processing"),
           "emergency": None}
    with _read_lock(rc.user.id):
        data = _saved(rc)
        got = _saved_consult(data, script)
        if got is None:
            return ok(out)
        state, raw = got
        st = state["st"]
        progress = _progress(script, st, state)
        done = script.question(st) is None
        # read once the questions are done, and only when a card could take an entry
        read = (_current_read(rc, data, raw, progress["answered"])
                if done and any(targets.values()) else None)
        data = _saved(rc) or data
    decided = (data.get("drafts") or {}).get("decided") if isinstance(data.get("drafts"), dict) else {}
    out["consult"] = {"saved": True, "answered": len(progress["answered"]), "done": done,
                      "index": progress["index"], "total": progress["total"],
                      "profile": schema_only(script.profile(st)) if done else None}
    out["said"] = {k: v for k, v in raw.items() if k in progress["answered"]}
    out["emergency"] = _review_notice(out["said"])  # said first on the review (ERRATA E41)
    out["drafts"] = draft_entries(raw, progress["answered"], targets=targets,
                                  decided=decided if isinstance(decided, dict) else {},
                                  read=read)
    return ok(out)


def h_drafts(rc: RequestContext):
    """POST /api/onboard/drafts {decisions: {draft id: "kept" | "left"}}.

    Records what the person decided about each draft entry (the page has
    already posted the kept ones to their cards' own routes), so coming back
    does not offer the same entry again. Writes nothing to any card."""
    body = rc.json()
    if set(body) in ({"claim"}, {"release"}):
        return _claim_or_release(rc, body)
    decisions = body.get("decisions")
    if set(body) != {"decisions"} or not isinstance(decisions, dict) or len(decisions) > MAX_DECISIONS:
        raise BadRequest("decisions {draft id: kept|left} required")
    for did, what in decisions.items():
        if not isinstance(did, str) or not DRAFT_ID_RE.fullmatch(did) or what not in DECISIONS:
            raise BadRequest("decisions {draft id: kept|left} required")
    saved = False
    if decisions and rc.consent.allowed("store"):
        con = db_mod.get_db()
        with db_mod.tx(con):
            data = _saved(rc)
            if data:
                decided = _decided(data)
                for did, what in decisions.items():
                    # "left" never undoes "kept": only {release} gives a claim back (ERRATA E41)
                    if not (what == "left" and decided.get(did) == "kept"):
                        decided[did] = what
                data["drafts"] = {"decided": dict(list(decided.items())[-MAX_DECISIONS:])}
                onboard_flow.save_data(rc.user.id, rc.ukey, data, con)
                saved = True
    kept = sum(1 for v in decisions.values() if v == "kept")
    if decisions:
        rc.audit("onboard.keep", meta={"kept": kept, "left": len(decisions) - kept})
    return ok({"saved": saved, "kept": kept, "left": len(decisions) - kept})


def _decided(data: dict) -> dict:
    drafts = data.get("drafts") if isinstance(data.get("drafts"), dict) else {}
    return dict(drafts.get("decided") or {}) if isinstance(drafts.get("decided"), dict) else {}


def _claim_or_release(rc, body: dict):
    """{claim: [draft id]} -> {claimed, already, stale}: the page asks before it
    saves an entry to its card, and saves only what it was given here. An
    entry another window has already kept is "already" (two windows saved
    every entry twice, ERRATA E37); one that is not in the current list (it
    changed in another window) is "stale". {release: [draft id]} -> undoes a
    claim whose card save failed, so it is offered again."""
    key = "claim" if "claim" in body else "release"
    ids = body.get(key)
    if (not isinstance(ids, list) or not ids or len(ids) > MAX_DECISIONS
            or any(not isinstance(i, str) or not DRAFT_ID_RE.fullmatch(i) for i in ids)):
        raise BadRequest(f"{key} [draft id] required")
    rc.consent.require("store")
    script = load_script()
    out = {"claimed": [], "already": [], "stale": [], "released": []}
    con = db_mod.get_db()
    with db_mod.tx(con):
        data = _saved(rc)
        got = _saved_consult(data, script) if data else None
        if got is None:
            raise NotFoundE("nothing saved to keep")
        decided = _decided(data)
        if key == "release":
            for i in dict.fromkeys(ids):
                if decided.pop(i, None) == "kept":
                    out["released"].append(i)
        else:
            state, raw = got
            answered = _progress(script, state["st"], state)["answered"]
            read = data.get("read") if isinstance(data.get("read"), dict) else None
            if read is not None and read.get("key") != _read_key(raw, answered):
                read = None
            current = {d["id"] for d in draft_entries(raw, answered, read=read)}
            for i in dict.fromkeys(ids):
                if decided.get(i) == "kept":
                    out["already"].append(i)
                elif i not in current:
                    out["stale"].append(i)
                else:
                    decided[i] = "kept"
                    out["claimed"].append(i)
        data["drafts"] = {"decided": dict(list(decided.items())[-MAX_DECISIONS:])}
        onboard_flow.save_data(rc.user.id, rc.ukey, data, con)
    rc.audit("onboard.keep", meta={"claimed": len(out["claimed"]), "already": len(out["already"]),
                                   "stale": len(out["stale"]), "released": len(out["released"])})
    return ok(out)


def _speak(rc, cfg: VoiceConfig, text: str) -> TtsResult:
    """LOCAL TTS of exactly the reply text (equal path: the same words are
    always in reply_text). Not configured / no consent / known down -> no
    engine call; a real attempt is audited."""
    problem = local_problem(cfg.tts_base)
    if problem:
        return TtsResult("off" if problem == "not_configured" else "unavailable", reason=problem)
    if not rc.consent.allowed("ai_processing"):
        return TtsResult("unavailable", reason="consent_required")
    down = _known_down(cfg.tts_base)
    if down:
        return TtsResult("unavailable", reason=down)
    tts = synthesize(cfg, text)
    rc.audit("onboard.tts", meta={"outcome": tts.outcome, "latency_ms": tts.latency_ms})
    return tts


def _decorate(rc, q: dict | None) -> dict | None:
    """Tell the page how a question is answered (a date gets a date picker)."""
    if q is None:
        return None
    q = dict(q)
    if q.get("id") in DATE_STEPS:
        q["input"] = "date"
        q["year_ok"] = DATE_STEPS[q["id"]]
        if q["id"] == "reminder_date":
            q["min"] = today_for(rc)
    else:
        q["input"] = "text"
    return q


def _reply(rc, script, cfg, state, st, *, reply, outcome, heard, asr, delta, want_audio,
           noted=None, raw_set=None, raw_drop=None, reset=False, emergency=None):
    q = script.question(st)
    done = q is None
    tts = _speak(rc, cfg, reply) if want_audio else TtsResult("off")
    progress = _progress(script, st, state)
    saved = _save_progress(rc, state, raw_set=raw_set, raw_drop=raw_drop, reset=reset)
    return ok({
        "session": seal_state(rc, state),
        "reply_text": reply,
        "reply_audio_b64": tts.audio_b64,
        "reply_audio_mime": tts.mime,
        "heard": heard,
        "outcome": outcome,
        "question": _decorate(rc, q),
        "progress": progress,
        "profile_delta": delta,
        "done": done,
        "profile": schema_only(script.profile(st)) if done else None,
        "voice": {"asr": asr, "tts": tts.outcome, "reason": tts.reason},
        "script": script.source,
        "saved": saved,
        "noted": noted,
        "emergency": emergency,
    })


def build_routes() -> list[Route]:
    """Mounted by balm.core.onboard_flow.build_routes() (SIBLING_MODULES)."""
    return [
        Route("GET", "/api/onboard/voice", h_voice, role="member"),
        Route("POST", "/api/onboard/turn", h_turn, role="member"),
        Route("POST", "/api/onboard/transcribe", h_transcribe, role="member"),
        Route("GET", "/api/onboard/progress", h_progress, role="member"),
        Route("POST", "/api/onboard/drafts", h_drafts, role="member"),
    ]
