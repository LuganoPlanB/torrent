#!/usr/bin/env python3
"""Run one cold or restored-cache build, using the supplied action compilers."""
import argparse
from contextlib import redirect_stdout
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tarfile

from build import PROJECT, TARGET, SourceError, build_inputs, digest
from provenance import inventory, save_inventory, verify_inventory, verify_terminal
from artifacts import CLI, TOP_LEVEL, allowed, build_source_archives, graphics_notices, verify_export, write_manifest
from terminal import copy_stripped


def key(cc, cxx, resolved):
    lock = json.loads(resolved)
    data = {"target": TARGET, "sdk": lock["sdk"]["sha256"],
            "compiler": digest(cc), "cxx": digest(cxx),
            "compiler_sysroot": hashlib.sha256(json.dumps(inventory(cc.parent.parent), sort_keys=True).encode()).hexdigest(),
            "recipes": {name: digest(PROJECT / name) for name in (
                "scripts/build.py", "scripts/terminal.py", "scripts/gui.py",
                "desktop/CMakeLists.txt", "scripts/resolve_inputs.py",
                "desktop/combined.cpp", "desktop/combined.h", "desktop/workspace.cpp",
                "desktop/workspace.h", "desktop/clay.c")},
            "build_inputs": hashlib.sha256(resolved).hexdigest(),
            "ccache": subprocess.check_output(["ccache", "--version"], text=True).splitlines()[0]}
    return "x86_64-" + hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest(), data


def stats(cache):
    text = subprocess.check_output(["ccache", "--print-stats"], env=dict(os.environ, CCACHE_DIR=str(cache)), text=True)
    return {name: int(value) for name, value in (line.split() for line in text.splitlines())}


def hits(values):
    return values.get("direct_cache_hit", 0) + values.get("preprocessed_cache_hit", 0)


def cache_inventory(root):
    # Safe tar extraction may tighten modes; cached object bytes and link
    # targets determine identity, independently of those permission changes.
    return {name: {key: value for key, value in item.items() if key != "mode"}
            for name, item in inventory(root).items()}


def cache_proofs(work, cache, env, logs, checks):
    before = stats(cache)
    for language, driver in (("c", "CC"), ("cc", "CXX")):
        source = work / ("cache-proof." + language)
        source.write_text("int planb_cache_restore_probe(int value) { return value + 1; }\n")
        flags = shlex.split(env["CFLAGS" if driver == "CC" else "CXXFLAGS"])
        command([env[driver], *flags, "-g", "-c", source.name, "-o", source.name + ".o"],
                work, env, logs / (language + "-cache-proof.log"), checks)
    after = stats(cache)
    return dict(hits=hits(after) - hits(before), misses=after.get("cache_miss", 0) - before.get("cache_miss", 0))


def command(args, cwd, env, log, checks):
    started = datetime.now(timezone.utc).isoformat()
    with log.open("w") as output:
        result = subprocess.run(list(map(str, args)), cwd=cwd, env=env, stdout=output, stderr=subprocess.STDOUT)
    checks.append(dict(command=list(map(str, args)), cwd=str(cwd), exit=result.returncode, log=str(log),
                       sha256=digest(log), startedAt=started, observedAt=datetime.now(timezone.utc).isoformat()))
    if result.returncode:
        raise SourceError(f"command failed ({result.returncode}): {log}")


def export_evidence(work, logs, export, desktop_downloads=None):
    selected = {}
    licenses = work / "sdk/dyne" / TARGET / "share/licenses"
    sdk_inventory = json.loads((work / "sdk-inventory.json").read_text())
    for name, checksum in graphics_notices(sdk_inventory, TARGET).items():
        path = licenses / name
        if not path.is_file() or path.is_symlink() or digest(path) != checksum:
            raise SourceError(f"missing or changed Dyne SDK notice: {name}")
        selected["evidence/graphics/" + name] = path
    if desktop_downloads is not None:
        build_archives, desktop_archives = build_source_archives(PROJECT, json.loads((work / "build-inputs.json").read_text()))
        for directory, archives in ((work / "archives", build_archives), (desktop_downloads, desktop_archives)):
            for name, checksum in archives.items():
                source = directory / name
                if source.is_symlink() or not source.is_file() or digest(source) != checksum:
                    raise SourceError(f"missing or changed build source archive: {name}")
                selected["evidence/sources/" + name] = source
    for path in logs.rglob("*"):
        relative = "logs/" + path.relative_to(logs).as_posix()
        if path.is_file() and allowed(relative):
            selected[relative] = path
    for source_root in (work / "logs", work / "terminal/logs"):
        for path in source_root.rglob("*"):
            relative = "evidence/" + path.relative_to(work).as_posix()
            if path.is_file() and allowed(relative):
                selected[relative] = path
    for name in ("inputs.json", "audit.json", "environment.json", "toolchain.json", "sdk-inventory.json",
                 "stage-inventory.json", "wrappers-inventory.json", "terminal/stage-inventory.json"):
        selected["evidence/" + name] = work / name
    selected["upstream-sources.json"] = PROJECT / "upstream-sources.json"
    selected["build-inputs.json"] = work / "build-inputs.json"
    for path in export.rglob("*"):
        if path.is_file() or path.is_symlink():
            name = path.relative_to(export).as_posix()
            if path.is_symlink() or (name not in selected and name not in TOP_LEVEL):
                raise SourceError(f"existing export contains unexpected file; preserve it: {name}")
    for name, source in selected.items():
        if source.is_symlink():
            raise SourceError(f"artifact evidence must be a regular file: {source}")
        target = export / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=PROJECT, text=True).strip()
    clean = not subprocess.check_output(["git", "status", "--porcelain"], cwd=PROJECT, text=True).strip()
    if clean:
        with (export / "project-source.tar").open("wb") as output:
            subprocess.run(["git", "archive", "--format=tar", commit], cwd=PROJECT, stdout=output, check=True)
    else:
        # Local rehearsals must carry the dirty candidate actually exercised, including new sources.
        names = subprocess.check_output(["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"], cwd=PROJECT).split(b"\0")
        with tarfile.open(export / "project-source.tar", "w") as archive:
            for name in sorted(set(os.fsdecode(value) for value in names if value)):
                path = PROJECT / name
                if path.is_symlink():
                    raise SourceError("project source must not contain symlinks: " + name)
                if path.is_file():
                    info = archive.gettarinfo(str(path), arcname=name)
                    info.mtime = info.uid = info.gid = 0
                    info.uname = info.gname = ""
                    with path.open("rb") as source:
                        archive.addfile(info, source)
    (export / "project.json").write_text(json.dumps(dict(commit=commit, clean=clean,
        source_archive_sha256=digest(export / "project-source.tar")), sort_keys=True, indent=2) + "\n")
    binary = export / "planb-torrent-linux-x86_64"
    if digest(binary) != verify_terminal(work)["binary_sha256"]:
        raise SourceError("exported artifact differs from verified binary")
    write_manifest(export)


def changed_input(work, cache, logs, jobs, checks):
    source = work / "terminal/rtorrent"
    main = source / "src/main.cc"
    original = main.read_bytes()
    marker = b'\nextern "C" int planb_cache_probe() { return 7; }\n'
    env = json.loads((work / "environment.json").read_text())
    build = verify_terminal(work)
    probe = logs / "changed-input"
    probe.mkdir()
    flags = env["LDFLAGS"] + " -Wl,-Map=" + str(probe / "variant.map")
    before = stats(cache)
    try:
        main.write_bytes(original + marker)
        command(["make", f"-j{jobs}", "V=1", "LDFLAGS=" + flags], source, env, probe / "compile.log", checks)
        after = stats(cache)
        if after.get("cache_miss", 0) <= before.get("cache_miss", 0):
            raise SourceError("changed source did not cause an actual compiler cache miss")
        symbols = subprocess.check_output([env["NM"], str(source / "src/main.o")], text=True)
        if "planb_cache_probe" not in symbols:
            raise SourceError("changed translation unit did not contain the injected symbol")
        (probe / "symbols.txt").write_text("\n".join(line for line in symbols.splitlines()
                                                     if "planb_cache_probe" in line) + "\n")
        variant = probe / "variant"
        copy_stripped(source / "src/rtorrent", variant, env, probe / "strip.log")
        spec = importlib.util.spec_from_file_location("check_terminal", PROJECT / "scripts/check-terminal.py")
        checker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(checker)
        runtime = probe / "runtime"
        runtime.mkdir()
        with (probe / "runtime.log").open("w") as output, redirect_stdout(output):
            checker.runtime_checks(variant, runtime)
        report = dict(before=before, after=after, changed_source_sha256=digest(main), variant_sha256=digest(variant),
                      actual_misses=after["cache_miss"] - before.get("cache_miss", 0), marker="planb_cache_probe")
    finally:
        main.write_bytes(original)
        command(["make", f"-j{jobs}", "V=1", "LDFLAGS=" + flags], source, env, probe / "restore.log", checks)
    restored = probe / "restored"
    copy_stripped(source / "src/rtorrent", restored, env, probe / "strip.log")
    if digest(restored) != build["binary_sha256"]:
        raise SourceError("restored pinned source did not reproduce the verified terminal binary")
    verify_terminal(work)
    report["restored_binary_sha256"] = build["binary_sha256"]
    (probe / "result.json").write_text(json.dumps(report, indent=2) + "\n")


def phase(args):
    work = args.work_dir.resolve()
    cache = args.cache_dir.resolve()
    if work.exists():
        raise SourceError("CI work directory already exists; preserve it and select a fresh one")
    downloads = args.download_dir.resolve()
    selected = os.environ.get("PLANB_BUILD_INPUTS")
    if args.phase == "warm":
        input_path = Path(selected) if selected else args.bundle_dir / "build-inputs.json"
        if not input_path.is_file():
            raise SourceError(f"missing cold build input snapshot: {input_path}")
        resolved = input_path.read_bytes()
    else:
        input_path = Path(selected) if selected else downloads / "build-inputs.json"
        resolved = build_inputs(downloads, args.offline)
    identity, identity_data = key(args.cc.absolute(), args.cxx.absolute(), resolved)
    if args.phase == "cold":
        if cache.exists() and any(cache.iterdir()):
            raise SourceError("cold build requires an empty compiler cache")
        cache.mkdir(parents=True, exist_ok=True)
    else:
        manifest = json.loads((args.bundle_dir / "cache.json").read_text())
        if manifest["identity"] != identity:
            raise SourceError("cache architecture/compiler/sysroot/flags key mismatch")
        bundle = args.bundle_dir / "compiler-cache.tar"
        if digest(bundle) != manifest["archive_sha256"]:
            raise SourceError("compiler cache bundle digest mismatch")
        verify_export(args.bundle_dir)
        if not cache.exists() or not any(cache.iterdir()):
            cache.mkdir(parents=True, exist_ok=True)
            with tarfile.open(bundle) as archive:
                archive.extractall(cache, filter="data")
        if cache_inventory(cache) != json.loads((args.bundle_dir / "cache-inventory.json").read_text()):
            raise SourceError("restored compiler cache differs from cold snapshot")
    env = dict(os.environ, CCACHE_DIR=str(cache), PLANB_BUILD_INPUTS=str(input_path.resolve()))
    subprocess.run(["ccache", "--zero-stats"], env=env, check=True, stdout=subprocess.DEVNULL)
    logs = work.with_name(work.name + "-logs")
    logs.mkdir(parents=True)
    checks = []
    command(["python3", "scripts/build.py", "--work-dir", work, "--download-dir", args.download_dir.resolve(),
             "--terminal", "--jobs", args.jobs, "--cc", args.cc.absolute(), "--cxx", args.cxx.absolute(),
             *(["--offline"] if args.offline else [])], PROJECT, env, logs / "build.log", checks)
    for name in ("engine", "terminal"):
        command(["python3", f"scripts/check-{name}.py", "--work-dir", work, "--jobs", args.jobs],
                PROJECT, env, logs / f"{name}.log", checks)
    command(["python3", "scripts/client.py", "--output", work / CLI], PROJECT, env, logs / "cli-build.log", checks)
    for name in ("session", "cli"):
        command(["python3", "scripts/check-session.py", "--binary", work / "terminal/artifacts/planb-torrent-linux-x86_64",
                 "--work-dir", work / (name + "-check"),
                 *(["--cli", work / CLI] if name == "cli" else [])], PROJECT, env, logs / (name + ".log"), checks)
    command(["./check"], PROJECT, env, logs / "offline.log", checks)
    build_env = json.loads((work / "environment.json").read_text())
    proof = cache_proofs(work, cache, build_env, logs, checks)
    values = stats(cache)
    if not values.get("cache_miss", 0) and args.phase == "cold":
        raise SourceError("cold build did not record compiler misses")
    if args.phase == "warm":
        cold_values = manifest["cold_statistics"]
        if (proof != {"hits": 2, "misses": 0} or hits(values) <= hits(cold_values) or
                values.get("cache_miss", 0) >= cold_values.get("cache_miss", 0)):
            raise SourceError("restored cache produced no compiler hits")
        changed_input(work, cache, logs, args.jobs, checks)
        command(["python3", "scripts/check-terminal.py", "--work-dir", work, "--jobs", args.jobs],
                PROJECT, env, logs / "restored-terminal.log", checks)
    verified = verify_terminal(work)
    export = work / "export"
    export.mkdir()
    binary = work / "terminal/artifacts/planb-torrent-linux-x86_64"
    shutil.copy2(binary, export / binary.name)
    (export / (binary.name + ".sha256")).write_text(verified["binary_sha256"] + "  " + binary.name + "\n")
    for name in ("build.json", "planb-torrent.map"):
        shutil.copy2(work / "terminal/artifacts" / name, export / name)
    for name in (CLI, CLI + ".sha256"):
        shutil.copy2(work / name, export / name)
    (export / "statistics.json").write_text(json.dumps(values, indent=2) + "\n")
    (export / "checks.json").write_text(json.dumps(checks, indent=2) + "\n")
    if args.phase == "cold":
        (export / "cache-inventory.json").write_text(json.dumps(cache_inventory(cache), sort_keys=True, indent=2) + "\n")
        with tarfile.open(export / "compiler-cache.tar", "w") as archive:
            for path in sorted(cache.iterdir()):
                archive.add(path, arcname=path.name)
        (export / "cache.json").write_text(json.dumps(dict(identity=identity, data=identity_data,
            archive_sha256=digest(export / "compiler-cache.tar"), cold_statistics=values), indent=2) + "\n")
    summary = dict(phase=args.phase, identity=identity, external_compiler=str(args.cc.absolute()),
                   compiler_hits=hits(values), compiler_misses=values.get("cache_miss", 0),
                   restoration_proof=proof,
                   binary_sha256=verified["binary_sha256"], checks=checks,
                   hosted_run={name: os.environ.get(name) for name in (
                       "GITHUB_REPOSITORY", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "GITHUB_SHA", "GITHUB_EVENT_NAME")}
                   if os.environ.get("GITHUB_ACTIONS") == "true" else None)
    (export / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    export_evidence(work, logs, export, args.download_dir.resolve() if args.phase == "warm" else None)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as output:
            output.write("identity=" + identity + "\n")
    print(json.dumps({key: value for key, value in summary.items() if key != "checks"}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("cold", "warm"))
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--download-dir", type=Path, required=True)
    parser.add_argument("--cache-dir", type=Path, required=True)
    parser.add_argument("--bundle-dir", type=Path)
    parser.add_argument("--cc", type=Path, required=True)
    parser.add_argument("--cxx", type=Path, required=True)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--jobs", type=int, default=2)
    args = parser.parse_args()
    if not 1 <= args.jobs <= 32 or (args.phase == "warm" and args.bundle_dir is None):
        parser.error("--jobs must be 1..32; warm requires --bundle-dir")
    phase(args)
