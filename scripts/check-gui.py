#!/usr/bin/env python3
"""Check that the combined executable renders a desktop window on an owned X server."""
import argparse
import os
from pathlib import Path
import secrets
import signal
import struct
import subprocess
import tempfile
import time


def authority_record(display):
    def field(value):
        return struct.pack("!H", len(value)) + value
    return (struct.pack("!H", 65535) + field(b"") + field(str(display).encode())
            + field(b"MIT-MAGIC-COOKIE-1") + field(secrets.token_bytes(16)))


def stop(process, sig=signal.SIGTERM):
    if process.poll() is not None:
        return
    process.send_signal(sig)
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)
        raise


def check(binary, emulator):
    with tempfile.TemporaryDirectory(prefix="rtorrent-gui-") as directory:
        root = Path(directory)
        for display in range(310, 410):
            socket = Path(f"/tmp/.X11-unix/X{display}")
            if not socket.exists() and not Path(f"/tmp/.X{display}-lock").exists():
                break
        else:
            raise RuntimeError("no free X11 display")
        auth = root / "Xauthority"
        auth.write_bytes(authority_record(display))
        env = dict(os.environ, HOME=directory, DISPLAY=f":{display}", XAUTHORITY=str(auth),
                   SDL_VIDEO_DRIVER="x11")
        with (root / "xvfb.log").open("w+") as x_log, (root / "engine.log").open("w+") as log:
            server = subprocess.Popen(
                ["Xvfb", env["DISPLAY"], "-screen", "0", "1200x900x24", "-nolisten", "tcp",
                 "-noreset", "-auth", str(auth)], env=env, stdout=x_log, stderr=subprocess.STDOUT)
            engine = None
            try:
                deadline = time.monotonic() + 10
                while not socket.exists():
                    if server.poll() is not None or time.monotonic() >= deadline:
                        raise RuntimeError("Xvfb failed to open the owned display")
                    time.sleep(0.05)
                engine = subprocess.Popen(
                    [*emulator, str(binary), "--gui", "-n",
                     "-o", "network.bind_address.set=127.0.0.1",
                     "-o", "dht.mode.set=disable", "-o", "protocol.pex.set=false"],
                    cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT)
                deadline = time.monotonic() + 30
                capture_status = "no captures attempted"
                while time.monotonic() < deadline and engine.poll() is None:
                    result = subprocess.run(["xwd", "-silent", "-root"], cwd=root,
                                            env=env, capture_output=True, timeout=5)
                    capture_status = result.stderr.decode(errors="replace").strip()
                    # XWD starts with a fixed-width header. Check the image dimensions,
                    # a nonempty payload and enough distinct byte values for a drawn UI.
                    if result.returncode == 0 and len(result.stdout) >= 100:
                        data = result.stdout
                        header, version, _, _, width, height = struct.unpack_from("!6I", data)
                        capture_status = f"XWD {version}, {width}x{height}, {len(data)} bytes, {len(set(data[header:]))} distinct byte values"
                        if (version == 7 and 100 <= header < len(data) and width >= 800 and height >= 600
                            and len(data) >= header + width * height * 3 and len(set(data[header:])) > 16):
                            break
                    time.sleep(0.1)
                else:
                    raise RuntimeError(f"rTorrent GUI capture failed ({engine.poll()}): {capture_status}")
                stop(engine, signal.SIGINT)
                if engine.returncode != 0:
                    raise RuntimeError(f"rTorrent GUI exited with status {engine.returncode}")
            except (RuntimeError, subprocess.SubprocessError):
                for label, stream in (("Xvfb", x_log), ("rTorrent", log)):
                    stream.seek(0)
                    print(label, stream.read()[-4000:])
                raise
            finally:
                try:
                    if engine is not None:
                        stop(engine)
                finally:
                    stop(server)
    print("PASS static rTorrent GUI rendered an X11 window and shut down cleanly")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--emulator", choices=("qemu-aarch64", "qemu-arm", "qemu-riscv64"))
    args = parser.parse_args()
    check(args.binary.resolve(strict=True), [args.emulator] if args.emulator else [])
