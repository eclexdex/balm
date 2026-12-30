"""balm.core.cli — bootstrap + verify CLI (CONTRACT §5, ERRATA E9).

  python -m balm.core.cli create-admin --email X --name Y
      prints the first invite link (only when no admin exists)
  python -m balm.core.cli serve [--host H] [--port P]
      runs the app server (dev/test helper)
  python -m balm.core.cli blob-verify --data-dir D --user U --blob-id B   (E9)
      decrypts the blob in memory, prints exactly "<sha256-hex> <size-bytes>"
      (never plaintext); exit 0 if the stored sha256 matches, 3 otherwise
      (3 also covers an unreadable/tampered blob or a foreign user's blob)
  python -m balm.core.cli audit-verify --data-dir D                       (E9)
      prints "ok=<true|false> checked=<n> first_bad_seq=<n|->";
      exit 0 when ok=true, 1 when ok=false
  python -m balm.core.cli print-env                                      (E9)
      every env var Settings.from_env() reads, one NAME=<default> per line
      (key files are paths; no secrets)
"""
from __future__ import annotations

import argparse
import sys


class _ShimRC:
    def __init__(self, settings):
        self.user = None
        self.settings = settings
        self.ip = None


def cmd_create_admin(args) -> int:
    from balm.core.config import Settings
    from balm.core import auth as auth_mod
    from balm.core.web import create_app

    settings = Settings.from_env()
    app = create_app(settings, lanes=[])
    if auth_mod.any_admin_exists():
        print("refused: an admin already exists", file=sys.stderr)
        return 1
    out = auth_mod.create_invite(_ShimRC(settings), args.email, "admin", args.name)
    print("First admin invite link (shown once):")
    print(out["link"])
    return 0


def cmd_serve(args) -> int:
    import uvicorn

    from balm.core.config import Settings
    from balm.core.logs import configure_request_logging
    from balm.core.web import create_app

    configure_request_logging()
    settings = Settings.from_env()
    if args.host:
        object.__setattr__(settings, "bind_host", args.host)
    if args.port:
        object.__setattr__(settings, "bind_port", args.port)
    app = create_app(settings)
    # F-CORE-2 / QL-1: uvicorn's access log prints RAW request lines (query
    # strings with user content, one-time /invite/<token> URLs). The app's
    # own redacting logger (balm.req: method, route template, status, ms,
    # hashed user) is the only request log; disable uvicorn's.
    # QS-1: preserve the actual socket peer. SecurityMiddleware alone handles
    # explicitly configured proxy IP/CIDR trust; never uvicorn's ambient env
    # or implicit loopback trust, which loses the peer before the app sees it.
    uvicorn.run(
        app,
        host=settings.bind_host,
        port=settings.bind_port,
        log_level="info",
        access_log=False,
        proxy_headers=False,
        forwarded_allow_ips="",
    )
    return 0


def _init_core(data_dir: str):
    """Configure db+crypto+audit for an offline verify command.

    Settings still come from the environment (BALM_MASTER_KEY_FILE etc.) and
    still pass validate_for_start(); --data-dir overrides BALM_DATA_DIR."""
    from pathlib import Path

    from balm.core import audit as audit_mod
    from balm.core import crypto as crypto_mod
    from balm.core import db as db_mod
    from balm.core.config import Settings

    settings = Settings.from_env()
    object.__setattr__(settings, "data_dir", data_dir)
    crypto_mod.configure(settings.master_key_file)
    db_mod.open(str(Path(data_dir) / "balm.db"))
    audit_mod.configure(data_dir)
    return settings


def cmd_blob_verify(args) -> int:
    import hashlib

    from balm.core import blobs as blobs_mod
    from balm.core.blobs import BlobNotFound
    from balm.core.crypto import CryptoError

    _init_core(args.data_dir)
    store = blobs_mod.BlobStore(args.data_dir)
    try:
        meta = store.meta(args.user, args.blob_id)  # decrypts the stored sha256
        data = store.get(args.user, args.blob_id)  # decrypts in memory
    except (BlobNotFound, CryptoError) as e:
        print(f"blob-verify: blob unreadable or not owned by user: {e}",
              file=sys.stderr)
        return 3
    digest = hashlib.sha256(data).hexdigest()
    print(f"{digest} {len(data)}")
    return 0 if meta.sha256 == digest else 3


def cmd_audit_verify(args) -> int:
    from balm.core import audit as audit_mod

    _init_core(args.data_dir)
    res = audit_mod.verify_chain()
    first_bad = "-" if res.first_bad_seq is None else str(res.first_bad_seq)
    print(f"ok={'true' if res.ok else 'false'} checked={res.checked} "
          f"first_bad_seq={first_bad}")
    return 0 if res.ok else 1


def cmd_print_env(args) -> int:
    from balm.core.config import ENV_DEFAULTS

    for name, default in ENV_DEFAULTS:
        print(f"{name}={default}")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="balm.core.cli")
    sub = p.add_subparsers(dest="cmd", required=True)
    ca = sub.add_parser("create-admin")
    ca.add_argument("--email", required=True)
    ca.add_argument("--name", required=True)
    sv = sub.add_parser("serve")
    sv.add_argument("--host", default=None)
    sv.add_argument("--port", type=int, default=None)
    bv = sub.add_parser("blob-verify")
    bv.add_argument("--data-dir", required=True)
    bv.add_argument("--user", required=True)
    bv.add_argument("--blob-id", required=True)
    av = sub.add_parser("audit-verify")
    av.add_argument("--data-dir", required=True)
    sub.add_parser("print-env")
    args = p.parse_args(argv)
    if args.cmd == "create-admin":
        return cmd_create_admin(args)
    if args.cmd == "serve":
        return cmd_serve(args)
    if args.cmd == "blob-verify":
        return cmd_blob_verify(args)
    if args.cmd == "audit-verify":
        return cmd_audit_verify(args)
    if args.cmd == "print-env":
        return cmd_print_env(args)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
