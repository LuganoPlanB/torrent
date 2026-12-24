#!/usr/bin/env python3
"""Extend a verified engine build with ncurses and the pinned terminal client."""

import argparse
import json
from pathlib import Path
import shutil

from build import PROJECT, SourceError, acquire, digest, run, unpack, verified_archive
from gui import build_gui, enable_gui
from provenance import lock_identity, save_inventory, verify_engine, verify_locks


def copy_stripped(executable, destination, env, log):
    shutil.copy2(executable, destination)
    run([env["STRIP"], "--strip-all", str(destination)], executable.parent, env, log)


def build_terminal(args):
    work = args.work_dir.resolve()
    selected_locks = lock_identity()
    engine_hash = verify_engine(work)
    arch = json.loads((work / "inputs.json").read_text()).get("arch", "x86_64")
    target = json.loads((work / "audit.json").read_text())["machine"]
    env = json.loads((work / "environment.json").read_text())
    prefix = work / "stage"
    acquire(PROJECT / "sources.lock.json", work / "pristine", args.download_dir.resolve())
    terminal = work / "terminal"
    if terminal.exists():
        raise SourceError("terminal work already exists; preserve it and select a fresh engine build")
    terminal.mkdir()
    logs = terminal / "logs"
    logs.mkdir()
    archives = terminal / "archives"
    archives.mkdir()
    lock = json.loads((PROJECT / "dependencies.lock.json").read_text())
    item, = lock["terminal_sources"]
    archive = verified_archive(item, args.download_dir.resolve(), args.offline, archives)
    ncurses = unpack(archive, terminal / "ncurses")
    flags = [f"--host={target}", f"--prefix={prefix}", "--without-shared", "--with-normal",
             "--without-debug", "--without-ada", "--without-cxx-binding", "--enable-widec",
             "--enable-pc-files", f"--with-pkg-config-libdir={prefix}/lib/pkgconfig",
             "--with-termlib", "--enable-overwrite", "--without-progs", "--without-tests",
             "--disable-db-install", "--with-default-terminfo-dir=/usr/share/terminfo",
             "--with-terminfo-dirs=/usr/share/terminfo"]
    # ncurses 6.5 predates C23 bool. GCC 16's C23 default makes its configure
    # probe generate a bool macro that breaks C++ <future>; use GNU C17.
    ncurses_env = dict(env, CFLAGS=env["CFLAGS"] + " -std=gnu17")
    run([str(ncurses / "configure"), *flags], ncurses, ncurses_env, logs / "ncurses.log")
    run(["make", f"-j{args.jobs}"], ncurses, ncurses_env, logs / "ncurses.log")
    run(["make", "install"], ncurses, ncurses_env, logs / "ncurses.log")
    source = terminal / "rtorrent"
    shutil.copytree(work / "pristine/rtorrent", source)
    artifacts = terminal / "artifacts"
    artifacts.mkdir()
    gui_archive = terminal / "desktop-build/librtorrent-gui.a"
    enable_gui(source, gui_archive)
    run(["autoreconf", "-fiv"], source, env, logs / "rtorrent.log")
    run([str(source / "configure"), f"--host={target}", f"--prefix={prefix}",
         "--enable-static", "--disable-shared", "--disable-execinfo"], source, env, logs / "rtorrent.log")
    build_gui(work, terminal, source, target, env, args.download_dir.resolve(), args.offline, args.jobs)
    link_flags = env["LDFLAGS"] + " -Wl,-Map=" + str(artifacts / "planb-torrent.map")
    run(["make", f"-j{args.jobs}", "V=1", "LDFLAGS=" + link_flags], source, env, logs / "rtorrent.log")
    binary = artifacts / f"planb-torrent-linux-{arch}"
    copy_stripped(source / "src/rtorrent", binary, env, logs / "rtorrent.log")
    if digest(prefix / "lib/libtorrent.a") != engine_hash:
        raise SourceError("terminal build changed the verified engine archive")
    map_text = (artifacts / "planb-torrent.map").read_text()
    if str(prefix / "lib/libtorrent.a") not in map_text:
        raise SourceError("client link map does not name the staged engine archive")
    verify_locks(selected_locks)
    verify_engine(work, allow_stage_additions=True)
    save_inventory(prefix, terminal / "stage-inventory.json")
    (artifacts / "build.json").write_text(json.dumps({
        "binary_sha256": digest(binary), "engine_archive_sha256": engine_hash,
        **selected_locks,
        "engine_inputs_sha256": digest(work / "inputs.json"),
        "engine_audit_sha256": digest(work / "audit.json"),
        "stage_inventory_sha256": digest(terminal / "stage-inventory.json"),
        "link_map_sha256": digest(artifacts / "planb-torrent.map"),
        "ncurses_archive": item, "link_flags": link_flags,
        "ncurses_cflags": ncurses_env["CFLAGS"],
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
