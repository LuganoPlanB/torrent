"""Exercise the runtime path checker against real ELF loadable data."""
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location("check_terminal", SCRIPTS / "check-terminal.py")
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)


class TLSPathContracts(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.sdk_base = base = '/home/runner/work/musl/musl/dyne/x86_64-linux-musl/etc/ssl'
        self.paths = [f'OPENSSLDIR: "{base}"', base, base + '/cert.pem', base + '/certs',
                      base + '/private', base + '/ct_log_list.cnf', '/etc/ssl/cert.pem']

    def inspect(self, paths):
        literal = '"' + '\\0'.join(path.replace('"', '\\"') for path in paths) + '"'
        binary = self.root / "fixture"
        subprocess.run(['gcc', '-x', 'c', '-', '-o', str(binary)],
                       input='const char paths[] = ' + literal + '; int main(void) { return paths[0]; }\n',
                       text=True, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        checker.inspect_tls_paths(binary, self.root / 'paths.txt')

    def test_pinned_sdk_defaults_in_elf_data_pass(self):
        self.inspect(self.paths)

    def test_packed_application_bundle_path_passes(self):
        self.inspect(self.paths[:-1] + ['Error one/etc/ssl/cert.peError two'])

    def test_packed_staged_bundle_path_is_rejected(self):
        with self.assertRaisesRegex(checker.SourceError, 'TLS runtime paths differ'):
            self.inspect(self.paths[:-1] + ['Error one/stage/etc/ssl/cert.peError two'])

    def test_staged_defaults_fail_even_with_portable_curl_bundle(self):
        staged = [path.replace(self.sdk_base, str(self.root / 'stage/etc/ssl')) for path in self.paths]
        with self.assertRaisesRegex(checker.SourceError, 'TLS runtime paths differ'):
            self.inspect(staged + ['/etc/ssl/cert.pem'])

    def test_shared_openssl_config_location_rejected(self):
        shared = [path.replace(self.sdk_base, '/etc/ssl') for path in self.paths]
        with self.assertRaisesRegex(checker.SourceError, 'TLS runtime paths differ'):
            self.inspect(shared)

    def test_additional_staged_runtime_path_rejected(self):
        with self.assertRaisesRegex(checker.SourceError, 'TLS runtime paths differ'):
            self.inspect(self.paths + [str(self.root / 'stage/etc/ssl/private')])
