"""Every kind of stored file says whether it is a record or a bundle (bug scan 2026-11-22, S8).

A bundle (an evidence pack) is made of other stored files. Code that gathers
"all of a person's stored files" to hand on must leave bundles out
(`balm.core.blobs.records_only`), or a record deleted after the bundle was
built travels inside it. This test fails when a new kind is stored without
being put on one of the two lists, so the choice is made on purpose."""
from __future__ import annotations

import ast
from pathlib import Path

from balm.core import blobs

REPO = Path(__file__).resolve().parents[2]

# Stored files that are a person's records or their own recordings.
RECORD_KINDS = {
    "dicom", "dicom_frame",
    "labs_report",
    "records_doc",
    "records_text",  # the text BALM read from one document; replaced and deleted with it
    "visit",
    "genomics", "genomics_pgx", "genomics_rna", "genomics_rna_cmp",
    "onboard_audio",
}


def _stored_kinds() -> dict[str, list[str]]:
    """kind -> where it is stored, for every `<something>.blobs.put(user, "<kind>", ...)`
    and `blobs.put(...)` under balm/. A kind that is not a plain string is
    reported as '<file>:<line>' so it cannot slip through unclassified."""
    found: dict[str, list[str]] = {}
    for path in sorted((REPO / "balm").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        names = {}
        for node in ast.walk(tree):  # module-level NAME = "kind" constants
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) \
                    and isinstance(node.value.value, str):
                for t in node.targets:
                    if isinstance(t, ast.Name):
                        names[t.id] = node.value.value
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "put"):
                continue
            owner = node.func.value
            owner_name = owner.attr if isinstance(owner, ast.Attribute) else getattr(owner, "id", "")
            if owner_name not in ("blobs", "_blobs", "blob_store"):
                continue
            where = f"{path.relative_to(REPO)}:{node.lineno}"
            arg = node.args[1] if len(node.args) > 1 else next(
                (k.value for k in node.keywords if k.arg == "kind"), None)
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                kind = arg.value
            elif isinstance(arg, ast.Name) and arg.id in names:
                kind = names[arg.id]
            else:
                kind = f"<not a plain string at {where}>"
            found.setdefault(kind, []).append(where)
    return found


def test_every_stored_kind_is_a_record_or_a_bundle():
    stored = _stored_kinds()
    assert stored, "no blobs.put call found: the scan is broken"
    unclassified = {k: v for k, v in stored.items()
                    if k not in RECORD_KINDS and k not in blobs.BUNDLE_KINDS}
    assert not unclassified, (
        "a kind of stored file is on neither list. If it is made by bundling other stored "
        "files, add it to balm.core.blobs.BUNDLE_KINDS; otherwise to RECORD_KINDS here: "
        f"{unclassified}")
    assert not (RECORD_KINDS & blobs.BUNDLE_KINDS)


def test_records_only_drops_bundles_and_keeps_the_order():
    class M:
        def __init__(self, kind):
            self.kind = kind
    metas = [M("records_doc"), M("proof_pack"), M("dicom"), M("proof_pack"), M("visit")]
    assert [m.kind for m in blobs.records_only(metas)] == ["records_doc", "dicom", "visit"]
    assert "proof_pack" in blobs.BUNDLE_KINDS


def test_nothing_gathers_every_stored_file_without_saying_what_it_does_with_bundles():
    """`blobs.list(<user>)` returns bundles too. Each caller either passes the
    result through `records_only` or is on this list with the reason."""
    may_see_bundles = {
        # the store itself, deletion of an account, and the operator's tools handle every file
        "balm/core/blobs.py", "balm/core/auth.py", "balm/core/cli.py",
    }
    offenders = []
    for path in sorted((REPO / "balm").rglob("*.py")):
        rel = str(path.relative_to(REPO))
        if rel in may_see_bundles:
            continue
        text = path.read_text(encoding="utf-8")
        tree = ast.parse(text)
        wrapped = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) == "records_only":
                for inner in ast.walk(node):
                    if isinstance(inner, ast.Call) and isinstance(inner.func, ast.Attribute) and inner.func.attr == "list":
                        wrapped.add(id(inner))
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "list"):
                continue
            owner = node.func.value
            owner_name = owner.attr if isinstance(owner, ast.Attribute) else getattr(owner, "id", "")
            if owner_name not in ("blobs", "_blobs", "blob_store") or id(node) in wrapped:
                continue
            line = text.splitlines()[node.lineno - 1]
            if "kind" in line or "bundle" in line.lower():  # filters by kind on the same line
                continue
            offenders.append(f"{rel}:{node.lineno}: {line.strip()}")
    assert not offenders, "\n".join(offenders)
