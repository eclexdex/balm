#!/usr/bin/env python3
"""Reviewed-path release packaging, verification and atomic code selection (offline)."""
import argparse
import gzip
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tarfile
import tempfile

MANIFEST = "RELEASE-MANIFEST.json"
DENIED_PARTS = {"tmp", "seats", "tests", "qa", "fixtures", "testdata", "data", ".git", "__pycache__", ".venv", "credentials", "secrets"}
EXTENSIONS = {
    "balm": {".py"},
    "static": {".html", ".js", ".mjs", ".css", ".svg", ".png", ".woff2"},
    "deploy": {".py", ".sh", ".in", ".conf", ".service", ".timer", ".md", ".rules"},
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def allowed(name):
    # The shared scripted QA harness is not production code, even if re-listed.
    if name in {"static/lanes/labs/vendor/THIRD-PARTY.txt", "static/lanes/swarm/vendor/THREE-LICENSE"}:
        return True  # exact bundled attribution; do not allow arbitrary text files
    if name == "balm/testing.py":
        return False
    path = PurePosixPath(name)
    if path.is_absolute() or str(path) != name or any(p in (".", "..") or p.lower() in DENIED_PARTS or p.startswith(".") for p in path.parts):
        return False
    if name in {"requirements.lock", "pyproject.toml", "deploy/balm.env.example", "deploy/api-routes.txt", "deploy/logrotate/balm", "deploy/release-paths.txt"}:
        return True
    if any(word in path.name.lower() for word in ("password", "credential", "secret", "keystore")):
        return False
    return path.parts[0] in EXTENSIONS and path.suffix in EXTENSIONS[path.parts[0]]


def encoded(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("ascii") + b"\n"


SOURCE_REF = re.compile(r"[A-Za-z0-9@:/._+-]{1,200}")


def build(source, output, paths, commit, repo=None, tag=None):
    source, output = Path(source).resolve(), Path(output).absolute()
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("source commit must be an exact lowercase 40-hex identifier")
    for ref in (repo, tag):
        if ref is not None and not SOURCE_REF.fullmatch(ref):
            raise ValueError("source repo/tag contains unsafe characters")
    names = [n for n in Path(paths).read_text().splitlines() if n and not n.startswith("#")]
    if not names or len(names) != len(set(names)):
        raise ValueError("reviewed path list empty or duplicated")
    contents, files = {}, {}
    for name in sorted(names):
        if not allowed(name):
            raise ValueError("reviewed path is outside release policy")
        path = source / name
        if not path.is_file() or any(p.is_symlink() for p in [path, *path.parents] if p != source.parent):
            raise ValueError("reviewed path missing, nonregular, or symlinked")
        content = path.read_bytes()
        contents[name] = content
        files[name] = {"sha256": digest(content), "mode": 0o555 if path.suffix == ".sh" else 0o444}
    for required in ("balm/__init__.py", "requirements.lock"):
        if required not in files:
            raise ValueError("release lacks mandatory application/lockfile")
    provenance = {"source_commit": commit}
    if repo:
        provenance["source_repo"] = repo
    if tag:
        provenance["source_tag"] = tag
    manifest = encoded({"format": 1, **provenance, "files": files})
    if output.exists():
        raise ValueError("refusing to overwrite release archive")
    output.parent.mkdir(parents=True, exist_ok=True)
    try:
        with output.open("xb") as raw, gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as zipped, tarfile.open(fileobj=zipped, mode="w|") as tar:
            for name, content in [(MANIFEST, manifest), *contents.items()]:
                info = tarfile.TarInfo(name)
                info.size = len(content)
                info.mode = files.get(name, {"mode": 0o444})["mode"]
                info.mtime = 0
                tar.addfile(info, io.BytesIO(content))
        checksum = digest(output.read_bytes())
        output.with_name(output.name + ".sha256").write_text(f"{checksum}  {output.name}\n")
    except BaseException:
        output.unlink(missing_ok=True)
        raise
    print(f"built {output}\nsha256 {checksum}\nsource_commit {commit}\n"
          f"source_repo {repo or '-'}\nsource_tag {tag or '-'}\nfiles {len(files)}")


def archive_contents(archive, expected):
    if not re.fullmatch(r"[0-9a-f]{64}", expected) or digest(Path(archive).read_bytes()) != expected:
        raise ValueError("release archive checksum does not match reviewed hash")
    contents = {}
    with tarfile.open(archive, "r:gz") as tar:
        total = 0
        for member in tar:
            total += member.size
            if (not member.isfile() or member.name in contents or member.size > 32 * 1024 * 1024
                    or total > 256 * 1024 * 1024 or (member.name != MANIFEST and not allowed(member.name))):
                raise ValueError("unsafe archive member")
            stream = tar.extractfile(member)
            if stream is None:
                raise ValueError("missing release archive member")
            with stream:
                contents[member.name] = stream.read()
    manifest = json.loads(contents.pop(MANIFEST))
    if manifest["format"] != 1 or not re.fullmatch(r"[0-9a-f]{40}", manifest["source_commit"]):
        raise ValueError("unsupported release manifest")
    if set(contents) != set(manifest["files"]) or not {"balm/__init__.py", "requirements.lock"} <= set(contents):
        raise ValueError("release manifest membership mismatch")
    for name, content in contents.items():
        entry = manifest["files"][name]
        if digest(content) != entry["sha256"] or entry["mode"] not in (0o444, 0o555):
            raise ValueError("release file checksum/mode mismatch")
    return manifest, contents


def verify_tree(directory):
    directory = Path(directory)
    if directory.is_symlink():
        raise ValueError("release directory may not be a symlink")
    manifest = json.loads((directory / MANIFEST).read_text())
    identity = manifest["source_commit"][:12] + "-" + digest(encoded(manifest))[:16]
    if directory.name != identity:
        raise ValueError("release identity does not match manifest")
    actual = set()
    for item in directory.rglob("*"):
        relative = item.relative_to(directory)
        if relative.parts[0] == ".venv":
            continue  # release-local environment, never shared across releases
        if item.is_symlink():
            raise ValueError("unexpected release symlink")
        if item.is_file():
            actual.add(relative.as_posix())
    if actual != set(manifest["files"]) | {MANIFEST}:
        raise ValueError("unexpected release membership")
    for name, entry in manifest["files"].items():
        if not allowed(name):
            raise ValueError("invalid release path")
        path = directory / name
        if path.is_symlink() or any(p.is_symlink() for p in path.parents if p != directory.parent) or digest(path.read_bytes()) != entry["sha256"]:
            raise ValueError("installed release checksum mismatch")
    return manifest


def unpack(archive, releases, expected):
    manifest, contents = archive_contents(archive, expected)
    releases = Path(releases)
    releases.mkdir(parents=True, exist_ok=True)
    identity = manifest["source_commit"][:12] + "-" + digest(encoded(manifest))[:16]
    dest = releases / identity
    if dest.exists():
        if verify_tree(dest) != manifest:
            raise ValueError("existing release differs from reviewed archive")
    else:
        stage = Path(tempfile.mkdtemp(prefix=".install-", dir=releases))
        try:
            for name, content in contents.items():
                path = stage / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
                path.chmod(manifest["files"][name]["mode"])
            (stage / MANIFEST).write_bytes(encoded(manifest))
            (stage / MANIFEST).chmod(0o444)
            # mkdtemp stages at 0700; the service user must traverse the release
            # root to run its venv (ec-balm-01, 2026-11-09: start-services failed
            # with "Permission denied" until the root was chmod 0755 by hand).
            stage.chmod(0o755)
            os.rename(stage, dest)
        finally:
            if stage.exists():
                shutil.rmtree(stage)
    print(identity)


def switch(release, current):
    release, current = Path(release).absolute(), Path(current).absolute()
    verify_tree(release)
    if current.exists() and not current.is_symlink():
        raise ValueError("current must be absent or a symlink")
    current.parent.mkdir(parents=True, exist_ok=True)
    temporary = current.with_name(".current-" + str(os.getpid()))
    try:
        temporary.symlink_to(os.path.relpath(release, current.parent))
        os.replace(temporary, current)  # do not mv onto a symlink-to-directory
    finally:
        temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("build")
    p.add_argument("--src", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--paths", required=True)
    p.add_argument("--source-commit", required=True)
    p.add_argument("--source-repo")
    p.add_argument("--source-tag")
    p = sub.add_parser("unpack")
    p.add_argument("archive")
    p.add_argument("--releases", required=True)
    p.add_argument("--sha256", required=True)
    p = sub.add_parser("verify")
    p.add_argument("directory")
    p = sub.add_parser("switch")
    p.add_argument("release")
    p.add_argument("current")
    args = parser.parse_args()
    try:
        if args.command == "build":
            build(args.src, args.out, args.paths, args.source_commit, args.source_repo, args.source_tag)
        elif args.command == "unpack":
            unpack(args.archive, args.releases, args.sha256)
        elif args.command == "verify":
            verify_tree(args.directory)
            print("release checksums verified")
        else:
            switch(args.release, args.current)
    except (ValueError, KeyError, OSError, tarfile.TarError):
        parser.exit(1, "FATAL: invalid/unverified release or unsafe release path\n")


if __name__ == "__main__":
    main()
