#!/usr/bin/env python3
"""retention.py — BALM backup retention pruner (stdin -> stdout).

Reads backup snapshot filenames (one per line) named  db-YYYYMMDDTHHMMSSZ.enc
(any suffix after the stamp is ignored). Prints the filenames to DELETE so the
backup only keeps:
  - the newest BACKUP_KEEP_DAILY snapshots (default 7), plus
  - the newest snapshot of each of the last BACKUP_KEEP_WEEKLY weeks (4), plus
  - the newest snapshot of each of the last BACKUP_KEEP_MONTHLY months (6).
Usage: retention.py [--daily N] [--weekly N] [--monthly N] < list
"""
import argparse
import re
import sys
from datetime import datetime

STAMP_RE = re.compile(r"db-(\d{8}T\d{6}Z)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--daily", type=int, default=7)
    ap.add_argument("--weekly", type=int, default=4)
    ap.add_argument("--monthly", type=int, default=6)
    args = ap.parse_args()

    snaps = []
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        m = STAMP_RE.search(line)
        if not m:
            continue
        snaps.append((datetime.strptime(m.group(1), "%Y%m%dT%H%M%SZ"), line))
    snaps.sort(reverse=True)  # newest first

    keep = set()
    # newest N unconditionally
    for _, name in snaps[: args.daily]:
        keep.add(name)
    # newest per ISO week, last W distinct weeks
    weeks = []
    for dt, name in snaps:
        key = dt.isocalendar()[:2]
        if key not in [w[0] for w in weeks]:
            weeks.append((key, name))
    for _, name in weeks[: args.weekly]:
        keep.add(name)
    # newest per month, last M distinct months
    months = []
    for dt, name in snaps:
        key = (dt.year, dt.month)
        if key not in [m[0] for m in months]:
            months.append((key, name))
    for _, name in months[: args.monthly]:
        keep.add(name)

    for _, name in snaps:
        if name not in keep:
            print(name)


if __name__ == "__main__":
    main()
