import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

PROJECT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("acquisition", PROJECT / "scripts/acquire.py")
ACQUISITION = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ACQUISITION)


class AcquisitionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="source-lock-test-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.archives = self.root / "archive inputs"
        self.archives.mkdir()
        self.destination = self.root / "verified sources"
        self.manifest = self.root / "sources.json"
        self.sources = []
        for name, revision in (("libtorrent", "1" * 40), ("rtorrent", "2" * 40)):
            source = dict(name=name, repository=f"https://github.com/rakshasa/{name}", revision=revision,
                          tree="3" * 40, archive_sha256="0" * 64)
            self.sources.append(source)
            self.write_archive(source)
        self.write_manifest()

    def archive_path(self, source):
        return self.archives / f"{source['name']}-{source['revision']}.tar.gz"

    def write_manifest(self):
        self.manifest.write_text(json.dumps(dict(version=1, patches=[], sources=self.sources)))

    def write_archive(self, source, unsafe=None, configure_content=b"fixture configure input\n"):
        root = f"{source['name']}-{source['revision']}"
        with tarfile.open(self.archive_path(source), "w:gz") as archive:
            for name, content, mode in (("configure.ac", configure_content, 0o644),
                                        ("COPYING", b"fixture license\n", 0o644),
                                        ("configure", b"#!/bin/sh\nexit 99\n", 0o755)):
                member = tarfile.TarInfo(root + "/" + name)
                member.size = len(content)
                member.mode = mode
                archive.addfile(member, io.BytesIO(content))
            if unsafe:
                archive.addfile(unsafe)
        source["archive_sha256"] = hashlib.sha256(self.archive_path(source).read_bytes()).hexdigest()

    def run_acquire(self, *extra, offline=True, env=None, project=PROJECT):
        command = [sys.executable, str(project / "scripts/acquire.py"), "--manifest", str(self.manifest),
                   "--destination", str(self.destination)]
        if offline:
            command += ["--archive-dir", str(self.archives)]
        return subprocess.run(command + list(extra), cwd=self.root, env=env, text=True, capture_output=True, timeout=15)

    def assert_rejected(self, result, message):
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn(message, result.stderr)
        self.assertFalse(self.destination.exists())
        self.assertFalse(self.destination.with_name(self.destination.name + ".acquire-lock").exists())
        self.assertEqual(list(self.root.glob(".acquire-*")), [])

    def test_clean_fetch_and_repeat_preserve_existing_tree(self):
        first = self.run_acquire()
        self.assertEqual(first.returncode, 0, first.stderr)
        config = self.destination / "libtorrent/configure.ac"
        self.assertEqual(config.read_bytes(), b"fixture configure input\n")
        before = config.stat().st_mtime_ns
        self.assertTrue(os.access(self.destination / "rtorrent/configure", os.X_OK))
        second = self.run_acquire()
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(config.stat().st_mtime_ns, before)

    def test_missing_archive_rejects_complete_pair(self):
        self.archive_path(self.sources[1]).unlink()
        self.assert_rejected(self.run_acquire(), "missing regular archive")

    def test_tampered_archive_rejects_before_extraction(self):
        self.archive_path(self.sources[1]).write_bytes(b"not the pinned archive")
        self.assert_rejected(self.run_acquire(), "SHA-256/size mismatch")

    def test_offline_archive_replaced_after_hash_uses_verified_snapshot(self):
        archive = self.archive_path(self.sources[0])
        trusted_hash = self.sources[0]["archive_sha256"]
        original_digest = ACQUISITION.digest
        replaced = False

        def replace_input_after_hash(path):
            nonlocal replaced
            result = original_digest(path)
            if path.name == archive.name and not replaced:
                replaced = True
                self.write_archive(self.sources[0], configure_content=b"unverified replacement\n")
            return result

        with mock.patch.object(ACQUISITION, "digest", side_effect=replace_input_after_hash):
            ACQUISITION.acquire(self.manifest, self.destination, self.archives)
        self.assertTrue(replaced, "archive replacement precondition was not exercised")
        self.assertNotEqual(original_digest(archive), trusted_hash)
        self.assertEqual((self.destination / "libtorrent/configure.ac").read_bytes(), b"fixture configure input\n")

    def test_offline_snapshot_size_limit_cleans_staging(self):
        with mock.patch.object(ACQUISITION, "MAX_ARCHIVE", 64):
            with self.assertRaisesRegex(ACQUISITION.SourceError, "SHA-256/size mismatch"):
                ACQUISITION.acquire(self.manifest, self.destination, self.archives)
        self.assertFalse(self.destination.exists())
        self.assertFalse(self.destination.with_name(self.destination.name + ".acquire-lock").exists())
        self.assertEqual(list(self.root.glob(".acquire-*")), [])

    def test_default_manifest_records_expected_pair_and_drives_cli(self):
        sources = ACQUISITION.load_manifest(PROJECT / "upstream-sources.json")
        self.assertEqual([(source["name"], source["revision"], source["tree"], source["archive_sha256"]) for source in sources], [
            ("libtorrent", "274bfa62234daa02dcf26d2663983e37bcf0e5fa", "58656a46c14090dc25bd4abdca598d9e99ec31a2", "36b7afc0fdeb8708cc6fd310c82e1ebf250d6a9e88461fa78483324c4f129d13"),
            ("rtorrent", "28205997c576a9361154ac1c5392ceac7a0c4813", "6199558e38027bc1081d22116c2ed24fb2fdccd7", "da3065d65c09d1e58ca6c2e4dae9d87a89aa3cea09bd3979d818e47d430dbd0a"),
        ])
        # With no --manifest, the public command must read the real locked pair.
        command = [sys.executable, str(PROJECT / "scripts/acquire.py"), "--destination", str(self.destination),
                   "--archive-dir", str(self.archives)]
        result = subprocess.run(command, cwd=self.root, text=True, capture_output=True, timeout=15)
        self.assert_rejected(result, "libtorrent-274bfa62234daa02dcf26d2663983e37bcf0e5fa.tar.gz")

    def test_absent_or_malformed_default_manifest_fails_before_output(self):
        isolated = self.root / "default manifest project"
        (isolated / "scripts").mkdir(parents=True)
        shutil.copyfile(PROJECT / "scripts/acquire.py", isolated / "scripts/acquire.py")
        for contents in (None, "not JSON", '{"version": 1}'):
            if contents is not None:
                (isolated / "upstream-sources.json").write_text(contents)
            result = subprocess.run([sys.executable, str(isolated / "scripts/acquire.py"),
                                     "--destination", str(self.destination), "--archive-dir", str(self.archives)],
                                    cwd=self.root, text=True, capture_output=True, timeout=15)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(self.destination.exists())
            self.assertEqual(list(self.root.glob(".acquire-*")), [])

    def test_missing_manifest_rejects_before_destination_creation(self):
        self.manifest.unlink()
        self.assert_rejected(self.run_acquire(), "No such file")

    def test_incomplete_or_floating_manifest_rejected(self):
        self.sources[0]["revision"] = "main"
        self.write_manifest()
        self.assert_rejected(self.run_acquire(), "invalid immutable revision")
        self.sources.pop()
        self.write_manifest()
        self.assert_rejected(self.run_acquire(), "complete two-source pair")

    def test_unimplemented_patch_is_not_silently_ignored(self):
        manifest = json.loads(self.manifest.read_text())
        manifest["patches"] = ["unreviewed.patch"]
        self.manifest.write_text(json.dumps(manifest))
        self.assert_rejected(self.run_acquire(), "patches need an explicit reviewed recipe")

    def test_modified_existing_source_is_preserved_and_rejected(self):
        self.assertEqual(self.run_acquire().returncode, 0)
        source = self.destination / "libtorrent/configure.ac"
        source.write_text("local modification")
        result = self.run_acquire()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("existing source tree differs", result.stderr)
        self.assertEqual(source.read_text(), "local modification")

    def test_extra_or_missing_source_files_rejected(self):
        self.assertEqual(self.run_acquire().returncode, 0)
        extra = self.destination / "unrecorded.patch"
        extra.write_text("extra")
        self.assertNotEqual(self.run_acquire().returncode, 0)
        extra.unlink()
        (self.destination / "rtorrent/COPYING").unlink()
        self.assertNotEqual(self.run_acquire().returncode, 0)

    def test_symlink_destination_does_not_modify_target(self):
        target = self.root / "user data"
        target.mkdir()
        self.destination.symlink_to(target, target_is_directory=True)
        result = self.run_acquire()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("destination must not be a symlink", result.stderr)
        self.assertEqual(list(target.iterdir()), [])

    def test_archive_path_traversal_rejected(self):
        member = tarfile.TarInfo(f"libtorrent-{self.sources[0]['revision']}/../escaped")
        self.write_archive(self.sources[0], member)
        self.write_manifest()
        self.assert_rejected(self.run_acquire(), "unsafe archive path")
        self.assertFalse((self.root / "escaped").exists())

    def test_archive_link_rejected(self):
        member = tarfile.TarInfo(f"libtorrent-{self.sources[0]['revision']}/link")
        member.type = tarfile.SYMTYPE
        member.linkname = "/tmp"
        self.write_archive(self.sources[0], member)
        self.write_manifest()
        self.assert_rejected(self.run_acquire(), "unsupported or duplicate archive member")

    def test_lock_conflict_is_preserved(self):
        lock = self.destination.with_name(self.destination.name + ".acquire-lock")
        lock.mkdir()
        result = self.run_acquire()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("acquisition lock exists", result.stderr)
        self.assertTrue(lock.is_dir())

    def stub_curl_environment(self):
        binaries = self.root / "bin"
        binaries.mkdir()
        stub = binaries / "curl"
        stub.write_text(f"#!{sys.executable}\n" + """import os, pathlib, shutil, sys
if os.environ.get('STUB_FAIL'):
    sys.exit(22)
url = sys.argv[-1].split('/')
source = pathlib.Path(os.environ['STUB_ARCHIVE_DIR']) / (url[-3] + '-' + url[-1] + '.tar.gz')
shutil.copyfile(source, sys.argv[sys.argv.index('--output') + 1])
""")
        stub.chmod(0o755)
        return dict(os.environ, PATH=str(binaries), STUB_ARCHIVE_DIR=str(self.archives))

    def test_download_adapter_success_and_http_failure(self):
        environment = self.stub_curl_environment()
        self.assertEqual(self.run_acquire(offline=False, env=environment).returncode, 0)
        shutil.rmtree(self.destination)
        environment["STUB_FAIL"] = "1"
        self.assert_rejected(self.run_acquire(offline=False, env=environment), "returned non-zero exit status 22")

    def test_missing_downloader_rejected_and_cleaned(self):
        empty_path = self.root / "empty-bin"
        empty_path.mkdir()
        self.assert_rejected(self.run_acquire(offline=False, env=dict(os.environ, PATH=str(empty_path))), "curl")

    def test_project_copy_needs_no_siblings(self):
        isolated = self.root / "isolated project"
        shutil.copytree(PROJECT, isolated, ignore=shutil.ignore_patterns(".git", "__pycache__"))
        result = self.run_acquire(project=isolated)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((isolated.parent / "libtorrent").exists())
        self.assertFalse((isolated.parent / "rtorrent").exists())


if __name__ == "__main__":
    unittest.main()
