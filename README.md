# planb-torrent

The first shipment will package the pinned rTorrent terminal client as a fully
static Linux x86_64 musl executable. Verified source acquisition and an isolated
static engine and terminal build are available, along with a verified release
installer. Release packaging and destination confirmation follow.

Read [the source map and shipment contract](docs/foundation.md) for the selected
commits, build features, preserved behavior and redistribution requirements.

See [the static engine recipe](docs/static-build.md) for the pinned musl SDK,
source-built dependencies, build command and real engine integration checks.

See [installer usage and its release contract](docs/installer.md) for private
staging, atomic installation under `$PREFIX/bin`, PATH guidance and the shell
download command. The installer remains unbound until the actual release
destination is confirmed; no public installation URL exists yet.

After the destination and publication are confirmed, replace `CONFIRMED_OWNER`
and `CONFIRMED_REPOSITORY` below with that GitHub destination. This command
downloads its release-bound installer and installs under `$HOME/.local/bin`:

<!-- release-install-command -->
```sh
( umask 077 && installer_dir=$(mktemp -d) && trap 'rm -rf "$installer_dir"' 0 && status=$(curl --disable --fail --silent --show-error --location --proto '=https' --proto-redir '=https' --max-redirs 5 --connect-timeout 10 --max-time 120 --max-filesize 262144 --output "$installer_dir/install.sh" --write-out '%{http_code}' 'https://github.com/CONFIRMED_OWNER/CONFIRMED_REPOSITORY/releases/latest/download/install.sh') && [ "$status" = 200 ] && sh "$installer_dir/install.sh" )
```

Set `PREFIX` to a writable absolute directory to override the install prefix.
Add its `bin` directory to PATH in your own shell. See [release assembly and
recovery](docs/release.md) for source contents, publication gates and the local
interrupted-upload rehearsal. The placeholder URL is not a published release.

For scripts, use the separate [shared-session CLI](docs/cli.md) with add, list,
pause, resume and status commands and versioned JSON output. It requires Python
3.11+ and controls one private engine. The original terminal invocation and
installer remain unchanged.

## Verify and acquire sources

Prerequisites: Linux, Python 3.11 or newer, and curl with HTTPS support for online
acquisition. Fast tests need Python 3.11+, Bash, a POSIX shell, pkg-config, make,
gcc, Git, sha256sum (from coreutils) and GNU strings (from binutils). No sibling repository, root
access or Python package installation is required.

From this project directory, select an absolute destination outside the project:

```sh
python3 scripts/acquire.py --destination /absolute/workspace/source-pair
./check
```

`sources.lock.json` records both upstream origins, immutable Git commit/tree IDs
and SHA-256 digests of the commit-addressed GitHub source archives. Acquisition
downloads only those HTTPS URLs, checks both archives, validates archive entries
and publishes the complete pair together. It never configures or executes an
upstream file. No branch or tag is resolved and no adjacent checkout is consulted.

For offline use, place these two files in an archive directory:

```text
libtorrent-274bfa62234daa02dcf26d2663983e37bcf0e5fa.tar.gz
rtorrent-28205997c576a9361154ac1c5392ceac7a0c4813.tar.gz
```

Then run:

```sh
python3 scripts/acquire.py --archive-dir /absolute/archive-directory --destination /absolute/workspace/source-pair
```

The offline directory is read-only input: missing or altered archives fail
without downloading replacements. Each input is copied into private staging
with a 64 MiB limit; verification and extraction use that same snapshot even
if the external input changes afterward. An existing destination is compared with the
verified archives, including filenames, file bytes and executable bits. A repeat
run succeeds without replacing it. Added, deleted or modified files cause a
failure and remain untouched. Keep this destination pristine; bootstrap/configure
in separate disposable copies. Concurrent commands for the same destination are
rejected by a sibling `.acquire-lock` directory. After an interrupted process,
inspect that lock and any owned `.acquire-*` staging directory before removing
them; no automatic recovery deletes existing data.

The manifest explicitly selects no patches. Nonempty patch lists are rejected
until a reviewed patch recipe exists; never edit inputs or silently apply patches.
The archive digest verifies bytes against this project's trusted manifest. It
does not supply a signature or independent proof of upstream authorship. If
GitHub changes archive serialization, acquisition fails closed; compare against
the pinned Git objects before deliberately changing a digest.

## Project checks

`./check` is the cumulative project check command. It runs the offline acquisition
contract suite using generated local archives: clean and repeated acquisition,
missing/tampered inputs, concurrent archive replacement, snapshot size limits,
modified output, archive safety, download failures and execution from an isolated
project copy. It also checks the real default manifest and rejection of missing
or malformed default manifests. It uses the fast-test tools listed above and
runs without network access. Build contracts also exercise archive verification/snapshots,
rejection of foreign or missing static library paths, environment isolation and
the compile-only ccache wrapper. These fast tests do not establish
source-pair build compatibility, ELF linkage, runtime behavior or release readiness.

Run the cumulative native build/runtime/cache gate with verified compiler paths
from the pinned action or a matching SDK extraction:

```sh
./check --full --work-dir /absolute/workspace/full-suite --download-dir /absolute/workspace/downloads --cc "$MUSL_CC" --cxx "$MUSL_CXX" --jobs 2
```

This gate also needs Node 24 for the pinned real-action fixtures. It validates
workflow syntax and version planning, builds clean cold/warm object trees, restores
real ccache contents, runs both upstream suites and isolated terminal checks,
and recompiles/tests a changed-input variant before restoring the pinned source.
See [build/cache details](docs/static-build.md) for prerequisites and evidence.
Resolve the documented OpenSSL exception and dependency-license questions before
redistribution. Publication and installation remain separate milestones.

## Optional desktop

The separate Dear ImGui/ImKit/Clay desktop connects to the same private session
as the CLI. It supports add, pause, resume, live details, keyboard navigation
and visible pending/errors. Start the CLI session owner separately, then launch
the desktop with `--session /absolute/private/session`. See the
[desktop build, launch and shortcut guide](docs/desktop.md). Its native
dependencies and Python client assets remain separate from the static terminal
build and installer.
