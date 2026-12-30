"""Actual nginx TLS + real ASGI over a private Unix socket; TCP port 18884 only."""
import http.client
import configparser
import json
import os
from pathlib import Path
import shutil
import signal
import re
import socket as sockets
import ssl
import subprocess
import sys
import time

import pytest

ROOT = Path(__file__).resolve().parents[2]


class SiteConnection(http.client.HTTPSConnection):
    """HTTPS to the private listener the way a browser reaches the site: its
    name in the TLS handshake and in the Host header. A request without them
    is closed by the default blocks (that is the point of them)."""

    def __init__(self, context, timeout, name="balm.example.com"):
        super().__init__(name, 443, context=context, timeout=timeout)  # Host: <name>
        self._name, self._tls = name, context

    def connect(self):
        raw = sockets.create_connection(("127.0.0.1", 18884), self.timeout)
        self.sock = self._tls.wrap_socket(raw, server_hostname=self._name)


def test_real_tls_proxy_redacts_all_logs_and_normalizes_spoofed_ip(tmp_path):
    nginx = shutil.which("nginx")
    if nginx is None:
        pytest.skip("nginx binary unavailable; Linux/target gate remains")
    work = tmp_path / "nginx-offline"
    work.mkdir(mode=0o700)
    key = work / "synthetic-master.key"
    key.write_bytes(os.urandom(32))
    key.chmod(0o400)
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "BALM_ENV": "prod",
           "BALM_DATA_DIR": str(work / "data"), "BALM_MASTER_KEY_FILE": str(key),
           "BALM_AI_BASE": "", "BALM_AI_KEY_FILE": "", "BALM_LIT_BASE": "",
           "BALM_ASR_BASE": "", "BALM_TTS_BASE": "", "BALM_AI_ALLOWLIST": "",
           "BALM_ANCHOR_MODE": "prepare", "BALM_FORWARDED_ALLOW_IPS": "127.0.0.1",
           "BALM_PUBLIC_ORIGIN": "https://balm.example.com", "BALM_BIND_HOST": "127.0.0.1", "BALM_BIND_PORT": "8700"}
    env.pop("PYTHONPATH", None)
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-subj", "/CN=balm.example.com", "-keyout", str(work / "tls.key"), "-out", str(work / "tls.pem")],
                   capture_output=True, check=True, timeout=30)
    socket = work / "upstream.sock"
    # macOS Unix socket paths are bounded; keep bind path short via cwd-relative UDS.
    socket = Path("upstream.sock")
    capture = work / "normalized-ip.json"
    wrapper = work / "synthetic_server.py"
    wrapper.write_text(
        "import json, sys\nfrom pathlib import Path\n"
        f"sys.path.insert(0, {str(ROOT)!r})\n"
        "from deploy.asgi import app as real_app\n"
        "async def app(scope, receive, send):\n"
        "    if scope['type'] == 'http':\n"
        "        headers = dict(scope['headers'])\n"
        f"        Path({str(capture)!r}).write_text(json.dumps({{k.decode():headers.get(k,b'').decode() for k in (b'x-forwarded-for',b'x-real-ip',b'forwarded')}}))\n"
        "    await real_app(scope, receive, send)\n"
        "if __name__ == '__main__':\n"
        "    import uvicorn\n"
        "    uvicorn.run(app, uds='upstream.sock', proxy_headers=False, access_log=False)\n"
    )
    # nginx upstream uses a cwd-relative Unix socket via a short symlink-free
    # path under this worker zone; use the absolute path if platform permits it.
    upstream = work / socket
    if len(str(upstream).encode()) >= 100:
        # Put only the UDS in lane tmp, not /tmp; unique generated directory.
        short = Path(os.environ["TMPDIR"]) / ("s-" + os.urandom(4).hex())
        short.mkdir(mode=0o700)
    else:
        short = work
    upstream = short / "upstream.sock"
    site = (ROOT / "deploy/nginx/balm-site.conf.in").read_text().replace("@BALM_DOMAIN@", "balm.example.com")
    site = site.replace("listen 80;", f"listen unix:{short}/http.sock;").replace("listen [::]:80;", "")
    site = site.replace("listen 443 ssl http2;", "listen 127.0.0.1:18884 ssl;").replace("listen [::]:443 ssl http2;", "")
    # the blocks for every other host name share the same two listeners
    site = site.replace("listen 80 default_server;", f"listen unix:{short}/http.sock default_server;").replace("listen [::]:80 default_server;", "")
    site = site.replace("listen 443 ssl http2 default_server;", "listen 127.0.0.1:18884 ssl default_server;").replace("listen [::]:443 ssl http2 default_server;", "")
    assert "listen 80" not in site and "listen 443" not in site and "listen [" not in site, "TCP port 18884 only"
    site = site.replace("/etc/letsencrypt/live/balm.example.com/fullchain.pem", str(work / "tls.pem"))
    site = site.replace("/etc/letsencrypt/live/balm.example.com/privkey.pem", str(work / "tls.key"))
    site = site.replace("include /etc/letsencrypt/options-ssl-nginx.conf;", "ssl_protocols TLSv1.2 TLSv1.3;")
    site = site.replace("ssl_dhparam /etc/letsencrypt/ssl-dhparams.pem;", "")
    site = site.replace("/var/log/nginx/balm.access.log", str(work / "access.log"))
    site = site.replace("http://127.0.0.1:8700", f"http://unix:{upstream}")
    conf = work / "nginx.conf"
    conf.write_text(f"pid {work}/nginx.pid;\nerror_log /dev/null;\nevents {{}}\nhttp {{\n{site}\n}}\n")
    checked = subprocess.run([nginx, "-p", str(work) + "/", "-c", str(conf), "-t", "-e", "/dev/null"], capture_output=True, text=True, timeout=30)
    assert checked.returncode == 0, checked.stderr
    server = proxy = None
    stdout = work / "upstream.log"
    try:
        with stdout.open("w") as log:
            server = subprocess.Popen([sys.executable, str(wrapper)], cwd=short, env=env, stdout=log, stderr=log)
            (work / "upstream.started.pid").write_text(str(server.pid))
            for _ in range(100):
                if upstream.exists() or server.poll() is not None:
                    break
                time.sleep(0.05)
            assert upstream.exists(), "synthetic UDS upstream failed to start"
            proxy = subprocess.Popen([nginx, "-p", str(work) + "/", "-c", str(conf), "-e", "/dev/null", "-g", "daemon off; master_process off;"], cwd=short, stdout=log, stderr=log)
            (work / "nginx.started.pid").write_text(str(proxy.pid))
            context = ssl._create_unverified_context()
            for _ in range(100):
                try:
                    connection = SiteConnection(context, 1)
                    connection.request("GET", "/api/auth/session")
                    response = connection.getresponse()
                    response.read()
                    connection.close()
                    break
                except OSError as error:
                    last = error
                    time.sleep(0.05)
            else:
                pytest.fail(f"synthetic nginx TLS did not start: {last!r}")
            assert response.status == 401
            security = ("Content-Security-Policy", "Strict-Transport-Security", "X-Content-Type-Options", "Referrer-Policy", "Permissions-Policy")
            for name in security:
                assert len(response.headers.get_all(name) or []) == 1
            assert response.headers.get("Access-Control-Allow-Origin") is None
            def plain(host):
                redirect = http.client.HTTPConnection("balm.example.com", timeout=5)
                redirect.sock = sockets.socket(sockets.AF_UNIX, sockets.SOCK_STREAM)
                redirect.sock.connect(str(short / "http.sock"))
                redirect.request("GET", "/invite/SYNTHETIC_REDIRECT_SENTINEL?q=SYNTHETIC_QUERY_SENTINEL", headers={"Host": host})
                try:
                    answer = redirect.getresponse()
                    answer.read()
                    return answer
                finally:
                    redirect.close()

            redirected = plain("balm.example.com")
            assert redirected.status == 308
            assert redirected.headers["Location"].startswith("https://balm.example.com/")
            # Any other host name gets no answer at all: no redirect it could
            # steer, and nothing that says which site lives here.
            for other in ("untrusted.example.test", "198.51.100.7", "balm.example.com.evil.example"):
                with pytest.raises((http.client.RemoteDisconnected, http.client.BadStatusLine, ConnectionError)):
                    plain(other)
            # TLS: a handshake that names no host, or another one, is refused
            # before the certificate is shown.
            for name in (None, "untrusted.example.test"):
                with pytest.raises((ssl.SSLError, ConnectionError)):
                    with sockets.create_connection(("127.0.0.1", 18884), timeout=5) as raw:
                        with context.wrap_socket(raw, server_hostname=name) as refused:
                            refused.sendall(b"GET /login HTTP/1.1\r\nHost: balm.example.com\r\nConnection: close\r\n\r\n")
                            assert refused.recv(4096) == b"", "no response may follow a refused handshake"
                            raise ConnectionError("closed without a response")
            # The right name in the handshake but another host in the request: closed, no answer.
            mismatched = SiteConnection(context, 5)
            mismatched.request("GET", "/login?password=SYNTHETIC_PASSWORD_SENTINEL", headers={"Host": "untrusted.example.test"})
            with pytest.raises((http.client.RemoteDisconnected, http.client.BadStatusLine, ConnectionError)):
                mismatched.getresponse()
            mismatched.close()
            headers = {"Host": "balm.example.com", "X-Forwarded-For": "198.51.100.21", "X-Real-IP": "198.51.100.22", "Forwarded": "for=198.51.100.23", "Referer": "SYNTHETIC_REFERRER_SENTINEL"}
            for url in ("/invite/SYNTHETIC_PATH_SENTINEL?q=SYNTHETIC_QUERY_SENTINEL", "/reset/SYNTHETIC_RESET_SENTINEL", "/api/health?value=SYNTHETIC_CLINICAL_SENTINEL", "/login?password=SYNTHETIC_PASSWORD_SENTINEL"):
                connection = SiteConnection(context, 5)
                connection.request("GET", url, headers=headers)
                connection.getresponse().read()
                connection.close()
            normalized = json.loads(capture.read_text())
            assert normalized == {"x-forwarded-for": "127.0.0.1", "x-real-ip": "127.0.0.1", "forwarded": ""}
            connection = SiteConnection(context, 5)
            connection.request("POST", "/api/auth/login", body=b'{"email":"synthetic@example.test","password":"SYNTHETIC_BODY_SENTINEL"}', headers={**headers, "Origin": "https://balm.example.com", "Content-Type": "application/json"})
            connection.getresponse().read()
            connection.close()
            statuses = []
            for _ in range(15):
                connection = SiteConnection(context, 5)
                connection.request("POST", "/api/auth/totp?q=SYNTHETIC_QUERY_SENTINEL", body=b'{}', headers={**headers, "Origin": "https://balm.example.com", "Content-Type": "application/json"})
                limited = connection.getresponse()
                statuses.append(limited.status)
                limited.read()
                if limited.status == 429:
                    for name in security:
                        assert len(limited.headers.get_all(name) or []) == 1
                connection.close()
            assert 429 in statuses
            server.terminate()
            server.wait(timeout=10)
            connection = SiteConnection(context, 5)
            connection.request("GET", "/api/health?value=SYNTHETIC_UPSTREAM_SENTINEL", headers=headers)
            unavailable = connection.getresponse()
            unavailable.read()
            assert unavailable.status == 502
            connection.close()
            with sockets.create_connection(("127.0.0.1", 18884), timeout=5) as raw, context.wrap_socket(raw, server_hostname="balm.example.com") as tls:
                tls.sendall(b"GET /invite/SYNTHETIC_BAD%ZZ?q=SYNTHETIC_QUERY_SENTINEL HTTP/1.1\r\nHost: balm.example.com\r\nConnection: close\r\n\r\n")
                assert b" 400 " in tls.recv(4096)
    finally:
        for process in (proxy, server):
            if process is not None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=10)
        if proxy is not None and server is not None:
            print(f"synthetic servers stopped: nginx_pid={proxy.pid} upstream_pid={server.pid}")
        if short != work:
            shutil.rmtree(short)
    text = (work / "access.log").read_text() + stdout.read_text()
    assert "SYNTHETIC_" not in text
    # What is logged did not change with the default blocks: address, time, a
    # constant label, status. The closed connections are there as 444.
    lines = (work / "access.log").read_text().splitlines()
    shape = re.compile(r'\S+ \[[^\]]+\] "(?:\[redacted\]|/api/auth/login|/api/auth/totp)" [0-9]{3}')
    assert lines and all(shape.fullmatch(line) for line in lines)
    assert sum(line.endswith('"[redacted]" 444') for line in lines) >= 4
    assert "untrusted" not in text and "198.51.100.7" not in text
    assert '"[redacted]"' in text and '"/api/auth/totp" 429' in text
    parser = configparser.ConfigParser(interpolation=None)
    parser.read(ROOT / "deploy/fail2ban/filter.d/balm-auth.conf")
    pattern = parser["Definition"]["failregex"].replace("<HOST>", r"(?:[0-9.]+|[0-9a-fA-F:]+)")
    matched = [line for line in (work / "access.log").read_text().splitlines() if re.fullmatch(pattern, line)]
    assert any('"/api/auth/totp" 429' in line for line in matched)
