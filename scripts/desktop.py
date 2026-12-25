#!/usr/bin/env python3
"""Acquire resolved desktop-only sources or build the separate native workspace."""
import argparse
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tarfile
import tempfile

from acquire import SourceError, digest, inventory

PROJECT = Path(__file__).resolve().parents[1]
REPOSITORIES = {"imgui": "ocornut/imgui", "imkit": "AokiMotohide/imgui-modern-kit", "clay": "nicbarker/clay"}


def validate_sources(sources):
    if set(sources) != set(REPOSITORIES):
        raise SourceError("invalid desktop source inventory")
    for name, source in sources.items():
        if source.get("repository") != REPOSITORIES[name]:
            raise SourceError("unexpected desktop source repository")
        for field, size in (("revision", 40), ("sha256", 64)):
            if not re.fullmatch(f"[0-9a-f]{{{size}}}", source.get(field, "")):
                raise SourceError(f"invalid desktop source {field}")
    return sources


def unpack(archive, destination, source):
    destination.mkdir()
    root = source["repository"].split("/")[1] + "-" + source["revision"]
    seen = set()
    total = 0
    with tarfile.open(archive, "r:gz") as bundle:
        for member in bundle:
            parts = PurePosixPath(member.name).parts
            total += member.size
            if (not parts or parts[0] != root or ".." in parts or "\\" in member.name
                    or not (member.isdir() or member.isfile()) or member.name in seen
                    or total > 128 * 1024 * 1024 or len(seen) > 20000):
                raise SourceError("unsafe/oversized desktop source archive")
            seen.add(member.name)
            if len(parts) == 1:
                if not member.isdir():
                    raise SourceError("invalid desktop source root")
                continue
            output = destination.joinpath(*parts[1:])
            if member.isdir():
                output.mkdir(parents=True, exist_ok=True)
            else:
                output.parent.mkdir(parents=True, exist_ok=True)
                with bundle.extractfile(member) as incoming, output.open("xb") as outgoing:
                    shutil.copyfileobj(incoming, outgoing)
                output.chmod(0o755 if member.mode & 0o111 else 0o644)


def acquire(destination, downloads, offline=False, sources=None):
    if sources is None:
        from resolve_inputs import desktop_sources
        record = downloads / "desktop-sources.json"
        if not offline:
            record.write_text(json.dumps(desktop_sources(downloads), indent=2) + "\n")
        elif not record.is_file():
            raise SourceError(f"missing desktop source inventory: {record}")
        sources = json.loads(record.read_text())
    validate_sources(sources)
    if destination.is_symlink():
        raise SourceError("desktop destination must not be a symlink")
    destination.parent.mkdir(parents=True, exist_ok=True)
    downloads.mkdir(parents=True, exist_ok=True)
    # One writer; no automatic removal of another invocation's lock.
    lock = destination.with_name(destination.name + ".acquire-lock")
    lock.mkdir()
    try:
        with tempfile.TemporaryDirectory(prefix="desktop-", dir=destination.parent) as temp:
            candidate = Path(temp) / "sources"
            candidate.mkdir()
            for name, source in sources.items():
                archive = downloads / f"{name}-{source['revision']}.tar.gz"
                if not archive.exists():
                    if offline:
                        raise SourceError(f"missing offline desktop archive: {name}")
                    subprocess.run(["curl", "--fail", "--silent", "--show-error", "--location",
                                    "--proto", "=https", "--proto-redir", "=https", "--max-time", "120",
                                    "--max-filesize", str(128 * 1024 * 1024), "--output", str(archive),
                                    f"https://codeload.github.com/{source['repository']}/tar.gz/{source['revision']}"],
                                   check=True, timeout=130)
                if archive.is_symlink() or not archive.is_file() or archive.stat().st_size > 128 * 1024 * 1024:
                    raise SourceError(f"invalid desktop archive: {name}")
                # Extract only a private snapshot whose bytes were verified.
                snapshot = Path(temp) / f"{name}.tar.gz"
                shutil.copyfile(archive, snapshot)
                if digest(snapshot) != source["sha256"]:
                    raise SourceError(f"desktop archive SHA-256 mismatch: {name}")
                unpack(snapshot, candidate / name, source)
            if destination.exists():
                if inventory(destination) != inventory(candidate):
                    raise SourceError("desktop source tree differs from resolved archives")
            else:
                candidate.rename(destination)
    finally:
        lock.rmdir()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    get = commands.add_parser("acquire")
    get.add_argument("--destination", type=Path, required=True)
    get.add_argument("--downloads", type=Path, required=True)
    get.add_argument("--offline", action="store_true")
    build = commands.add_parser("build")
    build.add_argument("--deps", type=Path, required=True)
    build.add_argument("--build-dir", type=Path, required=True)
    build.add_argument("--jobs", type=int, default=2)
    args = parser.parse_args()
    if args.command == "acquire":
        acquire(args.destination.absolute(), args.downloads.absolute(), args.offline)
        print("PASS verified ImGui, ImKit and Clay desktop sources")
    else:
        if not 1 <= args.jobs <= 128:
            parser.error("--jobs must be 1..128")
        subprocess.run(["cmake", "-S", str(PROJECT / "desktop"), "-B", str(args.build_dir.absolute()),
                        "-G", "Ninja", "-DCMAKE_BUILD_TYPE=Debug", "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON",
                        f"-DDESKTOP_DEPS={args.deps.absolute()}"], check=True)
        subprocess.run(["cmake", "--build", str(args.build_dir.absolute()), "-j", str(args.jobs)], check=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, SourceError, subprocess.SubprocessError) as error:
        raise SystemExit(str(error))
