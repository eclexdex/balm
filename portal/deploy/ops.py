#!/usr/bin/env python3
"""Canonical local/mounted-store backup, restore and real-app drill. No network.

What is left on disk, and for how long (review findings M4/M5, 2026-11-10):

- Staging. A backup copies the database into root-only staging before it is
  encrypted, and a restore decrypts a snapshot there. Both remove their work on
  the way out, also when stopped (SIGTERM, SIGHUP, Ctrl-C). A run that was
  killed outright cannot; so every backup, restore, drill and `sweep` first
  removes whatever such a run left (it holds the staging lock, so nothing else
  can be using it), and backup.sh sweeps again when its worker dies.
- The data directory a production restore replaces is kept for
  BALM_PRE_RESTORE_KEEP_HOURS (default 72) as a way back, inside root-only
  staging, and then removed by the next backup or `sweep`.
- Deleted accounts. A snapshot taken before an account was deleted still holds
  it. Every restore therefore deletes such accounts again in the restored copy
  before it is installed, from a ledger of deletions (account ids and times
  only): what the database being replaced says (table user_shredded), plus the
  ledger each backup leaves in the store, sealed under the backup key.
- The drill removes everything it wrote, pass or fail. One that was killed
  outright leaves its folder: it is removed by the next backup, restore or
  sweep that finds no drill running (a drill holds drill.lock while it runs).

Stored files that are damaged (bug scan 2026-11-22, S11):

- A backup verifies every stored file it copies, the way a restore does
  (decrypt, authenticate, compare with the size and checksum of its row). A
  file that is missing, cannot be read or does not verify never stops the
  backup of everything else: the snapshot is written, it records which files
  those were (ids and a fixed code, nothing else), the run says how many in
  one plain line and ends non-zero. Bytes that could be copied stay inside
  the encrypted snapshot: a backup never discards data on a verdict.
- A restore verifies every file again. One that fails is not installed. If
  the snapshot recorded it, the restore goes on and says how many files of
  how many accounts are missing; if it did not, the restore is refused unless
  the operator passes --without-damaged-files. What is missing is listed in
  MISSING-FILES.json in the restored data directory (ids and codes).
- Every backup run leaves its outcome in staging (last-backup.json), which
  `backup-status` reads for the health probe together with the age of the
  newest snapshot.
- `mirror-repair` rebuilds the audit mirror from a database whose own chain
  verifies, and keeps the mirror it replaces in staging.
"""
import argparse
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import sqlite3
import stat
import subprocess
import sys
import tarfile
import tempfile
import time

from cryptography.exceptions import InvalidTag
if __package__:
    from .backup_crypto import decrypt, encrypt
    from .verify_audit_chain import AuditError, canonical, verify
else:
    from backup_crypto import decrypt, encrypt
    from verify_audit_chain import AuditError, canonical, verify

SNAPSHOT = re.compile(r"[0-9]{8}T[0-9]{6}Z-[0-9]{6}-[0-9a-f]{8}")
BLOB = re.compile(r"[0-9a-f]{32}")
# Why a stored file is not sound. Fixed words: nothing of a file or its name.
#   missing     the row is there, the file is not
#   unreadable  the disk would not give the file's bytes
#   damaged     the bytes do not verify (cut short, changed, or not what the row says)
#   nokey       the file's own key cannot be opened (its row is damaged)
VERDICTS = ("missing", "unreadable", "damaged", "nokey")
# The outcome of the last backup run, in staging, for `backup-status`.
STATUS = "last-backup.json"
# Marker in a restored data directory: the stored files that were not installed.
MISSING = "MISSING-FILES.json"
# The health probe fails when the newest snapshot is older than this (nightly
# at 02:30 plus jitter and run time), or a run has been going for longer than
# the unit lets one run (TimeoutStartSec=2h).
MAX_AGE_HOURS = 26
RUN_MAX_HOURS = 3


class BackupIncomplete(ValueError):
    """The snapshot was written, but the run must end non-zero: some stored
    files are not sound, or they could not be verified at all."""

    def __init__(self, message, snapshot):
        super().__init__(message)
        self.snapshot = snapshot
# The data directory a production restore replaced: pre-restore-<UTC stamp>-<16 hex>
# in staging, or <data dir name>.pre-restore-... beside the data directory when
# staging is on another filesystem. Releases before 2026-11-10 wrote the second
# form without a stamp.
PRE_RESTORE = re.compile(r"(?:.+\.)?pre-restore-(?:([0-9]{8}T[0-9]{6}Z)-)?[0-9a-f]{16}")
PRE_RESTORE_KEEP_HOURS = 72
# A selftest drill works in the temporary folder, where nothing says whether
# another one is still running: its folder is only called stale once it is
# older than any drill runs. (A drill in staging holds drill.lock instead.)
STALE_DRILL_S = 6 * 3600
LEDGER = "deletions.enc"
USER_ID = re.compile(r"[A-Za-z0-9_.:\-]{1,64}")
CODE = Path(__file__).resolve().parents[1]
_installed = Path(os.environ.get("DESTDIR", "") + os.environ.get("BALM_CURRENT", "/opt/balm/current"))
if (_installed / "balm/core/cli.py").is_file():
    CODE = _installed.resolve()


def pathvar(name: str, default: str) -> Path:
    value = os.environ.get(name, default)
    if not value.startswith("/") or ".." in Path(value).parts:
        raise ValueError("absolute local/mounted path required")
    root = os.environ.get("DESTDIR", "")
    if root and (not Path(root).is_absolute() or ".." in Path(root).parts):
        raise ValueError("unsafe fake root")
    result = Path(root + value)
    if any(p.is_symlink() for p in [result, *result.parents]):
        raise ValueError("symlinked operations path refused")
    return result


def private_dir(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o700 or info.st_uid != os.geteuid():
        raise ValueError("operations directory must be owner-only 0700")


def paths():
    if not os.environ.get("DESTDIR") and os.geteuid() != 0:
        raise ValueError("root required outside explicit fake-root tests")
    data = pathvar("BALM_DATA_DIR", "/var/lib/balm")
    staging = pathvar("BALM_BACKUP_ROOT", "/var/backups/balm")
    target = pathvar("BACKUP_TARGET", "/var/backups/balm-store")
    key = pathvar("BALM_BACKUP_KEY_FILE", "/etc/balm/backup.key")
    master = pathvar("BALM_MASTER_KEY_FILE", "/etc/balm/master.key")
    info = key.lstat()
    if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) not in (0o400, 0o600) or info.st_size != 32 or info.st_uid != os.geteuid():
        raise ValueError("backup key must be owner-only 32-byte regular file")
    if key == master or (master.exists() and os.path.samefile(key, master)):
        raise ValueError("backup key must be separate from master key")
    if target == staging or target.is_relative_to(data) or staging.is_relative_to(data):
        raise ValueError("backup store/staging must be outside application data")
    private_dir(staging)
    private_dir(target)
    return data, staging, target, key


def sha(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def snapshot(source, dest):
    with closing(sqlite3.connect(Path(source).as_uri() + "?mode=ro", uri=True)) as src, closing(sqlite3.connect(dest)) as dst:
        src.backup(dst)
        if dst.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("snapshot quick_check failed")
        # Only the independent snapshot leaves WAL mode. Never unlink or
        # checkpoint a live source's WAL to manufacture an apparently safe copy.
        dst.execute("PRAGMA journal_mode=DELETE").fetchone()
    os.chmod(dest, 0o600)


def blob_rows(data):
    with closing(sqlite3.connect((data / "balm.db").as_uri() + "?mode=ro", uri=True)) as db:
        return db.execute("SELECT id,user_id,size FROM blobs ORDER BY id").fetchall()


def copy_regular(source, target):
    if not source.is_file() or any(p.is_symlink() for p in [source, *source.parents]):
        raise ValueError("snapshot references missing or unsafe file")
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with source.open("rb") as src, target.open("xb") as dst:
        shutil.copyfileobj(src, dst)
    target.chmod(0o600)


def copy_blob(source, target):
    """Copy one stored file into the snapshot. Returns None, or why it is not
    there ("missing", "unreadable") with nothing half-copied left behind. Only
    a failure to READ the file counts: a failure to write the copy (staging
    full) raises, and so does a symlink on the way, which is not damage."""
    if any(p.is_symlink() for p in [source, *source.parents]):
        raise ValueError("snapshot references missing or unsafe file")
    if not source.is_file():
        return "missing"
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        src = source.open("rb")
    except OSError:
        return "unreadable"
    with src, target.open("xb") as dst:
        while True:
            try:
                chunk = src.read(1024 * 1024)
            except OSError:
                chunk = None
            if not chunk:
                break
            dst.write(chunk)
    if chunk is None:
        target.unlink()
        return "unreadable"
    target.chmod(0o600)
    return None


def utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def count_of(n, one, many=None):
    return f"{n} {one if n == 1 else (many or one + 's')}"


def note_run(staging, **fields):
    """Leave the outcome of a backup run in staging for `backup-status` (ids,
    counts, fixed codes and times only). Best effort: failing to write it
    never hides the run's own result; the age of the newest snapshot is the
    health probe's second witness."""
    fresh = staging / (STATUS + ".new-" + secrets.token_hex(4))
    try:
        fd = os.open(fresh, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as stream:
            json.dump({"format": 1, **fields}, stream, sort_keys=True)
        os.replace(fresh, staging / STATUS)
    except OSError:
        try:
            fresh.unlink()
        except OSError:
            pass


def read_run(staging):
    """The last backup run's outcome; None when no run has left one."""
    try:
        content = json.loads((staging / STATUS).read_text())
    except FileNotFoundError:
        return None
    if not isinstance(content, dict) or content.get("format") != 1 or content.get("state") not in ("running", "ok", "failed"):
        raise ValueError("the record of the last backup run has an unknown format")
    return content


def check_blobs(data):
    """{blob id: why it is not sound} for every row of `blobs` in data/balm.db
    whose file under data/blobs does not verify; {} when all do.

    One child process (`ops.py blob-check`) reads the database read-only and
    decrypts every file in pieces, so its size does not matter: the account's
    stored key (also of a disabled account), the file's own key, AES-256-GCM
    authentication, then the size and the checksum of the content against the
    row. Raises ValueError when the check itself could not be made, and when
    the master key opens none of the snapshot's accounts (the wrong key is not
    damage to a file). A verdict is never guessed."""
    wanted = [bid for bid, _user, _size in blob_rows(data)]
    if not all(isinstance(bid, str) and BLOB.fullmatch(bid) for bid in wanted):
        raise ValueError("invalid blob identifier")
    if not wanted:
        return {}
    result = subprocess.run([sys.executable, str(Path(__file__).resolve()), "blob-check", str(data)],
                            capture_output=True, text=True, timeout=4 * 3600, cwd=code_root(), env=app_env())
    lines = result.stdout.split("\n")
    head = re.fullmatch(r"keys ([0-9]+) ([0-9]+)", lines[0]) if lines else None
    if result.returncode or head is None or lines[-2:] != [f"done {len(wanted)}", ""]:
        # Nothing of the child's own words goes to an operations log.
        raise ValueError("stored files could not be verified")
    if int(head.group(2)) and not int(head.group(1)):
        raise ValueError("the master key does not open the accounts of this snapshot")
    verdicts = dict(line.split(" ", 1) for line in lines[1:-2] if " " in line)
    if list(verdicts) != wanted or not all(v == "ok" or v in VERDICTS for v in verdicts.values()):
        raise ValueError("stored files could not be verified")
    return {bid: why for bid, why in verdicts.items() if why != "ok"}


def _blob_check_child(data):
    """`ops.py blob-check DIR`, run by check_blobs. Prints `keys <opened>
    <total>`, one `<blob id> <verdict>` per row, then `done <rows>`: ids and
    fixed words only. Uses the application's key handling (balm.core.crypto)
    and the stored format of CONTRACT section 3; reads, never writes."""
    sys.path.insert(0, str(code_root()))
    from balm.core import crypto
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    crypto.configure(os.environ["BALM_MASTER_KEY_FILE"])
    data = Path(data)

    def verdict(ukey, bid, user, kind, size, dek_wrapped, meta_enc):
        if ukey is None or not isinstance(size, int) or size < 0:
            return "nokey"
        try:
            dek = ukey.open(bytes(dek_wrapped), f"blobdek:{bid}")
            wanted = ukey.open_json(bytes(meta_enc), f"blobmeta:{bid}")["sha256"]
            if len(dek) != 32:
                return "nokey"
        except (crypto.CryptoError, ValueError, KeyError, TypeError):
            return "nokey"
        try:
            fd = os.open(data / "blobs" / bid[:2] / bid[2:4] / (bid + ".bin"), os.O_RDONLY | os.O_NOFOLLOW)
        except FileNotFoundError:
            return "missing"
        except OSError:
            return "unreadable"
        digest = hashlib.sha256()
        with os.fdopen(fd, "rb") as stream:
            try:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode):
                    return "missing"
                # version byte, 12-byte nonce, content, 16-byte tag
                if info.st_size != size + 29:
                    return "damaged"
                head = stream.read(13)
                stream.seek(info.st_size - 16)
                tag = stream.read(16)
                stream.seek(13)
                if len(head) != 13 or len(tag) != 16 or head[:1] != crypto.VERSION:
                    return "damaged"
                opener = Cipher(algorithms.AES(dek), modes.GCM(head[1:], tag)).decryptor()
                opener.authenticate_additional_data(f"blob:{bid}:{user}:{kind}".encode())
                left = size
                while left:
                    chunk = stream.read(min(left, 1024 * 1024))
                    if not chunk:
                        return "damaged"
                    digest.update(opener.update(chunk))
                    left -= len(chunk)
                opener.finalize()
            except OSError:
                return "unreadable"
            except InvalidTag:
                return "damaged"
        return "ok" if digest.hexdigest() == wanted else "damaged"

    with closing(sqlite3.connect((data / "balm.db").resolve().as_uri() + "?mode=ro", uri=True)) as con:
        keys = {}
        wrapped = con.execute("SELECT user_id, wrapped FROM user_keys").fetchall()
        for user, sealed in wrapped:
            try:
                keys[user] = crypto.UserKey(crypto.master_open(bytes(sealed), f"udk:{user}"))
            except (crypto.CryptoError, ValueError, TypeError):
                pass
        print(f"keys {len(keys)} {len(wrapped)}", flush=True)
        rows = con.execute("SELECT id,user_id,kind,size,dek_wrapped,meta_enc FROM blobs ORDER BY id").fetchall()
        for bid, user, kind, size, dek_wrapped, meta_enc in rows:
            print(f"{bid} {verdict(keys.get(user), bid, user, kind, size, dek_wrapped, meta_enc)}", flush=True)
    print(f"done {len(rows)}")


@contextmanager
def lock(staging):
    fd = os.open(staging / "ops.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


@contextmanager
def drill_lock(staging):
    """Held by a drill in staging for as long as it runs (it works outside the
    staging lock, which backup and restore take in turn). Yields False when
    another drill holds it."""
    fd = os.open(staging / "drill.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True
    finally:
        os.close(fd)


def command(argv, **kwargs):
    result = subprocess.run(argv, capture_output=True, text=True, timeout=120, **kwargs)
    if result.returncode:
        # Neither CLI exception text nor data/URLs go to operations logs.
        raise ValueError("child verification/service command failed")
    return result.stdout.strip()


@contextmanager
def quiesce(enabled, restoring=False):
    active = []
    if enabled and not os.environ.get("DESTDIR"):
        # Stop the timer first; drain the in-flight anchor, then app workers.
        units = ("balm-anchor.timer", "balm-anchor.service", "balm-portal.service")
        if restoring:
            units = ("balm-backup.timer", "balm-health.timer", *units)
        for unit in units:
            state = subprocess.run(["systemctl", "is-active", "--quiet", unit], capture_output=True)
            if state.returncode == 0:
                active.append(unit)
        try:
            command(["systemctl", "stop", *units])
            yield
        finally:
            resume = [u for u in active if u != "balm-anchor.service"]
            if resume:
                command(["systemctl", "start", *reversed(resume)])
    else:
        yield


def remove_tree(path):
    """Remove a file or a whole folder; True when it is gone."""
    try:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        return False
    return True


def sweep_staging(staging, target, data, keep=None):
    """Remove what an interrupted run left behind. The caller holds the staging
    lock, so a backup-*, restore-* or .restore-* folder that is not its own
    (`keep`) belongs to a run that is no longer there. Each holds an
    unencrypted copy of the database. Returns (removed, could not remove)."""
    removed = failed = 0
    stale = [p for p in staging.iterdir()
             if p.name != keep and p.name.startswith(("backup-", "restore-", ".restore-", ".probe-", STATUS + "."))]
    stale += [p for p in target.iterdir() if p.name.startswith((".publish-", LEDGER + "."))]
    if data.parent.is_dir():
        stale += [p for p in data.parent.iterdir() if p.name.startswith((".restore-", ".probe-"))]
    for item in stale:
        if remove_tree(item):
            removed += 1
        else:
            failed += 1
    # A drill's folder (a whole decrypted snapshot) is stale when no drill is
    # running, which the drill lock says. A drill's own restore gets here too:
    # the lock is then held, and nothing of a drill is touched.
    with drill_lock(staging) as idle:
        if idle:
            for item in [p for p in staging.iterdir() if p.name.startswith("drill-")]:
                if remove_tree(item):
                    removed += 1
                else:
                    failed += 1
    return removed, failed


def keep_hours():
    hours = int(os.environ.get("BALM_PRE_RESTORE_KEEP_HOURS", PRE_RESTORE_KEEP_HOURS))
    if not 0 <= hours <= 720:
        raise ValueError("BALM_PRE_RESTORE_KEEP_HOURS must be between 0 and 720")
    return hours


def pre_restore_copies(staging, data):
    """(path, when it was set aside) of every kept pre-restore data directory."""
    found = []
    places = [(staging, "pre-restore-")]
    if data.parent.is_dir():
        places.append((data.parent, data.name + ".pre-restore-"))
    for folder, prefix in places:
        for item in folder.iterdir():
            match = PRE_RESTORE.fullmatch(item.name)
            if not match or not item.name.startswith(prefix) or item.is_symlink() or not item.is_dir():
                continue
            if match.group(1):
                when = datetime.strptime(match.group(1), "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
            else:  # an older release's name: the rename set its change time
                when = datetime.fromtimestamp(item.lstat().st_ctime, timezone.utc)
            found.append((item, when))
    return found


def sweep_pre_restore(staging, data, expire_now=False):
    """Remove pre-restore data directories that are past their keep time (all
    of them with expire_now). Returns (removed, overdue but not removable)."""
    limit = datetime.now(timezone.utc) - timedelta(hours=0 if expire_now else keep_hours())
    removed = overdue = 0
    for item, when in pre_restore_copies(staging, data):
        if when > limit and not expire_now:
            continue
        if remove_tree(item):
            removed += 1
        else:
            overdue += 1
    return removed, overdue


def report_sweep(staging, target, data, keep=None, expire_now=False):
    """Sweep, say what was removed, and fail loudly when something that had to
    go could not be removed (it holds unencrypted data)."""
    stale, stuck = sweep_staging(staging, target, data, keep)
    old, overdue = sweep_pre_restore(staging, data, expire_now)
    if stale or old:
        print(f"swept stale_staging={stale} pre_restore={old}")
    if stuck or overdue:
        print(f"SWEEP INCOMPLETE: stale_staging={stuck} pre_restore={overdue} could not be removed;"
              " run `ops.py sweep` as root outside the service", file=sys.stderr)
    return stuck + overdue


def movable(source_dir, destination_dir):
    """Can a folder be renamed from one directory into the other (same
    filesystem and mount)? Tried with an empty folder, which is removed."""
    probe = Path(tempfile.mkdtemp(prefix=".probe-", dir=source_dir))
    moved = destination_dir / probe.name
    try:
        os.rename(probe, moved)
    except OSError:
        probe.rmdir()
        return False
    moved.rmdir()
    return True


# --------------------------------------------------------- deletion ledger
def deletions_in(db_path):
    """{account id: when it was deleted} from a BALM database (read-only)."""
    with closing(sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("SELECT user_id, shredded_at FROM user_shredded").fetchall()
    return {str(uid): str(when) for uid, when in rows}


def merge_deletions(*ledgers):
    merged = {}
    for ledger in ledgers:
        for uid, when in ledger.items():
            if not isinstance(uid, str) or not USER_ID.fullmatch(uid) or not isinstance(when, str):
                raise ValueError("deletion ledger entry is not an account id and a time")
            merged[uid] = min(when, merged.get(uid, when))
    return merged


def read_ledger(target, key, work):
    """The store's ledger of deleted accounts; {} when the store has none yet.
    A ledger that fails authentication raises (InvalidTag): never guess."""
    sealed = target / LEDGER
    if sealed.is_symlink():
        raise ValueError("unsafe deletion ledger path")
    if not sealed.exists():
        return {}
    plain = work / ("ledger-" + secrets.token_hex(4) + ".json")
    decrypt(key, sealed, plain)
    try:
        content = json.loads(plain.read_text())
    finally:
        plain.unlink(missing_ok=True)
    if not isinstance(content, dict) or content.get("format") != 1 or not isinstance(content.get("deleted"), dict):
        raise ValueError("deletion ledger has an unknown format")
    return merge_deletions(content["deleted"])


def write_ledger(target, key, work, ledger):
    """Seal the ledger under the backup key and put it in the store in one
    rename. Ids and times only; nothing is written for an empty ledger."""
    if not ledger:
        return
    plain = work / ("ledger-" + secrets.token_hex(4) + ".json")
    fresh = target / (LEDGER + ".new-" + secrets.token_hex(8))
    try:
        plain.write_text(json.dumps({"format": 1, "deleted": ledger}, sort_keys=True))
        encrypt(key, plain, fresh)
        os.replace(fresh, target / LEDGER)
    finally:
        plain.unlink(missing_ok=True)
        fresh.unlink(missing_ok=True)


def live_accounts(db_path, ledger):
    """Which accounts of the ledger this database still holds undeleted."""
    if not ledger:
        return []
    with closing(sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        held = {row[0] for row in db.execute(
            "SELECT id FROM users WHERE id NOT IN (SELECT user_id FROM user_shredded)")}
    return sorted(uid for uid in ledger if uid in held)


def reapply_deletions(stage, ledger):
    """Delete again, in the restored copy, every account of the ledger it still
    holds. The application's own clean-up runs (deploy/account_tool.py), then
    the copy is verified again. Returns how many accounts were deleted."""
    wanted = live_accounts(stage / "balm.db", ledger)
    if not wanted:
        return 0
    result = subprocess.run(
        [sys.executable, str(Path(__file__).with_name("account_tool.py")), "reapply-deletions", "--data-dir", str(stage)],
        input="\n".join(wanted) + "\n", capture_output=True, text=True, timeout=1800, cwd=code_root(), env=app_env())
    if result.returncode or result.stdout.strip() != f"reapplied={len(wanted)}":
        raise ValueError("deleted accounts could not be deleted again in the restored copy")
    if live_accounts(stage / "balm.db", ledger):
        raise ValueError("a deleted account is still present in the restored copy")
    verify(stage / "balm.db", stage / "audit")
    app_blobs(stage)
    return len(wanted)


def backup(quiesced=True):
    """Take a snapshot. The outcome of every run that got as far as the
    staging lock is left in staging (note_run), also when it fails or is
    stopped, so the health probe can say that backups have stopped and why."""
    data, staging, target, key = paths()
    db = pathvar("BALM_DB_PATH", "/var/lib/balm/balm.db")
    if db != data / "balm.db":
        raise ValueError("BALM_DB_PATH must equal BALM_DATA_DIR/balm.db")
    with lock(staging):
        run = {"started": utc_now(), "snapshot": None}
        note_run(staging, state="running", **run)
        try:
            identity = _backup(data, staging, target, key, db, quiesced, run)
        except BaseException as exc:
            reason = getattr(exc, "reason", None) or (
                "stopped" if isinstance(exc, (SystemExit, KeyboardInterrupt)) else "error")
            note_run(staging, state="failed", finished=utc_now(), reason=reason, **run)
            raise
        note_run(staging, state="ok", finished=utc_now(), **run)
    return identity


def audit_refusal(payload, exc):
    """The audit trail copied for a snapshot does not verify: say in plain
    words which half is wrong, and mark the failure for the run's record."""
    try:
        verify(payload / "balm.db")
    except (AuditError, sqlite3.Error, OSError, ValueError, KeyError, TypeError):
        exc.reason = "chain"
        print("BACKUP REFUSED: the audit chain in the database itself does not verify, so no snapshot was"
              " written. The kit cannot repair that: keep the snapshots you have and find out what changed"
              " the database.", file=sys.stderr)
    else:
        exc.reason = "mirror"
        print("BACKUP REFUSED: the audit trail's mirror files and the database do not agree, so no snapshot"
              " was written. The database's own chain verifies: `ops.py mirror-repair` says what differs and,"
              " with --confirm, rebuilds the mirror from it (README-DEPLOY.md, \"When backups stop\").",
              file=sys.stderr)


def _backup(data, staging, target, key, db, quiesced, run):
    with tempfile.TemporaryDirectory(prefix="backup-", dir=staging) as temp:
        work = Path(temp)
        # Before anything is copied: what an interrupted run left, and the
        # pre-restore data directories that are past their keep time.
        unswept = report_sweep(staging, target, data, keep=work.name)
        payload = work / "payload"
        payload.mkdir(mode=0o700)
        problems = {}
        with quiesce(quiesced):
            snapshot(db, payload / "balm.db")
            (payload / "audit").mkdir(mode=0o700)
            for item in sorted((data / "audit").glob("audit-*.jsonl")):
                copy_regular(item, payload / "audit" / item.name)
            try:
                checked = verify(payload / "balm.db", payload / "audit")
            except (AuditError, sqlite3.Error, OSError, ValueError, KeyError, TypeError) as exc:
                audit_refusal(payload, exc)
                raise
            rows = blob_rows(payload)
            for bid, _user, _size in rows:
                if not BLOB.fullmatch(bid):
                    raise ValueError("invalid blob identifier")
                relative = Path("blobs") / bid[:2] / bid[2:4] / (bid + ".bin")
                # A file that is not there or cannot be read is recorded, and
                # the backup of everything else goes on.
                why = copy_blob(data / relative, payload / relative)
                if why:
                    problems[bid] = why
            (payload / "blobs").mkdir(mode=0o700, exist_ok=True)
        # Every copy is verified the way a restore verifies it, after the
        # portal is serving again. What fails is recorded in the snapshot; its
        # bytes stay in it (a backup discards nothing on a verdict).
        verified = True
        try:
            for bid, why in check_blobs(payload).items():
                problems.setdefault(bid, why)
        except (ValueError, OSError, subprocess.SubprocessError):
            verified = False
        files = {p.relative_to(payload).as_posix(): sha(p) for p in sorted(payload.rglob("*")) if p.is_file()}
        identity = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-%f-") + secrets.token_hex(4)
        manifest = {"format": 2, "snapshot": identity, "files": files, "audit_rows": checked, "blobs": len(rows)}
        if problems:
            # Ids and fixed codes only. A snapshot with nothing to record is
            # exactly what the release before this one wrote.
            manifest["damaged"] = dict(sorted(problems.items()))
        (payload / "SNAPSHOT.json").write_text(json.dumps(manifest, sort_keys=True))
        plain = work / "payload.tar"
        with tarfile.open(plain, "w") as tar:
            for item in sorted(payload.rglob("*")):
                if item.is_file():
                    tar.add(item, arcname=item.relative_to(payload).as_posix(), recursive=False)
        # A mounted store can be another filesystem. Stage CIPHERTEXT on that
        # filesystem and rename only within it; plaintext never leaves staging.
        publish = Path(tempfile.mkdtemp(prefix=".publish-", dir=target))
        try:
            encrypt(key, plain, publish / "backup.enc")
            public = {"format": 2, "snapshot": identity, "sha256": sha(publish / "backup.enc")}
            with (publish / "manifest.json").open("x") as stream:
                json.dump(public, stream, sort_keys=True)
                stream.flush()
                os.fsync(stream.fileno())
            (publish / "manifest.json").chmod(0o600)
            os.rename(publish, target / identity)
        finally:
            if publish.exists():
                shutil.rmtree(publish)
        accounts = len({user for bid, user, _size in rows if bid in problems})
        run.update(snapshot=identity, files=len(rows), damaged=dict(sorted(problems.items())),
                   accounts=accounts, verified=verified)
        prune(target)
        # The store's ledger of deleted accounts (ids and times), so a restore
        # of ANY snapshot can delete them again. Written after the snapshot: a
        # ledger that cannot be read or written fails this run, loudly, with
        # the snapshot already safe.
        write_ledger(target, key, work, merge_deletions(read_ledger(target, key, work),
                                                        deletions_in(payload / "balm.db")))
    print(f"backup snapshot={identity} audit_rows={checked} blobs={len(rows)} encrypted=true")
    if problems:
        print(f"BACKUP INCOMPLETE: {len(problems)} of {count_of(len(rows), 'stored file')}"
              f" ({count_of(accounts, 'account')}) cannot be restored from this snapshot: missing or damaged"
              f" on disk. Everything else is in the snapshot. Their ids are in {staging / STATUS}"
              " (README-DEPLOY.md, \"When backups stop\").")
    if not verified:
        print("BACKUP NOT VERIFIED: the snapshot was written, but its stored files could not be checked"
              " (can this service read the master key?). A restore checks them again.")
    failure = None
    if problems:
        failure = BackupIncomplete("snapshot written, but some stored files are missing or damaged", identity)
        failure.reason = "damaged_files"
    elif not verified:
        failure = BackupIncomplete("snapshot written, but its stored files could not be verified", identity)
        failure.reason = "not_verified"
    elif unswept:
        failure = ValueError("backup taken, but stale unencrypted data could not be removed")
        failure.reason = "unswept"
    if failure is not None:
        raise failure
    return identity


def prune(target):
    snapshots = sorted([p for p in target.iterdir() if SNAPSHOT.fullmatch(p.name) and p.is_dir() and not p.is_symlink()], reverse=True)
    counts = [int(os.environ.get(n, d)) for n, d in (("BACKUP_KEEP_DAILY", "7"), ("BACKUP_KEEP_WEEKLY", "4"), ("BACKUP_KEEP_MONTHLY", "6"))]
    if min(counts) < 0 or counts[0] < 1:
        raise ValueError("retention requires at least one daily snapshot")
    keep = set(snapshots[:counts[0]])
    for count, kind in zip(counts[1:], ("week", "month")):
        groups = set()
        for item in snapshots:
            dt = datetime.strptime(item.name[:16], "%Y%m%dT%H%M%SZ")
            group = dt.isocalendar()[:2] if kind == "week" else (dt.year, dt.month)
            if group not in groups and len(groups) < count:
                keep.add(item)
                groups.add(group)
    for item in snapshots:
        if item not in keep:
            shutil.rmtree(item)


def unpack_snapshot(target, identity, key, work):
    if identity == "latest":
        candidates = sorted(p.name for p in target.iterdir() if SNAPSHOT.fullmatch(p.name) and p.is_dir() and not p.is_symlink())
        if not candidates:
            raise ValueError("no complete snapshots")
        identity = candidates[-1]
    if not SNAPSHOT.fullmatch(identity):
        raise ValueError("invalid snapshot identifier")
    source = target / identity
    if (source.is_symlink() or not source.is_dir()
            or any((source / name).is_symlink() or not (source / name).is_file()
                   for name in ("manifest.json", "backup.enc"))):
        raise ValueError("unsafe snapshot bundle path")
    public = json.loads((source / "manifest.json").read_text())
    if public != {"format": 2, "snapshot": identity, "sha256": sha(source / "backup.enc")}:
        raise ValueError("snapshot ciphertext checksum/identity mismatch")
    plain = work / "payload.tar"
    decrypt(key, source / "backup.enc", plain)
    payload = work / "data"
    payload.mkdir(mode=0o700)
    seen = set()
    with tarfile.open(plain, "r") as tar:
        for member in tar:
            name = member.name
            valid = (name in ("balm.db", "SNAPSHOT.json") or re.fullmatch(r"audit/audit-[0-9]{8}\.jsonl", name)
                     or re.fullmatch(r"blobs/[0-9a-f]{2}/[0-9a-f]{2}/[0-9a-f]{32}\.bin", name))
            if not valid or not member.isfile() or name in seen:
                raise ValueError("unsafe snapshot archive member")
            seen.add(name)
            dest = payload / name
            dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            stream = tar.extractfile(member)
            if stream is None:
                raise ValueError("missing snapshot archive member")
            with stream, dest.open("xb") as out:
                shutil.copyfileobj(stream, out)
            dest.chmod(0o600)
    (payload / "audit").mkdir(mode=0o700, exist_ok=True)
    (payload / "blobs").mkdir(mode=0o700, exist_ok=True)
    manifest = json.loads((payload / "SNAPSHOT.json").read_text())
    if manifest.get("format") != 2 or manifest.get("snapshot") != identity:
        raise ValueError("authenticated snapshot identity mismatch")
    if set(manifest["files"]) != seen - {"SNAPSHOT.json"}:
        raise ValueError("snapshot membership mismatch")
    for name, expected in manifest["files"].items():
        if sha(payload / name) != expected:
            raise ValueError("snapshot file checksum mismatch")
    checked = verify(payload / "balm.db", payload / "audit")
    rows = blob_rows(payload)
    expected_blobs = set()
    for bid, _user, _size in rows:
        if not isinstance(bid, str) or not BLOB.fullmatch(bid):
            raise ValueError("invalid blob identifier")
        expected_blobs.add(f"blobs/{bid[:2]}/{bid[2:4]}/{bid}.bin")
    # A snapshot may record stored files that were missing or damaged when it
    # was taken (ids and fixed codes). Only such a file may be absent from the
    # archive; a file with no row is never accepted.
    recorded = manifest.get("damaged", {})
    if not isinstance(recorded, dict) or any(
            not isinstance(bid, str) or not BLOB.fullmatch(bid) or why not in VERDICTS
            for bid, why in recorded.items()):
        raise ValueError("snapshot damage record has an unknown format")
    present = {name for name in seen if name.startswith("blobs/")}
    if (not present <= expected_blobs or not {f"blobs/{bid[:2]}/{bid[2:4]}/{bid}.bin" for bid in recorded} <= expected_blobs
            or any(Path(name).stem not in recorded for name in expected_blobs - present)):
        raise ValueError("snapshot blob filesystem coverage mismatch")
    if manifest["audit_rows"] != checked or manifest["blobs"] != len(rows):
        raise ValueError("snapshot record counts mismatch")
    return payload, identity


def app_env():
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("PYTHONPATH", None)
    env["BALM_MASTER_KEY_FILE"] = str(pathvar("BALM_MASTER_KEY_FILE", "/etc/balm/master.key"))
    return env


def code_root():
    current = Path(os.environ.get("DESTDIR", "") + os.environ.get("BALM_CURRENT", "/opt/balm/current"))
    return current if (current / "balm/core/cli.py").is_file() else CODE


def app_audit(data):
    output = command([sys.executable, "-m", "balm.core.cli", "audit-verify", "--data-dir", str(data)], cwd=code_root(), env=app_env())
    if not re.fullmatch(r"ok=true checked=[0-9]+ first_bad_seq=-", output):
        raise ValueError("app audit verifier did not prove chain")
    print("app audit-verify " + output)


def missing_files(data):
    """{blob id: code} of the stored files a restore did not install in the
    copy at `data` (its marker); {} when it installed them all."""
    marker = data / MISSING
    if marker.is_symlink():
        raise ValueError("unsafe marker of missing stored files")
    if not marker.exists():
        return {}
    content = json.loads(marker.read_text())
    listed = content.get("missing") if isinstance(content, dict) and content.get("format") == 1 else None
    if not isinstance(listed, dict) or any(
            not isinstance(bid, str) or not BLOB.fullmatch(bid) or why not in VERDICTS for bid, why in listed.items()):
        raise ValueError("the marker of missing stored files has an unknown format")
    return listed


def leave_out(stage, identity, bad):
    """Settle which stored files the copy at `stage` goes without: the files
    of `bad` ({blob id: code}) are removed from it, and those that still have
    a row are listed in its marker (ids and codes only). Their rows stay, so
    the portal answers "not found" for them and every later backup reports
    them. Returns (files, accounts) that are missing."""
    owners = {bid: user for bid, user, _size in blob_rows(stage)}
    for bid in bad:
        (stage / "blobs" / bid[:2] / bid[2:4] / (bid + ".bin")).unlink(missing_ok=True)
    lost = {bid: why for bid, why in sorted(bad.items()) if bid in owners}
    marker = stage / MISSING
    marker.unlink(missing_ok=True)
    if lost:
        marker.write_text(json.dumps({"format": 1, "snapshot": identity, "missing": lost}, sort_keys=True))
        marker.chmod(0o600)
    return len(lost), len({owners[bid] for bid in lost})


def app_blobs(data):
    """Every stored file of the copy at `data` verifies, except the ones a
    restore left out and listed in its marker (which must then be absent)."""
    left_out = missing_files(data)
    if any(not (bid in left_out and why == "missing") for bid, why in check_blobs(data).items()):
        raise ValueError("blob verification failed")


def known_deletions(data, target, key, work, skip_live=False):
    """Every account known to have been deleted: the store's ledger plus what
    the database now in place says. That database is the only record of
    deletions made since the last backup, so when it is there but cannot be
    read the restore is refused, unless the operator says to go on without it
    (--skip-live-deletions, for a database that is damaged beyond reading)."""
    ledger = read_ledger(target, key, work)
    live = data / "balm.db"
    if live.exists() and not skip_live:
        try:
            ledger = merge_deletions(ledger, deletions_in(live))
        except (sqlite3.Error, OSError):
            raise ValueError("the current database cannot be read for its deleted accounts") from None
    elif live.exists():
        print("WARNING: deletions made since the last backup were not read (--skip-live-deletions);"
              " an account deleted since then may be restored", file=sys.stderr)
    return ledger


def restore(identity, destination, confirm=False, skip_live=False, without_damaged=False):
    data, staging, target, key = paths()
    production = destination is None
    if production and not confirm:
        raise ValueError("production restore requires --confirm")
    destination = data if production else Path(destination).absolute()
    if ".." in destination.parts:
        raise ValueError("unsafe restore destination")
    if not production and (destination.exists() or destination.is_symlink()):
        raise ValueError("restore destination must not exist")
    if any(p.is_symlink() for p in [destination, *destination.parents]):
        raise ValueError("unsafe restore destination")
    if os.environ.get("DESTDIR") and not destination.is_relative_to(Path(os.environ["DESTDIR"])):
        raise ValueError("fake-root restore must stay inside fake root")
    reapplied = 0
    kept = None
    lost = (0, 0)
    with lock(staging), tempfile.TemporaryDirectory(prefix="restore-", dir=staging) as temp:
        report_sweep(staging, target, data, keep=Path(temp).name)
        payload, identity = unpack_snapshot(target, identity, key, Path(temp))
        app_audit(payload)
        verify(payload / "balm.db", payload / "audit")
        # Every stored file is verified. One that fails is never installed,
        # and never stops the restore of everything else when the snapshot
        # recorded it as damaged. Damage the snapshot did not record (it was
        # taken by an older release, or the store itself went bad) is refused
        # unless the operator says to restore the rest.
        recorded = json.loads((payload / "SNAPSHOT.json").read_text()).get("damaged", {})
        bad = check_blobs(payload)
        unrecorded = sorted(set(bad) - set(recorded))
        if unrecorded and not without_damaged:
            owners = {bid: user for bid, user, _size in blob_rows(payload)}
            print(f"RESTORE REFUSED: {count_of(len(unrecorded), 'stored file')} of"
                  f" {count_of(len({owners[bid] for bid in unrecorded}), 'account')} in this snapshot"
                  f" {'is' if len(unrecorded) == 1 else 'are'} damaged, and the snapshot did not record that"
                  f" (of {count_of(len(owners), 'stored file')} in all). Nothing was changed. To restore"
                  " everything else without them, run the same command with --without-damaged-files; an"
                  " older snapshot may still hold them intact.", file=sys.stderr)
            raise ValueError("snapshot holds damaged stored files it did not record")
        # What the snapshot said at the time is the better reason to keep (a
        # file the disk would not give is simply absent from the archive).
        bad = {bid: recorded.get(bid, why) for bid, why in bad.items()}
        ledger = known_deletions(data, target, key, Path(temp), skip_live)
        destination.parent.mkdir(parents=True, exist_ok=True)
        # Copy onto the destination filesystem BEFORE stopping any service.
        # When staging is on that filesystem too, the copy and the data
        # directory it replaces both stay inside root-only staging.
        near = movable(staging, destination.parent)
        stage = Path(tempfile.mkdtemp(prefix=".restore-", dir=staging if near else destination.parent))
        name = "pre-restore-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + secrets.token_hex(8)
        previous = staging / name if near else destination.with_name(destination.name + "." + name)
        try:
            shutil.copytree(payload, stage, dirs_exist_ok=True)
            stage.chmod(0o700)
            # The files that did not verify leave the copy, and it says so.
            leave_out(stage, identity, bad)
            # Accounts deleted after this snapshot was taken are deleted again
            # in the copy, before it can become the live data.
            reapplied = reapply_deletions(stage, ledger)
            lost = leave_out(stage, identity, bad)
            if production and ledger:
                # What the database about to be replaced knew goes to the store first.
                write_ledger(target, key, Path(temp), ledger)

            def own():
                if production and not os.environ.get("DESTDIR"):
                    import pwd
                    user = pwd.getpwnam("balm")
                    for item in [stage, *stage.rglob("*")]:
                        os.chown(item, user.pw_uid, user.pw_gid)

            own()
            with quiesce(production, restoring=True):
                had_old = production and destination.exists()
                if had_old and not skip_live and (destination / "balm.db").exists():
                    # Nothing writes any more: an account deleted while the
                    # copy was being prepared is caught here.
                    late = {uid: when for uid, when in deletions_in(destination / "balm.db").items() if uid not in ledger}
                    if late:
                        reapplied += reapply_deletions(stage, late)
                        lost = leave_out(stage, identity, bad)
                        write_ledger(target, key, Path(temp), merge_deletions(ledger, late))
                        own()
                if had_old:
                    # Preserve the WHOLE old directory, including committed WAL,
                    # blobs and mirror. Never copy just db then unlink live WAL.
                    os.rename(destination, previous)
                try:
                    os.rename(stage, destination)
                except BaseException:
                    if had_old:
                        os.rename(previous, destination)
                    raise
                if had_old:
                    kept = previous
        finally:
            if stage.exists():
                shutil.rmtree(stage)
    print(f"{'production' if production else 'side'}-restore snapshot={identity} verified=true")
    if lost[0]:
        known = sum(1 for bid in missing_files(destination) if bid in recorded)
        print(f"RESTORED WITH LOSS: {count_of(lost[0], 'stored file')} of {count_of(lost[1], 'account')}"
              f" {'is' if lost[0] == 1 else 'are'} MISSING from the restored data"
              f" ({known} recorded as damaged when the snapshot was taken, {lost[0] - known} found damaged now)."
              f" Everything else was restored and verified. Their ids are in {destination / MISSING};"
              " an older snapshot may still hold them intact (README-DEPLOY.md, \"When backups stop\").")
    if reapplied:
        print(f"deleted accounts deleted again in the restored copy: {reapplied}")
    if kept is not None and keep_hours() == 0:
        shutil.rmtree(kept)
        print("the replaced data directory was removed (BALM_PRE_RESTORE_KEEP_HOURS=0)")
    elif kept is not None:
        until = datetime.now(timezone.utc) + timedelta(hours=keep_hours())
        print(f"the replaced data directory is kept at {kept} until {until.strftime('%Y-%m-%d %H:%M')} UTC,"
              " then removed by the next backup; `ops.py sweep --expire-now` removes it at once")
    if not production:
        print(f"{destination} is an unencrypted copy of the snapshot: remove it when you are done with it")
    return destination


def drill(args):
    """Everything the drill writes is under one folder, removed on the way out
    whether the drill passed, failed or was stopped."""
    root = guard = None
    try:
        if args.selftest:
            sys.path.insert(0, str(CODE))
            from selftest_fixture import make_synthetic_root
            temp = Path(os.environ["TMPDIR"])
            cutoff = time.time() - STALE_DRILL_S
            for item in temp.glob("balm-drill-*"):  # a selftest that was killed outright
                if item.is_dir() and not item.is_symlink() and item.lstat().st_mtime < cutoff:
                    remove_tree(item)
            root = Path(tempfile.mkdtemp(prefix="balm-drill-", dir=temp))
            make_synthetic_root(root)
            os.environ["DESTDIR"] = str(root)
            os.environ.update(BALM_DATA_DIR="/data", BALM_DB_PATH="/data/balm.db", BALM_MASTER_KEY_FILE="/master.key",
                              BALM_BACKUP_KEY_FILE="/backup.key", BALM_BACKUP_ROOT="/staging", BACKUP_TARGET="/store",
                              BALM_ENV="prod", BALM_AI_BASE="", BALM_LIT_BASE="", BALM_AI_KEY_FILE="", BALM_AI_ALLOWLIST="",
                              BALM_ANCHOR_MODE="prepare", BALM_ANCHOR_ARC_URL="", BALM_ANCHOR_WOC_BASE="",
                              BALM_PUBLIC_ORIGIN="https://balm.example.com", BALM_BIND_HOST="127.0.0.1", BALM_BIND_PORT="8700")
            identity = backup()
        else:
            staging = paths()[1]
            guard = drill_lock(staging)
            if not guard.__enter__():
                raise ValueError("another drill is running")
            root = Path(tempfile.mkdtemp(prefix="drill-", dir=staging))
            identity = args.stamp
        print(f"drill_workspace={root}")
        # The drill restores the way a restore does: the same refusal of
        # damage the snapshot did not record, the same option to go on.
        restored = restore(identity, root / "restored", without_damaged=getattr(args, "without_damaged_files", False))
        verify(restored / "balm.db", restored / "audit")
        lost = missing_files(restored)
        with closing(sqlite3.connect((restored / "balm.db").resolve().as_uri() + "?mode=ro", uri=True)) as db:
            disabled = {row[0] for row in db.execute("SELECT id FROM users WHERE disabled != 0")}
        # The application's own reader for every file that was installed. It
        # refuses a disabled account by design: those files were verified by
        # the restore itself (check_blobs) and are counted apart.
        rows = [row for row in blob_rows(restored) if row[0] not in lost]
        readable = [row for row in rows if row[1] not in disabled]
        if args.strict and not readable:
            raise ValueError("strict drill requires at least one decryptable blob")
        for bid, user, size in readable:
            out = command([sys.executable, "-m", "balm.core.cli", "blob-verify", "--data-dir", str(restored), "--user", user, "--blob-id", bid], cwd=code_root(), env=app_env())
            if not re.fullmatch(r"[0-9a-f]{64} " + str(size), out):
                raise ValueError("blob verification failed")
        print(f"real blob-verify decrypts={len(readable)}")
        if len(rows) != len(readable):
            print(f"{count_of(len(rows) - len(readable), 'more stored file')} of disabled accounts verified by the restore's own check")
        command([sys.executable, str(Path(__file__).with_name("app_probe.py")), str(restored)], cwd=code_root(), env=app_env())
        print("real ASGI app: session=401 login=200 headers=single")
        mutant = root / "mutant"
        mutant.mkdir(mode=0o700)
        snapshot(restored / "balm.db", mutant / "balm.db")
        shutil.copytree(restored / "audit", mutant / "audit")
        with closing(sqlite3.connect(mutant / "balm.db")) as db, db:
            for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name='audit_log'").fetchall():
                db.execute('DROP TRIGGER "' + name.replace('"', '""') + '"')
            seq = db.execute("SELECT MIN(seq) FROM audit_log").fetchone()[0]
            if seq is None or db.execute("UPDATE audit_log SET action='tampered.mutant' WHERE seq=?", (seq,)).rowcount != 1:
                raise ValueError("drill requires an actual mutated audit row")
        try:
            verify(mutant / "balm.db", mutant / "audit")
        except AuditError:
            pass
        else:
            raise ValueError("independent verifier accepted audit mutant")
        bad = subprocess.run([sys.executable, "-m", "balm.core.cli", "audit-verify", "--data-dir", str(mutant)], capture_output=True, text=True, cwd=code_root(), env=app_env(), timeout=120)
        if bad.returncode != 1 or f"first_bad_seq={seq}" not in bad.stdout or "ok=false" not in bad.stdout:
            raise ValueError("app verifier did not kill the actual audit mutant")
        print(f"audit mutant killed: independent=reject app_exit={bad.returncode} first_bad_seq={seq}")
        if lost:
            # Every check passed on what was restored, but this is not a pass:
            # said in words, and the command ends non-zero (see main).
            print(f"DRILL: THE SNAPSHOT RESTORES, WITH LOSS: {count_of(len(lost), 'stored file')}"
                  f" {'is' if len(lost) == 1 else 'are'} missing from it (see the restore's own line above)."
                  " Everything else: real snapshot, mirror, decrypts, ASGI, both mutant verifiers.")
        else:
            print("DRILL PASS: real snapshot, mirror, decrypts, ASGI, both mutant verifiers")
        return len(lost)
    finally:
        # No option keeps the folder: it holds an unencrypted copy of a snapshot.
        try:
            if root is not None and root.exists():
                shutil.rmtree(root)
        finally:
            if guard is not None:
                guard.__exit__(None, None, None)


def sweep(expire_now=False):
    """Remove what interrupted runs left in staging, and the pre-restore data
    directories that are past their keep time (all of them with expire_now)."""
    data, staging, target, _key = paths()
    with lock(staging):
        stuck = report_sweep(staging, target, data, expire_now=expire_now)
        # Holding the lock, a backup still marked as running is one that was
        # killed outright (backup.sh sweeps when its worker dies): say so now
        # rather than leave the health probe to wait for it.
        try:
            run = read_run(staging)
        except (ValueError, OSError):
            run = None
        if run and run["state"] == "running":
            run.pop("format", None)
            note_run(staging, **{**run, "state": "failed", "finished": utc_now(), "reason": "killed"})
    left = len(pre_restore_copies(staging, data))
    print(f"sweep done: pre-restore copies still kept={left}")
    if stuck:
        raise ValueError("sweep could not remove everything")


# ------------------------------------------------------------ audit mirror
def mirror_lines(db_path):
    """[(day, sequence number, line)] for every row of audit_log, exactly as
    the application mirrors it (balm.core.audit.record) and as the independent
    verifier compares it. Call only on a database whose chain verified."""
    out = []
    with closing(sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)) as con:
        con.row_factory = sqlite3.Row
        for row in con.execute("SELECT * FROM audit_log ORDER BY seq"):
            event = {name: row[name] for name in (
                "seq", "ts", "actor_id", "action", "subject_user_id", "target_type", "target_id", "prev_hash")}
            event["meta"] = json.loads(row["meta_json"]) if row["meta_json"] else None
            event["ip"] = row["ip_hmac"]
            event["hash"] = row["hash"]
            out.append((row["ts"].split("T")[0].replace("-", ""), row["seq"], canonical(event)))
    return out


def mirror_difference(mirror, wanted):
    """How the mirror files differ from the lines the database calls for:
    (entries with no matching line, lines with no entry, first entry
    concerned). Reads leniently: a line that cannot be read counts as a line
    with no entry; it never stops the count."""
    held, extra = {}, 0
    if mirror.is_dir() and not mirror.is_symlink():
        for path in sorted(mirror.glob("audit-*.jsonl")):
            if path.is_symlink() or not path.is_file():
                extra += 1
                continue
            raws = path.read_bytes().split(b"\n")
            if raws[-1] == b"":  # the file ends with its last line's newline
                raws.pop()
            for raw in raws:
                try:
                    line = raw.decode("utf-8")
                    seq = json.loads(line)["seq"]
                except (ValueError, KeyError, TypeError):
                    extra += 1
                    continue
                if type(seq) is not int or seq in held:
                    extra += 1
                else:
                    held[seq] = line
    lines = {seq: line for _day, seq, line in wanted}
    missing = sorted(seq for seq, line in lines.items() if held.get(seq) != line)
    ghosts = sorted(seq for seq in held if seq not in lines)
    first = min(missing + ghosts) if missing or ghosts else None
    return len(missing), extra + len(ghosts), first


def mirror_repair(confirm=False):
    """Rebuild the audit mirror (data/audit/audit-YYYYMMDD.jsonl) from the
    database, for the day they stop agreeing: a line that was never written,
    or a line whose entry was never committed. Only from a database whose own
    hash chain verifies; without --confirm it only says what differs. The
    mirror it replaces is kept whole in staging: lines the database does not
    have exist nowhere else. Returns True when the mirror agrees at the end."""
    data, staging, _target, _key = paths()
    db, mirror = data / "balm.db", data / "audit"
    with lock(staging):
        for stale in data.glob(".audit-rebuild-*"):
            remove_tree(stale)
        with quiesce(confirm):
            try:
                checked = verify(db)
            except (AuditError, sqlite3.Error, OSError, ValueError, KeyError, TypeError):
                print("mirror-repair REFUSED: the audit chain in the database itself does not verify, so the"
                      " mirror cannot be rebuilt from it. Nothing was changed.", file=sys.stderr)
                raise ValueError("audit chain does not verify") from None
            wanted = mirror_lines(db)
            missing, extra, first = mirror_difference(mirror, wanted)
            try:
                verify(db, mirror)
                agrees = True
            except (AuditError, sqlite3.Error, OSError, ValueError, KeyError, TypeError):
                agrees = False
            if agrees:
                print(f"mirror-repair: nothing to repair. The database's audit chain verifies ({count_of(checked, 'entry', 'entries')})"
                      " and the mirror agrees with it line for line.")
                return True
            differs = (f"{count_of(missing, 'entry', 'entries')} of the database {'has' if missing == 1 else 'have'} no matching"
                       f" line in the mirror, {count_of(extra, 'line')} of the mirror {'has' if extra == 1 else 'have'}"
                       " no entry in the database or cannot be read"
                       + (f" (first at entry {first})" if first is not None else ""))
            if not confirm:
                print(f"mirror-repair (dry run): the database's audit chain verifies ({count_of(checked, 'entry', 'entries')})."
                      f" The mirror differs: {differs}. Nothing was changed. To rebuild the mirror from the"
                      " database: ops.py mirror-repair --confirm (the portal is stopped for a moment).")
                return False
            # Built beside the mirror, verified, then put in its place.
            owner = mirror.lstat() if mirror.is_dir() and not mirror.is_symlink() else data.lstat()
            fresh = Path(tempfile.mkdtemp(prefix=".audit-rebuild-", dir=data))
            kept = staging / ("mirror-before-repair-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + secrets.token_hex(4))
            aside = data / (".audit-rebuild-old-" + secrets.token_hex(4))
            try:
                days = {}
                for day, _seq, line in wanted:
                    days.setdefault(day, []).append(line)
                for day, lines in days.items():
                    path = fresh / f"audit-{day}.jsonl"
                    with path.open("x", encoding="utf-8") as stream:
                        stream.write("".join(line + "\n" for line in lines))
                        stream.flush()
                        os.fsync(stream.fileno())
                    path.chmod(0o640)
                    os.chown(path, owner.st_uid, owner.st_gid)
                fresh.chmod(stat.S_IMODE(owner.st_mode) if mirror.is_dir() else 0o700)
                os.chown(fresh, owner.st_uid, owner.st_gid)
                if verify(db, fresh) != checked:
                    raise ValueError("rebuilt mirror does not verify")
                if mirror.is_symlink() or (mirror.exists() and not mirror.is_dir()):
                    raise ValueError("unsafe audit mirror path")
                if mirror.exists():
                    shutil.copytree(mirror, kept, symlinks=True)
                    kept.chmod(0o700)
                    os.rename(mirror, aside)
                try:
                    os.rename(fresh, mirror)
                except BaseException:
                    if aside.exists():
                        os.rename(aside, mirror)
                    raise
                remove_tree(aside)
            finally:
                if fresh.exists():
                    shutil.rmtree(fresh)
    print(f"mirror-repair: the audit mirror was rebuilt from the database: {count_of(checked, 'entry', 'entries')} in"
          f" {count_of(len(days), 'day file')}, and it verifies. Before: {differs}."
          + (f" The mirror that was replaced is kept at {kept}: it is the only copy of the lines the database"
             " does not have. Remove it when you no longer need it." if kept.exists() else "")
          + " Now run backup.sh: the next backup is the proof.")
    return True


# ------------------------------------------------------------ health probe
RUN_FAILURES = {
    "damaged_files": "some stored files are missing or damaged; the snapshot holds everything else",
    "not_verified": "the snapshot was written, but its stored files could not be checked",
    "mirror": "the audit mirror and the database do not agree, so no snapshot was written;"
              " `ops.py mirror-repair` says what differs",
    "chain": "the audit chain in the database does not verify, so no snapshot was written",
    "unswept": "the snapshot was written, but old unencrypted work files could not be removed; run `ops.py sweep`",
    "stopped": "it was stopped before it finished",
    "killed": "it was killed before it finished",
    "error": "it stopped on an error; see `journalctl -u balm-backup`",
}


def backup_status():
    """For the health probe: is there a recent snapshot, and how did the last
    backup run end? Reads only (two directories and one small file; no key, no
    database), prints one line a check, returns how many checks failed."""
    staging = pathvar("BALM_BACKUP_ROOT", "/var/backups/balm")
    target = pathvar("BACKUP_TARGET", "/var/backups/balm-store")
    limit = int(os.environ.get("BALM_BACKUP_MAX_AGE_HOURS", MAX_AGE_HOURS))
    if not 1 <= limit <= 24 * 60:
        raise ValueError("BALM_BACKUP_MAX_AGE_HOURS must be between 1 and 1440")
    now = datetime.now(timezone.utc)
    failed = 0

    def age_of(stamp, pattern):
        then = datetime.strptime(stamp, pattern).replace(tzinfo=timezone.utc)
        return max((now - then).total_seconds() / 3600, 0)

    def spoken(hours):
        return f"{round(hours * 60)} minutes" if hours < 1 else f"{hours:.0f} hours" if hours < 72 else f"{hours / 24:.0f} days"

    def bad(text):
        nonlocal failed
        failed += 1
        print("FAIL " + text)

    try:
        names = sorted(p.name for p in target.iterdir()
                       if SNAPSHOT.fullmatch(p.name) and p.is_dir() and not p.is_symlink()
                       and (p / "backup.enc").is_file() and (p / "manifest.json").is_file())
    except OSError:
        names = None
    if names is None:
        bad("the backup store cannot be read (BACKUP_TARGET): is it mounted?")
    elif not names:
        bad("there is no backup snapshot yet: run backup.sh")
    else:
        hours = age_of(names[-1][:16], "%Y%m%dT%H%M%SZ")
        if hours > limit:
            bad(f"the newest backup snapshot is {spoken(hours)} old (the limit is {limit} hours): backups have stopped")
        else:
            print(f"OK   the newest backup snapshot is {spoken(hours)} old")
    try:
        run = read_run(staging)
    except (ValueError, OSError):
        bad("the record of the last backup run cannot be read")
        return failed
    if run is None:
        print("OK   no backup run has left a record yet (the first one after this release will)")
    elif run["state"] == "ok":
        print(f"OK   the last backup run ended well ({run.get('finished', '?')})")
    elif run["state"] == "running":
        try:
            hours = age_of(str(run.get("started")), "%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            hours = RUN_MAX_HOURS + 1
        if hours > RUN_MAX_HOURS:
            bad(f"a backup that started at {run.get('started', '?')} never finished")
        else:
            print(f"OK   a backup is running (since {run.get('started', '?')})")
    else:
        words = RUN_FAILURES.get(run.get("reason"), RUN_FAILURES["error"])
        if run.get("reason") == "damaged_files" and isinstance(run.get("damaged"), dict):
            words = (f"{len(run['damaged'])} of {count_of(run.get('files', 0), 'stored file')}"
                     f" ({count_of(run.get('accounts', 0), 'account')}) are missing or damaged on disk; the snapshot"
                     f" holds everything else. Their ids are in {staging / STATUS}")
        bad(f"the last backup run failed ({run.get('finished', '?')}): {words}")
    return failed


def _stopped(signum, _frame):
    # Leave through the normal exits so every temporary folder is removed.
    raise SystemExit(128 + signum)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("backup")
    p = sub.add_parser("restore")
    p.add_argument("stamp")
    p.add_argument("--to")
    p.add_argument("--confirm", action="store_true")
    p.add_argument("--skip-live-deletions", action="store_true",
                   help="go on when the current database cannot be read for the accounts deleted since the last backup")
    damaged_help = ("restore everything else when the snapshot holds stored files that are damaged and that it"
                    " did not record as damaged; they are left out and listed")
    p.add_argument("--without-damaged-files", action="store_true", help=damaged_help)
    p = sub.add_parser("drill")
    p.add_argument("--stamp", default="latest")
    p.add_argument("--selftest", action="store_true")
    p.add_argument("--strict", action="store_true")
    p.add_argument("--without-damaged-files", action="store_true", help=damaged_help)
    p = sub.add_parser("sweep")
    p.add_argument("--expire-now", action="store_true",
                   help="also remove pre-restore data directories that are still inside their keep time")
    p = sub.add_parser("mirror-repair", help="say how the audit mirror differs from the database; with --confirm, rebuild it")
    p.add_argument("--confirm", action="store_true", help="rebuild the mirror (without this: a dry run)")
    sub.add_parser("backup-status", help="for the health probe: age of the newest snapshot, outcome of the last run")
    p = sub.add_parser("blob-check", help="(run by ops.py itself) verify every stored file under a data directory")
    p.add_argument("data")
    args = parser.parse_args()
    for name in ("SIGTERM", "SIGHUP"):
        signal.signal(getattr(signal, name), _stopped)
    try:
        if args.cmd == "backup":
            backup()
        elif args.cmd == "restore":
            restore(args.stamp, args.to, confirm=args.confirm, skip_live=args.skip_live_deletions,
                    without_damaged=args.without_damaged_files)
        elif args.cmd == "sweep":
            sweep(expire_now=args.expire_now)
        elif args.cmd == "mirror-repair":
            if not mirror_repair(confirm=args.confirm):
                parser.exit(1)  # a dry run that found a difference: said above
        elif args.cmd == "backup-status":
            if backup_status():
                parser.exit(1)
        elif args.cmd == "blob-check":
            _blob_check_child(args.data)
        elif drill(args):
            parser.exit(1, "DRILL NOT PASSED: stored files are missing from this snapshot\n")
    except BackupIncomplete as exc:
        parser.exit(1, f"BACKUP ENDED WITH ERRORS: {exc} (snapshot {exc.snapshot})\n")
    except (ValueError, KeyError, OSError, sqlite3.Error, tarfile.TarError, subprocess.SubprocessError, InvalidTag):
        if args.cmd == "backup-status":
            parser.exit(1, "FAIL the state of the backups could not be read\n")
        if args.cmd == "mirror-repair":
            parser.exit(1, "FATAL: mirror-repair did not finish; run it without --confirm to see where the mirror stands\n")
        parser.exit(1, "FATAL: operation failed verification; no unverified restore installed\n")


if __name__ == "__main__":
    main()