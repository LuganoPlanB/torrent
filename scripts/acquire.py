#!/usr/bin/env python3
"""Acquire the locked source pair without configuring or executing source code."""

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile

MAX_ARCHIVE = 64 * 1024 * 1024
MAX_EXPANDED = 128 * 1024 * 1024
PROJECT = Path(__file__).resolve().parents[1]


class SourceError(Exception):
    pass


def load_manifest(path):
    manifest = json.loads(path.read_text())
    if not isinstance(manifest, dict) or set(manifest) != {"version", "patches", "sources"}:
        raise SourceError("invalid source manifest fields")
    if manifest["version"] != 1 or manifest["patches"] != []:
        raise SourceError("expected manifest version 1 with no patches; patches need an explicit reviewed recipe")
    sources = manifest["sources"]
    if not isinstance(sources, list) or len(sources) != 2:
        raise SourceError("manifest must contain the complete two-source pair")
    names = []
    for source in sources:
        if not isinstance(source, dict) or set(source) != {"name", "repository", "revision", "tree", "archive_sha256"}:
            raise SourceError("invalid source entry fields")
        name = source["name"]
        if name not in ("libtorrent", "rtorrent") or source["repository"] != f"https://github.com/rakshasa/{name}":
            raise SourceError("unexpected source name or repository")
        for field, length in (("revision", 40), ("tree", 40), ("archive_sha256", 64)):
            if not isinstance(source[field], str) or not re.fullmatch(f"[0-9a-f]{{{length}}}", source[field]):
                raise SourceError(f"invalid immutable {field} for {name}")
        names.append(name)
    if sorted(names) != ["libtorrent", "rtorrent"]:
        raise SourceError("manifest must name each source once")
    return sources


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def obtain_archive(source, archive_dir, scratch):
    filename = f"{source['name']}-{source['revision']}.tar.gz"
    archive = scratch / filename
    if archive_dir is not None:
        input_archive = archive_dir / filename
        if input_archive.is_symlink() or not input_archive.is_file():
            raise SourceError(f"missing regular archive: {input_archive}")
        # Snapshot mutable external input before verification. Only this private
        # snapshot is hashed and extracted, so later input changes cannot bypass
        # the digest check. Bound actual copied bytes, including concurrent growth.
        descriptor = os.open(input_archive, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(descriptor, "rb") as incoming, archive.open("xb") as outgoing:
            if not stat.S_ISREG(os.fstat(incoming.fileno()).st_mode):
                raise SourceError(f"missing regular archive: {input_archive}")
            remaining = MAX_ARCHIVE
            while chunk := incoming.read(min(1024 * 1024, remaining + 1)):
                if len(chunk) > remaining:
                    raise SourceError(f"archive SHA-256/size mismatch: {source['name']}")
                outgoing.write(chunk)
                remaining -= len(chunk)
    else:
        url = f"https://codeload.github.com/rakshasa/{source['name']}/tar.gz/{source['revision']}"
        subprocess.run([
            "curl", "--fail", "--silent", "--show-error", "--location",
            "--proto", "=https", "--proto-redir", "=https",
            "--connect-timeout", "15", "--max-time", "120",
            "--max-filesize", str(MAX_ARCHIVE), "--output", str(archive), url,
        ], check=True, timeout=130)
    if archive.stat().st_size > MAX_ARCHIVE or digest(archive) != source["archive_sha256"]:
        raise SourceError(f"archive SHA-256/size mismatch: {source['name']}")
    return archive


def extract_archive(source, archive, output):
    root = f"{source['name']}-{source['revision']}"
    seen = set()
    expanded = 0
    output.mkdir()
    with tarfile.open(archive, "r:gz") as bundle:
        for member in bundle:
            parts = PurePosixPath(member.name).parts
            if not parts or parts[0] != root or ".." in parts or "\\" in member.name:
                raise SourceError(f"unsafe archive path: {member.name}")
            if not (member.isdir() or member.isfile()) or member.name in seen:
                raise SourceError(f"unsupported or duplicate archive member: {member.name}")
            seen.add(member.name)
            expanded += member.size
            if len(seen) > 10000 or expanded > MAX_EXPANDED:
                raise SourceError("archive exceeds extraction limits")
            if len(parts) == 1:
                if not member.isdir():
                    raise SourceError("archive root must be a directory")
                continue
            target = output.joinpath(*parts[1:])
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with bundle.extractfile(member) as incoming, target.open("xb") as outgoing:
                    shutil.copyfileobj(incoming, outgoing)
                target.chmod(0o755 if member.mode & 0o111 else 0o644)
                os.utime(target, (member.mtime, member.mtime))
    if not (output / "configure.ac").is_file() or not (output / "COPYING").is_file():
        raise SourceError(f"missing required source files: {source['name']}")


def inventory(root):
    result = {}
    for path in sorted(root.rglob("*")):
        name = path.relative_to(root).as_posix()
        if path.is_symlink():
            raise SourceError(f"unexpected source symlink: {path}")
        if path.is_dir():
            result[name] = ("directory",)
        elif path.is_file():
            result[name] = ("file", bool(path.stat().st_mode & 0o111), digest(path))
        else:
            raise SourceError(f"unexpected source entry: {path}")
    return result


def acquire(manifest, destination, archive_dir):
    sources = load_manifest(manifest)
    # Resolve the parent while preserving the final component for symlink rejection.
    destination = destination.parent.resolve() / destination.name
    if destination.is_symlink():
        raise SourceError("destination must not be a symlink")
    destination.parent.mkdir(parents=True, exist_ok=True)
    lock = destination.with_name(destination.name + ".acquire-lock")
    try:
        lock.mkdir()
    except FileExistsError as error:
        raise SourceError(f"acquisition lock exists: {lock}") from error
    try:
        with tempfile.TemporaryDirectory(prefix=".acquire-", dir=destination.parent) as temp:
            scratch = Path(temp)
            staged = scratch / "sources"
            staged.mkdir()
            for source in sources:
                archive = obtain_archive(source, archive_dir, scratch)
                extract_archive(source, archive, staged / source["name"])
            expected = inventory(staged)
            if destination.exists():
                if not destination.is_dir() or inventory(destination) != expected:
                    raise SourceError("existing source tree differs from verified inputs; preserve it and choose a new destination")
            else:
                staged.rename(destination)
        print(f"Verified sources: {destination}")
    finally:
        lock.rmdir()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=PROJECT / "upstream-sources.json")
    parser.add_argument("--destination", type=Path, required=True, help="pristine source-pair directory; existing contents are verified, never replaced")
    parser.add_argument("--archive-dir", type=Path, help="read-only offline archive directory; missing or changed archives fail without a network fallback")
    args = parser.parse_args()
    try:
        acquire(args.manifest, args.destination, args.archive_dir)
    except (SourceError, OSError, ValueError, tarfile.TarError, subprocess.SubprocessError) as error:
        print(f"acquire: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
