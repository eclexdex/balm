"""Mutation kit for the library lane (CONTRACT §11, E11).

22 mutants over the security/consent/ownership guards and the 2026-11-09
deadline/cache/readability fixes; each applied to a
PRIVATE cp -R copy (never in place) and killed by the lane's pytest suite.

    .venv/bin/python tests/lanes/library/mutants.py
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
     "balm/lanes/library/routes.py",
     "def _store(rc) -> engine.Store:\n    return engine.Store(rc.user.id, rc.db, rc.ukey)",
     "def _store(rc) -> engine.Store:\n    return engine.Store(rc.query.get(\"user_id\") or rc.user.id, rc.db, rc.ukey)",
     ),
    ("item-ownership-dropped",
     "balm/lanes/library/engine.py",
     '"SELECT * FROM library_items WHERE id=? AND user_id=?",',
     '"SELECT * FROM library_items WHERE id=?",',
     ),
    ("note-ownership-dropped",
     "balm/lanes/library/engine.py",
     '"SELECT * FROM library_notes WHERE id=? AND user_id=?",',
     '"SELECT * FROM library_notes WHERE id=?",',
     ),
    ("consent-literature-dropped",
     "balm/lanes/library/routes.py",
     '    rc.consent.require("literature")\n    try:\n        body = rc.json()\n        query = engine.check_query(body.get("query"))',
     '    if False:\n        rc.consent.require("literature")\n    try:\n        body = rc.json()\n        query = engine.check_query(body.get("query"))',
     ),
    ("consent-store-dropped",
     "balm/lanes/library/routes.py",
     '    rc.consent.require("store")\n    body = rc.json()\n    try:\n        item = _store(rc).save(body)',
     '    if False:\n        rc.consent.require("store")\n    body = rc.json()\n    try:\n        item = _store(rc).save(body)',
     ),
    ("docid-validation-dropped",
     "balm/lanes/library/engine.py",
     "    if not DOC_ID_RE.fullmatch(d):",
     "    if False:",
     ),
    ("k-cap-dropped",
     "balm/lanes/library/engine.py",
     "    if not (K_MIN <= n <= K_MAX):",
     "    if False:",
     ),
    ("timeline-emit-dropped",
     "balm/lanes/library/routes.py",
     "def _emit_saved(rc, item: dict, kind: str, title: str) -> None:\n    rc.timeline.emit(",
     "def _emit_saved(rc, item: dict, kind: str, title: str) -> None:\n    if False:\n        rc.timeline.emit(",
     ),
    ("dedupe-guard-dropped",
     "balm/lanes/library/routes.py",
     "    except engine.Duplicate:\n        raise BadRequest(\"already saved\") from None",
     "    except RuntimeError:\n        raise BadRequest(\"already saved\") from None",
     ),
    ("export-audit-dropped",
     "balm/lanes/library/routes.py",
     '    rc.audit("library.export", target_type="library",',
     '    if False:\n        rc.audit("library.export", target_type="library",',
     ),
    ("min-year-filter-dropped",
     "balm/lanes/library/lit.py",
     'out = [x for x in out if (x["year"] or 0) >= min_year]',
     "out = list(out)",
     ),
    ("degraded-stats-fakes-corpus",
     "balm/lanes/library/routes.py",
     "        except AIUnavailable:\n            docs = None",
     "        except AIUnavailable:\n            docs = 0",
     ),
    ("stats-consent-dropped",
     "balm/lanes/library/routes.py",
     '    rc.consent.require("literature")\n    lib = _store(rc).counts()',
     '    lib = _store(rc).counts()',
     ),
    ("stats-cache-dropped",
     "balm/lanes/library/routes.py",
     "    if docs is not None and at is not None and now - at < STATS_TTL_S:",
     "    if False:",
     ),
    ("stats-backoff-dropped",
     "balm/lanes/library/routes.py",
     "    if failed is not None and now - failed < STATS_RETRY_S:",
     "    if False:",
     ),
    ("stats-engine-body-passed-through",
     "balm/lanes/library/routes.py",
     '            "corpus": None if docs is None else {"documents": docs},',
     '            "corpus": None if docs is None else _svc(rc).stats(),',
     ),
    ("timeout-mapping-dropped",
     "balm/lanes/library/routes.py",
     "        if is_timeout(e, _clock() - t0, svc.deadline(kind)):",
     "        if False:",
     ),
    ("tile-calls-the-engine",
     "balm/lanes/library/routes.py",
     '    lib = _store(rc).counts()\n    rows = [\n        {"label": "Saved papers",',
     '    lib = _store(rc).counts()\n    _svc(rc).stats()\n    rows = [\n        {"label": "Saved papers",',
     ),
    ("one-per-paper-dropped",
     "balm/lanes/library/lit.py",
     "        out = _one_per_paper([_hit(_as_dict(hh)) for hh in hits])",
     "        out = [_hit(_as_dict(hh)) for hh in hits]",
     ),
    ("markup-left-in-passages",
     "balm/lanes/library/lit.py",
     '    snippet = plain_text(h.get("snippet") or h.get("text")\n                         or prov.get("abstract"))[:1024]',
     '    snippet = str(h.get("snippet") or h.get("text")\n                  or prov.get("abstract") or "")[:1024]',
     ),
    ("stats-deadline-shrunk",
     "balm/lanes/library/lit.py",
     '    "stats": 20.0,',
     '    "stats": 1.5,',
     ),
    ("export-keeps-asking-dead-engine",
     "balm/lanes/library/routes.py",
     "            if not (isinstance(e, GateStatusError) and e.status in PAPER_ONLY_STATUSES):\n"
     "                engine_ok = False\n",
     "",
     ),
]


def build_copy(dest):
    shutil.copytree(os.path.join(ALPHA, "balm"), os.path.join(dest, "balm"),
                    ignore=shutil.ignore_patterns("__pycache__"))
    # The suite also serves the lane's page; without static/ the copy is red
    # before any mutation and every mutant would count as "killed".
    shutil.copytree(os.path.join(ALPHA, "static"), os.path.join(dest, "static"))
    os.makedirs(os.path.join(dest, "tests", "lanes"))
    shutil.copytree(HERE, os.path.join(dest, "tests", "lanes", "library"),
                    ignore=shutil.ignore_patterns("__pycache__"))
    with open(os.path.join(dest, "pytest.ini"), "w") as f:
        f.write("[pytest]\n")


def run_one(name, rel, old, new):
    tmp = tempfile.mkdtemp(prefix=f"mutant-{name}-",
                           dir=os.environ.get("TMPDIR"))
    try:
        build_copy(tmp)
        if rel is not None:  # rel None = the unmutated baseline
            path = os.path.join(tmp, rel)
            with open(path, "r", encoding="utf-8") as f:
                src = f.read()
            if src.count(old) != 1:
                return name, "NOT-APPLIED", f"old text count {src.count(old)}"
            with open(path, "w", encoding="utf-8") as f:
                f.write(src.replace(old, new))
        r = subprocess.run(
            [VENV_PY, "-m", "pytest", os.path.join("tests", "lanes", "library"),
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
    # A kill only means something if the untouched copy is green.
    sys.stdout.write("running the unmutated baseline ... ")
    sys.stdout.flush()
    _, status, detail = run_one("baseline", None, "", "")
    if status != "SURVIVED":
        print(f"RED ({detail})")
        print("baseline is not green in a private copy: mutant results would"
              " be meaningless")
        return 2
    print("green")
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
