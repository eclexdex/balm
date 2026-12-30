"""Mutation kit for the proof lane (CONTRACT §11, E11).

10 mutants over the security/integrity guards (slice chain verification,
filter isolation, param validation, proof ownership 404 mapping, one-time
pack download, foreign-blob 404, anchor coverage math, zip-member
traversal sanitization, download audit). Each is applied to a PRIVATE
cp -R copy (never in place) and must be KILLED by the lane's pytest suite:

    .venv/bin/python tests/lanes/proof/mutants.py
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
    ("chain-link-check-dropped",
     "balm/lanes/proof/engine.py",
     '            if ev["seq"] == prev["seq"] + 1:\n'
     '                if ev.get("prev_hash") != prev["hash"]:\n',
     '            if ev["seq"] == prev["seq"] + 1:\n'
     '                if ev.get("prev_hash") != prev["hash"] and False:\n',
     ),
    ("chain-hash-check-dropped",
     "balm/lanes/proof/engine.py",
     '        if event_hash(ev) != ev.get("hash"):\n'
     '            return {"ok": False, "checked": checked, "links": links,\n'
     '                    "gaps": gaps, "first_bad_seq": ev["seq"]}\n'
     '        if prev is not None:',
     '        if event_hash(ev) != ev.get("hash") and False:\n'
     '            return {"ok": False, "checked": checked, "links": links,\n'
     '                    "gaps": gaps, "first_bad_seq": ev["seq"]}\n'
     '        if prev is not None:',
     ),
    ("actor-filter-swapped",
     "balm/lanes/proof/engine.py",
     '        if actor == "me" and ev.get("actor_id") != user_id:\n'
     '            continue\n'
     '        if actor == "others" and ev.get("actor_id") == user_id:\n',
     '        if actor == "others" and ev.get("actor_id") != user_id:\n'
     '            continue\n'
     '        if actor == "me" and ev.get("actor_id") == user_id:\n',
     ),
    ("kind-validation-dropped",
     "balm/lanes/proof/engine.py",
     '    if not _KIND_RE.match(v):\n        raise BadParam("kind must match [a-z][a-z0-9_.]{0,63}")',
     '    if False:\n        raise BadParam("kind must match [a-z][a-z0-9_.]{0,63}")',
     ),
    ("anchor-coverage-dropped",
     "balm/lanes/proof/engine.py",
     '        lo, hi = int(a["from_seq"]), int(a["to_seq"])\n'
     '        mine = [s for s in seqs if lo <= s <= hi]',
     '        lo, hi = int(a["from_seq"]), int(a["to_seq"])\n'
     '        mine = list(seqs)',
     ),
    ("zip-traversal-dropped",
     "balm/lanes/proof/engine.py",
     '    base = _SAFE_NAME_RE.sub("-", base).strip("-.")',
     '    base = base.strip("-.")',
     ),
    ("proof-ownership-404-dropped",
     "balm/lanes/proof/routes.py",
     '    if p is None:\n'
     '        # unknown, someone else\'s, or not yet anchored: all 404\n'
     '        raise NotFoundE("event")',
     '    if False:\n'
     '        # unknown, someone else\'s, or not yet anchored: all 404\n'
     '        raise NotFoundE("event")',
     ),
    ("onetime-download-dropped",
     "balm/lanes/proof/routes.py",
     '    if not claimed:\n'
     '        raise NotFoundE("pack already downloaded (one-time download)")',
     '    if False:\n'
     '        raise NotFoundE("pack already downloaded (one-time download)")',
     ),
    ("foreign-blob-404-dropped",
     "balm/lanes/proof/routes.py",
     '        if missing:\n'
     '            # own-blob ids only; unknown/foreign -> 404, never 403\n'
     '            raise NotFoundE(f"record {missing[0]}")',
     '        if False:\n'
     '            # own-blob ids only; unknown/foreign -> 404, never 403\n'
     '            raise NotFoundE(f"record {missing[0]}")',
     ),
    ("proof-download-audit-dropped",
     "balm/lanes/proof/routes.py",
     '    if rc.query.get("download") == "1":\n'
     '        rc.audit("proof.proof_download", target_type="audit_seq",',
     '    if rc.query.get("download") == "1":\n'
     '        if False:\n'
     '            rc.audit("proof.proof_download", target_type="audit_seq",',
     ),
]


def build_copy(dest):
    shutil.copytree(os.path.join(ALPHA, "balm"), os.path.join(dest, "balm"),
                    ignore=shutil.ignore_patterns("__pycache__"))
    os.makedirs(os.path.join(dest, "tests", "lanes"))
    shutil.copytree(HERE, os.path.join(dest, "tests", "lanes", "proof"),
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
            [VENV_PY, "-m", "pytest", os.path.join("tests", "lanes", "proof"),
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
