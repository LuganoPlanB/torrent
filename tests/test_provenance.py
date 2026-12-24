"""Reject substituted artifacts and stale inputs before any build or execution."""

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import provenance


class ProvenanceContracts(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.project = self.root / "project"
        self.project.mkdir()
        binding = patch.object(provenance, "PROJECT", self.project)
        binding.start()
        self.addCleanup(binding.stop)
        self.work = self.root / "build"
        for directory in ("archives", "sdk/dyne/gcc-musl/bin", "stage/lib", "wrappers", "terminal/artifacts"):
            (self.work / directory).mkdir(parents=True, exist_ok=True)
        self.write("sdk/dyne/gcc-musl/bin/compiler", b"pinned target compiler")
        self.write("wrappers/CXX", b"pinned compile wrapper")
        self.write("stage/lib/libtorrent.a", b"pinned engine archive")
        self.write("stage/lib/libcrypto.a", b"pinned TLS archive")
        sdk = self.archive("sdk.tar.xz")
        dependency = self.archive("crypto.tar.gz")
        sources = []
        source_inputs = []
        for index, name in enumerate(("libtorrent", "rtorrent")):
            revision = str(index + 1) * 40
            item = self.archive(f"{name}-{revision}.tar.gz")
            item["url"] = f"https://codeload.github.com/rakshasa/{name}/tar.gz/{revision}"
            sources.append(dict(name=name, repository=f"https://github.com/rakshasa/{name}", revision=revision,
                                tree="a" * 40, archive_sha256=item["sha256"]))
            source_inputs.append(item)
        self.json(self.project / "dependencies.lock.json", dict(sdk=sdk, sources=[dependency], terminal_sources=[]))
        self.json(self.project / "sources.lock.json", dict(version=1, patches=[], sources=sources))
        self.json(self.work / "environment.json", dict(CXX="recorded wrapper"))
        self.json(self.work / "toolchain.json", dict(root=str(self.work / "sdk/dyne/gcc-musl")))
        audit = {str(self.work / "stage/lib" / name): {"sha256": provenance.digest(self.work / "stage/lib" / name)}
                 for name in ("libtorrent.a", "libcrypto.a")}
        self.json(self.work / "audit.json", dict(machine="x86_64-linux-musl", archives=audit))
        for directory in ("sdk", "stage", "wrappers"):
            provenance.save_inventory(self.work / directory, self.work / f"{directory}-inventory.json")
        self.json(self.work / "inputs.json", {
            **provenance.lock_identity(), "inputs": [sdk, dependency, *source_inputs],
            **{field: provenance.digest(self.work / name) for field, name in {
                "environment_sha256": "environment.json", "engine_audit_sha256": "audit.json",
                "toolchain_sha256": "toolchain.json",
                "sdk_inventory_sha256": "sdk-inventory.json", "stage_inventory_sha256": "stage-inventory.json",
                "wrappers_inventory_sha256": "wrappers-inventory.json"}.items()}})
        self.write("terminal/artifacts/planb-torrent-linux-x86_64", b"tested static binary")
        self.write("terminal/artifacts/planb-torrent.map", b"recorded target link map")
        provenance.save_inventory(self.work / "stage", self.work / "terminal/stage-inventory.json")
        self.record = {**provenance.lock_identity(),
                       "engine_archive_sha256": provenance.digest(self.work / "stage/lib/libtorrent.a"),
                       **{field: provenance.digest(self.work / name) for field, name in {
                           "binary_sha256": "terminal/artifacts/planb-torrent-linux-x86_64",
                           "link_map_sha256": "terminal/artifacts/planb-torrent.map",
                           "engine_inputs_sha256": "inputs.json", "engine_audit_sha256": "audit.json",
                           "stage_inventory_sha256": "terminal/stage-inventory.json"}.items()}}
        self.json(self.work / "terminal/artifacts/build.json", self.record)

    def write(self, name, data):
        (self.work / name).write_bytes(data)

    def json(self, path, value):
        path.write_text(json.dumps(value))

    def archive(self, name):
        path = self.work / "archives" / name
        path.write_bytes(name.encode())
        return dict(name=name, url="https://example.invalid/" + name, sha256=provenance.digest(path))

    def test_matching_engine_and_terminal_records_pass(self):
        provenance.verify_engine(self.work)
        self.assertEqual(provenance.verify_terminal(self.work), self.record)

    def test_engine_archive_substitution_rejected(self):
        self.write("stage/lib/libtorrent.a", b"substituted engine")
        with self.assertRaisesRegex(provenance.SourceError, "inventory content differs"):
            provenance.verify_engine(self.work)

    def test_tls_archive_substitution_rejected(self):
        self.write("stage/lib/libcrypto.a", b"substituted TLS")
        with self.assertRaisesRegex(provenance.SourceError, "inventory content differs"):
            provenance.verify_engine(self.work)

    def test_sdk_compiler_substitution_rejected(self):
        self.write("sdk/dyne/gcc-musl/bin/compiler", b"stale SDK compiler")
        with self.assertRaisesRegex(provenance.SourceError, "inventory content differs"):
            provenance.verify_engine(self.work)

    def test_compiler_wrapper_substitution_rejected(self):
        self.write("wrappers/CXX", b"host compiler wrapper")
        with self.assertRaisesRegex(provenance.SourceError, "inventory content differs"):
            provenance.verify_engine(self.work)

    def test_dependency_lock_change_rejected(self):
        with (self.project / "dependencies.lock.json").open("a") as output:
            output.write("\n")
        with self.assertRaisesRegex(provenance.SourceError, "lock identity mismatch"):
            provenance.verify_engine(self.work)

    def test_source_lock_change_rejected_by_checker(self):
        with (self.project / "sources.lock.json").open("a") as output:
            output.write("\n")
        with self.assertRaisesRegex(provenance.SourceError, "lock identity mismatch"):
            provenance.verify_terminal(self.work)

    def test_recorded_sdk_pin_change_rejected(self):
        inputs = json.loads((self.work / "inputs.json").read_text())
        inputs["inputs"][0]["sha256"] = "0" * 64
        self.json(self.work / "inputs.json", inputs)
        with self.assertRaisesRegex(provenance.SourceError, "input pin mismatch"):
            provenance.verify_engine(self.work)

    def test_archive_snapshot_change_rejected(self):
        self.write("archives/sdk.tar.xz", b"substituted archive")
        with self.assertRaisesRegex(provenance.SourceError, "input archive mismatch"):
            provenance.verify_engine(self.work)

    def test_environment_change_rejected(self):
        self.json(self.work / "environment.json", dict(CXX="host compiler"))
        with self.assertRaisesRegex(provenance.SourceError, "engine record mismatch"):
            provenance.verify_engine(self.work)

    def test_binary_substitution_rejected_before_execution(self):
        self.write("terminal/artifacts/planb-torrent-linux-x86_64", b"other binary")
        with self.assertRaisesRegex(provenance.SourceError, "binary_sha256"):
            provenance.verify_terminal(self.work)

    def test_checker_rejects_wrong_recorded_engine_hash(self):
        self.record["engine_archive_sha256"] = "0" * 64
        self.json(self.work / "terminal/artifacts/build.json", self.record)
        with self.assertRaisesRegex(provenance.SourceError, "engine_archive_sha256"):
            provenance.verify_terminal(self.work)

    def test_checker_rejects_substituted_engine_archive(self):
        self.write("stage/lib/libtorrent.a", b"other engine archive")
        with self.assertRaisesRegex(provenance.SourceError, "inventory content differs"):
            provenance.verify_terminal(self.work)

    def test_checker_rejects_wrong_recorded_lock_hash(self):
        self.record["dependencies_lock_sha256"] = "0" * 64
        self.json(self.work / "terminal/artifacts/build.json", self.record)
        with self.assertRaisesRegex(provenance.SourceError, "lock identity mismatch"):
            provenance.verify_terminal(self.work)

    def test_checker_rejects_link_map_change(self):
        self.write("terminal/artifacts/planb-torrent.map", b"different link map")
        with self.assertRaisesRegex(provenance.SourceError, "link_map_sha256"):
            provenance.verify_terminal(self.work)

    def test_checker_rejects_added_terminal_dependency_change(self):
        self.write("stage/lib/libncursesw.a", b"recorded terminal archive")
        provenance.save_inventory(self.work / "stage", self.work / "terminal/stage-inventory.json")
        self.record["stage_inventory_sha256"] = provenance.digest(self.work / "terminal/stage-inventory.json")
        self.json(self.work / "terminal/artifacts/build.json", self.record)
        self.write("stage/lib/libncursesw.a", b"substituted terminal archive")
        with self.assertRaisesRegex(provenance.SourceError, "inventory content differs"):
            provenance.verify_terminal(self.work)


if __name__ == "__main__":
    unittest.main()
