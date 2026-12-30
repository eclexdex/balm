#!/usr/bin/env python3
"""Account work only the server's operator may do. On the host, offline, never over HTTP.

  account_tool.py recover --email ADDRESS             dry run: says what would happen
  account_tool.py recover --email ADDRESS --confirm   recover the account, print a one-time link
  account_tool.py reapply-deletions --data-dir DIR    (run by ops.py restore; ids on stdin)

recover is the last resort for a person who has lost their password, their
authenticator AND their recovery codes. Nobody can do this from the web: an
administrator's reset link only works together with the account's own second
factor. Check who is asking before you run it (see README-DEPLOY.md).

It wipes the account's password, authenticator secret and recovery codes, signs
every device out, ends every older link, and prints ONE link (default 24 hours,
single use). The person chooses a new password with it; their next sign-in sets
up a new authenticator and gives new recovery codes. The account's own access
history gets the entry `operator.account_recovery`, and the person is told the
next time they sign in. Records are not read, changed or decrypted.

Run it through the kit wrapper, which loads /etc/balm/balm.env:

  sudo /usr/local/lib/balm-ops/account-recover.sh --email ADDRESS [--confirm]

The portal can stay up. Root first takes the identity of the database's owner,
so nothing it creates under the data directory is left owned by root.

reapply-deletions is not for people: a restore uses it to delete again, in the
restored copy, the accounts that were deleted after the snapshot was taken
(balm.core.auth.reapply_deletion). It prints `reapplied=<n>`.

Exit 0 = done; 1 = refused or failed, nothing changed; 2 = usage.
"""
import sys

if __name__ == "__main__":
    # A release tree must not grow __pycache__: its files are checksummed.
    sys.dont_write_bytecode = True

import argparse  # noqa: E402
import os  # noqa: E402
from pathlib import Path  # noqa: E402
import re  # noqa: E402
import sqlite3  # noqa: E402

_ROOT = Path(__file__).resolve().parents[1]
if not (_ROOT / "balm/core/auth.py").is_file():  # run from the installed ops kit
    _ROOT = Path(os.environ.get("DESTDIR", "") + os.environ.get("BALM_CURRENT", "/opt/balm/current")).resolve()
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

USER_ID = re.compile(r"[A-Za-z0-9_.:\-]{1,64}\Z")


class Refused(Exception):
    """Carries a fixed sentence: nothing read from the database."""


def become_owner(db_path: Path) -> None:
    """Root takes the identity of the database's owner before touching anything.
    Otherwise a file this command is first to create (today's audit mirror file,
    SQLite's -wal / -shm) would belong to root, and the portal could not write it."""
    try:
        info = os.stat(db_path)
    except OSError:
        raise Refused("database not found (or not readable by this user)") from None
    if os.geteuid() != 0 or info.st_uid == 0:
        return
    os.setgroups([])
    os.setgid(info.st_gid)
    os.setuid(info.st_uid)


def _open_live(data_dir: Path):
    """Open the portal's own database the way the portal does, after checking
    that this would do nothing else (no migration of an older database, no new
    audit mirror beside a copied file)."""
    from balm.core import audit as audit_mod
    from balm.core import auth  # noqa: F401 — registers what the portal registers
    from balm.core import crypto as crypto_mod
    from balm.core import db as db_mod

    db_path = data_dir / "balm.db"
    if not db_path.is_file():
        raise Refused("database not found (or not readable by this user)")
    mirror = data_dir / "audit"
    if mirror.is_symlink() or not mirror.is_dir():
        raise Refused("the audit mirror directory is missing beside the database")
    con = sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=15.0)
    try:
        done = {(row[0], row[1]) for row in con.execute("SELECT prefix, version FROM schema_migrations")}
        con.execute("SELECT 1 FROM users LIMIT 1").fetchall()
    except sqlite3.Error:
        raise Refused("this is not a BALM database the portal has started on") from None
    finally:
        con.close()
    wanted = {(prefix, version) for prefix, steps in db_mod._REGISTRY.items() for version, _step in steps}
    if not wanted <= done:
        raise Refused("the database is older than this release: start the portal on it first")
    key_file = os.environ.get("BALM_MASTER_KEY_FILE") or "/etc/balm/master.key"
    try:
        crypto_mod.configure(key_file)
    except (OSError, crypto_mod.CryptoError):
        raise Refused("the master key file cannot be read (BALM_MASTER_KEY_FILE)") from None
    db_mod.open(str(db_path))
    audit_mod.configure(str(data_dir))
    return db_mod


def recover(data_dir: Path, *, email: str | None, user_id: str | None, hours: int, confirm: bool) -> str:
    from balm.core import auth

    db_mod = _open_live(data_dir)
    try:
        row = auth.user_by_email(email) if email else auth.user_by_id(user_id or "")
        if row is None:
            raise Refused("no account has that address (or id)")
        if row["disabled"]:
            raise Refused("that account is disabled or deleted; an administrator has to enable it first")
        con = db_mod.get_db()
        devices = con.execute("SELECT COUNT(*) FROM sessions WHERE user_id=? AND revoked=0", (row["id"],)).fetchone()[0]
        codes = con.execute("SELECT COUNT(*) FROM recovery_codes WHERE user_id=? AND used=0", (row["id"],)).fetchone()[0]
        lines = [f"account: role {row['role']}; authenticator set up: {'yes' if row['totp_enrolled'] else 'no'};"
                 f" unused recovery codes: {codes}; sign-ins not yet ended: {devices}"]
        if not confirm:
            lines += [
                "DRY RUN: nothing was changed.",
                "With --confirm this account's password, authenticator and recovery codes stop working, every"
                " device is signed out, and one link is printed for the person to choose a new password.",
                "If they still have a recovery code they do not need this: they can sign in with it, and an"
                " administrator's reset link works with it too.",
            ]
            return "\n".join(lines)
        try:
            out = auth.operator_recover(row["id"], ttl_s=hours * 3600)
        except auth.RecoveryRefused as exc:
            raise Refused(str(exc)) from None
        origin = (os.environ.get("BALM_PUBLIC_ORIGIN") or "").rstrip("/")
        lines += [
            f"RECOVERED. The old password, authenticator and recovery codes no longer work;"
            f" {out['sessions_revoked']} sign-in(s) were ended.",
            f"One-time link for the person (works once, for {hours} hour(s)):",
            f"  {origin}/reset/{out['token']}",
            "Give it to them yourself, by a way you trust. Whoever has this link can take the account.",
            "They choose a new password with it, then sign in and set up their authenticator again.",
            "Their access history now shows this recovery, and they are told at their next sign-in.",
        ]
        if not origin:
            lines.append("BALM_PUBLIC_ORIGIN is not set here: put the portal's address in front of /reset/…")
        return "\n".join(lines)
    finally:
        db_mod.close_all()


def reapply(data_dir: Path, ids: list) -> int:
    """Delete the accounts in `ids` in the restored copy at `data_dir`, with the
    application's own clean-up. The application is built but never started: no
    listener and no job worker, so nothing in the copy runs."""
    from balm.core import auth
    from balm.core import db as db_mod
    from balm.core.config import Settings
    from balm.core.web import create_app

    settings = Settings.from_env()
    object.__setattr__(settings, "data_dir", str(data_dir))
    app = create_app(settings)
    try:
        # A snapshot from an older release: bring its tables up to this
        # release first, so every card's clean-up finds what it expects.
        db_mod.run_migrations()
        done = sum(1 for uid in ids if auth.reapply_deletion(app, uid))
        # Old key pages must not stay readable in the write-ahead log.
        db_mod.get_db().execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
    finally:
        db_mod.close_all()
    return done


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Operator-only account work, on the host.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("recover", help="recover an account whose password, authenticator and recovery codes are all lost")
    who = p.add_mutually_exclusive_group(required=True)
    who.add_argument("--email", help="the account's sign-in address")
    who.add_argument("--user-id", help="the account's id (u_…), from the admin page")
    p.add_argument("--hours", type=int, default=24, help="how long the link works (1 to 168; default 24)")
    p.add_argument("--data-dir", default=os.environ.get("DESTDIR", "") + (os.environ.get("BALM_DATA_DIR") or "/var/lib/balm"),
                   help="the portal's data directory; default BALM_DATA_DIR or /var/lib/balm")
    p.add_argument("--confirm", action="store_true", help="do it (without this: a dry run)")
    p = sub.add_parser("reapply-deletions", help="(used by ops.py restore) delete again the accounts whose ids are on stdin")
    p.add_argument("--data-dir", required=True)
    args = parser.parse_args(argv)
    data_dir = Path(args.data_dir)
    try:
        if not data_dir.is_absolute():
            raise Refused("--data-dir must be an absolute path")
        if args.cmd == "recover":
            if not 1 <= args.hours <= 168:
                raise Refused("--hours must be between 1 and 168")
            os.umask(0o027)  # what the portal's unit uses for files under the data directory
            become_owner(data_dir / "balm.db")
            print(recover(data_dir, email=args.email, user_id=args.user_id, hours=args.hours, confirm=args.confirm))
            return 0
        ids = [line.strip() for line in sys.stdin.read().splitlines() if line.strip()]
        if not ids or not all(USER_ID.match(uid) for uid in ids):
            raise Refused("account ids expected on standard input, one a line")
        print(f"reapplied={reapply(data_dir, ids)}")
        return 0
    except Refused as exc:
        print(f"REFUSED: {exc}; nothing was changed", file=sys.stderr)
        return 1
    except Exception:  # noqa: BLE001 — never echo database, path or account content into a log
        print("FATAL: the command failed; see the audit trail for what, if anything, was recorded", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
