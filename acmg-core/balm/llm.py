"""OpenAI-compatible LLM client. Every call is logged by Ezra. Endpoint-agnostic
(LiteLLM on the-runtime-host by default). Handles a local model <think> blocks and code-fenced JSON."""
from __future__ import annotations

import json
import re
import time
from typing import Any, Optional

import httpx

from .config import CONFIG, Config
from .scribe import Scribe

_THINK = re.compile(r"<think>.*?</think>", re.DOTALL)


def extract_json(s: str) -> str:
    s = _THINK.sub("", s).strip()
    if s.startswith("```"):
        # ```json ... ```  ->  inner
        parts = s.split("```")
        if len(parts) >= 2:
            s = parts[1]
            if s.lstrip().lower().startswith("json"):
                s = s.lstrip()[4:]
            s = s.strip()
    a = s.find("{")
    b = s.rfind("}")
    if a != -1 and b != -1 and b > a:
        return s[a : b + 1]
    return s


class LLMClient:
    def __init__(self, scribe: Optional[Scribe] = None, cfg: Config = CONFIG):
        self.cfg = cfg
        self.scribe = scribe
        self._client = httpx.Client(timeout=cfg.timeout_s)

    def chat(
        self,
        model: str,
        system: str,
        user: str,
        *,
        role: str = "",
        temperature: float = 0.2,
        json_mode: bool = False,
        max_tokens: int = 2048,
    ) -> str:
        body: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        url = self.cfg.base_url.rstrip("/") + "/chat/completions"
        headers = {"Authorization": f"Bearer {self.cfg.api_key}"} if self.cfg.api_key else {}
        t0 = time.time()
        resp = self._client.post(url, json=body, headers=headers)
        resp.raise_for_status()
        data = resp.json()
        msg = data["choices"][0]["message"]
        # Thinking models may return content=None with the text in reasoning_content.
        content = msg.get("content") or msg.get("reasoning_content") or ""
        if self.scribe:
            self.scribe.log(
                "llm_call",
                {
                    "role": role,
                    "model": model,
                    "served_model_id": resp.headers.get("x-litellm-model-id"),
                    "system": system,
                    "user": user,
                    "temperature": temperature,
                    "json_mode": json_mode,
                    "latency_s": round(time.time() - t0, 2),
                    "response": content,
                    "usage": data.get("usage"),
                },
            )
        return content

    def chat_json(
        self,
        model: str,
        system: str,
        user: str,
        *,
        role: str = "",
        temperature: float = 0.1,
        max_tokens: int = 3072,
        retries: int = 2,
    ) -> Any:
        last_err: Optional[Exception] = None
        for attempt in range(retries + 1):
            suffix = "" if attempt == 0 else "\n\nReturn ONLY valid JSON. No prose, no markdown."
            raw = self.chat(
                model, system, user + suffix,
                role=role, temperature=temperature, json_mode=True, max_tokens=max_tokens,
            )
            try:
                return json.loads(extract_json(raw))
            except Exception as e:  # noqa: BLE001
                last_err = e
        raise ValueError(f"LLM returned no valid JSON after {retries + 1} attempts: {last_err}")
