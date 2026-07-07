"""Hyprset — settings manager for the Hyprland ecosystem.

Pin the GObject-introspection versions before any submodule imports
gi.repository, so every entry point gets GTK 4 + libadwaita 1.
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")
