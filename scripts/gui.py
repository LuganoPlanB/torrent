"""Link the native GUI against the SDK’s static SDL3 and X11 libraries."""
import json
from pathlib import Path
import os
import shlex
import subprocess

from build import PROJECT, SourceError, run
from desktop import acquire

def source_inputs(project):
    desktop = json.loads((project / "desktop/dependencies.lock.json").read_text())["sources"]
    inputs = []
    for name, item in desktop.items():
        revision = item["revision"]
        inputs.append(dict(name=f"{name}-{revision}.tar.gz", sha256=item["sha256"],
                           url=f"https://codeload.github.com/{item['repository']}/tar.gz/{revision}"))
    return inputs + json.loads((project / "desktop/graphics.lock.json").read_text())["sources"]


def cmake_tools(env, target):
    return [f"-DCMAKE_C_COMPILER={env['CC']}", f"-DCMAKE_CXX_COMPILER={env['CXX']}",
            f"-DCMAKE_AR={env['AR']}", f"-DCMAKE_RANLIB={env['RANLIB']}",
            "-DCMAKE_SYSTEM_NAME=Linux", f"-DCMAKE_SYSTEM_PROCESSOR={target.split('-')[0]}",
            "-DCMAKE_BUILD_TYPE=Release", "-DCMAKE_EXE_LINKER_FLAGS=-static"]


def graphics_archives(prefix, env, work):
    lib = prefix / "lib"
    graphics_env = dict(env, PKG_CONFIG_LIBDIR=f"{lib}/pkgconfig:{prefix}/share/pkgconfig",
                        PKG_CONFIG_PATH="", PKG_CONFIG_SYSROOT_DIR="")
    flags = shlex.split(run(["pkg-config", "--static", "--dont-define-prefix", "--libs", "sdl3"],
                            work, graphics_env))
    archives = {}
    for flag in flags:
        if flag in {"-pthread", "-lpthread", "-lm", "-lrt", "-ldl"}:
            continue
        if flag.startswith("-L") and Path(flag[2:]).resolve() == lib.resolve():
            continue
        if not flag.startswith("-l"):
            raise SourceError(f"unrecognized static SDL3 link flag: {flag}")
        archive = lib / ("lib" + flag[2:] + ".a")
        if not archive.is_file() or archive.resolve().parent != lib.resolve():
            raise SourceError(f"missing static graphics archive: {archive}")
        archives[archive.name] = archive
    if not {"libSDL3.a", "libX11.a", "libxcb.a"} <= archives.keys():
        raise SourceError("SDL3 pkg-config metadata omits the static X11 closure")
    symbols = run([env["NM"], "--defined-only", str(archives["libSDL3.a"])], work, env)
    if not any(line.endswith(" X11_bootstrap") for line in symbols.splitlines()):
        raise SourceError("SDK SDL3 archive omits its static X11 driver")
    return archives.values()


def build_gui(work, terminal, source, target, env, downloads, offline, jobs):
    logs = terminal / "logs/gui.log"
    desktop_deps = terminal / "desktop-sources"
    acquire(desktop_deps, downloads, offline)
    prefix = work / "sdk/dyne" / target
    graphics = graphics_archives(prefix, env, terminal)
    desktop_build = terminal / "desktop-build"
    run(["cmake", "-S", str(PROJECT / "desktop"), "-B", str(desktop_build),
         *cmake_tools(env, target), f"-DDESKTOP_DEPS={desktop_deps}", f"-DSTATIC_GRAPHICS={prefix}",
         f"-DRTORRENT_SOURCE={source}", f"-DRTORRENT_STAGE={work / 'stage'}"],
        terminal, env, logs)
    run(["cmake", "--build", str(desktop_build), "--target", "combined", "--parallel", str(jobs)],
        terminal, env, logs)
    archives = ["libcombined.a", "libworkspace.a", "imkit/libimkit.a", "libhost_imgui.a"]
    archives.extend(os.path.relpath(path, desktop_build) for path in graphics)
    # Preserve the individual object members and one link-time symbol table.
    recipe = "CREATE librtorrent-gui.a\n" + "".join(f"ADDLIB {name}\n" for name in archives) + "SAVE\nEND\n"
    subprocess.run([env["AR"], "-M"], input=recipe, text=True, cwd=desktop_build, env=env, check=True)


def enable_gui(source, archive):
    """Apply the combined entry point only to the disposable rTorrent tree."""
    main = source / "src/main.cc"
    text = main.read_text()
    hooks = {
        '#include "config.h"': '#include "config.h"\n#include "planb_gui.h"',
        "main(int argc, char** argv) {": """main(int argc, char** argv) {
  const bool graphical = argc > 1 && std::string(argv[1]) == "--gui";
  if (graphical) {
    for (int i = 1; i < argc; ++i)
      argv[i] = argv[i + 1];
    --argc;
  }""",
        "    control->initialize();": """    if (graphical)
      rpc::call_command_set_value("system.daemon.set", 1);

    control->initialize();""",
        "    torrent::system::Thread::self()->event_loop();": """    if (graphical)
      run_graphical_rtorrent();
    else
      torrent::system::Thread::self()->event_loop();""",
        '  std::cout << "Usage: rtorrent [OPTIONS]... [FILE]... [URL]..." << std::endl;':
            '  std::cout << "Usage: rtorrent [OPTIONS]... [FILE]... [URL]...\\n  --gui opens the graphical interface when supplied first." << std::endl;',
    }
    for before, after in hooks.items():
        if text.count(before) != 1:
            raise SourceError("pinned rTorrent source differs at a GUI integration point")
        text = text.replace(before, after)
    main.write_text(text)
    (source / "src/planb_gui.h").write_bytes((PROJECT / "desktop/combined.h").read_bytes())

    makefile = source / "src/Makefile.am"
    definition = "rtorrent_LDADD = libsub_root.a @PTHREAD_LIBS@"
    text = makefile.read_text()
    if text.count(definition) != 1:
        raise SourceError("pinned rTorrent link target differs")
    # Keep the archive reachable from the disposable upstream test checkout too.
    makefile.write_text(text.replace(definition, f"rtorrent_LDADD = {archive} libsub_root.a @PTHREAD_LIBS@"))
