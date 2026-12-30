"""Fail-closed pre-start validation. Reports no values, key material or URLs."""
import argparse
import ipaddress
import os
from pathlib import Path
import stat
import sys
from urllib.parse import urlsplit

from balm.core.config import ConfigError, Settings


def validate(backup=False):
    settings = Settings.from_env()
    if settings.env != "prod" or not ipaddress.ip_address(settings.bind_host).is_loopback or settings.bind_port != 8700:
        raise ConfigError("production kit requires prod and loopback port 8700")
    origin = urlsplit(settings.public_origin)
    if (origin.scheme != "https" or not origin.hostname or origin.username or origin.password
            or origin.path not in ("", "/") or origin.query or origin.fragment):
        raise ConfigError("invalid public origin")
    if Path(settings.master_key_file).is_symlink():
        raise ConfigError("master key symlink refused")
    if settings.anchor_mode != "prepare":
        # This release intentionally has no implicit authenticated live poster.
        raise ConfigError("live anchor transport requires separate parent implementation/review")
    if backup:
        key = Path(os.environ.get("BALM_BACKUP_KEY_FILE", "/etc/balm/backup.key"))
        info = key.lstat()
        if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) not in (0o400, 0o600) or info.st_size != 32:
            raise ConfigError("unsafe backup key")
        if key.resolve() == Path(settings.master_key_file).resolve() or os.path.samefile(key, settings.master_key_file):
            raise ConfigError("backup and master key must be separate files")
        if os.geteuid() == 0 and info.st_uid != 0:
            raise ConfigError("backup key must be root-owned")
    return settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--portal", action="store_true")
    parser.add_argument("--backup", action="store_true")
    args = parser.parse_args()
    try:
        validate(args.backup)
    except (ConfigError, OSError, ValueError):
        print("configuration/key validation failed; no services started", file=sys.stderr)
        return 1
    print("configuration/key metadata validated")
    return 0


if __name__ == "__main__":
    sys.exit(main())
