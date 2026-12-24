#!/usr/bin/env python3
"""Run real session contracts with loopback as the sole available network."""

import argparse
import fcntl
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--cli", type=Path, help="test the supplied packaged CLI instead of the session API")
    parser.add_argument("--inside", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    cli = args.cli.resolve(strict=True) if args.cli else None
    work = args.work_dir.absolute()
    project = Path(__file__).resolve().parents[1]
    if not args.inside:
        work.mkdir(mode=0o700, parents=True, exist_ok=False)
        command = ["bwrap", "--unshare-user", "--unshare-net", "--unshare-pid", "--die-with-parent",
                   "--uid", "0", "--gid", "0", "--cap-add", "CAP_NET_ADMIN",
                   "--ro-bind", "/", "/", "--bind", str(work), str(work), "--dev", "/dev",
                   "--proc", "/proc", sys.executable, str(Path(__file__).resolve()),
                   "--binary", str(binary), "--work-dir", str(work), "--inside"]
        if cli:
            command += ["--cli", str(cli)]
        return subprocess.run(command).returncode
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as control:
        fcntl.ioctl(control, 0x8914, struct.pack("16sH14x", b"lo", 0x1 | 0x40))  # SIOCSIFFLAGS, UP/RUNNING
    if {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise RuntimeError("network namespace contains interfaces other than loopback")
    env = dict(os.environ, PLANB_SESSION_ISOLATED="1", PLANB_SESSION_EVIDENCE=str(work),
               PLANB_SESSION_BINARY=str(binary), PYTHONDONTWRITEBYTECODE="1", TMPDIR=str(work))
    if cli:
        env["PLANB_SESSION_CLI"] = str(cli)
    return subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", str(project / "tests"),
                           "-p", "test_cli.py" if cli else "test_session.py", "-v"], env=env, cwd=project).returncode


if __name__ == "__main__":
    raise SystemExit(main())
