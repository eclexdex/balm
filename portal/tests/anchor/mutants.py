"""Mutation kit for the anchor lane (CONTRACT §11).

Every mutant is a security-relevant guard; each is applied to a PRIVATE
copy of the tree (cp -R into a temp dir, never in place) and must be killed
by the targeted pytest selection. Run:

    .venv/bin/python tests/anchor/mutants.py
"""
import os
import hashlib
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.abspath(os.path.dirname(__file__))
ALPHA = os.path.abspath(os.path.join(HERE, "..", ".."))
VENV_PY = os.path.join(ALPHA, ".venv", "bin", "python")

# (name, relative file, unique old text, mutant text, pytest target)
MUTANTS = [
    ("leaf-prefix-swap",
     "balm/anchor/merkle.py",
     'LEAF_PREFIX = b"\\x00"',
     'LEAF_PREFIX = b"\\x01"',
     "tests/anchor/test_merkle.py"),
    ("node-prefix-swap",
     "balm/anchor/merkle.py",
     'NODE_PREFIX = b"\\x01"',
     'NODE_PREFIX = b"\\x00"',
     "tests/anchor/test_merkle.py"),
    ("split-rule-power-of-two",
     "balm/anchor/merkle.py",
     "k = 1 << ((n - 1).bit_length() - 1)",
     "k = 1 << (n.bit_length() - 1)",
     "tests/anchor/test_merkle.py"),
    ("payload-byte-order",
     "balm/anchor/payload.py",
     'root + to_seq.to_bytes(8, "big")',
     'root + to_seq.to_bytes(8, "little")',
     "tests/anchor/test_payload.py"),
    ("payload-magic",
     "balm/anchor/payload.py",
     'MAGIC = b"BALM"',
     'MAGIC = b"BLAM"',
     "tests/anchor/test_payload.py"),
    ("proof-ownership-check",
     "balm/anchor/service.py",
     "if row is None or row.subject_user_id != caller_user_id:",
     "if row is None or row.subject_user_id == caller_user_id:",
     "tests/anchor/test_proof.py"),
    ("broadcast-mode-gate",
     "balm/anchor/service.py",
     "if settings.mode != \"prepare\":\n        if transports is None:",
     "if False:\n        if transports is None:",
     "tests/anchor/test_service.py"),
    ("key-mode-gate",
     "balm/anchor/keys.py",
     "if mode != KEY_MODE:",
     "if mode not in (KEY_MODE, 0o640):",
     "tests/anchor/test_service.py"),
    ("sighash-flag",
     "balm/anchor/bsvtx.py",
     "SIGHASH_FLAG = SIGHASH.ALL_FORKID  # 0x41: SIGHASH_ALL | SIGHASH_FORKID",
     "SIGHASH_FLAG = SIGHASH.ALL  # mutant: FORKID dropped",
     "tests/anchor/test_bsvtx.py"),
    ("verifier-accepts-any-root",
     "balm/anchor/verify_proof.py",
     "if not verify_path(leaf, leaf_index, tree_size, path, root):",
     "if False and not verify_path(leaf, leaf_index, tree_size, path, root):",
     "tests/anchor/test_proof.py"),
    ("anchor-tail-skip",
     "balm/anchor/service.py",
     "if all(l.action.startswith(\"anchor.\") for l in leaves):",
     "if False:  # E5 rule removed: idle runs re-anchor their own tail",
     "tests/anchor/test_service.py"),
    ("crypto-before-open",
     "balm/anchor/cli.py",
     "core_crypto.configure(settings.master_key_file)\n    core_db.open(db_path)",
     "core_db.open(db_path)\n    core_crypto.configure(settings.master_key_file)",
     "tests/anchor/test_cli.py::TestRunOnceCoreDb::test_crypto_is_configured_before_database_open"),
    ("keyless-poster-gate",
     "balm/anchor/broadcast.py",
     "if http is None:\n        _default_http_post()  # gate before any key read/signing",
     "if False:\n        _default_http_post()  # gate before any key read/signing",
     "tests/anchor/test_production_safety.py::test_real_transport_requires_reviewed_authenticated_poster"),
    ("fee-rate-cap",
     "balm/anchor/bsvtx.py",
     "MAX_FEE_SAT_PER_KB = 1000",
     "MAX_FEE_SAT_PER_KB = 100000",
     "tests/anchor/test_production_safety.py::test_amount_fee_outpoint_caps_before_any_signing"),
]


def build_copy(dest):
    # Copy ONLY the owned code zones. Core/testing are resolved read-only from
    # the original package path, never copied/mutated in the shared studio.
    os.makedirs(os.path.join(dest, "balm", "lanes"))
    for package, original in (("balm", os.path.join(ALPHA, "balm")),
                              ("balm/lanes", os.path.join(ALPHA, "balm", "lanes"))):
        with open(os.path.join(dest, package, "__init__.py"), "w") as f:
            f.write(f"__path__.append({original!r})\n")
    shutil.copytree(os.path.join(ALPHA, "balm", "anchor"), os.path.join(dest, "balm", "anchor"))
    shutil.copytree(os.path.join(ALPHA, "balm", "lanes", "anchor"), os.path.join(dest, "balm", "lanes", "anchor"))
    shutil.copytree(HERE, os.path.join(dest, "tests_anchor_src"))
    os.makedirs(os.path.join(dest, "tests"))
    os.rename(os.path.join(dest, "tests_anchor_src"),
              os.path.join(dest, "tests", "anchor"))
    # keep the private copy self-contained: no tests/core etc. needed
    with open(os.path.join(dest, "pytest.ini"), "w") as f:
        f.write("[pytest]\n")


def run_one(name, rel, old, new, target):
    tmp = tempfile.mkdtemp(prefix=f"mutant-{name}-", dir=os.environ.get("TMPDIR"))
    try:
        build_copy(tmp)
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        env.pop("PYTHONPATH", None)
        argv = [VENV_PY, "-m", "pytest", target, "-q", "--no-header", "-p", "no:cacheprovider", "--rootdir", tmp]
        baseline = subprocess.run(argv, cwd=tmp, capture_output=True, text=True, timeout=120, env=env)
        if baseline.returncode != 0:
            return name, "BASELINE-FAIL", "unmutated private target must pass"
        path = os.path.join(tmp, rel)
        with open(path, "r", encoding="utf-8") as f:
            src = f.read()
        if src.count(old) != 1:
            return name, "NOT-APPLIED", f"old text count {src.count(old)}"
        with open(path, "w", encoding="utf-8") as f:
            f.write(src.replace(old, new))
        r = subprocess.run(argv, cwd=tmp, capture_output=True, text=True, timeout=120, env=env)
        evidence = os.path.join(os.environ["TMPDIR"], "anchor-mutants")
        os.makedirs(evidence, exist_ok=True)
        with open(os.path.join(evidence, name + ".log"), "w") as f:
            f.write(f"baseline_exit={baseline.returncode}\n{baseline.stdout}\nmutant_exit={r.returncode}\n{r.stdout}\n{r.stderr}")
        killed = r.returncode == 1 and re.search(r"\b[1-9][0-9]* failed\b", r.stdout) is not None
        tail = (r.stdout.strip().splitlines() or [""])[-1]
        return name, "KILLED" if killed else "SURVIVED", tail[:100]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    source = {rel: hashlib.sha256(open(os.path.join(ALPHA, rel), "rb").read()).hexdigest() for _, rel, *_ in MUTANTS}
    results = []
    for name, rel, old, new, _target in MUTANTS:
        sys.stdout.write(f"running mutant {name} ... ")
        sys.stdout.flush()
        results.append(run_one(name, rel, old, new, _target))
        print(results[-1][1])
    print()
    ok = True
    for name, status, detail in results:
        print(f"{status:11} {name:26} {detail}")
        if status != "KILLED":
            ok = False
    print()
    unchanged = all(hashlib.sha256(open(os.path.join(ALPHA, rel), "rb").read()).hexdigest() == h for rel, h in source.items())
    print(f"{sum(1 for r in results if r[1] == 'KILLED')}/{len(results)} mutants killed; shared_source_unchanged={unchanged}")
    ok = ok and unchanged
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
