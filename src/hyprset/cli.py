"""`hyprset` entry point: no arguments launches the settings app;
subcommands run hyprctl-style against the running app's IPC socket, or
locally when no app is up (keybinds and TTYs don't need the GUI).

    hyprset                       launch the settings app
    hyprset --page PAGE           open (or focus) the app on a page
    hyprset theme switch NAME     apply a theme to the session
    hyprset theme list            list installed themes
    hyprset theme active          print the active theme
    hyprset autostart run         launch the enabled autostart entries
    hyprset dock watch            auto-apply dock profiles on hotplug
    hyprset dock apply            restore saved monitor layout & dock profile
    hyprset --version             print the Hyprset version
"""

import sys

USAGE = __doc__.split(":", 1)[1]


def _set_identity():
    """Name the process "hyprset" so task managers don't fall back to
    fuzzy-matching the python3 cmdline against unrelated .desktop
    entries (Mission Center showed us as other python apps)."""
    try:
        with open("/proc/self/comm", "w") as f:
            f.write("hyprset")
    except OSError:
        pass


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    _set_identity()

    # Both the GUI and the login-time `hyprset theme switch` need themes,
    # an active theme and a compositor config to exist on a fresh box.
    from .firstrun import ensure_seeded  # GTK-free
    ensure_seeded()

    if not argv:
        from .window import main as gui_main  # defer gi until needed
        gui_main()
        return 0

    if argv[0] in ("-h", "--help", "help"):
        print(USAGE.strip("\n"))
        return 0

    if argv[0] in ("-v", "--version", "version"):
        from . import __version__
        print(f"hyprset {__version__}")
        return 0

    if argv[0] in ("-p", "--page") and len(argv) == 2:
        # A running app navigates over IPC; otherwise launch onto the page.
        from . import ipc  # GTK-free
        reply = ipc.request(f"page {argv[1]}")
        if reply is not None:
            if reply.startswith("error:"):
                print(f"hyprset: {reply}", file=sys.stderr)
                return 1
            return 0
        from .window import main as gui_main
        gui_main(page=argv[1])
        return 0

    if argv[0] == "autostart":
        # exec-once = hyprset autostart run — works on any config parser.
        if argv[1:] == ["run"]:
            from . import autostart  # GTK-free
            n = autostart.run_all()
            print(f"launched {n} autostart entr{'y' if n == 1 else 'ies'}")
            return 0
        print(f"hyprset: unknown command "
              f"'{' '.join(argv)}'\n{USAGE}", file=sys.stderr)
        return 2

    if argv[0] == "dock":
        from . import monitorctl  # GTK-free
        if argv[1:] == ["watch"]:
            err = monitorctl.watch()
            if err:
                print(err, file=sys.stderr)
                return 1
            return 0
        if argv[1:] == ["apply"]:
            fp = monitorctl.restore()
            print("restored saved monitor layout"
                  + (" + dock profile" if fp else ""))
            return 0
        print(f"hyprset: unknown command "
              f"'{' '.join(argv)}'\n{USAGE}", file=sys.stderr)
        return 2

    if argv[0] != "theme":
        print(f"hyprset: unknown command '{argv[0]}'\n{USAGE}",
              file=sys.stderr)
        return 2

    from . import ipc  # GTK-free
    reply = ipc.request(" ".join(argv))
    if reply is None:
        reply = ipc.dispatch(argv)
    if reply:
        print(reply)
    return 1 if reply.startswith("error:") else 0


if __name__ == "__main__":
    sys.exit(main())
