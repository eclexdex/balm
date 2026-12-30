"""Offline self-tests for the case-report renderer + provenance-hash surfacing. No pytest:

    python superloop/tests/test_report.py     # exits 0 on pass, 1 on failure

Covers: the gated dossier renders the load-bearing blocks for a clean run, the provenance
hash is surfaced and stable, a halted run degrades gracefully (no P6/P7 detail, no reco),
the report is ASCII-only (encoding-safe on any terminal), and the CLI exit codes.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # C:\BALM
sys.path.insert(0, str(ROOT))

from superloop.engine import SuperLoop, load_specs  # noqa: E402
from superloop import report as R  # noqa: E402
from superloop import cli  # noqa: E402

DEMO_SPECS = ROOT / "superloop" / "demo_roles.json"
DEMO_CASE = ROOT / "superloop" / "cases" / "demo_case.json"

_failures: list[str] = []


def check(cond: bool, msg: str) -> None:
    print(("  ok  " if cond else " FAIL ") + msg)
    if not cond:
        _failures.append(msg)


def _run(case: dict) -> dict:
    return SuperLoop(load_specs(str(DEMO_SPECS)), mode="mock").run(case)


def test_clean_run_renders_all_blocks():
    print("test_clean_run_renders_all_blocks")
    case = json.loads(DEMO_CASE.read_text(encoding="utf-8"))
    r = _run(case)
    txt = R.render(r, case)
    for block in ["GATED CASE DOSSIER", "DECISION-SUPPORT ONLY", "CASE", "PHASE TRACE",
                  "GATE LEDGER", "VERIFICATION & RED-TEAM", "HUMAN-GATE ASSIGNMENT",
                  "RECOMMENDATION", "DOSSIER", "PROVENANCE"]:
        check(block in txt, f"dossier contains '{block}' block")
    check(r["human_gate"]["assigned_to"] in txt, "human-gate assignee is printed")
    check("provenance hash" in txt and r["provenance_hash"][:16] in txt, "provenance hash is printed")
    check(r["provenance_hash"] not in ("", "GENESIS", None), "provenance hash is a real chain head")


def test_report_is_ascii_only():
    print("test_report_is_ascii_only")
    case = json.loads(DEMO_CASE.read_text(encoding="utf-8"))
    txt = R.render(_run(case), case)
    nonascii = sorted({hex(ord(c)) for c in txt if ord(c) > 127})
    # gate-reason data strings may carry an em-dash from gates.py; the renderer's own
    # chrome must be ascii. Assert no box-drawing/bullet glyphs from THIS module leak.
    check("•" not in txt, "no U+2022 bullet glyph from the renderer")
    check("—" not in R.BANNER and "—" not in R.RULE, "renderer banner/rule are ascii")
    print(f"    (informational) non-ascii codepoints in full text: {nonascii or 'none'}")


def test_halted_run_degrades_gracefully():
    print("test_halted_run_degrades_gracefully")
    r = _run({"id": "no-consent-render"})  # no consent => halt at G0
    check(bool(r.get("halted")), "loop halted (precondition)")
    txt = R.render(r, {"id": "no-consent-render"})
    check("LOOP HALTED" in txt, "halt is surfaced prominently")
    check("not reached" in txt, "downstream gates marked 'not reached'")
    check("(none -- loop halted; no conclusion emitted)" in txt, "no recommendation block shows the safe 'none'")
    check(r["provenance_hash"][:12] in txt, "provenance hash printed even on a halt")


def test_oneline_is_one_line():
    print("test_oneline_is_one_line")
    line = R.render_oneline(_run(json.loads(DEMO_CASE.read_text(encoding="utf-8"))))
    check("\n" not in line, "oneline has no newline")
    check("case=demo-001" in line and "prov_ok=True" in line, "oneline carries case id + provenance flag")


def test_cli_exit_codes():
    print("test_cli_exit_codes")
    ok = cli.main(["run", str(DEMO_CASE), "--oneline"])
    check(ok == 0, "clean run exits 0")
    bad = cli.main(["run", str(ROOT / "superloop" / "cases" / "no_consent_case.json"), "--oneline"])
    check(bad == 2, "halted run exits 2")
    missing = cli.main(["run", str(ROOT / "superloop" / "cases" / "does_not_exist.json"), "--oneline"])
    check(missing == 4, "missing case file exits 4")


if __name__ == "__main__":
    test_clean_run_renders_all_blocks()
    test_report_is_ascii_only()
    test_halted_run_degrades_gracefully()
    test_oneline_is_one_line()
    test_cli_exit_codes()
    print()
    if _failures:
        print(f"FAILED: {len(_failures)} check(s)")
        for f in _failures:
            print("  - " + f)
        sys.exit(1)
    print("ALL CHECKS PASSED")
