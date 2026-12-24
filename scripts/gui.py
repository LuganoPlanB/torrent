"""Build the SDL3 software renderer and X11 client libraries with the target SDK."""
import json
from pathlib import Path
import subprocess

from build import PROJECT, SourceError, run, unpack, verified_archive
from desktop import acquire

GRAPHICS_LOCK = PROJECT / "desktop/graphics.lock.json"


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


def build_graphics(work, downloads, target, env, offline, jobs, log):
    work.mkdir()
    archives = work / "archives"
    archives.mkdir()
    prefix = work / "prefix"
    graphics_env = dict(env, PKG_CONFIG_LIBDIR=f"{prefix}/lib/pkgconfig:{prefix}/share/pkgconfig",
                        CPPFLAGS=f"-I{prefix}/include", LDFLAGS=f"-static -L{prefix}/lib")
    # Use host pkg-config to read the target-owned .pc files without the
    # rTorrent wrapper's enforced --static argument during feature detection.
    graphics_env["PKG_CONFIG"] = "pkg-config"
    build_target = subprocess.check_output(["gcc", "-dumpmachine"], text=True).strip()
    inputs = json.loads(GRAPHICS_LOCK.read_text())["sources"]
    for item in inputs:
        archive = verified_archive(item, downloads, offline, archives)
        source = unpack(archive, work / item["name"].split(".tar.", 1)[0])
        if item["name"].startswith("SDL3-"):
            sdl = source
            continue
        options = {
            "libxcb": ["--without-doxygen", "--disable-xkb", "--disable-xinput", "--disable-selinux"],
            "libX11": ["--disable-ipv6", "--disable-specs", "--disable-xf86bigfont", "--without-xmlto", "--without-fop"],
            "libXext": ["--without-xmlto", "--without-fop", "--disable-specs", "--enable-malloc0returnsnull"],
        }
        flags = next((value for name, value in options.items() if source.name.startswith(name + "-")), [])
        build = source.parent / "build"
        build.mkdir()
        run([str(source / "configure"), f"--build={build_target}", f"--host={target}",
             f"--prefix={prefix}", "--enable-static", "--disable-shared", *flags],
            build, graphics_env, log)
        run(["make", f"-j{jobs}"], build, graphics_env, log)
        run(["make", "install"], build, graphics_env, log)

    sdl_build = work / "sdl-build"
    disabled = ("SHARED", "X11_SHARED", "WAYLAND", "KMSDRM", "OPENGL", "OPENGLES", "VULKAN",
                "GPU", "AUDIO", "HIDAPI", "X11_XCURSOR", "X11_XINPUT", "X11_XFIXES",
                "X11_XRANDR", "X11_XSCRNSAVER", "X11_XTEST", "IBUS", "DBUS", "TEST_LIBRARY", "TESTS",
                "INSTALL_DOCS")
    run(["cmake", "-S", str(sdl), "-B", str(sdl_build), *cmake_tools(env, target),
         f"-DCMAKE_INSTALL_PREFIX={prefix}", f"-DCMAKE_PREFIX_PATH={prefix}",
         f"-DCMAKE_FIND_ROOT_PATH={prefix}", "-DCMAKE_FIND_ROOT_PATH_MODE_LIBRARY=ONLY",
         "-DCMAKE_FIND_ROOT_PATH_MODE_INCLUDE=ONLY", "-DCMAKE_FIND_ROOT_PATH_MODE_PROGRAM=NEVER",
         f"-DCMAKE_C_FLAGS=-I{prefix}/include -O2",
         f"-DX11_LIB={prefix}/lib/libX11.a", f"-DXEXT_LIB={prefix}/lib/libXext.a",
         "-DSDL_STATIC=ON", "-DSDL_X11=ON", "-DSDL_X11_XSHAPE=OFF",
         *(f"-DSDL_{option}=OFF" for option in disabled)], work, graphics_env, log)
    run(["cmake", "--build", str(sdl_build), "--parallel", str(jobs)], work, graphics_env, log)
    run(["cmake", "--install", str(sdl_build)], work, graphics_env, log)
    # This rejects a successful build that silently selected SDL's dummy driver.
    symbols = run([env["NM"], "--defined-only", str(prefix / "lib/libSDL3.a")], work, env)
    if not any(line.endswith(" X11_bootstrap") for line in symbols.splitlines()):
        raise SourceError("SDL was built without its static X11 driver")
    return prefix


def build_gui(work, terminal, source, target, env, downloads, offline, jobs):
    logs = terminal / "logs/gui.log"
    desktop_deps = terminal / "desktop-sources"
    acquire(desktop_deps, downloads, offline)
    prefix = build_graphics(terminal / "graphics", downloads, target, env, offline, jobs, logs)
    desktop_build = terminal / "desktop-build"
    run(["cmake", "-S", str(PROJECT / "desktop"), "-B", str(desktop_build),
         *cmake_tools(env, target), f"-DDESKTOP_DEPS={desktop_deps}", f"-DSTATIC_GRAPHICS={prefix}",
         f"-DRTORRENT_SOURCE={source}", f"-DRTORRENT_STAGE={work / 'stage'}"],
        terminal, env, logs)
    run(["cmake", "--build", str(desktop_build), "--target", "combined", "--parallel", str(jobs)],
        terminal, env, logs)
    archives = ["libcombined.a", "libworkspace.a", "imkit/libimkit.a", "libhost_imgui.a"]
    archives += [f"../graphics/prefix/lib/lib{name}.a" for name in ("SDL3", "Xext", "X11", "xcb", "Xau")]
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
