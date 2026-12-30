"""Mutation kit for the insights lane (CONTRACT §11, E11).

8 mutants over the security/consent/ownership/disclosure/integrity guards;
each applied to a PRIVATE cp -R copy (never in place) and killed by the
lane's pytest suite.

    .venv/bin/python tests/lanes/insights/mutants.py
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
     "balm/lanes/insights/routes.py",
     "def _store(rc) -> engine.Store:\n    return engine.Store(rc.user.id, rc.db, rc.ukey)",
     "def _store(rc) -> engine.Store:\n    return engine.Store(rc.query.get(\"user_id\") or rc.user.id, rc.db, rc.ukey)",
     ),
    ("flag-ownership-dropped",
     "balm/lanes/insights/engine.py",
     '"SELECT * FROM insights_flags WHERE id=? AND user_id=?",',
     '"SELECT * FROM insights_flags WHERE id=?",',
     ),
    ("set-state-ownership-dropped",
     "balm/lanes/insights/engine.py",
     '"SELECT id FROM insights_flags WHERE id=? AND user_id=?",',
     '"SELECT id FROM insights_flags WHERE id=?",',
     ),
    ("consent-store-dropped-run",
     "balm/lanes/insights/routes.py",
     '    rc.consent.require("store")\n    sources, meta = _sources(rc)\n    if "labs" in meta["missing"]:',
     '    if False:\n        rc.consent.require("store")\n    sources, meta = _sources(rc)\n    if "labs" in meta["missing"]:',
     ),
    ("consent-ai-dropped-explain",
     "balm/lanes/insights/routes.py",
     '    rc.consent.require("store")\n    rc.consent.require("ai_processing")',
     '    rc.consent.require("store")\n    if False:\n        rc.consent.require("ai_processing")',
     ),
    ("aad-drops-row-binding",
     "balm/lanes/insights/engine.py",
     '    def _aad_flag(self, fid: str) -> str:\n        return f"insights:flag:{self.uid}:{fid}"',
     '    def _aad_flag(self, fid: str) -> str:\n        return f"insights:flag:{self.uid}"',
     ),
    ("ai-banner-dropped",
     "balm/lanes/insights/engine.py",
     'BANNER = "AI-generated — verify with your clinician"',
     'BANNER = ""',
     ),
    ("input-hash-constant",
     "balm/lanes/insights/engine.py",
     "    canon = json.dumps({\"labs\": labs, \"meds\": meds, \"problems\": problems},\n"
     "                       sort_keys=True, separators=(\",\", \":\"), ensure_ascii=True)\n"
     "    return hashlib.sha256(canon.encode(\"utf-8\")).hexdigest()",
     "    return \"0\" * 64",
     ),
]


def build_copy(dest):
    shutil.copytree(os.path.join(ALPHA, "balm"), os.path.join(dest, "balm"),
                    ignore=shutil.ignore_patterns("__pycache__"))
    os.makedirs(os.path.join(dest, "tests", "lanes"))
    shutil.copytree(HERE, os.path.join(dest, "tests", "lanes", "insights"),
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
            [VENV_PY, "-m", "pytest", os.path.join("tests", "lanes", "insights"),
             "-q", "--no-header", "-p", "no:cacheprovider", "--rootdir", tmp],
            cwd=tmp, capture_output=True, text=True, timeout=1200,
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
