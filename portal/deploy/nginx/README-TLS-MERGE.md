# TLS / privacy merge rules (parent target validation only)

The kit never runs certbot or accesses a target. Before enabling the generated
site, parent provisions the real DNS/certificate privately. Generic example:
balm.example.com. Existing certificate files and options/DH paths referenced
by balm-site.conf.in must exist before nginx -t. No worker verified renewal.

If merging into an existing site, keep exactly one set of TLS/listen directives
and replace OLD proxy/log blocks with the FULL canonical template behavior.
Do not copy the historical W4 rendered site (it is intentionally retired).

Required merge invariants

- http-context rate-limit zone and original-request -> CONSTANT route-label map.
  No raw URI/request/query/referrer/user-agent/body in ANY access log.
- error_log /dev/null at HTTP and both server scopes; inspect inherited main,
  other-vhost, syslog and distro log settings too. Severity filtering is NOT
  redaction: even critical nginx messages may contain invite/reset paths.
- Fixed-domain port-80 308 + one ACME location; no Host-controlled redirect.
- The two default blocks (port 80: return 444; port 443: ssl_reject_handshake
  + return 444) so any other host name, or none, gets no answer. Exactly one
  default_server per port on the host: disable the distro's "default" site.
- TLS proxies loopback only; XFF is overwritten with $remote_addr, Forwarded
  cleared. No set_real_ip_from wildcard/CDN trust, permissive CORS or cloud fetch.
- No nginx security-header additions. App is canonical. Include the internal
  429 proxy handler so rate-limit responses pass through app security middleware.
- No proxy response/body disk buffers; no redundant static Cache-Control.

Parent verifies nginx -t, renewal, single CSP/HSTS/nosniff/referrer/permissions
headers on proxied responses AND rate-limit 429, sanitized auth 401/429 logs,
fail2ban matching, and absence of raw token logs under malformed/upstream-error
requests. Offline tests boot real nginx+canonical ASGI with generated TLS keys
on 127.0.0.1:18884; they are NOT proof of target global config or real TLS.