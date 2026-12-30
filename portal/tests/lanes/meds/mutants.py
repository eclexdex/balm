"""Mutation kit for the meds lane (CONTRACT §11, E11).

30 mutants over the security/consent/ownership/honesty guards; each applied
to a PRIVATE cp -R copy (never in place) and killed by the lane's pytest
suite.

    .venv/bin/python tests/lanes/meds/mutants.py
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
     "balm/lanes/meds/routes.py",
     "def _store(rc) -> engine.Store:\n    return engine.Store(rc.user.id, rc.db, rc.ukey)",
     "def _store(rc) -> engine.Store:\n    return engine.Store(rc.query.get(\"user_id\") or rc.user.id, rc.db, rc.ukey)",
     ),
    ("med-ownership-dropped",
     "balm/lanes/meds/engine.py",
     '"SELECT * FROM meds_list WHERE id=? AND user_id=?",',
     '"SELECT * FROM meds_list WHERE id=?",',
     ),
    ("adherence-scope-dropped",
     "balm/lanes/meds/engine.py",
     '        sql = ("SELECT med_id, day FROM meds_adherence"\n               " WHERE user_id=? AND day>=? AND day<=?")\n        args: list = [self.uid, a, b]',
     '        sql = ("SELECT med_id, day FROM meds_adherence"\n               " WHERE day>=? AND day<=?")\n        args: list = [a, b]',
     ),
    ("consent-store-dropped",
     "balm/lanes/meds/routes.py",
     '    rc.consent.require("store")\n    try:\n        med = _store(rc).create(rc.json())',
     '    if False:\n        rc.consent.require("store")\n    try:\n        med = _store(rc).create(rc.json())',
     ),
    ("checkin-future-dropped",
     "balm/lanes/meds/engine.py",
     "    if d > limit:\n        raise BadParam(\"check-in day is in the future\")",
     "    if False:\n        raise BadParam(\"check-in day is in the future\")",
     ),
    ("timeline-stop-emit-dropped",
     "balm/lanes/meds/routes.py",
     "    if transition == \"stop\":\n        rc.audit(\"meds.stop\", target_type=\"med\", target_id=med[\"id\"],",
     "    if False:\n        rc.audit(\"meds.stop\", target_type=\"med\", target_id=med[\"id\"],",
     ),
    ("lookup-consent-dropped",
     "balm/lanes/meds/routes.py",
     "        rc.consent.require(interactions.LOOKUP_SCOPE)",
     "        pass",
     ),
    ("check-job-owner-scope-dropped",
     "balm/lanes/meds/routes.py",
     '        " WHERE user_id=? AND kind=?" + where + " ORDER BY created DESC, rowid DESC LIMIT 1",\n        (rc.user.id, interactions.JOB_KIND, *args)).fetchone()',
     '        " WHERE kind=?" + where + " ORDER BY created DESC, rowid DESC LIMIT 1",\n        (interactions.JOB_KIND, *args)).fetchone()',
     ),
    ("citation-guard-uncited-kept",
     "balm/lanes/meds/interactions.py",
     '        if not cites:\n            dropped["uncited"] += 1\n            continue',
     '        if False:\n            dropped["uncited"] += 1\n            continue',
     ),
    ("citation-guard-foreign-kept",
     "balm/lanes/meds/interactions.py",
     "        valid = [c for c in dict.fromkeys(cites) if c in allow]",
     "        valid = list(dict.fromkeys(cites))",
     ),
    ("seriousness-words-unchecked",
     "balm/lanes/meds/interactions.py",
     "            if not (words_ok and numbers_ok):",
     "            if False:",
     ),
    ("safe-claim-let-through",
     "balm/lanes/meds/interactions.py",
     '        if _SAFE.search(_NOT_SAFE.sub(" ", text)):',
     "        if False:",
     ),
    ("pair-without-evidence-sent-to-model",
     "balm/lanes/meds/interactions.py",
     '        todo = [p for p in pairs if p["sources"]]',
     "        todo = list(pairs)",
     ),
    ("unconfirmed-name-searched-on-the-web",
     "balm/lanes/meds/interactions.py",
     '        if not (a.get("identified") and b.get("identified")):\n            looked["web"] = "not_identified"',
     '        if False:\n            looked["web"] = "not_identified"',
     ),
    ("own-name-guard-dropped",
     "balm/lanes/meds/interactions.py",
     "            candidate = weblookup.candidate_name(cleaned, forbid=self.forbid)",
     "            candidate = weblookup.candidate_name(cleaned)",
     ),
    ("local-mode-identifies-on-the-web",
     "balm/lanes/meds/interactions.py",
     '        if self.mode != "web":\n            entry.update(how="as_typed"',
     '        if False:\n            entry.update(how="as_typed"',
     ),
    ("cache-never-expires",
     "balm/lanes/meds/interactions.py",
     "        if _utc_now() - at >= timedelta(hours=CACHE_HOURS):",
     "        if False:",
     ),
    ("out-of-date-never-set",
     "balm/lanes/meds/interactions.py",
     '    return {"out_of_date": bool(added or removed), "added": added, "removed": removed}',
     '    return {"out_of_date": False, "added": added, "removed": removed}',
     ),
    ("summary-exported-as-json",
     "balm/lanes/meds/routes.py",
     '        files["interaction-check.txt"] = interactions.export_text(saved)',
     '        files["interaction-check.json"] = interactions.export_text(saved)',
     ),
    ("csv-injection-guard-dropped",
     "balm/lanes/meds/engine.py",
     'def _csv_safe(v: str) -> str:\n    return "\'" + v if v[:1] in ("=", "+", "-", "@") else v',
     'def _csv_safe(v: str) -> str:\n    return v',
     ),
    ("active-flag-stuck",
     "balm/lanes/meds/engine.py",
     '                 1 if new_active else 0, today_utc(), med_id, self.uid),',
     '                 1, today_utc(), med_id, self.uid),',
     ),
    # S12 (2026-11-22): a start day is only ever one the person gave
    ("start-day-filled-in-with-today",
     "balm/lanes/meds/engine.py",
     '    return check_day(v, field="start_day") if v not in (None, "") else None',
     '    return check_day(v, field="start_day") if v not in (None, "") else today_utc()',
     ),
    ("start-day-cannot-be-taken-back",
     "balm/lanes/meds/engine.py",
     '    if "start_day" in payload:\n        clean["start_day"] = check_start_day(payload["start_day"])',
     '    if payload.get("start_day") not in (None, ""):\n        clean["start_day"] = check_start_day(payload["start_day"])',
     ),
    ("last-day-held-against-a-missing-start",
     "balm/lanes/meds/engine.py",
     '    if merged.get("end_day") and merged.get("start_day") \\\n            and merged["end_day"] < merged["start_day"]:',
     '    if merged.get("end_day") \\\n            and merged["end_day"] < (merged.get("start_day") or today_utc()):',
     ),
    ("stop-held-against-a-missing-start",
     "balm/lanes/meds/engine.py",
     "                if start and end < start:",
     "                if end < (start or today_utc()):",
     ),
    ("notes-file-prints-a-missing-start",
     "balm/lanes/meds/engine.py",
     "m['start_day'] or START_NOT_KNOWN}",
     "m['start_day']}",
     ),
    ("unknown-start-entered-as-started",
     "balm/lanes/meds/routes.py",
     '        kind, verb, when = "added", "Added", added_day',
     '        kind, verb, when = "start", "Started", added_day',
     ),
    ("started-entry-kept-when-the-start-is-taken-back",
     "balm/lanes/meds/routes.py",
     '    stale = "Added" if med["start_day"] else "Started"',
     '    stale = "Added"',
     ),
    ("insights-sorts-on-a-missing-start",
     "balm/lanes/insights/engine.py",
     '    for m in sorted(meds, key=lambda m: (m["start_day"] or "", m["name"])):',
     '    for m in sorted(meds, key=lambda m: (m["start_day"], m["name"])):',
     ),
    ("imaging-places-a-missing-start-at-the-study",
     "balm/lanes/imaging/engine/context.py",
     "study_day and start is not None and start <= study_day and end",
     "study_day and (start is None or start <= study_day) and end",
     ),
]


def build_copy(dest):
    shutil.copytree(os.path.join(ALPHA, "balm"), os.path.join(dest, "balm"),
                    ignore=shutil.ignore_patterns("__pycache__"))
    os.makedirs(os.path.join(dest, "tests", "lanes"))
    shutil.copytree(HERE, os.path.join(dest, "tests", "lanes", "meds"),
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
            [VENV_PY, "-m", "pytest", os.path.join("tests", "lanes", "meds"),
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
