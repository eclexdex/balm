"""Broadcast transports, injected by the caller (tests inject fakes).

Primary   : ARC           POST <arc_url>/v1/tx        JSON {"rawTx": "<hex>"}
Fallback  : WhatsOnChain  POST <woc>/v1/bsv/<net>/tx/raw  JSON {"txhex": "<hex>"}

Endpoints come from configuration; nothing here touches the network by
itself — the HTTP layer is injected (`http` is any callable
(url, json_dict) -> (status_code, body_text)). The service layers fallback
ordering and an expected-txid integrity check on top.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Protocol
from urllib.parse import urlsplit

# http_post(url: str, body: dict) -> (status: int, text: str)
HttpPost = Callable[[str, dict], "tuple[int, str]"]


class TransportError(Exception):
    pass


@dataclass(frozen=True)
class BroadcastResult:
    ok: bool
    txid: str | None
    service: str
    detail: str


class Transport(Protocol):
    name: str

    def broadcast(self, raw_hex: str) -> BroadcastResult: ...


def _default_http_post() -> HttpPost:
    """No keyless, redirect-following requests transport in production.

    A reviewed authenticated BSV-only poster (allowlist, no redirects, bounded
    responses/timeouts) must be supplied explicitly. This kit contains neither
    endpoint credentials nor a production signing/broadcast approval path.
    """
    raise TransportError("reviewed authenticated BSV transport is not configured")


def _endpoint(base_url: str) -> str:
    try:
        parts = urlsplit(base_url)
        valid = (parts.scheme == "https" and parts.hostname and parts.port != 0
                 and not parts.username and not parts.password
                 and not parts.query and not parts.fragment
                 and parts.path in ("", "/") and not any(c.isspace() for c in base_url))
    except (ValueError, TypeError):
        valid = False
    if not valid:
        raise TransportError("explicit HTTPS BSV endpoint origin required (no URL secrets)")
    return base_url.rstrip("/")


def _extract_txid(payload) -> str | None:
    """Pull a txid out of ARC/WoC JSON or plain-text responses."""
    import json as _json

    if isinstance(payload, dict):
        txid = payload.get("txid")
        if (isinstance(txid, str) and len(txid) == 64
                and all(c in "0123456789abcdef" for c in txid.lower())):
            return txid
        return None
    if isinstance(payload, str):
        text = payload.strip().strip('"')
        if len(text) == 64 and all(c in "0123456789abcdef" for c in text.lower()):
            return text.lower()
        try:
            return _extract_txid(_json.loads(payload))
        except (ValueError, TypeError):
            return None
    return None


class ArcTransport:
    """ARC: POST <base>/v1/tx with {"rawTx": hex}. Success = 200/201 + txid."""

    name = "arc"

    def __init__(self, base_url: str, http: HttpPost | None = None):
        self.base_url = _endpoint(base_url)
        self._http = http

    def broadcast(self, raw_hex: str) -> BroadcastResult:
        url = f"{self.base_url}/v1/tx"
        try:
            http = self._http or _default_http_post()
            status, text = http(url, {"rawTx": raw_hex})
        except Exception as e:  # transport-level failure is a result, not a raise
            return BroadcastResult(False, None, self.name, f"transport error: {e}")
        if status in (200, 201):
            txid = _extract_txid(text)
            if txid:
                return BroadcastResult(True, txid, self.name, "accepted")
            return BroadcastResult(
                False, None, self.name, f"status {status} without txid: {text[:200]}"
            )
        return BroadcastResult(
            False, None, self.name, f"status {status}: {text[:200]}"
        )


class WhatsOnChainTransport:
    """WhatsOnChain: POST <base>/v1/bsv/<net>/tx/raw with {"txhex": hex}."""

    name = "whatsonchain"

    def __init__(self, base_url: str = "https://api.whatsonchain.com",
                 network: str = "mainnet", http: HttpPost | None = None):
        self.base_url = _endpoint(base_url)
        if network not in ("testnet", "mainnet"):
            raise TransportError("only BSV testnet/mainnet are supported")
        self.network = network
        self._http = http

    def broadcast(self, raw_hex: str) -> BroadcastResult:
        url = f"{self.base_url}/v1/bsv/{self.network}/tx/raw"
        try:
            http = self._http or _default_http_post()
            status, text = http(url, {"txhex": raw_hex})
        except Exception as e:
            return BroadcastResult(False, None, self.name, f"transport error: {e}")
        if status in (200, 201):
            txid = _extract_txid(text)
            if txid:
                return BroadcastResult(True, txid, self.name, "accepted")
            return BroadcastResult(
                False, None, self.name, f"status {status} without txid: {text[:200]}"
            )
        return BroadcastResult(
            False, None, self.name, f"status {status}: {text[:200]}"
        )


def broadcast_with_fallback(
    raw_hex: str,
    expected_txid: str | None,
    transports: list[Transport],
) -> BroadcastResult:
    """Try transports in order; first success wins.

    A service reporting a different txid than the locally computed one is a
    failure (integrity check), recorded with detail.
    """
    last = BroadcastResult(False, None, "none", "no transports configured")
    for t in transports:
        result = t.broadcast(raw_hex)
        if result.ok and expected_txid is not None and result.txid != expected_txid:
            result = BroadcastResult(
                False, result.txid, result.service,
                f"service returned txid {result.txid}, expected {expected_txid}",
            )
        if result.ok:
            return result
        last = result
    return last


def default_transports(settings, http: HttpPost | None = None) -> list[Transport]:
    """Explicit BSV endpoints; never submit a raw transaction keylessly."""
    if not settings.arc_url or not settings.woc_base:
        raise TransportError("ARC/WoC endpoints are not configured")
    if http is None:
        _default_http_post()  # gate before any key read/signing
    return [
        ArcTransport(settings.arc_url, http=http),
        WhatsOnChainTransport(settings.woc_base, network=settings.network, http=http),
    ]
