"""Mutation kit for the Ask lane (CONTRACT §11).

Mutants over the guards that matter here: who may read a conversation, the
consents, the emergency rules, the refusal rules, the no-guessing guard, what
may be read from the other cards, and the seal. Each is applied to a PRIVATE
copy (never in place) and must be killed by the lane's pytest suite.

    TMPDIR=/tmp/x .venv/bin/python tests/lanes/ask/mutants.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.abspath(os.path.dirname(__file__))
ALPHA = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
VENV_PY = os.path.join(ALPHA, ".venv", "bin", "python")
ROUTES = "balm/lanes/ask/routes.py"
STORE = "balm/lanes/ask/store.py"
GUARD = "balm/lanes/ask/guard.py"
ANSWER = "balm/lanes/ask/answer.py"
EMERGENCY = "balm/lanes/ask/emergency.py"
CORPUS = "balm/lanes/ask/corpus.py"
INTENT = "balm/lanes/ask/intent.py"

# (name, relative file, unique old text, mutant text)
MUTANTS = [
    ("identity-override", ROUTES,
     "    return store.Store(rc.user.id, rc.db, rc.ukey)",
     "    return store.Store(rc.query.get(\"user_id\") or rc.user.id, rc.db, rc.ukey)"),
    ("thread-ownership-dropped", STORE,
     '"SELECT * FROM ask_turns WHERE thread_id=? AND user_id=? ORDER BY created, rowid",',
     '"SELECT * FROM ask_turns WHERE thread_id=? AND ?<>\'\' ORDER BY created, rowid",'),
    ("turn-delete-ownership-dropped", STORE,
     '"SELECT id, thread_id FROM ask_turns WHERE id=? AND user_id=?",',
     '"SELECT id, thread_id FROM ask_turns WHERE id=? AND ?<>\'\'",'),
    ("thread-delete-ownership-dropped", STORE,
     '"DELETE FROM ask_turns WHERE thread_id=? AND user_id=?",',
     '"DELETE FROM ask_turns WHERE thread_id=? AND ?<>\'\'",'),
    ("follow-up-into-anyones-thread", STORE,
     "                if n == 0:\n                    raise NotFound(\"not found\")",
     "                if False:\n                    raise NotFound(\"not found\")"),
    ("seal-not-bound-to-owner", STORE,
     '        return f"ask_turn:{turn_id}:{self.uid}"',
     '        return f"ask_turn:{turn_id}"'),
    ("consent-checked-only-after-reading", ROUTES,
     "    for scope in REQUIRED_CONSENTS:\n        rc.consent.require(scope)\n    prior = None",
     "    prior = None"),
    ("emergency-refused-for-a-bad-thread", ROUTES,
     "        except (store.NotFound, store.ThreadFull):\n            saved = st.add(None, turn_body)",
     "        except (store.NotFound, store.ThreadFull) as e:\n            raise NotFoundE(\"not found\") from e"),
    ("full-thread-found-only-after-the-model-call", ROUTES,
     "        if len(turns) >= store.THREAD_TURNS:\n            _guard(_full)\n",
     ""),
    ("consent-not-rechecked-before-the-model", ANSWER,
     "    if check_consent is not None:\n        check_consent()\n",
     ""),
    ("cross-card-consent-not-needed", ROUTES,
     'REQUIRED_CONSENTS = ("store", "ai_processing", "swarm")',
     'REQUIRED_CONSENTS = ("store", "ai_processing")'),
    ("overview-reads-without-consent", ROUTES,
     "    if consents[READ_CONSENT]:\n        try:",
     "    if True:\n        try:"),
    ("switched-off-card-still-read", ROUTES,
     "             if lane.id in corpus.CARD_TITLES and (offered is None or lane.id in offered)]",
     "             if lane.id in corpus.CARD_TITLES]"),
    ("two-questions-at-once", ROUTES,
     "        if uid in _BUSY:\n            raise RateLimited",
     "        if False:\n            raise RateLimited"),
    ("emergency-still-calls-the-model", ANSWER,
     "    return bool(found[\"asks_records\"]) and intent.classify(question) is None",
     "    return True"),
    ("self-harm-can-be-past", EMERGENCY,
     'ALWAYS_NOW = ("self_harm",)',
     "ALWAYS_NOW = ()"),
    ("past-frame-hides-now", EMERGENCY,
     "    past = bool(_PAST.search(text)) and not _NOW.search(text)",
     "    past = bool(_PAST.search(text))"),
    ("denial-not-honoured", EMERGENCY,
     "                if cat not in NEVER_NEGATED and _DENIED.search(text[:m.start()]):\n                    continue\n",
     ""),
    ("advice-not-declined", INTENT,
     "CLASSES = (ADVICE, PREDICTION, DIAGNOSIS)",
     "CLASSES = (PREDICTION, DIAGNOSIS)"),
    ("guard-uncited-sentence-kept", GUARD,
     "    if not cited:\n        return Verdict(False, NO_SOURCE)\n",
     ""),
    ("guard-numbers-not-checked", GUARD,
     "    bad_numbers = [n for n in _numbers(rest) if n not in support.numbers]",
     "    bad_numbers = []"),
    ("guard-dates-not-checked", GUARD,
     "    bad_dates = [d for d in stated if not _date_carried(d, support.dates)]",
     "    bad_dates = []"),
    ("guard-words-not-checked", GUARD,
     "        if not support.has_word(w):\n            bad_words.append(w)",
     "        pass"),
    ("guard-advice-kept", GUARD,
     "    if _DIRECTIVE.search(low):\n        return Verdict(False, ADVICE)\n",
     ""),
    ("guard-dropped-negation-unnoticed", GUARD,
     "            if support.only_denied(w) and not _denied(tokens, i, NEG_REACH + 1):\n                flipped.append(w)",
     "            pass"),
    ("guard-condition-stated-about-the-person", GUARD,
     "    if _ABOUT_YOU.search(low) or _ASSERTS.search(low):",
     "    if _ABOUT_YOU.search(low):"),
    ("guard-day-of-month-counts-as-number", GUARD,
     "        self.numbers = set(_numbers(rest))   # dates are taken out first: a day of the month is not a dose",
     "        self.numbers = set(_numbers(text.lower()))"),
    ("guard-unknown-key-accepted", GUARD,
     "            if key in by_key and key not in keys:",
     "            if key and key not in keys:"),
    ("missing-parts-may-say-anything", GUARD,
     "            if s in ALLOW or s in asked or any(_same(s, a) for a in asked):\n                continue\n            ok = False",
     "            continue"),
    ("unreviewed-image-read-used", CORPUS,
     "            if not did or d.get(\"reviewed\") is not True or not swarm_sources._is_ai_draft(d):  # noqa: SLF001",
     "            if not did or not swarm_sources._is_ai_draft(d):  # noqa: SLF001"),
    ("ai-text-not-marked", CORPUS,
     "                          ai=True, open_type=\"run\", open_id=rid))",
     "                          ai=False, open_type=\"run\", open_id=rid))"),
    ("dropped-text-leaks-into-the-turn", GUARD,
     '    return kept, {"count": sum(reasons.values()), "reasons": reasons}',
     '    return kept, {"count": sum(reasons.values()), "reasons": reasons, "texts": [str(x) for x in sentences]}'),
    ("failed-answer-still-saved", ROUTES,
     "        except answer.Unreadable:\n            raise ApiError(\"ai_unusable\", 503, \"The AI's answer could not be read. Please try again.\") from None",
     "        except answer.Unreadable:\n            turn_body = answer.ask(question, corpus=None, ai=rc.ai, user_id=uid, today=today)"),
    ("question-text-in-the-audit", ROUTES,
     '        "outcome": turn_body["outcome"],\n        "class"',
     '        "outcome": turn_body["outcome"], "q": question[:60],\n        "class"'),
]


def build_copy(dest):
    shutil.copytree(os.path.join(ALPHA, "balm"), os.path.join(dest, "balm"),
                    ignore=shutil.ignore_patterns("__pycache__"))
    os.makedirs(os.path.join(dest, "tests", "lanes"))
    shutil.copytree(HERE, os.path.join(dest, "tests", "lanes", "ask"),
                    ignore=shutil.ignore_patterns("__pycache__"))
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
            [VENV_PY, "-m", "pytest", os.path.join("tests", "lanes", "ask"),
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
        print(f"{status:11} {name:40} {detail}")
        if status != "KILLED":
            ok = False
    print()
    print(f"{sum(1 for r in results if r[1] == 'KILLED')}/{len(results)} mutants killed")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
