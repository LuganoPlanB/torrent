"""Visible, allowlisted CI artifacts that survive default Actions upload rules."""
import json
from pathlib import Path, PurePosixPath
import re

from acquire import SourceError, digest
from client import NAME as CLI, verify as verify_cli
from desktop import validate_sources

BINARY = "planb-torrent-linux-x86_64"
REQUIRED = {BINARY, BINARY + ".sha256", CLI, CLI + ".sha256", "build.json", "planb-torrent.map", "statistics.json", "checks.json", "summary.json",
            "build-inputs.json", "upstream-sources.json"}
TOP_LEVEL = REQUIRED | {"compiler-cache.tar", "cache.json", "cache-inventory.json", "manifest.json",
                        "project.json", "project-source.tar"}
CI_LOGS = {"build.log", "engine.log", "terminal.log", "offline.log", "restored-terminal.log", "cli-build.log", "session.log", "cli.log",
           "c-cache-proof.log", "cc-cache-proof.log"}
RUNTIME = {"result.json", "terminal.elf.txt", "terminal.tls-paths.txt", "dynamic.elf.txt", "terminal.pty", "help.txt", "tic.stdout", "tic.stderr"}
CHECK_METADATA = RUNTIME | {"audit.json", "audit-link.log", "test-patches.log", "production-archive.sha256", "engine-tests.log", "client-tests.log"}
INVENTORIES = {"inputs.json", "audit.json", "environment.json", "toolchain.json", "sdk-inventory.json", "stage-inventory.json", "wrappers-inventory.json"}


def build_source_archives(project, resolved):
    """Return the archive names and checksums for the two build caches."""
    upstream = json.loads((project / "upstream-sources.json").read_text())["sources"]
    build = {f"{item['name']}-{item['revision']}.tar.gz": item["archive_sha256"] for item in upstream}
    sources = resolved.get("desktop_sources", {})
    if sources:
        validate_sources(sources)
    desktop = {f"{name}-{item['revision']}.tar.gz": item["sha256"]
               for name, item in sources.items()}
    for name in build.keys() | desktop.keys():
        if not allowed("evidence/sources/" + name):
            raise SourceError(f"invalid build source archive name: {name}")
    return build, desktop


def graphics_notices(inventory, target):
    """Select graphics notices from the inventory of the SDK actually used."""
    prefix = f"dyne/{target}/share/licenses/"
    packages = {"SDL3", "alsa-lib", "libX11", "libXScrnSaver", "libXau", "libXcursor",
                "libXext", "libXfixes", "libXi", "libXrandr", "libXrender",
                "libXtst", "libxcb", "xcb-proto", "xorgproto", "xtrans"}
    notices = {}
    for path, entry in inventory.items():
        name = path.removeprefix(prefix)
        if name == path or not allowed("evidence/graphics/" + name):
            continue
        package = re.sub(r"-[0-9.]+$", "", name.split("/")[0])
        if package in packages:
            checksum = entry.get("sha256", "")
            if not re.fullmatch(r"[a-f0-9]{64}", checksum):
                raise SourceError(f"invalid SDK notice: {name}")
            notices[name] = checksum
    if not any(name.startswith("SDL3/") for name in notices):
        raise SourceError("selected Dyne SDK does not contain SDL3 license text")
    return notices


def allowed(name):
    path = PurePosixPath(name)
    parts = path.parts
    if path.is_absolute() or not parts or ".." in parts or any(part.startswith(".") for part in parts):
        return False
    if len(parts) == 1:
        return parts[0] in TOP_LEVEL
    if parts[0] == "logs":
        if len(parts) == 2:
            return parts[1] in CI_LOGS
        if parts[1] == "changed-input":
            if len(parts) == 3:
                return parts[2] in {"compile.log", "restore.log", "runtime.log", "result.json", "symbols.txt", "variant.map"}
            return len(parts) == 4 and parts[2] == "runtime" and parts[3] in RUNTIME
        return False
    if parts[0] != "evidence":
        return False
    if len(parts) < 2:
        return False
    if parts[1] == "sources":
        return bool(re.fullmatch(r"evidence/sources/[A-Za-z0-9][A-Za-z0-9_.-]*[.]tar[.](?:gz|xz|bz2)", name))
    if parts[1] == "graphics":
        return bool(re.fullmatch(r"evidence/graphics/[A-Za-z0-9][A-Za-z0-9_.-]*/(?:LICENSE[.]txt|COPYING(?:-[a-z0-9]+)?)", name))
    rest = parts[1:]
    if len(rest) == 1:
        return rest[0] in INVENTORIES
    if rest == ("terminal", "stage-inventory.json"):
        return True
    if rest[0] == "terminal":
        rest = rest[1:]
    if not rest or rest[0] != "logs":
        return False
    rest = rest[1:]
    if len(rest) == 1:
        return rest[0] in {"zlib.log", "libressl.log", "curl.log", "cppunit.log", "libtorrent.log", "ncurses.log", "rtorrent.log", "gui.log"}
    if not rest or not re.fullmatch(r"(?:engine|terminal)-check-[A-Za-z0-9_]+", rest[0]):
        return False
    if len(rest) == 2:
        return rest[1] in CHECK_METADATA
    return (len(rest) == 4 and rest[1] in {"tree", "test-tree"} and rest[2] == "test" and
            bool(re.fullmatch(r"(?:LibTorrent_Test(?:_[A-Za-z_]+)?|rtorrent_Test_[A-Za-z_]+)\.log", rest[3])))


def write_manifest(root):
    manifest = {}
    for path in root.rglob("*"):
        if not path.is_file() and not path.is_symlink():
            continue
        name = path.relative_to(root).as_posix()
        if path.is_symlink() or not allowed(name):
            raise SourceError(f"unexpected artifact path: {name}")
        if name != "manifest.json":
            manifest[name] = {"sha256": digest(path), "bytes": path.stat().st_size}
    (root / "manifest.json").write_text(json.dumps(manifest, sort_keys=True, indent=2) + "\n")
    verify_export(root)


def verify_export(root):
    manifest = json.loads((root / "manifest.json").read_text())
    names = {path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file() or path.is_symlink()}
    if names != set(manifest) | {"manifest.json"} or not REQUIRED <= set(manifest):
        raise SourceError("artifact manifest/files are incomplete or differ")
    for name, item in manifest.items():
        if not allowed(name):
            raise SourceError(f"unsafe artifact manifest path: {name}")
        path = root / name
        if path.is_symlink() or path.stat().st_size != item["bytes"] or digest(path) != item["sha256"]:
            raise SourceError(f"artifact content mismatch: {name}")
    binary_hash = digest(root / BINARY)
    if (root / (CLI + ".sha256")).read_text() != digest(root / CLI) + "  " + CLI + "\n":
        raise SourceError("artifact CLI/sidecar identities differ")
    try:
        verify_cli(root / CLI)
    except (ValueError, SyntaxError) as error:
        raise SourceError("invalid packaged CLI") from error
    build = json.loads((root / "build.json").read_text())
    if ((root / (BINARY + ".sha256")).read_text().split() != [binary_hash, BINARY] or
            build["binary_sha256"] != binary_hash):
        raise SourceError("artifact binary/build/sidecar identities differ")
    if (build["build_inputs_sha256"] != digest(root / "build-inputs.json") or
            build["upstream_sources_sha256"] != digest(root / "upstream-sources.json")):
        raise SourceError("artifact build/lock identities differ")
    return manifest
