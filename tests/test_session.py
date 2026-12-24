"""Session contracts; real engine cases require the isolated check-session gate."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import socket
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from session import SessionClient, SessionError, SessionOwner, lock_file, private_directory, torrent_identity


def bencode(value):
    if isinstance(value, int):
        return b"i" + str(value).encode() + b"e"
    if isinstance(value, bytes):
        return str(len(value)).encode() + b":" + value
    if isinstance(value, dict):
        return b"d" + b"".join(bencode(k) + bencode(v) for k, v in sorted(value.items())) + b"e"
    raise TypeError(type(value))


def fixture(root, name="payload"):
    payload = bytes(range(256)) * 8192
    pieces = b"".join(hashlib.sha1(payload[i:i+16384]).digest() for i in range(0, len(payload), 16384))
    info = {b"name": name.encode(), b"length": len(payload), b"piece length": 16384,
            b"pieces": pieces}
    data = bencode({b"info": info})
    torrent = root / (name + ".torrent")
    torrent.write_bytes(data)
    return torrent, payload, torrent_identity(data)


def wait_for(predicate, seconds=30):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.1)
    raise AssertionError("session condition did not become true before deadline")


class SessionContracts(unittest.TestCase):
    def test_exact_info_identity(self):
        info = {b"name": b"a", b"length": 1}
        data = bencode({b"comment": b"outside info", b"info": info})
        self.assertEqual(torrent_identity(data), hashlib.sha1(bencode(info)).hexdigest().upper())

    def test_invalid_bencode(self):
        for data in (b"", b"garbage", b"d4:infoi1ee", b"d4:infode4:infodee", b"d4:infodee!",
                     b"d4:infod1:ai01eee", b"d4:infod1:a999:abc ee"):
            with self.subTest(data=data), self.assertRaises(SessionError):
                torrent_identity(data)

    def test_directory_permissions_and_symlinks(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            public = root / "public"
            public.mkdir(mode=0o755)
            public.chmod(0o755)
            with self.assertRaises(SessionError):
                private_directory(public)
            link = root / "link"
            link.symlink_to(root, target_is_directory=True)
            with self.assertRaises(SessionError):
                private_directory(link)

    def test_unavailable_session_and_invalid_id(self):
        with tempfile.TemporaryDirectory() as temporary:
            client = SessionClient(temporary)
            with self.assertRaises(SessionError) as error:
                client.snapshots()
            self.assertEqual(error.exception.code, "session_unavailable")
            with self.assertRaises(SessionError) as error:
                client.status("not-a-hash")
            self.assertEqual(error.exception.code, "invalid_id")

    def run_add_child(self, directory, torrent):
        code = ("import sys; from session import SessionClient,SessionError\n"
                "try: SessionClient(sys.argv[1],timeout=0.1).add(sys.argv[2])\n"
                "except SessionError as error: print(error.code)\n"
                "else: raise SystemExit('unexpected add success')\n")
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "scripts"))
        return subprocess.run([sys.executable, "-c", code, str(directory), str(torrent)],
                              env=env, text=True, capture_output=True, timeout=2, check=True).stdout.strip()

    def test_command_lock_wait_is_bounded(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            torrent, _, _ = fixture(root)
            held = lock_file(root / "commands.lock")
            try:
                self.assertEqual(self.run_add_child(root, torrent), "lock_timeout")
            finally:
                os.close(held)
            settled = lock_file(root / "commands.lock", nonblocking=True)
            os.close(settled)

    def test_fifo_metadata_is_rejected_without_waiting(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            fifo = root / "metadata.fifo"
            os.mkfifo(fifo, mode=0o600)
            self.assertEqual(self.run_add_child(root, fifo), "invalid_torrent")


@unittest.skipUnless(os.environ.get("PLANB_SESSION_ISOLATED") == "1", "requires check-session.py network namespace")
class RealSession(unittest.TestCase):
    def setUp(self):
        self.root = Path(os.environ["PLANB_SESSION_EVIDENCE"]) / self._testMethodName
        self.root.mkdir(mode=0o700)
        self.binary = Path(os.environ["PLANB_SESSION_BINARY"])

    def owner(self, name, **options):
        owner = SessionOwner(self.root / name, self.binary, **options).start()
        self.addCleanup(owner.close)
        return owner

    def test_transitions_duplicate_concurrent_restart(self):
        torrent, _, identity = fixture(self.root)
        owner = self.owner("session")
        client = SessionClient(owner.directory)
        self.assertEqual(client.snapshots(), [])
        first = client.add(torrent)
        self.assertEqual(first["id"], identity)
        self.assertFalse(first["started"])
        self.assertEqual(client.resume(identity)["started"], 1)
        self.assertEqual(client.pause(identity)["started"], 0)
        with self.assertRaises(SessionError) as error:
            SessionOwner(owner.directory, self.binary).start()
        self.assertEqual(error.exception.code, "session_busy")
        with self.assertRaises(SessionError) as error:
            client.add(torrent)
        self.assertEqual(error.exception.code, "duplicate")
        with self.assertRaises(SessionError) as error:
            client.status("0" * 40)
        self.assertEqual(error.exception.code, "not_found")
        socket_mode = (owner.directory / "engine.sock").stat().st_mode & 0o777
        self.assertEqual(socket_mode & 0o077, 0)
        other, _, other_id = fixture(self.root, "concurrent")
        gate = threading.Barrier(8)

        def add_once(_):
            gate.wait(timeout=5)
            try:
                return SessionClient(owner.directory).add(other)["id"]
            except SessionError as error:
                return error.code

        with ThreadPoolExecutor(max_workers=8) as pool:
            result = list(pool.map(add_once, range(8)))
        self.assertEqual(result.count(other_id), 1)
        self.assertEqual(result.count("duplicate"), 7)
        with ThreadPoolExecutor(max_workers=8) as pool:
            snapshots = list(pool.map(lambda _: SessionClient(owner.directory).snapshots(), range(16)))
        self.assertTrue(all(len(rows) == 2 for rows in snapshots))
        client.resume(other_id)
        before = client.snapshots()
        owner.close()
        self.assertEqual(owner.process.returncode, 0)
        self.assertFalse((owner.directory / "state/rtorrent.lock").exists())
        restarted = self.owner("session")
        after = SessionClient(restarted.directory).snapshots()
        self.assertEqual([(x["id"], x["started"]) for x in before],
                         [(x["id"], x["started"]) for x in after])
        (self.root / "transitions.json").write_text(json.dumps({"before": before, "after": after,
                                                                "concurrent_add": result,
                                                                "settled": 8, "held": 0}, indent=2))

    def test_owner_exit_keeps_engine_lock(self):
        directory = self.root / "session"
        code = ("import os,sys; from session import SessionOwner; "
                "owner=SessionOwner(sys.argv[1],sys.argv[2]).start(); "
                "print(owner.process.pid,flush=True); os._exit(0)")
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "scripts"))
        result = subprocess.run([sys.executable, "-c", code, str(directory), str(self.binary)],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, timeout=15, check=True)
        pid = int(result.stdout)
        try:
            self.assertEqual(SessionClient(directory).snapshots(), [])
            with self.assertRaises(SessionError) as error:
                SessionOwner(directory, self.binary).start()
            self.assertEqual(error.exception.code, "session_busy")
        finally:
            os.kill(pid, signal.SIGINT)
        def engine_exited():
            try:
                fd = lock_file(directory / "owner.lock", nonblocking=True)
            except SessionError as error:
                if error.code == "session_busy":
                    return False
                raise
            os.close(fd)
            return True

        # Upstream removes its state lock before the inherited descriptor closes.
        wait_for(engine_exited)
        self.assertFalse((directory / "state/rtorrent.lock").exists())
        restarted = self.owner("session")
        self.assertEqual(SessionClient(restarted.directory).snapshots(), [])

    def test_loopback_transfer_content_and_resume(self):
        torrent, payload, identity = fixture(self.root)
        seed_root = self.root / "seed"
        seed_root.mkdir(mode=0o700)
        (seed_root / "data").mkdir(mode=0o700)
        (seed_root / "data/payload").write_bytes(payload)
        with socket.socket() as reserve:
            reserve.bind(("127.0.0.1", 0))
            port = reserve.getsockname()[1]
        seed = self.owner("seed", peer_port=port)
        seed_client = SessionClient(seed.directory)
        seed_client.add(torrent)
        seed_client.resume(identity)
        wait_for(lambda: seed_client.status(identity)["complete"])
        download = self.owner("download")
        client = SessionClient(download.directory)
        client.add(torrent)
        client._rpc("throttle.global_down.max_rate.set", "", 262144)
        client.resume(identity)
        wait_for(lambda: client.status(identity)["active"])
        client._rpc("add_peer", identity, f"127.0.0.1:{port}")
        def partial_snapshot():
            row = client.status(identity)
            return row if 0 < row["completed_bytes"] < len(payload) else None

        partial = wait_for(partial_snapshot)
        self.assertEqual(partial["complete"], 0)
        # Flush real partially received content and resume it in a new engine process.
        download.close()
        download = self.owner("download")
        client = SessionClient(download.directory)
        self.assertEqual(client.status(identity)["started"], 1)
        wait_for(lambda: client.status(identity)["active"])
        self.assertGreaterEqual(client.status(identity)["completed_bytes"], partial["completed_bytes"])
        client._rpc("add_peer", identity, f"127.0.0.1:{port}")
        wait_for(lambda: client.status(identity)["complete"], seconds=45)
        actual = (download.directory / "data/payload").read_bytes()
        self.assertEqual(actual, payload)
        result = {"id": identity, "bytes": len(actual), "sha256": hashlib.sha256(actual).hexdigest(),
                  "partial_before_restart": partial,
                  "seed": seed_client.status(identity), "download": client.status(identity),
                  "network": Path("/proc/net/route").read_text()}
        client.pause(identity)
        download.close()
        restarted = self.owner("download")
        final = SessionClient(restarted.directory).status(identity)
        self.assertTrue(final["complete"])
        self.assertFalse(final["started"])
        self.assertEqual(final["completed_bytes"], len(payload))
        result["restarted"] = final
        (self.root / "transfer.json").write_text(json.dumps(result, indent=2))


if __name__ == "__main__":
    unittest.main(verbosity=2)
