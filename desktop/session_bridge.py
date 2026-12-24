"""Private bounded desktop transport for the existing shared-session client.

One invocation performs one client operation. It never imports SessionOwner,
starts an engine, exposes a socket or parses terminal output.
"""
import argparse
from pathlib import Path
import struct
import sys
from session import SessionClient, SessionError

MAX_OUTPUT = 16 * 1024 * 1024


def text(value):
    raw = value.encode("utf-8", "replace")
    return struct.pack("!I", len(raw)) + raw


def response(rows):
    output = bytearray(b"PBS1" + struct.pack("!I", len(rows)))
    for row in rows:
        output += text(row["id"]) + text(row["name"])
        output += struct.pack("!BBBQQ", row["started"], row["active"], row["complete"], row["completed_bytes"], row["size_bytes"])
        output += text(row["message"])
        if len(output) > MAX_OUTPUT:
            raise SessionError("protocol", "Desktop snapshot exceeds 16 MiB")
    return output


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session", type=Path, required=True)
    parser.add_argument("command", choices=("list", "add", "pause", "resume"))
    parser.add_argument("argument", nargs="?")
    args = parser.parse_args(argv)
    try:
        client = SessionClient(args.session, timeout=2)
        if args.command != "list":
            if not args.argument:
                raise SessionError("usage", "Missing command argument")
            getattr(client, args.command)(Path(args.argument) if args.command == "add" else args.argument)
        sys.stdout.buffer.write(response(client.snapshots()))
        return 0
    except (SessionError, OSError) as error:
        code = error.code if isinstance(error, SessionError) else "filesystem"
        sys.stdout.buffer.write(b"PBE1" + text(code) + text(str(error)))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
