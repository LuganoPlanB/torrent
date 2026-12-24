#!/usr/bin/env python3
"""Relocate the action-owned compiler tree to a stable, private job path."""
import argparse
import json
import os
from pathlib import Path
import subprocess

from build import TARGET, SourceError


def relocate(cc, cxx, destination):
    cc, cxx, destination = cc.absolute(), cxx.absolute(), destination.absolute()
    if (cc.name != f"{TARGET}-gcc" or cxx.name != f"{TARGET}-g++" or cc.parent != cxx.parent or
            cc.parent.name != "bin"):
        raise SourceError("expected the matching musl-action compiler outputs")
    if destination.exists() or destination.is_symlink():
        raise SourceError("stable compiler destination already exists; preserve it")
    source = cc.parent.parent
    for driver in (cc, cxx):
        if subprocess.check_output([str(driver), "-dumpmachine"], text=True).strip() != TARGET:
            raise SourceError("action compiler target mismatch")
    destination.parent.mkdir(parents=True, exist_ok=True)
    source.rename(destination)
    outputs = {"CC": str(destination / "bin" / cc.name), "CXX": str(destination / "bin" / cxx.name)}
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as output:
            for name, value in outputs.items():
                output.write(name + "=" + value + "\n")
    return outputs


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cc", type=Path, required=True)
    parser.add_argument("--cxx", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(relocate(args.cc, args.cxx, args.destination)))
