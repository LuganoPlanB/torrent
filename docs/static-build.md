# Static engine recipe

Run the same `scripts/build.py` recipe locally and from CI. It needs Linux
x86_64, Python 3.12+, curl, GNU Make, Autoconf, Automake, Libtool, pkg-config, CMake 3.20+
and a host capable of running the Dyne compiler (x86-64-v2). It needs no root,
container, host package installation or writes under `/opt`. ccache is detected
and used for C/C++ compilation when present; links bypass it.

```sh
python3 scripts/build.py --work-dir /absolute/workspace/build-cold --download-dir /absolute/workspace/downloads --jobs 2
python3 scripts/check-engine.py --work-dir /absolute/workspace/build-cold --jobs 2
```

The build requires a new work directory and preserves failed builds. Downloads
are digest checked on every use. `--offline` requires all dependency archives,
the SDK and both source archives from `sources.lock.json` in the download
directory. A corrupt or missing offline archive fails before configuration.
Extraction uses a private, independently verified snapshot of each input.
Use a private download directory; concurrent builds must have separate working
and download directories. `./check` runs fast offline contract tests; the second
command above is the real engine integration gate and runs its nine upstream
CppUnit test executables. Full terminal and cached-build gates follow separately.

The upstream data-test source defines three link-only stubs that collide with
the real static engine definitions. `check-engine.py` makes a separate test
tree and applies `patches/libtorrent-static-tests.patch`, removing only those
stubs. The lock binds the patch digest, source revision and exact file preimage.
Tests use the real engine definitions. Production sources and the installed
`libtorrent.a` remain untouched; the checker records its unchanged digest.
The test command also requires `patch`. Acquisition still selects no patches;
this adjustment applies only to the disposable test copy after acquisition.

`dependencies.lock.json` pins the SDK and source bytes. The SDK v4.0.0 digest
matches the GitHub release asset's SHA-256. Other archive digests record the
bytes acquired over HTTPS from the named upstream servers; these pins supply
repeatability and tamper detection, not an independent upstream signature.
The verified SDK reports GCC 16.2.0; its bundled README's older component
versions are stale. Build evidence records actual compiler/linker versions.
The GUI uses the SDK’s static SDL3 and X11 client libraries. The terminal build
builds zlib 1.3.1, LibreSSL 4.1.0, curl 8.15.0 and test-only CppUnit 1.15.1 from
source. LibreSSL supplies libcrypto and TLS. curl uses zlib and LibreSSL; SSH,
IDN, PSL, Brotli, Zstd and HTTP/2/3 are unselected. The dependency sources and
licenses remain in the work tree. Redistribution clearance remains a release
gate in [foundation.md](foundation.md).

The actual repository is **dyne/musl-action**. Its action display name is
**setup-musl-toolchain**, and its metadata filename is **action.yaml**;
`action.yml` is absent at the audited revision. Its immutable commit is
`abc4ba007dfe8305b78ca772445db4418090e64f`. Supported target input names are
`x86_64`, `arm_64`, `arm_hf`, `riscv_64`; this project builds all four.
It is a setup action: a later step must invoke this recipe. The action accepts
an exact release `version` and `sha256` and returns compiler paths; it requires
Python 3.12+ on an x86_64 Linux host. The pinned action internally uses moving
`actions/cache` v4 tags, so the top-level pin alone does not freeze its entire
implementation supply chain. Hosted execution is a separate, authorization
dependent observation.

The compiler's musl sysroot stays inside the extracted SDK. Built packages go
under `stage/`; `PKG_CONFIG_LIBDIR` names only `stage/lib/pkgconfig`, inherited
include/library paths are discarded, and the pkg-config wrapper always adds
`--static`. Explicit static compiler runtimes avoid libtool's removal of
`-static` selecting an unavailable shared GCC support library. Linux epoll,
inotify and normal pthread/atomic probes stay enabled; execinfo is disabled.
No Lua, XMLRPC or systemd dependencies are added.

`audit.json` records resolved private link flags, archive member inventories,
archive hashes, compiler target/version and sysroot. `link-probe.map` records
the real static engine link. The audit replaces each package `-l` with an
explicit staged archive; only musl pthread/atomic/m/dl/rt archives may resolve
through the compiler. Missing packages cannot silently select host libraries.
`check-engine.py` copies the stage, removes `libcrypto.a` and requires rejection.
Config logs and verbose make logs live under `sources/` and `logs/`. SDK,
pristine sources, mutable build copies and installed archives remain separated.

## Terminal client and focused checks

Pass `--terminal` to `scripts/build.py` for the complete recipe. To extend an
existing verified engine build without rebuilding it:

```sh
python3 scripts/terminal.py --work-dir /absolute/workspace/build-cold --download-dir /absolute/workspace/downloads --offline --jobs 2
python3 scripts/check-terminal.py --work-dir /absolute/workspace/build-cold
```

The recipe builds pinned ncurses 6.5 (wide characters, static ncursesw/tinfow,
no C++ binding libraries), then the pinned rTorrent with its built-in command
language. GNU C17 is selected for ncurses because its C23 bool detection
otherwise produces headers incompatible with C++ on GCC 16. Lua, XMLRPC and
systemd remain unselected. The upstream executable
keeps its version/help and configuration behavior; the output filename is
`terminal/artifacts/planb-torrent-linux-x86_64`. Its build record, SHA-256 and
link map are alongside it. The map must name the staged `libtorrent.a`; final
link flags require static libc, libstdc++ and libgcc. No host shared library is
included. The engine archive's digest is unchanged by the terminal build.

The checker needs host readelf, gcc, tic and unprivileged bubblewrap namespaces.
It checks ELF x86_64, absent INTERP/NEEDED/dynamic section and rejects a compiled
host dynamic control. It then copies only the executable and a terminfo entry
into a new root, adds local fixture data/configuration and runs help plus a
120x30 pseudo-terminal session. The fixture loads one private trackerless
torrent, checks its displayed name and serialized stopped state, sends Ctrl-Q
and verifies exit zero with no session lock. Its network namespace is isolated;
DHT and PEX are explicitly disabled. No real HOME/session or external peers
participate. Logs retain the PTY transcript, minimal root and session files.

The checker also runs all three upstream client test executables. Its
`test_session_storer` error-injection shim and `test_session_manager` rename
gate normally use `dlsym(RTLD_NEXT)`, which cannot work in the static test
process. The explicit `rtorrent-static-tests.patch` and
`rtorrent-static-rename-test.patch` use the corresponding Linux syscalls while
preserving injected failures and held-rename synchronization. Their digests,
source revisions and file preimages are locked. The patches apply only in a
separate test tree; production sources and executable remain unchanged.

Terminfo is runtime data, not a shared library. The fixture uses `TERM=xterm`
and host tic to compile only that entry from the pinned ncurses source.
For other terminals, provide compatible entries under `/usr/share/terminfo`
or select `TERMINFO`/`TERMINFO_DIRS` as supported by ncurses. TLS connections
need a trusted CA bundle at `/etc/ssl/cert.pem` (or an explicit curl/rTorrent
CA configuration). The local smoke test uses no TLS and includes no CA file.
LibreSSL is configured with runtime `OPENSSLDIR=/etc/planb-torrent/ssl`, including
its optional `openssl.cnf`, `cert.pem`, `certs`, `private` and `ct_log_list.cnf`
defaults. This separate configuration location avoids consuming a host's
incompatible OpenSSL 3 provider configuration. curl's CA bundle remains
explicitly `/etc/ssl/cert.pem`. LibreSSL's install uses
a private `DESTDIR`; the installed prefix and SSL data are copied into the
build's stage, with no installation under the host's `/etc/ssl`. The production
ELF checker verifies these loadable-data paths and rejects staging paths.
The checker exercises ordinary help and real PTY torrent startup both in an
empty root and with a standard OpenSSL 3 provider configuration present at
`/etc/ssl/openssl.cnf`. Both use an isolated HOME, a cleared environment and
an isolated network namespace. No test-only TLS configuration override is used.
Any configuration supplied under `/etc/planb-torrent/ssl` must be LibreSSL-compatible.
DNS or proxy use may need resolver/hosts configuration; none is needed for
this local trackerless fixture. A complete distribution must supply the
appropriate runtime data and corresponding license notices.

Normal startup reads XDG_CONFIG_HOME/rtorrent/rtorrent.rc when present, then
HOME/.config/rtorrent/rtorrent.rc, otherwise HOME/.rtorrent.rc. `-n` disables
configuration loading. This is upstream behavior; use an isolated HOME and
session for testing. The checker deliberately exercises the default HOME
configuration path in its fresh root.

## Build identity checks

The engine records the exact source/dependency lock digests selected before
configuration, verified archive snapshots, compiler SDK and wrapper inventories,
environment digest, staged-file inventory and engine archive audit. Extending an
engine rejects changed locks, snapshots, SDK files, wrappers, staged headers or
metadata, and substituted dependency archives before configuring the client.
Any lock change, including a test-patch change, requires a fresh engine build.

The terminal build record binds those engine records, current locks, unchanged
engine archive, complete final stage, link map and executable hashes.
`check-terminal.py` validates this record before running the binary and again
after tests. It rejects a replaced binary or library and stale lock/build
records. The offline provenance contracts exercise these negative paths; the
clean combined `scripts/build.py --terminal` build supplies real build evidence.

## Compiler-cache and CI gate

`./check --full` is the cumulative L2/L1 gate. It also builds the deterministic
Python CLI zipapp and checks real session and separate-invocation CLI transfers
in loopback-only namespaces before exporting those exact CLI bytes and sidecar.
The CLI adds a Python runtime requirement; the terminal build remains static.
In addition to build prerequisites
it requires ccache, readelf, a host gcc for the dynamic control, bubblewrap with
unprivileged user/network namespaces, and tic. The checksum-pinned actionlint
validator is downloaded and extracted only in task storage. `--offline` applies
to the entire cumulative bootstrap: preseed the exact validator archive named
in `dependencies.lock.json` under `--download-dir`, alongside the source/SDK
archives. Its SHA-256 is checked before use; missing or changed bytes fail
before builds and never trigger a download. Online mode can fill that cache.

Both hosted Ubuntu jobs explicitly install their required build tools,
ccache, bubblewrap and ncurses-bin (tic). The setup script rejects local and
self-hosted execution. It then tests unprivileged user/network/PID namespaces
and PTY allocation. Security controls are not disabled if this preflight fails.
No package setup is performed by the local cumulative command.

CI's cold and warm jobs invoke `scripts/ci.py` with the actual `CC` and `CXX`
outputs from the pinned musl action. The recipe uses those drivers directly and
the workflow first moves the action-owned compiler tree to a fixed job-local
path. This avoids random installation-directory names defeating cross-job
header-cache reuse; compiler bytes and sysroot remain unchanged. The recipe
verifies their complete compiler/sysroot tree against the locked archive. Its
provenance checks continue to bind that external tree. A mismatch fails rather
than selecting another compiler. The local cumulative gate accepts the same
compiler paths and uses the same scripts.

The cache key includes architecture, compiler bytes, complete compiler/sysroot
contents, SDK pin, dependency lock, compiler-cache version and build/flag recipe
digests. Compile wrappers cache C/C++ compilation only. Paths are normalized
with the build base directory and file-prefix maps; directory hashing is disabled
for mapped debug paths. Cold compilation requires an empty cache. Warm compilation
starts with clean objects and the verified cold snapshot. It requires both C
and C++ restoration probes to hit, more total hits than cold compilation and
fewer compiler misses. Statistics and exact commands are retained.

Warm checks modify one client translation unit in the disposable build, require
an actual cache miss and an emitted marker symbol, then exercise that variant's
ELF and minimal-root PTY. A finally block restores the original source and
rebuilds it. The restored binary must match the verified pinned binary; its
ordinary provenance/runtime tests run again. Test-only upstream patches remain
confined to separate copies.

Only default-branch push jobs save or restore the shared Actions compiler cache.
PRs carry a checksum-bound cache bundle through artifacts scoped to the current
run; it never enters the trusted shared cache. Warm jobs verify key, archive
digest and object inventory before using either restoration path. Both jobs
export verified executables, sidecars, build records, link maps, statistics and
check logs. Build and packaging jobs have read-only repository permissions;
only the separately gated publication job has repository write permission.
Exports use a visible path allowlist: variant runtime roots, hidden
configuration and redundant variant/control binaries are omitted before
manifest generation. The default hidden-file upload exclusion therefore cannot
drop manifest members. Download verification requires the complete file set,
digests and matching binary/build/lock identities before using the cache.
The publication contract and closed production gates are described in [release.md](release.md).
A local pass does not establish a hosted run; hosted run identifiers must
be recorded separately when dispatch is authorized.

## Graphical mode

The same stripped executable accepts `--gui` as its first argument. The
disposable rTorrent build tree receives a small entry-point hook. GUI mode
uses the native rTorrent command map and scheduler in the same process, with
ncurses disabled. Terminal mode follows the original entry point.

The desktop dependency lock pins Dear ImGui, ImKit and Clay. The Dyne musl
SDK supplies SDL3, ALSA and the entire X11 client stack, including protocol
headers. The graphics lock lists only the SDK license files and their hashes.
Build and release jobs never fetch separate graphics archives. A missing SDK
library or notice fails the corresponding step. SDL3 supplies software
rendering over X11 or XWayland.
The executable embeds the Inter font. CI checks the static ELF, then verifies
a rendered window on an authenticated Xvfb display on each target.

## Linux targets

The build host runs the x86-64 Dyne SDK. The action and the local recipe
verify each SDK archive against `dependencies.lock.json`.

| Dyne target and asset suffix | Linux machine | Execution check |
| --- | --- | --- |
| `x86_64` | x86_64, amd64 | Native cold/warm, PTY and transfers |
| `arm_64` | aarch64, arm64 | qemu-aarch64 |
| `arm_hf` | armv7l, armv8l | qemu-arm, hard-float ABI |
| `riscv_64` | riscv64 | qemu-riscv64 |

For example, from a clean checkout with QEMU user-mode tools installed,
use fresh absolute paths outside this repository.

```sh
python3 scripts/build.py --terminal --arch arm_64 --work-dir "$WORK" --download-dir "$DOWNLOADS" --jobs 2
python3 scripts/cross.py --arch arm_64 --work-dir "$WORK" --output "$EXPORT"
```

The cross jobs check target archive members, the engine link map, ELF
class and machine, absence of an interpreter and dynamic dependencies, and
the real executable's help/version output under QEMU. This smoke check
does not exercise transfers on native ARM or RISC-V hardware.
