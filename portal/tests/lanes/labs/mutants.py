"""Mutation kit for the labs lane (CONTRACT §11).

Each mutant is a single textual change to a SECURITY-RELEVANT guard in the
lane, applied to a private cp -R copy of the workspace (never in place). A
mutant is KILLED when the named killer tests FAIL on the mutated copy. Run:

    .venv/bin/python tests/lanes/labs/mutants.py
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
PY = ROOT / ".venv" / "bin" / "python"

# (name, relative file, old, new, pytest args)
MUTANTS = [
    ("store_ownership_dropped",
     "balm/lanes/labs/engine/store.py",
     '"SELECT * FROM labs_reports WHERE id=? AND user_id=?"',
     '"SELECT * FROM labs_reports WHERE id=?"',
     ["tests/lanes/labs/test_labs_api.py", "-k", "isolation", "-q"]),
    ("upload_store_consent_dropped",
     "balm/lanes/labs/routes.py",
     'def h_upload(rc):\n    rc.consent.require("store")',
     "def h_upload(rc):\n    pass",
     ["tests/lanes/labs/test_labs_api.py", "-k", "store_consent", "-q"]),
    ("image_ai_consent_dropped",
     "balm/lanes/labs/routes.py",
     '        if mime in ("image/png", "image/jpeg") or name.lower().endswith(\n'
     '                (".png", ".jpg", ".jpeg")):\n'
     '            rc.consent.require("ai_processing")  # no non-AI path for images',
     "        pass",
     ["tests/lanes/labs/test_labs_api.py", "-k", "image_upload_requires_ai_consent",
      "-q"]),
    ("single_voter_auto_accepted",
     "balm/lanes/labs/engine/agree.py",
     '                reasons = ["single_voter", "model_only"]\n'
     "                conf = min(p.match_conf, CONFIRM_AT - 0.01)\n"
     "                if conf < CONFIRM_AT:\n"
     '                    reasons.append("low_confidence")',
     "                reasons = []\n                conf = 1.0",
     ["tests/lanes/labs/test_labs_agree.py", "-k",
      "model_only or single_voter", "-q"]),
    ("range_high_boundary_inclusive",
     "balm/lanes/labs/engine/normalize.py",
     "    if high is not None and num > high:\n        return \"H\", False",
     "    if high is not None and num >= high:\n        return \"H\", False",
     ["tests/lanes/labs/test_labs_normalize.py", "-k",
      "at_high_bound or just_above", "-q"]),
    ("critical_boundary_inclusive",
     "balm/lanes/labs/engine/normalize.py",
     '    if ch is not None and num > ch:\n        return "HH", True',
     '    if ch is not None and num >= ch:\n        return "HH", True',
     ["tests/lanes/labs/test_labs_normalize.py", "-k",
      "critical_bound", "-q"]),
    ("fhir_original_note_dropped",
     "balm/lanes/labs/engine/fhir.py",
     '        notes.append({"text": (f"corrected; originally '
     '{fact.original.get(\'value_raw\',\'\')}"',
     '        notes.append({"text": ("corrected"',
     ["tests/lanes/labs/test_labs_fhir.py", "-k",
      "correction_provenance", "-q"]),
    ("degraded_image_hidden",
     "balm/lanes/labs/engine/pipeline.py",
     '            store.set_report_status(con, ctx.ukey, user_id, report_id,'
     ' "needs_review",\n'
     '                                    {"error": "ai_unavailable",',
     '            store.set_report_status(con, ctx.ukey, user_id, report_id,'
     ' "done",\n'
     '                                    {"error": None,',
     ["tests/lanes/labs/test_labs_api.py", "-k", "image_ai_down", "-q"]),
    ("unit_missing_gate_dropped",
     "balm/lanes/labs/engine/normalize.py",
     '    if p.unit_ucum is None and entry is not None and entry.units and '
     'not entry.unitless \\\n'
     '            and p.value_kind == "number" and "unit_missing" not in '
     'f.confirm_reasons:\n'
     '        f.needs_confirm = True\n'
     '        f.confirm_reasons.append("unit_missing")',
     '    pass',
     ["tests/lanes/labs/test_labs_agree.py", "-k", "unit_missing", "-q"]),
    # ---- bug scan 2026-11-22: S3, S4, S10
    ("correction_hands_back_the_old_flag",
     "balm/lanes/labs/routes.py",
     'flag_raw=body.get("flag") or fact.flag_printed,',
     'flag_raw=body.get("flag") or fact.flag,',
     ["tests/lanes/labs/test_labs_units_flags.py", "-k",
      "worked_out_again or kept_apart or judges_it_as_entering", "-q"]),
    ("correction_may_change_the_test",
     "balm/lanes/labs/routes.py",
     "        if kept is not None and (p.entry is None or p.entry.group != kept.group):",
     "        if False:",
     ["tests/lanes/labs/test_labs_units_flags.py", "-k", "never_moves_a_result", "-q"]),
    ("table_range_for_a_value_without_its_unit",
     "balm/lanes/labs/engine/normalize.py",
     "        elif in_table is not None:\n            low, high, source = table",
     "        elif True:\n            in_table = in_table if in_table is not None else number\n"
     "            low, high, source = table",
     ["tests/lanes/labs/test_labs_units_flags.py", "-k",
      "without_a_usable_unit or another_unit", "-q"]),
    ("critical_bound_for_a_value_without_its_unit",
     "balm/lanes/labs/engine/normalize.py",
     "    if numeric and in_table is not None and crit != (None, None):\n"
     "        # critical bounds are in the canonical unit: only a number in it is held against them\n"
     "        cf, critical = flag_for_number(in_table, None, None, crit)",
     "    if numeric and crit != (None, None):\n"
     "        cf, critical = flag_for_number(in_table if in_table is not None else number, None, None, crit)",
     ["tests/lanes/labs/test_labs_units_flags.py", "-k",
      "without_a_usable_unit or another_unit or whatever_it_is", "-q"]),
    ("printed_range_left_unconverted",
     "balm/lanes/labs/engine/normalize.py",
     "            if numeric and converted:\n"
     "                # listed beside the converted value, so converted the same way",
     "            if False:\n"
     "                # listed beside the converted value, so converted the same way",
     ["tests/lanes/labs/test_labs_units_flags.py", "-k", "si_units or another_unit", "-q"]),
    ("no_range_counted_as_in_range",
     "balm/lanes/labs/engine/store.py",
     "    in_range = sum(1 for s in latest if not s.fact.flag and s.fact.compared == COMPARED_RANGE)",
     "    in_range = sum(1 for s in latest if not s.fact.flag)",
     ["tests/lanes/labs/test_labs_units_flags.py", "-k", "not_compared", "-q"]),
    ("stored_values_not_judged_again",
     "balm/lanes/labs/engine/store.py",
     "    settle_stored(f)\n",
     "    pass\n",
     ["tests/lanes/labs/test_labs_units_flags.py", "-k", "stored_before", "-q"]),
    ("pdf_read_outside_the_lock",
     "balm/lanes/labs/engine/pdf_text.py",
     "    with PDFIUM_LOCK:\n",
     "    if True:\n",
     ["tests/lanes/labs/test_labs_pdf_lock.py", "-k",
      "outside_the_lock or lock_held", "-q"]),
]


def run_mutant(name: str, rel: str, old: str, new: str, pytest_args: list) -> tuple:
    work = Path(tempfile.mkdtemp(prefix=f"labs-mut-{name}-"))
    try:
        for item in ("balm", "tests", "pyproject.toml"):
            src = ROOT / item
            dst = work / item
            if src.is_dir():
                shutil.copytree(src, dst)
            else:
                shutil.copy2(src, dst)
        target = work / rel
        text = target.read_text()
        if old not in text:
            return name, "NOT_APPLIED", "anchor text missing"
        target.write_text(text.replace(old, new, 1))
        r = subprocess.run(
            [str(PY), "-m", "pytest", *pytest_args],
            cwd=work, capture_output=True, text=True, timeout=300,
            env={"PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1",
                 "TMPDIR": str(work / "tmp")},
        )
        killed = r.returncode != 0
        tail = (r.stdout or r.stderr).strip().splitlines()
        detail = next((ln for ln in reversed(tail) if "passed" in ln or "failed" in ln
                       or "error" in ln.lower()), "")
        return name, "KILLED" if killed else "SURVIVED", detail
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    results = []
    for name, rel, old, new, args in MUTANTS:
        sys.stdout.write(f"mutant {name} ... ")
        sys.stdout.flush()
        res = run_mutant(name, rel, old, new, args)
        print(res[1], res[2])
        results.append(res)
    killed = sum(1 for r in results if r[1] == "KILLED")
    print(f"\n{killed}/{len(results)} mutants killed")
    return 0 if killed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
