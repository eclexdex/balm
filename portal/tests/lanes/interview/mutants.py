"""Mutation kit for the interview lane (CONTRACT §11, ERRATA E11).

Mutants over the security/consent/ownership/stop-condition guards and over
the sharing rule (a allow, not a role or a switch; every look recorded under
the owner); each applied to a PRIVATE cp -R copy (never in place) and killed
by the lane's pytest suite.

    .venv/bin/python tests/lanes/interview/mutants.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.abspath(os.path.dirname(__file__))
ALPHA = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
VENV_PY = os.path.join(ALPHA, ".venv", "bin", "python")

ROUTES = "balm/lanes/interview/routes.py"
ENGINE = "balm/lanes/interview/engine.py"
SHARING = "balm/lanes/interview/sharing.py"

# (name, relative file, unique old text, mutant text)
MUTANTS = [
    ("session-ownership-dropped", ENGINE,
     '            "SELECT * FROM interview_sessions WHERE id=? AND user_id=?",\n            (sid, self.uid),',
     '            "SELECT * FROM interview_sessions WHERE id=?",\n            (sid,),',
     ),
    ("consent-store-dropped", ROUTES,
     '    rc.consent.require("store")\n    body = rc.json()\n    try:\n        topic = engine.check_topic(body.get("topic"))',
     '    if False:\n        rc.consent.require("store")\n    body = rc.json()\n    try:\n        topic = engine.check_topic(body.get("topic"))',
     ),
    ("consent-ai-processing-skipped", ROUTES,
     '    if rc.consent.allowed("ai_processing"):',
     '    if True:',
     ),
    ("static-fallback-nulled", ROUTES,
     '    q = engine.next_static_question(sess["topic"], [t["question"] for t in transcript])',
     '    q = None',
     ),
    ("done-token-dropped", ENGINE,
     "    return answer.strip().lower() == DONE_TOKEN",
     "    return False",
     ),
    ("parse-complete-from-free-text", ENGINE,
     "    return (bare if len(bare) >= 3 else None), False",
     '    return (bare if len(bare) >= 3 else None), bool(re.search(r"complete", raw, re.I))',
     ),
    ("answer-state-guard-dropped", ENGINE,
     "        if sess[\"status\"] not in (\"open\", \"in_progress\"):\n            raise StateError(f\"cannot answer in state {sess['status']}\")",
     "        if False:\n            raise StateError(f\"cannot answer in state {sess['status']}\")",
     ),
    ("review-role-gate-dropped", ROUTES,
     '        Route("POST", "sessions/{session_id}/review", review,\n              role="clinician"),',
     '        Route("POST", "sessions/{session_id}/review", review,\n              role="member"),',
     ),
    ("timeline-emit-dropped", ROUTES,
     'def _emit(rc, sess: dict, kind: str, title: str) -> None:\n    rc.timeline.emit(rc.user.id, card="interview", kind=kind,',
     'def _emit(rc, sess: dict, kind: str, title: str) -> None:\n    if False:\n        rc.timeline.emit(rc.user.id, card="interview", kind=kind,',
     ),
    ("max-turns-enforcement-dropped", ROUTES,
     '    if sess["answered"] >= sess["max_turns"]:',
     '    if False:',
     ),
    ("export-audit-dropped", ROUTES,
     '    rc.audit("interview.export", target_type="interview", target_id=sid,\n             meta={"session": sid, "format": fmt, "turns": len(turns)})',
     '    if False:\n        rc.audit("interview.export", target_type="interview", target_id=sid,\n             meta={"session": sid, "format": fmt, "turns": len(turns)})',
     ),
    # ---- sharing: a allow, not a role or a switch (review finding M1)
    ("old-rule-role-plus-consent", ROUTES,
     '    allow = sharing.live_allow(rc.db, session_id=sid, recipient_id=rc.user.id)\n    if allow is None:',
     '    allow = sharing.live_allow(rc.db, session_id=sid, recipient_id=rc.user.id)\n'
     '    if allow is None and rc.user.role in ("clinician", "admin"):\n'
     '        row = rc.db.execute("SELECT user_id FROM interview_sessions WHERE id=?", (sid,)).fetchone()\n'
     '        if row is not None and sharing._consent_on(rc.db, row["user_id"]):\n'
     '            allow = {"id": "0", "session_id": sid, "owner_id": row["user_id"], "recipient_id": rc.user.id,\n'
     '                     "allows": {"read": True, "export": True, "annotate": True, "close": True},\n'
     '                     "created": "", "expires": ""}\n'
     '    if allow is None:',
     ),
    ("allow-not-bound-to-the-account", SHARING,
     '        " WHERE g.session_id=? AND g.recipient_id=?"',
     '        " WHERE g.session_id=? AND (g.recipient_id=? OR 1=1)"',
     ),
    ("revoked-allow-still-opens", SHARING,
     '    if allow["revoked_at"]:\n        why =',
     '    if False:\n        why =',
     ),
    ("expired-allow-still-opens", SHARING,
     '    expired = allow["expires"] <= at',
     '    expired = False',
     ),
    ("consent-withdrawal-does-not-end-allows", SHARING,
     '    if withdrawn is not None and not (expired and allow["expires"] <= withdrawn):',
     '    if False:',
     ),
    ("unticked-acts-allowed", ROUTES,
     '    if not allow["allows"].get(act):',
     '    if False:',
     ),
    ("last-check-before-release-dropped", ROUTES,
     '        allow = _gate(rc, sid, act)\n        sharing.record_look(rc.db, allow, act, counts=counts, ip=rc.ip)',
     '        allow = sharing._allow_dict(rc.db.execute("SELECT * FROM interview_allows WHERE session_id=? AND recipient_id=?'
     ' ORDER BY created DESC", (sid, rc.user.id)).fetchone())\n'
     '        sharing.record_look(rc.db, allow, act, counts=counts, ip=rc.ip)',
     ),
    ("look-not-recorded", ROUTES,
     '        sharing.record_look(rc.db, allow, act, counts=counts, ip=rc.ip)',
     '        pass',
     ),
    ("note-not-recorded", ROUTES,
     '        sharing.record_look(rc.db, allow, "annotate", ip=rc.ip)',
     '        pass',
     ),
    ("close-not-recorded", ROUTES,
     '        sharing.record_look(rc.db, allow, "close", ip=rc.ip)',
     '        pass',
     ),
    ("look-not-listed-for-the-owner", SHARING,
     '            "INSERT INTO interview_looks(seq, owner_id) VALUES(?,?)",\n            (seq, allow["owner_id"]),',
     '            "INSERT INTO interview_looks(seq, owner_id) SELECT ?,? WHERE 1=0",\n            (seq, allow["owner_id"]),',
     ),
    ("looks-list-not-owner-scoped", SHARING,
     '        f" WHERE k.owner_id=? AND a.subject_user_id=? AND a.action IN ({marks})"',
     '        f" WHERE (k.owner_id=? OR 1=1) AND (a.subject_user_id=? OR 1=1) AND a.action IN ({marks})"',
     ),
    ("look-filed-under-the-recipient", SHARING,
     '        subject_user_id=allow["owner_id"],',
     '        subject_user_id=allow["recipient_id"],',
     ),
    ("look-detail-carries-content", ROUTES,
     '    allow = _release(rc, sid, "read",\n                     {"turns": len(turns), "notes": len(reviews)})',
     '    allow = _release(rc, sid, "read",\n                     {"turns": len(turns), "notes": len(reviews),\n'
     '                      "topic": "-".join(sess["topic"].split())})',
     ),
    ("lookup-without-consent", ROUTES,
     '    rc.consent.require(sharing.CONSENT_SCOPE)\n    person = _find_person(rc, rc.json().get("code"))',
     '    person = _find_person(rc, rc.json().get("code"))',
     ),
    ("nameable-role-dropped", SHARING,
     '    return bool(acct and acct["active"] and acct["role"] in recipient_ROLES)',
     '    return bool(acct and acct["active"])',
     ),
    ("disabled-account-keeps-access", SHARING,
     '            "active": not row["disabled"] and gone is None}',
     '            "active": True}',
     ),
    ("stop-not-owner-scoped", SHARING,
     '        "SELECT * FROM interview_allows WHERE id=? AND owner_id=?",\n        (allow_id, owner_id),',
     '        "SELECT * FROM interview_allows WHERE id=?",\n        (allow_id,),',
     ),
    ("wrong-code-limit-dropped", SHARING,
     '        if len(_recent_tries(asker_id, at)) >= LOOKUP_TRIES:',
     '        if False:',
     ),
    ("reallow-does-not-replace", SHARING,
     '                " ended_reason=\'replaced\' WHERE id=? AND owner_id=?",',
     '                " ended_reason=\'replaced\' WHERE id=? AND owner_id=? AND 1=0",',
     ),
    ("allow-made-before-its-record", ROUTES,
     '    with db_mod.tx(rc.db):\n        try:\n            allow = sharing.create_allow(',
     '    if True:\n        try:\n            allow = sharing.create_allow(',
     ),
    ("stop-of-a-held-allow-not-recorded", SHARING,
     'STOPPABLE = ("active", "person_unavailable")',
     'STOPPABLE = ("active",)',
     ),
    ("share-cap-dropped", SHARING,
     '        if live >= MAX_LIVE_PER_SESSION:',
     '        if False:',
     ),
    ("duration-cap-dropped", SHARING,
     '    if not (1 <= v <= MAX_DAYS):',
     '    if not (1 <= v):',
     ),
    ("stop-needs-consent", ROUTES,
     '    try:\n        before = sharing.get_allow(rc.db, owner_id=rc.user.id,',
     '    rc.consent.require(sharing.CONSENT_SCOPE)\n    try:\n        before = sharing.get_allow(rc.db, owner_id=rc.user.id,',
     ),
    ("notice-migration-skipped", SHARING,
     "       SELECT c.user_id, 'named_person' FROM consents c\n        WHERE c.scope='share_clinician' AND c.allowed=1",
     "       SELECT c.user_id, 'named_person' FROM consents c\n        WHERE c.scope='share_clinician' AND c.allowed=1 AND 1=0",
     ),
]


def build_copy(dest):
    shutil.copytree(os.path.join(ALPHA, "balm"), os.path.join(dest, "balm"),
                    ignore=shutil.ignore_patterns("__pycache__"))
    os.makedirs(os.path.join(dest, "tests", "lanes"))
    shutil.copytree(HERE, os.path.join(dest, "tests", "lanes", "interview"),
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
            [VENV_PY, "-m", "pytest", os.path.join("tests", "lanes", "interview"),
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
    only = set(sys.argv[1:])
    for name, rel, old, new in MUTANTS:
        if only and name not in only:
            continue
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
