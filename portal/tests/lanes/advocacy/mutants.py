"""Mutation kit for the advocacy lane (CONTRACT §11).

Mutants over the ownership, consent, time-limit, status, timeline and
"nothing is kept unless asked" guards; each applied to a PRIVATE copy (never
in place) and killed by the lane's pytest suite.

    TMPDIR=/tmp/x .venv/bin/python tests/lanes/advocacy/mutants.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.abspath(os.path.dirname(__file__))
ALPHA = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
VENV_PY = os.path.join(ALPHA, ".venv", "bin", "python")
ENGINE = "balm/lanes/advocacy/engine.py"
ROUTES = "balm/lanes/advocacy/routes.py"

# (name, relative file, unique old text, mutant text)
MUTANTS = [
    ("identity-override", ROUTES,
     "    return engine.Store(rc.user.id, rc.db, rc.ukey)",
     "    return engine.Store(rc.query.get(\"user_id\") or rc.user.id, rc.db, rc.ukey)"),
    ("request-ownership-dropped", ENGINE,
     '"SELECT * FROM advocacy_requests WHERE id=? AND user_id=?",',
     '"SELECT * FROM advocacy_requests WHERE id=? AND ?<>\'\'",'),
    ("letter-ownership-dropped", ENGINE,
     '"SELECT * FROM advocacy_letters WHERE id=? AND user_id=?",',
     '"SELECT * FROM advocacy_letters WHERE id=? AND ?<>\'\'",'),
    ("item-ownership-dropped", ENGINE,
     '"SELECT * FROM advocacy_items WHERE id=? AND user_id=?",',
     '"SELECT * FROM advocacy_items WHERE id=? AND ?<>\'\'",'),
    ("consent-dropped-create", ROUTES,
     '    rc.consent.require("store")\n    body = rc.json()\n    today = _today(rc)\n    kind = _guard(engine.check_kind',
     '    body = rc.json()\n    today = _today(rc)\n    kind = _guard(engine.check_kind'),
    ("consent-dropped-letter", ROUTES,
     '    rc.consent.require("store")\n    store = _store(rc)\n    body = rc.json()\n    today = _today(rc)\n    req = _guard(store.get_request',
     '    store = _store(rc)\n    body = rc.json()\n    today = _today(rc)\n    req = _guard(store.get_request'),
    ("extension-not-counted", ENGINE,
     "    days = RESPONSE_DAYS[kind] + (EXTENSION_DAYS if extended else 0)\n    return add_days(base, days)",
     "    days = RESPONSE_DAYS[kind]\n    return add_days(base, days)"),
    ("counted-from-sending-not-receipt", ENGINE,
     "    base = delivered_on or sent_on",
     "    base = sent_on"),
    ("due-day-counts-as-overdue", ENGINE,
     "    return status in OPEN_STATUSES and left is not None and left < 0",
     "    return status in OPEN_STATUSES and left is not None and left <= 0"),
    ("second-extension-allowed", ENGINE,
     '            if want and row["extended"]:',
     '            if False and row["extended"]:'),
    ("correction-limit-30-days", "balm/lanes/advocacy/letters.py",
     'RESPONSE_DAYS = {"access": 30, "amendment": 60}',
     'RESPONSE_DAYS = {"access": 30, "amendment": 30}'),
    ("all-received-not-settled", ENGINE,
     "        if n and r == n:\n            new, closed = ST_RECEIVED",
     "        if n and r == n + 1:\n            new, closed = ST_RECEIVED"),
    ("dismissed-still-listed", ENGINE,
     '    if item.get("state") == "dismissed":\n        return "dismissed"',
     '    if item.get("state") == "dismissed":\n        return "missing"'),
    ("timeline-not-cleared-on-delete", ROUTES,
     '    removed = trail.clear(rc, info["id"])',
     "    removed = 0"),
    ("timeline-stale-entries-kept", "balm/lanes/advocacy/trail.py",
     '    clear(rc, request["id"])\n    entries = engine.timeline_entries(request)',
     "    entries = engine.timeline_entries(request)"),
    ("sent-audit-dropped", ROUTES,
     '    rc.audit("advocacy.request_sent", target_type="advocacy_request", target_id=req["id"],',
     '    (lambda *a, **k: None)("advocacy.request_sent", target_type="advocacy_request", target_id=req["id"],'),
    ("details-kept-without-asking", ROUTES,
     '    if body.get("remember") is True and isinstance(body.get("sender"), dict):',
     '    if isinstance(body.get("sender"), dict):'),
    ("letter-text-from-the-request-body", ROUTES,
     "        out.append(found[key])\n    return out",
     "        out.append({**found[key], **{k: body[k] for k in (\"what\", \"line\") if k in body}})\n    return out"),
    ("lab-window-too-wide", "balm/lanes/advocacy/gaps.py",
     "LAB_WINDOW_DAYS = 14 ",
     "LAB_WINDOW_DAYS = 140 "),
    ("history-line-dropped", ENGINE,
     '            self._log("letter", f"Letter written: {letters_mod.TITLES[kind]}", day,\n                      request_id=rid)',
     "            pass"),
]


def build_copy(dest):
    shutil.copytree(os.path.join(ALPHA, "balm"), os.path.join(dest, "balm"),
                    ignore=shutil.ignore_patterns("__pycache__"))
    os.makedirs(os.path.join(dest, "tests", "lanes", "imaging"))
    shutil.copytree(HERE, os.path.join(dest, "tests", "lanes", "advocacy"),
                    ignore=shutil.ignore_patterns("__pycache__"))
    # the API tests index one synthetic study through the imaging lane
    shutil.copy(os.path.join(ALPHA, "tests", "lanes", "imaging", "imaging_synthetic.py"),
                os.path.join(dest, "tests", "lanes", "imaging", "imaging_synthetic.py"))
    with open(os.path.join(dest, "pytest.ini"), "w") as f:
        f.write("[pytest]\n")


def run_one(name, rel, old, new):
    tmp = tempfile.mkdtemp(prefix=f"mutant-{name[:12]}-", dir=os.environ.get("TMPDIR"))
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
            [VENV_PY, "-m", "pytest", os.path.join("tests", "lanes", "advocacy"),
             "-q", "-x", "--no-header", "-p", "no:cacheprovider", "--rootdir", tmp],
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
