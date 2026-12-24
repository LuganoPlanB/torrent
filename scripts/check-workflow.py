#!/usr/bin/env python3
"""Validate the CI workflow using a checksum-pinned task-local actionlint."""
import argparse
import json
from pathlib import Path
import subprocess
import tarfile
import tempfile

from build import PROJECT, verified_archive


def check(tools, archive_dir=None, offline=False):
    tools.mkdir(parents=True, exist_ok=True)
    item, = json.loads((PROJECT / "dependencies.lock.json").read_text())["ci_tools"]
    archive_dir = tools if archive_dir is None else archive_dir
    if not offline:
        archive_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="actionlint-", dir=tools) as temporary:
        snapshots = Path(temporary) / "archives"
        snapshots.mkdir()
        archive = verified_archive(item, archive_dir, offline, snapshots)
        with tarfile.open(archive) as bundle:
            bundle.extractall(temporary, filter="data")
        subprocess.run([str(Path(temporary) / "actionlint"), "-shellcheck=", "-pyflakes=",
                        str(PROJECT / ".github/workflows/static.yml")], cwd=PROJECT, check=True)
    print("PASS workflow: actionlint 1.7.7")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tools-dir", type=Path, required=True)
    parser.add_argument("--archive-dir", type=Path, help="verified validator archive cache")
    parser.add_argument("--offline", action="store_true", help="require a preseeded verified validator archive")
    args = parser.parse_args()
    check(args.tools_dir.resolve(), args.archive_dir.resolve() if args.archive_dir else None, args.offline)
