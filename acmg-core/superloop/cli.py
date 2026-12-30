"""CLI for the BALM super-loop.

    python -m superloop run <case.json> [--live] [--specs roles.json]
                                        [--out result.json] [--report dossier.txt]
                                        [--json-only] [--oneline]

Runs ANY medical case through the 8 phases (P1 Intake -> P8 Synthesis) over the shared
`case` blackboard and prints the GATED DOSSIER: the verification verdict, the human-gate
assignment, the gated recommendation, and the provenance hash.

MOCK (default) runs fully offline; --live formats each role's prompt and calls the local
LiteLLM stack. Specs default to superloop/roles.json (the full set) if present, else the
bundled superloop/demo_roles.json.

Exit codes (so the CLI is scriptable / CI-gateable):
    0  loop completed, provenance intact
    2  loop HALTED by a gate (e.g. confident_wrong>0, refused consent) — by design
    3  provenance chain BROKEN (tamper / corruption) — never trust the output
    4  bad input (missing/invalid case file)
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .engine import SuperLoop, load_specs
from . import report as report_mod

HERE = Path(__file__).resolve().parent


def _default_specs() -> Path:
    full = HERE / "roles.json"
    return full if full.exists() else HERE / "demo_roles.json"


def _exit_code(r: dict) -> int:
    if not r.get("provenance_ok", True):
        return 3
    if r.get("halted"):
        return 2
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="superloop")
    sub = ap.add_subparsers(dest="cmd", required=True)

    run = sub.add_parser("run", help="run a case through the 8-phase loop")
    run.add_argument("case", help="path to case.json")
    run.add_argument("--live", action="store_true", help="use the LLM stack (default: mock)")
    run.add_argument("--specs", default=None, help="path to role specs JSON")
    run.add_argument("--out", default=None, help="write full result JSON here")
    run.add_argument("--report", default=None, help="write the human-readable dossier .txt here")
    run.add_argument("--json-only", action="store_true",
                     help="print only the result JSON to stdout (suppress the dossier)")
    run.add_argument("--oneline", action="store_true",
                     help="print a single status line instead of the full dossier")

    info = sub.add_parser("specs", help="summarize the loaded role specs")
    info.add_argument("--specs", default=None)

    args = ap.parse_args(argv)
    specs_path = Path(args.specs) if args.specs else _default_specs()
    specs = load_specs(str(specs_path))

    if args.cmd == "specs":
        by_phase: dict[str, list[str]] = {}
        for s in specs:
            by_phase.setdefault(s.tag, []).append(s.name)
        print(f"{len(specs)} roles from {specs_path.name}")
        for tag in sorted(by_phase):
            print(f"  {tag}: {len(by_phase[tag])} — {', '.join(by_phase[tag])}")
        return 0

    case_path = Path(args.case)
    if not case_path.exists():
        print(f"[superloop] case file not found: {case_path}", file=sys.stderr)
        return 4
    try:
        case = json.loads(case_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        print(f"[superloop] could not read case JSON: {e}", file=sys.stderr)
        return 4

    mode = "live" if args.live else "mock"
    print(f"[superloop] {len(specs)} roles from {specs_path.name}; mode={mode}", file=sys.stderr)
    result = SuperLoop(specs, mode=mode).run(case)

    # stdout: dossier (default) | oneline | raw JSON
    if args.json_only:
        print(json.dumps(result, indent=2, default=str))
    elif args.oneline:
        print(report_mod.render_oneline(result))
    else:
        print(report_mod.render(result, case))

    if args.out:
        Path(args.out).write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
        print(f"[superloop] full result JSON -> {args.out}", file=sys.stderr)
    if args.report:
        Path(args.report).write_text(report_mod.render(result, case), encoding="utf-8")
        print(f"[superloop] dossier -> {args.report}", file=sys.stderr)

    return _exit_code(result)
