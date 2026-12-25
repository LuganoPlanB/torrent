#!/usr/bin/env python3
"""Exercise the checksum-pinned real action with local Git and loopback API fixtures."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile

from build import PROJECT, SourceError, unpack, verified_archive


def main(args):
    version = subprocess.check_output(["node", "--version"], text=True).strip()
    if not version.startswith("v24."):
        raise SourceError("semver fixture requires the action's Node 24 runtime")
    args.work_dir.mkdir(parents=True, exist_ok=True)
    args.download_dir.mkdir(parents=True, exist_ok=True)
    item = json.loads((PROJECT / "semver-action-fixture.json").read_text())
    with tempfile.TemporaryDirectory(prefix="semver-", dir=args.work_dir) as temporary:
        root = Path(temporary)
        snapshot = root / "archives"
        snapshot.mkdir()
        archive = verified_archive(item, args.download_dir, args.offline, snapshot)
        action = unpack(archive, root / "source")
        env = dict(os.environ, PLANB_TEST_SEMVER_ACTION=str(action))
        subprocess.run(["python3", "-m", "unittest", "discover", "-s", "tests",
                        "-p", "test_release_version.py", "-v"], cwd=PROJECT, env=env, check=True)
    print("PASS pinned semver-action v1.12.0: local histories, loopback-only API")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--download-dir", type=Path, required=True)
    parser.add_argument("--offline", action="store_true")
    main(parser.parse_args())
