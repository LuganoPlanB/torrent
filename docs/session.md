# Shared session boundary

L5 uses the pinned rTorrent command interface rather than a second engine
implementation. The original `planb-torrent` static terminal executable and
its invocation are unchanged. `scripts/session.py` supplies the application
boundary for shell and desktop adapters; it requires Python 3 on Linux.
See [shell commands and CLI packaging](cli.md) for the versioned adapter.

## Compared routes

`tests/fixtures/session-probe.cc` links directly against the verified staged
rakshasa/libtorrent archive. It reads the same trackerless local torrent as
the command fixture, initializes the runtime, adds it through `add_new`,
observes its identity/count, rejects a duplicate, removes it and cleans up.
This establishes a usable direct API. A direct client would additionally
own event processing, hashing, client state, trusted session reload, session
locking and resume serialization. The library's `add_session` boundary must
remain distinct from untrusted input. The probe does not implement a second
persistent client or claim direct-engine transfer coverage.

The selected route runs the already built terminal binary in upstream daemon
mode and sends JSON-RPC 2.0 over its built-in SCGI Unix socket. JSON support
is compiled into this binary; optional XMLRPC libraries are unnecessary.
`d.multicall` produces snapshots, `load.normal` imports untrusted metadata,
and `d.start`/`d.stop` update the same client state that upstream persists.
The fixture exercises real transfers, partial-content resume and complete
content verification through this route. No terminal output is parsed.

## Ownership and contract

`SessionOwner(directory, binary).start()` starts one foreground child. Keep
that owner alive and call `close()` for an orderly SIGINT, persisted session,
child wait and lock release. Context-manager use performs both operations.
The owner acquires an advisory lifetime lock before launch; its child inherits
the descriptor so an abruptly lost Python parent does not admit a second
engine. Upstream also holds its own session lock. A shutdown timeout keeps
ownership held and reports `shutdown_timeout`. Never force-remove locks or
start another engine on the state directory while the old engine is alive.

The supplied directory must be owned by the current user with mode 0700 and
must not be a symlink. The owner creates private `state`, `data`, `imports`
and `home` directories. Its child uses umask 077, ignores normal user config
with `-n`, and opens `engine.sock` only inside that directory. The Linux
`/proc/self/fd` client address also supports long session paths. SCGI grants
the current user upstream command authority; the directory is the access
boundary. Do not expose this socket through TCP, HTTP or other users.

`SessionClient(directory)` never starts an engine. Independent clients use:

- `add(path)`: reject nonregular metadata without waiting for a FIFO writer,
  validate bounded canonical bencode, preserve the exact info
  dictionary hash, privately copy metadata, load it stopped, and await visibility.
  An advisory command lock serializes duplicate checks/imports across clients.
  Contention waits up to the client's timeout and raises `lock_timeout`.
- `snapshots()` and `status(id)`: read ID, name, started/active/complete flags,
  completed/total bytes and upstream diagnostic message. IDs are uppercase
  hexadecimal v1 info hashes; input accepts either case. Snapshots sort by ID.
- `pause(id)` and `resume(id)`: update upstream stopped/started intent. Hashing
  and network activity can settle asynchronously; poll snapshots for completion.

`SessionError.code` distinguishes unavailable sessions, duplicate imports,
unknown/invalid IDs, malformed metadata, unsafe directories, busy owners,
engine/protocol failures, command lock timeouts and shutdown timeouts. Original input filesystem
errors remain Python `OSError` values for the future shell adapter to map.
Torrent metadata is limited to 8 MiB, nesting to 64 and RPC responses to 16 MiB.
Request and readiness waits are bounded. The shell adapter defines its versioned
JSON and exit-code contract in [cli.md](cli.md).

DHT and PEX are disabled in this owner configuration; incoming peers bind
loopback. This is a conservative local-session baseline, not a configurable
general networking frontend yet. Torrent-specified HTTP trackers still belong
to the upstream engine. Verification uses trackerless inputs and a separate
network namespace with loopback only, so no public tracker or peer is reachable.

## Focused verification

```sh
python3 scripts/check-session.py --binary /verified/planb-torrent-linux-x86_64 --work-dir /absolute/new/evidence
```

The checker needs Python 3, Linux `/proc`, and bubblewrap user/network/PID
namespaces. It maps UID/GID 0 only inside the new user namespace and retains
namespace-local NET_ADMIN to raise its loopback interface. Host mounts are
read-only, and only the supplied evidence directory is writable. It never
changes host networking or permissions. Its contracts cover transitions,
stable identities, duplicate/concurrent imports, owner exclusion, abrupt
parent exit, orderly shutdown, restart and byte-for-byte real local transfer.
Raw engine logs, persistent state and JSON snapshots remain in the evidence
directory. Ordinary `./check` runs only offline session contracts and explicitly
skips the real namespace cases; it cannot establish a real transfer pass.

The C++ boundary experiment is compiled with C++20 against the verified stage
and the selected musl toolchain, caching compilation when ccache is available.
It is a test-only artifact and is never added to the terminal release.
