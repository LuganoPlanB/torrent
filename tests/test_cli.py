"""Shell/zipapp contracts and an isolated separate-invocation transfer journey."""

import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "scripts"))
import client as package_client
from session import SessionClient, SessionError, SessionOwner
from test_session import fixture, wait_for


class CLIContracts(unittest.TestCase):
    def test_build_is_deterministic_and_self_contained(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first = root / package_client.NAME
            package_client.build(first)
            original = first.read_bytes()
            package_client.build(first)
            self.assertEqual(first.read_bytes(), original)
            package_client.verify(first)
            result = subprocess.run([sys.executable, str(first), "--help"], capture_output=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(b"serve", result.stdout)

    def test_usage_error_is_json_and_stdout_is_empty(self):
        result = subprocess.run([sys.executable, str(PROJECT / "scripts/cli.py"), "--session", "/unused",
                                 "--timeout", "nan", "list"], capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(json.loads(result.stderr)["error"]["code"], "usage")

    def test_absent_session_has_distinct_exit(self):
        with tempfile.TemporaryDirectory() as temporary:
            result = subprocess.run([sys.executable, str(PROJECT / "scripts/cli.py"), "--session",
                                     str(Path(temporary) / "absent"), "list"], capture_output=True, timeout=5)
            self.assertEqual(result.returncode, 5)
            self.assertEqual(result.stdout, b"")
            self.assertEqual(json.loads(result.stderr)["error"]["code"], "session_unavailable")


@unittest.skipUnless(os.environ.get("PLANB_SESSION_ISOLATED") == "1", "requires isolated CLI checker")
class RealCLI(unittest.TestCase):
    def test_scripted_transfer_across_separate_invocations(self):
        root = Path(os.environ["PLANB_SESSION_EVIDENCE"])
        binary = Path(os.environ["PLANB_SESSION_BINARY"])
        cli = os.environ["PLANB_SESSION_CLI"]
        directory = root / "client session"
        command = [sys.executable, cli, "--session", str(directory)]
        stdout = (root / "serve.stdout").open("w+")
        stderr = (root / "serve.stderr").open("w+")
        server = subprocess.Popen(command + ["serve", "--binary", str(binary)], stdout=stdout, stderr=stderr)

        def finish():
            if server.poll() is None:
                server.terminate()
                try:
                    server.wait(timeout=25)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait(timeout=5)
            stdout.close()
            stderr.close()

        self.addCleanup(finish)
        calls = []

        def call(*args, expected=0, code=None):
            output = root / f"call-{len(calls)}.stdout"
            errors = root / f"call-{len(calls)}.stderr"
            invocation = command + list(args)
            with output.open("wb") as out, errors.open("wb") as err:
                run = subprocess.run(invocation, stdout=out, stderr=err, timeout=15)
            calls.append(dict(command=invocation, exit=run.returncode, stdout=str(output), stderr=str(errors)))
            self.assertEqual(run.returncode, expected, errors.read_text())
            if expected:
                self.assertEqual(output.read_bytes(), b"")
                result = json.loads(errors.read_text())
                self.assertEqual(result["error"]["code"], code)
            else:
                self.assertEqual(errors.read_bytes(), b"")
                result = json.loads(output.read_text())
                self.assertEqual(result["schema"], 1)
            return result.get("result")

        # A separate list process observes readiness; no screen parsing or shared Python objects.
        def ready():
            if server.poll() is not None:
                stderr.seek(0)
                raise AssertionError(stderr.read())
            try:
                return SessionClient(directory).snapshots() == []
            except (OSError, SessionError):
                return False

        wait_for(ready)
        self.assertEqual(call("list"), [])
        torrent, payload, identity = fixture(root)
        self.assertEqual(call("add", str(torrent))["id"], identity)
        call("add", str(torrent), expected=4, code="duplicate")
        call("status", "bad-id", expected=2, code="invalid_id")
        call("status", "0" * 40, expected=3, code="not_found")
        malformed = root / "bad.torrent"
        malformed.write_bytes(b"not bencoded")
        call("add", str(malformed), expected=2, code="invalid_torrent")
        call("add", str(root / "missing.torrent"), expected=7, code="io_error")
        self.assertEqual(call("resume", identity)["started"], 1)
        self.assertEqual(call("pause", identity)["started"], 0)
        self.assertEqual(call("status", identity)["complete"], 0)
        self.assertEqual(call("list")[0]["id"], identity)
        seed_root = root / "seed"
        seed_root.mkdir(mode=0o700)
        (seed_root / "data").mkdir(mode=0o700)
        (seed_root / "data/payload").write_bytes(payload)
        with socket.socket() as reserve:
            reserve.bind(("127.0.0.1", 0))
            port = reserve.getsockname()[1]
        with SessionOwner(seed_root, binary, peer_port=port):
            seed = SessionClient(seed_root)
            seed.add(torrent)
            seed.resume(identity)
            wait_for(lambda: seed.status(identity)["complete"])
            call("resume", identity)
            client = SessionClient(directory)
            wait_for(lambda: client.status(identity)["active"])
            # Fixture-only explicit peer injection replaces public trackers/discovery.
            client._rpc("add_peer", identity, f"127.0.0.1:{port}")
            wait_for(lambda: call("status", identity)["complete"], seconds=45)
        actual = (directory / "data/payload").read_bytes()
        self.assertEqual(actual, payload)
        final = call("status", identity)
        self.assertEqual(call("shutdown"), {"state": "stopped"})
        self.assertEqual(server.wait(timeout=5), 0)
        call("list", expected=5, code="session_unavailable")
        (root / "cli-result.json").write_text(json.dumps(dict(calls=calls, bytes=len(actual),
            sha256=hashlib.sha256(actual).hexdigest(), final=final, serverExit=server.returncode,
            routes=Path("/proc/net/route").read_text()), indent=2))


if __name__ == "__main__":
    unittest.main(verbosity=2)
