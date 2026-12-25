"""Package and draft recovery contracts, with durable local release state only."""
import copy
import io
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import zipfile
from urllib.error import HTTPError

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "scripts"))
import artifacts
import client
from build import SourceError, digest
import release_assets as release
from release_fixture import LocalReleaseAPI


class ReleaseContracts(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="release-contract-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.project = self.root / "project"
        self.project.mkdir()
        (self.project / "docs").mkdir()
        (self.project / "docs/static-build.md").write_text("Fixture build instructions.\n")
        (self.project / "install.sh").write_text("#!/bin/sh\nPROJECT_REPOSITORY=''\n")
        (self.project / "scripts").mkdir()
        for name in ("cli.py", "session.py"):
            shutil.copyfile(PROJECT / "scripts" / name, self.project / "scripts" / name)
        self.downloads = self.root / "downloads"
        self.downloads.mkdir()
        sources = []
        for component in ("libtorrent", "rtorrent"):
            item = self.archive(component + "-" + "1" * 40 + ".tar.gz")
            sources.append(dict(name=component, revision="1"*40, archive_sha256=item["sha256"]))
        self.json(self.project / "sources.lock.json", dict(sources=sources))
        self.json(self.project / "dependencies.lock.json", dict(test_sources=[self.archive("dependency.tar.gz")]))
        notice = self.project / "notices/musl-COPYRIGHT"
        notice.parent.mkdir()
        shutil.copyfile(PROJECT / "notices/musl-COPYRIGHT", notice)
        self.json(self.project / "release-sources.lock.json",
                  dict(sources=[self.archive("runtime.tar.gz")], musl_notice_sha256=digest(notice)))
        self.json(self.project / "release-config.json", dict(repository="fixture/planb", default_branch="main", publication_enabled=False))
        self.json(self.project / "redistribution-review.json", dict(approved=False, review=None, binding=None))
        self.export = self.root / "export"
        self.export.mkdir()
        for name in artifacts.REQUIRED:
            (self.export / name).write_bytes(b"{}\n")
        client.build(self.export / artifacts.CLI)
        for name in ("sources.lock.json", "dependencies.lock.json"):
            shutil.copyfile(self.project / name, self.export / name)
        (self.export / artifacts.BINARY).write_bytes(b"verified fixture binary\n")
        (self.export / (artifacts.BINARY + ".sha256")).write_text(digest(self.export / artifacts.BINARY) + "  " + artifacts.BINARY + "\n")
        self.json(self.export / "build.json", dict(binary_sha256=digest(self.export / artifacts.BINARY),
            sources_lock_sha256=digest(self.project / "sources.lock.json"),
            dependencies_lock_sha256=digest(self.project / "dependencies.lock.json")))
        self.warm_evidence()
        with tarfile.open(self.export / "project-source.tar", "w") as bundle:
            release.add_bytes(bundle, "fixture-source/README", b"application sources\n")
            for name in ("cli.py", "session.py"):
                release.add_bytes(bundle, "scripts/" + name, (self.project / "scripts" / name).read_bytes())
        self.export_sources()
        artifacts.write_manifest(self.export)
        self.plan = dict(eligible=True, version="v0.1.0", commit="a"*40, repository="fixture/planb", default_branch="main", tags={})
        self.output = self.root / "package"
        self.api = LocalReleaseAPI(self.root / "remote")

    def json(self, path, value):
        path.write_bytes(release.canonical(value))

    def archive(self, name):
        path = self.downloads / name
        with tarfile.open(path, "w:gz") as bundle:
            release.add_bytes(bundle, "component/COPYING", b"fixture license and warranty\n")
            release.add_bytes(bundle, "component/source.c", b"fixture complete component\n")
        return dict(name=name, sha256=digest(path))

    def export_sources(self):
        build, desktop = artifacts.build_source_archives(self.project)
        names = build.keys() | desktop.keys()
        directory = self.export / "evidence/sources"
        directory.mkdir(parents=True, exist_ok=True)
        for name in names:
            shutil.copyfile(self.downloads / name, directory / name)

    def warm_evidence(self, hosted=None):
        work=str(self.root/"warm")
        commands={
            "build.log":["python3","scripts/build.py","--work-dir",work,"--terminal","--jobs","2"],
            "engine.log":["python3","scripts/check-engine.py","--work-dir",work,"--jobs","2"],
            "terminal.log":["python3","scripts/check-terminal.py","--work-dir",work,"--jobs","2"],
            "offline.log":["./check"],
            "c-cache-proof.log":[work+"/wrappers/CC","-c","cache-proof.c"],
            "cc-cache-proof.log":[work+"/wrappers/CXX","-c","cache-proof.cc"],
            "changed-input/compile.log":["make","-j2","V=1"],
            "changed-input/restore.log":["make","-j2","V=1"],
            "restored-terminal.log":["python3","scripts/check-terminal.py","--work-dir",work,"--jobs","2"]}
        commands.update({"cli-build.log":["python3","scripts/client.py","--output",work+"/"+artifacts.CLI],
            "session.log":["python3","scripts/check-session.py","--binary",work+"/terminal/artifacts/"+artifacts.BINARY,"--work-dir",work+"/session-check"],
            "cli.log":["python3","scripts/check-session.py","--binary",work+"/terminal/artifacts/"+artifacts.BINARY,"--work-dir",work+"/cli-check","--cli",work+"/"+artifacts.CLI]})
        terminal=("PASS minimal-root PTY: empty root, default config, local torrent state, Ctrl-Q clean quit\n"
                  "PASS minimal-root PTY: OpenSSL 3 config root, default config, local torrent state, Ctrl-Q clean quit\n"
                  "PASS upstream client suite: 3 executed, 0 failed, 0 skipped\n")
        logs={"engine.log":"PASS upstream engine suite: 9 executed, 0 failed, 0 skipped\n",
              "terminal.log":terminal,"restored-terminal.log":terminal,"offline.log":"Ran 3 tests in 0.1s\n\nOK\n"}
        logs.update({"session.log":"test_loopback_transfer_content_and_resume (test_session.RealSession) ... ok\nRan 9 tests in 0.1s\n\nOK\n",
                     "cli.log":"test_scripted_transfer_across_separate_invocations (test_cli.RealCLI) ... ok\nRan 4 tests in 0.1s\n\nOK\n"})
        checks=[]
        for name,command in commands.items():
            path=self.export/"logs"/name
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_text(logs.get(name,"fixture successful command\n"))
            checks.append(dict(command=command,cwd=str(self.project),exit=0,log=str(self.root/"warm-logs"/name),
                               sha256=digest(path),startedAt="2026-12-24T00:00:00Z",observedAt="2026-12-24T00:00:01Z"))
        self.json(self.export/"checks.json",checks)
        self.json(self.export/"statistics.json",dict(direct_cache_hit=10,preprocessed_cache_hit=2,cache_miss=1))
        self.json(self.export/"summary.json",dict(phase="warm",checks=checks,hosted_run=hosted,
            binary_sha256=digest(self.export/artifacts.BINARY),compiler_hits=12,compiler_misses=1,
            restoration_proof=dict(hits=2,misses=0)))

    def live_evidence(self):
        for args in (("init","-q","-b","main"),("config","user.name","Fixture"),
                     ("config","user.email","fixture@example.invalid"),("add","."),
                     ("commit","-q","-m","chore: realistic release source fixture")):
            subprocess.run(["git","-C",str(self.project),*args],check=True)
        self.plan["commit"]=subprocess.check_output(["git","-C",str(self.project),"rev-parse","HEAD"],text=True).strip()
        with (self.export/"project-source.tar").open("wb") as target:
            subprocess.run(["git","archive","--format=tar",self.plan["commit"]],cwd=self.project,stdout=target,check=True)
        self.json(self.export/"project.json",dict(commit=self.plan["commit"],clean=True,
                  source_archive_sha256=digest(self.export/"project-source.tar")))
        self.warm_evidence(dict(GITHUB_SHA=self.plan["commit"],GITHUB_EVENT_NAME="push",
            GITHUB_REPOSITORY="fixture/planb",GITHUB_RUN_ID="123"))
        artifacts.write_manifest(self.export)

    def live_package(self):
        return release.package(self.project,self.export,self.plan,
                               self.output,dict(run_id=123),rehearsal=False)

    def package(self, **kw):
        return release.package(self.project, self.export, self.plan,
                               self.output, dict(kind="local-rehearsal"), rehearsal=True, **kw)

    def publish(self, api=None, plan=None):
        return release.publish(api or self.api, self.output, plan or self.plan, allow_rehearsal=True)

    def test_package_preserves_tested_binary_and_complete_source_inputs(self):
        shutil.rmtree(self.downloads)
        with patch("subprocess.run", side_effect=AssertionError("packaging launched a subprocess")):
            manifest = self.package()
        self.assertEqual((self.output / artifacts.BINARY).read_bytes(), (self.export / artifacts.BINARY).read_bytes())
        provenance = json.loads((self.output / "provenance.json").read_text())
        self.assertTrue(provenance["rehearsal"])
        self.assertEqual(len(provenance["source_archives"]), 2)
        self.assertNotIn("dependency.tar.gz", provenance["source_archives"])
        self.assertEqual(len(provenance["notices"]), 3)
        self.assertEqual(len(manifest["assets"]), 9)
        self.assertIn("PROJECT_REPOSITORY='fixture/planb'", (self.output / "install.sh").read_text())

    def test_graphics_come_only_from_the_dyne_sdk(self):
        desktop = json.loads((PROJECT / "desktop/dependencies.lock.json").read_text())
        self.assertEqual(set(artifacts.build_source_archives(PROJECT)[1]),
                         {f"{name}-{item['revision']}.tar.gz" for name, item in desktop["sources"].items()})
        notices = artifacts.graphics_notices(PROJECT)
        self.assertEqual({re.sub(r"-[0-9.]+$", "", name.split("/")[0]) for name in notices},
                         {"SDL3", "alsa-lib", "libX11", "libXScrnSaver", "libXau", "libXcursor",
                          "libXext", "libXfixes", "libXi", "libXrandr", "libXrender",
                          "libXtst", "libxcb", "xcb-proto", "xorgproto", "xtrans"})

    def graphics_fixture(self):
        (self.project / "desktop").mkdir()
        desktop = json.loads((PROJECT / "desktop/dependencies.lock.json").read_text())
        for name, item in desktop["sources"].items():
            item["sha256"] = self.archive(f"{name}-{item['revision']}.tar.gz")["sha256"]
        self.json(self.project / "desktop/dependencies.lock.json", desktop)
        deps = json.loads((self.project / "dependencies.lock.json").read_text())
        deps["sdk"] = {"version": "fixture"}
        self.json(self.project / "dependencies.lock.json", deps)
        self.json(self.export / "dependencies.lock.json", deps)
        build = json.loads((self.export / "build.json").read_text())
        build["dependencies_lock_sha256"] = digest(self.export / "dependencies.lock.json")
        self.json(self.export / "build.json", build)
        notice = self.export / "evidence/graphics/SDL3/LICENSE.txt"
        notice.parent.mkdir(parents=True)
        notice.write_bytes(b"SDK license text")
        self.json(self.project / "desktop/graphics.lock.json",
                  dict(sdk_version="fixture", sdk_notices={"SDL3/LICENSE.txt": digest(notice)}))
        self.export_sources()
        artifacts.write_manifest(self.export)
        return notice

    def test_package_uses_sdk_notices_without_graphics_archives(self):
        notice = self.graphics_fixture()
        self.package()
        with tarfile.open(next(self.output.glob("*-source.tar"))) as bundle:
            self.assertEqual(bundle.extractfile("notices/dyne-musl/SDL3/LICENSE.txt").read(), notice.read_bytes())
            self.assertEqual({n for n in bundle.getnames() if n.startswith("archives/")},
                             {"archives/" + path.name for path in (self.export / "evidence/sources").iterdir()})

    def test_no_download_when_sdk_notice_is_missing_or_changed(self):
        notice = self.graphics_fixture()
        for data in (b"changed", None):
            if data is None:
                notice.unlink()
            else:
                notice.write_bytes(data)
            artifacts.write_manifest(self.export)
            with patch("subprocess.run") as download:
                with self.assertRaisesRegex(release.ReleaseError, "Dyne SDK notice"):
                    self.package()
                download.assert_not_called()

    def test_musl_notice_without_source_download(self):
        lock = json.loads((PROJECT / "release-sources.lock.json").read_text())
        notice = PROJECT / "notices/musl-COPYRIGHT"
        self.assertEqual(digest(notice), lock["musl_notice_sha256"])
        self.assertFalse(any(item["name"].startswith("musl-") for item in lock["sources"]))
        self.package()
        self.assertIn(notice.read_bytes(), (self.output / "NOTICES.txt").read_bytes())
        with tarfile.open(next(self.output.glob("*-source.tar"))) as bundle:
            self.assertEqual(bundle.extractfile("notices/musl-COPYRIGHT").read(), notice.read_bytes())
            self.assertFalse(any(name.startswith("archives/musl-") for name in bundle.getnames()))

    def test_changed_musl_notice_rejected_before_packaging(self):
        (self.project / "notices/musl-COPYRIGHT").write_text("substitution")
        with self.assertRaisesRegex(release.ReleaseError, "copyright notice"):
            self.package()
        self.assertFalse(self.output.exists())

    def cross_fixture(self):
        directory = self.root / "matrix"
        pins = json.loads((PROJECT / "dependencies.lock.json").read_text())["cross_sdks"]
        lock = self.project / "dependencies.lock.json"
        self.json(lock, dict(json.loads(lock.read_text()), cross_sdks=pins))
        shutil.copyfile(lock, self.export / lock.name)
        build = self.export / "build.json"
        self.json(build, dict(json.loads(build.read_text()), dependencies_lock_sha256=digest(lock)))
        artifacts.write_manifest(self.export)
        for arch, (driver, _, _) in release.cross.TARGETS.items():
            folder = directory / ("cross-" + arch)
            folder.mkdir(parents=True)
            binary = folder / release.cross.binary_name(arch)
            binary.write_bytes(arch.encode())
            self.json(folder / "receipt.json", dict(arch=arch, commit=self.plan["commit"],
                      sdk=pins[arch], binary_sha256=digest(binary), smoke=driver,
                      dependencies_lock_sha256=digest(lock),
                      sources_lock_sha256=digest(self.project / "sources.lock.json")))
        return directory

    @patch("cross.inspect")
    def test_matrix_packages_every_tested_binary_and_sidecar(self, inspect):
        directory = self.cross_fixture()
        manifest = self.package(cross_dir=directory)
        self.assertEqual(len(manifest["assets"]), 15)
        for arch in release.cross.TARGETS:
            name = release.cross.binary_name(arch)
            self.assertEqual((self.output / name).read_bytes(), arch.encode())
            self.assertEqual((self.output / (name + ".sha256")).read_text(),
                             digest(self.output / name) + "  " + name + "\n")
        self.assertEqual(inspect.call_count, 6)
        self.assertEqual(self.publish()["status"], "published")
        names = {item["name"] for item in self.api.find("v0.1.0")["assets"]}
        self.assertEqual(names, {"rtorrent-x86_64", "rtorrent-aarch64", "rtorrent-armv7l", "rtorrent-riscv64"})
        for arch, machine in release.RELEASE_MACHINES.items():
            source = self.output / release.cross.binary_name(arch)
            self.assertEqual((self.api.root / f"rtorrent-{machine}").read_bytes(), source.read_bytes())

    @patch("cross.inspect")
    def test_cross_receipts_reject_stale_commit_or_modified_bytes(self, _inspect):
        directory = self.cross_fixture()
        folder = directory / "cross-arm_64"
        path = folder / "receipt.json"
        saved = json.loads(path.read_text())
        for field in ("commit", "binary_sha256", "sdk", "smoke", "arch", "sources_lock_sha256"):
            self.json(path, dict(saved, **{field: "stale"}))
            with self.subTest(field=field), self.assertRaisesRegex(release.ReleaseError, "evidence mismatch"):
                self.package(cross_dir=directory)
            self.assertFalse(self.output.exists())
        self.json(path, saved)
        (folder / release.cross.binary_name("arm_64")).write_bytes(b"other")
        with self.assertRaisesRegex(release.ReleaseError, "evidence mismatch"):
            self.package(cross_dir=directory)

    def test_missing_matrix_leg_refuses_release(self):
        directory = self.cross_fixture()
        shutil.rmtree(directory / "cross-arm_hf")
        with self.assertRaisesRegex(release.ReleaseError, "cross-target set"):
            self.package(cross_dir=directory)

    def test_wrong_elf_and_soft_float_arm_rejected(self):
        binary = self.root / "wrong-elf"
        binary.write_bytes(b"\x7fELF\x01\x01" + bytes(12) + b"\x28\x00" + bytes(44))
        with self.assertRaisesRegex(SourceError, "hard-float ABI"):
            release.cross.inspect(binary, "arm_hf")
        with self.assertRaisesRegex(SourceError, "wrong ELF"):
            release.cross.inspect(binary, "arm_64")

    def test_missing_source_stops_before_output(self):
        build, _ = artifacts.build_source_archives(self.project)
        (self.export / "evidence/sources" / next(iter(build))).unlink()
        artifacts.write_manifest(self.export)
        with self.assertRaisesRegex(release.ReleaseError, "missing or changed build source archive"):
            self.package()
        self.assertFalse(self.output.exists())

    def test_cli_must_equal_tested_source_archive(self):
        with tarfile.open(self.export / "project-source.tar", "w") as archive:
            release.add_bytes(archive, "scripts/cli.py", b"substituted source")
            release.add_bytes(archive, "scripts/session.py", (self.project / "scripts/session.py").read_bytes())
        artifacts.write_manifest(self.export)
        with self.assertRaisesRegex(release.ReleaseError, "CLI differs from tested project source"):
            self.package()
        self.assertFalse(self.output.exists())

    def test_substituted_export_stops_before_output(self):
        (self.export / artifacts.BINARY).write_bytes(b"substitute")
        with self.assertRaisesRegex(SourceError, "content mismatch"):
            self.package()
        self.assertFalse(self.output.exists())

    def test_live_package_requires_clean_hosted_source_identity(self):
        self.json(self.export / "project.json", dict(commit=self.plan["commit"], clean=False,
                  source_archive_sha256=digest(self.export / "project-source.tar")))
        artifacts.write_manifest(self.export)
        with self.assertRaisesRegex(release.ReleaseError, "clean tested hosted"):
            release.package(self.project, self.export, self.plan,
                            self.output, dict(run_id=123), rehearsal=False)

    def test_live_package_accepts_exact_clean_hosted_source_identity(self):
        self.live_evidence()
        result=self.live_package()
        self.assertFalse(result["rehearsal"])
        self.assertEqual(release.publish(self.api,self.output,self.plan,allow_rehearsal=True)["status"],"published")

    def test_empty_checks_and_false_binary_summary_cannot_publish(self):
        self.live_evidence()
        summary=json.loads((self.export/"summary.json").read_text())
        summary.update(checks=[],binary_sha256="0"*64)
        self.json(self.export/"summary.json",summary)
        self.json(self.export/"checks.json",[])
        artifacts.write_manifest(self.export)
        with self.assertRaises(release.ReleaseError):
            self.live_package()
        self.assertFalse(self.output.exists())
        self.assertEqual(self.api.state["events"],[])

    def test_each_required_warm_check_must_exist(self):
        self.live_evidence()
        original=json.loads((self.export/"summary.json").read_text())
        for name in ("build.log","engine.log","terminal.log","offline.log","restored-terminal.log","cli-build.log","session.log","cli.log"):
            with self.subTest(missing=name):
                changed=copy.deepcopy(original)
                changed["checks"]=[c for c in changed["checks"] if Path(c["log"]).name!=name]
                self.json(self.export/"summary.json",changed)
                self.json(self.export/"checks.json",changed["checks"])
                artifacts.write_manifest(self.export)
                with self.assertRaises(release.ReleaseError):
                    self.live_package()
                self.assertFalse(self.output.exists())

    def test_summary_binary_sha_must_match_tested_binary(self):
        self.live_evidence()
        summary=json.loads((self.export/"summary.json").read_text())
        summary["binary_sha256"]="0"*64
        self.json(self.export/"summary.json",summary)
        artifacts.write_manifest(self.export)
        with self.assertRaisesRegex(release.ReleaseError,"summary binary SHA"):
            self.live_package()

    def test_failed_or_wrong_command_cannot_claim_successful_engine_check(self):
        self.live_evidence()
        original=json.loads((self.export/"summary.json").read_text())
        for field,value in (("exit",1),("command",["true"])):
            with self.subTest(field=field):
                changed=copy.deepcopy(original)
                next(c for c in changed["checks"] if Path(c["log"]).name=="engine.log")[field]=value
                self.json(self.export/"summary.json",changed)
                self.json(self.export/"checks.json",changed["checks"])
                artifacts.write_manifest(self.export)
                with self.assertRaises(release.ReleaseError):
                    self.live_package()
                self.assertFalse(self.output.exists())

    def test_summary_and_checks_json_must_agree(self):
        self.live_evidence()
        self.json(self.export/"checks.json",[])
        artifacts.write_manifest(self.export)
        with self.assertRaises(release.ReleaseError):
            self.live_package()

    def test_exported_log_must_match_command_record_digest(self):
        self.live_evidence()
        (self.export/"logs/engine.log").write_text("replacement log\n")
        artifacts.write_manifest(self.export)
        with self.assertRaises(release.ReleaseError):
            self.live_package()

    def test_empty_success_log_cannot_claim_executed_engine_suite(self):
        self.live_evidence()
        (self.export/"logs/engine.log").write_text("")
        summary=json.loads((self.export/"summary.json").read_text())
        next(c for c in summary["checks"] if Path(c["log"]).name=="engine.log")["sha256"]=digest(self.export/"logs/engine.log")
        self.json(self.export/"summary.json",summary)
        self.json(self.export/"checks.json",summary["checks"])
        artifacts.write_manifest(self.export)
        with self.assertRaises(release.ReleaseError):
            self.live_package()

    def test_internally_consistent_foreign_source_archive_is_rejected(self):
        self.live_evidence()
        with tarfile.open(self.export/"project-source.tar","w") as bundle:
            release.add_bytes(bundle,"foreign/source",b"unrelated to tested Git commit")
        self.json(self.export/"project.json",dict(commit=self.plan["commit"],clean=True,
                  source_archive_sha256=digest(self.export/"project-source.tar")))
        artifacts.write_manifest(self.export)
        with self.assertRaises(release.ReleaseError):
            self.live_package()

    def test_actual_dirty_checkout_cannot_claim_clean_commit(self):
        self.live_evidence()
        (self.project/"install.sh").write_text("modified after commit\n")
        with self.assertRaises(release.ReleaseError):
            self.live_package()

    def test_rehearsal_cannot_use_production_publisher(self):
        self.package()
        with self.assertRaisesRegex(release.ReleaseError, "rehearsal"):
            release.publish(self.api, self.output, self.plan)
        self.assertEqual(self.api.state["events"], [])

    def test_interrupted_upload_resumes_matching_draft_then_idempotent(self):
        self.package()
        interrupted = LocalReleaseAPI(self.api.root, interrupt_after=1)
        with self.assertRaisesRegex(OSError, "interrupted upload"):
            self.publish(interrupted)
        self.assertTrue(interrupted.find("v0.1.0")["draft"])
        self.assertIsNone(interrupted.tag("v0.1.0"))
        resumed = LocalReleaseAPI(self.api.root)
        self.assertEqual(self.publish(resumed)["status"], "published")
        self.assertEqual(resumed.tag("v0.1.0"), self.plan["commit"])
        self.assertEqual(len(resumed.find("v0.1.0")["assets"]), 1)
        events = resumed.state["events"][:]
        self.assertEqual(self.publish(resumed)["status"], "already-published")
        self.assertEqual(resumed.state["events"], events)

    def test_empty_starter_recovered_only_in_matching_draft(self):
        self.package()
        interrupted = LocalReleaseAPI(self.api.root, interrupt_after=1, starter=True)
        with self.assertRaises(OSError):
            self.publish(interrupted)
        resumed = LocalReleaseAPI(self.api.root)
        self.assertEqual(self.publish(resumed)["status"], "published")
        self.assertIn("remove-empty-starter", resumed.state["events"])

    def test_lost_publish_response_recovers_without_second_publication(self):
        self.package()
        class LostResponse(LocalReleaseAPI):
            def publish(self, item):
                super().publish(item)
                raise OSError("lost publish response")
        interrupted=LostResponse(self.api.root)
        with self.assertRaisesRegex(OSError,"lost publish"):
            self.publish(interrupted)
        resumed=LocalReleaseAPI(self.api.root)
        self.assertEqual(self.publish(resumed)["status"],"already-published")
        self.assertEqual(resumed.state["events"].count("publish"),1)

    def test_download_verification_failure_never_publishes(self):
        self.package()
        class CorruptDownload(LocalReleaseAPI):
            def download(self, item, path):
                super().download(item,path)
                path.write_bytes(b"corrupt download")
        remote=CorruptDownload(self.api.root)
        with self.assertRaisesRegex(release.ReleaseError,"verification failed"):
            self.publish(remote)
        self.assertTrue(remote.find("v0.1.0")["draft"])
        self.assertIsNone(remote.tag("v0.1.0"))
        self.assertNotIn("publish",remote.state["events"])

    def test_conflicting_tag_does_not_mutate_remote(self):
        self.package()
        self.api.state["tags"]["v0.1.0"] = "b"*40
        with self.assertRaisesRegex(release.ReleaseError, "tag conflicts"):
            self.publish()
        self.assertEqual(self.api.state["events"], [])

    def test_conflicting_draft_manifest_does_not_overwrite(self):
        self.package()
        self.api.create("v0.1.0", self.plan["commit"], "other manifest")
        events = self.api.state["events"][:]
        with self.assertRaisesRegex(release.ReleaseError, "existing release conflicts"):
            self.publish()
        self.assertEqual(self.api.state["events"], events)

    def test_conflicting_existing_asset_preserved(self):
        self.package()
        interrupted = LocalReleaseAPI(self.api.root, interrupt_after=1)
        with self.assertRaises(OSError):
            self.publish(interrupted)
        name = interrupted.find("v0.1.0")["assets"][0]["name"]
        (self.api.root / name).write_bytes(b"conflict")
        resumed = LocalReleaseAPI(self.api.root)
        events = resumed.state["events"][:]
        with self.assertRaisesRegex(release.ReleaseError, "content conflicts"):
            self.publish(resumed)
        self.assertEqual((self.api.root / name).read_bytes(), b"conflict")
        self.assertEqual(resumed.state["events"], events)

    def test_published_incomplete_release_not_repaired(self):
        self.package()
        self.publish()
        self.api.find("v0.1.0")["assets"].pop()
        events = self.api.state["events"][:]
        with self.assertRaisesRegex(release.ReleaseError, "published release is incomplete"):
            self.publish()
        self.assertEqual(self.api.state["events"], events)

    def test_untrusted_or_noop_plan_cannot_touch_remote(self):
        self.package()
        for plan in (dict(self.plan, eligible=False), dict(self.plan, eligible="false"), dict(self.plan, version="")):
            with self.assertRaisesRegex(release.ReleaseError, "ineligible"):
                self.publish(plan=plan)
        self.assertEqual(self.api.state["events"], [])

    def test_extra_local_file_and_missing_asset_rejected(self):
        self.package()
        (self.output / "extra").write_text("no")
        with self.assertRaisesRegex(release.ReleaseError, "file set"):
            self.publish()
        (self.output / "extra").unlink()
        (self.output / "install.sh").unlink()
        with self.assertRaisesRegex(release.ReleaseError, "file set"):
            self.publish()

    def test_manifest_cannot_omit_required_source_bundle(self):
        self.package()
        path=self.output/"release-manifest.json"
        manifest=json.loads(path.read_text())
        manifest["assets"].pop("planb-torrent-v0.1.0-source.tar")
        self.json(path,manifest)
        with self.assertRaisesRegex(release.ReleaseError,"required release assets"):
            self.publish()

    def test_extra_remote_asset_rejected(self):
        self.package()
        self.publish()
        self.api.find("v0.1.0")["assets"].append(dict(name="extra", id=100))
        with self.assertRaisesRegex(release.ReleaseError, "unexpected"):
            self.publish()

    def test_publication_requires_destination_authority_and_current_review(self):
        event = dict(repository=dict(full_name="fixture/planb", default_branch="main", fork=False),
                     deleted=False, ref="refs/heads/main", after=self.plan["commit"])
        env=dict(GITHUB_EVENT_NAME="push", GITHUB_REPOSITORY="fixture/planb", GITHUB_REF="refs/heads/main", GITHUB_SHA=self.plan["commit"])
        with self.assertRaisesRegex(release.ReleaseError, "disabled"):
            release.publication_guard(self.project, self.plan, event, env)
        self.json(self.project / "release-config.json", dict(repository="fixture/planb", default_branch="main", publication_enabled=True))
        with self.assertRaisesRegex(release.ReleaseError, "review incomplete"):
            release.publication_guard(self.project, self.plan, event, env)
        self.json(self.project / "redistribution-review.json", dict(approved=True, review="fixture-only review", binding={}))
        with self.assertRaisesRegex(release.ReleaseError, "different inputs"):
            release.publication_guard(self.project, self.plan, event, env)

    def test_owner_authorization_requires_bound_destination_and_inputs(self):
        config = dict(repository="fixture/planb", default_branch="main", publication_enabled=True)
        self.json(self.project / "release-config.json", config)
        approval = dict(authorized_by="Fixture", repository="fixture/planb",
                        branch="main", binding=release.binding(self.project))
        path = self.project / "redistribution-review.json"
        self.json(path, dict(approved=False, owner_authorization=approval))
        self.assertTrue(release.publication_authorized(self.project))
        self.assertFalse(release.review_current(self.project))
        for key, value in (("binding", {}), ("authorized_by", ""), ("repository", "foreign/repo"), ("branch", "dev")):
            with self.subTest(key=key):
                self.json(path, dict(approved=False, owner_authorization={**approval, key: value}))
                self.assertFalse(release.publication_authorized(self.project))

    def test_ci_artifact_identity_rejects_stale_sha_run_digest_or_expiry(self):
        class API:
            value = dict(id=7, expired=False, digest="sha256:"+"c"*64, name="tested", workflow_run=dict(head_sha="a"*40,id=123))
            def call(self, *_):
                return self.value
        api=API()
        self.assertEqual(release.artifact_identity(api, "7", "c"*64, self.plan, dict(GITHUB_RUN_ID="123"))["id"], 7)
        for field,value in (("id",8),("expired",True),("digest","sha256:"+"d"*64),("workflow_run",dict(head_sha="b"*40,id=123)),("workflow_run",dict(head_sha="a"*40,id=124))):
            api.value=copy.deepcopy(API.value)
            api.value[field]=value
            with self.assertRaisesRegex(release.ReleaseError, "tested commit/run/digest"):
                release.artifact_identity(api, "7", "c"*64, self.plan, dict(GITHUB_RUN_ID="123"))

    def test_confirmed_destination_and_bound_review_can_pass_guard(self):
        self.json(self.project/"release-config.json",dict(repository="fixture/planb",default_branch="main",publication_enabled=True))
        self.json(self.project/"redistribution-review.json",dict(approved=True,review="fixture-only grants review",binding=release.binding(self.project)))
        for args in (("init","-q","-b","main"),("config","user.name","Fixture"),("config","user.email","fixture@example.invalid"),("add","."),("commit","-q","-m","chore: fixture")):
            subprocess.run(["git","-C",str(self.project),*args],check=True)
        sha=subprocess.check_output(["git","-C",str(self.project),"rev-parse","HEAD"],text=True).strip()
        plan=dict(self.plan,commit=sha)
        event=dict(repository=dict(full_name="fixture/planb",default_branch="main",fork=False),deleted=False,ref="refs/heads/main",after=sha)
        env=dict(GITHUB_EVENT_NAME="push",GITHUB_REPOSITORY="fixture/planb",GITHUB_REF="refs/heads/main",GITHUB_SHA=sha)
        release.publication_guard(self.project,plan,event,env)

    def test_signed_asset_redirect_drops_token_and_rejects_other_hosts(self):
        api=release.GitHubAPI("fixture/planb","fixture-secret")
        requests=[]
        def signed(request,timeout):
            requests.append(request)
            if len(requests)==1:
                raise HTTPError(request.full_url,302,"redirect",{"Location":"https://release-assets.githubusercontent.com/fixture"},None)
            return io.BytesIO(b"fixture bytes")
        api.open=signed
        api.download(dict(id=1),self.root/"download")
        self.assertEqual(requests[0].headers["Accept"], "application/octet-stream")
        self.assertIn("Authorization",requests[0].headers)
        self.assertNotIn("Authorization",requests[1].headers)
        def unsafe(request,timeout):
            raise HTTPError(request.full_url,302,"redirect",{"Location":"https://attacker.example/asset"},None)
        api.open=unsafe
        with self.assertRaisesRegex(release.ReleaseError,"unsafe"):
            api.download(dict(id=1),self.root/"unsafe")

    def test_actions_artifact_requests_json_before_signed_zip_redirect(self):
        api = release.GitHubAPI("fixture/planb", "fixture-secret")
        requests = []
        def signed(request, timeout):
            requests.append(request)
            if len(requests) == 1:
                if request.headers["Accept"] != "application/vnd.github+json":
                    raise HTTPError(request.full_url, 415, "unsupported media type", {}, None)
                url = "https://results.blob.core.windows.net/fixture"
                raise HTTPError(request.full_url, 302, "redirect", {"Location": url}, None)
            return io.BytesIO(b"zip bytes")
        api.open = signed
        destination = self.root / "artifact.zip"
        api.download_artifact(7, destination)
        self.assertEqual(destination.read_bytes(), b"zip bytes")
        self.assertNotIn("Authorization", requests[1].headers)

    def test_artifact_zip_digest_and_all_downloaded_files_are_bound(self):
        archive=self.root/"artifact.zip"
        target=self.root/"downloaded"
        target.mkdir()
        (target/"file").write_bytes(b"tested artifact bytes")
        with zipfile.ZipFile(archive,"w") as bundle:
            bundle.write(target/"file","file")
        class API:
            def download_artifact(self, artifact_id, destination):
                shutil.copyfile(archive,destination)
        api=API()
        checksum=digest(archive)
        release.verify_downloaded_artifact(api,"7",checksum,target)
        with self.assertRaisesRegex(release.ReleaseError,"archive digest"):
            release.verify_downloaded_artifact(api,"7","0"*64,target)
        (target/"file").write_bytes(b"substitution with changed internal manifest")
        with self.assertRaisesRegex(release.ReleaseError,"files differ"):
            release.verify_downloaded_artifact(api,"7",checksum,target)

    def test_artifact_zip_unsafe_paths_refused(self):
        archive=self.root/"artifact.zip"
        target=self.root/"downloaded"
        target.mkdir()
        with zipfile.ZipFile(archive,"w") as bundle:
            bundle.writestr("../escape",b"no")
        class API:
            def download_artifact(self, artifact_id, destination):
                shutil.copyfile(archive,destination)
        with self.assertRaisesRegex(release.ReleaseError,"unsafe"):
            release.verify_downloaded_artifact(API(),"7",digest(archive),target)

    def test_production_cli_disabled_before_api_access(self):
        # A fixture repository never matches the actual configured destination.
        event=self.root/"event.json"
        self.json(event, dict(repository=dict(full_name="attacker/never-production",fork=True)))
        plan=self.root/"plan.json"
        self.json(plan,self.plan)
        result=subprocess.run([sys.executable,str(PROJECT/"scripts/release_assets.py"),"publish",
            "--package",str(self.output),"--plan",str(plan),"--artifact-id","1","--artifact-digest","c"*64],
            env=dict(os.environ,GITHUB_EVENT_PATH=str(event),GITHUB_EVENT_NAME="pull_request",GH_TOKEN="fixture-token"),
            capture_output=True,text=True,timeout=10)
        self.assertNotEqual(result.returncode,0)
        self.assertIn("publication disabled or destination/event untrusted",result.stderr)


if __name__ == "__main__":
    unittest.main()
