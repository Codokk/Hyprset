"""Default Apps page, in two modes (feature.md).

Simple picks the everyday apps: web browser, video player, photo viewer,
file explorer and terminal (plus the launcher/task-manager defaults the
theme keybinds use). Advanced assigns an application per file extension,
with user-added extensions persisted to extensions.conf.

MIME-backed rows (browser, media, every Advanced row) apply immediately
through Gio/mimeapps.list. The desktop apps feed keybinds through
defaults.conf, so that group keeps an explicit Apply that reloads
Hyprland.
"""

import re
import shutil

from gi.repository import Adw, Gio, Gtk

from .. import ui
from ..confs import (read_defaults, read_extensions, write_defaults,
                     write_extensions)
from ..system import app_for_command, list_browsers, set_default_app, sh

APP_CANDIDATES = {
    "terminal":    ["kitty", "alacritty", "foot", "wezterm", "ghostty",
                    "konsole"],
    "fileManager": ["thunar", "nautilus", "dolphin", "nemo", "pcmanfm"],
    "menu":        ["hyprlauncher", "rofi", "anyrun", "wofi", "fuzzel"],
    "taskManager": ["missioncenter", "btop", "htop", "gnome-system-monitor"],
}
APP_LABELS = {
    "terminal": "Terminal",
    "fileManager": "File explorer",
    "menu": "App Launcher",
    "taskManager": "Task manager",
}

# The MIME types each simple-mode media picker covers; the first type is
# the one the offered-apps list and current default are read from.
VIDEO_MIMES = ["video/mp4", "video/x-matroska", "video/webm",
               "video/quicktime", "video/x-msvideo"]
IMAGE_MIMES = ["image/jpeg", "image/png", "image/gif", "image/webp",
               "image/bmp", "image/svg+xml", "image/tiff"]

# Extensions offered out of the box in Advanced mode; user-added ones
# from extensions.conf are appended.
DEFAULT_EXTENSIONS = [
    "html", "pdf", "txt", "md", "epub",
    "jpg", "png", "gif", "svg", "webp",
    "mp3", "flac", "wav", "ogg",
    "mp4", "mkv", "webm", "mov",
    "zip", "tar", "gz", "7z", "rar",
]


def _describe(content_type: str) -> str:
    """Human label for a MIME type, falling back to the type itself."""
    return Gio.content_type_get_description(content_type) or content_type


def _ext_content_type(ext: str) -> str:
    """MIME type for a bare extension, '' when the system has no mapping
    (content_type_guess answers octet-stream for anything unknown)."""
    ctype, _uncertain = Gio.content_type_guess(f"file.{ext}", None)
    return "" if ctype == "application/octet-stream" else ctype


class ApplicationsPage(Gtk.Box):
    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.win = win
        self.rows = {}
        self._custom_exts = read_extensions()

        self.stack = Gtk.Stack(
            transition_type=Gtk.StackTransitionType.CROSSFADE, vexpand=True)
        switcher = Gtk.StackSwitcher(stack=self.stack,
                                     halign=Gtk.Align.CENTER,
                                     margin_top=12, margin_bottom=6)
        self.append(switcher)
        self.append(self.stack)
        self.stack.add_titled(self._simple_page(), "simple", "Simple")
        self.stack.add_titled(self._advanced_page(), "advanced", "Advanced")

    # ── Simple ────────────────────────────────────────────────────────────────

    def _simple_page(self):
        page = Adw.PreferencesPage()

        media = Adw.PreferencesGroup(
            title="Web &amp; media",
            description="Applied immediately, system-wide (mimeapps.list)")
        page.add(media)

        # Browser: xdg-settings owns the http/https/html trio.
        cur = sh(["xdg-settings", "get",
                  "default-web-browser"]).stdout.strip()
        row, self.browsers = ui.combo_row(
            "Web browser", list_browsers(), cur,
            display=lambda b: b.removesuffix(".desktop"))
        row.connect("notify::selected", self._browser_changed)
        media.add(row)

        media.add(self._mime_combo("Video player", VIDEO_MIMES))
        media.add(self._mime_combo("Photo viewer", IMAGE_MIMES))

        desktop = Adw.PreferencesGroup(
            title="Desktop apps",
            description="Used by keybinds and theme bars — press Apply "
                        "to save and reload Hyprland")
        apply_btn = Gtk.Button(label="Apply", valign=Gtk.Align.CENTER)
        apply_btn.add_css_class("suggested-action")
        apply_btn.connect("clicked", self._apply_desktop)
        desktop.set_header_suffix(apply_btn)
        page.add(desktop)

        defaults = read_defaults()
        for key, candidates in APP_CANDIDATES.items():
            installed = [c for c in candidates if shutil.which(c)]
            row, installed = ui.combo_row(APP_LABELS[key], installed,
                                          defaults.get(key))
            self.rows[key] = (row, installed)
            desktop.add(row)
        return page

    def _mime_combo(self, title, mimes):
        """ComboRow of the apps able to open mimes[0]; selecting one makes
        it the default for the whole list."""
        apps = Gio.AppInfo.get_all_for_type(mimes[0])
        row = Adw.ComboRow(title=title, subtitle=_describe(mimes[0]))
        if not apps:
            row.set_model(Gtk.StringList.new(["No application installed"]))
            row.set_sensitive(False)
            return row
        default = Gio.AppInfo.get_default_for_type(mimes[0], False)
        if default and not any(a.get_id() == default.get_id() for a in apps):
            apps.insert(0, default)
        row.set_model(Gtk.StringList.new(
            [a.get_display_name() for a in apps]))
        if default:
            ids = [a.get_id() for a in apps]
            row.set_selected(ids.index(default.get_id()))
        row.apps = apps
        row.mimes = mimes
        # Connect after the initial selection so building the row doesn't
        # look like a user edit.
        row.connect("notify::selected", self._mime_changed)
        return row

    def _mime_changed(self, row, _p):
        app = row.apps[row.get_selected()]
        set_default_app(app, row.mimes)
        self.win.toast(f"{app.get_display_name()} — {row.get_title().lower()}")

    def _browser_changed(self, row, _p):
        browser = self.browsers[row.get_selected()]
        sh(["xdg-settings", "set", "default-web-browser", browser])
        self.win.toast(f"Web browser: {browser.removesuffix('.desktop')}")

    def _apply_desktop(self, _btn):
        d = {}
        for key, (row, installed) in self.rows.items():
            if installed:
                d[key] = installed[row.get_selected()]
        write_defaults(d)
        # The file explorer choice doubles as the folder handler for every
        # XDG app (file pickers, "open containing folder", ...).
        set_default_app(app_for_command(d.get("fileManager", "")),
                        ["inode/directory"])
        sh(["hyprctl", "reload"])
        self.win.toast("Defaults applied (Hyprland reloaded)")

    # ── Advanced ──────────────────────────────────────────────────────────────

    def _advanced_page(self):
        page = Adw.PreferencesPage()
        self._ext_group = Adw.PreferencesGroup(
            title="File extensions",
            description="Pick which application opens each file type; "
                        "changes apply immediately")
        add_btn = Gtk.Button(icon_name="list-add-symbolic",
                             valign=Gtk.Align.CENTER)
        add_btn.add_css_class("flat")
        add_btn.set_tooltip_text("Add a file extension…")
        add_btn.connect("clicked", self._add_ext_dialog)
        self._ext_group.set_header_suffix(add_btn)
        page.add(self._ext_group)

        self._ext_rows = {}
        for ext in DEFAULT_EXTENSIONS + self._custom_exts:
            self._add_ext_row(ext, custom=ext in self._custom_exts)
        return page

    def _add_ext_row(self, ext, custom=False):
        if ext in self._ext_rows:
            return
        ctype = _ext_content_type(ext)
        if not ctype:
            row = Adw.ComboRow(title=f".{ext}", subtitle="Unknown file type")
            row.set_model(Gtk.StringList.new(["No known handler"]))
            row.set_sensitive(False)
        else:
            row = self._mime_combo(f".{ext}", [ctype])
            row.set_subtitle(_describe(ctype))
        if custom:
            rm = Gtk.Button(icon_name="user-trash-symbolic",
                            valign=Gtk.Align.CENTER)
            rm.add_css_class("flat")
            rm.set_tooltip_text("Remove this extension from the list")
            rm.connect("clicked", lambda _b, e=ext: self._remove_ext(e))
            row.add_suffix(rm)
        self._ext_group.add(row)
        self._ext_rows[ext] = row

    def _remove_ext(self, ext):
        self._custom_exts.remove(ext)
        write_extensions(self._custom_exts)
        self._ext_group.remove(self._ext_rows.pop(ext))

    def _add_ext_dialog(self, _btn):
        entry = Adw.EntryRow(title="Extension (e.g. pdf or .flac)")
        form = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        form.add_css_class("boxed-list")
        form.append(entry)

        dialog = Adw.AlertDialog(
            heading="Add File Extension",
            body="The extension is matched to its file type through the "
                 "shared MIME database.")
        dialog.set_extra_child(form)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("add", "Add")
        dialog.set_default_response("add")
        dialog.set_response_appearance("add",
                                       Adw.ResponseAppearance.SUGGESTED)

        def on_response(_d, resp):
            if resp != "add":
                return
            ext = entry.get_text().strip().lstrip(".").lower()
            if not re.fullmatch(r"[a-z0-9]{1,10}", ext):
                self.win.toast("Extensions are 1–10 letters or digits")
                return
            if ext in self._ext_rows:
                self.win.toast(f".{ext} is already listed")
                return
            self._custom_exts.append(ext)
            write_extensions(self._custom_exts)
            self._add_ext_row(ext, custom=True)
            if not _ext_content_type(ext):
                self.win.toast(f".{ext} added — no application claims "
                               "this file type yet")

        dialog.connect("response", on_response)
        dialog.present(self.win)
