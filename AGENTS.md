# Working on planb-torrent

This repository builds and distributes a pinned rTorrent for [four Linux targets](docs/static-build.md#linux-targets).
The same static executable provides the terminal and Dear ImGui interfaces.
The repository also keeps the optional shared-session development tools. Start with the [README](README.md) for user commands,
[PRODUCT.md](PRODUCT.md) for users and scope, and [DESIGN.md](DESIGN.md)
for desktop interaction and visual decisions.

Run commands from this repository's root. Check `git status --short --branch`
before editing. Adjacent `rtorrent/` and `libtorrent/` checkouts, when present,
are read-only references. Builds must work without them. Keep downloads,
builds, session data and captures in private directories outside the checkout.

## Follow a change through the system

### Sources and static terminal

- [Source map](docs/foundation.md) explains the upstream split and feature
  choices. `scripts/acquire.py` verifies both archives against `upstream-sources.json`
  and publishes the pair together. Keep the verified trees pristine. Investigate
  a digest mismatch against the pinned Git objects before changing the upstream source manifest.
- `scripts/build.py` stages libraries from the resolved Dyne SDK and builds
  **rakshasa/libtorrent** from source. `scripts/terminal.py` links rTorrent against the staged archives.
  Keep host tools separate from target headers and libraries. The patches in
  `patches/` apply to disposable upstream test builds only.
- [Static build guide](docs/static-build.md) covers the musl SDK, dependency
  snapshot, TLS data paths and link checks. For compiler, flag or input changes,
  trace build identity through `scripts/provenance.py` and `scripts/ci.py`.
  A warm build must reuse valid compiler outputs and rebuild changed inputs.

### One shared session

```text
CLI serve  → SessionOwner → starts and supervises the rTorrent daemon
CLI commands ────────────────────────┐
Desktop → C++ worker → Python bridge ┴→ SessionClient → JSON-RPC over Unix SCGI
```

- [Session ownership](docs/session.md) lives in `scripts/session.py`.
  Only `serve` starts the shared engine. Keep its private 0700 directory
  separate from interactive sessions. The socket grants engine command
  access. Never expose it over TCP or remove locks to force a restart.
- For a new operation, implement the shared behavior in `SessionClient`.
  Preserve the distinction between requested state and observed completion.
  Add loads a torrent stopped. Track transfers by info hash across refreshes.
- `scripts/cli.py` owns the [JSON and exit-code contract](docs/cli.md).
  Keep success data on stdout and errors on stderr. `scripts/client.py`
  packages the Python 3.11+ zipapp.
- The released GUI runs in-process via `desktop/combined.cpp`. The
  [desktop development harness](docs/desktop.md) is a separate CMake build with its own
  source snapshot. `desktop/main.cpp` drives frames and dispatch,
  `workspace.cpp` handles UI state and layout, and `session_client.cpp`
  runs `session_bridge.py` off the render thread. When changing snapshots,
  check both the bridge encoder and C++ decoder. Keep polling responsive
  and preserve the selected ID when an action queues behind a refresh.

### Release and installation

[CI](.github/workflows/static.yml) runs `scripts/release_version.py` against
trusted Git history after the warm job passes. `scripts/release_assets.py`
packages the tested bytes from the verified export. CI publishes four renamed
terminal binaries. The repository retains the
[POSIX installer](docs/installer.md) for future work. `install.sh` atomically installs only
the terminal under `$PREFIX/bin`.

Check `release-config.json` and `redistribution-review.json` before release
work. Automatic releases run on trusted pushes to `LuganoPlanB/torrent`
`main`. Redistribution review remains open.
Use the [local release rehearsal](docs/release.md#local-checks) to test
interrupted uploads and fresh installation. Public pushes, tags and releases
require explicit authorization for the actual destination.

## Choose checks by impact

| Change | Checks |
| --- | --- |
| General or Python | Run `./check` for offline contracts. Focus with e.g. `python3 -m unittest discover -s tests -p 'test_session.py' -v`. Inspect skips. |
| Build, cache, engine or session | Run the [full suite](README.md#project-checks) with a fresh work directory and verified musl compilers. It covers cold and warm builds, upstream tests, terminal PTY, isolated session and CLI transfers. |
| Installer or release | Run `sh -n install.sh`, `shellcheck install.sh`, `./check` and the local rehearsal against the verified warm export. |
| Desktop | Follow the [focused checks](docs/desktop.md#focused-checks) for CTest, owned-display captures and the live GUI/CLI journey. These run separately from the static build. |

Use an isolated HOME, local fixtures and loopback-only peers for runtime
tests. Use the supplied isolation runners instead of setting their test
flags by hand. Report which checks ran, failures and skips. Distinguish
local results from hosted CI and public delivery.
