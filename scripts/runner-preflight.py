#!/usr/bin/env python3
"""Check build utilities and unprivileged namespace/PTY support without repair."""
import shutil
import subprocess
import sys


def preflight():
    for name in ("python3", "curl", "gcc", "make", "autoconf", "automake", "autoreconf",
                 "libtoolize", "pkg-config", "ccache", "bwrap", "tic", "readelf"):
        if not shutil.which(name):
            raise RuntimeError(f"missing runner prerequisite: {name}")
    subprocess.run([
        "bwrap", "--unshare-user", "--unshare-net", "--unshare-pid", "--die-with-parent",
        "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", sys.executable,
        "-c", "import os,pty; master,slave=pty.openpty(); assert os.isatty(slave); os.close(master); os.close(slave)",
    ], check=True, timeout=15)
    print("PASS required utilities and unprivileged namespace/PTY preflight")


if __name__ == "__main__":
    preflight()
