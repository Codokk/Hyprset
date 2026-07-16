"""Hyprset — settings manager for the Hyprland ecosystem.

Pin the GObject-introspection versions before any submodule imports
gi.repository, so every entry point gets GTK 4 + libadwaita 1.
"""

import ctypes

# Layer-shell must be dlopened before GTK so the Displays overlays can
# use it — but its absence must not take down the CLI on a box that
# hasn't installed it (the overlay degrades instead).
try:
    ctypes.CDLL("libgtk4-layer-shell.so.0", mode=ctypes.RTLD_GLOBAL)
except OSError:
    pass

import gi
__version__ = "1.2.1"
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")
