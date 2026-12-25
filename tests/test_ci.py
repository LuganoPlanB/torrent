import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ci
from acquire import SourceError


class CacheBoundaryContracts(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.args = SimpleNamespace(work_dir=self.root / "build", cache_dir=self.root / "cache",
                                    cc=self.root / "cc", cxx=self.root / "cxx", bundle_dir=self.root / "bundle",
                                    download_dir=self.root / "downloads", offline=True)
        self.args.bundle_dir.mkdir()
        self.args.download_dir.mkdir()
        (self.args.download_dir / "build-inputs.json").write_text("{}")
        (self.args.bundle_dir / "build-inputs.json").write_text("{}")
        binding = patch.object(ci, "key", return_value=("expected", {}))
        binding.start()
        self.addCleanup(binding.stop)

    def test_cold_cache_must_be_empty(self):
        self.args.phase = "cold"
        self.args.cache_dir.mkdir()
        (self.args.cache_dir / "existing").write_text("preserve")
        with self.assertRaisesRegex(SourceError, "empty compiler cache"):
            ci.phase(self.args)
        self.assertEqual((self.args.cache_dir / "existing").read_text(), "preserve")

    def test_wrong_compiler_sysroot_flags_key_rejected(self):
        self.args.phase = "warm"
        (self.args.bundle_dir / "cache.json").write_text(json.dumps(dict(identity="other")))
        with self.assertRaisesRegex(SourceError, "key mismatch"):
            ci.phase(self.args)

    def test_tampered_cache_bundle_rejected(self):
        self.args.phase = "warm"
        (self.args.bundle_dir / "cache.json").write_text(json.dumps(dict(identity="expected", archive_sha256="0" * 64)))
        (self.args.bundle_dir / "compiler-cache.tar").write_bytes(b"corrupt")
        with self.assertRaisesRegex(SourceError, "bundle digest mismatch"):
            ci.phase(self.args)

    def test_object_change_changes_snapshot_identity(self):
        self.args.cache_dir.mkdir()
        item = self.args.cache_dir / "object"
        item.write_bytes(b"before")
        before = ci.cache_inventory(self.args.cache_dir)
        item.write_bytes(b"after")
        self.assertNotEqual(before, ci.cache_inventory(self.args.cache_dir))


if __name__ == "__main__":
    unittest.main()
