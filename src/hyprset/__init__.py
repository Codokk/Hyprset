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
# Single source of truth
__version__ = "1.1.1"
# 0.0.0 — Initial commit (TechOS Scripts)
# 0.1.0 — GUI implementation (GTK 4 + libadwaita 1)
# 0.2.0 — Transition from TechOS to Hyprset
# 0.2.1 — Performance Optimizations
# 0.2.2 — Remove unnecesary dependencies, focus on reusable components and modularity
# 0.2.3 — nwg-displays overhaul, fixing display snapping and overlays.
# 0.3.0 — Add Keybinding Support
# 0.4.0 — Add Keybinding Support
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")
