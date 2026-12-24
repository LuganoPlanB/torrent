#!/usr/bin/env python3
"""Cumulative local equivalent of the two CI jobs, including cache restoration."""
import argparse
from pathlib import Path
import subprocess

from build import PROJECT, SourceError


def main(args):
    root = args.work_dir.resolve()
    if root.exists():
        raise SourceError("full-suite directory already exists; preserve it and select a fresh one")
    root.mkdir(parents=True)
    validator = ["python3", "scripts/check-workflow.py", "--tools-dir", str(root / "tools"),
                 "--archive-dir", str(args.download_dir.resolve())]
    if args.offline:
        validator.append("--offline")
    subprocess.run(validator, cwd=PROJECT, check=True)
    semver = ["python3", "scripts/check-semver-action.py", "--work-dir", str(root / "semver"),
              "--download-dir", str(args.download_dir.resolve())]
    if args.offline:
        semver.append("--offline")
    subprocess.run(semver, cwd=PROJECT, check=True)
    for phase in ("cold", "warm"):
        command = ["python3", "scripts/ci.py", phase, "--work-dir", str(root / phase),
                   "--cache-dir", str(root / (phase + "-cache")), "--download-dir", str(args.download_dir.resolve()),
                   "--cc", str(args.cc.absolute()), "--cxx", str(args.cxx.absolute()), "--jobs", str(args.jobs)]
        if args.offline:
            command.append("--offline")
        if phase == "warm":
            command += ["--bundle-dir", str(root / "cold/export")]
        subprocess.run(command, cwd=PROJECT, check=True)
    print(f"PASS cumulative suite: {root}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--download-dir", type=Path, required=True)
    parser.add_argument("--cc", type=Path, required=True)
    parser.add_argument("--cxx", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.jobs <= 32:
        parser.error("--jobs must be 1..32")
    main(args)
