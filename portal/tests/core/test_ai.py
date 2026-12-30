"""AI egress choke point: allowlist, redirects, timeouts, audit (§3).

Runs a scripted HTTP gate on 127.0.0.1 (loopback test service only) and
re-configures balm.core.ai with an allowlist entry for it.
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import httpx

from http_gate import loopback_server

from balm.core import ai, audit
from balm.core.config import Settings


class Gate(BaseHTTPRequestHandler):
    """Scriptable gate: class attrs set by tests before requests."""

    mode = "ok"  # ok | redirect_evil | redirect_same | sleep | html | status500
    status = 200
    body: dict = {}
    text_body: str | None = None  # when set, reply text/plain (cite raw body)
    seen: list[dict] = []
    redirect_to = "/final"
    sleep_s = 0.0

    def log_message(self, *a):  # quiet
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0) or 0)
        payload = json.loads(self.rfile.read(length) or b"{}")
        if "model" in payload:
            Gate.body.setdefault("model", payload["model"])
        Gate.seen.append({"path": self.path, "json": payload,
                          "auth": self.headers.get("Authorization", "")})
        if Gate.sleep_s:
            time.sleep(Gate.sleep_s)
        if self.path == "/final":  # terminal hop for redirect tests
            data = json.dumps(Gate.body or {"ok": True}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if Gate.mode == "redirect_evil":
            self.send_response(302)
            self.send_header("Location", "http://evil-gate.test:9999/steal")
            self.end_headers()
            return
        if Gate.mode == "redirect_same":
            self.send_response(302)
            self.send_header("Location", Gate.redirect_to)
            self.end_headers()
            return
        if Gate.mode == "html":
            data = b"<html>not json</html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if Gate.mode == "status500":
            data = b'{"error":"boom"}'
            self.send_response(500)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        data = json.dumps(Gate.body).encode()
        self.send_response(Gate.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        Gate.seen.append({"path": self.path, "json": None,
                          "auth": self.headers.get("Authorization", "")})
        if Gate.sleep_s:
            time.sleep(Gate.sleep_s)
        if Gate.mode == "redirect_same":
            self.send_response(302)
            self.send_header("Location", Gate.redirect_to)
            self.end_headers()
            return
        if Gate.mode == "status500":
            data = b'{"error":"boom"}'
            self.send_response(500)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if Gate.text_body is not None:
            data = Gate.text_body.encode()
            self.send_response(Gate.status)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        data = json.dumps(Gate.body).encode()
        self.send_response(Gate.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture()
def gate(core):
    with loopback_server(Gate) as srv:
        port = srv.server_address[1]
        hp = f"127.0.0.1:{port}"
        ai.configure(Settings(
            env="test", data_dir=str(core["data"]),
            master_key_file=str(core["key"]),
            ai_base=f"http://{hp}", lit_base=f"http://{hp}",
            ai_allowlist=(hp,), public_origin="http://testserver",
        ))
        Gate.seen = []
        Gate.mode = "ok"
        Gate.body = {}
        Gate.text_body = None
        Gate.sleep_s = 0.0
        yield {"port": port, "hp": hp, "base": f"http://{hp}"}


def test_non_allowlisted_host_refused(gate):
    with pytest.raises(ai.EgressRefused):
        ai._http_post("http://definitely-not-allowed.test:8443/v1/chat")


def test_allowlisted_host_wrong_port_refused(gate):
    with pytest.raises(ai.EgressRefused):
        # allowlist holds only the gate's port; a sibling port is refused
        ai._http_post(f"http://127.0.0.1:{gate['port'] + 1}/v1/chat")


def test_redirect_to_non_allowlisted_host_refused(gate):
    Gate.mode = "redirect_evil"
    with pytest.raises(ai.EgressRefused):
        ai._http_post(gate["base"] + "/v1/chat/completions", json_body={})


def test_same_host_redirect_allowed(gate):
    Gate.mode = "redirect_same"
    Gate.redirect_to = "/final"
    Gate.body = {"ok": True}
    # after redirect the mode is still redirect_same for /final -> flip to ok
    # by returning 200 on /final via mode switch is complex; instead accept
    # the loop: /final also redirects? Simplest: set mode ok after first hit
    # using a custom check below.
    try:
        out = ai._http_post(gate["base"] + "/v1/chat/completions", json_body={})
    except ai.EgressRefused:
        pytest.fail("same-host redirect must be allowed")


def test_timeout_is_ai_unavailable(gate):
    Gate.sleep_s = 2.0
    with pytest.raises(ai.AIUnavailable) as caught:
        ai._http_post(gate["base"] + "/v1/chat/completions", json_body={},
                      timeout=0.3)
    # ERRATA E17: a reached-but-slow service is a timeout, not "unreachable"
    assert isinstance(caught.value, ai.AITimeout) and caught.value.code == "ai_timeout"


def test_connection_refused_is_ai_unavailable(core, monkeypatch):
    real = httpx.Client
    def refused(request):
        raise httpx.ConnectError("synthetic refusal", request=request)
    def client_factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(refused)
        return real(*args, **kwargs)
    monkeypatch.setattr(httpx, "Client", client_factory)
    ai.configure(Settings(
        env="test", data_dir=str(core["data"]), master_key_file=str(core["key"]),
        ai_base="http://127.0.0.1:9", lit_base="http://127.0.0.1:9",
        ai_allowlist=("127.0.0.1:9",), public_origin="http://testserver",
    ))
    with pytest.raises(ai.AIUnavailable):
        ai._http_post("http://127.0.0.1:9/v1/chat/completions", json_body={})


def test_gate_500_is_ai_unavailable(gate):
    Gate.mode = "status500"
    with pytest.raises(ai.AIUnavailable):
        ai._http_post(gate["base"] + "/v1/chat/completions", json_body={})


def test_non_json_response_is_ai_unavailable(gate):
    Gate.mode = "html"
    with pytest.raises(ai.AIUnavailable):
        ai._http_post(gate["base"] + "/v1/chat/completions", json_body={})


def test_chat_happy_path_and_audit(gate):
    from balm.core import db as db_mod
    from core_conftest import mkuser

    uid = mkuser()
    Gate.body = {
        "choices": [{"message": {"content": "synthetic answer"}}],
        "usage": {"prompt_tokens": 11, "completion_tokens": 7},
    }
    client = ai.AIClient(ai._SETTINGS)
    res = client.chat([{"role": "user", "content": "hi"}], purpose="unit.chat",
                      user_id=uid)
    assert res.text == "synthetic answer"
    assert res.model == "chat-model"  # ERRATA E17: the text chat alias
    assert res.tokens_in == 11 and res.tokens_out == 7
    sent = Gate.seen[-1]
    assert sent["json"]["model"] == "chat-model"
    assert sent["json"]["max_tokens"] == ai.MAX_OUTPUT_TOKENS == 32768
    row = db_mod.get_db().execute(
        "SELECT action, meta_json FROM audit_log ORDER BY seq DESC LIMIT 1"
    ).fetchone()
    assert row["action"] == "ai.call"
    meta = json.loads(row["meta_json"])
    assert meta["model"] == "chat-model"
    assert meta["purpose"] == "unit.chat" and meta["ok"] is True


def test_chat_reason_empty_content_is_cut_off_never_the_reasoning_text(gate):
    """ERRATA E17 (amends CONTRACT §3): a thinking model that spent its whole
    budget thinking returned no answer; its reasoning is not handed to a parser."""
    from balm.core import db as db_mod
    from core_conftest import mkuser

    uid = mkuser()
    Gate.body = {
        "choices": [{"finish_reason": "length",
                     "message": {"content": "",
                                 "reasoning": "chain of synthetic thought"}}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 900},
    }
    client = ai.AIClient(ai._SETTINGS)
    with pytest.raises(ai.AITruncated) as caught:
        client.chat([{"role": "user", "content": "why"}], role="reason",
                    max_tokens=500, purpose="unit.reason", user_id=uid)
    assert caught.value.code == "ai_truncated" and caught.value.tokens_out == 900
    sent = Gate.seen[-1]
    assert sent["json"]["model"] == "reasoning-model"
    assert sent["json"]["max_tokens"] >= 4000  # an explicit small limit is still floored
    meta = json.loads(db_mod.get_db().execute(
        "SELECT meta_json FROM audit_log ORDER BY seq DESC LIMIT 1").fetchone()["meta_json"])
    assert meta["ok"] is False and meta["tokens_out"] == 900
    # the default budget for the reasoning model is the gate's ceiling
    Gate.body = {"choices": [{"message": {"content": "synthetic answer"}}]}
    res = client.chat([{"role": "user", "content": "why"}], role="reason",
                      purpose="unit.reason", user_id=uid)
    assert res.text == "synthetic answer" and res.model == "reasoning-model"
    assert Gate.seen[-1]["json"]["max_tokens"] == 32768


def test_slow_model_call_surfaces_as_timeout_with_its_own_api_code(gate, monkeypatch):
    from balm.core import web
    from core_conftest import mkuser

    uid = mkuser()
    monkeypatch.setattr(ai, "MODEL_TIMEOUT_S", 0.3)
    Gate.sleep_s = 1.5
    Gate.body = {"choices": [{"message": {"content": "too late"}}]}
    client = ai.AIClient(ai._SETTINGS)
    with pytest.raises(ai.AITimeout) as caught:
        client.chat([{"role": "user", "content": "hi"}], purpose="unit.slow", user_id=uid)
    response = web._map_exception(caught.value)
    assert response.status_code == 503
    error = json.loads(response.body)["error"]
    assert error["code"] == "ai_timeout"
    assert error["message"] == "The AI took too long to answer. Please try again."


def test_vision_payload_shape(gate):
    from core_conftest import mkuser

    uid = mkuser()
    Gate.body = {"choices": [{"message": {"content": "looks synthetic"}}]}
    client = ai.AIClient(ai._SETTINGS)
    png = b"\x89PNG-fake-bytes-for-test"
    res = client.vision(png, "describe", purpose="unit.vision", user_id=uid)
    assert res.text == "looks synthetic" and res.model == "chat-model-longctx"
    sent = Gate.seen[-1]
    msg = sent["json"]["messages"][0]
    assert sent["json"]["model"] == "chat-model-longctx"  # vision stays on the 512k alias
    assert sent["json"]["max_tokens"] == 32768
    assert sent["json"]["chat_template_kwargs"] == {"enable_thinking": False}
    parts = msg["content"]
    img = [p for p in parts if p["type"] == "image_url"][0]
    assert img["image_url"]["url"].startswith("data:image/png;base64,")


def test_embed_returns_vectors(gate):
    from core_conftest import mkuser

    uid = mkuser()
    Gate.body = {"data": [{"embedding": [0.1, 0.2]}, {"embedding": [0.3, 0.4]}]}
    client = ai.AIClient(ai._SETTINGS)
    out = client.embed(["a", "b"], purpose="unit.embed", user_id=uid)
    assert out == [[0.1, 0.2], [0.3, 0.4]]
    assert Gate.seen[-1]["json"]["model"] == "embedding-model"


def test_unavailable_audits_not_ok(gate):
    from balm.core import db as db_mod
    from core_conftest import mkuser

    uid = mkuser()
    Gate.mode = "status500"
    client = ai.AIClient(ai._SETTINGS)
    with pytest.raises(ai.AIUnavailable):
        client.chat([{"role": "user", "content": "x"}], purpose="unit.fail",
                    user_id=uid)
    row = db_mod.get_db().execute(
        "SELECT meta_json FROM audit_log ORDER BY seq DESC LIMIT 1"
    ).fetchone()
    assert json.loads(row["meta_json"])["ok"] is False


def test_lit_search_parses_hits(gate):
    from core_conftest import mkuser

    uid = mkuser()
    Gate.body = {"hits": [
        {"pmid": "12345678", "title": "Synthetic title", "journal": "J Test",
         "year": 2026, "snippet": "fake snippet", "score": 0.9},
    ]}
    lit = ai.LitClient(ai._SETTINGS)
    hits = lit.search("query", k=5, user_id=uid, purpose="unit.lit")
    assert len(hits) == 1
    assert hits[0].pmid == "12345678" and hits[0].year == 2026
    from balm.core import db as db_mod

    row = db_mod.get_db().execute(
        "SELECT action FROM audit_log ORDER BY seq DESC LIMIT 1"
    ).fetchone()
    assert row["action"] == "lit.search"


def test_lit_search_carries_a_whole_passage_and_still_bounds_every_field(gate):
    """A literature hit is one passage of a paper. The passage limit used to be
    512 characters (the opening of an abstract, never its results). It is now
    LIT_PASSAGE_MAX: above the longest passage the service returned when it
    was measured (3,166 characters; abstracts up to 2,634), and still a bound
    on every hit."""
    from core_conftest import mkuser

    uid = mkuser()
    abstract = ("BACKGROUND: a made-up opening. " * 40
                + "RESULTS: a made-up finding with the number 42. " * 20
                + "CONCLUSIONS: a made-up last sentence.")
    assert 2000 < len(abstract) < 2600
    runaway = "a made-up word " * 2000        # 30,000 characters: nothing the service sends
    Gate.body = {"hits": [
        # the service's own shape: the passage is `text`, the paper under `provenance`
        {"doc_id": "pubmed:10000001", "text": abstract, "rerank_score": 3.5,
         "provenance": {"pmid": "10000001", "title": "Synthetic title", "journal": "J Test",
                        "pub_date": "2024", "section": "Abstract"}},
        {"pmid": "9" * 100, "title": "T" * 1000, "journal": "J" * 1000, "year": 2025,
         "snippet": runaway, "score": 0.5},
        {"pmid": "10000003", "title": "Past k", "journal": "J", "year": 2025, "snippet": "s", "score": 0.1},
    ]}
    hits = ai.LitClient(ai._SETTINGS).search("query", k=2, user_id=uid, purpose="unit.lit")
    assert len(hits) == 2, "never more hits than were asked for"
    whole, cut = hits
    assert whole.snippet == abstract and whole.snippet.endswith("CONCLUSIONS: a made-up last sentence.")
    assert (whole.pmid, whole.title, whole.journal, whole.year) == ("10000001", "Synthetic title", "J Test", 2024)
    assert ai.LIT_PASSAGE_MAX == 4000 and cut.snippet == runaway[:4000]
    assert (len(cut.pmid), len(cut.title), len(cut.journal)) == (32, 256, 128)
    assert ai.MAX_RESPONSE_BYTES == 16 * 1024 * 1024, "the bound on the whole answer is unchanged"


# ------------------------------------------- LitClient extension (LIBRARY)
def test_lit_doc_get(gate):
    from core_conftest import mkuser

    uid = mkuser()
    Gate.body = {"doc_id": "pubmed:42927914", "title": "Synthetic doc"}
    lit = ai.LitClient(ai._SETTINGS)
    out = lit.doc("pubmed:42927914", user_id=uid, purpose="unit.lit")
    assert out["title"] == "Synthetic doc"
    assert Gate.seen[-1]["path"] == "/doc/pubmed%3A42927914"
    from balm.core import db as db_mod

    row = db_mod.get_db().execute(
        "SELECT action FROM audit_log ORDER BY seq DESC LIMIT 1"
    ).fetchone()
    assert row["action"] == "lit.doc"


def test_lit_similar_parses_hits_and_caps_k(gate):
    from core_conftest import mkuser

    uid = mkuser()
    Gate.body = {"hits": [
        {"pmid": "11111111", "title": "Similar one", "journal": "J T",
         "year": 2025, "snippet": "s", "score": 0.5},
        {"pmid": "22222222", "title": "Similar two", "journal": "J T",
         "year": 2024, "snippet": "s", "score": 0.4},
    ]}
    lit = ai.LitClient(ai._SETTINGS)
    hits = lit.similar("pubmed:1", k=1, user_id=uid, purpose="unit.lit")
    assert len(hits) == 1
    assert hits[0].pmid == "11111111"
    assert Gate.seen[-1]["json"] == {"doc_id": "pubmed:1", "k": 1}


def test_lit_cite_json_field(gate):
    from core_conftest import mkuser

    uid = mkuser()
    Gate.body = {"citation": "@article{key, title={Synthetic}}"}
    lit = ai.LitClient(ai._SETTINGS)
    out = lit.cite("pubmed:2", user_id=uid, purpose="unit.lit")
    assert out == "@article{key, title={Synthetic}}"
    assert Gate.seen[-1]["path"] == "/cite/pubmed%3A2?format=bibtex"


def test_lit_cite_plain_text_body(gate):
    from core_conftest import mkuser

    uid = mkuser()
    Gate.text_body = "1. Author A. Synthetic paper. 2026."
    lit = ai.LitClient(ai._SETTINGS)
    out = lit.cite("pubmed:3", fmt="ama", user_id=uid, purpose="unit.lit")
    assert out == "1. Author A. Synthetic paper. 2026."
    assert Gate.seen[-1]["path"] == "/cite/pubmed%3A3?format=ama"


def test_lit_stats_dict(gate):
    from core_conftest import mkuser

    uid = mkuser()
    Gate.body = {"total": 123, "by_year": {}}
    lit = ai.LitClient(ai._SETTINGS)
    out = lit.stats(user_id=uid, purpose="unit.lit")
    assert out == {"total": 123, "by_year": {}}
    assert Gate.seen[-1]["path"] == "/stats"


def test_lit_extension_degrades_when_lit_base_unset(core):
    """F-ORCH-7 surface: every LitClient method degrades to AIUnavailable
    (never ConfigError) when BALM_LIT_BASE is empty."""
    from core_conftest import mkuser

    uid = mkuser()
    s = Settings(env="dev", data_dir=core["data"],
                 master_key_file=core["key"],
                 public_origin="http://testserver")
    lit = ai.LitClient(s)  # uses ITS settings, not the global _SETTINGS
    with pytest.raises(ai.AIUnavailable, match="not configured"):
        lit.doc("pubmed:1", user_id=uid, purpose="t")
    with pytest.raises(ai.AIUnavailable, match="not configured"):
        lit.similar("pubmed:1", user_id=uid, purpose="t")
    with pytest.raises(ai.AIUnavailable, match="not configured"):
        lit.cite("pubmed:1", user_id=uid, purpose="t")
    with pytest.raises(ai.AIUnavailable, match="not configured"):
        lit.stats(user_id=uid, purpose="t")


# ------------------------------------------------- ERRATA E35: reasoning fallback
_OK = {"choices": [{"message": {"content": "synthetic answer"}}],
       "usage": {"prompt_tokens": 5, "completion_tokens": 3}}


def _script(monkeypatch, replies):
    """Replace the gate POST: `replies` maps a requested alias to the outcomes of
    its calls in order (an exception to raise, or (body, deployment id))."""
    sent = []

    def fake_post(url, *, json_body=None, headers=None, timeout=30.0, local_only=False):
        sent.append(json_body)
        outcome = replies[json_body["model"]].pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        body, model_id = outcome
        return ai._GateData({"model": json_body["model"], **body}, model_id)

    monkeypatch.setattr(ai, "_http_post", fake_post)
    return sent


def _ai_rows(n):
    from balm.core import db as db_mod
    rows = db_mod.get_db().execute(
        "SELECT meta_json FROM audit_log WHERE action = 'ai.call' ORDER BY seq DESC LIMIT ?", (n,)
    ).fetchall()
    return [json.loads(r["meta_json"]) for r in rows][::-1]  # oldest first


def test_gate_error_status_is_kept_on_the_exception(gate):
    Gate.mode = "status500"
    with pytest.raises(ai.GateStatusError) as caught:
        ai._http_post(gate["base"] + "/v1/chat/completions", json_body={})
    assert caught.value.status == 500 and caught.value.code == "ai_unavailable"
    assert isinstance(caught.value, ai.AIUnavailable)  # every existing handler still catches it
    Gate.mode, Gate.status, Gate.body = "ok", 429, {"error": "synthetic: no deployments available"}
    try:
        with pytest.raises(ai.GateStatusError) as caught:
            ai._http_post(gate["base"] + "/v1/chat/completions", json_body={})
        assert caught.value.status == 429
    finally:
        Gate.status = 200


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
def test_reason_falls_back_to_the_chat_model_when_the_reasoning_model_is_unavailable(gate, monkeypatch, status):
    from core_conftest import mkuser

    uid = mkuser()
    sent = _script(monkeypatch, {"reasoning-model": [ai.GateStatusError(status)],
                                 "chat-model": [(_OK, "demo-chat-a")]})
    res = ai.AIClient(ai._SETTINGS).chat([{"role": "user", "content": "why"}], role="reason",
                                         json_mode=True, temperature=0.1,
                                         purpose="unit.reason", user_id=uid)
    assert res.text == "synthetic answer"
    # the reply names the model that wrote it, and says what was asked first
    assert res.model == "chat-model" and res.fallback_from == "reasoning-model"
    assert res.model_id == "demo-chat-a"
    first, second = sent
    assert [first["model"], second["model"]] == ["reasoning-model", "chat-model"]
    assert first["disable_fallbacks"] is True and second["disable_fallbacks"] is True
    assert second["messages"] == first["messages"] and second["temperature"] == 0.1
    assert second["response_format"] == {"type": "json_object"}
    assert second["max_tokens"] <= ai.output_ceiling(ai._SETTINGS, "chat")
    older, newest = _ai_rows(2)
    assert older["model"] == "reasoning-model" and older["ok"] is False and "fallback_from" not in older
    assert newest["model"] == "chat-model" and newest["ok"] is True
    assert newest["fallback_from"] == "reasoning-model" and newest["purpose"] == "unit.reason"


@pytest.mark.parametrize("failure", [
    ai.GateStatusError(400), ai.GateStatusError(401), ai.GateStatusError(404),
    ai.AITimeout("synthetic: no answer in time"),
    ai.AITruncated("synthetic: cut off"),
    ai.AIUnavailable("gate unreachable: ConnectError"),
    ai.EgressRefused("synthetic: refused destination"),
], ids=lambda e: f"{type(e).__name__}-{getattr(e, 'status', '')}")
def test_reason_does_not_fall_back_for_any_other_failure(gate, monkeypatch, failure):
    from core_conftest import mkuser

    sent = _script(monkeypatch, {"reasoning-model": [failure],
                                 "chat-model": [(_OK, "demo-chat-a")]})
    with pytest.raises(type(failure)):
        ai.AIClient(ai._SETTINGS).chat([{"role": "user", "content": "why"}], role="reason",
                                       purpose="unit.reason", user_id=mkuser())
    assert [b["model"] for b in sent] == ["reasoning-model"]


def test_reason_does_not_fall_back_when_the_gate_answers_with_another_model(gate, monkeypatch):
    from core_conftest import mkuser

    sent = _script(monkeypatch, {"reasoning-model": [({**_OK, "model": "a small local model"}, "x")],
                                 "chat-model": [(_OK, "demo-chat-a")]})
    with pytest.raises(ai.AIUnavailable, match="unexpected model"):
        ai.AIClient(ai._SETTINGS).chat([{"role": "user", "content": "why"}], role="reason",
                                       purpose="unit.reason", user_id=mkuser())
    assert [b["model"] for b in sent] == ["reasoning-model"]


def test_chat_role_never_falls_back(gate, monkeypatch):
    from core_conftest import mkuser

    sent = _script(monkeypatch, {"chat-model": [ai.GateStatusError(503)]})
    with pytest.raises(ai.GateStatusError):
        ai.AIClient(ai._SETTINGS).chat([{"role": "user", "content": "hi"}],
                                       purpose="unit.chat", user_id=mkuser())
    assert len(sent) == 1


def test_reason_fallback_that_also_fails_fails_visibly_and_both_are_audited(gate, monkeypatch):
    from core_conftest import mkuser

    sent = _script(monkeypatch, {"reasoning-model": [ai.GateStatusError(500)],
                                 "chat-model": [ai.GateStatusError(503)]})
    with pytest.raises(ai.GateStatusError) as caught:
        ai.AIClient(ai._SETTINGS).chat([{"role": "user", "content": "why"}], role="reason",
                                       purpose="unit.reason", user_id=mkuser())
    assert caught.value.status == 503 and len(sent) == 2
    older, newest = _ai_rows(2)
    assert (older["model"], older["ok"]) == ("reasoning-model", False)
    assert (newest["model"], newest["ok"], newest["fallback_from"]) == ("chat-model", False, "reasoning-model")


def test_reason_fallback_reply_must_come_from_a_pinned_chat_deployment_in_prod(gate, monkeypatch):
    import dataclasses
    from core_conftest import mkuser

    prod = dataclasses.replace(ai._SETTINGS, env="prod")
    ai.configure(prod)
    uid = mkuser()
    sent = _script(monkeypatch, {"reasoning-model": [ai.GateStatusError(500)],
                                 "chat-model": [(_OK, "demo-vision"), (_OK, "demo-vision")]})
    with pytest.raises(ai.DeploymentRefused):
        ai.AIClient(prod).chat([{"role": "user", "content": "why"}], role="reason",
                               purpose="unit.reason", user_id=uid)
    assert [b["model"] for b in sent] == ["reasoning-model", "chat-model", "chat-model"]
    _script(monkeypatch, {"reasoning-model": [ai.GateStatusError(500)],
                          "chat-model": [(_OK, "demo-chat-a")]})
    res = ai.AIClient(prod).chat([{"role": "user", "content": "why"}], role="reason",
                                 purpose="unit.reason", user_id=uid)
    assert (res.model, res.model_id, res.fallback_from) == ("chat-model", "demo-chat-a", "reasoning-model")
