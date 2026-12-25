#!/usr/bin/env python3
"""Build the pinned static musl engine in a new, isolated work directory."""

import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tarfile

from acquire import SourceError, acquire, digest, load_manifest
from provenance import inventory, input_identity, save_inventory, verify_input_identity

PROJECT = Path(__file__).resolve().parents[1]
TARGET = "x86_64-linux-musl"
ELF_MACHINES = {
    TARGET: "Advanced Micro Devices X86-64",
    "aarch64-linux-musl": "AArch64",
    "arm-linux-musleabihf": "ARM",
    "riscv64-linux-musl": "RISC-V",
}


def run(command, cwd, env, log=None):
    print(shlex.join(map(str, command)), flush=True)
    if log is None:
        return subprocess.check_output(command, cwd=cwd, env=env, text=True).strip()
    with log.open("a") as output:
        output.write("\n$ " + shlex.join(map(str, command)) + "\n")
        output.flush()
        subprocess.run(command, cwd=cwd, env=env, stdout=output, stderr=subprocess.STDOUT, check=True)


def verified_archive(item, downloads, offline, snapshot=None):
    path = downloads / item["name"]
    if not path.exists():
        if offline:
            raise SourceError(f"missing offline archive: {path}")
        temporary = path.with_suffix(path.suffix + ".part")
        try:
            subprocess.run([
                "curl", "--fail", "--silent", "--show-error", "--location",
                "--proto", "=https", "--proto-redir", "=https", "--connect-timeout", "15",
                "--max-time", "180", "--max-filesize", "268435456",
                "--output", str(temporary), item["url"],
            ], check=True, timeout=190)
            if digest(temporary) != item["sha256"]:
                raise SourceError(f"archive SHA-256 mismatch: {item['name']}")
            temporary.rename(path)
        except subprocess.SubprocessError as error:
            raise SourceError(f"download failed for {item['name']}: {error}") from error
        finally:
            temporary.unlink(missing_ok=True)
    if path.is_symlink() or not path.is_file() or digest(path) != item["sha256"]:
        raise SourceError(f"archive SHA-256 mismatch: {item['name']}")
    if snapshot is not None:
        # Execute/extract only the private snapshot whose bytes were checked,
        # even if a mutable external cache changes during or after copying.
        private = snapshot / item["name"]
        with path.open("rb") as incoming, private.open("xb") as outgoing:
            remaining = 256 * 1024 * 1024
            while chunk := incoming.read(min(1024 * 1024, remaining + 1)):
                if len(chunk) > remaining:
                    raise SourceError(f"archive exceeds snapshot limit: {item['name']}")
                outgoing.write(chunk)
                remaining -= len(chunk)
        if digest(private) != item["sha256"]:
            raise SourceError(f"archive snapshot SHA-256 mismatch: {item['name']}")
        return private
    return path


def unpack(archive, destination):
    destination.mkdir()
    with tarfile.open(archive) as bundle:
        bundle.extractall(destination, filter="data")
    entries = list(destination.iterdir())
    if len(entries) != 1 or not entries[0].is_dir():
        raise SourceError(f"expected one archive root: {archive}")
    return entries[0]


def stage_sdk_dependencies(sdk, prefix, ncurses_version):
    libraries = ["z", "ssl", "crypto", "curl", "ssh2", "ncursesw"]
    modules = ["zlib", "openssl", "libssl", "libcrypto", "libcurl", "libssh2"]
    headers = ["zlib.h", "zconf.h", "zlib_name_mangling.h", "openssl", "curl",
               "libssh2.h", "libssh2_publickey.h", "libssh2_sftp.h", "ncursesw"]
    (prefix / "lib/pkgconfig").mkdir(parents=True)
    (prefix / "include").mkdir()
    paths = ([f"lib/lib{name}.a" for name in libraries] +
             [f"lib/pkgconfig/{name}.pc" for name in modules] +
             [f"include/{name}" for name in headers])
    for name in paths:
        source = sdk / name
        if not source.exists() or sdk.resolve() not in source.resolve().parents:
            raise SourceError(f"missing or out-of-tree SDK dependency: {source}")
        if source.is_dir():
            shutil.copytree(source, prefix / name)
        else:
            shutil.copy2(source, prefix / name)
    # The SDK ships wide-character curses with terminfo built in and
    # without pkg-config metadata. Point Autoconf at the staged copy.
    (prefix / "lib/pkgconfig/ncursesw.pc").write_text(
        "prefix=${pcfiledir}/../..\n"
        "Name: ncursesw\nDescription: Dyne SDK wide-character curses\n"
        f"Version: {ncurses_version}\n"
        "Libs: -L${prefix}/lib -lncursesw\nCflags: -I${prefix}/include/ncursesw\n")


def compiler_wrapper(path, compiler, cache):
    # ccache is invoked only for compilations; configure and final links use
    # the real target driver. Keep argument boundaries through both branches.
    path.write_text(
        "#!/bin/sh\n" +
        ("for arg do\n  if [ \"$arg\" = -c ]; then\n    exec " +
         shlex.join([cache, str(compiler)]) + " \"$@\"\n  fi\ndone\n" if cache else "") +
        "exec " + shlex.quote(str(compiler)) + " \"$@\"\n"
    )
    path.chmod(0o755)


def environment(work, compiler, prefix, target=TARGET):
    # No inherited CPATH/LIBRARY_PATH/pkg-config or user configuration may
    # introduce host packages. Host PATH supplies build utilities only.
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
           "HOME": str(work / "home"), "LC_ALL": "C", "TZ": "UTC"}
    (work / "home").mkdir()
    for key in ("CCACHE_DIR", "CCACHE_TEMPDIR", "CCACHE_DISABLE"):
        if key in os.environ:
            env[key] = os.environ[key]
    env["CCACHE_BASEDIR"] = str(work)
    env["CCACHE_COMPILERCHECK"] = "content"
    env["CCACHE_NOHASHDIR"] = "true"
    wrappers = work / "wrappers"
    wrappers.mkdir()
    cache = shutil.which("ccache")
    for name, suffix in (("CC", "gcc"), ("CXX", "g++")):
        compiler_wrapper(wrappers / name, compiler / f"{target}-{suffix}", cache)
        env[name] = str(wrappers / name)
    for name, suffix in (("AR", "ar"), ("RANLIB", "ranlib"), ("NM", "nm"), ("STRIP", "strip")):
        env[name] = str(compiler / f"{target}-{suffix}")
    pkg = wrappers / "pkg-config"
    pkg.write_text("#!/bin/sh\nexec " + shlex.quote(shutil.which("pkg-config")) + " --static \"$@\"\n")
    pkg.chmod(0o755)
    env.update(PKG_CONFIG=str(pkg), PKG_CONFIG_PATH="",
               PKG_CONFIG_LIBDIR=str(prefix / "lib/pkgconfig"), PKG_CONFIG_SYSROOT_DIR="",
               PKG_CONFIG_ALLOW_SYSTEM_LIBS="1", PKG_CONFIG_ALLOW_SYSTEM_CFLAGS="1",
               CONFIG_SITE="/dev/null", CFLAGS=f"-O2 -g0 -ffile-prefix-map={work}=.",
               CXXFLAGS=f"-O2 -g0 -ffile-prefix-map={work}=.",
               CPPFLAGS=f"-I{prefix}/include",
               LDFLAGS=f"-static -static-libgcc -static-libstdc++ -L{prefix}/lib")
    if target == "arm-linux-musleabihf":
        # GCC's EABI divide-by-zero helper needs raise after libc has been
        # scanned. Keep the stack non-executable with legacy ARM assembly.
        env["LDFLAGS"] += " -Wl,-u,raise,-z,noexecstack"
    return env


def audit(prefix, compiler, env, output, target=TARGET):
    """Resolve every private dependency and link using explicit staged archives."""
    flags = shlex.split(run([env["PKG_CONFIG"], "--libs", "libtorrent"], prefix, env))
    archives = []
    for flag in flags:
        if flag.startswith("-L") and Path(flag[2:]).resolve() != (prefix / "lib").resolve():
            raise SourceError(f"foreign library search path: {flag}")
        if flag.startswith("-l"):
            name = flag[2:]
            archive = prefix / "lib" / f"lib{name}.a"
            if not archive.is_file():
                # Only standard runtime archives can come from the compiler.
                if name not in {"pthread", "atomic", "m", "dl", "rt"}:
                    raise SourceError(f"missing required staged archive: {archive}")
                archive = Path(run([str(compiler / f"{target}-gcc"), f"-print-file-name=lib{name}.a"], prefix, env))
                if not archive.is_file() or compiler.parent.resolve() not in archive.resolve().parents:
                    raise SourceError(f"foreign compiler archive: {archive}")
            if archive.is_symlink():
                raise SourceError(f"archive must be regular, not a symlink: {archive}")
            archives.append(archive)
        elif not flag.startswith("-L") and flag != "-pthread":
            raise SourceError(f"unexpected package link flag: {flag}")
    if not archives or prefix / "lib/libtorrent.a" not in archives:
        raise SourceError("pkg-config did not resolve libtorrent.a")
    members = {}
    for archive in dict.fromkeys(archives):
        listing = run([env["AR"], "t", str(archive)], prefix, env).splitlines()
        # Empty musl compatibility archives (pthread/dl/rt) are intentional.
        if not listing and archive.parent == prefix / "lib":
            raise SourceError(f"empty staged archive: {archive}")
        headers = run([str(compiler / f"{target}-readelf"), "-h", str(archive)], prefix, env)
        machines = [line.split(":", 1)[1].strip() for line in headers.splitlines() if "Machine:" in line]
        if listing and (not machines or set(machines) != {ELF_MACHINES[target]}):
            raise SourceError(f"archive contains an unexpected target machine: {archive}")
        members[str(archive)] = {"sha256": digest(archive), "members": listing,
                                 "machine": sorted(set(machines)), "elfMembers": len(machines)}
    probe = output.parent / "link-probe.cc"
    probe.write_text('#include <torrent/torrent.h>\nint main() { torrent::initialize(); torrent::cleanup(); }\n')
    # Replace each -l with its audited path so a host library cannot substitute.
    iterator = iter(archives)
    resolved = [str(next(iterator)) if flag.startswith("-l") else flag for flag in flags]
    command = [env["CXX"], "-std=c++20", "-static", "-I" + str(prefix / "include"), str(probe),
               "-o", str(output.parent / "link-probe"), "-Wl,-Map=" + str(output.parent / "link-probe.map"), *resolved]
    run(command, prefix, env, output.parent / "audit-link.log")
    report = {"flags": flags, "resolved": resolved, "archives": members,
              "compiler": run([str(compiler / f"{target}-gcc"), "--version"], prefix, env),
              "machine": run([str(compiler / f"{target}-gcc"), "-dumpmachine"], prefix, env),
              "sysroot": run([str(compiler / f"{target}-gcc"), "-print-sysroot"], prefix, env)}
    output.write_text(json.dumps(report, indent=2) + "\n")
    return report


def build_inputs(downloads, offline):
    """Reuse the run snapshot, or resolve dependencies for a local build."""
    if selected := os.environ.get("PLANB_BUILD_INPUTS"):
        return Path(selected).read_bytes()
    path = downloads / "build-inputs.json"
    if not offline:
        from resolve_inputs import resolve
        path.write_text(json.dumps(resolve(downloads), sort_keys=True, indent=2) + "\n")
    elif not path.is_file():
        raise SourceError(f"missing resolved build inputs: {path}")
    return path.read_bytes()


def build(args):
    if sys.version_info < (3, 12):
        raise SourceError("Python 3.12+ is required for filtered SDK extraction")
    for tool in ("make", "autoconf", "automake", "libtoolize", "autoreconf", "pkg-config", "curl"):
        if not shutil.which(tool):
            raise SourceError(f"missing build utility: {tool}")
    work = args.work_dir.resolve()
    if any(c.isspace() for c in str(work)):
        raise SourceError("Autotools work directory must not contain whitespace")
    if work.exists():
        raise SourceError("work directory already exists; preserve it and select a fresh directory")
    downloads = args.download_dir.resolve()
    downloads.mkdir(parents=True, exist_ok=True)
    resolved = build_inputs(downloads, args.offline)
    lock = json.loads(resolved)
    sdk_pin = lock["sdk"] if args.arch == "x86_64" else lock["cross_sdks"][args.arch]
    target = sdk_pin["target"]
    # Verify all external bytes before executing any of them.
    upstream = load_manifest(PROJECT / "upstream-sources.json")
    source_inputs = [{"name": f"{item['name']}-{item['revision']}.tar.gz",
                      "url": f"https://codeload.github.com/rakshasa/{item['name']}/tar.gz/{item['revision']}",
                      "sha256": item["archive_sha256"]} for item in upstream]
    test_sources = lock["test_sources"] if args.arch == "x86_64" else []
    inputs = [sdk_pin, *test_sources, *source_inputs]
    work.mkdir(parents=True)
    (work / "build-inputs.json").write_bytes(resolved)
    selected_inputs = input_identity(work)
    snapshots = work / "archives"
    snapshots.mkdir()
    archives = {item["name"]: verified_archive(item, downloads, args.offline, snapshots) for item in inputs}
    logs = work / "logs"
    logs.mkdir()
    pristine = work / "pristine"
    acquire(PROJECT / "upstream-sources.json", pristine, downloads)
    sdk = unpack(archives[sdk_pin["name"]], work / "sdk")
    save_inventory(work / "sdk", work / "sdk-inventory.json")
    compiler = sdk / "gcc-musl/bin"
    if bool(args.cc) != bool(args.cxx):
        raise SourceError("--cc and --cxx must be supplied together")
    if args.cc:
        selected = args.cc.absolute().parent
        if (args.cc.name != f"{target}-gcc" or args.cxx.name != f"{target}-g++" or
                args.cxx.absolute().parent != selected or
                inventory(selected.parent) != inventory(compiler.parent)):
            raise SourceError("selected action compiler/sysroot differs from locked SDK")
        compiler = selected
    (work / "toolchain.json").write_text(json.dumps({
        "root": str(compiler.parent), "CC": str(compiler / f"{target}-gcc"),
        "CXX": str(compiler / f"{target}-g++"), "external": bool(args.cc),
    }, indent=2) + "\n")
    prefix = work / "stage"
    ncurses = sdk / target / "include/ncursesw/curses.h"
    version = next(line.split('"')[1] for line in ncurses.read_text().splitlines()
                   if line.startswith("#define NCURSES_VERSION "))
    stage_sdk_dependencies(sdk / target, prefix, version)
    env = environment(work, compiler, prefix, target)
    (work / "environment.json").write_text(json.dumps(env, indent=2) + "\n")
    save_inventory(work / "wrappers", work / "wrappers-inventory.json")
    if run([str(compiler / f"{target}-gcc"), "-dumpmachine"], work, env) != target:
        raise SourceError("unexpected compiler target")
    sources = work / "sources"
    sources.mkdir()
    common = [f"--host={target}", f"--prefix={prefix}", "--enable-static", "--disable-shared"]
    for item in test_sources:
        source = unpack(archives[item["name"]], sources / "cppunit")
        log = logs / "cppunit.log"
        run([str(source / "configure"), *common, "--disable-doxygen"], source, env, log)
        run(["make", f"-j{args.jobs}"], source, env, log)
        run(["make", "install"], source, env, log)
    engine = sources / "libtorrent"
    shutil.copytree(pristine / "libtorrent", engine)
    # The SDK curl has no compiled CA bundle. Keep the existing application
    # default, which rTorrent can override with network.http.cacert.set.
    curl_stack = engine / "src/net/curl_stack.h"
    text = curl_stack.read_text()
    member = "  std::string         m_http_ca_cert;"
    if text.count(member) != 1:
        raise SourceError("unexpected libtorrent CA bundle declaration")
    curl_stack.write_text(text.replace(member, member[:-1] + '{"/etc/ssl/cert.pem"};'))
    log = logs / "libtorrent.log"
    run(["autoreconf", "-fiv"], engine, env, log)
    run([str(engine / "configure"), *common, "--disable-execinfo"], engine, env, log)
    run(["make", f"-j{args.jobs}", "V=1"], engine, env, log)
    run(["make", "install"], engine, env, log)
    audit(prefix, compiler, env, work / "audit.json", target)
    save_inventory(prefix, work / "stage-inventory.json")
    verify_input_identity(work, selected_inputs)
    (work / "inputs.json").write_text(json.dumps({
        **selected_inputs, "arch": args.arch,
        "environment_sha256": digest(work / "environment.json"),
        "toolchain_sha256": digest(work / "toolchain.json"),
        "engine_audit_sha256": digest(work / "audit.json"),
        "sdk_inventory_sha256": digest(work / "sdk-inventory.json"),
        "wrappers_inventory_sha256": digest(work / "wrappers-inventory.json"),
        "stage_inventory_sha256": digest(work / "stage-inventory.json"),
        "inputs": inputs,
    }, indent=2) + "\n")
    print(f"Static engine staged: {prefix}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--download-dir", type=Path, required=True)
    parser.add_argument("--offline", action="store_true", help="require every locked archive locally")
    parser.add_argument("--arch", choices=("x86_64", "arm_64", "arm_hf", "riscv_64"), default="x86_64")
    parser.add_argument("--terminal", action="store_true", help="also build the pinned ncurses terminal client")
    parser.add_argument("--cc", type=Path, help="verified musl-action CC output; used directly")
    parser.add_argument("--cxx", type=Path, help="verified musl-action CXX output; used directly")
    parser.add_argument("--jobs", type=int, default=2)
    args = parser.parse_args()
    if not 1 <= args.jobs <= 32:
        parser.error("--jobs must be between 1 and 32")
    try:
        build(args)
        if args.terminal:
            from terminal import build_terminal
            build_terminal(args)
    except (SourceError, OSError, ValueError, tarfile.TarError, subprocess.SubprocessError) as error:
        print(f"build: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
