"""balm.core.weblookup — the web-lookup client for the operator's search
gateway, and its settings. No request leaves the test process: the one
outbound function (_send) is replaced, and its own behaviour is checked
against an httpx mock transport. Medicine names here are real generic names
only where the shape rules need a familiar example; nothing about a person."""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import httpx
import pytest

from balm.core import audit as audit_mod
from balm.core import weblookup as wl
from balm.core.config import ENV_DEFAULTS, ConfigError, Settings
from balm.testing import make_harness

ROOT = Path(__file__).resolve().parents[2]
TOKEN = "synthetic-gateway-token-0123456789"
GATEWAY = "http://gateway.test:8800"
PURPOSE = "meds_interactions"   # the one purpose registered for web lookups (balm.core.audit_fields)


# ----------------------------------------------------------------- settings
def test_the_gateway_needs_its_own_allowlist_entry():
    base = dict(env="test", ai_base="http://ai-gate.test:8443",
                ai_allowlist=("ai-gate.test:8443", "gateway.test:8800"))
    Settings(**base).validate_for_start()                       # not configured: fine
    with pytest.raises(ConfigError, match="weblookup_allowlist"):
        # being on the AI allowlist does not open the web lookup
        Settings(**base, weblookup_base=GATEWAY).validate_for_start()
    with pytest.raises(ConfigError, match="weblookup_allowlist"):
        Settings(**base, weblookup_base=GATEWAY, weblookup_allowlist=("gateway.test:8801",)).validate_for_start()
    Settings(**base, weblookup_base=GATEWAY, weblookup_allowlist=("gateway.test:8800",)).validate_for_start()
    with pytest.raises(ConfigError, match="query"):
        Settings(**base, weblookup_base=GATEWAY + "/?x=1", weblookup_allowlist=("gateway.test:8800",)
                 ).validate_for_start()
    with pytest.raises(ConfigError):
        Settings(**base, weblookup_base="ftp://gateway.test", weblookup_allowlist=("gateway.test:21",)
                 ).validate_for_start()
    # and the other way round: the web-lookup allowlist does not open the AI egress
    with pytest.raises(ConfigError, match="ai_allowlist"):
        Settings(env="test", ai_base="http://ai-gate.test:8443", ai_allowlist=(),
                 weblookup_allowlist=("ai-gate.test:8443",)).validate_for_start()


def test_settings_come_from_three_environment_variables(monkeypatch, tmp_path):
    names = [name for name, _default in ENV_DEFAULTS]
    assert names[-3:] == ["BALM_WEBLOOKUP_BASE", "BALM_WEBLOOKUP_TOKEN_FILE", "BALM_WEBLOOKUP_ALLOWLIST"]
    assert [dict(ENV_DEFAULTS)[n] for n in names[-3:]] == ["", "", ""], "off unless the operator turns it on"
    for name in names:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("BALM_ENV", "test")
    off = Settings.from_env()
    assert (off.weblookup_base, off.weblookup_token_file, off.weblookup_allowlist) == ("", "", ())
    assert wl.WebLookup(off).state() == {"available": False, "reason": "web lookup is not set up on this server"}
    monkeypatch.setenv("BALM_WEBLOOKUP_BASE", GATEWAY)
    monkeypatch.setenv("BALM_WEBLOOKUP_TOKEN_FILE", str(tmp_path / "token"))
    monkeypatch.setenv("BALM_WEBLOOKUP_ALLOWLIST", " Gateway.test:8800 , other.test:1 ")
    on = Settings.from_env()
    assert on.weblookup_base == GATEWAY and on.weblookup_token_file == str(tmp_path / "token")
    assert on.weblookup_allowlist == ("gateway.test:8800", "other.test:1")
    monkeypatch.setenv("BALM_WEBLOOKUP_ALLOWLIST", "")
    with pytest.raises(ConfigError):
        Settings.from_env()


def test_the_env_example_lists_the_same_variables_in_the_same_order():
    import importlib.util
    spec = importlib.util.spec_from_file_location("check_env_example", ROOT / "deploy/check_env_example.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    app, below = mod.example_names(str(ROOT / "deploy/balm.env.example"))
    assert [name for _line, name in app] == [name for name, _default in ENV_DEFAULTS]
    assert below == []


# -------------------------------------------------------------------- names
def test_only_text_shaped_like_a_medicine_name_becomes_a_name():
    for good in ("warfarin", "Tylenol PM", "St. John's wort", "omega-3", "B12", "5-HTP", "Co-Q10",
                 "amoxicillin clavulanate", "’tis".replace("’", "x")):
        assert str(wl.candidate_name(good)) == " ".join(good.split())
    assert wl.candidate_name("  St.  John’s   wort ") == "St. John's wort"
    for bad in ("", "x", "2026-11-10", "born 1961", "call 555 0100", "a@b.test", "https://x.test/y",
                "warfarin; drop table", "my mother's heart pills from the clinic visit", "ibuprofen 1234 forte",
                "w" * 61, "-dash", 42, None, ["warfarin"], "line\nbreak?", "name (note)"):
        with pytest.raises(wl.QueryRefused):
            wl.candidate_name(bad)
    with pytest.raises(wl.QueryRefused):
        wl.Name("warfarin", True)                    # names are minted by the two functions only
    typed, known = wl.candidate_name("Coumadin"), wl.resolved_name("warfarin")
    assert (typed.resolved, known.resolved) == (False, True)
    assert wl.resolved_name("insulin, regular (human)") == "insulin regular human"
    with pytest.raises(wl.QueryRefused):
        wl.resolved_name("see notes from 2026-11-10")


def test_a_name_containing_the_persons_own_name_is_refused():
    forbid = ["Patricia", "Example", "pe"]           # two-letter words are too short to mean anything
    with pytest.raises(wl.QueryRefused):
        wl.candidate_name("Patricia's tablets", forbid=forbid)
    with pytest.raises(wl.QueryRefused):
        wl.candidate_name("example brand", forbid=forbid)
    assert wl.candidate_name("pe ointment", forbid=forbid) == "pe ointment"
    assert wl.candidate_name("warfarin", forbid=forbid) == "warfarin"


def test_the_query_builder_takes_confirmed_names_and_fixed_words_only():
    a, b = wl.resolved_name("warfarin"), wl.resolved_name("ibuprofen")
    assert wl.build_query([a, b]) == "warfarin ibuprofen interaction"
    assert wl.build_query([a], ["drug", "interactions"]) == "warfarin drug interactions"
    refused = [
        ([wl.candidate_name("Coumadin"), b], ["interaction"]),     # typed, not confirmed by the lookup
        (["warfarin", b], ["interaction"]),                        # a plain string
        ([a, b], ["interaction", "diabetes"]),                     # a word outside the vocabulary
        ([a, b], ["interaction for a 64 year old"]),
        ([a, b], ["interaction"] * 5),
        ([], ["interaction"]),
        ([a, b, a, b], ["interaction"]),
        ([a, b], [7]),
    ]
    for names, words in refused:
        with pytest.raises(wl.QueryRefused):
            wl.build_query(names, words)
    assert "diabetes" not in wl.VOCABULARY and all(w.isalpha() and w.islower() for w in wl.VOCABULARY)


def test_a_fetch_address_is_one_of_the_fixed_public_sources():
    typed, known = wl.candidate_name("Tylenol PM"), wl.resolved_name("WARFARIN SODIUM")
    assert wl.fetch_url("rxnorm.id", name=typed) == "https://rxnav.nlm.nih.gov/REST/rxcui.json?name=Tylenol%20PM&search=2"
    assert wl.fetch_url("rxnorm.ingredients", number="11289") == \
        "https://rxnav.nlm.nih.gov/REST/rxcui/11289/related.json?tty=IN"
    assert wl.fetch_url("label.terms", name=wl.resolved_name("warfarin")) == \
        "https://api.fda.gov/drug/label.json?search=openfda.generic_name:%22warfarin%22&count=openfda.generic_name.exact"
    assert wl.fetch_url("label", name=known) == (
        "https://api.fda.gov/drug/label.json?search=openfda.generic_name.exact:%22WARFARIN%20SODIUM%22"
        "+AND+_exists_:drug_interactions&limit=1&sort=effective_time:desc")
    assert "_exists_" not in wl.fetch_url("label.any", name=known)
    assert wl.fetch_url("medlineplus.link", number="5640").startswith("https://connect.medlineplus.gov/service?")
    page = "https://medlineplus.gov/druginfo/meds/a682159.html"
    assert wl.fetch_url("medlineplus.page", page=page) == page
    hosts = {wl.fetch_url(s, name=known, number="1", page=page).split("/")[2] for s in wl.FETCH_SOURCES}
    assert hosts == {"rxnav.nlm.nih.gov", "api.fda.gov", "connect.medlineplus.gov", "medlineplus.gov"}
    for source, kw in (("anywhere", {"name": known}), ("label", {"name": typed}), ("label", {"name": "warfarin"}),
                       ("label", {}), ("rxnorm.ingredients", {"number": "11289/../x"}),
                       ("rxnorm.ingredients", {"number": 11289}), ("medlineplus.link", {"number": "abc"}),
                       ("medlineplus.page", {"page": page + "?q=name"}),
                       ("medlineplus.page", {"page": "https://evil.example.test/druginfo/meds/a1.html"}),
                       ("medlineplus.page", {"page": "https://medlineplus.gov/druginfo/meds/../../x.html"})):
        with pytest.raises(wl.QueryRefused):
            wl.fetch_url(source, **kw)
    assert wl.slug("St. John's wort extract") == "st_john_s_wort_extract" and wl.slug("!!") == "name"


# ------------------------------------------------------------------- client
class Wire:
    """Stands in for weblookup._send: records what would leave, answers from a queue."""

    def __init__(self, user_id):
        self.user_id = user_id
        self.sent: list[dict] = []
        self.replies: list = []
        self.slept: list[float] = []
        self.audit_seen: list[int] = []

    def __call__(self, method, url, *, headers, json_body=None, timeout):
        self.audit_seen.append(len(web_rows(self.user_id)))
        assert wl._ONE_AT_A_TIME.locked(), "requests go to the gateway one at a time"
        self.sent.append({"method": method, "url": url, "headers": headers, "body": json_body, "timeout": timeout})
        reply = self.replies.pop(0) if self.replies else (200, {}, {"success": True, "results": []})
        if isinstance(reply, Exception):
            raise reply
        status, headers_out, body = reply
        return status, headers_out, body if isinstance(body, bytes) else json.dumps(body).encode()


def web_rows(user_id) -> list[dict]:
    return [e for e in reversed(audit_mod.for_subject(user_id, limit=200)) if e["action"].startswith("web.")]


@pytest.fixture()
def world(monkeypatch, tmp_path):
    h = make_harness(lanes=[])
    try:
        user = h.login()
        token = tmp_path / "gateway.token"
        token.write_text(TOKEN + "\n")
        settings = dataclasses.replace(h.settings, weblookup_base=GATEWAY + "/", weblookup_token_file=str(token),
                                       weblookup_allowlist=("gateway.test:8800",))
        wire = Wire(user.user["id"])
        monkeypatch.setattr(wl, "_send", wire)
        monkeypatch.setattr(wl, "_sleep", wire.slept.append)
        monkeypatch.setattr(wl, "_last_search", 0.0)
        yield type("World", (), {"client": wl.WebLookup(settings), "settings": settings, "wire": wire,
                                 "uid": user.user["id"], "token": token, "harness": h})
    finally:
        h.close()


W, I = wl.resolved_name("warfarin"), wl.resolved_name("ibuprofen")


def test_search_sends_names_and_the_token_and_reads_the_hits(world):
    world.wire.replies.append((200, {}, {"success": True, "results": [
        {"title": "Synthetic  page", "url": "https://pages.example.test/a", "snippet": "A  snippet.", "rank": 1},
        {"title": "With a passage", "url": "https://pages.example.test/b", "snippet": "blurb",
         "passage_text": "The passage of the page."},
        {"title": "not a web address", "url": "javascript:alert(1)", "snippet": "x"},
        "junk"]}))
    hits = world.client.search([W, I], user_id=world.uid, purpose="meds_interactions")
    assert [(h.title, h.url, h.snippet) for h in hits] == [
        ("Synthetic page", "https://pages.example.test/a", "A snippet."),
        ("With a passage", "https://pages.example.test/b", "The passage of the page.")]
    (sent,) = world.wire.sent
    assert sent["method"] == "GET" and sent["body"] is None and sent["timeout"] == wl.SEARCH_TIMEOUT_S
    assert sent["url"] == GATEWAY + "/v1/search?q=warfarin+ibuprofen+interaction&limit=6&rerank=true&language=en"
    assert sent["headers"]["Authorization"] == "Bearer " + TOKEN
    # the audit entry was written before the request left: what kind of lookup,
    # for which purpose and about how many medicines. Never which medicines
    # (security review H6: the trail is plain text and outlives the account).
    assert world.wire.audit_seen == [1]
    (row,) = web_rows(world.uid)
    assert row["action"] == "web.search" and row["subject_user_id"] == world.uid
    assert row["meta"] == {"kind": "search", "purpose": "meds_interactions", "names": 2,
                           "words": 1, "attempt": 1}
    assert TOKEN not in json.dumps(row)
    assert "warfarin" not in json.dumps(row) and "ibuprofen" not in json.dumps(row)


def test_search_can_be_limited_to_the_known_public_sources_only(world):
    world.client.search([W], ["label"], limit=99, include_domains=["dailymed.nlm.nih.gov", "medlineplus.gov"],
                        user_id=world.uid, purpose=PURPOSE)
    assert world.wire.sent[0]["url"].endswith(
        "/v1/search?q=warfarin+label&limit=10&rerank=true&language=en"
        "&include_domains=dailymed.nlm.nih.gov%2Cmedlineplus.gov")
    for kw in ({"include_domains": ["anything.example.test"]}, {"words": ["free text"]},
               {"names": [wl.candidate_name("Coumadin")]}, {"names": ["warfarin and my other details"]}):
        args = {"names": [W], "words": ["interaction"], **kw}
        with pytest.raises(wl.QueryRefused):
            world.client.search(args.pop("names"), args.pop("words"), user_id=world.uid, purpose=PURPOSE, **args)
    assert len(world.wire.sent) == 1 and len(web_rows(world.uid)) == 1, "a refused query is neither sent nor logged as sent"


def test_fetch_posts_one_fixed_source_and_says_when_the_page_was_cut(world):
    world.wire.replies.append((200, {}, {"ok": True, "status": 200, "text": "x" * 50000, "error": None}))
    page = world.client.fetch("label", name=wl.resolved_name("WARFARIN SODIUM"), user_id=world.uid, purpose=PURPOSE)
    assert page.ok and page.cut and page.status == 200 and len(page.text) == 50000
    (sent,) = world.wire.sent
    assert sent["method"] == "POST" and sent["url"] == GATEWAY + "/v1/fetch"
    assert sent["body"] == {"url": wl.fetch_url("label", name=wl.resolved_name("WARFARIN SODIUM")), "max_chars": 50000}
    world.wire.replies.append((200, {}, {"ok": False, "status": 404, "text": "", "error": "HTTP 404"}))
    missing = world.client.fetch("rxnorm.ingredients", number="11289", about=W, max_chars=10 ** 9,
                                 user_id=world.uid, purpose=PURPOSE)
    assert (missing.ok, missing.cut, missing.status, missing.error) == (False, False, 404, "HTTP 404")
    assert world.wire.sent[1]["body"]["max_chars"] == 50000, "never more than the gateway's ceiling"
    rows = web_rows(world.uid)
    assert [r["action"] for r in rows] == ["web.fetch", "web.fetch"]
    assert rows[0]["meta"] == {"kind": "fetch", "purpose": PURPOSE, "names": 1, "source": "label",
                               "attempt": 1}
    assert rows[1]["meta"] == {"kind": "fetch", "purpose": PURPOSE, "names": 1, "source": "rxnorm.ingredients",
                               "attempt": 1}
    for row in rows:   # neither the medicine nor its RxNorm number is in the trail
        assert "warfarin" not in json.dumps(row)
        assert "11289" not in json.dumps([row["meta"], row["target_type"], row["target_id"]])
    for kw in ({"source": "https://anywhere.example.test/"}, {"source": "rxnorm.ingredients", "number": "11289"},
               {"source": "label", "name": "warfarin"}):
        with pytest.raises(wl.QueryRefused):        # unknown source; no medicine named; not a Name
            world.client.fetch(kw.pop("source"), user_id=world.uid, purpose=PURPOSE, **kw)
    assert len(world.wire.sent) == 2


def test_ask_pack_posts_the_same_whitelisted_query(world):
    world.wire.replies.append((200, {}, {"success": True, "citations": [
        {"title": "T", "url": "https://pages.example.test/c", "passage": {"text": "From the page itself."}}]}))
    hits = world.client.ask_pack([W, I], fetch_top=9, user_id=world.uid, purpose=PURPOSE)
    assert [(h.url, h.snippet) for h in hits] == [("https://pages.example.test/c", "From the page itself.")]
    (sent,) = world.wire.sent
    assert sent["url"] == GATEWAY + "/v1/ask-pack"
    assert sent["body"] == {"q": "warfarin ibuprofen interaction", "limit": 6, "fetch_top": 4, "language": "en",
                            "rerank": True}
    assert web_rows(world.uid)[0]["meta"]["kind"] == "ask_pack"
    with pytest.raises(wl.QueryRefused):
        world.client.ask_pack([W], ["anything else"], user_id=world.uid, purpose=PURPOSE)


def test_no_address_or_no_token_means_not_set_up_and_nothing_is_sent(world):
    for change in ({"weblookup_base": ""}, {"weblookup_token_file": ""},
                   {"weblookup_token_file": str(world.token) + ".absent"}):
        client = wl.WebLookup(dataclasses.replace(world.settings, **change))
        assert client.state() == {"available": False, "reason": "web lookup is not set up on this server"}
        with pytest.raises(wl.NotSetUp, match="web lookup is not set up on this server"):
            client.search([W, I], user_id=world.uid, purpose=PURPOSE)
    world.token.write_text("  \n")
    with pytest.raises(wl.NotSetUp):
        world.client.fetch("rxnorm.id", name=W, user_id=world.uid, purpose=PURPOSE)
    assert wl.WebLookup(None).state()["available"] is False
    assert world.wire.sent == [] and web_rows(world.uid) == []


def test_an_address_outside_the_web_lookup_allowlist_is_refused(world):
    # the gateway host sits on the AI allowlist only: that does not open it
    settings = dataclasses.replace(world.settings, weblookup_allowlist=(),
                                   ai_allowlist=(*world.settings.ai_allowlist, "gateway.test:8800"))
    client = wl.WebLookup(settings)
    assert client.state()["available"] is False and "allowlist" in client.state()["reason"]
    with pytest.raises(wl.EgressRefused, match="web-lookup allowlist"):
        client.search([W, I], user_id=world.uid, purpose=PURPOSE)
    other = wl.WebLookup(dataclasses.replace(world.settings, weblookup_base="http://elsewhere.test:8800"))
    with pytest.raises(wl.EgressRefused):
        other.fetch("rxnorm.id", name=W, user_id=world.uid, purpose=PURPOSE)
    assert world.wire.sent == [] and web_rows(world.uid) == []
    assert world.client.state() == {"available": True, "reason": ""}


def test_one_retry_after_a_failure_and_every_attempt_is_audited(world):
    world.wire.replies += [(503, {}, b"busy"), (200, {}, {"success": True, "results": []})]
    assert world.client.search([W, I], user_id=world.uid, purpose=PURPOSE) == []
    assert len(world.wire.sent) == 2 and world.wire.slept[0] == wl.RETRY_PAUSE_S
    assert len(world.wire.slept) == 2 and world.wire.slept[1] <= wl.SEARCH_MIN_INTERVAL_S   # the search pacing
    assert [r["meta"]["attempt"] for r in web_rows(world.uid)] == [1, 2]
    world.wire.replies += [wl.LookupTimeout("slow"), (200, {}, {"ok": True, "text": "page", "status": 200})]
    assert world.client.fetch("rxnorm.id", name=W, user_id=world.uid, purpose=PURPOSE).text == "page"
    assert len(world.wire.sent) == 4
    world.wire.replies += [(502, {}, b""), (500, {}, b"")]
    with pytest.raises(wl.LookupUnavailable, match="500"):
        world.client.fetch("rxnorm.id", name=W, user_id=world.uid, purpose=PURPOSE)
    world.wire.replies += [wl.LookupTimeout("slow"), wl.LookupTimeout("slow again")]
    with pytest.raises(wl.LookupTimeout):
        world.client.fetch("rxnorm.id", name=W, user_id=world.uid, purpose=PURPOSE)
    assert len(world.wire.sent) == 8, "two tries each, never a third"


def test_a_busy_gateway_is_given_the_time_it_asks_for(world):
    world.wire.replies += [(429, {"retry-after": "3"}, b""), (200, {}, {"success": True, "results": []})]
    world.client.fetch("rxnorm.id", name=W, user_id=world.uid, purpose=PURPOSE)
    assert world.wire.slept == [3.0]
    world.wire.replies += [(429, {"retry-after": "600"}, b""), (429, {}, b"")]
    with pytest.raises(wl.RateLimited):
        world.client.fetch("rxnorm.id", name=W, user_id=world.uid, purpose=PURPOSE)
    assert world.wire.slept == [3.0, wl.RETRY_AFTER_MAX_S]
    world.wire.replies += [(429, {"retry-after": "soon"}, b""), (200, {}, {"ok": True, "text": "t"})]
    world.client.fetch("rxnorm.id", name=W, user_id=world.uid, purpose=PURPOSE)
    assert world.wire.slept[-1] == 1.0


def test_answers_that_must_not_be_retried_or_followed(world):
    for reply, error, text in (((401, {}, b""), wl.LookupUnavailable, "token"),
                               ((403, {}, b""), wl.LookupUnavailable, "token"),
                               ((302, {"location": "http://elsewhere.test/"}, b""), wl.EgressRefused, "redirect"),
                               ((404, {}, b""), wl.LookupUnavailable, "404"),
                               ((200, {}, b"<html>not json</html>"), wl.LookupUnavailable, "could not be read"),
                               ((200, {}, b"[1, 2]"), wl.LookupUnavailable, "could not be read")):
        before = len(world.wire.sent)
        world.wire.replies.append(reply)
        with pytest.raises(error, match=text) as caught:
            world.client.fetch("rxnorm.id", name=W, user_id=world.uid, purpose=PURPOSE)
        assert len(world.wire.sent) == before + 1
        assert TOKEN not in str(caught.value)


def test_nothing_is_sent_when_the_audit_entry_cannot_be_written(world, monkeypatch):
    def broken(*a, **kw):
        raise RuntimeError("audit store offline")
    monkeypatch.setattr(wl.audit, "record", broken)
    with pytest.raises(wl.LookupUnavailable, match="nothing was sent"):
        world.client.search([W, I], user_id=world.uid, purpose=PURPOSE)
    assert world.wire.sent == []


def test_searches_are_paced(world, monkeypatch):
    world.client.search([W, I], user_id=world.uid, purpose=PURPOSE)
    world.client.search([W, I], user_id=world.uid, purpose=PURPOSE)
    world.client.fetch("rxnorm.id", name=W, user_id=world.uid, purpose=PURPOSE)   # fetches are not paced
    assert len(world.wire.slept) == 1 and 0 < world.wire.slept[0] <= wl.SEARCH_MIN_INTERVAL_S


# ---------------------------------------------------------------- transport
REAL_CLIENT = httpx.Client


def with_transport(monkeypatch, handler):
    seen: dict = {}
    real = REAL_CLIENT

    def factory(*args, **kwargs):
        seen.update(kwargs)
        kwargs["transport"] = httpx.MockTransport(handler)
        return real(*args, **kwargs)
    monkeypatch.setattr(wl.httpx, "Client", factory)
    return seen


def test_the_one_outbound_call_follows_no_redirect_and_ignores_proxy_settings(monkeypatch):
    def handler(request):
        assert request.headers["authorization"] == "Bearer t"
        if request.url.path == "/moved":
            return httpx.Response(307, headers={"Location": "http://elsewhere.test/steal"})
        return httpx.Response(200, headers={"X-Thing": "1"}, json={"ok": True})
    seen = with_transport(monkeypatch, handler)
    status, headers, body = wl._send("POST", GATEWAY + "/v1/fetch", headers={"Authorization": "Bearer t"},
                                     json_body={"url": "u"}, timeout=5.0)
    assert (status, headers["x-thing"], json.loads(body)) == (200, "1", {"ok": True})
    assert seen["follow_redirects"] is False and seen["trust_env"] is False
    status, headers, _body = wl._send("GET", GATEWAY + "/moved", headers={"Authorization": "Bearer t"}, timeout=5.0)
    assert status == 307 and headers["location"] == "http://elsewhere.test/steal"   # handed back, never followed


def test_transport_failures_have_plain_reasons(monkeypatch):
    def raising(exc):
        def handler(request):
            raise exc("synthetic", request=request)
        return handler
    for exc, error in ((httpx.ReadTimeout, wl.LookupTimeout), (httpx.ConnectTimeout, wl.LookupUnavailable),
                       (httpx.ConnectError, wl.LookupUnavailable)):
        with_transport(monkeypatch, raising(exc))
        with pytest.raises(error) as caught:
            wl._send("GET", GATEWAY + "/v1/search", headers={}, timeout=1.0)
        assert (type(caught.value) is wl.LookupTimeout) == (exc is httpx.ReadTimeout)
    with_transport(monkeypatch, lambda request: httpx.Response(200, content=b"x" * (wl.MAX_RESPONSE_BYTES + 1)))
    with pytest.raises(wl.LookupUnavailable, match="too large"):
        wl._send("GET", GATEWAY + "/v1/search", headers={}, timeout=1.0)


def test_the_default_client_uses_the_settings_the_app_was_started_with(world):
    assert wl.active_settings() is world.harness.settings
    assert wl.client().state()["available"] is False   # the harness has no web lookup configured
