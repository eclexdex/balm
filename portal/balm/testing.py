"""balm.testing — the shared test harness (CONTRACT §11).

make_harness(lanes=[...]) -> Harness(client, login(role) -> AuthedClient,
fake_ai, fake_lit, settings, tmpdir). Real app, real auth internals, temp
data dir + temp master key; AI/lit fakes are injected into app.state.
"""
from __future__ import annotations

import atexit
import os
import secrets
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path

from starlette.testclient import TestClient

from balm.core import ai as ai_mod
from balm.core import auth as auth_mod
from balm.core import consent as consent_mod
from balm.core import db as db_mod
from balm.core import jobs as jobs_mod
from balm.core import sessions as sessions_mod
from balm.core.config import Settings
from balm.core.web import create_app


@dataclass
class AIResult:
    text: str
    model: str
    tokens_in: int
    tokens_out: int


@dataclass
class LitHit:
    pmid: str
    title: str
    journal: str
    year: int
    snippet: str
    score: float


class FakeAI:
    """Scripted replies; records every call (CONTRACT §3 fakes).

    Replies are taken in the order they were scripted. A caller that makes
    several calls at the same time (the swarm runs the calls of one round in
    parallel) cannot rely on that order, so a scripted reply may name the call
    it is for: add_script(text, purpose="swarm.agent.labs") is given only to a
    call with that purpose, and such a call takes the first reply scripted for
    its purpose before any unnamed one. Unnamed replies keep their order."""

    def __init__(self):
        self.calls: list[dict] = []
        self.script: list[dict] = []
        self.default_text = "FAKE-AI-REPLY"
        self.fail_next = False
        self._lock = threading.Lock()

    def add_script(self, text: str, **kw) -> "FakeAI":
        self.script.append({"text": text, **kw})
        return self

    def _pop(self, method: str, purpose: str | None = None) -> dict:
        with self._lock:
            for i, entry in enumerate(self.script):
                if entry.get("purpose") is not None and entry["purpose"] == purpose:
                    return self.script.pop(i)
            for i, entry in enumerate(self.script):
                if entry.get("purpose") is None:
                    return self.script.pop(i)
        return {"text": self.default_text}

    def _record(self, method: str, **kw) -> None:
        self.calls.append({"method": method, **kw})

    @staticmethod
    def _scripted_failure(s: dict) -> Exception:
        """add_script(text, fail=True | "timeout" | "truncated"): the failure the
        real client would raise at exactly this position in the queue."""
        kind = s.get("fail")
        text = str(s.get("text") or "fake gate down (scripted)")
        if kind == "timeout":
            return ai_mod.AITimeout(text)
        if kind == "truncated":
            return ai_mod.AITruncated(text, tokens_in=s.get("tokens_in", 0),
                                      tokens_out=s.get("tokens_out", 0))
        return ai_mod.AIUnavailable(text)

    def chat(self, messages, *, role="chat", max_tokens=ai_mod.MAX_OUTPUT_TOKENS, temperature=0.2,
             json_mode=False, thinking=None, timeout_s=None, purpose, user_id) -> AIResult:
        self._record("chat", messages=messages, role=role, purpose=purpose,
                     user_id=user_id, json_mode=json_mode, max_tokens=max_tokens,
                     thinking=thinking, timeout_s=timeout_s)
        if self.fail_next:
            self.fail_next = False
            raise ai_mod.AIUnavailable("fake gate down")
        s = self._pop("chat", purpose)
        if s.get("fail"):  # a scripted failure at exactly this position in the queue
            raise self._scripted_failure(s)
        model = s.get("model") or ai_mod.MODELS.get(role, "chat-model")
        return AIResult(text=s["text"], model=model,
                        tokens_in=s.get("tokens_in", 12),
                        tokens_out=s.get("tokens_out", 6))

    def vision(self, png, prompt, *, max_tokens=ai_mod.MAX_OUTPUT_TOKENS, purpose, user_id) -> AIResult:
        self._record("vision", prompt=prompt, purpose=purpose, user_id=user_id,
                     png_len=len(png), max_tokens=max_tokens)
        if self.fail_next:
            self.fail_next = False
            raise ai_mod.AIUnavailable("fake gate down")
        s = self._pop("vision", purpose)
        if s.get("fail"):
            raise self._scripted_failure(s)
        return AIResult(text=s["text"], model=s.get("model", ai_mod.MODELS["vision"]),
                        tokens_in=s.get("tokens_in", 100),
                        tokens_out=s.get("tokens_out", 50))

    def embed(self, texts, *, purpose, user_id) -> list:
        self._record("embed", texts=list(texts), purpose=purpose, user_id=user_id)
        if self.fail_next:
            self.fail_next = False
            raise ai_mod.AIUnavailable("fake gate down")
        return [[0.1, 0.2, 0.3, 0.4] for _ in texts]


class FakeLit:
    """Fixed hits (CONTRACT §3 fakes)."""

    def __init__(self):
        self.calls: list[dict] = []
        self.hits = [
            LitHit(pmid="00000001", title="Synthetic study of placeholder imaging",
                   journal="Journal of Tests", year=2026,
                   snippet="A wholly synthetic citation used by the harness.",
                   score=0.97),
            LitHit(pmid="00000002", title="Fabricated labs reference ranges",
                   journal="Mock Letters", year=2025,
                   snippet="Another fake citation; never a real patient fact.",
                   score=0.91),
        ]
        self.fail_next = False

    def search(self, query, *, k=10, user_id, purpose) -> list:
        self.calls.append({"query": query, "k": k, "user_id": user_id,
                           "purpose": purpose})
        if self.fail_next:
            self.fail_next = False
            raise ai_mod.AIUnavailable("fake litsearch down")
        return self.hits[:k]


class AuthedClient:
    """Sends cookie + CSRF + Origin automatically (CONTRACT §11)."""

    def __init__(self, client: TestClient, settings: Settings, user: dict,
                 sid: str, csrf: str):
        self._c = client
        self.settings = settings
        self.user = user
        self.sid = sid
        self.csrf = csrf

    def _headers(self, extra: dict | None = None) -> dict:
        h = {
            "Cookie": f"__Host-balm_s={self.sid}",
            "X-BALM-CSRF": self.csrf,
            "Origin": self.settings.public_origin,
        }
        if extra:
            h.update(extra)
        return h

    def get(self, path: str, **kw):
        kw.setdefault("headers", {})
        kw["headers"].update({"Cookie": f"__Host-balm_s={self.sid}"})
        return self._c.get(path, **kw)

    def post(self, path: str, *, json=None, **kw):
        return self._c.post(path, json=json, headers=self._headers(kw.pop("headers", None)), **kw)

    def put(self, path: str, *, json=None, **kw):
        return self._c.put(path, json=json, headers=self._headers(kw.pop("headers", None)), **kw)

    def delete(self, path: str, **kw):
        return self._c.delete(path, headers=self._headers(kw.pop("headers", None)), **kw)

    def upload(self, path: str, files: list, **kw):
        return self._c.post(path, files=files,
                            headers=self._headers(kw.pop("headers", None)), **kw)

    def raw_post(self, path: str, *, headers: dict | None = None, **kw):
        """POST without the automatic cookie/CSRF/Origin (negative tests)."""
        return self._c.post(path, headers=headers or {}, **kw)


@dataclass
class Harness:
    client: TestClient
    fake_ai: FakeAI
    fake_lit: FakeLit
    settings: Settings
    tmpdir: Path
    app: object = None
    _users: dict = field(default_factory=dict)
    _closed: bool = False

    # -------------------------------------------------- login(role)
    def login(self, role: str = "member", email: str | None = None,
              consents: tuple = consent_mod.SCOPES) -> AuthedClient:
        email = (email or f"{role}-{secrets.token_hex(4)}@example.test").lower()
        existing = auth_mod.user_by_email(email)
        if existing is None:
            user = auth_mod._create_user(email, role, f"Test {role}",
                                         "correct-horse-battery-9")
        else:
            user = existing
        con = db_mod.get_db()
        with db_mod.tx(con):
            con.execute("UPDATE users SET totp_enrolled=1 WHERE id=?",
                        (user["id"],))
        user = auth_mod.user_by_email(email)
        for scope in consents:
            consent_mod.set_consent(user["id"], scope, True, actor_id=user["id"])
        s = sessions_mod.create(user["id"],
                                idle_s=self.settings.session_idle_s,
                                abs_s=self.settings.session_abs_s)
        ac = AuthedClient(self.client, self.settings, dict(user), s["id"], s["csrf"])
        self._users[email] = ac
        return ac

    def admin(self) -> AuthedClient:
        return self.login("admin")

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        atexit.unregister(self.close)
        try:
            self.client.__exit__(None, None, None)
        except Exception:
            pass
        jobs_mod.stop()
        db_mod.close_all()
        import shutil

        if os.environ.get("BALM_KEEP_HARNESS") != "1":
            shutil.rmtree(self.tmpdir, ignore_errors=True)


def make_harness(lanes=None) -> Harness:
    tmpdir = Path(tempfile.mkdtemp(prefix="balm-harness-"))
    data_dir = tmpdir / "data"
    data_dir.mkdir(parents=True)
    key_file = tmpdir / "master.key"
    key_file.write_bytes(secrets.token_bytes(32))
    os.chmod(key_file, 0o400)
    settings = Settings(
        env="test",
        data_dir=str(data_dir),
        master_key_file=str(key_file),
        bind_host="127.0.0.1",
        bind_port=18801,
        public_origin="http://testserver",
        ai_base="http://ai-gate.test:8443",
        lit_base="http://lit.test:8443",
        ai_allowlist=("ai-gate.test:8443", "lit.test:8443"),
        upload_max_mb=8,
        session_idle_s=1800,
        session_abs_s=43200,
    )
    fake_ai, fake_lit = FakeAI(), FakeLit()
    app = create_app(settings, lanes=lanes if lanes is not None else [])
    app.state.ai = fake_ai
    app.state.lit = fake_lit
    client = TestClient(app)
    client.__enter__()  # run lifespan (migrations, jobs workers)
    h = Harness(client=client, fake_ai=fake_ai, fake_lit=fake_lit,
                settings=settings, tmpdir=tmpdir, app=app)
    atexit.register(h.close)
    return h
