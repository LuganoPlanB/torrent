# Installer fixture and previous release contract

The repository keeps this installer for development and fixture testing.
Current GitHub releases publish only the four `rtorrent-<target-machine>`
binaries. See the [README](../README.md) for manual installation.

`install.sh` selects and verifies the matching Linux release download, then installs
it as `$PREFIX/bin/planb-torrent`. `PREFIX` defaults to `$HOME/.local`. An override
must be a nonempty absolute path; spaces are supported. No root access is needed
when the selected prefix is writable by the current user.

The checked-in installer is an unbound template and fails before network access. Release packaging must replace
the literal `PROJECT_REPOSITORY=''` with the confirmed GitHub `owner/repository`
and validate the resulting installer. There is no runtime origin override.
Offline tests bind copies to a fixture repository and replace curl with a local
transport; that fixture identity is not a production destination.

## Shell usage

Set `INSTALLER_URL` to the confirmed destination-bound installer download URL
when one exists. It is intentionally unspecified here until the production
destination is known. This variable controls only the initial script download;
the downloaded installer itself has a fixed packaging-time repository binding.
Do not use the unbound development script for a production install.

With the prerequisites below available, this one-liner downloads into a private
directory, requires curl success and final HTTP 200, then invokes a child shell:

```sh
( umask 077 && installer_dir=$(mktemp -d) && trap 'rm -rf "$installer_dir"' 0 && status=$(curl --disable --fail --silent --show-error --location --proto '=https' --proto-redir '=https' --max-redirs 5 --connect-timeout 10 --max-time 120 --max-filesize 262144 --output "$installer_dir/install.sh" --write-out '%{http_code}' "${INSTALLER_URL:?Set the confirmed installer URL}") && [ "$status" = 200 ] && sh "$installer_dir/install.sh" )
```

For an absolute prefix containing spaces and a pinned version:

```sh
( umask 077 && installer_dir=$(mktemp -d) && trap 'rm -rf "$installer_dir"' 0 && status=$(curl --disable --fail --silent --show-error --location --proto '=https' --proto-redir '=https' --max-redirs 5 --connect-timeout 10 --max-time 120 --max-filesize 262144 --output "$installer_dir/install.sh" --write-out '%{http_code}' "${INSTALLER_URL:?Set the confirmed installer URL}") && [ "$status" = 200 ] && PREFIX="$HOME/my tools" sh "$installer_dir/install.sh" v0.1.0 )
```

The installer prints the installed location and guidance when its bin directory
is absent from PATH. A child shell cannot change its parent's PATH. For the
default location, run `export PATH="$HOME/.local/bin:$PATH"` in your own shell;
substitute the chosen prefix when overriding it. No shell startup file is edited,
and the upstream `rtorrent` command is left alone.

Downloads and checksum validation finish before destination creation. The
verified bytes are copied into a private temporary file in `$PREFIX/bin`, given
mode 755, and renamed over `planb-torrent` on that same filesystem. Readers see
the previous complete executable or the replacement. Failed writes, chmod or
rename leave the old executable intact and clean up staging files. An existing
directory at the executable path is rejected. This assumes a trusted prefix and
a single installer writer; it does not defend against another process replacing
directories concurrently and does not claim crash durability. SIGKILL/power loss
may leave a staging file for inspection.

## Release selection and verification

The optional argument is a stable SemVer tag, `vMAJOR.MINOR.PATCH`, with no leading
zeroes or suffixes. Without it, one HTTPS HEAD request follows GitHub's latest
release redirect to a tag in the bound repository. Both subsequent asset requests
use that tag even if latest changes. See the [Linux target table](static-build.md#linux-targets) for the
`uname -m` mapping. The installer needs POSIX sh, curl with
HTTPS support, sha256sum, awk, wc, cmp, mktemp and normal POSIX filesystem
utilities. Curl must report a stable release version of at least 8.4.0; older,
unrecognized and development versions fail before network access. Curl 8.4.0
enforces `--max-filesize` during transfers whose length is unknown, making this
a transfer bound rather than only a check after writing the entire download.
User curl configuration files are disabled on every invocation. Final responses
must be HTTP 200 for both latest resolution and asset downloads; partial content
and redirects without a final successful response are rejected.
Downloads require HTTPS throughout redirects, have bounded
redirect counts and connection/total timeouts, and are limited to 128 MiB for
the binary and 256 bytes for the checksum sidecar.

Each target ships a binary and matching sidecar. For example, x86-64 uses

```text
planb-torrent-linux-x86_64
planb-torrent-linux-x86_64.sha256
```

The sidecar contains exactly one line: the lowercase 64-digit SHA-256 digest,
two spaces and `planb-torrent-linux-x86_64`, followed by a newline. This is the
normal `sha256sum planb-torrent-linux-x86_64` output. Empty content, additional
records, mismatched names, embedded NULs, trailing bytes and digest mismatches
fail before installation. The entire sidecar is compared byte for byte with
its canonical representation, and binary hashing reads standard input so
backslashes in temporary directory names cannot alter checksum output parsing.

A checksum served by the same release origin detects corruption and inconsistent
assets. It supplies neither an independent signature nor protection against a
compromised repository, release publisher or HTTPS trust chain. The installer
does not execute downloaded bytes during verification. Failure and signals clean
up the private directory; SIGKILL and power loss cannot run shell cleanup traps.

## Local checks

`./check` discovers the offline installer tests, including the two commands
above, with a fixture curl transport. The real-binary case is skipped unless
`PLANB_TEST_BINARY` names a previously verified Linux x86_64 executable and
`PLANB_TEST_BINARY_SHA256` supplies its expected digest. With both variables set,
the test verifies those input bytes, installs through the fixture release, checks
the installed digest and launches `planb-torrent -h` by name under isolated HOME.
It does not install into the host user's prefix or contact a remote service.
Run `sh -n install.sh` and `shellcheck -s sh install.sh` separately for syntax
and shell lint validation.
