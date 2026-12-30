"""Mutation kit for the genomics lane (CONTRACT §11; pattern from V-IMAGING).

7 mutants on the security/consent/audit/timeline/privacy guards. Each is
applied on a PRIVATE cp -R copy of the tree under ROOT/tmp/V-GENOMICS (never
in place) and must be KILLED by its killer test(s). The last mutant re-adds
the decrypted-temp-file spool that job_parse used to do; the marker-scan
privacy test must catch it.

Run:  cd <ROOT> && .venv/bin/python tests/lanes/genomics/mutants.py
Exit code 0 iff every mutant is killed.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path("<ROOT>")
VENV_PY = ROOT / ".venv" / "bin" / "python"

# (name, file-under-root, exact old text, replacement text, killer pytest node)
MUTANTS = [
    (
        "consent-store",
        "balm/lanes/genomics/routes.py",
        '''def h_upload(rc):
    consent_mod.require(rc, "store")
    files = rc.files()''',
        '''def h_upload(rc):
    files = rc.files()''',
        "tests/lanes/genomics/test_genomics_api.py::test_store_consent_required_for_upload",
    ),
    (
        "variants-isolation",
        "balm/lanes/genomics/routes.py",
        '''    q = "SELECT * FROM genomics_variants WHERE user_id=?"
    args: list = [rc.user.id]''',
        '''    q = "SELECT * FROM genomics_variants WHERE user_id IS NOT NULL"
    args: list = []''',
        "tests/lanes/genomics/test_genomics_api.py::test_wrong_user_isolation",
    ),
    (
        "ai-consent",
        "balm/lanes/genomics/routes.py",
        '''def h_explain(rc):
    consent_mod.require(rc, "ai_processing")
    consent_mod.require(rc, "literature")''',
        '''def h_explain(rc):
    consent_mod.require(rc, "literature")''',
        "tests/lanes/genomics/test_genomics_api.py::test_explain_needs_ai_and_literature_consent",
    ),
    (
        "audit-on-pgx",
        "balm/lanes/genomics/routes.py",
        '''    rc.audit("genomics.pgx_run", target_type="genomics_pgx", target_id=report_id,''',
        '''    rc.audit("genomics.pgx", target_type="genomics_pgx", target_id=report_id,''',
        "tests/lanes/genomics/test_genomics_api.py::test_audit_rows_written",
    ),
    (
        "degraded-ai-surfacing",
        "balm/lanes/genomics/routes.py",
        '''        return ok({"degraded": True,''',
        '''        return ok({"degraded": False,''',
        "tests/lanes/genomics/test_genomics_api.py::test_explain_degraded_when_gate_down",
    ),
    (
        "timeline-emission",
        "balm/lanes/genomics/routes.py",
        '''    timeline_mod.emit(ctx.user_id, card="genomics", kind="file_ingested",''',
        '''    timeline_mod.emit(ctx.user_id, card="genomics", kind="file_ready",''',
        "tests/lanes/genomics/test_genomics_api.py::test_timeline_events_emitted",
    ),
    (
        "plaintext-spool",
        "balm/lanes/genomics/routes.py",
        '''    data = ctx.blobs.get(ctx.user_id, row["blob_id"])''',
        '''    data = ctx.blobs.get(ctx.user_id, row["blob_id"])
    import tempfile as _tf
    _fd, _spool = _tf.mkstemp(prefix="gen-spool-", dir=data_dir)
    os.write(_fd, data)
    os.close(_fd)''',
        "tests/lanes/genomics/test_privacy.py::test_no_plaintext_on_disk",
    ),
]


def run_mutant(name: str, rel: str, old: str, new: str, killer: str) -> tuple[bool, str]:
    tmp = Path(tempfile.mkdtemp(prefix=f"vg-mut-{name}-",
                                dir=str(ROOT / "tmp" / "V-GENOMICS")))
    try:
        (tmp / "balm").mkdir()
        shutil.copytree(ROOT / "balm", tmp / "balm", dirs_exist_ok=True)
        (tmp / "tests").mkdir()
        shutil.copytree(ROOT / "tests" / "lanes" / "genomics",
                        tmp / "tests" / "lanes" / "genomics", dirs_exist_ok=True)
        shutil.copy(ROOT / "pyproject.toml", tmp / "pyproject.toml")
        target = tmp / rel
        src = target.read_text()
        if src.count(old) != 1:
            return False, f"anchor not unique ({src.count(old)} matches)"
        target.write_text(src.replace(old, new))
        proc = subprocess.run(
            [str(VENV_PY), "-m", "pytest", *killer.split(), "-q", "--no-header", "-x"],
            cwd=tmp, capture_output=True, text=True, timeout=600,
        )
        lines = (proc.stdout or "").strip().splitlines()
        verdict = next((l for l in reversed(lines)
                        if "failed" in l or "passed" in l or "error" in l),
                       f"rc={proc.returncode}")
        killed = proc.returncode != 0
        return killed, verdict
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    ok = True
    print(f"genomics mutation kit: {len(MUTANTS)} mutants\n")
    for name, rel, old, new, killer in MUTANTS:
        killed, info = run_mutant(name, rel, old, new, killer)
        print(f"{'KILLED' if killed else 'SURVIVED'}  {name:24s} killer={killer.split('::')[-1]}")
        print(f"         {info}")
        ok = ok and killed
    print("\nRESULT:", "all mutants killed" if ok else "AT LEAST ONE MUTANT SURVIVED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
