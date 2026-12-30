#!/usr/bin/env python3
"""check_env_example.py — balm.env.example app surface == `balm.core.cli print-env`.

ERRATA E9: the uncommented vars of deploy/balm.env.example above the
"Deploy-kit-only knobs" marker must equal what
`python -m balm.core.cli print-env` reports — same names, SAME ORDER.
This script diffs the two lists; preflight.sh runs it as probe section 0.

  python deploy/check_env_example.py [--python /opt/balm/current/.venv/bin/python]
                                     [--example PATH]

Also fails if any uncommented assignment appears BELOW the marker (deploy
knobs must stay commented there — their defaults live in lib/kit-defaults.sh).
Exit 0 = match, 1 = drift (details printed).
"""
import argparse
import os
import re
import subprocess
import sys

MARKER = "# ---- Deploy-kit-only knobs"
NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def print_env_names(python: str) -> list[str]:
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    current = os.environ.get("DESTDIR", "") + os.environ.get("BALM_CURRENT", "/opt/balm/current")
    if os.path.isfile(os.path.join(current, "balm", "core", "cli.py")):
        root = current
    r = subprocess.run([python, "-m", "balm.core.cli", "print-env"],
                       cwd=root, capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(f"FATAL: `print-env` failed rc={r.returncode}: "
                 f"{(r.stderr or r.stdout).strip()[:300]}")
    names = []
    for line in r.stdout.splitlines():
        line = line.strip()
        if not line or "=" not in line:
            continue
        names.append(line.split("=", 1)[0])
    if not names:
        sys.exit("FATAL: print-env produced no NAME= lines")
    return names


def example_names(path: str):
    """Uncommented assignment names above the marker, and any below it."""
    app, below, seen_marker = [], [], False
    with open(path, encoding="utf-8") as f:
        for lineno, raw in enumerate(f, 1):
            stripped = raw.strip()
            if stripped.startswith(MARKER):
                seen_marker = True
                continue
            if not stripped or stripped.startswith("#"):
                continue
            if NAME_RE.match(stripped):
                name = stripped.split("=", 1)[0]
                (below if seen_marker else app).append((lineno, name))
    return app, below


def main() -> int:
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser()
    ap.add_argument("--python", default=sys.executable,
                    help="python that can import balm.core (default: this interpreter)")
    ap.add_argument("--example", default=os.path.join(here, "balm.env.example"))
    args = ap.parse_args()

    want = print_env_names(args.python)
    app, below = example_names(args.example)
    got = [name for _, name in app]
    problems = []

    if below:
        loc = ", ".join(f"{n} (line {l})" for l, n in below)
        problems.append(f"uncommented deploy-kit vars BELOW the marker: {loc} "
                        "(keep them commented; defaults live in lib/kit-defaults.sh)")
    for name in set(got):
        if got.count(name) > 1:
            problems.append(f"{name} assigned more than once above the marker")
    missing = [n for n in want if n not in got]
    extra = [n for n in got if n not in want]
    if missing:
        problems.append(f"missing from example: {missing}")
    if extra:
        problems.append(f"extra in example (not read by the app): {extra}")
    if not missing and not extra and got != want:
        first = next(i for i, (a, b) in enumerate(zip(want, got)) if a != b)
        problems.append(f"order drift: print-env[{first}]={want[first]} "
                        f"but example[{first}]={got[first]}")

    if problems:
        print("FAIL balm.env.example drifted from print-env:")
        for p in problems:
            print(f"  - {p}")
        return 1
    print(f"PASS balm.env.example app vars == print-env "
          f"({len(got)} names, same order)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
