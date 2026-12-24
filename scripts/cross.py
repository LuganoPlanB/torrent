"""Verify a cross-built terminal and export only the tested executable and receipt."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from build import PROJECT, SourceError, digest
from provenance import lock_identity, verify_terminal

# Dyne target -> QEMU user-mode driver, ELF class, e_machine.
TARGETS = {
    "arm_64": ("qemu-aarch64", 2, 183),
    "arm_hf": ("qemu-arm", 1, 40),
    "riscv_64": ("qemu-riscv64", 2, 243),
}


def binary_name(arch):
    return "planb-torrent-linux-" + arch


def inspect(binary, arch):
    _, bits, machine = TARGETS[arch]
    with binary.open("rb") as stream:
        header = stream.read(64)
    if (len(header) != 64 or header[:6] != b"\x7fELF" + bytes([bits, 1])
            or int.from_bytes(header[18:20], "little") != machine):
        raise SourceError(f"wrong ELF architecture for {arch}")
    if arch == "arm_hf" and not int.from_bytes(header[36:40], "little") & 0x400:
        raise SourceError("ARM executable lacks hard-float ABI")
    result = subprocess.run(["readelf", "-hlWd", str(binary)], env=dict(os.environ, LC_ALL="C"),
                            capture_output=True, text=True, check=True)
    if (result.stderr or "LOAD" not in result.stdout or "INTERP" in result.stdout
            or "NEEDED" in result.stdout or "There is no dynamic section" not in result.stdout):
        raise SourceError(f"invalid or dynamically linked executable for {arch}")


def export(work, arch, output, commit):
    record = verify_terminal(work)
    if json.loads((work / "inputs.json").read_text())["arch"] != arch:
        raise SourceError("cross-build target differs from matrix")
    binary = work / "terminal/artifacts" / binary_name(arch)
    inspect(binary, arch)
    driver = TARGETS[arch][0]
    with tempfile.TemporaryDirectory() as home:
        result = subprocess.run([driver, str(binary), "-n", "-h"], cwd=home, timeout=60,
                                env={"HOME": home, "PATH": os.environ["PATH"], "LC_ALL": "C"},
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=True)
    if b"0.16.31" not in result.stdout or b"Usage: rtorrent" not in result.stdout:
        raise SourceError(f"unexpected {arch} rTorrent help output")
    output.mkdir()
    target = output / binary.name
    shutil.copy2(binary, target)
    if digest(target) != record["binary_sha256"]:
        raise SourceError("cross binary changed during smoke test")
    sdk = json.loads((PROJECT / "dependencies.lock.json").read_text())["cross_sdks"][arch]
    receipt = dict(arch=arch, commit=commit, sdk=sdk, binary_sha256=digest(target),
                   smoke=driver, engine_archive_sha256=record["engine_archive_sha256"], **lock_identity())
    (output / "receipt.json").write_text(json.dumps(receipt, sort_keys=True, indent=2) + "\n")
    print(f"PASS {arch} static ELF and {driver} help: {digest(target)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arch", choices=TARGETS, required=True)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=PROJECT, text=True).strip()
    if os.environ.get("GITHUB_SHA", sha) != sha or subprocess.check_output(
            ["git", "status", "--porcelain"], cwd=PROJECT):
        parser.error("clean checkout of the tested commit required")
    export(args.work_dir.resolve(), args.arch, args.output, sha)
