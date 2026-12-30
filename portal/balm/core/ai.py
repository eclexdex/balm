"""balm.core.ai — the single egress choke point (CONTRACT §3).

Every outbound AI/literature request goes through _http_post(url, ...), which
raises EgressRefused for any host:port not in settings.ai_allowlist (including
redirect targets). Gate down -> AIUnavailable; a call that ran out of time ->
AITimeout; a reply that was cut off or came back empty -> AITruncated (both are
AIUnavailable subclasses, ERRATA E17). Lanes never import httpx/urllib themselves.
"""
from __future__ import annotations

import base64
import json
import math
import time
from dataclasses import dataclass
from typing import cast
from urllib.parse import quote, urljoin, urlsplit

import httpx

from . import audit
from .config import (AI_CALL_TIMEOUT_S_DEFAULT, AI_MAX_OUTPUT_TOKENS_DEFAULT, CHAT_MODEL_PINS,
                     VISION_MODEL_PIN, ConfigError, host_port_of, is_local_voice_base,
                     transport_encrypted)

MODELS = {
    "chat": CHAT_MODEL_PINS[0],     # chat-model (ERRATA E17)
    "reason": "reasoning-model",
    "vision": VISION_MODEL_PIN,     # chat-model-longctx
    "embed": "embedding-model",
    "rerank": "reranking-model",
}
# Kept separate from the chat identity contract. Revalidate both via a fresh
# synthetic BALM-key call before repinning; a missing deployment is not proof.
RETRIEVAL_IDS = {
    "embedding-model": "demo-embedding",
    "reranking-model": "demo-reranking",
}
ATLAS_DIM = 3072
# Every text-chat alias a Settings may pin. The 512k alias stays accepted so an
# existing production env file keeps starting; a call is always checked against
# the alias it actually requested.
CHAT_MODELS = CHAT_MODEL_PINS

# Non-secret examples. Replace with verified identities for each alias before deployment.
DEPLOYMENT_IDS = {
    "chat-model": ("demo-chat-a", "demo-chat-b", "demo-chat-c"),
    "chat-model-longctx": ("demo-vision",),
}
CHAT_DEPLOYMENT_ID = DEPLOYMENT_IDS[MODELS["chat"]][0]  # a deployment of the default chat alias

# The models think before they answer, and the thinking is spent from the same
# output budget. Small limits cut replies mid-JSON or left them empty, so every
# model call asks for the gate's own ceiling unless a caller sets a smaller one.
MAX_OUTPUT_TOKENS = 32768
# The gate cuts a model call at 600 s; the reasoning model needs 35-155 s.
MODEL_TIMEOUT_S = 600.0
# A gate that cannot be connected to is "not reachable" long before 600 s.
CONNECT_TIMEOUT_S = 10.0


# The two limits above are the client's own. They are also settings, one pair for
# each role (Settings.ai_<role>_max_output_tokens / ai_<role>_timeout_s, role =
# chat | vision | reason), because the gate sets them per model deployment: the
# text and vision deployments stop at 32,768 output tokens and 600 s, the
# reasoning deployment has no output cap and 1,800-second timeouts. A setting
# left at its default means the client's own limit; an operator who has had a
# gate limit raised sets the pair for that role and every caller follows.
def output_ceiling(settings, role: str) -> int:
    """The most output tokens one call of `role` may ask for."""
    value = getattr(settings, f"ai_{role}_max_output_tokens", None)
    if type(value) is not int or value <= 0 or value == AI_MAX_OUTPUT_TOKENS_DEFAULT:
        return MAX_OUTPUT_TOKENS
    return value


def call_timeout_s(settings, role: str) -> float:
    """The deadline, in seconds, of one model call of `role`."""
    value = getattr(settings, f"ai_{role}_timeout_s", None)
    if type(value) is not int or value <= 0 or value == AI_CALL_TIMEOUT_S_DEFAULT:
        return MODEL_TIMEOUT_S
    return float(value)
# AI/Lit JSON bounds do not change the separate encrypted-file intake limits.
MAX_REQUEST_BYTES = 32 * 1024 * 1024
MAX_RESPONSE_BYTES = 16 * 1024 * 1024


class AIUnavailable(Exception):
    """Gate/litsearch down, or returned an unusable response."""

    code = "ai_unavailable"  # API error code (balm.core.web._map_exception)


class EgressRefused(AIUnavailable):
    """A refused egress destination is a visible degradation, never a fallback."""


class DeploymentRefused(AIUnavailable):
    """The gate answered a pinned alias from a deployment that is not the pinned one."""


class AITimeout(AIUnavailable):
    """The service was reached but did not answer within the call's deadline."""

    code = "ai_timeout"


class AITruncated(AIUnavailable):
    """The model's reply was cut off (finish_reason "length") or came back empty.
    Carries the tokens the cut-off reply used, when the gate reported them."""

    code = "ai_truncated"

    def __init__(self, message: str, *, tokens_in: int = 0, tokens_out: int = 0):
        super().__init__(message)
        self.tokens_in = tokens_in
        self.tokens_out = tokens_out


class GateStatusError(AIUnavailable):
    """The gate answered with an HTTP error status. `status` lets the reasoning
    role tell "the reasoning model is unavailable" (429 or 5xx) apart from a
    refused or malformed request (ERRATA E35)."""

    def __init__(self, status: int):
        super().__init__(f"gate returned {status}")
        self.status = status


# ERRATA E35 (amends E17 §3): when the gate reports the reasoning model
# unavailable (429 = no deployment of it is up, 5xx = the gate could not reach
# it), a reason-role call is asked once more, of the pinned text chat model. The
# reply names the model that wrote it (AIResult.model) and carries fallback_from;
# both attempts are audited. There is no fallback for a timeout, a cut-off
# answer, a refused destination, an unexpected model or deployment, a gate that
# cannot be reached (the chat model sits behind the same gate), or any other
# role. The gate's own fallbacks stay disabled on every call.
REASON_FALLBACK_STATUSES = frozenset({429, 500, 502, 503, 504})


# Plain messages for the API (never exception text, which may quote input).
ERROR_MESSAGES = {
    "ai_unavailable": "AI temporarily unavailable",
    "ai_timeout": "The AI took too long to answer. Please try again.",
    "ai_truncated": "The AI's answer was cut off before it finished. Please try again.",
}


@dataclass
class AIResult:
    text: str
    model: str
    tokens_in: int
    tokens_out: int
    model_id: str | None = None
    # The alias that was asked first and was unavailable, when this reply came
    # from the reasoning fallback (ERRATA E35); None for every ordinary reply.
    fallback_from: str | None = None


class VisionThread:
    """One conversation with the vision model, carried across calls (ERRATA E19).

    Give it to `vision()` in place of the pictures. Every call sends the whole
    conversation again: the system text, each kept turn with its pictures and
    the model's reply to it, then the new turn. The new turn is the staged
    pictures (`show`) with `lead` before them and the call's `prompt` after
    them; with nothing staged it is the prompt alone.

    The caller decides what joins the conversation. After a call that worked,
    `keep(prompt, reply)` moves the staged turn and the reply into the thread;
    after one that failed, `drop()` discards the staged pictures and the thread
    is as it was. `len(thread)` is the number of staged pictures, and iterating
    it yields them, so it can stand wherever a list of pictures is expected."""

    def __init__(self, system: str = "", *, thinking: bool = True):
        self.system = str(system or "")
        self.thinking = bool(thinking)
        self.turns: list[dict] = []     # {"role", "text"} + user turns: {"lead", "pictures"}
        self.lead = ""
        self.staged: list[tuple[str, bytes]] = []

    def show(self, pictures=(), lead: str = "") -> "VisionThread":
        """Stage the pictures of the next turn: PNG/JPEG bytes or (caption, bytes) pairs."""
        self.staged = _pictures(pictures)
        self.lead = str(lead or "")
        return self

    def keep(self, prompt: str, reply: str) -> None:
        self.turns.append({"role": "user", "lead": self.lead, "pictures": self.staged,
                           "text": str(prompt or "")})
        self.turns.append({"role": "assistant", "text": str(reply or "")})
        self.drop()

    def drop(self) -> None:
        self.staged, self.lead = [], ""

    def __len__(self) -> int:
        return len(self.staged)

    def __bool__(self) -> bool:
        return True                     # a thread with nothing staged is still a thread

    def __iter__(self):
        return iter(self.staged)

    @property
    def picture_bytes(self) -> int:
        """Bytes of every picture a call would send now: kept turns and staged."""
        kept = sum(len(data) for turn in self.turns for _cap, data in turn.get("pictures") or [])
        return kept + sum(len(data) for _cap, data in self.staged)

    def outline(self) -> list[dict]:
        """The conversation without picture bytes: [{role, text, pictures}], the
        staged turn last (text "" until its prompt is known)."""
        out = [{"role": "system", "text": self.system, "pictures": 0}] if self.system else []
        for turn in self.turns:
            text = "\n".join(x for x in (turn.get("lead"), turn["text"]) if x)
            out.append({"role": turn["role"], "text": text, "pictures": len(turn.get("pictures") or [])})
        if self.staged or self.lead:
            out.append({"role": "user", "text": self.lead, "pictures": len(self.staged)})
        return out


_BLOB = (bytes, bytearray, memoryview)


def _pictures(png) -> list[tuple[str, bytes]]:
    """One picture, or several, as [(caption, bytes)]."""
    out: list[tuple[str, bytes]] = []
    for item in ([png] if isinstance(png, _BLOB) else list(png)):
        caption, data = item if isinstance(item, tuple) and len(item) == 2 else ("", item)
        if not isinstance(caption, str) or not isinstance(data, _BLOB):
            raise ValueError("a picture is PNG bytes or a (caption, PNG bytes) pair")
        out.append((caption, data))
    return out


def _picture_parts(pictures: list[tuple[str, bytes]]) -> list[dict]:
    """Pictures as chat content parts, each caption as a text part before its
    picture. Inline data only; JPEG bytes are labelled as JPEG, all else as PNG."""
    parts: list[dict] = []
    for caption, data in pictures:
        if caption:
            parts.append({"type": "text", "text": caption})
        kind = "jpeg" if bytes(data[:3]) == b"\xff\xd8\xff" else "png"
        b64 = base64.b64encode(data).decode("ascii")
        parts.append({"type": "image_url", "image_url": {"url": f"data:image/{kind};base64,{b64}"}})
    return parts


def _picture_estimate(pictures: list[tuple[str, bytes]]) -> int:
    # base64 grows a picture by a third; 128 bytes cover its JSON wrapping
    return sum(4 * ((len(data) + 2) // 3) + len(caption.encode("utf-8")) + 128
               for caption, data in pictures)


class _GateData(dict):
    """Keep transport attribution separate from untrusted JSON body keys."""

    def __init__(self, data: dict, model_id: str | None):
        super().__init__(data)
        self.model_id = model_id


@dataclass
class LitHit:
    pmid: str
    title: str
    journal: str
    year: int
    snippet: str
    score: float


_SETTINGS = None  # configured Settings


def configure(settings) -> None:
    global _SETTINGS
    _SETTINGS = settings


def allowlist() -> set[str]:
    if _SETTINGS is None:
        return set()
    return {h.lower() for h in _SETTINGS.ai_allowlist}


def _check_allowed(url: str) -> None:
    # F-ORCH-7: an unparseable base URL is a runtime DEGRADATION (503
    # ai_unavailable through the UI), not a raw ConfigError 500. Boot-time
    # fail-closed validation for prod is untouched (Settings.validate_for_start).
    from .config import ConfigError

    try:
        hp = host_port_of(url)
    except ConfigError as e:
        raise AIUnavailable(f"AI base URL is not configured: {e}") from None
    if hp not in allowlist():
        raise EgressRefused(f"{hp} is not in ai_allowlist")
    # H2: with BALM_REQUIRE_HTTPS_EGRESS on, nothing is sent unencrypted to
    # another machine, on the first hop or after a redirect.
    if (_SETTINGS is not None and getattr(_SETTINGS, "require_https_egress", False)
            and not transport_encrypted(url)):
        raise EgressRefused(f"{hp} is not https; unencrypted transport is refused")


def _require_base(base: str, env_name: str) -> str:
    """F-ORCH-7: dev/demo installs without BALM_AI_BASE must degrade cleanly
    (AIUnavailable -> 503 ai_unavailable), never surface ConfigError."""
    if not base:
        raise AIUnavailable(f"AI service not configured ({env_name} empty)")
    return base


def _check_response_model(data: dict, model: str) -> None:
    # Missing identity is not evidence that a dedicated model pin was used.
    if data.get("model") != model:
        raise AIUnavailable("gate returned an unexpected model")
    expected = DEPLOYMENT_IDS.get(model)
    if (_SETTINGS is not None and _SETTINGS.env == "prod" and expected is not None
            and getattr(data, "model_id", None) not in expected):
        raise DeploymentRefused("gate returned an unexpected deployment")


def _completion(data: dict) -> tuple[str, int, int]:
    """Unusable provider replies degrade instead of leaking parser exceptions.

    A reply the model did not finish is never handed to a parser: finish_reason
    "length" or empty content raises AITruncated. Hidden reasoning is never
    substituted for a missing answer, for any role (ERRATA E17)."""
    try:
        choice = data["choices"][0]
        message = choice["message"]
        text = message.get("content")
        finish = choice.get("finish_reason")
        usage = data.get("usage") or {}
        t_in = usage.get("prompt_tokens", 0)
        t_out = usage.get("completion_tokens", 0)
    except (KeyError, IndexError, TypeError, AttributeError):
        raise AIUnavailable("gate returned an invalid completion") from None
    if text is not None and not isinstance(text, str):
        raise AIUnavailable("gate returned no content")
    if any(type(n) is not int or n < 0 for n in (t_in, t_out)):
        raise AIUnavailable("gate returned invalid token usage")
    if finish == "length":
        raise AITruncated("the model ran out of output budget before finishing its answer",
                          tokens_in=t_in, tokens_out=t_out)
    if text is None or not text.strip():
        raise AITruncated("the model returned no answer", tokens_in=t_in, tokens_out=t_out)
    return text, t_in, t_out


def _request(
    method: str,
    url: str,
    *,
    json_body=None,
    headers: dict | None = None,
    timeout: float = 30.0,
    parse_json: bool = True,
    local_only: bool = False,
) -> dict | str:
    """THE single outbound HTTP core (allowlist + redirect checks shared by
    _http_post and _http_get). Non-allowlisted host (direct or via redirect)
    -> EgressRefused; transport errors -> AIUnavailable; a service that was
    reached but ran past `timeout` -> AITimeout (never "not reachable")."""
    _check_allowed(url)
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
        raise AIUnavailable("invalid service timeout")
    deadline = time.monotonic() + timeout
    if json_body is not None:
        try:
            encoded = json.dumps(json_body, ensure_ascii=False, allow_nan=False).encode("utf-8")
        except (TypeError, ValueError, UnicodeError):
            raise AIUnavailable("invalid service request") from None
        if len(encoded) > MAX_REQUEST_BYTES:
            raise AIUnavailable("service request is too large")
    # Speech callers may explicitly require locality. Configured voice
    # endpoints also acquire this restriction automatically, for compatibility
    # with older callers; redirects can never downgrade it to general egress.
    if _SETTINGS is not None:
        voice_bases = (_SETTINGS.asr_base, _SETTINGS.tts_base, getattr(_SETTINGS, 'interview_speech_base', ''))
        local_only = local_only or any(base and host_port_of(base) == host_port_of(url) for base in voice_bases)
    current = url
    hdrs = dict(headers or {})
    with httpx.Client(follow_redirects=False, timeout=timeout, trust_env=False) as client:
        for _hop in range(4):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AITimeout("service time budget exhausted")
            _check_allowed(current)
            if local_only and not is_local_voice_base(current):
                raise EgressRefused("speech egress must stay loopback")
            try:
                hop_timeout = httpx.Timeout(remaining, connect=min(remaining, CONNECT_TIMEOUT_S))
                with client.stream(method, current, json=json_body, headers=hdrs, timeout=hop_timeout) as r:
                    if r.status_code in (301, 302, 303, 307, 308):
                        if _SETTINGS is not None and (interview := getattr(_SETTINGS, 'interview_speech_base', '')) and (
                                host_port_of(current) == host_port_of(interview)):
                            raise EgressRefused('interview speech does not follow redirects')
                        if isinstance(json_body, dict) and json_body.get("model") in RETRIEVAL_IDS:
                            raise EgressRefused("retrieval redirects are not allowed")
                        loc = r.headers.get("location", "")
                        if not loc:
                            raise AIUnavailable("redirect without location")
                        destination = urljoin(current, loc)
                        _check_allowed(destination)
                        if _SETTINGS is not None and (interview := getattr(_SETTINGS, 'interview_speech_base', '')) and (
                                host_port_of(destination) == host_port_of(interview)):
                            raise EgressRefused('cannot redirect into interview speech')
                        if urlsplit(destination)[:2] != urlsplit(current)[:2]:
                            # Stripping the key alone does not protect JSON
                            # replayed to another service by a 307/308.
                            if isinstance(json_body, dict) and "model" in json_body:
                                raise EgressRefused("model payload cannot change origin")
                            hdrs = {k: v for k, v in hdrs.items() if k.lower() not in ("authorization", "cookie", "proxy-authorization")}
                        current = destination
                        continue
                    if r.status_code >= 400:
                        raise GateStatusError(r.status_code)
                    content = bytearray()
                    for chunk in r.iter_bytes():
                        if time.monotonic() >= deadline:
                            raise AITimeout("service time budget exhausted")
                        if len(content) + len(chunk) > MAX_RESPONSE_BYTES:
                            raise AIUnavailable("service response is too large")
                        content.extend(chunk)
                    if not parse_json:
                        return content.decode(r.encoding or "utf-8", errors="replace")
                    try:
                        data = json.loads(content)
                    except (ValueError, UnicodeError):
                        raise AIUnavailable("gate returned non-JSON") from None
                    if not isinstance(data, dict):
                        raise AIUnavailable("gate returned an invalid JSON object")
                    return _GateData(data, r.headers.get("x-litellm-model-id"))
            except httpx.ConnectTimeout:
                # Could not even connect: that is reachability, not a slow answer.
                raise AIUnavailable("gate unreachable: ConnectTimeout") from None
            except httpx.TimeoutException as e:
                raise AITimeout(f"service did not answer in time: {type(e).__name__}") from None
            except httpx.HTTPError as e:
                raise AIUnavailable(f"gate unreachable: {type(e).__name__}") from None
    raise AIUnavailable("too many redirects")


def _http_post(
    url: str,
    *,
    json_body=None,
    headers: dict | None = None,
    timeout: float = 30.0,
    local_only: bool = False,
) -> dict:
    """POST through the choke point (CONTRACT §3)."""
    data = _request("POST", url, json_body=json_body, headers=headers,
                    timeout=timeout, local_only=local_only)
    if not isinstance(data, dict):
        raise AIUnavailable("gate returned an invalid JSON object")
    return data


def _http_get(url: str, *, headers: dict | None = None, timeout: float = 30.0,
              parse_json: bool = True, local_only: bool = False) -> dict | str:
    """GET through the same choke point (ERRATA E9 health probes). Allowlist
    and redirect rules are identical to _http_post; parse_json=False returns
    the raw text body (a liveness endpoint may answer plain text)."""
    return _request("GET", url, headers=headers, timeout=timeout,
                    parse_json=parse_json, local_only=local_only)


def _auth_header() -> dict:
    if _SETTINGS is None or not _SETTINGS.ai_key_file:
        return {}
    try:
        key = open(_SETTINGS.ai_key_file, "r", encoding="utf-8").read().strip()
    except OSError:
        return {}
    return {"Authorization": f"Bearer {key}"}


def _audit_call(user_id: str, purpose: str, model: str, latency_ms: float,
                ok: bool, t_in: int = 0, t_out: int = 0,
                fallback_from: str | None = None) -> None:
    try:
        if fallback_from:  # ERRATA E35: the reasoning fallback's call says what it stands in for
            audit.record(
                user_id,
                "ai.call",
                subject_user_id=user_id,
                meta={
                    "model": model[:64],
                    "purpose": purpose[:64],
                    "tokens_in": int(t_in),
                    "tokens_out": int(t_out),
                    "latency_ms": int(latency_ms),
                    "ok": ok,
                    "fallback_from": fallback_from[:64],
                },
            )
            return
        audit.record(
            user_id,
            "ai.call",
            subject_user_id=user_id,
            meta={
                "model": model[:64],
                "purpose": purpose[:64],
                "tokens_in": int(t_in),
                "tokens_out": int(t_out),
                "latency_ms": int(latency_ms),
                "ok": ok,
            },
        )
    except Exception:  # noqa: BLE001 — audit must never mask the AI result
        import sys

        print("balm.core.ai: audit write failed", file=sys.stderr)


class AIClient:
    def __init__(self, settings):
        self.settings = settings

    def _headers(self) -> dict:
        if _SETTINGS != self.settings:
            raise AIUnavailable("AI client not configured as active")
        return {**_auth_header(), "Cache-Control": "no-cache"}

    def _model_call(self, body: dict, model: str, *, purpose: str, user_id: str,
                    role: str = "chat", fallback_from: str | None = None,
                    timeout_s: float | None = None) -> AIResult:
        """One chat-completions call (chat, reason or vision) under ONE deadline:
        the role's (600 s unless its setting says otherwise), or `timeout_s`
        when the caller has a page waiting and asks for less. A reply from a
        deployment other than the alias's pinned one is refused and the call is
        tried once more inside the same deadline; a second refusal fails the
        call. Every attempt is audited on its own. `fallback_from` marks the
        reasoning fallback's call (ERRATA E35) in its audit rows and result."""
        budget = call_timeout_s(self.settings, role)
        if timeout_s is not None and 0 < timeout_s < budget:
            budget = float(timeout_s)
        deadline = time.monotonic() + budget
        for attempt in (1, 2):
            t0 = time.monotonic()
            try:
                remaining = deadline - t0
                if remaining <= 0:
                    raise AITimeout("service time budget exhausted")
                data = _http_post(
                    _require_base(self.settings.ai_base, "BALM_AI_BASE").rstrip("/")
                    + "/v1/chat/completions",
                    json_body=body,
                    headers=self._headers(),
                    timeout=remaining,
                )
                latency = (time.monotonic() - t0) * 1000.0
                _check_response_model(data, model)
                text, t_in, t_out = _completion(data)
                _audit_call(user_id, purpose, model, latency, True, t_in, t_out, fallback_from)
                return AIResult(text=text, model=data["model"], tokens_in=t_in, tokens_out=t_out,
                                model_id=getattr(data, "model_id", None), fallback_from=fallback_from)
            except AIUnavailable as e:
                _audit_call(user_id, purpose, model, (time.monotonic() - t0) * 1000.0, False,
                            getattr(e, "tokens_in", 0), getattr(e, "tokens_out", 0), fallback_from)
                if isinstance(e, DeploymentRefused) and attempt == 1:
                    continue
                raise
        raise AIUnavailable("model call did not complete")  # unreachable; keeps the return type total

    # ----------------------------------------------------------------- chat
    def chat(
        self,
        messages: list[dict],
        *,
        role: str = "chat",
        max_tokens: int | None = None,
        temperature: float = 0.2,
        json_mode: bool = False,
        thinking: bool | None = None,
        timeout_s: float | None = None,
        purpose: str,
        user_id: str,
    ) -> AIResult:
        """`max_tokens` None (the default) asks for the role's ceiling; a number
        is respected and never exceeds that ceiling. `thinking` False asks the
        model to answer without a thinking pass first (a transcription has
        nothing to think about, and thinking spends the output budget); None
        leaves the model's own default. `timeout_s` (chat role only) shortens
        the call's deadline below the role's, for a page that is waiting."""
        if role not in ("chat", "reason"):
            raise ValueError("chat role must be chat or reason")
        ceiling = output_ceiling(self.settings, role)
        if max_tokens is None:
            max_tokens = ceiling
        # Structured remote image URLs would make the model server fetch a
        # user-controlled destination outside this choke point. Images are
        # accepted only as inline data; text mentioning a URL is just text.
        for message in messages:
            content = message.get("content")
            if isinstance(content, list):
                for part in content:
                    if part.get("type") == "text":
                        continue
                    image = part.get("image_url", {}).get("url", "")
                    if part.get("type") != "image_url" or not image.startswith("data:image/"):
                        raise EgressRefused("remote message media is not allowed")
        model = self.settings.ai_chat_model if role == "chat" else MODELS["reason"]
        if role == "chat" and model not in CHAT_MODELS:
            raise EgressRefused("unsupported chat model pin")
        if role == "reason":
            max_tokens = max(max_tokens, 4000)  # thinking model budget
        body: dict = {
            "model": model,
            "disable_fallbacks": True,
            "messages": messages,
            "max_tokens": min(max_tokens, ceiling),  # the gate's own ceiling for this role
            "temperature": temperature,
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        if thinking is not None:
            body["chat_template_kwargs"] = {"enable_thinking": bool(thinking)}
        if role != "reason":
            return self._model_call(body, model, purpose=purpose, user_id=user_id, role=role,
                                    timeout_s=timeout_s)
        try:
            return self._model_call(body, model, purpose=purpose, user_id=user_id, role=role)
        except GateStatusError as e:
            if e.status not in REASON_FALLBACK_STATUSES:
                raise
        # ERRATA E35: the reasoning model is unavailable; ask the pinned text
        # chat model once, under its own role limits, and say so in the result.
        fallback = self.settings.ai_chat_model
        if fallback not in CHAT_MODELS:
            raise EgressRefused("unsupported chat model pin")
        body = {**body, "model": fallback,
                "max_tokens": min(body["max_tokens"], output_ceiling(self.settings, "chat"))}
        return self._model_call(body, fallback, purpose=purpose, user_id=user_id, role="chat",
                                fallback_from=model)

    # --------------------------------------------------------------- vision
    def vision(
        self,
        png,
        prompt: str,
        *,
        max_tokens: int | None = None,
        purpose: str,
        user_id: str,
    ) -> AIResult:
        """One vision request: the 512k alias, fallbacks disabled. `max_tokens`
        None asks for the vision role's ceiling.

        `png` is one PNG, or several pictures sent in order in the SAME request
        (ERRATA E18): a list whose items are PNG bytes or (caption, PNG bytes)
        pairs. A caption goes in as a text part directly before its picture, so
        the prompt can refer to "Picture 12 of 36". Thinking is off.

        `png` may also be a VisionThread (ERRATA E19): one conversation, sent
        whole on every call. Its kept turns go first, then one new user message:
        the thread's lead, its staged pictures, then `prompt`. Thinking follows
        the thread (on unless it says otherwise). The thread is not changed here:
        the caller keeps or drops the turn once it has the reply.

        A request that cannot fit under MAX_REQUEST_BYTES is refused before
        anything is encoded or sent."""
        model = self.settings.ai_vision_model
        if model != MODELS["vision"]:
            raise EgressRefused("unsupported vision model pin")
        ceiling = output_ceiling(self.settings, "vision")
        if max_tokens is None:
            max_tokens = ceiling
        thread = png if isinstance(png, VisionThread) else None
        pictures = _pictures(png)
        if not pictures and thread is None:
            raise ValueError("vision needs at least one picture")
        # The choke point holds the whole request to MAX_REQUEST_BYTES, so an
        # oversized one is refused here, unencoded.
        estimate = len(prompt.encode("utf-8")) + _picture_estimate(pictures)
        if thread is not None:
            estimate += len(thread.system.encode("utf-8")) + len(thread.lead.encode("utf-8")) + sum(
                len(str(turn.get("lead") or "").encode("utf-8")) + len(turn["text"].encode("utf-8")) + 64
                + _picture_estimate(turn.get("pictures") or []) for turn in thread.turns)
        if estimate > MAX_REQUEST_BYTES:
            _audit_call(user_id, purpose, model, 0.0, False)
            raise AIUnavailable("service request is too large")
        if thread is None:
            messages = [{"role": "user",
                         "content": [{"type": "text", "text": prompt}] + _picture_parts(pictures)}]
        else:
            messages = [{"role": "system", "content": thread.system}] if thread.system else []
            for turn in [*thread.turns, {"role": "user", "lead": thread.lead, "pictures": pictures,
                                         "text": prompt}]:
                if turn["role"] != "user" or not (turn.get("pictures") or turn.get("lead")):
                    messages.append({"role": turn["role"], "content": turn["text"]})
                    continue
                lead = [{"type": "text", "text": turn["lead"]}] if turn.get("lead") else []
                messages.append({"role": "user", "content": lead + _picture_parts(turn["pictures"])
                                 + [{"type": "text", "text": turn["text"]}]})
        body = {
            "model": model,
            "disable_fallbacks": True,
            "max_tokens": min(max_tokens, ceiling),  # the gate's own ceiling for this role
            "messages": messages,
            "chat_template_kwargs": {"enable_thinking": bool(thread is not None and thread.thinking)},
        }
        return self._model_call(body, model, purpose=purpose, user_id=user_id, role="vision")

    def semantic_embed(self, texts: list[str], *, purpose: str, user_id: str) -> list[list[float]]:
        """The persistent index requires explicit indices and a fixed vector space."""
        return self._retrieve(texts, None, purpose, user_id)

    def rerank(self, query: str, documents: list[str], *, purpose: str, user_id: str) -> list[float]:
        """Return scores in caller order, never response order or echoed content."""
        if not isinstance(query, str) or not query.strip() or len(query) > 2000:
            raise AIUnavailable("invalid rerank query")
        return self._retrieve(documents, query, purpose, user_id)

    def _retrieve(self, texts, query, purpose, user_id):
        from .config import is_loopback_base
        embed = query is None
        model = MODELS["embed" if embed else "rerank"]
        t0 = time.monotonic()
        ok = False
        tokens = 0
        try:
            if not isinstance(texts, list) or not 1 <= len(texts) <= 24 or not all(
                    isinstance(t, str) and 0 < len(t) <= 2200 for t in texts):
                raise AIUnavailable("invalid retrieval batch")
            base = _require_base(self.settings.ai_base, "BALM_AI_BASE").rstrip("/")
            _check_allowed(base)
            # Only the already-authorized local service or a local relay. No
            # hostname provided by the browser, external provider or redirects.
            if not is_loopback_base(base):
                raise EgressRefused("Atlas requires the local model gate")
            headers = self._headers()
            if not headers.get("Authorization"):
                raise AIUnavailable("retrieval credential unavailable")
            headers["Cache-Control"] = "no-store, no-cache"
            payload = {"model": model, "disable_fallbacks": True}
            if embed:
                payload.update(input=texts)
            else:
                payload.update(query=query, documents=texts, top_n=len(texts))
            data = _http_post(base + ("/v1/embeddings" if embed else "/v1/rerank"),
                              json_body=payload, headers=headers, timeout=18.0)
            # The Cohere response does not always include a model name.
            if getattr(data, "model_id", None) != RETRIEVAL_IDS[model]:
                raise DeploymentRefused("unverified retrieval deployment")
            if embed or "model" in data:
                _check_response_model(data, model)
            rows = data.get("data" if embed else "results")
            if not isinstance(rows, list) or len(rows) != len(texts):
                raise AIUnavailable("invalid retrieval result count")
            results = [None] * len(texts)
            for row in rows:
                i = row.get("index") if isinstance(row, dict) else None
                if type(i) is not int or not 0 <= i < len(results) or results[i] is not None:
                    raise AIUnavailable("invalid retrieval index")
                if embed:
                    v = row.get("embedding")
                    if not (isinstance(v, list) and len(v) == ATLAS_DIM and all(
                            type(x) in (int, float) and math.isfinite(x) for x in v)
                            and 0 < math.hypot(*v) < math.inf and any(v[:512])):
                        raise AIUnavailable("invalid embedding")
                    results[i] = v
                else:
                    val = row.get("relevance_score")
                    if type(val) not in (int, float) or not math.isfinite(val) or not 0 <= val <= 1:
                        raise AIUnavailable("invalid rerank score")
                    results[i] = float(val)
            units = (data.get("usage") or {}).get("prompt_tokens") if embed else (
                ((data.get("meta") or {}).get("billed_units") or {}).get("total_tokens"))
            if type(units) is int and 0 < units < 100000000:
                tokens = units
            ok = True
            return results
        except (KeyError, ValueError, AttributeError, TypeError, OverflowError):
            raise AIUnavailable("invalid retrieval response") from None
        finally:
            _audit_call(user_id, purpose, model, (time.monotonic() - t0)*1000, ok, tokens, 0)

    # ---------------------------------------------------------------- embed
    def embed(
        self, texts: list[str], *, purpose: str, user_id: str
    ) -> list[list[float]]:
        model = MODELS["embed"]
        t0 = time.monotonic()
        try:
            data = _http_post(
                _require_base(self.settings.ai_base, "BALM_AI_BASE").rstrip("/")
                + "/v1/embeddings",
                json_body={"model": model, "input": list(texts), "disable_fallbacks": True},
                headers=self._headers(),
            )
            _check_response_model(data, model)
            latency = (time.monotonic() - t0) * 1000.0
            vectors = []
            try:
                vectors = [d["embedding"] for d in data["data"]]
                valid = (len(vectors) == len(texts) and all(
                    isinstance(v, list) and v and all(type(n) in (int, float) and math.isfinite(n) for n in v)
                    and len(v) == len(vectors[0]) for v in vectors))
            except (KeyError, TypeError, ValueError, OverflowError):
                valid = False
            if not valid:
                raise AIUnavailable("gate returned invalid embeddings")
            _audit_call(user_id, purpose, model, latency, True, len(texts), 0)
            return vectors
        except AIUnavailable:
            _audit_call(user_id, purpose, model, (time.monotonic() - t0) * 1000.0, False)
            raise


def _yr(v) -> int:
    s = str(v or "")[:4]
    return int(s) if s.isdigit() else 0


# The longest passage of a paper one literature hit carries, in characters. The
# service returns a paper in passages, not whole: its title is one, its
# abstract is one (a very long abstract comes in two that overlap), a section
# of full text is one or more. It cuts at about 2,500 characters and finishes
# the sentence. Of 577 passages returned to 15 searches on 2026-11-10 the
# longest abstract was 2,634 characters and the longest passage of all, a
# section of full text, 3,166; 161 were over 512. 4,000 carries every one of
# them whole and still bounds a hit: a search of k hits holds at most
# k x 4,000 characters of passage text. (The limit used to be 512, which kept
# the opening of an abstract and dropped its results. A caller that wants
# less cuts the passage itself.)
LIT_PASSAGE_MAX = 4000


def _parse_hits(data: dict, k: int) -> list[LitHit]:
    # Engine hits carry bibliographic fields under 'provenance'; top level is
    # kept as fallback for older/other engine shapes (hotpatch 2026-11-08).
    hits = []
    try:
        for h in data.get("hits", [])[:k]:
            prov = h.get("provenance") if isinstance(h.get("provenance"), dict) else {}
            hits.append(
                LitHit(
                    pmid=str(prov.get("pmid") or h.get("pmid")
                             or h.get("doc_id") or "")[:32],
                    title=str(prov.get("title") or h.get("title") or "")[:256],
                    journal=str(prov.get("journal") or h.get("journal") or "")[:128],
                    year=_yr(prov.get("pub_date") or h.get("year")),
                    snippet=str(h.get("text") or h.get("snippet")
                                or prov.get("abstract") or "")[:LIT_PASSAGE_MAX],
                    score=float(h.get("rerank_score") or h.get("score")
                                or h.get("fused_score") or 0.0),
                )
            )
    except (TypeError, AttributeError, ValueError, OverflowError):
        raise AIUnavailable("literature returned invalid hits") from None
    return hits


def _audit_lit(action: str, user_id: str, purpose: str, t0: float, ok: bool,
               extra: dict | None = None) -> None:
    """lit.* audit event (best effort; audit must never mask the result)."""
    try:
        meta = {
            "purpose": purpose[:64],
            "latency_ms": int((time.monotonic() - t0) * 1000.0),
            "ok": ok,
        }
        if extra:
            for key in ("hits",):
                if key in extra:
                    meta[key] = int(extra[key])
        audit.record(user_id, action, subject_user_id=user_id, meta=meta)
    except audit.AuditMetaError:
        pass


LIT_TIMEOUT_S = 45.0  # operator-directed 2026-11-08: measured litsearch search
# latency is 17-25 s (CPU cross-encoder rerank + brute-force vec0 KNN);
# the 30 s default left no margin.


class LitClient:
    """CONTRACT §3 literature client. Every method goes through the single
    egress choke point, audits a lit.* event, and degrades to AIUnavailable
    (503 ai_unavailable) instead of ever raising ConfigError (F-ORCH-7)."""

    def __init__(self, settings):
        self.settings = settings

    def _base(self) -> str:
        return _require_base(self.settings.lit_base, "BALM_LIT_BASE").rstrip("/")

    def search(
        self, query: str, *, k: int = 10, user_id: str, purpose: str,
        timeout: float = LIT_TIMEOUT_S,
    ) -> list[LitHit]:
        t0 = time.monotonic()
        try:
            data = _http_post(
                self._base() + "/search",
                json_body={"query": query, "k": k},
                timeout=timeout,
            )
            hits = _parse_hits(data, k)
            _audit_lit("lit.search", user_id, purpose, t0, True,
                       {"hits": len(hits)})
            return hits
        except AIUnavailable:
            _audit_lit("lit.search", user_id, purpose, t0, False, {"hits": 0})
            raise

    def doc(self, doc_id: str, *, user_id: str, purpose: str,
             timeout: float = LIT_TIMEOUT_S) -> dict:
        """One document by doc_id (litsearch GET /doc/{doc_id})."""
        t0 = time.monotonic()
        try:
            data = cast(dict, _http_get(self._base() + "/doc/" + quote(doc_id, safe=""),
                                        timeout=timeout))
            _audit_lit("lit.doc", user_id, purpose, t0, True)
            return data
        except AIUnavailable:
            _audit_lit("lit.doc", user_id, purpose, t0, False)
            raise

    def similar(
        self, doc_id: str, *, k: int = 10, user_id: str, purpose: str,
        timeout: float = LIT_TIMEOUT_S
    ) -> list[LitHit]:
        """Papers similar to a document (litsearch POST /similar)."""
        t0 = time.monotonic()
        try:
            data = _http_post(
                self._base() + "/similar",
                json_body={"doc_id": doc_id, "k": k},
                timeout=timeout,
            )
            hits = _parse_hits(data, k)
            _audit_lit("lit.similar", user_id, purpose, t0, True,
                       {"hits": len(hits)})
            return hits
        except AIUnavailable:
            _audit_lit("lit.similar", user_id, purpose, t0, False,
                       {"hits": 0})
            raise

    def cite(
        self, doc_id: str, *, fmt: str = "bibtex", user_id: str, purpose: str,
        timeout: float = LIT_TIMEOUT_S
    ) -> str:
        """Citation for one document (litsearch GET /cite/{doc_id}?format=).
        Returns a known string field of the JSON response, else the raw
        text body."""
        t0 = time.monotonic()
        try:
            url = (
                self._base() + "/cite/" + quote(doc_id, safe="")
                + "?format=" + quote(fmt, safe="")
            )
            raw = _http_get(url, parse_json=False, timeout=timeout)
            if not isinstance(raw, str):  # parse_json=False returns text
                raw = ""
            try:
                data = json.loads(raw)
            except ValueError:
                data = {}
            if not isinstance(data, dict):
                raise AIUnavailable("literature returned an invalid citation")
            text = next(
                (data[k] for k in ("citation", "text", "bibtex", "ama",
                                   "result") if isinstance(data.get(k), str)),
                None,
            )
            out = text if text is not None else raw
            _audit_lit("lit.cite", user_id, purpose, t0, True)
            return out
        except AIUnavailable:
            _audit_lit("lit.cite", user_id, purpose, t0, False)
            raise

    def stats(self, *, user_id: str, purpose: str,
              timeout: float = LIT_TIMEOUT_S) -> dict:
        """Corpus stats (litsearch GET /stats)."""
        t0 = time.monotonic()
        try:
            data = cast(dict, _http_get(self._base() + "/stats", timeout=timeout))
            _audit_lit("lit.stats", user_id, purpose, t0, True)
            return data
        except AIUnavailable:
            _audit_lit("lit.stats", user_id, purpose, t0, False)
            raise
