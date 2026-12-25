#!/usr/bin/env python3
"""Verify static ELF linkage and exercise the real client in an empty root."""

import argparse
import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pty
import select
import shutil
import struct
import subprocess
import tempfile
import termios
import time

from build import PROJECT, SourceError, digest, run
from provenance import verify_terminal


def inspect_elf(binary, output):
    result = subprocess.run(["readelf", "-h", "-l", "-d", str(binary)],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=True)
    output.write_text(result.stdout)
    if "Advanced Micro Devices X86-64" not in result.stdout:
        raise SourceError("unexpected ELF target machine")
    if "INTERP" in result.stdout or "NEEDED" in result.stdout or "There is no dynamic section" not in result.stdout:
        raise SourceError("ELF is dynamic: interpreter or shared dependency present")


def inspect_tls_paths(binary, output):
    # Inspect loadable data, excluding symbols and debug-only build paths.
    strings = subprocess.check_output(["strings", "-d", str(binary)], text=True).splitlines()
    paths = sorted(set(line for line in strings if "/ssl" in line))
    output.write_text("\n".join(paths) + "\n")
    base = "/home/runner/work/musl/musl/dyne/x86_64-linux-musl/etc/ssl"
    sdk_defaults = {f'OPENSSLDIR: "{base}"', base, base + "/cert.pem", base + "/certs",
                    base + "/private", base + "/ct_log_list.cnf"}
    # GCC can pack the first 16 bytes of the application bundle path
    # adjacent to unrelated constants. Keep checking for foreign SSL paths.
    for path in paths:
        prefix, bundle, suffix = path.partition("/etc/ssl/cert.pe")
        if path not in sdk_defaults and (not bundle or "/" in prefix or "/ssl" in suffix):
            raise SourceError(f"TLS runtime paths differ from the pinned SDK and application defaults: {paths}")
    if base + "/cert.pem" not in paths:
        raise SourceError(f"TLS runtime paths differ from the pinned SDK and application defaults: {paths}")



def bencode(value):
    if isinstance(value, int):
        return b"i" + str(value).encode() + b"e"
    if isinstance(value, bytes):
        return str(len(value)).encode() + b":" + value
    if isinstance(value, dict):
        return b"d" + b"".join(bencode(k) + bencode(v) for k, v in sorted(value.items())) + b"e"
    raise TypeError(type(value))


def bdecode(data):
    def parse(offset):
        if data[offset:offset+1] == b"i":
            end = data.index(b"e", offset)
            return int(data[offset+1:end]), end+1
        if data[offset:offset+1] == b"d":
            result = {}
            offset += 1
            while data[offset:offset+1] != b"e":
                key, offset = parse(offset)
                result[key], offset = parse(offset)
            return result, offset+1
        if data[offset:offset+1] == b"l":
            result = []
            offset += 1
            while data[offset:offset+1] != b"e":
                value, offset = parse(offset)
                result.append(value)
            return result, offset+1
        colon = data.index(b":", offset)
        size = int(data[offset:colon])
        return data[colon+1:colon+1+size], colon+1+size
    result, end = parse(0)
    if end != len(data):
        raise SourceError("trailing session bencode data")
    return result


def minimal_command(root, arguments):
    return ["bwrap", "--unshare-user", "--unshare-net", "--unshare-pid", "--die-with-parent",
            "--bind", str(root), "/", "--dev", "/dev", "--proc", "/proc",
            "--clearenv", "--setenv", "HOME", "/home/test", "--setenv", "TERM", "xterm",
            "--setenv", "LC_ALL", "C", "--chdir", "/data", "/bin/planb-torrent", *arguments]


def pty_smoke(command, root, output, timeout=30):
    master, slave = pty.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 120, 0, 0))
    # Disable IXON so Ctrl-Q reaches rTorrent as its documented quit key.
    attrs = termios.tcgetattr(slave)
    attrs[0] &= ~termios.IXON
    termios.tcsetattr(slave, termios.TCSANOW, attrs)
    process = subprocess.Popen(command, stdin=slave, stdout=slave, stderr=slave, start_new_session=True)
    os.close(slave)
    content = bytearray()
    quit_sent = False
    deadline = time.monotonic() + timeout
    try:
        while time.monotonic() < deadline:
            ready, _, _ = select.select([master], [], [], 0.1)
            if ready:
                try:
                    chunk = os.read(master, 65536)
                    if chunk:
                        content.extend(chunk)
                except OSError as error:
                    if error.errno != errno.EIO:
                        raise
            if (not quit_sent and b"fixture-payload" in content and
                    list((root / "session").glob("*.torrent.rtorrent"))):
                os.write(master, b"\x11")
                quit_sent = True
            if process.poll() is not None:
                break
        else:
            raise SourceError("terminal fixture timed out")
        if process.wait(timeout=5) != 0 or not quit_sent:
            raise SourceError(f"client did not quit cleanly after displaying fixture: {process.returncode}")
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        os.close(master)
        output.write_bytes(content)
    return {"exit": process.returncode, "quitKeySent": quit_sent, "transcript_sha256": digest(output)}


def runtime_checks(binary, evidence, openssl_config=None):
    inspect_elf(binary, evidence / "terminal.elf.txt")
    print("PASS terminal ELF: x86_64, no INTERP, no NEEDED", flush=True)
    inspect_tls_paths(binary, evidence / "terminal.tls-paths.txt")
    print("PASS TLS runtime paths: pinned SDK defaults, no local staging paths", flush=True)
    control_source = evidence / "dynamic.c"
    control_source.write_text("int main(void) { return 0; }\n")
    control = evidence / "dynamic-control"
    subprocess.run(["gcc", str(control_source), "-o", str(control)], check=True)
    try:
        inspect_elf(control, evidence / "dynamic.elf.txt")
    except SourceError as error:
        if "ELF is dynamic" not in str(error):
            raise
        print("PASS dynamic negative control rejected", flush=True)
    else:
        raise SourceError("dynamic control unexpectedly accepted")
    root = evidence / "root"
    for directory in ("bin", "home/test", "data", "session", "tmp", "usr/share/terminfo"):
        (root / directory).mkdir(parents=True, exist_ok=True)
    if openssl_config is not None:
        (root / "etc/ssl").mkdir(parents=True)
        (root / "etc/ssl/openssl.cnf").write_bytes(openssl_config)
    shutil.copy2(binary, root / "bin/planb-torrent")
    terminfo = evidence / "xterm.terminfo"
    with terminfo.open("w") as output:
        subprocess.run(["infocmp", "-x", "xterm"], check=True, stdout=output)
    with (evidence / "tic.stdout").open("w") as output, (evidence / "tic.stderr").open("w") as errors:
        subprocess.run(["tic", "-x", "-e", "xterm", "-o", str(root / "usr/share/terminfo"),
                        str(terminfo)], check=True, stdout=output, stderr=errors)
    payload = b"local fixture data\n"
    (root / "data/fixture-payload").write_bytes(payload)
    info = {b"name": b"fixture-payload", b"length": len(payload), b"piece length": 16384,
            b"pieces": hashlib.sha1(payload).digest(), b"private": 1}
    infohash = hashlib.sha1(bencode(info)).hexdigest().upper()
    (root / "data/fixture.torrent").write_bytes(bencode({b"info": info}))
    (root / "home/test/.rtorrent.rc").write_text(
        "directory.default.set = /data\nsession.path.set = /session\n"
        "dht.mode.set = disable\nprotocol.pex.set = no\n"
        "load.normal = /data/fixture.torrent\n")
    help_result = subprocess.run(minimal_command(root, ["-h"]), stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, timeout=15, check=True)
    (evidence / "help.txt").write_bytes(help_result.stdout)
    if b"0.16.31" not in help_result.stdout or b"Usage: rtorrent" not in help_result.stdout:
        raise SourceError("unexpected help/version output")
    mode = "OpenSSL 3 config root" if openssl_config is not None else "empty root"
    print(f"PASS help in {mode}", flush=True)
    result = pty_smoke(minimal_command(root, []), root, evidence / "terminal.pty")
    sessions = list((root / "session").glob("*.torrent"))
    if len(sessions) != 1 or sessions[0].stem != infohash:
        raise SourceError("unexpected session torrent identity/count")
    saved = bdecode(sessions[0].read_bytes())
    state = bdecode(Path(str(sessions[0]) + ".rtorrent").read_bytes())
    if saved[b"info"] != info or state[b"state"] != 0:
        raise SourceError("loaded local torrent/session state mismatch")
    if (root / "session/rtorrent.lock").exists():
        raise SourceError("session lock left after clean quit")
    if openssl_config is not None and (root / "etc/ssl/openssl.cnf").read_bytes() != openssl_config:
        raise SourceError("client modified the existing OpenSSL 3 configuration")
    print(f"PASS minimal-root PTY: {mode}, default config, local torrent state, Ctrl-Q clean quit", flush=True)
    result.update(binary_sha256=digest(binary), infohash=infohash, saved_state=state[b"state"],
                  runtimeFiles=[str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()],
                  network="isolated network namespace; no tracker; private torrent; DHT/PEX disabled",
                  configurationMode=mode, openssl3ConfigSha256=hashlib.sha256(openssl_config).hexdigest()
                  if openssl_config is not None else None, OPENSSL_CONF=None)
    (evidence / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def check(work, jobs):
    recorded_build = verify_terminal(work)
    for tool in ("readelf", "gcc", "bwrap", "infocmp", "tic"):
        if not shutil.which(tool):
            raise SourceError(f"missing terminal check utility: {tool}")
    binary = work / "terminal/artifacts/planb-torrent-linux-x86_64"
    evidence = Path(tempfile.mkdtemp(prefix="terminal-check-", dir=work / "terminal/logs"))
    runtime_checks(binary, evidence)
    compatibility = Path(tempfile.mkdtemp(prefix="terminal-check-", dir=work / "terminal/logs"))
    runtime_checks(binary, compatibility, (PROJECT / "tests/fixtures/openssl3.cnf").read_bytes())
    env = json.loads((work / "environment.json").read_text())
    production_hash = digest(binary)
    test_tree = evidence / "test-tree"
    shutil.copytree(work / "terminal/rtorrent", test_tree, symlinks=True)
    lock = json.loads((PROJECT / "dependencies.lock.json").read_text())
    sources = json.loads((PROJECT / "sources.lock.json").read_text())
    revision = next(item["revision"] for item in sources["sources"] if item["name"] == "rtorrent")
    for item in lock["terminal_test_patches"]:
        patch = PROJECT / item["path"]
        if (item["source_revision"] != revision or digest(patch) != item["sha256"] or
                digest(test_tree / item["target"]) != item["preimage_sha256"]):
            raise SourceError("client test patch/source identity mismatch")
        run(["patch", "--batch", "--forward", "--fuzz=0", "-p1", "-i", str(patch)], test_tree, env,
            evidence / "test-patches.log")
    run(["make", f"-j{jobs}", "V=1", "check"], test_tree, env,
        evidence / "client-tests.log")
    passed = [line.removeprefix("PASS: ") for line in (evidence / "client-tests.log").read_text().splitlines()
              if line.startswith("PASS: ")]
    if sorted(passed) != ["rtorrent_Test_Core", "rtorrent_Test_Rpc", "rtorrent_Test_Src"]:
        raise SourceError(f"client test identities differ: {passed}")
    if digest(binary) != production_hash:
        raise SourceError("client tests modified the terminal artifact")
    if verify_terminal(work) != recorded_build:
        raise SourceError("terminal provenance changed during checks")
    print("PASS upstream client suite: 3 executed, 0 failed, 0 skipped", flush=True)
    print(f"Evidence: {evidence}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=2)
    args = parser.parse_args()
    if not 1 <= args.jobs <= 32:
        parser.error("--jobs must be between 1 and 32")
    check(args.work_dir.resolve(), args.jobs)
