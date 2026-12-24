"""Offline contracts for the desktop's independent source boundary."""
import importlib.util
import io
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "scripts"))
import desktop


class DesktopContracts(unittest.TestCase):
    def test_pins_are_complete_and_do_not_change_terminal_lock(self):
        sources = desktop.load_lock(PROJECT / "desktop/dependencies.lock.json")
        self.assertEqual(set(sources), {"imgui", "imkit", "clay"})
        terminal = json.loads((PROJECT / "dependencies.lock.json").read_text())
        self.assertNotIn("imgui", json.dumps(terminal).lower())

    def test_rejects_missing_offline_archive_and_releases_lock(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with self.assertRaisesRegex(desktop.SourceError, "missing offline"):
                desktop.acquire(root / "deps", root / "downloads", True)
            self.assertFalse((root / "deps").exists())
            self.assertFalse((root / "deps.acquire-lock").exists())

    def test_rejects_tampered_archive_before_extracting(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            downloads = root / "downloads"
            downloads.mkdir()
            source = desktop.load_lock(PROJECT / "desktop/dependencies.lock.json")["imgui"]
            (downloads / f"imgui-{source['revision']}.tar.gz").write_bytes(b"corrupt")
            with self.assertRaisesRegex(desktop.SourceError, "SHA-256 mismatch"):
                desktop.acquire(root / "deps", downloads, True)
            self.assertFalse((root / "deps").exists())

    def test_rejects_archive_escape(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive = root / "source.tar.gz"
            with tarfile.open(archive, "w:gz") as bundle:
                item = tarfile.TarInfo("imgui-deadbeef/../../escaped")
                item.size = 1
                bundle.addfile(item, io.BytesIO(b"x"))
            with self.assertRaisesRegex(desktop.SourceError, "unsafe"):
                desktop.unpack(archive, root / "deps", {"repository": "ocornut/imgui", "revision": "deadbeef"})
            self.assertFalse((root / "escaped").exists())


if __name__ == "__main__":
    unittest.main()
