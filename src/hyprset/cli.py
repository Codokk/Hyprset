"""`hyprset` entry point: no arguments launches the settings app;
subcommands run hyprctl-style against the running app's IPC socket, or
locally when no app is up (keybinds and TTYs don't need the GUI).

    hyprset                       launch the settings app
    hyprset theme switch NAME     apply a theme to the session
    hyprset theme list            list installed themes
    hyprset theme active          print the active theme
    hyprset --version             print the Hyprset version
"""

import sys

USAGE = __doc__.split(":", 1)[1]


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv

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
