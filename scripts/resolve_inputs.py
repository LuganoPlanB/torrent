#!/usr/bin/env python3
"""Resolve current dependency releases once and record the selected build inputs."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile
from urllib.request import Request, urlopen

from acquire import SourceError, digest
from desktop import REPOSITORIES

TARGETS = {"x86_64": "x86_64-linux-musl", "arm_64": "aarch64-linux-musl",
           "arm_hf": "arm-linux-musleabihf", "riscv_64": "riscv64-linux-musl"}
GITHUB = "https://github.com"


def git_refs(url, patterns):
    return [line.split() for line in subprocess.check_output(
        ["git", "ls-remote", "--exit-code", url, *patterns], text=True, timeout=60).splitlines()]


def github_release(repository):
    url = f"https://api.github.com/repos/{repository}/releases/latest"
    headers = {"Accept": "application/vnd.github+json"}
    if token := os.environ.get("GH_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    with urlopen(Request(url, headers=headers), timeout=30) as response:
        return json.load(response)


def record_archive(name, url, downloads):
    path = downloads / name
    with tempfile.TemporaryDirectory(dir=downloads) as temporary:
        snapshot = Path(temporary) / name
        subprocess.run(["curl", "--fail", "--silent", "--show-error", "--location",
                        "--proto", "=https", "--proto-redir", "=https", "--max-time", "120",
                        "--retry", "2", "--retry-max-time", "240",
                        "--max-filesize", str(128 * 1024 * 1024), "--output", str(snapshot), url],
                       check=True, timeout=370)
        snapshot.replace(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 128 * 1024 * 1024:
        raise SourceError(f"invalid dependency archive: {name}")
    return {"name": name, "url": url, "sha256": digest(path)}


def desktop_archive(name, revision, downloads):
    repo = REPOSITORIES[name]
    if not re.fullmatch(r"[a-f0-9]{40}", revision):
        raise SourceError(f"invalid upstream revision for {repo}")
    archive = record_archive(f"{name}-{revision}.tar.gz",
                             f"https://codeload.github.com/{repo}/tar.gz/{revision}", downloads)
    return dict(repository=repo, revision=revision, sha256=archive["sha256"])


def desktop_sources(downloads):
    downloads.mkdir(parents=True, exist_ok=True)
    [(imkit, _)] = git_refs(f"{GITHUB}/{REPOSITORIES['imkit']}.git", ["HEAD"])
    [(clay, _)] = git_refs(f"{GITHUB}/{REPOSITORIES['clay']}.git", ["HEAD"])
    imkit_source = desktop_archive("imkit", imkit, downloads)
    # ImKit owns the ImGui ABI choice. Read its declaration from the same
    # source archive that the build consumes so the pair advances together.
    with tarfile.open(downloads / f"imkit-{imkit}.tar.gz", "r:gz") as archive:
        version = archive.extractfile(f"imgui-modern-kit-{imkit}/include/imkit/version.h")
        content = version.read(4096).decode("utf-8")
    match = re.search(r'^#define IMKIT_IMGUI_COMMIT "([a-f0-9]{40})"$', content, re.MULTILINE)
    if not match:
        raise SourceError("ImKit does not declare its compatible Dear ImGui revision")
    return dict(imkit=imkit_source, imgui=desktop_archive("imgui", match[1], downloads),
                clay=desktop_archive("clay", clay, downloads))


def resolve(downloads):
    release = github_release("dyne/musl")
    version = release["tag_name"]
    if not re.fullmatch(r"v\d+\.\d+\.\d+", version):
        raise SourceError(f"unexpected stable Dyne SDK version: {version}")
    assets = {asset["name"]: asset for asset in release["assets"]}
    sdks = {}
    for arch, target in TARGETS.items():
        name = f"dyne-gcc-musl-{arch}.tar.xz"
        checksum = (assets.get(name, {}).get("digest") or "").removeprefix("sha256:")
        if not re.fullmatch(r"[a-f0-9]{64}", checksum):
            raise SourceError(f"Dyne release {version} lacks a SHA-256 for {name}")
        sdks[arch] = dict(name=name, version=version, target=target, sha256=checksum,
                         url=f"{GITHUB}/dyne/musl/releases/download/{version}/{name}")
    tags = git_refs("https://git.libreoffice.org/cppunit", ["refs/tags/cppunit-*"])
    versions = [tuple(map(int, match.groups())) for _, ref in tags
                if (match := re.fullmatch(r"refs/tags/cppunit-(\d+)\.(\d+)\.(\d+)", ref))]
    cppunit = "cppunit-" + ".".join(map(str, max(versions))) + ".tar.gz"
    downloads.mkdir(parents=True, exist_ok=True)
    return dict(sdk=sdks.pop("x86_64"), cross_sdks=sdks,
                test_sources=[record_archive(cppunit, f"https://dev-www.libreoffice.org/src/{cppunit}", downloads)],
                desktop_sources=desktop_sources(downloads))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--download-dir", type=Path, required=True)
    args = parser.parse_args()
    args.output.write_text(json.dumps(resolve(args.download_dir), sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    main()
