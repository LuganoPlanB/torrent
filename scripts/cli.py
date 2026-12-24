#!/usr/bin/env python3
"""Scriptable client for one private planb-torrent session."""

import argparse
import json
import os
from pathlib import Path
import signal
import sys
import time

from session import SessionClient, SessionError, SessionOwner, lock_file

EXIT = {"usage": 2, "invalid_id": 2, "invalid_torrent": 2, "invalid_port": 2,
        "not_found": 3, "duplicate": 4, "session_unavailable": 5,
        "session_busy": 6, "lock_timeout": 6, "unsafe_session": 7}


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise SessionError("usage", message)


def emit(value, stream=sys.stdout):
    print(json.dumps({"schema": 1, **value}, ensure_ascii=True, separators=(",", ":")), file=stream, flush=True)


def main(argv=None):
    try:
        parser = Parser(description=__doc__)
        parser.add_argument("--session", type=Path, required=True, help="private session directory")
        parser.add_argument("--timeout", type=float, default=10, help="wait limit in seconds (0.05 to 120)")
        commands = parser.add_subparsers(dest="command", required=True, parser_class=Parser)
        serve = commands.add_parser("serve", help="run the sole session owner in the foreground")
        serve.add_argument("--binary", type=Path, required=True, help="verified static terminal executable")
        commands.add_parser("shutdown", help="save state and stop the session owner")
        add = commands.add_parser("add", help="import a local torrent file stopped")
        add.add_argument("torrent", type=Path)
        commands.add_parser("list", help="list snapshots ordered by stable ID")
        for name in ("status", "pause", "resume"):
            command = commands.add_parser(name)
            command.add_argument("id")
        args = parser.parse_args(argv)
        if not 0.05 <= args.timeout <= 120:
            raise SessionError("usage", "timeout must be between 0.05 and 120 seconds")
        if args.command == "serve":
            owner = SessionOwner(args.session, args.binary)

            def stop(signum, frame):
                if owner.process is None:
                    raise KeyboardInterrupt
                if owner.process.poll() is None:
                    owner.process.send_signal(signal.SIGINT)

            signal.signal(signal.SIGINT, stop)
            signal.signal(signal.SIGTERM, stop)
            with owner:
                emit({"result": {"state": "ready", "pid": owner.process.pid}})
                owner.process.wait()
            return 0
        try:
            client = SessionClient(args.session, timeout=args.timeout)
        except FileNotFoundError as error:
            raise SessionError("session_unavailable", "session directory does not exist") from error
        if args.command == "list":
            result = client.snapshots()
        elif args.command == "add":
            result = client.add(args.torrent)
        elif args.command == "shutdown":
            client._rpc("system.shutdown.normal", allow_disconnect=True)
            deadline = time.monotonic() + args.timeout
            while True:
                try:
                    fd = lock_file(client.directory / "owner.lock", nonblocking=True)
                    os.close(fd)
                    break
                except SessionError as error:
                    if error.code != "session_busy":
                        raise
                    if time.monotonic() >= deadline:
                        raise SessionError("shutdown_timeout", "session owner has not finished shutting down")
                    time.sleep(0.05)
            result = {"state": "stopped"}
        else:
            result = getattr(client, args.command)(args.id)
        emit({"result": result})
        return 0
    except SessionError as error:
        emit({"error": {"code": error.code, "message": str(error)}}, sys.stderr)
        return EXIT.get(error.code, 8)
    except OSError as error:
        emit({"error": {"code": "io_error", "message": str(error)}}, sys.stderr)
        return 7
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
