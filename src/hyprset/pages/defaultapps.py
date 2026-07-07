"""File Associations page: pick the default app for common MIME types.

Reads and writes the standard mimeapps.list through Gio.AppInfo, so changes
apply immediately and are shared with every other XDG app — no Hyprland
reload involved."""

from gi.repository import Adw, Gio, GLib, Gtk

CATEGORIES = [
    ("Web &amp; Email", [
        "text/html",
        "x-scheme-handler/mailto",
    ]),
    ("Documents", [
        "application/pdf",
        "text/plain",
        "application/epub+zip",
        "application/rtf",
    ]),
    ("Images", [
        "image/jpeg",
        "image/png",
        "image/gif",
        "image/svg+xml",
        "image/webp",
    ]),
    ("Audio", [
        "audio/mpeg",
        "audio/flac",
        "audio/x-wav",
        "audio/ogg",
    ]),
    ("Video", [
        "video/mp4",
        "video/x-matroska",
        "video/webm",
    ]),
    ("Archives", [
        "application/zip",
        "application/x-tar",
        "application/gzip",
        "application/x-7z-compressed",
        "application/vnd.rar",
    ]),
]


def _describe(content_type: str) -> str:
    """Human label for a MIME type, falling back to the type itself."""
    return Gio.content_type_get_description(content_type) or content_type


class DefaultAppsPage(Adw.PreferencesPage):
    def __init__(self, win):
        super().__init__()
        self.win = win

        for title, types in CATEGORIES:
            group = Adw.PreferencesGroup(title=title)
            self.add(group)
            for ct in types:
                group.add(self._make_row(ct))

    def _make_row(self, content_type: str):
        row = Adw.ComboRow(title=_describe(content_type), subtitle=content_type)
        apps = Gio.AppInfo.get_all_for_type(content_type)
        if not apps:
            row.set_model(Gtk.StringList.new(["No application installed"]))
            row.set_sensitive(False)
            return row

        default = Gio.AppInfo.get_default_for_type(content_type, False)
        if default and not any(a.get_id() == default.get_id() for a in apps):
            apps.insert(0, default)

        row.set_model(Gtk.StringList.new([a.get_display_name() for a in apps]))
        if default:
            ids = [a.get_id() for a in apps]
            row.set_selected(ids.index(default.get_id()))

        # Connect after the initial selection so building the row doesn't
        # look like a user edit.
        row.content_type = content_type
        row.apps = apps
        row.connect("notify::selected", self._changed)
        return row

    def _changed(self, row, _p):
        app = row.apps[row.get_selected()]
        try:
            app.set_as_default_for_type(row.content_type)
        except GLib.Error:
            self.win.toast(
                f"Couldn't set default for {_describe(row.content_type)}")
            return
        self.win.toast(
            f"{app.get_display_name()} — default for "
            f"{_describe(row.content_type)}")
