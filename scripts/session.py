"""Private shared-session boundary for the pinned rTorrent engine.

This module is the application API. Shell parsing/packaging lives separately.
Only SessionOwner launches an engine; clients connect to its Unix SCGI socket.
"""

import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import socket
import stat
import subprocess
import time


class SessionError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def private_directory(path, create=False):
    path = Path(path).absolute()
    if create:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise SessionError("unsafe_session", "session directory must be owned by this user with mode 0700")
    return path


def lock_file(path, nonblocking=False, timeout=10):
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise SessionError("unsafe_session", "unsafe session lock")
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return fd
            except BlockingIOError as error:
                if nonblocking:
                    raise SessionError("session_busy", "another session owner is running") from error
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise SessionError("lock_timeout", "session command lock wait timed out") from error
                time.sleep(min(0.05, remaining))
    except BaseException:
        os.close(fd)
        raise


def torrent_identity(data):
    """Validate bounded canonical bencode and hash the exact info bytes."""
    if not data or len(data) > 8 * 1024 * 1024:
        raise SessionError("invalid_torrent", "torrent is empty or exceeds 8 MiB")
    info_range = None

    def parse(offset, depth=0):
        nonlocal info_range
        if depth > 64 or offset >= len(data):
            raise ValueError("invalid nesting or truncated value")
        kind = data[offset:offset+1]
        if kind == b"i":
            end = data.index(b"e", offset)
            token = data[offset+1:end]
            if not re.fullmatch(rb"0|-?[1-9][0-9]*", token):
                raise ValueError("invalid integer")
            return int(token), end+1
        if kind in (b"d", b"l"):
            result = {} if kind == b"d" else []
            offset += 1
            previous = None
            while data[offset:offset+1] != b"e":
                key, offset = parse(offset, depth+1)
                if kind == b"d":
                    if not isinstance(key, bytes) or (previous is not None and key <= previous):
                        raise ValueError("dictionary keys must be sorted and unique")
                    previous = key
                    start = offset
                    value, offset = parse(offset, depth+1)
                    result[key] = value
                    if depth == 0 and key == b"info":
                        info_range = (start, offset)
                else:
                    result.append(key)
            return result, offset+1
        colon = data.index(b":", offset)
        token = data[offset:colon]
        if not re.fullmatch(rb"0|[1-9][0-9]*", token):
            raise ValueError("invalid string length")
        end = colon+1+int(token)
        if end > len(data):
            raise ValueError("truncated string")
        return data[colon+1:end], end

    try:
        value, end = parse(0)
        if end != len(data) or not isinstance(value, dict) or not isinstance(value.get(b"info"), dict):
            raise ValueError("torrent requires an info dictionary")
        return hashlib.sha1(data[slice(*info_range)]).hexdigest().upper()
    except (ValueError, IndexError, TypeError) as error:
        raise SessionError("invalid_torrent", str(error)) from error


class SessionClient:
    def __init__(self, directory, timeout=10):
        self.directory = private_directory(directory)
        self.timeout = timeout

    def _rpc(self, method, *params, allow_disconnect=False):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method,
                           "params": list(params) or [""]}).encode()
        headers = (b"CONTENT_LENGTH\0" + str(len(body)).encode() +
                   b"\0SCGI\x001\0CONTENT_TYPE\0application/json\0")
        request = str(len(headers)).encode() + b":" + headers + b"," + body
        try:
            # /proc fd paths avoid Unix socket's 108-byte absolute path limit.
            fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                with socket.socket(socket.AF_UNIX) as connection:
                    connection.settimeout(self.timeout)
                    connection.connect(f"/proc/self/fd/{fd}/engine.sock")
                    connection.sendall(request)
                    response = bytearray()
                    while chunk := connection.recv(65536):
                        response.extend(chunk)
                        if len(response) > 16 * 1024 * 1024:
                            raise SessionError("protocol_error", "session response too large")
            finally:
                os.close(fd)
            if not response and allow_disconnect:
                # Upstream shutdown can stop SCGI before it writes a response.
                return None
            result = json.loads(bytes(response).split(b"\r\n\r\n", 1)[1])
            if "error" in result:
                raise SessionError("engine_error", result["error"]["message"])
            return result["result"]
        except (OSError, ValueError, IndexError, KeyError) as error:
            raise SessionError("session_unavailable", f"session request failed: {error}") from error

    def snapshots(self):
        rows = self._rpc("d.multicall", "", "default", "d.hash=", "d.name=", "d.state=",
                         "d.is_active=", "d.complete=", "d.completed_bytes=", "d.size_bytes=",
                         "d.message=")
        keys = ("id", "name", "started", "active", "complete", "completed_bytes", "size_bytes", "message")
        return sorted((dict(zip(keys, row)) for row in rows), key=lambda row: row["id"])

    def status(self, identity):
        if not isinstance(identity, str) or not re.fullmatch(r"[0-9a-fA-F]{40}", identity):
            raise SessionError("invalid_id", "torrent ID must be 40 hexadecimal characters")
        for item in self.snapshots():
            if item["id"] == identity.upper():
                return item
        raise SessionError("not_found", "torrent ID is not in this session")

    def add(self, torrent):
        path = Path(torrent).resolve(strict=True)
        source_fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(source_fd, "rb") as source:
            if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                raise SessionError("invalid_torrent", "torrent metadata must be a regular file")
            data = source.read(8 * 1024 * 1024 + 1)
        identity = torrent_identity(data)
        fd = lock_file(self.directory / "commands.lock", timeout=self.timeout)
        try:
            if any(row["id"] == identity for row in self.snapshots()):
                raise SessionError("duplicate", "torrent is already in this session")
            # Private copy prevents a source-path replacement between validation and load.
            target = self.directory / "imports" / (identity + ".torrent")
            out = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
            with os.fdopen(out, "wb") as stream:
                stream.write(data)
            self._rpc("load.normal", "", str(target))
            deadline = time.monotonic() + self.timeout
            while time.monotonic() < deadline:
                try:
                    return self.status(identity)
                except SessionError as error:
                    if error.code != "not_found":
                        raise
                time.sleep(0.05)
            raise SessionError("invalid_torrent", "engine did not accept torrent metadata")
        finally:
            os.close(fd)

    def pause(self, identity):
        identity = self.status(identity)["id"]
        self._rpc("d.stop", identity)
        return self.status(identity)

    def resume(self, identity):
        identity = self.status(identity)["id"]
        self._rpc("d.start", identity)
        return self.status(identity)


class SessionOwner:
    """Own one foreground engine and hold its lifetime lock through shutdown."""
    def __init__(self, directory, binary, *, peer_port=None):
        self.directory = private_directory(directory, create=True)
        self.binary = Path(binary).resolve(strict=True)
        self.peer_port = peer_port
        self.process = None
        self.lock = None
        self.log = None

    def start(self):
        if self.process is not None:
            raise SessionError("session_busy", "owner has already started")
        self.lock = lock_file(self.directory / "owner.lock", nonblocking=True)
        try:
            for name in ("state", "data", "imports", "home"):
                private_directory(self.directory / name, create=True)
            # Relative generated paths avoid configuration interpolation of user paths.
            options = ["system.daemon.set=true", "session.path.set=state",
                       "directory.default.set=data", "network.scgi.open_local=engine.sock",
                       "network.rpc.use_jsonrpc.set=true", "dht.mode.set=disable",
                       "protocol.pex.set=false", "trackers.use_udp.set=false",
                       "network.bind_address.set=127.0.0.1", "network.listen.port.random.set=false"]
            if self.peer_port is not None:
                if not 1024 <= self.peer_port <= 65535:
                    raise SessionError("invalid_port", "peer port must be between 1024 and 65535")
                options += [f"network.listen.port.range.set={self.peer_port}-{self.peer_port}"]
            command = [str(self.binary), "-n"]
            for option in options:
                command += ["-o", option]
            self.log = (self.directory / "engine.log").open("ab")
            self.process = subprocess.Popen(command, cwd=self.directory, stdin=subprocess.DEVNULL,
                                            stdout=self.log, stderr=self.log, umask=0o077,
                                            env={"HOME": str(self.directory / "home"), "LC_ALL": "C"},
                                            pass_fds=(self.lock,))
            client = SessionClient(self.directory, timeout=0.5)
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if self.process.poll() is not None:
                    raise SessionError("engine_failed", "engine exited during startup; see engine.log")
                try:
                    client.snapshots()
                    return self
                except SessionError:
                    time.sleep(0.05)
            raise SessionError("engine_failed", "engine did not become ready; see engine.log")
        except BaseException:
            self.close()
            raise

    def close(self):
        try:
            if self.process is not None and self.process.poll() is None:
                self.process.send_signal(signal.SIGINT)
                try:
                    self.process.wait(timeout=20)
                except subprocess.TimeoutExpired as error:
                    # Preserve the lock and live process: never permit a competing writer.
                    raise SessionError("shutdown_timeout", "engine still running; owner lock retained") from error
            if self.process is not None and self.process.returncode != 0:
                raise SessionError("engine_failed", f"engine exited {self.process.returncode}; see engine.log")
        finally:
            if self.process is None or self.process.poll() is not None:
                if self.log is not None:
                    self.log.close()
                    self.log = None
                if self.lock is not None:
                    os.close(self.lock)
                    self.lock = None

    def __enter__(self):
        return self.start()

    def __exit__(self, *_):
        self.close()
