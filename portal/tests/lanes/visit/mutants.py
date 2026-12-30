"""Mutation kit for the visit lane (CONTRACT §11, E11).

10 mutants over the security/consent/ownership/shred guards; each applied
to a PRIVATE cp -R copy (never in place) and killed by the lane's pytest
suite.

    .venv/bin/python tests/lanes/visit/mutants.py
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
     "balm/lanes/visit/routes.py",
     "def _store(rc) -> engine.Store:\n    return engine.Store(rc.user.id, rc.db, rc.ukey)",
     "def _store(rc) -> engine.Store:\n    return engine.Store(rc.query.get(\"user_id\") or rc.user.id, rc.db, rc.ukey)",
     ),
    ("visit-ownership-dropped",
     "balm/lanes/visit/engine.py",
     '"SELECT * FROM visit_visits WHERE id=? AND user_id=?",',
     '"SELECT * FROM visit_visits WHERE id=?",',
     ),
    ("followup-ownership-dropped",
     "balm/lanes/visit/engine.py",
     '"SELECT * FROM visit_followups WHERE id=? AND user_id=?",',
     '"SELECT * FROM visit_followups WHERE id=?",',
     ),
    ("attachment-row-ownership-dropped",
     "balm/lanes/visit/engine.py",
     '" JOIN visit_visits v ON v.id=a.visit_id AND v.user_id=?"\n            " WHERE a.id=? AND a.visit_id=? AND a.user_id=?",',
     '" JOIN visit_visits v ON v.id=a.visit_id"\n            " WHERE a.id=? AND a.visit_id=?",',
     ),
    ("consent-store-dropped-create",
     "balm/lanes/visit/routes.py",
     '    rc.consent.require("store")\n    try:\n        visit = _store(rc).create(rc.json())',
     '    if False:\n        rc.consent.require("store")\n    try:\n        visit = _store(rc).create(rc.json())',
     ),
    ("consent-store-dropped-upload",
     "balm/lanes/visit/routes.py",
     '    rc.consent.require("store")\n    store = _store(rc)\n    visit = _visit_or_404(store.get, rc.path["visit_id"])\n    files = rc.files()',
     '    if False:\n        rc.consent.require("store")\n    store = _store(rc)\n    visit = _visit_or_404(store.get, rc.path["visit_id"])\n    files = rc.files()',
     ),
    ("shred-dropped-on-delete-visit",
     "balm/lanes/visit/routes.py",
     "    shredded = sum(1 for b in info[\"blob_ids\"] if _shred(rc, b))",
     "    shredded = 0\n    for b in []:\n        _shred(rc, b)",
     ),
    ("timeline-followup-emit-dropped",
     "balm/lanes/visit/routes.py",
     "    rc.timeline.emit(\n        rc.user.id, card=\"visit\", kind=\"followup\",",
     "    if False:\n        rc.timeline.emit(\n        rc.user.id, card=\"visit\", kind=\"followup\",",
     ),
    ("date-validation-dropped",
     "balm/lanes/visit/engine.py",
     'if not isinstance(v, str) or not DATE_RE.fullmatch(v.strip()):',
     "if False:",
     ),
    ("attachment-cap-dropped",
     "balm/lanes/visit/engine.py",
     "        if have + len(blob_ids) > ATTACH_MAX_PER_VISIT:",
     "        if False:",
     ),
    ("delete-audit-dropped",
     "balm/lanes/visit/routes.py",
     '    rc.audit("visit.delete", target_type="visit", target_id=info["id"],',
     '    if False:\n        rc.audit("visit.delete", target_type="visit", target_id=info["id"],',
     ),
]


def build_copy(dest):
    shutil.copytree(os.path.join(ALPHA, "balm"), os.path.join(dest, "balm"),
                    ignore=shutil.ignore_patterns("__pycache__"))
    os.makedirs(os.path.join(dest, "tests", "lanes"))
    shutil.copytree(HERE, os.path.join(dest, "tests", "lanes", "visit"),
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
            [VENV_PY, "-m", "pytest", os.path.join("tests", "lanes", "visit"),
             "-q", "--no-header", "-p", "no:cacheprovider", "--rootdir", tmp],
            cwd=tmp, capture_output=True, text=True, timeout=900,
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
