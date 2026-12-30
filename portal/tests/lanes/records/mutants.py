"""Mutation kit for the records lane (CONTRACT §11, E11).

17 mutants over the security/consent/ownership/custody guards, the quote
guard on model entries and the hostile-document refusals; each applied
to a PRIVATE cp -R copy (never in place) and killed by the lane's pytest
suite.

    .venv/bin/python tests/lanes/records/mutants.py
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
    ("item-ownership-dropped",
     "balm/lanes/records/engine.py",
     '"SELECT * FROM records_items WHERE id=? AND user_id=?",',
     '"SELECT * FROM records_items WHERE id=?",',
     ),
    ("document-ownership-dropped",
     "balm/lanes/records/engine.py",
     '"SELECT * FROM records_documents WHERE id=? AND user_id=?",',
     '"SELECT * FROM records_documents WHERE id=?",',
     ),
    ("consent-store-dropped",
     "balm/lanes/records/routes.py",
     '    rc.consent.require("store")\n    body = rc.json()\n    doc_id = body.get("document_id") or None',
     '    if False:\n        rc.consent.require("store")\n    body = rc.json()\n    doc_id = body.get("document_id") or None',
     ),
    ("code-shape-validation-dropped",
     "balm/lanes/records/engine.py",
     "    if not rx.fullmatch(c):",
     "    if False:",
     ),
    ("upload-disguise-check-dropped",
     "balm/lanes/records/routes.py",
     "    if _disguised(name, mime, sniffed):",
     "    if False:",
     ),
    ("proposal-ownership-dropped",
     "balm/lanes/records/engine.py",
     "        row = self._doc_row(did) if did else None\n        if row is None:\n            raise NotFound(\"no such proposal\")",
     "        row = self.con.execute(\"SELECT * FROM records_documents WHERE id=?\", (did,)).fetchone()\n"
     "        if row is None:\n            raise NotFound(\"no such proposal\")",
     ),
    ("quote-guard-dropped",
     "balm/lanes/records/understand.py",
     "        if not quote_in(quote, text_norm):\n            drop(\"quote_not_in_document\")\n            continue",
     "        if False:\n            drop(\"quote_not_in_document\")\n            continue",
     ),
    ("name-guard-dropped",
     "balm/lanes/records/understand.py",
     "        if not name_in(name, quote):",
     "        if False:",
     ),
    ("confirm-store-consent-dropped",
     "balm/lanes/records/routes.py",
     "    rc.consent.require(\"store\")\n    store = _store(rc)\n    try:\n        p = store.get_proposal(rc.path[\"proposal_id\"])\n    except engine.NotFound as e:\n        raise NotFoundE(str(e)) from e\n    if p[\"status\"] != \"pending\":",
     "    store = _store(rc)\n    try:\n        p = store.get_proposal(rc.path[\"proposal_id\"])\n    except engine.NotFound as e:\n        raise NotFoundE(str(e)) from e\n    if p[\"status\"] != \"pending\":",
     ),
    ("ai-consent-ignored-when-reading",
     "balm/lanes/records/reader.py",
     "    use_ai = bool(ctx.payload.get(\"ai\", True)) and consent_mod.is_allowed(user_id, \"ai_processing\")",
     "    use_ai = bool(ctx.payload.get(\"ai\", True))",
     ),
    ("xml-entity-refusal-dropped",
     "balm/core/docread.py",
     "    parser.EntityDeclHandler = forbid\n",
     "",
     ),
    ("zip-ratio-rule-dropped",
     "balm/core/docread.py",
     "        if stated > ZIP_RATIO_FREE + ZIP_MAX_RATIO * len(data):",
     "        if False:",
     ),
    ("stored-page-served-as-a-page",
     "balm/lanes/records/routes.py",
     "    if mime not in _SAFE_DOWNLOAD_MIMES:",
     "    if False:",
     ),
    ("timeline-emit-dropped",
     "balm/lanes/records/routes.py",
     "def _emit(rc, item: dict, title: str, *, kind: str | None = None,\n"
     "          ref_id: str | None = None) -> None:\n    rc.timeline.emit(",
     "def _emit(rc, item: dict, title: str, *, kind: str | None = None,\n"
     "          ref_id: str | None = None) -> None:\n    if False:\n"
     "        rc.timeline.emit(",
     ),
    ("fhir-entry-cap-dropped",
     "balm/lanes/records/engine.py",
     "    if len(entries) > FHIR_MAX_ENTRIES:",
     "    if False:",
     ),
    ("export-audit-dropped",
     "balm/lanes/records/routes.py",
     '    rc.audit("records.export", target_type="records",',
     '    if False:\n        rc.audit("records.export", target_type="records",',
     ),
    ("value-size-cap-dropped",
     "balm/lanes/records/engine.py",
     '    if len(enc.encode("utf-8")) > VALUE_MAX_BYTES:',
     '    if False:',
     ),
]


def build_copy(dest):
    shutil.copytree(os.path.join(ALPHA, "balm"), os.path.join(dest, "balm"),
                    ignore=shutil.ignore_patterns("__pycache__"))
    os.makedirs(os.path.join(dest, "tests", "lanes"))
    shutil.copytree(HERE, os.path.join(dest, "tests", "lanes", "records"),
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
            [VENV_PY, "-m", "pytest", os.path.join("tests", "lanes",
                                                   "records"),
             "-q", "--no-header", "-p", "no:cacheprovider",
             "--rootdir", tmp],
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
        sys.stdout.write(f"running {name} ... ")
        sys.stdout.flush()
        res = run_one(name, rel, old, new)
        print(res[1], "|", res[2])
        results.append(res)
    ok = all(r[1] == "KILLED" for r in results)
    print(f"\n{sum(r[1] == 'KILLED' for r in results)}/{len(results)} killed")
    if not ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
