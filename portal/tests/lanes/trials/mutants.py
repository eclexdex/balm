"""Mutation kit for the trials lane (CONTRACT §11, E11).

13 mutants over the security/consent/ownership/honesty guards; each applied
to a PRIVATE cp -R copy (never in place) and killed by the lane's pytest
suite.

    .venv/bin/python tests/lanes/trials/mutants.py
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
     "balm/lanes/trials/routes.py",
     "def _saved(rc) -> engine.SavedStore:\n    return engine.SavedStore(rc.user.id, rc.db, rc.ukey)",
     "def _saved(rc) -> engine.SavedStore:\n    return engine.SavedStore(rc.query.get(\"user_id\") or rc.user.id, rc.db, rc.ukey)",
     ),
    ("saved-ownership-dropped",
     "balm/lanes/trials/engine.py",
     '"SELECT * FROM trials_saved WHERE id=? AND user_id=?",',
     '"SELECT * FROM trials_saved WHERE id=?",',
     ),
    ("case-ownership-dropped",
     "balm/lanes/trials/engine.py",
     '"SELECT * FROM trials_case_links WHERE id=? AND user_id=?",',
     '"SELECT * FROM trials_case_links WHERE id=?",',
     ),
    ("consent-store-dropped",
     "balm/lanes/trials/routes.py",
     'def save(rc):\n    """POST /api/trials/saved {nct_id, note?} — save to my list."""\n    rc.consent.require("store")',
     'def save(rc):\n    """POST /api/trials/saved {nct_id, note?} — save to my list."""\n    if False:\n        rc.consent.require("store")',
     ),
    ("consent-ai-dropped",
     "balm/lanes/trials/routes.py",
     '    rc.consent.require("ai_processing")\n    body = rc.json()',
     '    if False:\n        rc.consent.require("ai_processing")\n    body = rc.json()',
     ),
    ("timeline-emit-dropped",
     "balm/lanes/trials/routes.py",
     '    rc.timeline.emit(\n        rc.user.id, card="trials", kind="saved", occurred_at=_now(),',
     '    if False:\n        rc.timeline.emit(\n        rc.user.id, card="trials", kind="saved", occurred_at=_now(),',
     ),
    ("nct-validation-dropped",
     "balm/lanes/trials/engine.py",
     "    if not NCT_RE.fullmatch(n):",
     "    if False:",
     ),
    ("aad-bind-dropped",
     "balm/lanes/trials/engine.py",
     '    def _aad(self, sid: str) -> str:\n        return f"trials_saved:{sid}:{self.uid}"',
     '    def _aad(self, sid: str) -> str:\n        return "trials_saved"',
     ),
    ("ingest-audit-dropped",
     "balm/lanes/trials/routes.py",
     '    rc.audit("trials.ingest", target_type="catalog",',
     '    if False:\n        rc.audit("trials.ingest", target_type="catalog",',
     ),
    ("seal-dropped-plaintext",
     "balm/lanes/trials/engine.py",
     '        blob = self.ukey.seal_json({"nct_id": nct, "note": clean},\n                                   self._aad(sid))',
     '        blob = json.dumps({"nct_id": nct, "note": clean}).encode("utf-8")',
     ),
    ("catalog-presence-dropped",
     "balm/lanes/trials/routes.py",
     '    if _catalog(rc).get(nct) is None:\n        raise NotFoundE("no such trial in the catalog")',
     '    if False:\n        raise NotFoundE("no such trial in the catalog")',
     ),
    ("csv-formula-guard-dropped",
     "balm/lanes/trials/engine.py",
     '    if s.startswith(("=", "+", "-", "@")):\n        return "\'" + s  # spreadsheet formula-injection guard',
     '    if False:\n        return "\'" + s  # spreadsheet formula-injection guard',
     ),
    ("asof-rail-dropped",
     "balm/lanes/trials/routes.py",
     '    res["as_of"] = _catalog(rc).meta()["as_of"]\n    res["informational"] = engine.INFO_LINE',
     '    res["as_of"] = None\n    res["informational"] = engine.INFO_LINE',
     ),
]


def build_copy(dest):
    shutil.copytree(os.path.join(ALPHA, "balm"), os.path.join(dest, "balm"),
                    ignore=shutil.ignore_patterns("__pycache__"))
    os.makedirs(os.path.join(dest, "tests", "lanes"))
    shutil.copytree(HERE, os.path.join(dest, "tests", "lanes", "trials"),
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
            [VENV_PY, "-m", "pytest", os.path.join("tests", "lanes", "trials"),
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
        print(f"{status:11} {name:28} {detail}")
        if status != "KILLED":
            ok = False
    print()
    print(f"{sum(1 for r in results if r[1] == 'KILLED')}/{len(results)} mutants killed")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
