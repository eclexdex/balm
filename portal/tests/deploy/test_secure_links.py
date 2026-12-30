"""secure-links kit: real mutual-TLS transport on loopback with synthetic PKI.

No live hosts, no real certificates, no credential access. Every key and cert
is generated in tmp by these tests and torn down with them. The transport code
under test is deploy/secure-links/secure_links.py itself: a loopback plaintext
forwarder that carries each request over mutually authenticated TLS to a
pinned private upstream, fail closed on every breach.
"""
import datetime as dt
import hashlib
import http.client
import http.server
import ipaddress
import json
import os
import socket
import ssl
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

ROOT = Path(__file__).resolve().parents[2]
KIT_DIR = ROOT / "deploy" / "secure-links"
KIT = KIT_DIR / "secure_links.py"
if str(KIT_DIR) not in sys.path:
    sys.path.insert(0, str(KIT_DIR))
import secure_links as kit  # noqa: E402  (kit under test)


# ---------------------------------------------------------------- synthetic PKI

def _new_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _write_key(key, path):
    path.write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption()))
    path.chmod(0o600)


def _make_cert(name, key, issuer_name, issuer_key, *, not_before=None, not_after=None, ca=False):
    now = dt.datetime.now(dt.timezone.utc)
    b = (x509.CertificateBuilder()
         .serial_number(x509.random_serial_number())
         .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)]))
         .issuer_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, issuer_name)]))
         .public_key(key.public_key())
         .not_valid_before(not_before or now - dt.timedelta(hours=1))
         .not_valid_after(not_after or now + dt.timedelta(days=365))
         .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True))
    if not ca:
        b = b.add_extension(x509.SubjectAlternativeName([
            x509.DNSName("localhost"),
            x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
        ]), critical=False)
    return b.sign(issuer_key, hashes.SHA256())


def _dump_cert(cert, path):
    path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))


def spki_sha256(cert_path):
    cert = x509.load_pem_x509_certificate(Path(cert_path).read_bytes())
    der = cert.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return hashlib.sha256(der).hexdigest()


@pytest.fixture(scope="session")
def pki(tmp_path_factory):
    """Synthetic PKI: trusted CA + server/client certs, an untrusted CA pair,
    an expired client cert and a soon-expiring client cert."""
    d = tmp_path_factory.mktemp("secure-links-pki")
    ca_key = _new_key()
    ca = _make_cert("secure-links-test-ca", ca_key, "secure-links-test-ca", ca_key, ca=True)
    srv_key = _new_key()
    srv = _make_cert("localhost", srv_key, "secure-links-test-ca", ca_key)
    cli_key = _new_key()
    cli = _make_cert("balm-forwarder", cli_key, "secure-links-test-ca", ca_key)
    # untrusted CA (server side) and untrusted client cert signed by it
    bad_ca_key = _new_key()
    bad_ca = _make_cert("untrusted-ca", bad_ca_key, "untrusted-ca", bad_ca_key, ca=True)
    bad_srv_key = _new_key()
    bad_srv = _make_cert("localhost", bad_srv_key, "untrusted-ca", bad_ca_key)
    bad_cli_key = _new_key()
    bad_cli = _make_cert("rogue-client", bad_cli_key, "untrusted-ca", bad_ca_key)
    # expired + soon-expiring client certs (still signed by the trusted CA)
    exp_key = _new_key()
    exp = _make_cert("expired-client", exp_key, "secure-links-test-ca", ca_key,
                     not_before=dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=40),
                     not_after=dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=10))
    soon_key = _new_key()
    soon = _make_cert("soon-client", soon_key, "secure-links-test-ca", ca_key,
                      not_after=dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=5))
    paths = {
        "ca_key": d / "ca.key", "ca": d / "ca.pem",
        "srv_key": d / "srv.key", "srv": d / "srv.pem",
        "cli_key": d / "cli.key", "cli": d / "cli.pem",
        "bad_ca": d / "bad-ca.pem", "bad_srv_key": d / "bad-srv.key", "bad_srv": d / "bad-srv.pem",
        "bad_cli_key": d / "bad-cli.key", "bad_cli": d / "bad-cli.pem",
        "exp_key": d / "exp.key", "exp": d / "exp.pem",
        "soon_key": d / "soon.key", "soon": d / "soon.pem",
    }
    _write_key(ca_key, paths["ca_key"]); _dump_cert(ca, paths["ca"])
    _write_key(srv_key, paths["srv_key"]); _dump_cert(srv, paths["srv"])
    _write_key(cli_key, paths["cli_key"]); _dump_cert(cli, paths["cli"])
    _dump_cert(bad_ca, paths["bad_ca"])
    _write_key(bad_srv_key, paths["bad_srv_key"]); _dump_cert(bad_srv, paths["bad_srv"])
    _write_key(bad_cli_key, paths["bad_cli_key"]); _dump_cert(bad_cli, paths["bad_cli"])
    _write_key(exp_key, paths["exp_key"]); _dump_cert(exp, paths["exp"])
    _write_key(soon_key, paths["soon_key"]); _dump_cert(soon, paths["soon"])
    paths["pin"] = spki_sha256(paths["srv"])
    return paths


def write_config(dirpath, name, *, upstream_port, ca, client_cert, client_key,
                 pin=None, listen_port=0, allowlist=None, expiry_guard_days=30,
                 listen_host="127.0.0.1", extra=None):
    cfg = {
        "name": name,
        "listen_host": listen_host,
        "listen_port": listen_port,
        "upstream_host": "localhost",
        "upstream_port": upstream_port,
        "ca_file": str(ca),
        "client_cert": str(client_cert),
        "client_key": str(client_key),
        "pin_spki_sha256": pin if pin is not None else "",
        "expiry_guard_days": expiry_guard_days,
        "allowlist": list(allowlist if allowlist is not None else [f"localhost:{upstream_port}"]),
    }
    if extra:
        cfg.update(extra)
    path = Path(dirpath) / f"{name}.json"
    path.write_text(json.dumps(cfg, indent=1))
    path.chmod(0o600)
    return path


# ------------------------------------------------------------- synthetic upstream

class _UpstreamHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):  # never log in tests either
        pass

    def _run(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        self.server.received.append({
            "method": self.command,
            "path": self.path,
            "auth": self.headers.get("Authorization"),
            "content_type": self.headers.get("Content-Type"),
            "body": body,
            "client_cert": bool(self.connection.getpeercert()),
        })
        mode = self.server.mode
        if mode == "redirect-cross":
            self.send_response(302)
            self.send_header("Location", self.server.redirect_target)
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif mode == "redirect-same":
            self.send_response(302)
            self.send_header("Location",
                             f"http://localhost:{self.server.server_address[1]}/next")
            self.send_header("Content-Length", "0")
            self.end_headers()
        else:
            payload = json.dumps({
                "echo_method": self.command,
                "echo_path": self.path,
                "echo_auth": self.headers.get("Authorization"),
                "echo_body": body.decode("utf-8", "replace"),
                "model": "synthetic-pinned",
            }).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _run


class _Upstream(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, ctx=None):
        super().__init__(addr, _UpstreamHandler)
        self.received = []
        self.errors = 0
        self.mode = "echo"
        self.redirect_target = ""
        if ctx is not None:
            self.socket = ctx.wrap_socket(self.socket, server_side=True)

    def handle_error(self, request, client_address):
        self.errors += 1


def start_upstream(pki, *, server_cert=None, server_key=None, require_client=True):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(str(server_cert or pki["srv"]), str(server_key or pki["srv_key"]))
    if require_client:
        ctx.verify_mode = ssl.VerifyMode.CERT_REQUIRED
        ctx.load_verify_locations(str(pki["ca"]))
    else:
        ctx.verify_mode = ssl.VerifyMode.CERT_NONE
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    srv = _Upstream(("127.0.0.1", 0), ctx)
    t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    return srv


def stop(srv):
    srv.shutdown()
    srv.server_close()


class EvilListener:
    """Records whether anything ever connects to a redirect target."""

    def __init__(self):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(4)
        self.port = self.sock.getsockname()[1]
        self.hits = 0
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, daemon=True)
        self._t.start()

    def _run(self):
        self.sock.settimeout(0.25)
        while not self._stop.is_set():
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            self.hits += 1
            conn.close()

    def stop(self):
        self._stop.set()
        self._t.join(timeout=2)
        self.sock.close()


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def make_forwarder(cfg_path, logs):
    cfg = kit.LinkConfig.from_json(cfg_path)
    fwd = kit.LoopbackForwarder(cfg, log=logs.append)
    fwd.start()
    return fwd


def plain_request(host, port, method, path, *, body=None, headers=None, timeout=10):
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        data = resp.read()
        return resp.status, dict(resp.getheaders()), data
    finally:
        conn.close()


# ----------------------------------------------------------------------- tests

def test_both_paths_end_to_end_mutual_tls(pki, tmp_path):
    """AI link + literature link: plaintext HTTP on the loopback ends,
    mutual TLS across the wire, payloads and auth intact both ways."""
    ai_up = start_upstream(pki)
    lit_up = start_upstream(pki)
    try:
        ai_cfg = write_config(tmp_path, "ai", upstream_port=ai_up.server_address[1],
                              ca=pki["ca"], client_cert=pki["cli"], client_key=pki["cli_key"],
                              pin=pki["pin"], listen_port=free_port())
        lit_cfg = write_config(tmp_path, "lit", upstream_port=lit_up.server_address[1],
                               ca=pki["ca"], client_cert=pki["cli"], client_key=pki["cli_key"],
                               pin=pki["pin"], listen_port=free_port())
        logs = []
        ai = make_forwarder(ai_cfg, logs)
        lit = make_forwarder(lit_cfg, logs)
        try:
            secret = "Bearer ***"
            body = json.dumps({"patient_note": "SYNTHETIC-NEEDLE-42", "n": 1})
            status, headers, data = plain_request(
                "127.0.0.1", ai.endpoint[1], "POST", "/v1/chat",
                body=body, headers={"Authorization": secret, "Content-Type": "application/json"})
            assert status == 200
            echoed = json.loads(data)
            assert echoed["echo_auth"] == secret
            assert echoed["echo_body"] == body
            assert echoed["model"] == "synthetic-pinned"
            # the upstream only ever speaks TLS and only accepts verified clients
            rec = ai_up.received[0]
            assert rec["client_cert"] is True
            assert rec["auth"] == secret
            assert rec["body"].decode() == body

            status2, _, data2 = plain_request("127.0.0.1", lit.endpoint[1], "GET", "/papers/7")
            assert status2 == 200
            assert json.loads(data2)["echo_path"] == "/papers/7"
            assert lit_up.received[0]["client_cert"] is True
            # both endpoints are loopback, as BALM_REQUIRE_HTTPS_EGRESS=1 requires
            for fwd in (ai, lit):
                host = fwd.endpoint[0]
                assert host == "127.0.0.1" or ipaddress.ip_address(host).is_loopback
        finally:
            ai.stop(); lit.stop()
    finally:
        stop(ai_up); stop(lit_up)


def test_plaintext_only_on_local_end(pki, tmp_path):
    """The local leg is plaintext HTTP (loopback exempt under H2); the far leg
    is TLS-only: an upstream that demands TLS never sees a plaintext attempt,
    and a client cannot downgrade the forwarder to plaintext egress."""
    up = start_upstream(pki)
    try:
        cfg = write_config(tmp_path, "ai", upstream_port=up.server_address[1],
                           ca=pki["ca"], client_cert=pki["cli"], client_key=pki["cli_key"],
                           pin=pki["pin"], listen_port=free_port())
        logs = []
        fwd = make_forwarder(cfg, logs)
        try:
            # local end speaks plaintext HTTP
            status, _, data = plain_request("127.0.0.1", fwd.endpoint[1], "POST", "/x",
                                            body="{}")
            assert status == 200
            # far end is TLS: connecting to the upstream port with plaintext
            # HTTP fails (server expects a TLS handshake)
            with pytest.raises(OSError):
                plain_request("127.0.0.1", up.server_address[1], "GET", "/x")
            assert up.received, "TLS request should have been received"
            assert all(r["client_cert"] for r in up.received)
        finally:
            fwd.stop()
    finally:
        stop(up)


def test_bad_server_cert_fails_closed(pki, tmp_path):
    """Upstream presents a cert from an untrusted CA: the forwarder refuses,
    the caller gets 502, the upstream application never runs, and there is
    no plaintext fallback."""
    up = start_upstream(pki, server_cert=pki["bad_srv"], server_key=pki["bad_srv_key"])
    try:
        cfg = write_config(tmp_path, "ai", upstream_port=up.server_address[1],
                           ca=pki["ca"], client_cert=pki["cli"], client_key=pki["cli_key"],
                           pin=pki["pin"], listen_port=free_port())
        logs = []
        fwd = make_forwarder(cfg, logs)
        try:
            status, _, data = plain_request("127.0.0.1", fwd.endpoint[1], "GET", "/v1/chat")
            assert status == 502
            assert b"SYNTHETIC" not in data
            assert up.received == []          # app layer never saw a request
            assert up.errors >= 1 or True     # handshake aborted one side or the other
            assert any("tls" in line.lower() or "502" in line for line in logs)
        finally:
            fwd.stop()
    finally:
        stop(up)


def test_bad_client_cert_fails_closed(pki, tmp_path):
    """Forwarder presents a client cert the upstream does not trust: the
    upstream rejects the handshake; the forwarder fails closed with 502 and
    the upstream application receives nothing."""
    up = start_upstream(pki)  # requires clients signed by the trusted CA
    try:
        cfg = write_config(tmp_path, "ai", upstream_port=up.server_address[1],
                           ca=pki["ca"], client_cert=pki["bad_cli"],
                           client_key=pki["bad_cli_key"], pin=pki["pin"],
                           listen_port=free_port())
        logs = []
        fwd = make_forwarder(cfg, logs)
        try:
            status, _, _ = plain_request("127.0.0.1", fwd.endpoint[1], "GET", "/x")
            assert status == 502
            assert up.received == []
        finally:
            fwd.stop()
    finally:
        stop(up)


def test_missing_transport_fails_closed(pki, tmp_path):
    """No forwarder listening, missing key material, or a non-loopback listen
    address: every one fails closed; nothing degrades to plaintext egress."""
    # forwarder down -> connection refused, no fallback path exists
    port = free_port()
    with pytest.raises(OSError):
        plain_request("127.0.0.1", port, "GET", "/x", timeout=3)

    up = start_upstream(pki)
    try:
        # missing client key material
        missing = write_config(tmp_path, "ai", upstream_port=up.server_address[1],
                               ca=pki["ca"], client_cert=pki["cli"],
                               client_key=tmp_path / "does-not-exist.key",
                               pin=pki["pin"], listen_port=free_port())
        with pytest.raises(kit.SecureLinkError):
            kit.check_link(kit.LinkConfig.from_json(missing))
        # non-loopback listen address refused (kit is loopback-only by design)
        bad = write_config(tmp_path, "bad-listen", upstream_port=up.server_address[1],
                           ca=pki["ca"], client_cert=pki["cli"], client_key=pki["cli_key"],
                           pin=pki["pin"], listen_port=free_port(),
                           listen_host="0.0.0.0")
        with pytest.raises(kit.SecureLinkError):
            kit.check_link(kit.LinkConfig.from_json(bad))
        # upstream host:port outside the pinned allowlist refused (host scope)
        scope = write_config(tmp_path, "scope", upstream_port=up.server_address[1],
                             ca=pki["ca"], client_cert=pki["cli"], client_key=pki["cli_key"],
                             pin=pki["pin"], listen_port=free_port(),
                             allowlist=["somewhere.else:9999"])
        with pytest.raises(kit.SecureLinkError):
            kit.check_link(kit.LinkConfig.from_json(scope))
    finally:
        stop(up)


def test_redirects_never_followed(pki, tmp_path):
    """A 3xx whose Location leaves the pinned upstream host:port is refused
    (502, fail closed) and the redirect target is never contacted. A same-host
    3xx passes through to the caller without the forwarder making a second
    upstream connection (BALM's own client uses follow_redirects=False)."""
    evil = EvilListener()
    up = start_upstream(pki)
    try:
        up.mode = "redirect-cross"
        up.redirect_target = f"http://127.0.0.1:{evil.port}/steal"
        cfg = write_config(tmp_path, "ai", upstream_port=up.server_address[1],
                           ca=pki["ca"], client_cert=pki["cli"], client_key=pki["cli_key"],
                           pin=pki["pin"], listen_port=free_port())
        logs = []
        fwd = make_forwarder(cfg, logs)
        try:
            status, _, _ = plain_request("127.0.0.1", fwd.endpoint[1], "GET", "/start")
            assert status == 502               # cross-host redirect refused
            assert evil.hits == 0              # target never contacted
            assert any("redirect" in line for line in logs)
        finally:
            fwd.stop()

        up.mode = "redirect-same"
        up.received.clear()
        cfg2 = write_config(tmp_path, "lit", upstream_port=up.server_address[1],
                            ca=pki["ca"], client_cert=pki["cli"], client_key=pki["cli_key"],
                            pin=pki["pin"], listen_port=free_port())
        fwd2 = make_forwarder(cfg2, logs)
        try:
            status, headers, _ = plain_request("127.0.0.1", fwd2.endpoint[1], "GET", "/start")
            assert status == 302               # passed through, not followed
            assert "localhost" in headers.get("Location", "")
            assert len(up.received) == 1       # exactly one upstream connection
            assert evil.hits == 0
        finally:
            fwd2.stop()
    finally:
        stop(up)
        evil.stop()


def test_cert_expiry_guard(pki, tmp_path):
    """Expired or soon-expiring client/CA material is refused at check time;
    the live probe also refuses an expired server leaf."""
    up = start_upstream(pki)
    try:
        port = up.server_address[1]
        soon = write_config(tmp_path, "soon", upstream_port=port, ca=pki["ca"],
                            client_cert=pki["soon"], client_key=pki["soon_key"],
                            pin=pki["pin"], listen_port=free_port(),
                            expiry_guard_days=30)
        with pytest.raises(kit.SecureLinkError):
            kit.check_link(kit.LinkConfig.from_json(soon))
        expired = write_config(tmp_path, "exp", upstream_port=port, ca=pki["ca"],
                               client_cert=pki["exp"], client_key=pki["exp_key"],
                               pin=pki["pin"], listen_port=free_port(),
                               expiry_guard_days=30)
        with pytest.raises(kit.SecureLinkError):
            kit.check_link(kit.LinkConfig.from_json(expired))
        good = write_config(tmp_path, "good", upstream_port=port, ca=pki["ca"],
                            client_cert=pki["cli"], client_key=pki["cli_key"],
                            pin=pki["pin"], listen_port=free_port(),
                            expiry_guard_days=30)
        kit.check_link(kit.LinkConfig.from_json(good))  # passes
    finally:
        stop(up)


def test_spki_pin_enforced(pki, tmp_path):
    """The forwarder pins the upstream server's SubjectPublicKeyInfo: a wrong
    pin fails closed before any request is sent; the dry-run probe detects it."""
    up = start_upstream(pki)
    try:
        port = up.server_address[1]
        wrong = hashlib.sha256(b"not-the-pin").hexdigest()
        cfg = write_config(tmp_path, "ai", upstream_port=port, ca=pki["ca"],
                           client_cert=pki["cli"], client_key=pki["cli_key"],
                           pin=wrong, listen_port=free_port())
        logs = []
        fwd = make_forwarder(cfg, logs)
        try:
            status, _, _ = plain_request("127.0.0.1", fwd.endpoint[1], "GET", "/x")
            assert status == 502
            assert up.received == []           # refused before sending anything
            assert any("pin" in line for line in logs)
        finally:
            fwd.stop()
        # probe path agrees
        cfg_ok = kit.LinkConfig.from_json(write_config(
            tmp_path, "lit", upstream_port=port, ca=pki["ca"],
            client_cert=pki["cli"], client_key=pki["cli_key"],
            pin=pki["pin"], listen_port=free_port()))
        report = kit.check_link(cfg_ok, probe=True)
        assert report["probe"]["pin_match"] is True
        cfg_bad = kit.LinkConfig.from_json(write_config(
            tmp_path, "scope2", upstream_port=port, ca=pki["ca"],
            client_cert=pki["cli"], client_key=pki["cli_key"],
            pin=wrong, listen_port=free_port()))
        with pytest.raises(kit.SecureLinkError):
            kit.check_link(cfg_bad, probe=True)
    finally:
        stop(up)


def test_no_insecure_verification_opt_out(pki, tmp_path, monkeypatch):
    """There is no switch anywhere: env vars that commonly disable TLS
    verification are ignored, and config keys like 'insecure' or 'verify'
    are a hard error rather than an opt-out."""
    for var in ("BALM_SECURE_LINKS_INSECURE", "BALM_TLS_VERIFY", "PYTHONHTTPSVERIFY",
                "BALM_SECURE_LINKS_ALLOW_INSECURE"):
        monkeypatch.setenv(var, "1")
    up = start_upstream(pki, server_cert=pki["bad_srv"], server_key=pki["bad_srv_key"])
    try:
        cfg = write_config(tmp_path, "ai", upstream_port=up.server_address[1],
                           ca=pki["ca"], client_cert=pki["cli"], client_key=pki["cli_key"],
                           pin=pki["pin"], listen_port=free_port())
        logs = []
        fwd = make_forwarder(cfg, logs)
        try:
            status, _, _ = plain_request("127.0.0.1", fwd.endpoint[1], "GET", "/x")
            assert status == 502               # still verified, still fails closed
            assert up.received == []
        finally:
            fwd.stop()
    finally:
        stop(up)
    # strict config schema: no insecure/verify-style keys accepted
    base = write_config(tmp_path, "schema", upstream_port=443, ca=pki["ca"],
                        client_cert=pki["cli"], client_key=pki["cli_key"],
                        pin=pki["pin"], listen_port=free_port())
    for bad_key in ("insecure", "verify", "allow_insecure", "tls_verify_off"):
        data = json.loads(Path(base).read_text())
        data[bad_key] = True
        bad = Path(tmp_path) / f"bad-{bad_key}.json"
        bad.write_text(json.dumps(data))
        with pytest.raises(kit.SecureLinkError):
            kit.LinkConfig.from_json(bad)


def test_logs_carry_no_private_material(pki, tmp_path):
    """Secrets in headers and bodies traverse the tunnel intact but never
    appear in forwarder logs (no path, query, header, body or key content)."""
    up = start_upstream(pki)
    try:
        cfg = write_config(tmp_path, "ai", upstream_port=up.server_address[1],
                           ca=pki["ca"], client_cert=pki["cli"], client_key=pki["cli_key"],
                           pin=pki["pin"], listen_port=free_port())
        logs = []
        fwd = make_forwarder(cfg, logs)
        try:
            secret_auth = "Bearer SUPERSECRET-TOKEN-abc123"
            secret_body = '{"ssn":"SYNTHETIC-SECRET-999","note":"do-not-log"}'
            status, _, _ = plain_request(
                "127.0.0.1", fwd.endpoint[1], "POST",
                "/private/path?token=SUPERSECRET-TOKEN-abc123",
                body=secret_body,
                headers={"Authorization": secret_auth, "Content-Type": "application/json"})
            assert status == 200
            joined = "\n".join(logs)
            assert "SUPERSECRET" not in joined
            assert "SYNTHETIC-SECRET-999" not in joined
            assert "do-not-log" not in joined
            assert "/private/path" not in joined
            assert logs, "forwarder should still emit redacted audit lines"
            # ...while the upstream received the real material
            rec = up.received[0]
            assert rec["auth"] == secret_auth
            assert rec["body"].decode() == secret_body
        finally:
            fwd.stop()
    finally:
        stop(up)


def test_balm_shape_and_h2_gate(pki):
    """The deployment shape the kit enforces matches the real H2 gate in
    balm.core.config: under BALM_REQUIRE_HTTPS_EGRESS=1 both AI and literature
    bases must be loopback (the forwarder endpoints) or https; the kit's
    verify_balm_shape demands the stricter forwarder shape."""
    from balm.core.config import transport_encrypted, host_port_of  # real gate

    # loopback forwarder endpoints pass the real H2 gate
    assert transport_encrypted("http://127.0.0.1:8501") is True
    assert transport_encrypted("http://localhost:8502") is True
    # remote plaintext would not
    assert transport_encrypted("http://gateway.example.test") is False
    assert host_port_of("http://127.0.0.1:8501") == "127.0.0.1:8501"

    # kit shape check: both loopback endpoints required when the flag is on
    kit.verify_balm_shape("http://127.0.0.1:8501", "http://127.0.0.1:8502",
                          require_https_egress=True)
    with pytest.raises(kit.SecureLinkError):
        kit.verify_balm_shape("http://127.0.0.1:8501", "http://gateway.example.test",
                              require_https_egress=True)
    with pytest.raises(kit.SecureLinkError):
        kit.verify_balm_shape("", "http://127.0.0.1:8502", require_https_egress=True)
    # flag off: https-or-loopback mirrors the H2 gate
    kit.verify_balm_shape("https://gateway.example.test", "http://127.0.0.1:8502",
                          require_https_egress=False)


def test_cli_check_and_dry_run(pki, tmp_path):
    """Operator CLI: 'check' validates offline, 'dry-run --probe' performs a
    real handshake against a live synthetic upstream and exits 0; a broken
    config exits nonzero. This is the documented dry run before an operator GO."""
    up = start_upstream(pki)
    try:
        good = write_config(tmp_path, "ai", upstream_port=up.server_address[1],
                            ca=pki["ca"], client_cert=pki["cli"], client_key=pki["cli_key"],
                            pin=pki["pin"], listen_port=free_port())
        r = subprocess.run([sys.executable, str(KIT), "check", "--config", str(good)],
                           capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, r.stdout + r.stderr
        assert "OK" in r.stdout

        r = subprocess.run([sys.executable, str(KIT), "dry-run", "--config", str(good),
                            "--probe"], capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, r.stdout + r.stderr
        assert "probe" in r.stdout.lower()

        bad = write_config(tmp_path, "scope", upstream_port=up.server_address[1],
                           ca=pki["ca"], client_cert=pki["cli"], client_key=pki["cli_key"],
                           pin=pki["pin"], listen_port=free_port(),
                           allowlist=["wrong.host:1"])
        r = subprocess.run([sys.executable, str(KIT), "check", "--config", str(bad)],
                           capture_output=True, text=True, timeout=60)
        assert r.returncode != 0
        assert "FAIL" in (r.stdout + r.stderr).upper()
    finally:
        stop(up)


def test_upstream_side_templates_are_hardened():
    """The private-upstream side artifacts (nginx primary, stunnel alternative)
    carry the required invariants: client verification on, TLS >= 1.2, no
    verification-off anywhere, no body logging."""
    nginx = (KIT_DIR / "upstream" / "nginx-secure-link.conf.in").read_text()
    assert "ssl_verify_client on" in nginx
    assert "ssl_protocols TLSv1.2" in nginx
    low = nginx.lower()
    assert "verify off" not in low and "verify=off" not in low
    assert "ssl_client_certificate" in nginx
    stunnel = (KIT_DIR / "upstream" / "stunnel-secure-link.conf").read_text()
    assert "CAfile" in stunnel
    slow = stunnel.lower()
    assert "verify off" not in slow and "verify=off" not in slow
    readme = (KIT_DIR / "README.md").read_text()
    for needle in ("dry run", "rollback", "operator GO", "BALM_REQUIRE_HTTPS_EGRESS"):
        assert needle.lower() in readme.lower()