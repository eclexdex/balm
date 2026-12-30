"""Mutation kit for the case lane (CONTRACT §11, ERRATA E11).

12 mutants over the security-relevant guards (the drafted plan: ownership,
consent-store, consent-share, halted-guard, confirm-guard, closed-immutable,
blob-check, aad-binding, transition-table, release-audit + sheet-ownership
and release-freeze); each applied to a PRIVATE cp -R copy (never in place)
and killed by the lane's pytest suite.

8 more over the case runtime (2026-11-10): the two consents of the wording
pass, what the pass may send, the two halves of its guard (nothing new,
nothing lost), records added only when they are the person's own, a plan
approved only as shown, and a hand mark that stays the person's.

    .venv/bin/python tests/lanes/case/mutants.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.abspath(os.path.dirname(__file__))
ALPHA = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
VENV_PY = os.path.join(ALPHA, ".venv", "bin", "python")

# (name, relative file, unique old text, mutant text)
MUTANTS = [
    ("case-ownership-dropped",
     "balm/lanes/case/engine.py",
     'return self.con.execute(\n'
     '            "SELECT * FROM case_cases WHERE id=? AND user_id=?",\n'
     '            (case_id, self.uid)).fetchone()',
     'return self.con.execute(\n'
     '            "SELECT * FROM case_cases WHERE id=?",\n'
     '            (case_id,)).fetchone()',
     ),
    ("sheet-ownership-dropped",
     "balm/lanes/case/engine.py",
     'return self.con.execute(\n'
     '            "SELECT * FROM case_sheets WHERE id=? AND user_id=?",\n'
     '            (sheet_id, self.uid)).fetchone()',
     'return self.con.execute(\n'
     '            "SELECT * FROM case_sheets WHERE id=?",\n'
     '            (sheet_id,)).fetchone()',
     ),
    ("consent-store-dropped-create",
     "balm/lanes/case/routes.py",
     'def create_case(rc):\n'
     '    """POST /api/case/cases {title, condition?} — opens a case at step 1."""\n'
     '    rc.consent.require("store")',
     'def create_case(rc):\n'
     '    """POST /api/case/cases {title, condition?} — opens a case at step 1."""\n'
     '    if False:\n'
     '        rc.consent.require("store")',
     ),
    ("consent-share-dropped-release",
     "balm/lanes/case/routes.py",
     '    rc.consent.require("share_clinician")',
     '    if False:\n'
     '        rc.consent.require("share_clinician")',
     ),
    ("halted-guard-dropped",
     "balm/lanes/case/engine.py",
     'def check_mutable(case: dict) -> None:\n'
     '    """Steps, links, notes and sheet drafts refuse on halted/closed cases."""\n'
     '    if case["status"] not in MUTABLE_STATUSES:',
     'def check_mutable(case: dict) -> None:\n'
     '    """Steps, links, notes and sheet drafts refuse on halted/closed cases."""\n'
     '    if False and case["status"] not in MUTABLE_STATUSES:',
     ),
    ("confirm-guard-dropped",
     "balm/lanes/case/engine.py",
     'def check_confirm(v) -> None:\n'
     '    """D15: releasing a sheet is a deliberate human act. The client shows a\n'
     '    confirm screen and must send confirm=true — a bare POST is refused."""\n'
     '    if v is not True:',
     'def check_confirm(v) -> None:\n'
     '    """D15: releasing a sheet is a deliberate human act. The client shows a\n'
     '    confirm screen and must send confirm=true — a bare POST is refused."""\n'
     '    if False and v is not True:',
     ),
    ("closed-immutable-dropped",
     "balm/lanes/case/engine.py",
     'MUTABLE_STATUSES = ("active", "gate")',
     'MUTABLE_STATUSES = ("active", "gate", "halted", "closed")',
     ),
    ("blob-check-dropped",
     "balm/lanes/case/routes.py",
     '    blob_meta = None\n'
     '    if kind == "blob":',
     '    blob_meta = None\n'
     '    if False and kind == "blob":',
     ),
    ("aad-binding-dropped",
     "balm/lanes/case/engine.py",
     '    def _aad_note(self, note_id: str) -> str:\n'
     '        return f"case:note:{note_id}:{self.uid}"',
     '    def _aad_note(self, note_id: str) -> str:\n'
     '        return f"case:note:{self.uid}"',
     ),
    ("transition-table-opened",
     "balm/lanes/case/engine.py",
     '"closed": set(),                 # terminal',
     '"closed": {"active"},            # terminal',
     ),
    ("release-audit-dropped",
     "balm/lanes/case/routes.py",
     '    rc.audit("case.sheet_release", target_type="sheet", target_id=out["id"],',
     '    if False:\n'
     '        rc.audit("case.sheet_release", target_type="sheet", target_id=out["id"],',
     ),
    ("release-halt-guard-dropped",
     "balm/lanes/case/engine.py",
     '        case = self.get(row["case_id"])\n'
     '        if case["status"] == "halted":',
     '        case = self.get(row["case_id"])\n'
     '        if False and case["status"] == "halted":',
     ),
    # ---- the case runtime
    ("wording-consents-dropped",
     "balm/lanes/case/routes.py",
     '    for scope in ("store", "ai_processing", "swarm"):\n'
     '        rc.consent.require(scope)',
     '    for scope in ("store",):\n'
     '        rc.consent.require(scope)',
     ),
    ("wording-sends-any-line",
     "balm/lanes/case/sheet.py",
     '            if l.get("origin") == RECORD and not l.get("removed") and not l.get("edited")',
     '            if not l.get("removed") and not l.get("edited")',
     ),
    ("guard-lets-a-new-word-in",
     "balm/lanes/case/sheet.py",
     '        return f"a word that is not in the record ({w})"',
     '        continue',
     ),
    ("guard-lets-a-number-change",
     "balm/lanes/case/sheet.py",
     '        if n not in have_numbers:\n'
     '            return f"a number that is not in the record ({n})"',
     '        if False and n not in have_numbers:\n'
     '            return f"a number that is not in the record ({n})"',
     ),
    ("guard-lets-a-word-be-lost",
     "balm/lanes/case/sheet.py",
     '    lost = words_lost(text, original)\n'
     '    if lost:',
     '    lost = words_lost(text, original)\n'
     '    if False and lost:',
     ),
    ("records-add-not-checked",
     "balm/lanes/case/routes.py",
     '        missing = [r for r in wanted if r not in offered]',
     '        missing = []',
     ),
    ("plan-approved-unseen",
     "balm/lanes/case/routes.py",
     '        if refs != current:',
     '        if False and refs != current:',
     ),
    ("hand-mark-not-the-persons",
     "balm/lanes/case/runtime.py",
     '        status = MANUAL_STATUS.get(row.get("state"), NOT_STARTED) if manual else balm["status"]',
     '        status = balm["status"]',
     ),
]


def build_copy(dest):
    shutil.copytree(os.path.join(ALPHA, "balm"), os.path.join(dest, "balm"),
                    ignore=shutil.ignore_patterns("__pycache__"))
    os.makedirs(os.path.join(dest, "tests", "lanes"))
    shutil.copytree(HERE, os.path.join(dest, "tests", "lanes", "case"),
                    ignore=shutil.ignore_patterns("__pycache__"))
    with open(os.path.join(dest, "pytest.ini"), "w") as f:
        f.write("[pytest]\n")


def run_one(name, rel, old, new):
    tmp = tempfile.mkdtemp(prefix=f"mutant-{name}-",
                           dir=os.environ.get("TMPDIR"))
    try:
        build_copy(tmp)
        path = os.path.join(tmp, rel)
        with open(path, "r", encoding="utf-8") as f:
            src = f.read()
        if src.count(old) != 1:
            return name, "NOT-APPLIED", f"old text count {src.count(old)}"
        with open(path, "w", encoding="utf-8") as f:
            f.write(src.replace(old, new))
        r = subprocess.run(
            [VENV_PY, "-m", "pytest", os.path.join("tests", "lanes", "case"),
             "-q", "--no-header", "-p", "no:cacheprovider", "--rootdir", tmp],
            cwd=tmp, capture_output=True, text=True, timeout=600,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )
        killed = r.returncode != 0
        tail = (r.stdout.strip().splitlines() or [""])[-1]
        return name, "KILLED" if killed else "SURVIVED", tail[:100]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    results = []
    for name, rel, old, new in MUTANTS:
        sys.stdout.write(f"running mutant {name} ... ")
        sys.stdout.flush()
        results.append(run_one(name, rel, old, new))
        print(results[-1][1])
    print()
    ok = True
    for name, status, detail in results:
        print(f"{status:11} {name:34} {detail}")
        if status != "KILLED":
            ok = False
    print()
    print(f"{sum(1 for r in results if r[1] == 'KILLED')}/{len(results)} mutants killed")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
