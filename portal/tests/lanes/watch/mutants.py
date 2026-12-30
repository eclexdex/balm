"""Mutation kit for the watch lane (CONTRACT §11, E11).

10 mutants over the security/consent/ownership/due-math guards; each applied
to a PRIVATE cp -R copy (never in place) and killed by the lane's pytest
suite.

    .venv/bin/python tests/lanes/watch/mutants.py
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
     "balm/lanes/watch/routes.py",
     "def _store(rc) -> engine.Store:\n    return engine.Store(rc.user.id, rc.db, rc.ukey)",
     "def _store(rc) -> engine.Store:\n    return engine.Store(rc.query.get(\"user_id\") or rc.user.id, rc.db, rc.ukey)",
     ),
    ("item-ownership-dropped",
     "balm/lanes/watch/engine.py",
     '"SELECT * FROM watch_items WHERE id=? AND user_id=?",',
     '"SELECT * FROM watch_items WHERE id=?",',
     ),
    ("event-ownership-dropped",
     "balm/lanes/watch/engine.py",
     '"SELECT * FROM watch_events WHERE id=? AND user_id=?",',
     '"SELECT * FROM watch_events WHERE id=?",',
     ),
    ("events-list-ownership-dropped",
     "balm/lanes/watch/engine.py",
     'f"SELECT * FROM watch_events WHERE user_id=? AND item_id IN ({marks})"',
     'f"SELECT * FROM watch_events WHERE item_id IN ({marks})"',
     ),
    ("consent-store-dropped-create",
     "balm/lanes/watch/routes.py",
     '    rc.consent.require("store")\n    store = _store(rc)\n    try:\n        item = store.create(rc.json())',
     '    if False:\n        rc.consent.require("store")\n    store = _store(rc)\n    try:\n        item = store.create(rc.json())',
     ),
    ("consent-store-dropped-done",
     "balm/lanes/watch/routes.py",
     '    rc.consent.require("store")\n    store = _store(rc)\n    body = rc.json()',
     '    if False:\n        rc.consent.require("store")\n    store = _store(rc)\n    body = rc.json()',
     ),
    ("timeline-emit-dropped",
     "balm/lanes/watch/routes.py",
     '    rc.timeline.emit(\n        rc.user.id, card="watch", kind="done",',
     '    if False:\n        rc.timeline.emit(\n        rc.user.id, card="watch", kind="done",',
     ),
    ("snooze-effect-dropped",
     "balm/lanes/watch/engine.py",
     "        if sd > due:\n            due = sd",
     "        if False:\n            due = sd",
     ),
    ("month-clamp-dropped",
     "balm/lanes/watch/engine.py",
     "    day = min(d.day, calendar.monthrange(year, month)[1])",
     "    day = d.day",
     ),
    ("due-band-edge-flipped",
     "balm/lanes/watch/engine.py",
     "    if due <= _date.fromordinal(\n            _date.fromisoformat(today).toordinal() + BOARD_SOON_DAYS).isoformat():",
     "    if due < _date.fromordinal(\n            _date.fromisoformat(today).toordinal() + BOARD_SOON_DAYS).isoformat():",
     ),
    ("done-advancement-dropped",
     "balm/lanes/watch/engine.py",
     "    for ev in events:  # events are returned oldest-first; last wins",
     "    for ev in []:  # events are returned oldest-first; last wins",
     ),
    ("delete-audit-dropped",
     "balm/lanes/watch/routes.py",
     '    rc.audit("watch.delete", target_type="watch_item", target_id=info["id"],',
     '    if False:\n        rc.audit("watch.delete", target_type="watch_item", target_id=info["id"],',
     ),
]


def build_copy(dest):
    shutil.copytree(os.path.join(ALPHA, "balm"), os.path.join(dest, "balm"),
                    ignore=shutil.ignore_patterns("__pycache__"))
    os.makedirs(os.path.join(dest, "tests", "lanes"))
    shutil.copytree(HERE, os.path.join(dest, "tests", "lanes", "watch"),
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
            [VENV_PY, "-m", "pytest", os.path.join("tests", "lanes", "watch"),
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
        print(f"{status:11} {name:32} {detail}")
        if status != "KILLED":
            ok = False
    print()
    print(f"{sum(1 for r in results if r[1] == 'KILLED')}/{len(results)} mutants killed")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
