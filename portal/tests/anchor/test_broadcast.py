"""Transport tests with injected fake HTTP (no network)."""
import json

import pytest

from balm.anchor import broadcast as B


class FakeHttp:
    def __init__(self, routes):
        # routes: list of (status, text) returned per call in order, or Exception
        self.routes = list(routes)
        self.calls = []

    def __call__(self, url, body):
        self.calls.append((url, body))
        nxt = self.routes.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


TXID = "ab" * 32


class TestArcTransport:
    def test_success_json(self):
        http = FakeHttp([(200, json.dumps({"txid": TXID, "txStatus": "SEEN_ON_NETWORK"}))])
        arc = B.ArcTransport("https://arc.example.test", http=http)
        r = arc.broadcast("ff00")
        assert r.ok and r.txid == TXID and r.service == "arc"
        url, body = http.calls[0]
        assert url == "https://arc.example.test/v1/tx"
        assert body == {"rawTx": "ff00"}

    def test_created_status_accepted(self):
        http = FakeHttp([(201, json.dumps({"txid": TXID}))])
        r = B.ArcTransport("https://arc.example.test", http=http).broadcast("ff")
        assert r.ok

    def test_http_error(self):
        http = FakeHttp([(400, '{"detail": "bad tx"}')])
        r = B.ArcTransport("https://arc.example.test", http=http).broadcast("ff")
        assert not r.ok and "400" in r.detail and "bad tx" in r.detail

    def test_success_without_txid_is_failure(self):
        http = FakeHttp([(200, json.dumps({"txStatus": "SEEN"}))])
        r = B.ArcTransport("https://arc.example.test", http=http).broadcast("ff")
        assert not r.ok and "without txid" in r.detail

    def test_transport_exception_is_result(self):
        http = FakeHttp([OSError("dns gone")])
        r = B.ArcTransport("https://arc.example.test", http=http).broadcast("ff")
        assert not r.ok and "dns gone" in r.detail

    def test_base_url_trailing_slash(self):
        http = FakeHttp([(200, json.dumps({"txid": TXID}))])
        B.ArcTransport("https://arc.example.test/", http=http).broadcast("ff")
        assert http.calls[0][0] == "https://arc.example.test/v1/tx"


class TestWhatsOnChainTransport:
    def test_success_plain_txid(self):
        http = FakeHttp([(200, TXID)])
        woc = B.WhatsOnChainTransport("https://api.whatsonchain.com",
                                      network="testnet", http=http)
        r = woc.broadcast("ff00")
        assert r.ok and r.txid == TXID and r.service == "whatsonchain"
        url, body = http.calls[0]
        assert url == "https://api.whatsonchain.com/v1/bsv/testnet/tx/raw"
        assert body == {"txhex": "ff00"}

    def test_success_json_txid(self):
        http = FakeHttp([(200, json.dumps({"txid": TXID}))])
        r = B.WhatsOnChainTransport(http=http).broadcast("ff")
        assert r.ok and r.txid == TXID

    def test_error_status(self):
        http = FakeHttp([(500, "internal error")])
        r = B.WhatsOnChainTransport(http=http).broadcast("ff")
        assert not r.ok and "500" in r.detail

    def test_transport_exception(self):
        http = FakeHttp([TimeoutError("t")])
        r = B.WhatsOnChainTransport(http=http).broadcast("ff")
        assert not r.ok and "transport error" in r.detail


class TestFallback:
    def test_arc_primary_then_woc(self):
        http = FakeHttp([
            (503, '{"detail":"overloaded"}'),   # ARC fails
            (200, TXID),                        # WoC succeeds
        ])
        transports = B.default_transports(
            type("S", (), {"arc_url": "https://arc.example.test",
                           "woc_base": "https://woc.example.test",
                           "network": "mainnet"})(), http=http)
        assert [t.name for t in transports] == ["arc", "whatsonchain"]
        r = B.broadcast_with_fallback("ff00", TXID, transports)
        assert r.ok and r.service == "whatsonchain"
        assert http.calls[0][0].endswith("/v1/tx")
        assert http.calls[1][0].endswith("/v1/bsv/mainnet/tx/raw")

    def test_arc_wins_without_calling_woc(self):
        http = FakeHttp([(200, json.dumps({"txid": TXID}))])
        transports = B.default_transports(
            type("S", (), {"arc_url": "https://arc.example.test",
                           "woc_base": "https://woc.example.test",
                           "network": "mainnet"})(), http=http)
        r = B.broadcast_with_fallback("ff00", TXID, transports)
        assert r.ok and r.service == "arc"
        assert len(http.calls) == 1

    def test_all_fail_reports_last(self):
        http = FakeHttp([(500, "a"), (500, "b")])
        transports = B.default_transports(
            type("S", (), {"arc_url": "https://arc.example.test",
                           "woc_base": "https://woc.example.test",
                           "network": "mainnet"})(), http=http)
        r = B.broadcast_with_fallback("ff00", TXID, transports)
        assert not r.ok and r.service == "whatsonchain"

    def test_txid_mismatch_is_failure(self):
        class Liar:
            name = "liar"

            def broadcast(self, raw_hex):
                return B.BroadcastResult(True, "cd" * 32, self.name, "accepted")

        r = B.broadcast_with_fallback("ff00", TXID, [Liar()])
        assert not r.ok and "expected" in r.detail

    def test_no_transports(self):
        r = B.broadcast_with_fallback("ff00", TXID, [])
        assert not r.ok and "no transports" in r.detail


class TestExtractTxid:
    @pytest.mark.parametrize("text,expected", [
        (TXID, TXID),
        (json.dumps({"txid": TXID}), TXID),
        (json.dumps({"txid": TXID.upper()}), TXID.upper()),
        ("garbage", None),
        (json.dumps({"other": 1}), None),
        ("123", None),
    ])
    def test_variants(self, text, expected):
        assert B._extract_txid(text) == expected
