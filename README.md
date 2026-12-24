# planb-torrent

The first shipment will package the pinned rTorrent terminal client as a fully
static Linux x86_64 musl executable. The current foundation provides verified
source acquisition; it does not yet build or install that executable.

Read [the source map and shipment contract](docs/foundation.md) for the selected
commits, build features, preserved behavior and redistribution requirements.

## Verify and acquire sources

Prerequisites: Linux, Python 3.11 or newer, and curl with HTTPS support for online
acquisition. Tests need only Python 3.11+ and a POSIX shell. No sibling repository,
Git checkout, root access or Python package installation is required.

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
or malformed default manifests. It requires no network or upstream build
dependencies. These tests establish acquisition behavior; they do not establish
source-pair build compatibility, ELF linkage, runtime behavior or release readiness.

The next build milestone must pin static dependencies and toolchain inputs,
bootstrap Autotools, build and run the actual upstream suites, prove final ELF
linkage and exercise the terminal in isolation. Resolve the documented OpenSSL
exception and dependency-license questions before redistribution. Publication
and installation are not part of this foundation command.
