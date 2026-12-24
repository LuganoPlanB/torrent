#!/usr/bin/env python3
"""Check a real build, including a removed-archive fixture and upstream tests."""

import argparse
import json
from pathlib import Path
import shutil
import tempfile

from build import PROJECT, SourceError, audit, digest, run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=2)
    args = parser.parse_args()
    if not 1 <= args.jobs <= 32:
        parser.error("--jobs must be between 1 and 32")
    work = args.work_dir.resolve()
    env = json.loads((work / "environment.json").read_text())
    prefix = work / "stage"
    compiler = Path(env["AR"]).parent
    check_dir = Path(tempfile.mkdtemp(prefix="engine-check-", dir=work / "logs"))
    audit(prefix, compiler, env, check_dir / "audit.json")
    print("PASS real static dependency link", flush=True)
    with tempfile.TemporaryDirectory(prefix="missing-archive-", dir=work) as temporary:
        fixture = Path(temporary) / "stage"
        shutil.copytree(prefix, fixture)
        for pc in (fixture / "lib/pkgconfig").glob("*.pc"):
            pc.write_text(pc.read_text().replace(str(prefix), str(fixture)))
        (fixture / "lib/libcrypto.a").unlink()
        fixture_env = dict(env, PKG_CONFIG_LIBDIR=str(fixture / "lib/pkgconfig"))
        try:
            audit(fixture, compiler, fixture_env, Path(temporary) / "audit.json")
        except SourceError as error:
            if "missing required staged archive:" not in str(error) or "libcrypto.a" not in str(error):
                raise
            print("PASS removed libcrypto.a rejected before linking", flush=True)
        else:
            raise SourceError("removed archive unexpectedly linked")
    # A full nonempty upstream suite requires CppUnit; configure's probe is
    # nonfatal, so require its staged archive/package explicitly here.
    if not (prefix / "lib/libcppunit.a").is_file():
        raise SourceError("missing static CppUnit test dependency")
    run([env["PKG_CONFIG"], "--exists", "cppunit"], work, env)
    # Upstream's static data-test target includes three duplicate link stubs.
    # Apply the explicit test-only patch in its own copy; preserve the engine
    # build and installed archive byte for byte.
    production_hash = digest(prefix / "lib/libtorrent.a")
    test_tree = check_dir / "tree"
    shutil.copytree(work / "sources/libtorrent", test_tree, symlinks=True)
    lock = json.loads((PROJECT / "dependencies.lock.json").read_text())
    source_lock = json.loads((PROJECT / "sources.lock.json").read_text())
    revision = next(item["revision"] for item in source_lock["sources"] if item["name"] == "libtorrent")
    for item in lock["test_patches"]:
        patch = PROJECT / item["path"]
        if (item["source_revision"] != revision or digest(patch) != item["sha256"] or
                digest(test_tree / item["target"]) != item["preimage_sha256"]):
            raise SourceError("test patch/source identity mismatch")
        run(["patch", "--batch", "--forward", "--fuzz=0", "-p1", "-i", str(patch)], test_tree, env,
            check_dir / "test-patches.log")
    run(["make", f"-j{args.jobs}", "V=1", "check"], test_tree, env,
        check_dir / "engine-tests.log")
    text = (check_dir / "engine-tests.log").read_text()
    expected = ["LibTorrent_Test_Protocol", "LibTorrent_Test_Torrent_Net", "LibTorrent_Test_Torrent_Runtime",
                "LibTorrent_Test_Torrent_Utils", "LibTorrent_Test_Torrent", "LibTorrent_Test_Data",
                "LibTorrent_Test_Net", "LibTorrent_Test_Tracker", "LibTorrent_Test"]
    passed = [line.removeprefix("PASS: ") for line in text.splitlines() if line.startswith("PASS: ")]
    if sorted(passed) != sorted(expected):
        raise SourceError(f"upstream test identities differ: {passed}")
    if digest(prefix / "lib/libtorrent.a") != production_hash:
        raise SourceError("upstream tests modified the production archive")
    (check_dir / "production-archive.sha256").write_text(production_hash + "\n")
    print("PASS upstream engine suite: 9 executed, 0 failed, 0 skipped", flush=True)
    print(f"Evidence: {check_dir}", flush=True)


if __name__ == "__main__":
    main()
