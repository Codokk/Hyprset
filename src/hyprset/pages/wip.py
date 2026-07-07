"""Placeholder page for roadmap features that aren't built yet."""

from gi.repository import Adw, GLib, Gtk


class WIPPage(Gtk.ScrolledWindow):
    def __init__(self, win, title):
        super().__init__()
        self.win = win

        # StatusPage descriptions are Pango markup ("Power & Idle" breaks it)
        status = Adw.StatusPage(title="WIP",
                                description=GLib.markup_escape_text(
                                    f"{title} is a work in progress — "
                                    "check back soon."),
                                icon_name="applications-engineering-symbolic")
        self.set_child(status)
