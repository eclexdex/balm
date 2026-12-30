# secure-links — BALM internal encrypted transport kit

Fail-closed mutual-TLS path from BALM to its private AI gateway and literature
service. **Artifacts for the parent-lead operator only: a separate operator GO
is required before any live deployment. Nothing here touches a live server,
reads a credential, or installs anything.**

## Shape

```
BALM (balm.core.ai egress choke point)
  │  plaintext HTTP, loopback only  (accepted by the H2 gate:
  ▼                                   BALM_REQUIRE_HTTPS_EGRESS=1 allows
http://127.0.0.1:<port>              on-machine addresses)
secure_links.LoopbackForwarder  (one per link: AI, literature)
  │  mutual TLS >= 1.2: CA-verified + hostname-checked server cert,
  │  client cert presented, SPKI pin of the upstream server key enforced,
  │  redirects never followed (cross-host refused 502)
  ▼
private upstream (nginx template primary, stunnel template alternative:
upstream/nginx-secure-link.conf.in, upstream/stunnel-secure-link.conf)
  ▼
private AI gateway / literature service
```

Keys stay where they are: BALM's existing key allows sign the calls; the kit
transports bytes and never reads, stores or logs a key, token, path, query,
header or body. There is **no insecure-verification opt-out**: no env switch,
no config key (unknown keys in a link config are a hard error), no plaintext
fallback. Every breach answers 502 and a redacted audit line.

## Files

| file | what |
|---|---|
| `secure_links.py` | the kit: `LinkConfig`, `check_link`, `verify_balm_shape`, `LoopbackForwarder`, CLI (`check` / `dry-run` / `serve`) |
| `upstream/nginx-secure-link.conf.in` | private-upstream nginx template (client verification on, TLS>=1.2, no body logging) |
| `upstream/stunnel-secure-link.conf` | private-upstream stunnel alternative (verifyChain on, TLS>=1.2) |
| `tests/deploy/test_secure_links.py` | real-transport tests on loopback with synthetic PKI (generated in tmp, torn down with the tests) |

## Link config (one JSON file per link)

```json
{
  "name": "ai",
  "listen_host": "127.0.0.1",
  "listen_port": 8501,
  "upstream_host": "ai.private.example",
  "upstream_port": 8443,
  "ca_file": "/etc/balm/secure-links/ca.pem",
  "client_cert": "/etc/balm/secure-links/forwarder.pem",
  "client_key": "/etc/balm/secure-links/forwarder.key",
  "pin_spki_sha256": "<64-hex sha256 of the upstream server SPKI>",
  "expiry_guard_days": 30,
  "allowlist": ["ai.private.example:8443"],
  "timeout_s": 30
}
```

`client_key` must be mode 0400/0600. The allowlist is per link and must
contain exactly that link's `upstream_host:upstream_port` — host scope is
preserved per service; the model pins in `balm/core/ai.py` are untouched.

## BALM side (parent wiring — no core changes required)

With the forwarders up, point BALM at the loopback endpoints and keep the
H2 gate on:

```
BALM_REQUIRE_HTTPS_EGRESS=1
BALM_AI_BASE=http://127.0.0.1:8501
BALM_LIT_BASE=http://127.0.0.1:8502
BALM_AI_ALLOWLIST=127.0.0.1:8501,127.0.0.1:8502   # plus any existing entries
```

The real H2 gate (`balm.core.config.transport_encrypted`) accepts loopback
http addresses, so no core edit is needed; `secure_links.verify_balm_shape`
checks this shape offline (it demands the stricter both-loopback form while
the flag is on). The kit does not modify any shared file.

## Dry run (before any operator GO)

On the target host, with the real certs in place and **no** BALM traffic:

1. `python3 secure_links.py check --config /etc/balm/secure-links/ai.json`
   — offline validation: loopback bind, per-link allowlist, key mode, cert
   expiry guard (client + CA), pin format. Exits nonzero on any breach.
2. `python3 secure_links.py dry-run --config ... --probe`
   — one real mutual-TLS handshake to the upstream: CA, hostname, client
   cert, TLS version floor and SPKI pin. Exits nonzero on any breach.
3. Repeat for the literature link.
4. Only then, under operator GO: start `serve` per link (systemd unit
   suggested below), flip the BALM env above, restart BALM, and watch the
   redacted audit lines (`link=... method=... status=... ms=...`).

## Rollback

1. Point `BALM_AI_BASE`/`BALM_LIT_BASE` back at the previous (pre-kit)
   values and restart BALM — the kit is pure add-on; nothing in core changed.
2. Stop the forwarder units. No state is written; no data migrates.
3. If the failure was a cert/pin problem, re-issue and re-probe before
   re-enabling; never disable verification to get traffic flowing.

## Suggested systemd unit (operator renders paths)

```
[Unit]
Description=BALM secure-links forwarder (ai)
After=network.target

[Service]
User=balm
ExecStart=/usr/bin/python3 /opt/balm/secure-links/secure_links.py serve --config /etc/balm/secure-links/ai.json
Restart=on-failure
NoNewPrivileges=true
ProtectSystem=strict
PrivateTmp=true

[Install]
WantedBy=multi-user.target
```

## Limitations

- One forwarder process per link (AI, literature); no pooling/HA in this kit.
- The pin is the upstream server's SPKI; a planned key rotation needs a
  re-pin + re-probe, by design (fail closed on mismatch).
- Request bodies are bounded at 8 MiB per call; chunked request bodies are
  refused (501) — BALM's clients send content-length JSON.
- The upstream-side templates are render targets for the operator GO; the
  offline tests validate their invariants as text, not against a live nginx.