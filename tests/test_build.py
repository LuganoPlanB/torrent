"""Offline build boundary contracts; real engine checks use check-engine.py."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import build


class BuildContracts(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_missing_offline_archive_fails_without_download(self):
        with self.assertRaisesRegex(build.SourceError, "missing offline archive"):
            build.verified_archive({"name": "required.tar.gz"}, self.root, True)

    def test_archive_download_uses_pinned_mirror_after_timeout(self):
        item = {"name": "archive.tar.gz", "url": "https://primary.example/archive",
                "mirrors": ["https://mirror.example/archive"],
                "sha256": "df7e70e5021544f4834bbee64a9e3789febc4be81470df629cad6ddb03320a5c"}
        def download(command, **_):
            path = Path(command[command.index("--output") + 1])
            self.assertFalse(path.exists())
            if command[-1] == item["url"]:
                path.write_bytes(b"partial")
                raise subprocess.CalledProcessError(28, command)
            path.write_bytes(b"B")

        with patch("build.subprocess.run", side_effect=download) as curl:
            result = build.verified_archive(item, self.root, False)
        self.assertEqual(result.read_bytes(), b"B")
        self.assertEqual([call.args[0][-1] for call in curl.call_args_list],
                         [item["url"], *item["mirrors"]])
        self.assertFalse((self.root / "archive.tar.gz.part").exists())

    def test_bad_checksum_does_not_fall_back_to_mirror(self):
        item = {"name": "archive.tar.gz", "url": "https://primary.example/archive",
                "mirrors": ["https://mirror.example/archive"], "sha256": "0" * 64}
        def download(command, **_):
            Path(command[command.index("--output") + 1]).write_bytes(b"unexpected archive")

        with patch("build.subprocess.run", side_effect=download) as curl:
            with self.assertRaisesRegex(build.SourceError, "SHA-256 mismatch"):
                build.verified_archive(item, self.root, False)
        curl.assert_called_once()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_libressl_absolute_ssl_install_stays_in_destdir(self):
        source = self.root / "source"
        source.mkdir()
        prefix = self.root / "stage"
        prefix.mkdir()
        (source / "Makefile").write_text(
            "install:\n"
            f"\tmkdir -p $(DESTDIR){prefix}/lib $(DESTDIR)/etc/planb-torrent/ssl/certs\n"
            f"\tprintf archive > $(DESTDIR){prefix}/lib/libcrypto.a\n"
            "\tprintf data > $(DESTDIR)/etc/planb-torrent/ssl/cert.pem\n")
        build.install_libressl(source, prefix, dict(os.environ), self.root / "install.log")
        self.assertEqual((prefix / "lib/libcrypto.a").read_text(), "archive")
        self.assertEqual((prefix / "etc/planb-torrent/ssl/cert.pem").read_text(), "data")
        self.assertTrue((source / "install-root/etc/planb-torrent/ssl/certs").is_dir())
        self.assertIn(f"DESTDIR={source}/install-root", (self.root / "install.log").read_text())

    def test_tampered_archive_fails_before_extraction(self):
        (self.root / "required.tar.gz").write_bytes(b"altered")
        with self.assertRaisesRegex(build.SourceError, "SHA-256 mismatch"):
            build.verified_archive({"name": "required.tar.gz", "sha256": "0" * 64}, self.root, True)

    def test_verified_snapshot_survives_external_cache_change(self):
        archive = self.root / "required.tar.gz"
        archive.write_bytes(b"verified bytes")
        item = {"name": archive.name, "sha256": build.digest(archive)}
        snapshots = self.root / "private"
        snapshots.mkdir()
        verified = build.verified_archive(item, self.root, True, snapshots)
        archive.write_bytes(b"replaced external input")
        self.assertEqual(verified.read_bytes(), b"verified bytes")
        self.assertEqual(build.digest(verified), item["sha256"])

    def test_missing_staged_archive_rejects_host_substitute(self):
        prefix = self.root / "stage"
        (prefix / "lib/pkgconfig").mkdir(parents=True)
        (prefix / "lib/pkgconfig/libtorrent.pc").write_text(
            f"prefix={prefix}\nName: libtorrent\nDescription: fixture\nVersion: 1\n"
            "Libs: -L${prefix}/lib -ltorrent -lcurl\n")
        (prefix / "lib/libtorrent.a").write_bytes(b"fixture")
        env = dict(os.environ, PKG_CONFIG="pkg-config", PKG_CONFIG_PATH="",
                   PKG_CONFIG_LIBDIR=str(prefix / "lib/pkgconfig"), PKG_CONFIG_ALLOW_SYSTEM_LIBS="1")
        with self.assertRaisesRegex(build.SourceError, "missing required staged archive: .*libcurl.a"):
            build.audit(prefix, self.root / "compiler/bin", env, self.root / "audit.json")

    def test_foreign_pkgconfig_search_directory_rejected(self):
        prefix = self.root / "stage"
        (prefix / "lib/pkgconfig").mkdir(parents=True)
        (prefix / "lib/pkgconfig/libtorrent.pc").write_text(
            "Name: libtorrent\nDescription: fixture\nVersion: 1\nLibs: -L/usr/lib -ltorrent\n")
        env = dict(os.environ, PKG_CONFIG="pkg-config", PKG_CONFIG_PATH="",
                   PKG_CONFIG_LIBDIR=str(prefix / "lib/pkgconfig"), PKG_CONFIG_ALLOW_SYSTEM_LIBS="1")
        with self.assertRaisesRegex(build.SourceError, "foreign library search path"):
            build.audit(prefix, self.root / "compiler/bin", env, self.root / "audit.json")

    def test_wrapper_caches_compiles_and_bypasses_links(self):
        compiler = self.root / "compiler"
        cache = self.root / "cache"
        output = self.root / "calls"
        compiler.write_text('#!/bin/sh\nprintf "compiler\\n" >> "$CALLS"\n')
        cache.write_text('#!/bin/sh\nprintf "cache\\n" >> "$CALLS"\nexec "$@"\n')
        compiler.chmod(0o755)
        cache.chmod(0o755)
        wrapper = self.root / "CC"
        build.compiler_wrapper(wrapper, compiler, str(cache))
        env = dict(os.environ, CALLS=str(output))
        subprocess.run([str(wrapper), "-c", "file with spaces.c"], env=env, check=True)
        subprocess.run([str(wrapper), "objects.o", "-o", "app"], env=env, check=True)
        self.assertEqual(output.read_text().splitlines(), ["cache", "compiler", "compiler"])

    def test_environment_discards_host_package_overrides(self):
        work = self.root / "work"
        work.mkdir()
        old = os.environ.get("CPATH")
        os.environ["CPATH"] = "/usr/include"
        try:
            env = build.environment(work, self.root / "compiler/bin", self.root / "stage")
        finally:
            if old is None:
                os.environ.pop("CPATH")
            else:
                os.environ["CPATH"] = old
        self.assertNotIn("CPATH", env)
        self.assertEqual(env["PKG_CONFIG_PATH"], "")
        self.assertEqual(env["PKG_CONFIG_LIBDIR"], str(self.root / "stage/lib/pkgconfig"))


if __name__ == "__main__":
    unittest.main()
