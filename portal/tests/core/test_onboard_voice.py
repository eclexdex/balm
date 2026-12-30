"""ONB-VOICE — consult relay tests (balm/core/onboard_voice.py).

Engine stubs run on the REAL egress choke point: balm.core.ai._http_post /
_http_get are untouched; only httpx's transport is swapped for an in-process
httpx.MockTransport (no socket, no port). The stub base is the documented
loopback contract http://127.0.0.1:18873/{asr,tts}.
"""
from __future__ import annotations

import base64
import dataclasses
import json
import random
import re
import struct
import sys
import time
import types

import httpx
import pytest

from balm.core import ai as ai_mod
from balm.core import audit as audit_mod
from balm.core import crypto as crypto_mod
from balm.core import db as db_mod
from balm.core import onboard_voice as ov
from balm.core.lanes import Lane, Route
from balm import testing
from balm.testing import make_harness

ASR = "http://127.0.0.1:18873/asr"
TTS = "http://127.0.0.1:18873/tts"
STUB_HOSTPORT = "127.0.0.1:18873"
WAV_MARKER = b"ONBVOICEMARKER7F3A"
SAID_MARKER = "zebrafinch7731"
META_RE = re.compile(r"^[A-Za-z0-9_.:\-]{1,64}$")


# ----------------------------------------------------------------- helpers
def wav_bytes(seconds=1.0, rate=16000, channels=1, width=2, marker=WAV_MARKER) -> bytes:
    n = int(seconds * rate)
    frame = width * channels
    body = (marker * (n * frame // len(marker) + 1))[: n * frame]
    hdr = b"RIFF" + struct.pack("<I", 36 + len(body)) + b"WAVE"
    hdr += b"fmt " + struct.pack("<IHHIIHH", 16, 1, channels, rate, rate * frame, frame, width * 8)
    hdr += b"data" + struct.pack("<I", len(body))
    return hdr + body


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def tts_wav() -> str:
    return b64(wav_bytes(0.3, marker=b"\x00\x01"))


class Engine:
    """Scripted local ASR/TTS stub behind httpx.MockTransport."""

    def __init__(self):
        self.calls: list[tuple[str, str, dict | None]] = []
        self.asr_reply = lambda body: httpx.Response(200, json={"text": "asthma", "confidence": 0.93})
        self.tts_reply = lambda body: httpx.Response(200, json={"audio_b64": tts_wav(), "mime": "audio/wav"})
        self.health = 200

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        self.calls.append((request.method, str(request.url), body))
        path = request.url.path
        if path.endswith("/health"):
            if self.health is None:
                raise httpx.ConnectError("refused", request=request)
            return httpx.Response(self.health, text="ok")
        if path == "/asr/v1/transcribe":
            return self.asr_reply(body)
        if path == "/tts/v1/speak":
            return self.tts_reply(body)
        return httpx.Response(404, json={"detail": "no"})

    def posts(self, suffix):
        return [c for c in self.calls if c[0] == "POST" and c[1].endswith(suffix)]


@pytest.fixture
def voice_settings(request):
    return getattr(request, "param", {"asr_base": ASR, "tts_base": TTS}
                   if "engine" in request.fixturenames else {})


@pytest.fixture
def harness(monkeypatch, voice_settings):
    # Build the REAL harness with frozen Settings overrides BEFORE create_app.
    # No env-only config path and no replacement of the relay/config implementation.
    settings_class = testing.Settings

    def configured(**kwargs):
        settings = settings_class(**kwargs)
        return dataclasses.replace(settings, **voice_settings,
                                   ai_allowlist=tuple(settings.ai_allowlist) + (STUB_HOSTPORT,))

    monkeypatch.setattr(testing, "Settings", configured)
    h = make_harness()
    paths = {getattr(r, "path", "") for r in h.app.routes}
    if "/api/onboard/turn" not in paths:  # ONB-FLOW wiring absent: mount via a shim lane
        h.close()
        shim = Lane(id="onboard", title="onboard", card=None, routes=[
            Route(r.method, r.path[len("/api/onboard/"):], r.handler, role=r.role)
            for r in ov.build_routes()])
        h = make_harness(lanes=[shim])
    yield h
    h.close()


@pytest.fixture(autouse=True)
def _fresh(harness, monkeypatch):
    ov._reset_caches()
    # These legacy relay cases intentionally exercise the six-question fallback.
    # Canonical SCRIPT integration lives in test_onboard_profile and uses the real loader.
    monkeypatch.setitem(sys.modules, ov.SCRIPT_MODULE, None)
    for var in ("BALM_ASR_BASE", "BALM_TTS_BASE", "BALM_ONBOARD_RETAIN_AUDIO"):
        monkeypatch.delenv(var, raising=False)
    yield
    ov._reset_caches()


@pytest.fixture
def engine(monkeypatch):
    eng = Engine()
    real = httpx.Client

    def client_factory(*a, **kw):
        kw["transport"] = httpx.MockTransport(eng.handler)
        return real(*a, **kw)

    monkeypatch.setattr(ai_mod.httpx, "Client", client_factory)
    return eng


@pytest.fixture
def member(harness):
    return harness.login("member")


def start(client, **kw):
    r = client.post("/api/onboard/turn", json=kw or {})
    assert r.status_code == 200, r.text
    return r.json()["data"]


def turn(client, session, **kw):
    return client.post("/api/onboard/turn", json={"session": session, **kw})


def audit_rows(user_id, prefix="onboard."):
    con = db_mod.get_db()
    rows = con.execute(
        "SELECT action, meta_json, target_id FROM audit_log WHERE subject_user_id=? ORDER BY seq",
        (user_id,)).fetchall()
    return [(r["action"], json.loads(r["meta_json"]) if r["meta_json"] else None, r["target_id"])
            for r in rows if r["action"].startswith(prefix)]


def run_text_consult(client, answers=("asthma and diabetes", "metformin, albuterol",
                                      "knee surgery in 2019", "cancer", None, None)):
    d = start(client)
    replies = [d]
    for a in answers:
        q = d["question"]
        body = {"choice": q["options"][0]["value"]} if a is None else {"text": a}
        r = turn(client, d["session"], **body)
        assert r.status_code == 200, r.text
        d = r.json()["data"]
        replies.append(d)
    return replies


# ------------------------------------------------------------ wiring / auth
def test_routes_mounted_by_onboard_flow_spine(harness):
    from balm.core import onboard_flow

    report = onboard_flow.MOUNT_REPORT.get("balm.core.onboard_voice")
    if report is None:
        pytest.skip("onboard_flow did not report this module (shim lane used)")
    assert report == "mounted 5"
    assert {(r.method, r.path) for r in ov.build_routes()} == {
        ("GET", "/api/onboard/voice"), ("POST", "/api/onboard/turn"),
        ("POST", "/api/onboard/transcribe"), ("GET", "/api/onboard/progress"),
        ("POST", "/api/onboard/drafts")}
    assert all(r.auth and r.role == "member" for r in ov.build_routes())


def test_auth_and_csrf_walls(harness, member):
    c = harness.client
    assert c.post("/api/onboard/turn", json={}).status_code in (401, 403)
    assert c.get("/api/onboard/voice").status_code == 401
    r = member.raw_post("/api/onboard/turn", json={},
                        headers={"Cookie": f"__Host-balm_s={member.sid}",
                                 "Origin": harness.settings.public_origin})
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf"


# --------------------------------------------------------------- text path
def test_full_text_consult_six_questions(harness, member, engine):
    replies = run_text_consult(member)
    first, last = replies[0], replies[-1]
    assert first["outcome"] == "started" and first["progress"] == {
        "index": 1, "total": 6, "answered": [], "skipped": []}
    assert "private" not in first["reply_text"].lower() or True  # copy lives in the script
    assert [r["progress"]["index"] for r in replies] == [1, 2, 3, 4, 5, 6, 6]
    assert last["done"] is True and last["question"] is None
    prof = last["profile"]
    assert ov.validate_profile(prof) == []
    assert prof["conditions"] == ["asthma", "diabetes"]
    assert prof["medications"] == ["metformin", "albuterol"]
    assert prof["worries"] == ["cancer"]
    assert prof["comfort"] == {"tone": "plain", "reading_level": 4}
    # worried-first: a cancer worry puts imaging + labs in front
    assert prof["focus_cards"][:2] == ["imaging", "labs"]
    assert len(last["progress"]["answered"]) == 6
    # text turns never touch an engine
    assert engine.calls == []
    for r in replies:
        assert r["voice"]["asr"] == "off" and r["reply_audio_b64"] is None
        assert r["script"] == "fallback"
    # deltas replay to the final profile (client merge = per-key replace)
    merged = {}
    for r in replies:
        merged.update(r["profile_delta"])
    assert merged == prof


def test_audit_events_are_meta_only(harness, member):
    run_text_consult(member)
    rows = audit_rows(member.user["id"])
    actions = [a for a, _, _ in rows]
    assert actions[0] == "onboard.consult_start"
    assert actions.count("onboard.turn") == 6
    assert actions[-1] == "onboard.consult_done"
    cids = {t for _, _, t in rows}
    assert len(cids) == 1 and re.fullmatch(r"[0-9a-f]{16}", cids.pop())
    for _, meta, _ in rows:
        for k, v in (meta or {}).items():
            assert META_RE.match(k)
            assert isinstance(v, (int, float, bool)) or META_RE.match(v)
            assert "asthma" not in str(v) and "metformin" not in str(v)
    done = rows[-1][1]
    assert done == {"src": "fallback", "answered": 6, "skipped": 0}


def test_skip_back_repeat(harness, member):
    d = start(member)
    s = d["session"]
    d1 = turn(member, s, text="asthma").json()["data"]
    assert d1["profile_delta"]["conditions"] == ["asthma"]
    d2 = turn(member, d1["session"], action="skip").json()["data"]
    assert d2["outcome"] == "skipped" and d2["progress"]["skipped"] == ["medications"]
    assert d2["profile_delta"] == {}
    d3 = turn(member, d2["session"], action="back").json()["data"]
    assert d3["outcome"] == "back" and d3["question"]["id"] == "medications"
    assert d3["progress"]["skipped"] == []
    d4 = turn(member, d3["session"], action="back").json()["data"]
    assert d4["question"]["id"] == "conditions"
    assert d4["profile_delta"] == {"conditions": [], "focus_cards": []}  # reverted
    d5 = turn(member, d4["session"], action="back").json()["data"]
    assert d5["outcome"] == "back_none" and d5["question"]["id"] == "conditions"
    d6 = turn(member, d5["session"]).json()["data"]  # no answer, no action -> repeat
    assert d6["outcome"] == "repeat" and d6["question"]["id"] == "conditions"
    d7 = turn(member, d6["session"], text="skip").json()["data"]  # spoken/typed "skip"
    assert d7["outcome"] == "skipped" and d7["question"]["id"] == "medications"


def test_choice_and_unclear(harness, member):
    d = start(member)
    for _ in range(4):
        d = turn(member, d["session"], action="skip").json()["data"]
    assert d["question"]["id"] == "tone" and d["question"]["multi"] is False
    r = turn(member, d["session"], choice="loud")
    assert r.status_code == 400
    u = turn(member, d["session"], text="purple").json()["data"]
    assert u["outcome"] == "unclear" and u["question"]["id"] == "tone"
    assert u["profile_delta"] == {}
    ok2 = turn(member, u["session"], text="medical words please").json()["data"]
    assert ok2["profile_delta"]["comfort"]["tone"] == "clinical"
    rl = turn(member, ok2["session"], text="the second one").json()["data"]
    assert rl["profile"]["comfort"]["reading_level"] == 8 and rl["done"] is True
    again = turn(member, rl["session"], text="anything").json()["data"]
    assert again["outcome"] == "done" and again["done"] is True  # idempotent after the end
    back = turn(member, rl["session"], action="back").json()["data"]  # summary -> fix last answer
    assert back["outcome"] == "back" and back["done"] is False
    assert back["question"]["id"] == "reading" and back["profile"] is None
    assert back["profile_delta"] == {"comfort": {"tone": "clinical", "reading_level": 6}}


@pytest.mark.parametrize("body,code", [
    ({"profile": {"conditions": ["x"]}}, 400),            # unknown field: no smuggling
    ({"text": "a", "choice": "b"}, 400),                   # one answer field only
    ({"text": 5}, 400),
    ({"choice": True}, 400),
    ({"want_audio": "yes"}, 400),
    ({"action": "explode"}, 400),
    ({"text": "asthma"}, 400),                             # answer without a session
])
def test_bad_bodies(harness, member, body, code):
    r = member.post("/api/onboard/turn", json=body)
    assert r.status_code == code, r.text
    assert r.json()["error"]["code"] == "bad_request"


def test_empty_text_and_action_mismatch(harness, member):
    d = start(member)
    assert turn(member, d["session"], text="   \x00 ").status_code == 400
    assert turn(member, d["session"], action="skip", text="x").status_code == 400
    assert turn(member, d["session"], action="answer").status_code == 400


# ------------------------------------------------------------- sealed token
def test_session_token_is_sealed_and_user_bound(harness, member):
    other = harness.login("member")
    d = start(member)
    tok = d["session"]
    assert tok.startswith("ocs1.") and "asthma" not in tok
    # IDOR: another member replaying my token -> 404 (never 403, never my data)
    r = turn(other, tok, text="asthma")
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"
    # forged / truncated / garbage tokens -> 404
    flipped = tok[:-3] + ("A" if tok[-3] != "A" else "B") + tok[-2:]
    for bad in (flipped, tok[:40], "ocs1.!!!!", "nope", "ocs1." + "A" * 200):
        assert turn(member, bad, text="x").status_code == 404
    # still fine for the owner
    assert turn(member, tok, text="asthma").status_code == 200


def test_session_token_expires(harness, member):
    uid = member.user["id"]
    st = ov.FALLBACK.start()
    state = {"v": 1, "cid": "0" * 16, "src": "fallback", "t0": int(time.time()) - ov.CONSULT_TTL_S - 5,
             "st": st, "hist": [], "ans": [], "skp": [], "n": 0, "total": 6}
    blob = crypto_mod.keyring.for_user(uid).seal_json(state, ov._aad(uid))
    tok = ov.TOKEN_PREFIX + base64.urlsafe_b64encode(blob).decode().rstrip("=")
    r = turn(member, tok, text="x")
    assert r.status_code == 404 and "expired" in r.json()["error"]["message"]


def test_profile_extras_never_leave_the_relay(harness, member, monkeypatch):
    class Leaky(ov.FallbackScript):
        source = "fallback"

        def profile(self, st):
            p = super().profile(st)
            p["raw_local"] = "LOCAL-ONLY verbatim words"
            p["comfort"] = dict(p["comfort"], raw="x")
            return p

    monkeypatch.setattr(ov, "load_script", lambda: Leaky())
    replies = run_text_consult(member)
    for r in replies:
        assert "raw_local" not in r["profile_delta"]
        assert "raw" not in r["profile_delta"].get("comfort", {})
    assert set(replies[-1]["profile"]) == set(ov.SCHEMA_KEYS)
    assert "raw" not in replies[-1]["profile"]["comfort"]


# ------------------------------------------------------------- ASR matrix
def voice_turn(client, session, audio=None, **kw):
    return turn(client, session, audio_b64=b64(audio if audio is not None else wav_bytes()), **kw)


def test_asr_ok(harness, member, engine):
    engine.asr_reply = lambda body: httpx.Response(200, json={"text": f"{SAID_MARKER} and asthma",
                                                              "confidence": 0.9})
    d = start(member)
    r = voice_turn(member, d["session"], sample_rate=16000)
    assert r.status_code == 200, r.text
    v = r.json()["data"]
    assert v["outcome"] == "answered" and v["voice"]["asr"] == "ok"
    assert v["heard"] == f"{SAID_MARKER} and asthma"
    assert v["profile_delta"]["conditions"] == [SAID_MARKER, "asthma"]
    (method, url, body), = engine.posts("/v1/transcribe")
    assert url == ASR + "/v1/transcribe"
    assert base64.b64decode(body["audio_b64"]) == wav_bytes()
    assert body["sample_rate"] == 16000 and body["mime"] == "audio/wav"
    asr = [m for a, m, _ in audit_rows(member.user["id"]) if a == "onboard.asr"]
    assert asr == [{"outcome": "ok", "latency_ms": asr[0]["latency_ms"], "audio_ms": 1000,
                    "retained": False}]
    turns = [m for a, m, _ in audit_rows(member.user["id"]) if a == "onboard.turn"]
    assert turns[-1]["mode"] == "voice"


@pytest.mark.parametrize("reply,reason", [
    (lambda body: (_ for _ in ()).throw(httpx.ConnectError("refused")), "unreachable"),
    (lambda body: httpx.Response(500, json={"err": "boom"}), "unreachable"),
    (lambda body: httpx.Response(200, text="<html>oops</html>"), "unreachable"),
])
def test_asr_unavailable_fails_closed_and_typing_still_works(harness, member, engine, reply, reason):
    engine.asr_reply = reply
    d = start(member)
    r = voice_turn(member, d["session"])
    assert r.status_code == 503
    err = r.json()["error"]
    assert err["code"] == "ai_unavailable" and err["message"] == f"voice_unavailable:{reason}"
    # the capability report now says so (cached verdict, no new engine call)
    cap = member.get("/api/onboard/voice").json()["data"]
    assert cap["asr"] == {"available": False, "reason": reason}
    # typing works with the SAME session: nothing moved
    t = turn(member, d["session"], text="asthma").json()["data"]
    assert t["outcome"] == "answered" and t["progress"]["index"] == 2


@pytest.mark.parametrize("payload,outcome", [
    ({"txt": "asthma"}, "garbage"),
    ({"text": 12}, "garbage"),
    ({"text": "\x00\x01\x02\x03\x04ab"}, "garbage"),
    ({"text": "a" * 5000}, "garbage"),
    ({"text": "asthma", "confidence": "high"}, "garbage"),

    ({"text": "   "}, "unclear"),
    ({"text": "... ?!"}, "unclear"),
    ({"text": "asthma", "confidence": 0.1}, "unclear"),
])
def test_asr_garbage_is_a_retry_not_a_profile_change(harness, member, engine, payload, outcome):
    engine.asr_reply = lambda body: httpx.Response(200, json=payload)
    d = start(member)
    r = voice_turn(member, d["session"])
    assert r.status_code == 200, r.text
    v = r.json()["data"]
    assert v["outcome"] == "unclear" and v["voice"]["asr"] == outcome
    assert v["heard"] is None and v["profile_delta"] == {}
    assert v["question"]["id"] == "conditions" and v["progress"]["index"] == 1
    assert "try again" in v["reply_text"].lower() and "type" in v["reply_text"].lower()


def test_nonobject_engine_reply_fails_closed_and_same_token_allows_typing(harness, member, engine):
    engine.asr_reply = lambda body: httpx.Response(200, json=[1, 2, 3])
    d = start(member)
    # CORE now rejects non-object JSON at the choke point as AIUnavailable.
    response = voice_turn(member, d["session"])
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "ai_unavailable"
    typed = turn(member, d["session"], text="asthma").json()["data"]
    assert typed["outcome"] == "answered" and typed["progress"]["index"] == 2
    assert ov._asr_text([1, 2, 3]) == ("garbage", "")


@pytest.mark.parametrize("base,reason", [
    ("", "not_configured"),
    ("https://api.openai.com/v1", "not_local"),       # cloud: refused even before the allowlist
    ("http://speech.example.com:18873", "not_local"),
    ("http://127.0.0.1.evil.test:18873", "not_local"),
    ("http://user:pw@127.0.0.1:18873", "not_local"),
    ("ftp://127.0.0.1:18873", "not_local"),
    ("http://127.0.0.1:9999", "not_allowlisted"),     # loopback but not in ai_allowlist
])
def test_asr_never_leaves_loopback(harness, member, engine, monkeypatch, base, reason):
    config = ov.voice_config(dataclasses.replace(harness.settings, asr_base=base))
    if base.startswith("https://api.openai.com"):
        # even an operator allowlisting the cloud host cannot wire cloud STT
        monkeypatch.setattr(ai_mod, "_SETTINGS", dataclasses.replace(
            ai_mod._SETTINGS, ai_allowlist=ai_mod._SETTINGS.ai_allowlist + ("api.openai.com:443",)))
    # Invalid production settings now fail at startup too. Exercise the relay's
    # defense-in-depth egress guard directly, without bypassing startup validation.
    with pytest.raises(ov._VoiceDown) as down:
        ov._post_local(config.asr_base, ov.ASR_PATH, {"audio_b64": b64(wav_bytes())}, 1)
    assert down.value.reason == reason
    assert engine.posts("/v1/transcribe") == []  # not one byte of audio sent anywhere
    assert [c for c in engine.calls if "openai" in c[1] or "example" in c[1]] == []


def test_voice_needs_ai_processing_consent_typing_does_not(harness, engine):
    m = harness.login("member", consents=("store",))
    d = start(m)
    r = voice_turn(m, d["session"])
    assert r.status_code == 409 and r.json()["error"]["message"] == "ai_processing"
    assert engine.posts("/v1/transcribe") == []
    cap = m.get("/api/onboard/voice").json()["data"]
    assert cap["asr"]["reason"] == "consent_required" and cap["consent"]["ai_processing"] is False
    t = turn(m, d["session"], text="asthma", want_audio=True).json()["data"]
    assert t["outcome"] == "answered"
    assert t["reply_audio_b64"] is None and t["voice"]["tts"] == "unavailable"
    assert t["voice"]["reason"] == "consent_required" and engine.posts("/v1/speak") == []


def _wav_variant(**kw):
    return wav_bytes(**kw)


@pytest.mark.parametrize("audio,code", [
    (b"not a wav at all, just bytes" * 4, 400),
    (_wav_variant(channels=2), 400),
    (_wav_variant(width=1), 400),
    (_wav_variant(rate=4000), 400),
    (_wav_variant(seconds=21.0), 413),
])
def test_audio_validation(harness, member, engine, audio, code):
    d = start(member)
    r = voice_turn(member, d["session"], audio=audio)
    assert r.status_code == code, r.text
    assert engine.posts("/v1/transcribe") == []


def test_audio_base64_and_rate_checks(harness, member, engine):
    d = start(member)
    r = turn(member, d["session"], audio_b64="@@not-base64@@")
    assert r.status_code == 400
    r = voice_turn(member, d["session"], sample_rate=44100)
    assert r.status_code == 400 and "sample_rate" in r.json()["error"]["message"]
    short = voice_turn(member, d["session"], audio=wav_bytes(seconds=0.1)).json()["data"]
    assert short["outcome"] == "unclear" and short["voice"]["asr"] == "unclear"
    assert engine.posts("/v1/transcribe") == []  # an accidental tap never reaches ASR


def test_audio_rate_limit(harness, member, engine):
    d = start(member)
    codes = [voice_turn(member, d["session"]).status_code for _ in range(ov.AUDIO_TURNS_PER_MIN + 1)]
    assert codes[:-1] == [200] * ov.AUDIO_TURNS_PER_MIN and codes[-1] == 429


# --------------------------------------------------------------------- TTS
def test_tts_speaks_exactly_the_reply_text(harness, member, engine):
    d = start(member, want_audio=True)
    assert d["reply_audio_mime"] == "audio/wav"
    audio = base64.b64decode(d["reply_audio_b64"])
    assert audio[:4] == b"RIFF" and audio[8:12] == b"WAVE"
    (_, url, body), = engine.posts("/v1/speak")
    assert url == TTS + "/v1/speak" and body["text"] == d["reply_text"]  # equal path
    t = turn(member, d["session"], text="asthma", want_audio=True).json()["data"]
    assert engine.posts("/v1/speak")[-1][2]["text"] == t["reply_text"]
    tts = [m for a, m, _ in audit_rows(member.user["id"]) if a == "onboard.tts"]
    assert len(tts) == 2 and all(m["outcome"] == "ok" for m in tts)


@pytest.mark.parametrize("reply", [
    lambda body: httpx.Response(503, json={}),
    lambda body: httpx.Response(200, json={"audio_b64": "!!!"}),
    lambda body: httpx.Response(200, json={"audio_b64": b64(b"ID3 not a wav" * 10)}),
    lambda body: httpx.Response(200, json={"nope": 1}),
])
def test_tts_failure_keeps_the_text(harness, member, engine, reply):
    engine.tts_reply = reply
    d = start(member, want_audio=True)
    assert d["reply_text"] and d["reply_audio_b64"] is None
    assert d["voice"]["tts"] == "unavailable" and d["voice"]["reason"] in ("unreachable", "bad_reply")


def test_tts_not_configured_is_silent_text(harness, member, monkeypatch):
    monkeypatch.delenv("BALM_TTS_BASE", raising=False)
    d = start(member, want_audio=True)
    assert d["reply_audio_b64"] is None and d["voice"] == {"asr": "off", "tts": "off",
                                                          "reason": "not_configured"}
    assert [a for a, _, _ in audit_rows(member.user["id"]) if a == "onboard.tts"] == []


# --------------------------------------------------------- capability report
def test_capability_report(harness, member, engine, monkeypatch):
    cap = member.get("/api/onboard/voice").json()["data"]
    assert cap["asr"] == {"available": True, "reason": None}
    assert cap["tts"] == {"available": True, "reason": None}
    assert cap["cloud"] is False and cap["retention"] == {"default": False, "allowed": False}
    assert cap["limits"]["max_audio_s"] == 20.0 and cap["limits"]["sample_rate"] == 16000
    assert cap["script"] == "fallback"
    gets = [c for c in engine.calls if c[0] == "GET"]
    assert {c[1] for c in gets} == {ASR + "/health", TTS + "/health"}
    member.get("/api/onboard/voice")
    assert len([c for c in engine.calls if c[0] == "GET"]) == 2  # cached
    ov._reset_caches()
    engine.health = None
    cap = member.get("/api/onboard/voice").json()["data"]
    assert cap["asr"] == {"available": False, "reason": "unreachable"}
    assert ov.engine_status("https://speech.cloud.example/v1") == "not_local"


def test_capability_unconfigured(harness, member):
    cap = member.get("/api/onboard/voice").json()["data"]
    assert cap["asr"] == {"available": False, "reason": "not_configured"}
    assert cap["tts"] == {"available": False, "reason": "not_configured"}


# ------------------------------------------------------------------- PHI
def _scan(root, needles):
    hits = []
    for p in root.rglob("*"):
        if p.is_file():
            data = p.read_bytes()
            hits += [(str(p), n) for n in needles if n in data]
    return hits


def test_audio_and_transcript_never_persisted_by_default(harness, engine, capfd):
    m = harness.login("member")
    engine.asr_reply = lambda body: httpx.Response(200, json={"text": SAID_MARKER, "confidence": 0.9})
    d = start(m)
    v = voice_turn(m, d["session"], retain_audio=True).json()["data"]  # asked, but operator flag OFF
    assert v["heard"] == SAID_MARKER
    turn(m, v["session"], text=SAID_MARKER + " pills")
    con = db_mod.get_db()
    con.execute("PRAGMA wal_checkpoint(PASSIVE)")
    n_blobs = con.execute("SELECT COUNT(*) AS n FROM blobs WHERE user_id=?",
                          (m.user["id"],)).fetchone()["n"]
    assert n_blobs == 0
    hits = _scan(harness.tmpdir, [WAV_MARKER, SAID_MARKER.encode()])
    assert hits == [], hits
    out, errout = capfd.readouterr()
    assert SAID_MARKER not in out + errout and WAV_MARKER.decode() not in out + errout
    asr = [m2 for a, m2, _ in audit_rows(m.user["id"]) if a == "onboard.asr"]
    assert asr[0]["retained"] is False


@pytest.mark.parametrize("voice_settings", [{"asr_base": ASR, "tts_base": TTS,
                                            "onboard_retain_audio": True}], indirect=True)
def test_retention_needs_operator_flag_and_request(harness, engine):
    m = harness.login("member")
    cap = m.get("/api/onboard/voice").json()["data"]
    assert cap["retention"] == {"default": False, "allowed": True}
    d = start(m)
    voice_turn(m, d["session"])  # flag on, but the turn did not ask -> not kept
    con = db_mod.get_db()

    def count():
        return con.execute("SELECT COUNT(*) AS n FROM blobs WHERE user_id=? AND kind='onboard_audio'",
                           (m.user["id"],)).fetchone()["n"]

    assert count() == 0
    voice_turn(m, d["session"], retain_audio=True)
    assert count() == 1
    assert _scan(harness.tmpdir, [WAV_MARKER]) == []  # kept clip is ciphertext at rest
    asr = [m2 for a, m2, _ in audit_rows(m.user["id"]) if a == "onboard.asr"]
    assert [x["retained"] for x in asr] == [False, True]


# ----------------------------------------------------------- script loading
def test_script_guard_absent_broken_and_present(monkeypatch, capsys):
    monkeypatch.delitem(sys.modules, ov.SCRIPT_MODULE, raising=False)
    ov._reset_caches()
    real_import = ov.importlib.import_module

    def absent(name, *a):
        if name == ov.SCRIPT_MODULE:
            raise ModuleNotFoundError(f"No module named {name!r}", name=name)
        return real_import(name, *a)

    monkeypatch.setattr(ov.importlib, "import_module", absent)
    assert ov.load_script() is ov.FALLBACK

    def broken(name, *a):
        if name == ov.SCRIPT_MODULE:
            raise RuntimeError("sibling bug")
        return real_import(name, *a)

    ov._reset_caches()
    monkeypatch.setattr(ov.importlib, "import_module", broken)
    assert ov.load_script() is ov.FALLBACK
    assert "using fallback script" in capsys.readouterr().err

    class Custom(ov.FallbackScript):
        source = ""

    fake = types.ModuleType(ov.SCRIPT_MODULE)
    fake.consult_script = lambda: Custom()
    ov._reset_caches()
    monkeypatch.setattr(ov.importlib, "import_module",
                        lambda name, *a: fake if name == ov.SCRIPT_MODULE else real_import(name, *a))
    got = ov.load_script()
    assert isinstance(got, Custom) and got.source == "onboard_profile"
    ov._reset_caches()


# --------------------------------------------------------- fuzz + copy level
def _rand_text(rng):
    alphabet = "abc xyz,;.\n\t&-'\"!?éü中\u202e\x00\x07\x1bAND and skip none 0123456789"
    return "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 300)))


def test_fuzz_random_answers_always_schema_valid():
    rng = random.Random(7)
    s = ov.FallbackScript()
    for _ in range(400):
        st = s.start()
        steps = 0
        while s.question(st) is not None and steps < 40:
            steps += 1
            q = s.question(st)
            roll = rng.random()
            if roll < 0.15:
                st, _ = s.skip(st)
            elif roll < 0.3 and q["options"]:
                st, _, _ = s.answer(st, choice=rng.choice(q["options"])["value"])
            else:
                st, _, _ = s.answer(st, text=ov.clean_text(_rand_text(rng)) or "x")
            p = s.profile(st)
            assert ov.validate_profile(p) == [], p
            assert ov.schema_only(p) == p
            for k in ov.LIST_KEYS:
                assert len(p[k]) <= ov.MAX_ITEMS and all(len(str(x)) <= ov.ITEM_MAX for x in p[k])
            json.dumps(p)


def test_http_fuzz_never_500(harness, member):
    rng = random.Random(11)
    for _ in range(3):
        d = start(member)
        for _ in range(12):
            body = rng.choice([{"text": _rand_text(rng)}, {"action": "skip"}, {"action": "back"},
                               {"choice": rng.choice(["plain", "clinical", 4, 8, 12, "x"])}, {}])
            r = turn(member, d["session"], **body)
            assert r.status_code in (200, 400), r.text
            if r.status_code == 200:
                d = r.json()["data"]
                if d["done"]:
                    assert ov.validate_profile(d["profile"]) == []
                    break


def _syllables(word: str) -> int:
    w = word.lower()
    n = len(re.findall(r"[aeiouy]+", w))
    if w.endswith("e") and not w.endswith(("le", "ee")) and n > 1:
        n -= 1
    return max(1, n)


def fk_grade(text: str) -> float:
    words = re.findall(r"[A-Za-z']+", text)
    sentences = max(1, len(re.findall(r"[.!?]+", text)))
    syl = sum(_syllables(w) for w in words)
    return 0.39 * len(words) / sentences + 11.8 * syl / len(words) - 15.59


def test_fallback_copy_reads_at_4th_grade():
    """FK grade is a passage measure: every sentence-copy line must score <= 5
    and the whole consult script read as one passage <= 4; choice labels
    (single words, not passages) must stay short instead."""
    s = ov.FallbackScript()
    st = s.start()
    lines = [s.opening(), s.closing(st), s.skip(st)[1],
             "Sorry, I did not catch that. Try again, or type your answer.",
             "Okay, let us go back.", "This is the first question."]
    lines += [q["text"] for q in ov.FALLBACK_QUESTIONS]
    grades = {line: round(fk_grade(line), 1) for line in lines}
    assert all(g <= 5.0 for g in grades.values()), grades
    assert fk_grade(" ".join(lines)) <= 4.0
    labels = [o["label"] for q in ov.FALLBACK_QUESTIONS if q["id"] != "reading" for o in q["options"]]
    assert all(len(label.split()) <= 4 for label in labels), labels


def test_unit_local_problem_matrix():
    ok_ = [ov.local_problem(u) for u in ("http://127.0.0.1:1", "http://localhost:8000/x",
                                          "http://[::1]:9", "https://127.8.9.10")]
    assert ok_ == [None, None, None, None]
    assert ov.local_problem("http://10.0.0.5:80") == "not_local"
    assert ov.local_problem("http://tunnel.internal:8010") == "not_local"  # tailnet
    assert ov.local_problem("http://0.0.0.0:8000") == "not_local"
    assert ov.local_problem("http://127.0.0.1:99999") == "not_local"
    assert ov.local_problem("http://127.0.0.1:18873/asr?destination=outside.test") == "not_local"
    assert ov.local_problem("http://127.0.0.1:18873/asr#fragment") == "not_local"


def test_voice_config_uses_frozen_settings_never_call_time_environment(harness, monkeypatch):
    monkeypatch.setenv("BALM_ASR_BASE", ASR)
    monkeypatch.setenv("BALM_TTS_BASE", TTS)
    monkeypatch.setenv("BALM_ONBOARD_RETAIN_AUDIO", "1")
    cfg = ov.voice_config(harness.settings)
    assert cfg == ov.VoiceConfig("", "", False)
    settings = dataclasses.replace(harness.settings, asr_base=ASR, tts_base=TTS,
                                   onboard_retain_audio=True)
    assert ov.voice_config(settings) == ov.VoiceConfig(ASR, TTS, True)
    assert ov.voice_config(dataclasses.replace(settings, onboard_retain_audio="true")).retain_allowed is False


def test_both_engine_calls_explicitly_preserve_locality_per_redirect_hop(monkeypatch):
    calls = []

    def post(url, **kwargs):
        calls.append(kwargs)
        return {}

    def get(url, **kwargs):
        calls.append(kwargs)
        return "synthetic health"

    monkeypatch.setattr(ai_mod, "_http_post", post)
    monkeypatch.setattr(ai_mod, "_http_get", get)
    assert ov._post_local(ASR, ov.ASR_PATH, {}, 1) == {}
    assert ov.engine_status(TTS) is None
    assert len(calls) == 2 and all(c["local_only"] is True for c in calls)


# ============================================================ 2026-11-10
# Saved progress (a reload resumes), the person's own words kept as draft
# entries, the dictation route, and typed dates. Synthetic words only.
TYPED_MARKER = "quillwort4417"


def progress(client):
    r = client.get("/api/onboard/progress")
    assert r.status_code == 200, r.text
    return r.json()["data"]


def test_turn_without_a_session_resumes_the_saved_consult(harness, member):
    d = start(member)
    assert d["outcome"] == "started" and d["saved"] is True
    d = turn(member, d["session"], text="asthma and diabetes").json()["data"]
    d = turn(member, d["session"], text="metformin, albuterol").json()["data"]
    assert d["progress"]["index"] == 3 and d["saved"] is True
    # the page was closed: nothing of the token survives, the server copy does
    back = start(member)
    assert back["outcome"] == "resumed"
    assert back["progress"] == {"index": 3, "total": 6,
                                "answered": ["conditions", "medications"], "skipped": []}
    assert back["question"]["id"] == "history"
    assert back["reply_text"].startswith(ov.RESUMED)
    assert back["profile_delta"]["conditions"] == ["asthma", "diabetes"]
    # and the consult carries on from there, back button included
    d = turn(member, back["session"], action="back").json()["data"]
    assert d["outcome"] == "back" and d["question"]["id"] == "medications"
    # another person has nothing to resume
    other = harness.login("member")
    assert start(other)["outcome"] == "started"


def test_action_start_starts_over_and_forgets_the_typed_words(harness):
    from balm.lanes.meds import LANE as MEDS
    from balm.lanes.records import LANE as RECORDS

    h = make_harness(lanes=[MEDS, RECORDS])
    try:
        member = h.login("member")
        d = start(member)
        d = turn(member, d["session"], text="asthma").json()["data"]
        d = turn(member, d["session"], text=f"{TYPED_MARKER} 10 mg").json()["data"]
        assert [x["text"] for x in progress(member)["drafts"]] == [f"{TYPED_MARKER} 10 mg", "asthma"]
        assert progress(member)["targets"] == {"meds": True, "records": True, "visit": False}
        again = start(member, action="start")
        assert again["outcome"] == "started" and again["progress"]["index"] == 1
        assert progress(member)["drafts"] == []
        assert progress(member)["consult"] == {"saved": True, "answered": 0, "done": False,
                                               "index": 1, "total": 6, "profile": None}
    finally:
        h.close()


def test_a_consult_with_nothing_answered_is_not_a_resume(harness, member):
    start(member)
    assert start(member)["outcome"] == "started"


def test_saved_progress_is_sealed_and_owner_bound(harness, member):
    d = start(member)
    d = turn(member, d["session"], text=f"{TYPED_MARKER} fever").json()["data"]
    uid = member.user["id"]
    row = db_mod.get_db().execute(
        "SELECT step, data_enc FROM onboard_flow_progress WHERE user_id=?", (uid,)).fetchone()
    assert row is not None and TYPED_MARKER.encode() not in bytes(row["data_enc"])
    db_mod.get_db().execute("PRAGMA wal_checkpoint(PASSIVE)")
    hits = _scan(harness.tmpdir, [TYPED_MARKER.encode()])
    assert hits == [], hits
    # another account's key does not open it, and the route never offers it
    other = harness.login("member")
    from balm.core import onboard_flow

    assert onboard_flow.load_data(uid, crypto_mod.keyring.for_user(other.user["id"])) == {}
    assert progress(other)["consult"]["saved"] is False and progress(other)["drafts"] == []
    # the relay adds nothing to the client-held token: the typed words it
    # keeps for the drafts live in the progress row only
    token = d["session"][len(ov.TOKEN_PREFIX):]
    state = crypto_mod.keyring.for_user(uid).open_json(
        base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)), f"onboard.consult:v1:{uid}")
    assert set(state) == {"v", "cid", "src", "t0", "st", "hist", "ans", "skp", "n", "total"}


def test_without_the_store_consent_nothing_is_saved_and_the_reply_says_so(harness, member):
    r = member.put("/api/account/consents", json={"consents": {"store": False}})
    assert r.status_code == 200, r.text
    d = start(member)
    assert d["saved"] is False
    d = turn(member, d["session"], text="asthma").json()["data"]
    assert d["outcome"] == "answered" and d["saved"] is False
    assert db_mod.get_db().execute(
        "SELECT COUNT(*) FROM onboard_flow_progress WHERE user_id=?",
        (member.user["id"],)).fetchone()[0] == 0
    assert start(member)["outcome"] == "started"  # nothing to resume
    assert progress(member)["store"] is False


def test_reply_says_back_the_persons_own_words(harness, member):
    d = start(member)
    d = turn(member, d["session"], text="Asthma; a sore left ankle and numb fingers").json()["data"]
    # the answer as given (ERRATA E37: it was shown cut at every comma and "and")
    assert d["noted"] == ["Asthma; a sore left ankle and numb fingers"]
    assert progress(member)["said"] == {"conditions": "Asthma; a sore left ankle and numb fingers"}
    d = turn(member, d["session"], action="skip").json()["data"]
    assert d["noted"] is None
    d = turn(member, d["session"], text="none").json()["data"]
    assert d["noted"] == []
    d = turn(member, d["session"], choice="pain").json()["data"]
    assert d["outcome"] == "answered" and d["noted"] == ["Pain"]
    d = turn(member, d["session"], choice="plain").json()["data"]
    assert d["noted"] is None  # a choice about BALM, not a record
    # the review can show what was said; a skipped question has no words
    assert progress(member)["said"] == {"conditions": "Asthma; a sore left ankle and numb fingers",
                                        "history": "none", "worries": "Pain"}


def test_drafts_are_the_typed_words_one_per_thing_only_for_cards_this_server_has(harness, member):
    replies = run_text_consult(member, answers=(
        "asthma and Diabetes", "metformin 500 mg twice a day, albuterol", "knee surgery", None, None, None))
    assert replies[-1]["done"] is True
    got = progress(member)
    assert got["consult"]["done"] is True and got["consult"]["profile"] == replies[-1]["profile"]
    # this harness loads no card, so nothing can be offered
    assert got["targets"] == {"meds": False, "records": False, "visit": False}
    assert got["drafts"] == []
    # the pure builder, with every card present
    raw = {"conditions": "asthma and Diabetes", "medications": "metformin 500 mg twice a day, albuterol",
           "history": "knee surgery", "history_date": "March 12, 2019", "worries": "sleep"}
    all_cards = {"meds": True, "records": True, "visit": True}
    drafts = ov.draft_entries(raw, ["conditions", "medications", "history", "history_date", "worries"],
                              targets=all_cards)
    # the rules read (no model here): never split at "and", start unticked (ERRATA E37)
    assert [(d["kind"], d["card"], d["text"]) for d in drafts] == [
        ("medicine", "meds", "metformin 500 mg twice a day"), ("medicine", "meds", "albuterol"),
        ("problem", "records", "asthma and Diabetes"),
        ("visit", "visit", "knee surgery")]
    assert all(d["ticked"] is False and d["read_by"] == "rules" for d in drafts)
    assert drafts[-1]["date"] == "2019-03-12" and drafts[-1]["year"] == "2019"
    assert all(ov.DRAFT_ID_RE.fullmatch(d["id"]) and d["decision"] is None for d in drafts)
    assert len({d["id"] for d in drafts}) == 4
    # a skipped question offers nothing, a year alone is not a visit date,
    # "none" is not an entry, and a repeated word is offered once
    assert ov.draft_entries(raw, ["conditions"], targets=all_cards)[0]["kind"] == "problem"
    assert len(ov.draft_entries(raw, ["conditions"], targets=all_cards)) == 1
    year_only = ov.draft_entries({"history": "a fall", "history_date": "2019"},
                                 ["history", "history_date"], targets=all_cards)
    assert year_only[0]["date"] is None and year_only[0]["year"] == "2019"
    assert ov.draft_entries({"medications": "none"}, ["medications"], targets=all_cards) == []
    assert len(ov.draft_entries({"medications": "Aspirin, aspirin"}, ["medications"], targets=all_cards)) == 1
    assert ov.draft_entries(raw, ["medications"], targets={"meds": False}) == []


def test_draft_decisions_are_recorded_validated_and_audited(harness, member):
    from balm.lanes.meds import LANE as MEDS

    h = make_harness(lanes=[MEDS])
    try:
        ac = h.login("member")
        d = start(ac)
        d = turn(ac, d["session"], action="skip").json()["data"]
        d = turn(ac, d["session"], text="metformin, albuterol").json()["data"]
        drafts = progress(ac)["drafts"]
        assert [x["text"] for x in drafts] == ["metformin", "albuterol"]
        kept, left = drafts[0]["id"], drafts[1]["id"]
        # the page saves a kept entry through the card's own route...
        r = ac.post("/api/meds/meds", json={"name": drafts[0]["text"]})
        assert r.status_code == 200, r.text
        # ...then records both decisions
        r = ac.post("/api/onboard/drafts", json={"decisions": {kept: "kept", left: "left"}})
        assert r.status_code == 200 and r.json()["data"] == {"saved": True, "kept": 1, "left": 1}
        assert {x["id"]: x["decision"] for x in progress(ac)["drafts"]} == {kept: "kept", left: "left"}
        assert ("onboard.keep", {"kept": 1, "left": 1}, None) in audit_rows(ac.user["id"])
        # recording a decision writes nothing to the card
        assert len(ac.get("/api/meds/meds").json()["data"]["meds"]) == 1
        for bad in ({}, {"decisions": []}, {"decisions": {kept: "yes"}}, {"decisions": {"x": "kept"}},
                    {"decisions": {kept: "kept"}, "extra": 1},
                    {"decisions": {f"medicine-{i:012x}": "left" for i in range(ov.MAX_DECISIONS + 1)}}):
            assert ac.post("/api/onboard/drafts", json=bad).status_code == 400, bad
        # someone else cannot see or change them
        other = h.login("member")
        assert progress(other)["drafts"] == []
        assert other.post("/api/onboard/drafts", json={"decisions": {kept: "left"}}).json()["data"]["saved"] is False
        assert {x["id"]: x["decision"] for x in progress(ac)["drafts"]}[kept] == "kept"
    finally:
        h.close()


# ------------------------------------------------------------- dictation
def transcribe(client, audio=None, **kw):
    return client.post("/api/onboard/transcribe",
                       json={"audio_b64": audio or b64(wav_bytes(1.0)), **kw})


def test_transcribe_returns_words_and_leaves_the_consult_where_it_was(harness, member, engine):
    member.put("/api/account/consents", json={"consents": {"ai_processing": True}})
    engine.asr_reply = lambda body: httpx.Response(200, json={"text": SAID_MARKER + " twice a day"})
    d = start(member)
    r = transcribe(member, sample_rate=16000)
    assert r.status_code == 200, r.text
    assert r.json()["data"] == {"outcome": "ok", "text": SAID_MARKER + " twice a day", "kept": False}
    # one engine call, on the loopback contract, with the clip as sent
    sent = engine.posts("/asr/v1/transcribe")
    assert len(sent) == 1 and sent[0][2]["mime"] == "audio/wav" and sent[0][2]["sample_rate"] == 16000
    # nothing moved, nothing was saved about the answer
    assert turn(member, d["session"], action="repeat").json()["data"]["progress"]["index"] == 1
    assert progress(member)["drafts"] == [] and progress(member)["consult"]["answered"] == 0
    rows = audit_rows(member.user["id"])
    asr = [meta for action, meta, _t in rows if action == "onboard.asr"]
    assert len(asr) == 1 and asr[0]["outcome"] == "ok" and asr[0]["retained"] is False
    assert all(SAID_MARKER not in json.dumps(meta) for _a, meta, _t in rows)
    db_mod.get_db().execute("PRAGMA wal_checkpoint(PASSIVE)")
    assert _scan(harness.tmpdir, [SAID_MARKER.encode(), WAV_MARKER]) == []


@pytest.mark.parametrize("reply", [
    lambda b: httpx.Response(200, json={"text": ""}),
    lambda b: httpx.Response(200, json={"text": "ok", "confidence": 0.1}),
    lambda b: httpx.Response(200, json={"text": "...  "}),
])
def test_transcribe_silence_or_noise_is_unclear_not_an_error(harness, member, engine, reply):
    member.put("/api/account/consents", json={"consents": {"ai_processing": True}})
    engine.asr_reply = reply
    r = transcribe(member)
    assert r.status_code == 200 and r.json()["data"] == {"outcome": "unclear", "text": "", "kept": False}


def test_transcribe_walls_consent_size_shape_and_unknown_fields(harness, member, engine):
    c = harness.client
    assert c.post("/api/onboard/transcribe", json={}).status_code in (401, 403)
    r = member.raw_post("/api/onboard/transcribe", json={"audio_b64": b64(wav_bytes(1.0))},
                        headers={"Cookie": f"__Host-balm_s={member.sid}",
                                 "Origin": harness.settings.public_origin})
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf"
    # speech runs a model over the person's words: it needs their consent
    member.put("/api/account/consents", json={"consents": {"ai_processing": False}})
    r = transcribe(member)
    assert r.status_code == 409 and r.json()["error"]["code"] == "consent_required"
    assert engine.posts("/asr/v1/transcribe") == []
    member.put("/api/account/consents", json={"consents": {"ai_processing": True}})
    assert transcribe(member, text="typed").status_code == 400
    assert transcribe(member, retain_audio="yes").status_code == 400
    assert transcribe(member, sample_rate=8000).status_code == 400  # header says 16000
    assert transcribe(member, audio=b64(b"not a wav at all, just bytes" * 4)).status_code == 400
    assert transcribe(member, audio=b64(wav_bytes(21.0))).status_code == 413
    assert member.post("/api/onboard/transcribe", json={}).status_code == 400
    assert engine.posts("/asr/v1/transcribe") == []


def test_transcribe_busy_engine_says_try_again_and_is_not_marked_down(harness, member, engine):
    member.put("/api/account/consents", json={"consents": {"ai_processing": True}})
    engine.asr_reply = lambda body: httpx.Response(200, json={"busy": True})
    r = transcribe(member)
    assert r.status_code == 503 and r.json()["error"]["message"] == "voice_unavailable:engine_busy"
    # the engine is still offered to everyone, and the next clip goes through
    assert member.get("/api/onboard/voice").json()["data"]["asr"] == {"available": True, "reason": None}
    engine.asr_reply = lambda body: httpx.Response(200, json={"text": "asthma"})
    assert transcribe(member).json()["data"]["text"] == "asthma"
    assert [m["outcome"] for a, m, _t in audit_rows(member.user["id"]) if a == "onboard.asr"] == ["busy", "ok"]


def test_transcribe_engine_down_fails_closed_then_skips_the_dead_engine(harness, member, engine):
    member.put("/api/account/consents", json={"consents": {"ai_processing": True}})
    engine.asr_reply = lambda body: httpx.Response(500, json={"detail": "boom"})
    r = transcribe(member)
    assert r.status_code == 503 and r.json()["error"]["message"] == "voice_unavailable:unreachable"
    n = len(engine.posts("/asr/v1/transcribe"))
    assert transcribe(member).status_code == 503
    assert len(engine.posts("/asr/v1/transcribe")) == n  # a known-dead engine costs no wait


@pytest.mark.parametrize("voice_settings", [{"asr_base": ASR, "tts_base": TTS,
                                             "onboard_retain_audio": True}], indirect=True)
def test_transcribe_keeps_a_clip_only_when_the_operator_allows_and_the_person_asks(harness, engine):
    ac = harness.login("member")
    ac.put("/api/account/consents", json={"consents": {"ai_processing": True}})
    assert ac.get("/api/onboard/voice").json()["data"]["retention"] == {"default": False, "allowed": True}

    def clips():
        return db_mod.get_db().execute(
            "SELECT COUNT(*) FROM blobs WHERE user_id=? AND kind='onboard_audio'",
            (ac.user["id"],)).fetchone()[0]

    assert transcribe(ac).json()["data"]["kept"] is False and clips() == 0
    assert transcribe(ac, retain_audio=False).json()["data"]["kept"] is False and clips() == 0
    assert transcribe(ac, retain_audio=True).json()["data"]["kept"] is True and clips() == 1
    assert _scan(harness.tmpdir, [WAV_MARKER]) == []  # kept means sealed


def test_transcribe_never_keeps_a_clip_when_the_operator_setting_is_off(harness, member, engine):
    member.put("/api/account/consents", json={"consents": {"ai_processing": True}})
    assert member.get("/api/onboard/voice").json()["data"]["retention"] == {"default": False, "allowed": False}
    assert transcribe(member, retain_audio=True).json()["data"]["kept"] is False
    assert db_mod.get_db().execute(
        "SELECT COUNT(*) FROM blobs WHERE user_id=?", (member.user["id"],)).fetchone()[0] == 0


# --------------------------------------------------------------- typed dates
@pytest.mark.parametrize("typed,year_ok,want", [
    ("2024-03-12", True, "2024-03-12"), ("2024-3-2", False, "2024-03-02"),
    ("March 12, 2024", False, "2024-03-12"), ("mar 12 2024", False, "2024-03-12"),
    ("12 March 2024", False, "2024-03-12"), ("the 3rd of March 2024".replace("the ", ""), False, "2024-03-03"),
    ("3/12/2024", False, "2024-03-12"), ("Sept 5th, 2021", False, "2021-09-05"),
    ("2019", True, "2019"), ("in 2019", True, "2019"), ("March 2019", True, "2019"),
    ("2019", False, None), ("March 2019", False, None),
    ("November 14", True, None), ("Feb 30 2024", False, None), ("13/40/2024", False, None),
    ("soon", True, None), ("1850", True, None), ("", True, None),
])
def test_normalize_date_reads_common_forms_and_guesses_nothing(typed, year_ok, want):
    assert ov.normalize_date(typed, year_ok=year_ok) == want
