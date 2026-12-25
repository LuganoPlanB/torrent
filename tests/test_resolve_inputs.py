"""Contracts for selecting a single dependency set across the build."""
import io
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import resolve_inputs


class ResolveInputsContracts(unittest.TestCase):
    def test_selects_all_sdk_assets_from_one_current_release(self):
        assets = [dict(name=f"dyne-gcc-musl-{arch}.tar.xz", digest="sha256:" + "a" * 64)
                  for arch in resolve_inputs.TARGETS]
        with tempfile.TemporaryDirectory() as temporary, \
                patch.object(resolve_inputs, "github_release", return_value={"tag_name": "v9.1.0", "assets": assets}), \
                patch.object(resolve_inputs, "git_refs", return_value=[
                    ("a" * 40, "refs/tags/cppunit-1.9.9"), ("b" * 40, "refs/tags/cppunit-1.10.0")]), \
                patch.object(resolve_inputs, "desktop_sources", return_value={}), \
                patch.object(resolve_inputs, "record_archive", return_value={}) as download:
            inputs = resolve_inputs.resolve(Path(temporary))
        targets = {**inputs["cross_sdks"], "x86_64": inputs["sdk"]}
        self.assertEqual(set(targets), set(resolve_inputs.TARGETS))
        self.assertTrue(all("/v9.1.0/" in item["url"] for item in targets.values()))
        self.assertEqual(download.call_args.args[0], "cppunit-1.10.0.tar.gz")

    def test_imgui_revision_comes_from_selected_imkit_archive(self):
        with tempfile.TemporaryDirectory() as temporary:
            downloads = Path(temporary)
            imkit, clay, imgui = ("a" * 40, "b" * 40, "c" * 40)
            with tarfile.open(downloads / f"imkit-{imkit}.tar.gz", "w:gz") as archive:
                path = f"imgui-modern-kit-{imkit}/include/imkit/version.h"
                body = f'#define IMKIT_IMGUI_COMMIT "{imgui}"\n'.encode()
                entry = tarfile.TarInfo(path)
                entry.size = len(body)
                archive.addfile(entry, io.BytesIO(body))
            def source(name, revision, _):
                return {"revision": revision}

            with patch.object(resolve_inputs, "git_refs", side_effect=[[(imkit, "HEAD")], [(clay, "HEAD")]]), \
                    patch.object(resolve_inputs, "desktop_archive", side_effect=source):
                sources = resolve_inputs.desktop_sources(downloads)
            self.assertEqual({name: source["revision"] for name, source in sources.items()},
                             {"imgui": imgui, "imkit": imkit, "clay": clay})
