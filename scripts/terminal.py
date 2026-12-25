#!/usr/bin/env python3
"""Extend a verified engine build with the pinned terminal client."""

import argparse
import json
from pathlib import Path
import shutil

from build import PROJECT, SourceError, acquire, digest, run
from gui import build_gui, enable_gui
from provenance import input_identity, save_inventory, verify_engine, verify_input_identity


def copy_stripped(executable, destination, env, log):
    shutil.copy2(executable, destination)
    run([env["STRIP"], "--strip-all", str(destination)], executable.parent, env, log)


def build_terminal(args):
    work = args.work_dir.resolve()
    selected_inputs = input_identity(work)
    engine_hash = verify_engine(work)
    arch = json.loads((work / "inputs.json").read_text()).get("arch", "x86_64")
    target = json.loads((work / "audit.json").read_text())["machine"]
    env = json.loads((work / "environment.json").read_text())
    prefix = work / "stage"
    acquire(PROJECT / "upstream-sources.json", work / "pristine", args.download_dir.resolve())
    terminal = work / "terminal"
    if terminal.exists():
        raise SourceError("terminal work already exists; preserve it and select a fresh engine build")
    terminal.mkdir()
    logs = terminal / "logs"
    logs.mkdir()
    source = terminal / "rtorrent"
    shutil.copytree(work / "pristine/rtorrent", source)
    artifacts = terminal / "artifacts"
    artifacts.mkdir()
    gui_archive = terminal / "desktop-build/librtorrent-gui.a"
    enable_gui(source, gui_archive)
    run(["autoreconf", "-fiv"], source, env, logs / "rtorrent.log")
    run([str(source / "configure"), f"--host={target}", f"--prefix={prefix}",
         "--enable-static", "--disable-shared", "--disable-execinfo", "--with-ncursesw"], source, env, logs / "rtorrent.log")
    build_gui(work, terminal, source, target, env, args.download_dir.resolve(), args.offline, args.jobs)
    link_flags = env["LDFLAGS"] + " -Wl,-Map=" + str(artifacts / "planb-torrent.map")
    run(["make", f"-j{args.jobs}", "V=1", "LDFLAGS=" + link_flags], source, env, logs / "rtorrent.log")
    binary = artifacts / f"planb-torrent-linux-{arch}"
    copy_stripped(source / "src/rtorrent", binary, env, logs / "rtorrent.log")
    if digest(prefix / "lib/libtorrent.a") != engine_hash:
        raise SourceError("terminal build changed the verified engine archive")
    map_text = (artifacts / "planb-torrent.map").read_text()
    for name in ("torrent", "ncursesw", "curl", "ssl", "crypto", "z"):
        if str(prefix / f"lib/lib{name}.a") not in map_text:
            raise SourceError(f"client link map does not name the staged lib{name}.a")
    if "libcppunit.a" in map_text:
        raise SourceError("client link map includes test-only CppUnit")
    verify_input_identity(work, selected_inputs)
    verify_engine(work, allow_stage_additions=True)
    save_inventory(prefix, terminal / "stage-inventory.json")
    (artifacts / "build.json").write_text(json.dumps({
        "binary_sha256": digest(binary), "engine_archive_sha256": engine_hash,
        **selected_inputs,
        "engine_inputs_sha256": digest(work / "inputs.json"),
        "engine_audit_sha256": digest(work / "audit.json"),
        "stage_inventory_sha256": digest(terminal / "stage-inventory.json"),
        "link_map_sha256": digest(artifacts / "planb-torrent.map"),
        "link_flags": link_flags,
        "compiler_version": run([env["CXX"], "--version"], source, env),
        "linker_version": run([str(Path(env["AR"]).with_name(f"{target}-ld")), "--version"], source, env),
        "ncurses_flags": run([env["PKG_CONFIG"], "--libs", "ncursesw"], source, env),
        "features": "ncursesw; built-in scripting; Lua/XMLRPC/systemd omitted; execinfo disabled",
    }, indent=2) + "\n")
    print(f"Terminal artifact: {binary}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--download-dir", type=Path, required=True)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--jobs", type=int, default=2)
    args = parser.parse_args()
    if not 1 <= args.jobs <= 32:
        parser.error("--jobs must be between 1 and 32")
    build_terminal(args)


if __name__ == "__main__":
    main()
