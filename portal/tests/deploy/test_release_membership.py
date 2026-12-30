"""Production release membership boundaries; generated offline archives only."""
import ast
import io
from pathlib import Path
import tarfile

import pytest

from deploy import release

ROOT = Path(__file__).resolve().parents[2]
COMMIT = "a" * 40
QA_MODULE = "balm/testing.py"
BRAND_PATHS = ("static/brand/brand-hero.png", "static/kit/balm-logo.css")
REAL_DRILL = ("deploy/selftest_fixture.py", "deploy/app_probe.py", "deploy/ops.py")


def reviewed_paths():
    return [name for name in (ROOT / "deploy/release-paths.txt").read_text().splitlines()
            if name and not name.startswith("#")]


def source_tree(tmp_path, extra=()):
    source = tmp_path / "source"
    contents = {"balm/__init__.py": b"# synthetic application\n",
                "requirements.lock": b"# synthetic lockfile\n"}
    contents.update({name: b"# synthetic extra module\n" for name in extra})
    for name, content in contents.items():
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    paths = tmp_path / "paths.txt"
    paths.write_text("\n".join(contents) + "\n")
    return source, paths


def manifest_for(contents):
    return {"format": 1, "source_commit": COMMIT,
            "files": {name: {"sha256": release.digest(content), "mode": 0o444}
                      for name, content in contents.items()}}


def matching_archive(tmp_path, extra, mode=0o444):
    contents = {"balm/__init__.py": b"# synthetic application\n",
                "requirements.lock": b"# synthetic lockfile\n", **extra}
    manifest = manifest_for(contents)
    for name in extra:
        manifest["files"][name]["mode"] = mode
    archive = tmp_path / "synthetic-members.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        for name, content in [(release.MANIFEST, release.encoded(manifest)), *contents.items()]:
            info = tarfile.TarInfo(name)
            info.size = len(content)
            info.mode = manifest["files"].get(name, {"mode": 0o444})["mode"]
            tar.addfile(info, io.BytesIO(content))
    return archive, release.digest(archive.read_bytes())


def test_reviewed_allowlist_excludes_shared_qa_harness():
    assert QA_MODULE not in reviewed_paths()


def test_reviewed_allowlist_keeps_upload_sink_runtime_dependency():
    assert "balm/core/upload_sink.py" in reviewed_paths()


def test_reviewed_allowlist_keeps_lifecycle_runtime_dependency():
    assert "balm/lanes/lifecycle.py" in reviewed_paths()


def test_reviewed_allowlist_has_only_two_explicit_brand_additions():
    names = reviewed_paths()
    for name in BRAND_PATHS:
        assert names.count(name) == 1
    assert len(names) == len(set(names))
    assert all(not any(char in name for char in "*?[]") for name in names)
    assert all(release.allowed(name) for name in names)


def test_lens_ships_only_the_reviewed_notice():
    notice = "static/lanes/labs/vendor/THIRD-PARTY.txt"
    assert notice in reviewed_paths() and release.allowed(notice)
    assert not release.allowed("static/lanes/labs/vendor/other.txt")
    assert not release.allowed("static/other/THIRD-PARTY.txt")


def test_release_policy_refuses_shared_qa_harness():
    assert not release.allowed(QA_MODULE)


def test_real_restore_modules_remain_reviewed_without_qa_imports():
    names = reviewed_paths()
    for name in REAL_DRILL:
        assert name in names and release.allowed(name)
        tree = ast.parse((ROOT / name).read_bytes())
        imports = {node.module for node in ast.walk(tree)
                   if isinstance(node, ast.ImportFrom) and node.module}
        imports.update(alias.name for node in ast.walk(tree)
                       if isinstance(node, ast.Import) for alias in node.names)
        assert not any(module == "balm.testing" or module.startswith("balm.testing.")
                       for module in imports)


def test_build_refuses_accidental_readded_qa_even_when_file_exists(tmp_path):
    source, paths = source_tree(tmp_path, (QA_MODULE,))
    output = tmp_path / "qa-must-not-ship.tar.gz"
    with pytest.raises(ValueError, match="policy"):
        release.build(source, output, paths, COMMIT)
    assert not output.exists()


def test_build_refuses_qa_before_attempting_to_read_missing_file(tmp_path):
    source, paths = source_tree(tmp_path)
    paths.write_text(paths.read_text() + QA_MODULE + "\n")
    with pytest.raises(ValueError, match="policy"):
        release.build(source, tmp_path / "missing-qa.tar.gz", paths, COMMIT)


def test_archive_refuses_qa_with_matching_manifest_hashes_and_modes(tmp_path):
    archive, checksum = matching_archive(tmp_path, {QA_MODULE: b"# synthetic QA harness\n"})
    with pytest.raises(ValueError, match="unsafe archive member"):
        release.archive_contents(archive, checksum)


def test_unpack_refuses_qa_before_creating_release_directory(tmp_path):
    archive, checksum = matching_archive(tmp_path, {QA_MODULE: b"# synthetic QA harness\n"})
    destination = tmp_path / "releases"
    with pytest.raises(ValueError, match="unsafe archive member"):
        release.unpack(archive, destination, checksum)
    assert not destination.exists()


def test_installed_tree_refuses_qa_even_with_matching_identity_and_manifest(tmp_path):
    contents = {"balm/__init__.py": b"# synthetic application\n",
                "requirements.lock": b"# synthetic lockfile\n", QA_MODULE: b"# synthetic QA\n"}
    manifest = manifest_for(contents)
    identity = COMMIT[:12] + "-" + release.digest(release.encoded(manifest))[:16]
    directory = tmp_path / identity
    directory.mkdir()
    for name, content in contents.items():
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        path.chmod(0o444)
    (directory / release.MANIFEST).write_bytes(release.encoded(manifest))
    with pytest.raises(ValueError, match="invalid release path"):
        release.verify_tree(directory)
    with pytest.raises(ValueError, match="invalid release path"):
        release.switch(directory, tmp_path / "current")
    assert not (tmp_path / "current").is_symlink()


@pytest.mark.parametrize("name", [
    QA_MODULE, "tests/test_app.py", "qa/probe.py", "balm/fixtures/patient.py",
    "balm/testdata/example.py", "data/content.py", "tmp/run.py", "seats/receipt.py",
    "balm/.hidden.py", "deploy/.env", "deploy/master.key", "deploy/credentials.py",
    "balm/user.db", "../balm/core/web.py", "/balm/core/web.py", "balm/../core/web.py",
    "balm//core/web.py", "balm/./core/web.py", "balm/core/web.py/",
])
def test_policy_keeps_qa_data_key_and_rootpath_refusals(name):
    assert not release.allowed(name)


@pytest.mark.parametrize("name", ["balm/core/web.py", "balm/core/cli.py", *REAL_DRILL, *BRAND_PATHS])
def test_policy_preserves_real_app_restore_and_explicit_brand_paths(name):
    assert release.allowed(name)


@pytest.mark.parametrize("symlink_parent", [False, True])
def test_build_keeps_file_and_parent_symlink_refusals(tmp_path, symlink_parent):
    source, paths = source_tree(tmp_path)
    target = tmp_path / "regular.py"
    target.write_text("# synthetic linked file\n")
    if symlink_parent:
        # Only a release root path can pass policy; use a linked balm child.
        (source / "balm/linked").symlink_to(tmp_path, target_is_directory=True)
        name = "balm/linked/regular.py"
    else:
        name = "balm/linked.py"
        (source / name).symlink_to(target)
    paths.write_text(paths.read_text() + name + "\n")
    with pytest.raises(ValueError, match="symlinked"):
        release.build(source, tmp_path / "symlink.tar.gz", paths, COMMIT)


def test_archive_keeps_outer_checksum_and_inner_file_hash_refusals(tmp_path):
    archive, checksum = matching_archive(tmp_path, {"balm/core.py": b"# synthetic core\n"})
    with pytest.raises(ValueError, match="checksum"):
        release.archive_contents(archive, "0" * 64)
    # Mutate content without changing its embedded manifest; recomputing the
    # outer checksum must not bypass the inner per-file digest.
    changed = tmp_path / "changed.tar.gz"
    with tarfile.open(archive, "r:gz") as source, tarfile.open(changed, "w:gz") as dest:
        for info in source:
            stream = source.extractfile(info)
            assert stream is not None
            with stream:
                content = stream.read()
            if info.name == "balm/core.py":
                content = b"# synthetic changed core\n"
                info.size = len(content)
            dest.addfile(info, io.BytesIO(content))
    with pytest.raises(ValueError, match="checksum/mode"):
        release.archive_contents(changed, release.digest(changed.read_bytes()))


def test_archive_keeps_manifest_mode_refusal(tmp_path):
    archive, checksum = matching_archive(tmp_path, {"balm/core.py": b"# synthetic core\n"}, mode=0o777)
    with pytest.raises(ValueError, match="checksum/mode"):
        release.archive_contents(archive, checksum)


def test_build_keeps_approved_archive_immutable(tmp_path):
    source, paths = source_tree(tmp_path)
    archive = tmp_path / "immutable.tar.gz"
    release.build(source, archive, paths, COMMIT)
    original = archive.read_bytes()
    with pytest.raises(ValueError, match="overwrite"):
        release.build(source, archive, paths, COMMIT)
    assert archive.read_bytes() == original


def test_every_balm_module_is_in_the_reviewed_release_list():
    """A module missing from deploy/release-paths.txt ships as an ImportError on the
    target (2026-11-09: roster.py/personas.py/planner.py were missing from the
    prod-20261109-3 build until the strict drill caught it). balm/testing.py is
    the one deliberate exclusion (CONTRACT: the QA harness never ships)."""
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[2]
    listed = {ln.strip() for ln in (root / "deploy/release-paths.txt").read_text().splitlines()
              if ln.strip() and not ln.startswith("#")}
    modules = {str(p.relative_to(root)) for p in (root / "balm").rglob("*.py") if "__pycache__" not in p.parts}
    missing = sorted(m for m in modules - listed if m != "balm/testing.py")
    assert missing == [], f"not in release-paths.txt: {missing}"
    assert "balm/testing.py" not in listed


def test_every_static_file_the_app_can_serve_is_in_the_reviewed_release_list():
    """The static side of the test above. The list names files one by one (no
    directory rules), and release.allowed() only admits the static file types in
    release.EXTENSIONS["static"]. A page module, stylesheet or picture that is on
    disk but not listed is a 404 on the target: /app/<card> would open the
    "could not load" page. Marker files without such a type (static/kit/KIT_READY)
    are not served to a browser and are not shipped."""
    listed = set(reviewed_paths())
    servable = {p.relative_to(ROOT).as_posix() for p in (ROOT / "static").rglob("*")
                if p.is_file() and p.suffix in release.EXTENSIONS["static"]}
    assert servable, "static tree not found"
    missing = sorted(servable - listed)
    assert missing == [], f"not in release-paths.txt: {missing}"
    static_listed = sorted(name for name in listed if name.startswith("static/"))
    assert [name for name in static_listed if not release.allowed(name)] == []
    assert [name for name in static_listed if not (ROOT / name).is_file()] == []
    # every card the registry enables has its page module in the release
    from balm import lanes
    for lane_id in lanes.ENABLED:
        lane = __import__(f"balm.lanes.{lane_id}", fromlist=["LANE"]).LANE
        if lane.card is not None:
            assert f"static/lanes/{lane_id}/page.js" in listed, lane_id
