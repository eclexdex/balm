#!/usr/bin/env python3
"""Validate kit-only settings and render templates without shell/sed injection."""
import argparse
import ipaddress
import os
from pathlib import Path
import re
import sys


def validate():
    domain = os.environ["BALM_DOMAIN"]
    if len(domain) > 253 or not all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label) for label in domain.split(".")):
        raise ValueError("invalid domain")
    for name in ("LAN_CIDR", "TAILNET_CIDR"):
        if ipaddress.ip_network(os.environ[name], strict=True).prefixlen == 0:
            raise ValueError("unrestricted SSH range")
    for name in ("BACKUP_TARGET", "BALM_BACKUP_ROOT"):
        path = Path(os.environ[name])
        if not path.is_absolute() or ".." in path.parts:
            raise ValueError("absolute local/mounted backup paths required")
    fixed = {"BALM_DATA_DIR": "/var/lib/balm", "BALM_RELEASES_DIR": "/opt/balm/releases", "BALM_CURRENT": "/opt/balm/current",
             "BALM_ETC_DIR": "/etc/balm", "BALM_BIND_HOST": "127.0.0.1", "BALM_BIND_PORT": "8700"}
    if any(os.environ.get(name) != value for name, value in fixed.items()):
        raise ValueError("layout/bind differs from static systemd/nginx contract; review drop-ins first")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--render", nargs=2, metavar=("TEMPLATE", "DESTINATION"))
    args = parser.parse_args()
    try:
        validate()
        if args.render:
            source, destination = map(Path, args.render)
            text = source.read_text()
            for name in ("BALM_DOMAIN", "LAN_CIDR", "TAILNET_CIDR"):
                text = text.replace("@" + name + "@", os.environ[name])
            if re.search(r"@[A-Z_]+@", text):
                raise ValueError("unresolved template placeholder")
            destination.write_text(text)
    except (ValueError, KeyError, OSError):
        parser.exit(1, "FATAL: invalid kit configuration; no values logged\n")


if __name__ == "__main__":
    main()
