"""Mutation kit for the timeline lane (CONTRACT §11).

Every mutant is a security-relevant guard; each is applied to a PRIVATE
copy of the tree (never in place) and must be killed by the lane's pytest
selection. Run:

    .venv/bin/python tests/lanes/timeline/mutants.py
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
    ("identity-override",
     "balm/lanes/timeline/routes.py",
     "uid = rc.user.id",
     "uid = rc.query.get(\"user_id\") or rc.user.id",
     ),
    ("cursor-validation-dropped",
     "balm/lanes/timeline/routes.py",
     "if rc.query.get(\"cursor\") is not None:",
     "if False:",
     ),
    ("export-audit-dropped",
     "balm/lanes/timeline/routes.py",
     "rc.audit(\n        \"timeline.export\",",
     "if False:\n        rc.audit(\n        \"timeline.export\",",
     ),
    ("csv-injection-guard-dropped",
     "balm/lanes/timeline/engine.py",
     "if v.startswith(_CSV_DANGER):",
     "if False:",
     ),
    ("limit-cap-dropped",
     "balm/lanes/timeline/engine.py",
     "if n < LIMIT_MIN or n > LIMIT_MAX:",
     "if False:",
     ),
    ("since-bound-dropped",
     "balm/lanes/timeline/engine.py",
     "if lo is not None and ts < lo:",
     "if False and lo is not None and ts < lo:",
     ),
    ("search-filter-dropped",
     "balm/lanes/timeline/engine.py",
     "if needle and needle not in str(e.get(\"title\", \"\")).lower():",
     "if False and needle and needle not in str(e.get(\"title\", \"\")).lower():",
     ),
]


def build_copy(dest):
    shutil.copytree(os.path.join(ALPHA, "balm"), os.path.join(dest, "balm"),
                    ignore=shutil.ignore_patterns("__pycache__"))
    os.makedirs(os.path.join(dest, "tests", "lanes"))
    shutil.copytree(HERE, os.path.join(dest, "tests", "lanes", "timeline"),
                    ignore=shutil.ignore_patterns("__pycache__"))
    with open(os.path.join(dest, "pytest.ini"), "w") as f:
        f.write("[pytest]\n")


def run_one(name, rel, old, new):
    tmp = tempfile.mkdtemp(prefix=f"mutant-{name}-", dir=os.environ.get("TMPDIR"))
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
            [VENV_PY, "-m", "pytest", os.path.join("tests", "lanes", "timeline"),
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
        print(f"{status:11} {name:26} {detail}")
        if status != "KILLED":
            ok = False
    print()
    print(f"{sum(1 for r in results if r[1] == 'KILLED')}/{len(results)} mutants killed")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
