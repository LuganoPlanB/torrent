# Scriptable shared session

The original `planb-torrent` still launches the static rTorrent terminal with its
original options and configuration; `install.sh` still installs that binary.
The separate CLI zipapp requires Python 3.11+ and its standard library.

Build it from source, or download `planb-torrent-cli.pyz` and its `.sha256`
sidecar from the same trusted release. Verify the sidecar before executing it;
checksums do not supply independent authenticity.

```sh
python3 scripts/client.py --output /absolute/bin/planb-torrent-cli.pyz
python3 /absolute/bin/planb-torrent-cli.pyz --session "$HOME/.local/state/planb/session" serve --binary "$HOME/.local/bin/planb-torrent"
```

`serve` runs in the foreground and prints a JSON readiness record after the
engine responds. Keep it running using a shell or service manager. An existing
session directory must belong to this user with mode 0700. Use a separate
directory from interactive terminal sessions. SIGINT/SIGTERM request normal
persisted shutdown and wait for the child. After an abrupt parent exit, use
`shutdown` to stop the surviving engine before starting another owner.

From another shell, every line below is an independent invocation:

```sh
client=/absolute/bin/planb-torrent-cli.pyz
session="$HOME/.local/state/planb/session"
python3 "$client" --session "$session" add /absolute/files/download.torrent
python3 "$client" --session "$session" list
python3 "$client" --session "$session" resume INFO_HASH_FROM_ADD
python3 "$client" --session "$session" status INFO_HASH_FROM_ADD
python3 "$client" --session "$session" pause INFO_HASH_FROM_ADD
python3 "$client" --session "$session" shutdown
```

Add returns a stopped torrent. IDs are uppercase 40-hex v1 info hashes; input
accepts either case. Duplicate add is an error. Start/stop intent updates before
the response; hashing, peer activity and completion settle asynchronously.
Poll status for completion. Resume data and intent survive normal restart.
Metadata must be a regular local file, canonical bencode, at most 8 MiB and
nesting at most 64. Magnets and stdin metadata are outside this command contract.

Success prints one compact JSON object plus newline to stdout with empty stderr.
`list` returns an array sorted by ID. Torrent commands return one snapshot:

```json
{"schema":1,"result":{"id":"AF25E875432E5A441DC0CDFB7326CF52A0A0F3FE","name":"payload","started":0,"active":0,"complete":0,"completed_bytes":0,"size_bytes":2097152,"message":""}}
```

Flags are integers 0/1 and byte counters are integers. Names/messages are escaped
JSON; redirected output contains no terminal controls or progress display.
`serve` returns `state: "ready"` and the engine PID. `shutdown` waits for ownership
release and returns `state: "stopped"`. Errors leave stdout empty and write
`{"schema":1,"error":{"code":"not_found","message":"..."}}` to stderr.
`--help` is human-readable. Put global options before the subcommand.

| Exit | Meaning |
| --- | --- |
| 0 | Success |
| 2 | Usage, invalid ID, malformed/nonregular metadata or invalid port |
| 3 | Valid ID absent from this session |
| 4 | Duplicate torrent |
| 5 | Session absent/unreachable or RPC transport failed |
| 6 | Owner busy or command-lock timeout |
| 7 | Filesystem/permission error or unsafe directory |
| 8 | Engine/protocol error or shutdown timeout |
| 130 | Interrupted before normal operation completes |

`--timeout SECONDS` accepts 0.05–120 (default 10) and bounds each RPC request,
duplicate-import lock contention and shutdown waiting. Owner startup waits up
to 10 seconds and normal child shutdown up to 20 seconds. Timeout does not
authorize removing locks or starting another engine. See [the ownership and
network contract](session.md): discovery is disabled, incoming peers bind
loopback, and tracker URLs remain upstream input.

CI builds the zipapp deterministically, validates its Python members, runs real
session and separate-invocation CLI transfers in isolated loopback namespaces,
and exports the tested bytes with a sidecar and digest-bound logs. Release
packaging preserves those bytes and checks that its sources equal the tested
project source archive. The two additional CLI assets preserve the terminal
installer contract. Rehearsal installs the terminal via the README command,
then verifies and exercises the downloaded CLI with that installed binary.
The CLI requires Python at runtime; the terminal executable remains static.
