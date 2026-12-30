"""Mutation kit for the careteam lane (CONTRACT §11, E11).

12 mutants over the security/consent/ownership/ledger guards; each
applied to a PRIVATE cp -R copy (never in place) and killed by the
lane's pytest suite.

    .venv/bin/python tests/lanes/careteam/mutants.py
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
     "balm/lanes/careteam/routes.py",
     "def _store(rc) -> engine.Store:\n    return engine.Store(rc.user.id, rc.db, rc.ukey)",
     "def _store(rc) -> engine.Store:\n    return engine.Store(rc.query.get(\"user_id\") or rc.user.id, rc.db, rc.ukey)",
     ),
    ("person-ownership-dropped",
     "balm/lanes/careteam/engine.py",
     '"SELECT * FROM careteam_people WHERE id=? AND user_id=?",',
     '"SELECT * FROM careteam_people WHERE id=?",',
     ),
    ("allow-ownership-dropped",
     "balm/lanes/careteam/engine.py",
     '"SELECT * FROM careteam_allows WHERE id=? AND user_id=?",',
     '"SELECT * FROM careteam_allows WHERE id=?",',
     ),
    ("pack-ownership-dropped",
     "balm/lanes/careteam/engine.py",
     '"SELECT * FROM careteam_packs WHERE id=? AND user_id=?",',
     '"SELECT * FROM careteam_packs WHERE id=?",',
     ),
    ("consent-store-dropped-person",
     "balm/lanes/careteam/routes.py",
     '    rc.consent.require("store")\n    person = _map_err(_store(rc).create_person, rc.json())',
     '    if False:\n        rc.consent.require("store")\n    person = _map_err(_store(rc).create_person, rc.json())',
     ),
    ("consent-share-dropped-allow",
     "balm/lanes/careteam/routes.py",
     # anchored on create_allow's own lines: the bare two-line consent pair
     # also occurs in prepare_pack, so it matched twice and never applied
     '    person = _map_err(store.get_person, rc.path["person_id"])\n'
     '    rc.consent.require("store")\n    rc.consent.require("share_clinician")',
     '    person = _map_err(store.get_person, rc.path["person_id"])\n'
     '    rc.consent.require("store")\n    if False:\n        rc.consent.require("share_clinician")',
     ),
    ("consent-share-dropped-deliver",
     "balm/lanes/careteam/routes.py",
     '    _map_err(store.get_pack, rc.path["pack_id"])\n    rc.consent.require("share_clinician")\n    body = rc.json() or {}',
     '    _map_err(store.get_pack, rc.path["pack_id"])\n    if False:\n        rc.consent.require("share_clinician")\n    body = rc.json() or {}',
     ),
    ("ownership-probe-dropped-deliver",
     "balm/lanes/careteam/routes.py",
     '    store = _store(rc)\n    _map_err(store.get_pack, rc.path["pack_id"])\n    rc.consent.require("share_clinician")\n    body = rc.json() or {}',
     '    store = _store(rc)\n    rc.consent.require("share_clinician")\n    body = rc.json() or {}',
     ),
    ("pack-active-allow-guard-dropped",
     "balm/lanes/careteam/engine.py",
     '        if not allow_active(allow, today):\n            raise BadParam(',
     '        if False:\n            raise BadParam(',
     ),
    ("delivery-note-required-dropped",
     "balm/lanes/careteam/engine.py",
     "        clean = check_note(note, required=True)",
     "        clean = check_note(note)",
     ),
    ("proof-pending-fallback-faked",
     "balm/lanes/careteam/routes.py",
     '    except Exception:  # noqa: BLE001 — proof lane absent = pending\n        job_id = None',
     '    except Exception:  # noqa: BLE001 — proof lane absent = pending\n        job_id = "j_faked"',
     ),
    ("timeline-deliver-emit-dropped",
     "balm/lanes/careteam/routes.py",
     '    rc.timeline.emit(\n        rc.user.id, card="careteam", kind="share", occurred_at=_now(),',
     '    if False:\n        rc.timeline.emit(\n        rc.user.id, card="careteam", kind="share", occurred_at=_now(),',
     ),
    ("person-delete-leaves-their-packs",
     "balm/lanes/careteam/engine.py",
     '"DELETE FROM careteam_packs WHERE person_id=? AND user_id=?",',
     '"DELETE FROM careteam_packs WHERE person_id=? AND user_id=? AND 0",',
     ),
    ("revoke-once-guard-dropped",
     "balm/lanes/careteam/engine.py",
     '"UPDATE careteam_allows SET revoked=1, revoked_at=?,"\n                " updated=? WHERE id=? AND user_id=? AND revoked=0",',
     '"UPDATE careteam_allows SET revoked=1, revoked_at=?,"\n                " updated=? WHERE id=? AND user_id=?",',
     ),
]


def build_copy(dest):
    shutil.copytree(os.path.join(ALPHA, "balm"), os.path.join(dest, "balm"),
                    ignore=shutil.ignore_patterns("__pycache__"))
    os.makedirs(os.path.join(dest, "tests", "lanes"))
    shutil.copytree(HERE, os.path.join(dest, "tests", "lanes", "careteam"),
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
            [VENV_PY, "-m", "pytest", os.path.join("tests", "lanes", "careteam"),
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
        print(f"{status:11} {name:36} {detail}")
        if status != "KILLED":
            ok = False
    print()
    print(f"{sum(1 for r in results if r[1] == 'KILLED')}/{len(results)} mutants killed")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
