import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import artifacts
import client
from acquire import SourceError, digest


class ArtifactTransportContracts(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for name in artifacts.REQUIRED:
            (self.root / name).write_bytes(b"{}\n")
        client.build(self.root / artifacts.CLI)
        binary = self.root / artifacts.BINARY
        binary.write_bytes(b"verified binary fixture\n")
        (self.root / (artifacts.BINARY + ".sha256")).write_text(digest(binary) + "  " + artifacts.BINARY + "\n")
        (self.root / "build.json").write_text(json.dumps({
            "binary_sha256": digest(binary),
            "build_inputs_sha256": digest(self.root / "build-inputs.json"),
            "upstream_sources_sha256": digest(self.root / "upstream-sources.json")}))

    def test_complete_visible_export_survives_upload_filter(self):
        artifacts.write_manifest(self.root)
        self.assertTrue(all(not any(part.startswith(".") for part in Path(name).parts)
                            for name in artifacts.verify_export(self.root)))

    def test_hidden_file_cannot_enter_manifest(self):
        (self.root / ".rtorrent.rc").write_text("private")
        with self.assertRaisesRegex(SourceError, "unexpected artifact path"):
            artifacts.write_manifest(self.root)

    def test_variant_binary_and_runtime_root_are_excluded(self):
        self.assertFalse(artifacts.allowed("logs/changed-input/variant"))
        self.assertFalse(artifacts.allowed("logs/changed-input/runtime/root/home/test/.rtorrent.rc"))
        self.assertTrue(artifacts.allowed("logs/changed-input/runtime/result.json"))

    def test_dropped_downloaded_file_rejected(self):
        artifacts.write_manifest(self.root)
        (self.root / "statistics.json").unlink()
        with self.assertRaisesRegex(SourceError, "incomplete or differ"):
            artifacts.verify_export(self.root)

    def test_modified_downloaded_binary_rejected(self):
        artifacts.write_manifest(self.root)
        (self.root / artifacts.BINARY).write_bytes(b"changed")
        with self.assertRaisesRegex(SourceError, "content mismatch"):
            artifacts.verify_export(self.root)

    def test_mismatched_build_lock_rejected(self):
        (self.root / "upstream-sources.json").write_text('{"changed":true}\n')
        with self.assertRaisesRegex(SourceError, "build/lock identities"):
            artifacts.write_manifest(self.root)

    def test_cli_sidecar_and_archive_are_verified(self):
        (self.root / (artifacts.CLI + ".sha256")).write_text("0" * 64 + "  " + artifacts.CLI + "\n")
        with self.assertRaisesRegex(SourceError, "CLI/sidecar"):
            artifacts.write_manifest(self.root)


class BootstrapContracts(unittest.TestCase):
    def test_offline_missing_validator_does_not_run_downloader(self):
        spec = importlib.util.spec_from_file_location("check_workflow", SCRIPTS / "check-workflow.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as temporary, patch("subprocess.run") as run:
            with self.assertRaisesRegex(SourceError, "missing offline archive"):
                module.check(Path(temporary) / "tools", Path(temporary) / "absent", True)
            run.assert_not_called()

    def test_runner_setup_rejects_local_host_before_install(self):
        result = subprocess.run(["bash", str(SCRIPTS.parent / ".github/scripts/setup-runner.sh")],
                                env=dict(os.environ, GITHUB_ACTIONS="false"), capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn("restricted to GitHub-hosted", result.stderr)


if __name__ == "__main__":
    unittest.main()
