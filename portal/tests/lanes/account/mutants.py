"""V-ACCOUNT mutation kit (CONTRACT §11).

Each mutant patches a security-relevant guard on a PRIVATE cp -R copy under
TMPDIR (never in place) and must be killed by `pytest tests/lanes/account`.

Run:  ROOT/.venv/bin/python tests/lanes/account/mutants.py
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
VENV_PY = os.path.join(ROOT, ".venv", "bin", "python")

MUTANTS = [
    {
        "name": "owns-event-always-true",
        "guard": "proof route verifies the event's subject is the caller before "
                 "touching the anchor lane (404, never 403/leak)",
        "file": "balm/lanes/account/routes.py",
        "find": "    return bool(rows) and rows[0][\"seq\"] == seq",
        "replace": "    return True",
    },
    {
        "name": "staff-actor-role-ignored",
        "guard": "clinician/admin actors are labelled with their real role + "
                 "display name (who touched my data, honestly)",
        "file": "balm/lanes/account/engine.py",
        "find": "    role = row.get(\"role\") or \"member\"",
        "replace": "    role = \"member\"",
    },
    {
        "name": "collapse-disabled",
        "guard": "runs of own actions are collapsed into groups (view-model "
                 "integrity; others' actions never collapse)",
        "file": "balm/lanes/account/engine.py",
        "find": "        if len(run) >= min_run:",
        "replace": "        if False:",
    },
    {
        "name": "consent-scope-dropped",
        "guard": "consent screen texts cover every scope, versioned",
        "file": "balm/lanes/account/engine.py",
        "find": "CONSENT_TEXTS_ORDER = (\"store\", \"ai_processing\", \"literature\", \"swarm\",\n                       \"share_clinician\", \"meds_web_lookup\")",
        "replace": "CONSENT_TEXTS_ORDER = (\"store\", \"ai_processing\", \"literature\",\n                       \"share_clinician\", \"meds_web_lookup\")",
    },
    {
        "name": "export-download-once-hidden",
        "guard": "export status reports 'downloaded' once the one-time download "
                 "is used (no stale download link)",
        "file": "balm/lanes/account/engine.py",
        "find": "    if status == \"done\" and job.id in downloaded_job_ids:",
        "replace": "    if False:",
    },
    {
        "name": "page-trim-removed",
        "guard": "history paging never shows the +1 prefetch row (no overlap "
                 "between pages)",
        "file": "balm/lanes/account/routes.py",
        "find": "    shown = filtered[:limit]  # never show the +1 prefetch row",
        "replace": "    shown = filtered  # mutant: prefetch row leaks into the page",
    },
]


def _make_copy(tag: str) -> str:
    tmp = tempfile.mkdtemp(prefix=f"vaccount-mut-{tag}-",
                           dir=os.environ.get("TMPDIR") or None)
    shutil.copytree(os.path.join(ROOT, "balm"), os.path.join(tmp, "balm"),
                    ignore=shutil.ignore_patterns("__pycache__"))
    dst_tests = os.path.join(tmp, "tests", "lanes", "account")
    os.makedirs(os.path.dirname(dst_tests), exist_ok=True)
    shutil.copytree(HERE, dst_tests, ignore=shutil.ignore_patterns("__pycache__"))
    # make the copy self-rooted: without this, pytest walks UP from the copy,
    # finds ROOT's pyproject.toml (pythonpath=["."]) and imports the ORIGINAL
    # balm instead of the mutated one.
    shutil.copy(os.path.join(ROOT, "pyproject.toml"),
                os.path.join(tmp, "pyproject.toml"))
    return tmp


def apply_mutant(copy_root: str, mutant: dict) -> None:
    path = os.path.join(copy_root, mutant["file"])
    with open(path, encoding="utf-8") as f:
        src = f.read()
    n = src.count(mutant["find"])
    if n != 1:
        raise RuntimeError(
            f"mutant {mutant['name']!r}: find-string occurs {n}x (want 1) in "
            f"{mutant['file']}")
    with open(path, "w", encoding="utf-8") as f:
        f.write(src.replace(mutant["find"], mutant["replace"]))


def run_mutant(mutant: dict) -> tuple[bool, str]:
    copy_root = _make_copy(mutant["name"])
    try:
        apply_mutant(copy_root, mutant)
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONPATH"] = copy_root  # belt+braces: mutated tree wins imports
        proc = subprocess.run(
            [VENV_PY, "-m", "pytest", "tests/lanes/account", "-q", "-x",
             "--no-header", "-p", "no:cacheprovider"],
            cwd=copy_root, env=env, capture_output=True, text=True,
            timeout=420,
        )
        tail = (proc.stdout or "").strip().splitlines()
        summary = next((l for l in reversed(tail) if l.strip()), "")
        killed = proc.returncode != 0
        return killed, summary
    finally:
        shutil.rmtree(copy_root, ignore_errors=True)


def main(argv: list[str]) -> int:
    names = [a for a in argv[1:] if not a.startswith("-")]
    todo = [m for m in MUTANTS if not names or m["name"] in names]
    killed_count = 0
    print(f"mutants: {len(todo)} planned")
    for m in todo:
        killed, summary = run_mutant(m)
        killed_count += 1 if killed else 0
        print(f"{'KILLED' if killed else 'SURVIVED'}  {m['name']:<28} {summary}")
    print(f"result: {killed_count}/{len(todo)} killed")
    return 0 if killed_count == len(todo) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
