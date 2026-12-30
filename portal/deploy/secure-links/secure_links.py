"""balm secure-links — fail-closed internal encrypted transport kit.

BALM reaches its private AI gateway and literature service over a dedicated
loopback forwarder. The local leg (BALM -> 127.0.0.1 forwarder) is plaintext
HTTP on loopback, which the H2 transport gate (balm.core.config,
BALM_REQUIRE_HTTPS_EGRESS=1) already accepts as an on-machine address. The
far leg (forwarder -> private upstream) is mutual TLS: CA-verified server
cert with hostname check, client cert presented to the upstream, TLS >= 1.2,
and an SPKI pin of the upstream server key. There is no verification opt-out
anywhere: no env switch, no config key, no plaintext fallback.

Fail-closed rules enforced here:
  * listen address must be loopback;
  * upstream host:port must appear in this link's own allowlist (host scope
    preserved; the model pins in balm.core.ai are untouched);
  * server certificate must verify against the configured CA and hostname;
  * the upstream server's SubjectPublicKeyInfo must match the configured pin;
  * client/CA material must not be expired or expiring within the guard
    window (expiry_guard_days);
  * redirects are never followed: a 3xx whose Location leaves the pinned
    upstream host:port is refused with 502; a same-host 3xx passes through
    for the caller to decide (BALM's clients use follow_redirects=False);
  * every breach is answered with 502 and a redacted audit line — logs carry
    no path, query, header, body, key or certificate content.

Keys stay under BALM's existing key allows (this kit transports bytes and
never reads or logs an API key). Operator deployment requires a separate GO;
see README.md for the dry run, rollback and the parent wiring notes.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import http.client
import http.server
import ipaddress
import json
import socket
import ssl
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: F401  (pin helper types)

__all__ = [
    "SecureLinkError", "LinkConfig", "check_link", "verify_balm_shape",
    "LoopbackForwarder", "main",
]

KIT_VERSION = "1.0.0"

# Schema keys accepted in a link config. Anything else (insecure, verify,
# allow_insecure, tls_verify_off, ...) is a hard error: no opt-out exists.
_ALLOWED_KEYS = frozenset({
    "name", "listen_host", "listen_port", "upstream_host", "upstream_port",
    "ca_file", "client_cert", "client_key", "pin_spki_sha256",
    "expiry_guard_days", "allowlist", "timeout_s",
})

# Headers never forwarded on either leg (hop-by-hop + host; Host is rebuilt
# by http.client for the upstream leg, and the local leg's own Host is the
# forwarder's).
_HOP_HEADERS = frozenset({
    "host", "connection", "keep-alive", "proxy-authenticate",
    "proxy-authorization", "te", "trailer", "transfer-encoding", "upgrade",
    "content-length",
})

_MAX_BODY_BYTES = 8 * 1024 * 1024  # 8 MiB bound on one forwarded request


class SecureLinkError(Exception):
    """A secure-link configuration or transport breach. Always fatal."""


# --------------------------------------------------------------------- config

@dataclass(frozen=True)
class LinkConfig:
    name: str
    listen_host: str
    listen_port: int
    upstream_host: str
    upstream_port: int
    ca_file: str
    client_cert: str
    client_key: str
    pin_spki_sha256: str
    expiry_guard_days: int = 30
    allowlist: tuple = field(default_factory=tuple)
    timeout_s: float = 30.0

    @property
    def upstream_host_port(self) -> str:
        return f"{self.upstream_host}:{self.upstream_port}"

    @classmethod
    def from_json(cls, path) -> "LinkConfig":
        path = Path(path)
        try:
            raw = json.loads(path.read_text())
        except (OSError, ValueError) as e:
            raise SecureLinkError(f"cannot read link config {path}: {e}") from None
        if not isinstance(raw, dict):
            raise SecureLinkError(f"link config {path} must be a JSON object")
        unknown = sorted(set(raw) - _ALLOWED_KEYS)
        if unknown:
            # No insecure-verification opt-out: unknown keys are refused.
            raise SecureLinkError(
                f"link config {path}: unsupported keys {unknown}; "
                "no verification opt-out exists in secure-links")
        try:
            return cls(
                name=str(raw["name"]),
                listen_host=str(raw["listen_host"]),
                listen_port=int(raw["listen_port"]),
                upstream_host=str(raw["upstream_host"]),
                upstream_port=int(raw["upstream_port"]),
                ca_file=str(raw["ca_file"]),
                client_cert=str(raw["client_cert"]),
                client_key=str(raw["client_key"]),
                pin_spki_sha256=str(raw["pin_spki_sha256"]).lower(),
                expiry_guard_days=int(raw.get("expiry_guard_days", 30)),
                allowlist=tuple(str(h).lower() for h in raw.get("allowlist", ())),
                timeout_s=float(raw.get("timeout_s", 30.0)),
            )
        except (KeyError, TypeError, ValueError) as e:
            raise SecureLinkError(f"link config {path} is malformed: {e}") from None


def _is_loopback_host(host: str) -> bool:
    host = (host or "").strip().lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _base_host_port(base: str):
    """(host, port, scheme) of an http(s) base, or None when unparseable."""
    try:
        parts = urlsplit(base)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    port = parts.port or (443 if parts.scheme == "https" else 80)
    return parts.hostname.lower(), port, parts.scheme


# --------------------------------------------------------------- expiry / pin

def _load_cert(path: Path) -> x509.Certificate:
    try:
        return x509.load_pem_x509_certificate(Path(path).read_bytes())
    except (OSError, ValueError) as e:
        raise SecureLinkError(f"cannot load certificate {path}: {e}") from None


def _guard_expiry(cert: x509.Certificate, what: str, days: int) -> None:
    now = dt.datetime.now(dt.timezone.utc)
    if cert.not_valid_before_utc > now:
        raise SecureLinkError(f"{what} is not valid yet (before {cert.not_valid_before_utc})")
    if cert.not_valid_after_utc <= now:
        raise SecureLinkError(f"{what} expired at {cert.not_valid_after_utc}")
    horizon = now + dt.timedelta(days=days)
    if cert.not_valid_after_utc < horizon:
        raise SecureLinkError(
            f"{what} expires at {cert.not_valid_after_utc}, inside the "
            f"{days}-day expiry guard window")


def _spki_sha256_of_der(der: bytes) -> str:
    cert = x509.load_der_x509_certificate(der)
    pub = cert.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return hashlib.sha256(pub).hexdigest()


def _spki_sha256_of_pem(pem_path: Path) -> str:
    cert = _load_cert(pem_path)
    pub = cert.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return hashlib.sha256(pub).hexdigest()


# ------------------------------------------------------------------ checks

def check_link(cfg: LinkConfig, *, probe: bool = False) -> dict:
    """Validate one link offline (and optionally with a real handshake).

    Raises SecureLinkError on any breach. Returns a report dict; with
    probe=True the report carries the live handshake result.
    """
    if not cfg.name:
        raise SecureLinkError("link name is empty")
    if not _is_loopback_host(cfg.listen_host):
        raise SecureLinkError(
            f"link {cfg.name}: listen host {cfg.listen_host!r} is not loopback; "
            "secure-links forwarders bind loopback only")
    if not (0 < cfg.listen_port <= 65535):
        raise SecureLinkError(f"link {cfg.name}: bad listen port {cfg.listen_port}")
    if not (0 < cfg.upstream_port <= 65535):
        raise SecureLinkError(f"link {cfg.name}: bad upstream port {cfg.upstream_port}")
    if cfg.upstream_host_port.lower() not in {h.lower() for h in cfg.allowlist}:
        raise SecureLinkError(
            f"link {cfg.name}: upstream {cfg.upstream_host_port!r} is not in this "
            "link's allowlist; host scope is preserved per link")
    if not cfg.expiry_guard_days >= 0:
        raise SecureLinkError(f"link {cfg.name}: expiry_guard_days must be >= 0")
    pin = cfg.pin_spki_sha256.strip().lower()
    if len(pin) != 64 or any(c not in "0123456789abcdef" for c in pin):
        raise SecureLinkError(
            f"link {cfg.name}: pin_spki_sha256 must be a 64-char hex SHA-256; "
            "an unpinned upstream is refused")

    for label, path in (("ca_file", cfg.ca_file), ("client_cert", cfg.client_cert),
                        ("client_key", cfg.client_key)):
        p = Path(path)
        if not p.is_file():
            raise SecureLinkError(f"link {cfg.name}: {label} missing: {path}")
    key_mode = Path(cfg.client_key).stat().st_mode & 0o777
    if key_mode not in (0o400, 0o600):
        raise SecureLinkError(
            f"link {cfg.name}: client key must be mode 0400 or 0600, got {oct(key_mode)}")

    _guard_expiry(_load_cert(Path(cfg.client_cert)),
                  f"link {cfg.name} client certificate", cfg.expiry_guard_days)
    _guard_expiry(_load_cert(Path(cfg.ca_file)),
                  f"link {cfg.name} CA certificate", cfg.expiry_guard_days)

    report = {
        "name": cfg.name,
        "listen": f"{cfg.listen_host}:{cfg.listen_port}",
        "upstream": cfg.upstream_host_port,
        "pin": pin[:16] + "...",
        "probe": None,
    }
    if probe:
        report["probe"] = _probe_upstream(cfg, pin)
    return report


def _probe_upstream(cfg: LinkConfig, pin: str) -> dict:
    """One real mutual-TLS handshake against the upstream: verifies CA,
    hostname, client cert acceptance, TLS version floor and the SPKI pin."""
    ctx = _client_context(cfg)
    conn = http.client.HTTPSConnection(
        cfg.upstream_host, cfg.upstream_port, context=ctx, timeout=cfg.timeout_s)
    try:
        conn.connect()
        peer_der = conn.sock.getpeercert(binary_form=True)
        if not peer_der:
            raise SecureLinkError(f"link {cfg.name}: upstream presented no certificate")
        got = _spki_sha256_of_der(peer_der)
        if got != pin:
            raise SecureLinkError(
                f"link {cfg.name}: upstream SPKI pin mismatch "
                f"(configured {pin[:16]}..., observed {got[:16]}...)")
        version = conn.sock.version()
        if version is None or version < "TLSv1.2":
            raise SecureLinkError(
                f"link {cfg.name}: upstream negotiated {version!r}; TLS 1.2+ required")
        return {"pin_match": True, "tls_version": version}
    except SecureLinkError:
        raise
    except (ssl.SSLError, OSError, http.client.HTTPException) as e:
        raise SecureLinkError(
            f"link {cfg.name}: upstream probe failed ({type(e).__name__}: {e}); "
            "fail closed") from None
    finally:
        try:
            conn.close()
        except OSError:
            pass


def verify_balm_shape(ai_base: str, lit_base: str, *, require_https_egress: bool) -> dict:
    """Check the BALM-side deployment shape against the H2 gate semantics.

    With BALM_REQUIRE_HTTPS_EGRESS=1 both AI and literature bases must be
    loopback (the secure-links forwarder endpoints) or https — the kit
    requires the stricter forwarder shape: both loopback. With the flag off,
    https-or-loopback mirrors balm.core.config.transport_encrypted.
    """
    out = {}
    for label, base in (("BALM_AI_BASE", ai_base), ("BALM_LIT_BASE", lit_base)):
        parsed = _base_host_port(base or "")
        if parsed is None:
            raise SecureLinkError(
                f"{label} is not a usable http(s) base: {base!r}")
        host, port, scheme = parsed
        loopback = _is_loopback_host(host)
        if require_https_egress:
            if not loopback:
                raise SecureLinkError(
                    f"{label}={base!r} is not loopback; with "
                    "BALM_REQUIRE_HTTPS_EGRESS=1 secure-links requires the "
                    "AI and literature bases to point at the loopback "
                    "forwarder endpoints")
        else:
            if scheme != "https" and not loopback:
                raise SecureLinkError(
                    f"{label}={base!r} is plain http to a remote host; the "
                    "H2 gate refuses it")
        out[label] = f"{host}:{port}"
    return out


# ---------------------------------------------------------------- forwarder

class _Refused(Exception):
    """Internal: this request must be answered 502, fail closed."""


def _client_context(cfg: LinkConfig) -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.check_hostname = True
    ctx.load_verify_locations(cfg.ca_file)
    ctx.load_cert_chain(cfg.client_cert, cfg.client_key)
    return ctx


def _location_host_port(location: str, cfg: LinkConfig):
    """(host, port) a redirect Location points at, or None when relative."""
    try:
        parts = urlsplit(location)
    except ValueError:
        return None
    if not parts.hostname:
        return None  # relative: same origin, caller decides
    port = parts.port or (443 if parts.scheme == "https" else 80)
    return parts.hostname.lower(), port


def _forward(cfg: LinkConfig, log, method: str, path: str,
             headers: dict, body: bytes):
    """Send one request over the mutual-TLS leg. Returns (status, headers,
    body). Raises _Refused on any breach (fail closed, 502 to the caller)."""
    ctx = _client_context(cfg)
    conn = http.client.HTTPSConnection(
        cfg.upstream_host, cfg.upstream_port, context=ctx, timeout=cfg.timeout_s)
    try:
        conn.connect()
        peer_der = conn.sock.getpeercert(binary_form=True)
        if not peer_der or _spki_sha256_of_der(peer_der) != cfg.pin_spki_sha256:
            log(f"link={cfg.name} reason=pin-mismatch status=502")
            raise _Refused("upstream SPKI pin mismatch")
        fwd = {k: v for k, v in headers.items() if k.lower() not in _HOP_HEADERS}
        conn.request(method, path, body=body, headers=fwd)
        resp = conn.getresponse()
        data = resp.read()
        status = resp.status
        if 300 <= status < 400:
            target = _location_host_port(resp.getheader("Location", ""), cfg)
            if target is not None and target != (cfg.upstream_host.lower(),
                                                 cfg.upstream_port):
                log(f"link={cfg.name} reason=redirect-refused status={status}->502")
                raise _Refused("redirect leaves the pinned upstream host:port")
            # Same-host 3xx passes through; the caller decides (BALM uses
            # follow_redirects=False). The forwarder never follows.
        return status, list(resp.getheaders()), data
    except _Refused:
        raise
    except (ssl.SSLCertVerificationError, ssl.SSLError) as e:
        log(f"link={cfg.name} reason=upstream-tls-error status=502")
        raise _Refused(f"upstream TLS failure: {type(e).__name__}") from None
    except (OSError, http.client.HTTPException) as e:
        log(f"link={cfg.name} reason=upstream-unreachable status=502")
        raise _Refused(f"upstream unreachable: {type(e).__name__}") from None
    finally:
        try:
            conn.close()
        except OSError:
            pass


class _ForwardHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = f"balm-secure-link/{KIT_VERSION}"

    def log_message(self, format, *args):  # the kit emits its own audit line
        pass

    # -- plumbing ---------------------------------------------------------
    def _respond(self, status: int, body: bytes = b"", content_type: str = "text/plain"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body and self.command != "HEAD":
            self.wfile.write(body)

    def _handle(self):
        srv = self.server
        cfg: LinkConfig = srv.link_cfg
        started = time.monotonic()
        if (self.headers.get("Transfer-Encoding") or "").lower():
            self._respond(501, b"chunked request bodies are not forwarded\n")
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._respond(400, b"bad Content-Length\n")
            return
        if length < 0 or length > _MAX_BODY_BYTES:
            self._respond(413, b"request body too large\n")
            return
        body = self.rfile.read(length) if length else b""
        headers = {k: v for k, v in self.headers.items()}
        try:
            status, resp_headers, data = _forward(
                cfg, srv.log, self.command, self.path, headers, body)
        except _Refused:
            self._respond(502, b"secure-link refused this request\n")
            return
        ms = int((time.monotonic() - started) * 1000)
        self.send_response(status)
        for name, value in resp_headers:
            low = name.lower()
            if low in _HOP_HEADERS or low == "content-length":
                continue
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if data and self.command != "HEAD":
            self.wfile.write(data)
        srv.log(f"link={cfg.name} method={self.command} status={status} "
               f"req_bytes={len(body)} resp_bytes={len(data)} ms={ms}")

    # -- methods ----------------------------------------------------------
    def do_GET(self): self._handle()
    def do_HEAD(self): self._handle()
    def do_POST(self): self._handle()
    def do_PUT(self): self._handle()
    def do_PATCH(self): self._handle()
    def do_DELETE(self): self._handle()
    def do_OPTIONS(self): self._handle()


class _LinkServer(http.server.ThreadingHTTPServer):
    """Threaded server carrying the link config and the redacted audit log."""
    daemon_threads = True
    link_cfg: LinkConfig
    log = lambda self, line: None  # replaced at start; declared for typing


class LoopbackForwarder:
    """Threaded loopback forwarder: plaintext HTTP locally, mutual TLS
    across the wire. Start/stop wrap a ThreadingHTTPServer."""

    def __init__(self, cfg: LinkConfig, log=None):
        self.cfg = cfg
        self.log = log or (lambda line: None)
        self._server = None
        self._thread = None

    def start(self):
        if not _is_loopback_host(self.cfg.listen_host):
            raise SecureLinkError(
                f"link {self.cfg.name}: refusing to bind non-loopback "
                f"{self.cfg.listen_host!r}")
        srv = _LinkServer((self.cfg.listen_host, self.cfg.listen_port), _ForwardHandler)
        srv.link_cfg = self.cfg
        srv.log = self.log
        self._server = srv
        self._thread = threading.Thread(
            target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self._thread.start()
        return self

    @property
    def endpoint(self):
        if self._server is None:
            raise SecureLinkError("forwarder not started")
        return self._server.server_address[:2]

    def stop(self):
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def serve_forever(self):
        """Foreground mode for operators (systemd/launchd unit)."""
        if self._server is None:
            self.start()
        else:
            self._server.serve_forever(poll_interval=0.05)


# ----------------------------------------------------------------------- CLI

def _print_report(report: dict) -> None:
    print(f"OK link={report['name']} listen={report['listen']} "
          f"upstream={report['upstream']} pin={report['pin']} "
          f"probe={'skipped' if report['probe'] is None else 'done'}")
    if report["probe"]:
        print(f"probe: pin_match={report['probe']['pin_match']} "
              f"tls_version={report['probe']['tls_version']}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="secure_links", description="BALM secure-links kit (fail closed)")
    ap.add_argument("--version", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("check", "serve"):
        p = sub.add_parser(name)
        p.add_argument("--config", required=True)
    dry = sub.add_parser("dry-run")
    dry.add_argument("--config", required=True)
    dry.add_argument(
        "--probe", action="store_true",
        help="perform one real mutual-TLS handshake against the upstream")
    args = ap.parse_args(argv)
    if args.version:
        print(f"secure-links {KIT_VERSION}")
        return 0
    try:
        cfg = LinkConfig.from_json(args.config)
        if args.cmd == "serve":
            fwd = LoopbackForwarder(cfg, log=lambda line: print(line, file=sys.stderr))
            fwd.start()
            host, port = fwd.endpoint
            print(f"link={cfg.name} listening on http://{host}:{port} "
                  f"-> mutual TLS to {cfg.upstream_host_port}", file=sys.stderr)
            fwd.serve_forever()
            return 0
        probe = bool(getattr(args, "probe", False))
        report = check_link(cfg, probe=probe)
        _print_report(report)
        return 0
    except SecureLinkError as e:
        print(f"FAIL: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())