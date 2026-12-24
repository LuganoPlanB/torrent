# Source pair and first shipment

This project packages the existing rTorrent terminal client as
`planb-torrent` for Linux x86_64. The first shipment is one fully static musl
executable, its SHA-256 sidecar, corresponding source, notices, build
instructions and provenance. The source pair below is selected, not yet
build-tested. Static linkage, runtime behavior and redistribution clearance
remain later shipment gates. No release destination is configured here.

| Component | Origin | Immutable commit | configure version |
| --- | --- | --- | --- |
| Engine | https://github.com/rakshasa/libtorrent | `274bfa62234daa02dcf26d2663983e37bcf0e5fa` | 0.16.31 |
| Terminal client | https://github.com/rakshasa/rtorrent | `28205997c576a9361154ac1c5392ceac7a0c4813` | 0.16.31 |

This is rakshasa/libtorrent, not the unrelated libtorrent-rasterbar. Both
`configure.ac` files require C++20 with extensions disabled. rTorrent checks
`libtorrent >= 0.16.31`; its README asks for matching versions. Neither check
identifies an exact compatible revision. Record both commits and content
verification in the acquisition manifest; never resolve a floating branch.
Initially no patches are selected. Keep any later patches as named inputs.

## Responsibilities and integration boundaries

Paths below are relative to the named upstream at the recorded commit. They
are navigation references, not promises of a stable external API.

| Responsibility | Source and observed contract |
| --- | --- |
| Engine lifecycle | libtorrent `src/torrent/torrent.cc:24` initializes the main thread and runtime; `initialize()` sets up the engine, and `cleanup()` tears it down. `src/torrent/runtime/download_manager.cc:72` distinguishes `add_new` and `add_session` before constructing and registering downloads. |
| Transfer engine | libtorrent `src/download/` implements construction, chunk delegation and protocol state; `src/protocol/` owns handshakes and peer connections; `src/data/` owns chunk storage and hashing; `src/tracker/`, `src/dht/`, `src/net/` handle trackers, discovery and transport. `src/torrent/` exposes download, file, peer, runtime and utility APIs. |
| Client orchestration | rTorrent `src/main.cc:101` owns startup, options, signals, command registration, engine initialization and event processing. `src/control.cc:39` wires core, input, display, scheduler and session lifecycle. `Control::cleanup` flushes pending session work before stopping its thread. |
| Session state | rTorrent `src/session/session_manager.cc:35` fixes session path/settings after startup and queues writes to the session thread. `src/session/download_storer.cc` builds torrent/client/resume streams; `src/utils/lockfile.cc` owns the session lock. `src/core/download_factory.cc:193` loads sidecars only for session input. |
| Trusted input boundary | rTorrent `src/core/download_list.cc:154` and `:178` call engine `add_session` only for session input and `add_new` otherwise. libtorrent `src/torrent/runtime/download_manager.cc:72-96` carries this distinction into its constructor. The libtorrent README still calls these APIs `download_add`/`download_add_session`; current definitions and callers use the runtime manager. Preserve the distinction when adding clients. |
| Commands | rTorrent `src/command_*.cc` register torrent, file, tracker, UI and system commands. `src/rpc/command_map.cc`, `parse_commands.cc` and `command_scheduler.cc` implement lookup, parsing and scheduling. SCGI and JSON/XML RPC adapt the command layer; built-in commands are independent of optional Lua/XML libraries. |
| Input and navigation | rTorrent `src/input/input_event.cc` reads terminal input; `src/input/manager.cc:27` dispatches text input or active bindings. `src/ui/root.cc:150` installs global bindings; `src/ui/download_list.cc:225` owns load/command prompts and `:378` binds them. `src/ui/element_download_list.cc` owns focused rows, views and transfer actions. |
| Display | rTorrent `src/display/canvas.cc` owns curses integration; `manager.cc:29` schedules redraws and layout. `src/ui/root.cc` composes frames and status/input/title windows; `src/display/window_*.cc` render transfer, file, peer and tracker details. Keep rendering separate from session ownership. |

## Build and feature contract

Read `configure.ac`, `scripts/checks.m4`, `scripts/ssl.m4`,
`libtorrent.pc.in` and each `Makefile.am` as the build authority. The checked-in
`INSTALL` files are generic Autotools instructions: configure, make, make
check, install, optional VPATH builds, prefix and DESTDIR. Bootstrap both Git
trees with `autoreconf -fiv`; no generated configure script is assumed.

| Choice | First terminal build |
| --- | --- |
| Target and compiler | Linux x86_64 musl, C++20; enable ccache for compile commands when available, never for final links. Keep the target sysroot and pkg-config path separate from host libraries. |
| Library | Explicit `--enable-static --disable-shared`: libtorrent's `LT_INIT([disable-static])` defaults against the desired archive. Build target `src/libtorrent.la`, retain installed `libtorrent.a` as evidence. |
| Required dependencies | libtorrent: libcurl, zlib, libcrypto, pthread support, optional probed atomic support. rTorrent: staged libtorrent, zlib, pthread and ncurses/ncursesw. `libtorrent.pc.in` puts zlib, libcrypto and libcurl in `Requires.private` and thread/atomic/curl flags in `Libs.private`; final linking needs static pkg-config resolution. |
| Terminal | Keep ncurses enabled; `--without-ncurses` is daemon-only and does not satisfy this shipment. Record terminfo as runtime data, and CA roots if HTTPS is used. Retain built-in scripting, `.rtorrent.rc` behavior, command prompts and session persistence. |
| Optional packages | Leave Lua, XMLRPC-C, tinyxml2 XMLRPC and systemd activation unselected. LuaJIT is disabled by upstream. Lua/XML packages are opt-in; systemd defaults off. Do not pass `--without-xmlrpc-tinyxml2`: the current macro enables that backend whenever its option is present, even with a `no` value. Omit the option. |
| Platform probes | Keep epoll on Linux (at least epoll or kqueue is required), inotify and normal thread/atomic checks. Execinfo is optional and may be explicitly disabled for musl if unavailable. Record all actual configure decisions later. |
| Tests | CppUnit is a test dependency, not a shipped library. `make check` builds nine libtorrent test executables and three rTorrent test executables. Its configure probe is nonfatal, so a successful configure without CppUnit does not establish a passing test suite. |

rTorrent `src/Makefile.am:1-4` builds `libsub_root.a` and `rtorrent`.
Both root Makefiles recurse into source and tests; rTorrent also visits docs.
The upstream unit-test workflows run autoreconf, configure, make and make check.
libtorrent's workflow includes an Alpine x86_64 job; that is evidence of an
intended musl platform, not proof of fully static linkage. rTorrent's workflow
tests default, XMLRPC-C, tinyxml2 and extra-debug variants but fetches floating
libtorrent. Replace that dependency selection with the exact pair above.
Do not inherit upstream CI's privileged host installation steps.

## Redistribution inventory and required release work

The two `COPYING` files contain GNU GPL version 2. Preserve copyright,
license, exception and warranty notices from the exact distributed trees.
Before distribution select and record the applicable grants for each component;
this inventory does not establish compatibility of an unbuilt dependency set.

| Material | Observed license / required handling |
| --- | --- |
| rTorrent and libtorrent | GPLv2 text in `COPYING`. Supply the complete corresponding machine-readable source alongside the binary, including all modules, interface files, patches and scripts controlling compilation and installation (GPLv2 section 3). Preserve notices and mark modified files/dates. Provide the license and warranty information. Use accompanying source rather than relying on an external upstream URL or a written offer. |
| OpenSSL link exception | rTorrent `README.md:66-74` asserts an exception for non-NSS code, but the inspected trees do not contain a detailed operative OpenSSL exception grant in their source notices. The README also references obsolete SHA filenames. Do not treat this prose or its system-library assertion as blanket clearance for a static binary. Resolve exact grants and compatibility before any redistribution. |
| OpenSSL / libcrypto | Required by current `scripts/ssl.m4`; the old README's alternative NSS wording is not an implemented configure choice. [OpenSSL's license page](https://openssl-library.org/source/license/index.html) distinguishes Apache-2.0 for 3.x from legacy OpenSSL/SSLeay terms. Record the actual version, license and exception analysis; never assume GPLv2/Apache compatibility. This remains an open release gate. |
| Bundled udns | libtorrent `src/net/udns/udns.h:1-20` grants LGPL-2.1-or-later; its `COPYING.LGPL` is included. Preserve it and all per-file notices. For a static combination meet LGPL section 6's applicable source/relinking requirements, including application objects or suitable application source sufficient to modify and relink; document the selected route. |
| Bundled JSON | rTorrent `src/rpc/nlohmann/json.h:1-7`, version 3.12.0, identifies MIT. Carry the copyright and complete permission/warranty notice from that exact component. It participates in JSON RPC independently of optional XMLRPC. |
| Bundled tinyxml2 | `src/rpc/tinyxml2/tinyxml2.h:1-24` contains zlib-style terms; it is compiled behind the optional backend. Preserve source notices even when not linked. |
| curl and zlib | [curl license](https://curl.se/docs/copyright.html): include copyright and permission notice, respect advertising-name restrictions. [zlib license](https://zlib.net/zlib_license.html): preserve source notice, identify altered sources and do not misrepresent origin. Check exact selected source versions later. |
| musl, ncurses, C++ runtime, compiler support | Their exact source packages are not selected here. The static dependency lock must inventory their licenses, notices, runtime exceptions and any transitive curl/TLS/compression dependencies. Common package names do not prove the actual archive's license. Include source and relinking materials where required. No final dependency-license clearance is claimed. |

Release assembly must bind the tested binary digest to this pair, all dependency
revisions/digests, explicit patches, configure/link flags, toolchain versions,
full build/install scripts and notices. A source URL alone is insufficient.
License questions must be resolved against the selected archives before
publication; a required change of shipment scope goes back to the plan owner.

## Behaviors to preserve and shipment gates

Preserve the terminal entry point, help and configuration semantics; keyboard
views, selection and details; local torrent and magnet loading; start, stop,
hash-check and completion state; resume data, session locking and orderly
shutdown. Preserve built-in command syntax and error reporting. Tests must use
an isolated HOME and session, local data and loopback peers only. Never open a
real user session or use public trackers during verification.

The build milestone must prove machine type, no ELF interpreter and no dynamic
dependencies, reject a dynamic control, exercise a pseudo-terminal in a minimal
root, and record required external data. The installer and release milestones
must verify the same tested bytes and complete source/notices before an
authorized publication. CLI and desktop work follow later and must share one
session owner; they are outside the first terminal shipment.
