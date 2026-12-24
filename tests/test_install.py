"""Offline installer contract; curl transports fixture bytes and logs requests."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


PROJECT = Path(__file__).resolve().parents[1]
ARTIFACT = "planb-torrent-linux-x86_64"
ORIGIN = "https://github.com/fixture-owner/fixture-project"


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="installer-contract-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.tools = self.root / "tools"
        self.tools.mkdir()
        self.downloads = self.root / "private downloads"
        self.downloads.mkdir()
        self.payload = self.root / "binary"
        self.payload.write_bytes(b"fixture executable bytes\n")
        self.sidecar = self.root / "sidecar"
        self.sidecar.write_text(hashlib.sha256(self.payload.read_bytes()).hexdigest() + f"  {ARTIFACT}\n")
        self.log = self.root / "requests.jsonl"
        self.installer = self.root / "install.sh"
        self.installer.write_text((PROJECT / "install.sh").read_text().replace(
            "PROJECT_REPOSITORY=''", "PROJECT_REPOSITORY='fixture-owner/fixture-project'", 1))
        self.env = os.environ | {
            "PATH": str(self.tools) + os.pathsep + os.environ["PATH"],
            "TMPDIR": str(self.downloads), "FIXTURE_ROOT": str(self.root),
            "FIXTURE_LATEST": ORIGIN + "/releases/tag/v0.2.0",
            "FIXTURE_OS": "Linux", "FIXTURE_MACHINE": "x86_64",
        }
        self.home = self.root / "isolated home"
        self.home.mkdir()
        self.env['HOME'] = str(self.home)
        self.profiles = [self.home / name for name in ('.profile', '.bashrc', '.zshrc')]
        for profile in self.profiles:
            profile.write_bytes(b'original shell profile\n')
        self.write_tool("uname", """import os, sys
print(os.environ['FIXTURE_OS' if sys.argv[1] == '-s' else 'FIXTURE_MACHINE'])
""")
        self.write_tool("curl", """import json, os, pathlib, shutil, signal, stat, sys
root = pathlib.Path(os.environ['FIXTURE_ROOT'])
args = sys.argv[1:]
if args[0] != '--disable':
    sys.exit(92)
if '--version' in args:
    if os.environ.get('FIXTURE_CURL_VERSION_FAIL'):
        sys.exit(1)
    print(os.environ.get('FIXTURE_CURL_VERSION_OUTPUT', 'curl 8.4.0 (fixture) libcurl/8.4.0'))
    sys.exit(0)
url = args[-1]
with (root / 'requests.jsonl').open('a') as log:
    log.write(json.dumps(args) + '\\n')
if os.environ.get('FIXTURE_HTTP_FAIL') in ('all', url.rsplit('/', 1)[-1]):
    sys.exit(22)
if '--head' in args:
    print(os.environ.get('FIXTURE_HEAD_STATUS', '200') + ' ' + os.environ['FIXTURE_LATEST'], end='')
else:
    output = pathlib.Path(args[args.index('--output') + 1])
    if stat.S_IMODE(output.parent.stat().st_mode) != 0o700:
        sys.exit(90)
    kind = 'INSTALLER' if url.endswith('/install.sh') else 'SIDECAR' if url.endswith('.sha256') else 'BINARY'
    source = root / ('install.sh' if kind == 'INSTALLER' else 'sidecar' if kind == 'SIDECAR' else 'binary')
    shutil.copyfile(source, output)
    if stat.S_IMODE(output.stat().st_mode) != 0o600:
        sys.exit(91)
    if os.environ.get('FIXTURE_INTERRUPT'):
        os.kill(os.getppid(), signal.SIGTERM)
    if os.environ.get('FIXTURE_PARTIAL_FAIL'):
        sys.exit(18)
    status_key = 'FIXTURE_' + kind + '_STATUS'
    print(os.environ.get(status_key, '200'), end='')
""")
        self.prefix = self.root / "existing install"
        (self.prefix / "bin").mkdir(parents=True)
        self.previous = self.prefix / "bin/planb-torrent"
        self.previous.write_bytes(b"previous version\n")
        self.env["PREFIX"] = str(self.prefix)
        self.upstream = self.prefix / 'bin/rtorrent'
        self.upstream.write_bytes(b'original rtorrent command\n')

    def write_tool(self, name, source):
        path = self.tools / name
        path.write_text(f"#!{shutil.which('python3')}\n" + source)
        path.chmod(0o755)

    def run_installer(self, *args, script=None):
        previous = self.previous.read_bytes()
        result = subprocess.run(["sh", str(script or self.installer), *args], env=self.env,
                                cwd=self.root, capture_output=True, text=True, timeout=15)
        self.assertEqual(list(self.downloads.iterdir()), [], "download staging leaked")
        self.assertEqual(list((self.prefix / 'bin').glob('.planb-torrent.*')), [], 'installation staging leaked')
        if result.returncode or args == ('--help',):
            self.assertEqual(self.previous.read_bytes(), previous)
        self.assert_preserved_user_files()
        return result

    def assert_preserved_user_files(self):
        self.assertEqual(self.upstream.read_bytes(), b'original rtorrent command\n')
        for profile in self.profiles:
            self.assertEqual(profile.read_bytes(), b'original shell profile\n')

    def requests(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def reject(self, args, message):
        result = self.run_installer(*args)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn(message, result.stderr)

    def test_pinned_release_uses_exact_tag_and_secure_bounded_requests(self):
        result = self.run_installer("v0.1.0")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Installed", result.stdout)
        self.assertEqual(self.previous.read_bytes(), self.payload.read_bytes())
        self.assertEqual(self.previous.stat().st_mode & 0o777, 0o755)
        requests = self.requests()
        self.assertEqual([args[-1] for args in requests], [
            f"{ORIGIN}/releases/download/v0.1.0/{ARTIFACT}",
            f"{ORIGIN}/releases/download/v0.1.0/{ARTIFACT}.sha256"])
        for args in requests:
            self.assertEqual(args[0], "--disable", "curl must ignore user configuration")
            for flag in ("--fail", "--location", "--connect-timeout", "--max-time", "--max-filesize"):
                self.assertIn(flag, args)
            self.assertEqual(args[args.index("--proto") + 1], "=https")
            self.assertEqual(args[args.index("--proto-redir") + 1], "=https")

    def test_latest_resolved_once_then_assets_share_selected_version(self):
        result = self.run_installer()
        self.assertEqual(result.returncode, 0, result.stderr)
        urls = [args[-1] for args in self.requests()]
        self.assertEqual(urls, [f"{ORIGIN}/releases/latest",
                               f"{ORIGIN}/releases/download/v0.2.0/{ARTIFACT}",
                               f"{ORIGIN}/releases/download/v0.2.0/{ARTIFACT}.sha256"])

    def test_malformed_versions_fail_before_network(self):
        for version in ("", "0.1.0", "v01.0.0", "v0.01.0", "v0.1.00", "v0.1", "v1.0.0-rc.1",
                        "v1.0.0/../latest", "v1.0.0\nv2.0.0", "--version"):
            with self.subTest(version=version):
                self.reject([version], "version must")
        self.assertEqual(self.requests(), [])

    def test_extra_arguments_rejected(self):
        self.reject(["v0.1.0", "other"], "at most one")
        self.assertEqual(self.requests(), [])

    def test_unsupported_targets_fail_before_network(self):
        for host_os, machine in (("Darwin", "x86_64"), ("Linux", "armv6l"), ("Linux", "i686")):
            with self.subTest(target=(host_os, machine)):
                self.env.update(FIXTURE_OS=host_os, FIXTURE_MACHINE=machine)
                self.reject(["v0.1.0"], "unsupported target")
        self.assertEqual(self.requests(), [])

    def test_cross_targets_select_matching_binary_and_sidecar(self):
        for machine, arch in (("aarch64", "arm_64"), ("arm64", "arm_64"),
                              ("armv7l", "arm_hf"), ("armv8l", "arm_hf"), ("riscv64", "riscv_64")):
            with self.subTest(machine=machine):
                self.env["FIXTURE_MACHINE"] = machine
                name = "planb-torrent-linux-" + arch
                self.sidecar.write_text(hashlib.sha256(self.payload.read_bytes()).hexdigest() + f"  {name}\n")
                result = self.run_installer("v0.1.0")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual([args[-1].split("/")[-1] for args in self.requests()[-2:]],
                                 [name, name + ".sha256"])

    def test_amd64_alias_selects_x86_64(self):
        self.env["FIXTURE_MACHINE"] = "amd64"
        self.assertEqual(self.run_installer("v0.1.0").returncode, 0)

    def test_old_or_malformed_curl_versions_fail_before_network(self):
        for version in ("curl 7.88.1", "curl 8.3.9", "curl 8.4", "curl 8.4.0-DEV",
                        "curl unknown", "curl 9.0.0junk", "notcurl 9.0.0", "", "bad\ncurl 9.0.0"):
            with self.subTest(version=version):
                self.env['FIXTURE_CURL_VERSION_OUTPUT'] = version
                self.reject(["v0.1.0"], "curl 8.4.0 or newer")
        self.assertEqual(self.requests(), [])

    def test_curl_version_probe_failure_fails_before_network(self):
        self.env['FIXTURE_CURL_VERSION_FAIL'] = '1'
        self.reject(["v0.1.0"], "cannot identify curl version")
        self.assertEqual(self.requests(), [])

    def test_supported_curl_versions_pass(self):
        for version in ("8.4.0", "8.4.1", "8.10.0", "9.0.0"):
            with self.subTest(version=version):
                self.env['FIXTURE_CURL_VERSION_OUTPUT'] = f'curl {version} (fixture) libcurl/{version}'
                result = self.run_installer("v0.1.0")
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_final_http_status_must_be_200_for_each_request(self):
        for stage, args, expected_calls in (("HEAD", [], 1), ("BINARY", ["v0.1.0"], 1),
                                            ("SIDECAR", ["v0.1.0"], 2)):
            for status in ("206", "302", "304", "204"):
                with self.subTest(stage=stage, status=status):
                    key = f'FIXTURE_{stage}_STATUS'
                    self.env[key] = status
                    self.reject(args, "expected HTTP 200")
                    self.assertEqual(len(self.requests()), expected_calls)
                    self.log.unlink()
                    del self.env[key]

    def test_backslash_in_temporary_path_does_not_change_digest(self):
        self.downloads = self.root / "private \\ downloads"
        self.downloads.mkdir()
        self.env['TMPDIR'] = str(self.downloads)
        result = self.run_installer("v0.1.0")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_unbound_script_rejects_runtime_origin_overrides(self):
        self.env.update(PROJECT_REPOSITORY="fixture-owner/fixture-project",
                        PLANB_RELEASE_ORIGIN=ORIGIN, GITHUB_REPOSITORY="fixture-owner/fixture-project")
        result = self.run_installer("v0.1.0", script=PROJECT / "install.sh")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unbound", result.stderr)
        self.assertEqual(self.requests(), [])

    def test_invalid_packaging_bindings_fail_closed(self):
        template = (PROJECT / "install.sh").read_text()
        for binding in ("owner/repo/extra", "owner/repo?x", "owner/repo#tag", "../repo", "owner//repo",
                        "owner-/repo", "own--er/repo"):
            with self.subTest(binding=binding):
                self.installer.write_text(template.replace("PROJECT_REPOSITORY=''",
                                                         f"PROJECT_REPOSITORY='{binding}'", 1))
                self.reject(["v0.1.0"], "unbound or invalid")
        self.assertEqual(self.requests(), [])

    def test_latest_must_resolve_to_bound_repository_and_valid_tag(self):
        for latest in ("https://example.invalid/releases/tag/v0.1.0",
                       ORIGIN + "/releases/tag/v01.0.0", ORIGIN + "/releases/latest",
                       ORIGIN + "/releases/tag/v0.1.0?download=1"):
            with self.subTest(latest=latest):
                self.env["FIXTURE_LATEST"] = latest
                self.reject([], "latest release")
                self.assertEqual(len(self.requests()), 1)
                self.log.unlink()

    def test_http_failure_at_each_request_cleans_staging(self):
        for failure, args in (("all", []), (ARTIFACT, ["v0.1.0"]), (ARTIFACT + ".sha256", ["v0.1.0"])):
            with self.subTest(failure=failure):
                self.env["FIXTURE_HTTP_FAIL"] = failure
                self.reject(args, "failed")

    def test_partial_download_failure_cleans_staging(self):
        self.env["FIXTURE_PARTIAL_FAIL"] = "1"
        self.reject(["v0.1.0"], "download failed")

    def test_signal_cleans_private_download_staging(self):
        self.env["FIXTURE_INTERRUPT"] = "1"
        result = self.run_installer("v0.1.0")
        self.assertEqual(result.returncode, 143, result.stderr)

    def test_temporary_directory_failure_preserves_previous_install(self):
        self.write_tool("mktemp", "import sys\nsys.exit(1)\n")
        self.reject(["v0.1.0"], "cannot create temporary directory")
        self.assertEqual(self.requests(), [])

    def test_digest_mismatch_rejected(self):
        self.payload.write_bytes(b"tampered bytes")
        self.reject(["v0.1.0"], "digest mismatch")

    def test_sidecar_is_one_record_for_exact_artifact(self):
        digest = hashlib.sha256(self.payload.read_bytes()).hexdigest()
        for value in ("", digest, f"{digest}  {ARTIFACT}", f"{digest}  other\n", f"{digest}  {ARTIFACT}\nextra\n",
                      f"{digest}  {ARTIFACT}\n{digest}  {ARTIFACT}\n", f"{'z' * 64}  {ARTIFACT}\n"):
            with self.subTest(value=value):
                self.sidecar.write_text(value)
                self.reject(["v0.1.0"], "empty download" if not value else "malformed SHA-256")

    def test_oversize_sidecar_rejected_even_with_successful_transport(self):
        self.sidecar.write_bytes(b"x" * 257)
        self.reject(["v0.1.0"], "size limit")

    def test_sidecar_embedded_nuls_and_trailing_bytes_are_rejected(self):
        record = self.sidecar.read_bytes()
        for value in (record[:10] + b'\x00' + record[10:], record[:-1] + b'\x00\n',
                      record + b'\x00', record + b'garbage', record[:-1] + b'\r\n'):
            with self.subTest(value=value):
                self.sidecar.write_bytes(value)
                self.reject(["v0.1.0"], "malformed SHA-256")

    def test_empty_binary_rejected(self):
        self.payload.write_bytes(b"")
        self.reject(["v0.1.0"], "empty download")

    def test_sha256_tool_failure_rejected(self):
        self.write_tool("sha256sum", "import sys\nsys.exit(1)\n")
        self.reject(["v0.1.0"], "calculation failed")

    def test_default_home_prefix_installs_executable(self):
        del self.env['PREFIX']
        result = self.run_installer('v0.1.0')
        self.assertEqual(result.returncode, 0, result.stderr)
        installed = self.home / '.local/bin/planb-torrent'
        self.assertEqual(installed.read_bytes(), self.payload.read_bytes())
        self.assertEqual(installed.stat().st_mode & 0o777, 0o755)
        self.assertIn(str(installed), result.stdout)

    def test_empty_or_relative_prefix_fails_before_download(self):
        for prefix in ('', 'relative', './tools', '~/.local'):
            with self.subTest(prefix=prefix):
                self.env['PREFIX'] = prefix
                self.reject(['v0.1.0'], 'absolute path')
        self.assertEqual(self.requests(), [])

    def test_default_prefix_requires_home_but_absolute_override_does_not(self):
        del self.env['HOME']
        result = self.run_installer('v0.1.0')
        self.assertEqual(result.returncode, 0, result.stderr)
        del self.env['PREFIX']
        self.reject(['v0.1.0'], 'HOME must be set')

    def test_trailing_slashes_and_path_guidance(self):
        self.env['PREFIX'] = str(self.prefix) + '///'
        result = self.run_installer('v0.1.0')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Add this directory to PATH', result.stdout)
        self.env['PATH'] = str(self.prefix / 'bin') + os.pathsep + self.env['PATH']
        result = self.run_installer('v0.1.0')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('Add this directory to PATH', result.stdout)

    def test_repeat_upgrade_replaces_inode_and_preserves_open_previous_file(self):
        with self.previous.open('rb') as previous_reader:
            result = self.run_installer('v0.1.0')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(previous_reader.read(), b'previous version\n')
        first_inode = self.previous.stat().st_ino
        self.payload.write_bytes(b'upgraded executable bytes\n')
        self.sidecar.write_text(hashlib.sha256(self.payload.read_bytes()).hexdigest() + f'  {ARTIFACT}\n')
        result = self.run_installer('v0.2.0')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotEqual(first_inode, self.previous.stat().st_ino)
        self.assertEqual(self.previous.read_bytes(), self.payload.read_bytes())

    def test_rename_receives_complete_executable_in_target_directory(self):
        real_mv = shutil.which('mv')
        self.write_tool('mv', f"""import os, pathlib, sys
source, target = map(pathlib.Path, sys.argv[-2:])
assert source.parent == target.parent
assert source.read_bytes() == pathlib.Path(os.environ['FIXTURE_ROOT'], 'binary').read_bytes()
assert source.stat().st_mode & 0o777 == 0o755
assert target.read_bytes() == b'previous version\\n'
pathlib.Path(os.environ['FIXTURE_ROOT'], 'rename-checked').touch()
os.execv({real_mv!r}, [{real_mv!r}] + sys.argv[1:])
""")
        result = self.run_installer('v0.1.0')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.root / 'rename-checked').exists())

    def test_failed_write_chmod_or_rename_preserves_previous_and_cleans_staging(self):
        for command, message, source in (
            ('cat', 'cannot write', "import sys\nsys.stdout.write('partial bytes')\nsys.exit(1)\n"),
            ('chmod', 'cannot make', 'import sys\nsys.exit(1)\n'),
            ('mv', 'cannot replace', 'import sys\nsys.exit(1)\n'),
        ):
            with self.subTest(command=command):
                self.write_tool(command, source)
                self.reject(['v0.1.0'], message)
                (self.tools / command).unlink()

    def test_destination_directory_and_unwritable_parent_fail_cleanly(self):
        other = self.root / 'other prefix'
        (other / 'bin/planb-torrent').mkdir(parents=True)
        self.env['PREFIX'] = str(other)
        self.reject(['v0.1.0'], 'target is a directory')
        self.assertEqual(list((other / 'bin').iterdir()), [other / 'bin/planb-torrent'])
        self.env['PREFIX'] = str(self.payload / 'cannot exist')
        self.reject(['v0.1.0'], 'cannot create PREFIX/bin')

    def test_installation_staging_creation_failure_cleans_downloads(self):
        real_mktemp = shutil.which('mktemp')
        self.write_tool('mktemp', f"""import os, sys
if '-d' not in sys.argv:
    sys.exit(1)
os.execv({real_mktemp!r}, [{real_mktemp!r}] + sys.argv[1:])
""")
        self.reject(['v0.1.0'], 'cannot create installation staging file')

    def test_signal_during_staging_cleans_both_temporary_locations(self):
        self.write_tool('cat', """import os, signal, sys
sys.stdout.write('partial bytes')
sys.stdout.flush()
os.kill(os.getppid(), signal.SIGTERM)
""")
        result = self.run_installer('v0.1.0')
        self.assertEqual(result.returncode, 143, result.stderr)

    def documented_commands(self):
        text = (PROJECT / 'docs/installer.md').read_text()
        commands = [block.split('```', 1)[0].strip() for block in text.split('```sh\n')[1:]]
        self.assertEqual(len(commands), 2)
        return commands

    def run_documented_command(self, command):
        self.env['INSTALLER_URL'] = ORIGIN + '/releases/download/v0.1.0/install.sh'
        result = subprocess.run(['sh', '-c', command], env=self.env, cwd=self.root,
                                text=True, capture_output=True, timeout=15)
        self.assertEqual(list(self.downloads.iterdir()), [])
        self.assert_preserved_user_files()
        return result

    def test_documented_default_and_space_prefix_one_liners(self):
        del self.env['PREFIX']
        for command, relative in zip(self.documented_commands(), ('.local', 'my tools')):
            with self.subTest(prefix=relative):
                result = self.run_documented_command(command)
                self.assertEqual(result.returncode, 0, result.stderr)
                installed = self.home / relative / 'bin/planb-torrent'
                self.assertEqual(installed.read_bytes(), self.payload.read_bytes())
                self.assertEqual(installed.stat().st_mode & 0o777, 0o755)

    def test_documented_command_never_executes_failed_script_download(self):
        self.installer.write_text('touch must-not-execute\n')
        self.env['FIXTURE_PARTIAL_FAIL'] = '1'
        result = self.run_documented_command(self.documented_commands()[0])
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.root / 'must-not-execute').exists())
        self.assertEqual(self.previous.read_bytes(), b'previous version\n')

    def test_documented_command_requires_http_200_before_execution(self):
        self.installer.write_text('touch must-not-execute\n')
        self.env['FIXTURE_INSTALLER_STATUS'] = '302'
        result = self.run_documented_command(self.documented_commands()[0])
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.root / 'must-not-execute').exists())

    @unittest.skipUnless(os.environ.get('PLANB_TEST_BINARY'), 'set PLANB_TEST_BINARY for real static binary installation')
    def test_real_verified_l2_binary_launches_by_name_in_isolated_home(self):
        binary = Path(os.environ['PLANB_TEST_BINARY'])
        digest = hashlib.sha256(binary.read_bytes()).hexdigest()
        self.assertEqual(digest, os.environ['PLANB_TEST_BINARY_SHA256'])
        shutil.copyfile(binary, self.payload)
        self.sidecar.write_text(digest + f'  {ARTIFACT}\n')
        result = self.run_installer('v0.1.0')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(hashlib.sha256(self.previous.read_bytes()).hexdigest(), digest)
        launch_env = self.env | {'PATH': str(self.prefix / 'bin') + os.pathsep + self.env['PATH']}
        launch = subprocess.run(['planb-torrent', '-h'], env=launch_env, cwd=self.home,
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(launch.returncode, 0, launch.stderr)
        self.assertIn("Rakshasa's BitTorrent client version 0.16.31.", launch.stdout)
        self.assertIn('Usage: rtorrent [OPTIONS]', launch.stdout)
        self.assert_preserved_user_files()

    def test_help_requires_no_binding_or_network(self):
        result = self.run_installer("--help", script=PROJECT / "install.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Usage:", result.stdout)
        self.assertEqual(self.requests(), [])


if __name__ == "__main__":
    unittest.main()
