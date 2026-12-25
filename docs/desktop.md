# Desktop workspace

Released executables open this workspace with `rtorrent --gui`. The
[static build recipe](static-build.md#graphical-mode) describes the in-process
integration and its X11 renderer. The separate SDL2/OpenGL development
harness below exercises the workspace and legacy shared session protocol.

The development harness is a separate C++20 SDL2/OpenGL application using one
Dear ImGui core, ImKit 4.1 components and a Clay pane layout. It does not enter
the musl recipe, terminal installer or static release assets.

The desktop connects to the shared session described in [session.md](session.md).
It is a client only: start the CLI owner separately. Without `--session`, the
workspace shows explicitly labeled demonstration data.

## Build and launch

Prerequisites: Linux x86_64, Python 3, curl, CMake 3.20+, Ninja, C/C++20 compilers,
SDL2 development files and OpenGL. Acquisition checks immutable archive hashes;
it installs nothing on the host. ccache is selected for compilation when available.
Choose private absolute directories below the workspace for `deps`, `downloads`
and `build`; they are not source deliverables.

```sh
python3 scripts/desktop.py acquire --destination /workspace/deps --downloads /workspace/downloads
python3 scripts/desktop.py build --deps /workspace/deps --build-dir /workspace/build --jobs 2
/workspace/build/planb-torrent-desktop
```

For live transfers, keep the CLI owner running in another shell or service:

```sh
python3 /absolute/bin/planb-torrent-cli.pyz --session /private/session serve --binary /absolute/bin/planb-torrent
/workspace/build/planb-torrent-desktop --session /private/session --font-scale 1.0
```

Use the same private session directory for CLI and GUI commands; do not point
either owner at an interactive terminal session. Closing the desktop stops
only its client worker and leaves the separately managed owner running.
Python 3 must be available on PATH. The executable-relative `desktop-assets`
directory also contains `session_bridge.py` and the existing shared `session.py`.
The bridge invokes only add/list/pause/resume, never serve. One bounded worker
request runs at a time; the UI continues rendering during RPC. Client requests
use a two-second RPC timeout and an eight-second outer process deadline.
Closing the UI can wait for that bounded client request to settle.

Add torrent (Ctrl-O) accepts a local metadata path and imports it stopped.
P pauses the selected transfer; R resumes it; F5 refreshes immediately.
Snapshots refresh one second after the previous request completes while the add
dialog is closed. Background polling leaves commands usable: one action can
queue behind a poll, retaining the selected ID. Pending actions disable competing
actions to prevent duplicate mutations. The add dialog keeps its draft on error, closes only after a successful
session acknowledgement, and restores transfer focus after success or Cancel/
Escape. A successful reconnect clears the connection error; action errors remain
until dismissed or that action succeeds. Import errors appear only inside their
dialog and reset on reopening. Full long diagnostics scroll in bounded regions
so the controls and workspace remain usable.
The session directory's ownership, mode and socket remain the existing L5
security boundary. Network/discovery behavior remains as documented there.

Pass `--offline` to acquisition to require cached archives. Repeated acquisition
compares the complete dependency tree with newly verified archives and rejects
edits. Copy `desktop-assets` alongside a relocated executable: it contains the
ImKit Inter font and its OFL notice. The program resolves assets beside
its own executable, independently of the current directory; a missing font is
an explicit launch error. Desktop source dependencies retain their original
licenses (Dear ImGui and Clay MIT, ImKit MIT, Inter OFL).

## Navigation translation

The source map is the pinned rTorrent `src/ui/element_download_list.cc`
(bindings and view selection), `src/ui/download_list.cc` (Right opens details,
Left returns), `src/ui/download.cc` (detail sections), `src/ui/root.cc` (Emacs
and vi keymaps), and `src/input/bindings.cc` (dispatch). This mapping follows
those bindings and the terminal session fixture's observed list/detail display
model. It does not parse a terminal screen to obtain transfer state.

| Terminal behavior | Desktop translation |
| --- | --- |
| Up / Down; Ctrl-P / Ctrl-N; optional vi k / j | Select a transfer by stable ID |
| Page Up / Down; Home / End | Jump eight rows or to the list boundary |
| 1 main, 2 name | All, or name-sorted view |
| 3 started, 4 stopped, 5 complete, 6 incomplete | Same filters over the snapshot flags |
| Right enters transfer; Left returns | Right focuses details; Escape returns to the list |
| Nested information menu | In details, Left opens Overview and Right opens Identity; both tabs also accept mouse input |
| Terminal status line | Persistent connection/demo status and a short keyboard reminder |

Keys 7–0 in rTorrent select engine-specific hashing/seeding/leeching/active
views. They are not represented as desktop shortcuts until their snapshot
semantics are specified. The desktop does not bind Ctrl-Q to engine shutdown.
Tab and Shift-Tab move native widget focus; Escape returns to the list.
The view picker and Keyboard help popup expose the map without memorization.

Selection persists when snapshots reorder, names change or the view sorts.
Filtering out or removing the selected transfer chooses the first visible ID;
an empty view clears selection. The list clips rows, keeps column headers fixed
and displays long names with an inset and ellipsis, with full metadata in the
detail pane and hover tooltip. Literal `##`/`###` remain metadata, independently
of the selectable's stable ID. Row line breaks are shown as `\n`/`\r`/`\t`
escapes so they cannot create extra rows; original metadata stays intact.
Selection scrolling only reveals rows outside the visible region. At reduced
available width (including enlarged fonts), details move below the list and
the two byte columns disappear; full byte counts stay in Overview. Each pane
scrolls independently. A full blue border and focus label identify the active
navigation pane; native widgets retain their own focus indicator.

## Focused checks

```sh
python3 -m unittest discover -s tests -p test_desktop.py -v
ctest --test-dir /workspace/build --output-on-failure --no-tests=error
python3 -B tests/desktop/owned_display.py --probe
python3 -B tests/desktop/owned_display.py --output /workspace/evidence --timeout 90 -- /workspace/build/planb-torrent-desktop --smoke '{output}/captures'
python3 -B tests/desktop/capture_native.py /workspace/evidence/run-EXACT/captures --expected 12 --binary /workspace/build/planb-torrent-desktop --input desktop/workspace.cpp --input /workspace/downloads/desktop-sources.json
python3 -B tests/desktop/owned_display.py --output /workspace/journey-matrix -- /workspace/build/planb-torrent-desktop --smoke-journey '{output}/captures'
python3 -B tests/desktop/owned_display.py --output /workspace/live --timeout 150 -- python3 -B tests/desktop/live_journey.py --binary /workspace/build/planb-torrent-desktop --engine /absolute/verified/planb-torrent --output '{output}/journey'
```

The CTest executable uses real ImGui/ImKit input and a null renderer. It checks
identity, filters, keyboard navigation, mouse selection/tab switching, resize
and pane bounds. The native matrix creates real SDL/OpenGL windows on an
authenticated owned Xvfb display with a private Marco/D-Bus group. It captures
1024x768 and 1600x900 at 100% and 150%, each empty, populated and long-name
detail-focused. Raw PPM framebuffer readbacks convert losslessly to PNG; the
capture manifest binds both formats and the producing binary. These are
candidate captures for visual inspection, not automatically approved goldens.

The owned-display/capture utilities are MIT adaptations of the modern-imgui
skill's Plan-B Foundation / Dyne.org Linux runner. The local adapter supports
the current schema 2 managed runtime scratch receipt and leaves installed
helpers unchanged. Process receipts record child/display/WM cleanup. Native
rendering and headless interactions are separate evidence: this matrix does
not qualify physical monitor DPI, Wayland, OS accessibility or IME.

The journey matrix covers add dialog, list and error at the same four size/
scale combinations. Its illustrative states are separate from the live test.
The live test uses real XTest keyboard and mouse delivery to the SDL window,
holds an import lock to verify responsive pending frames, adds a local torrent,
pauses through a separate CLI invocation, resumes with the GUI, and compares
completed GUI/CLI snapshots and payload bytes in a loopback-only namespace.
It also holds a real RPC over one second to check queued Pause and duplicate
suppression, observes timeout/reconnect error recovery, and exercises a long-path
import error with dialog focus restoration. Headless checks additionally cover
failed helper exits and helpers that close stdout but stall, including deadline
enforcement, reaping and bounded shutdown.
`--state-output PATH` is an explicit test diagnostic: it writes UI state and
control geometry atomically; F12 then writes a framebuffer beside it. Normal
launches write no such diagnostics.
