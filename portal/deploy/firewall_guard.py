#!/usr/bin/env python3
"""Validate a dedicated-host firewall plan BEFORE any firewall mutation."""
import argparse
import ipaddress
import os
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--console", action="store_true")
    args = parser.parse_args()
    try:
        ranges = [ipaddress.ip_network(os.environ[name], strict=True) for name in ("LAN_CIDR", "TAILNET_CIDR")]
        if any(r.prefixlen == 0 for r in ranges):
            raise ValueError("unrestricted SSH range")
        source = (os.environ.get("SSH_CLIENT") or os.environ.get("SSH_CONNECTION") or "").split()
        if source:
            address = ipaddress.ip_address(source[0])
            if not any(address in r for r in ranges):
                raise ValueError("SSH source is outside allowed ranges")
        elif not args.console:
            raise ValueError("explicit --console required when SSH source is absent")
    except (ValueError, KeyError):
        print("firewall lockout guard failed; NO rules changed", file=sys.stderr)
        return 1
    print("firewall source/ranges validated")
    return 0


if __name__ == "__main__":
    sys.exit(main())
