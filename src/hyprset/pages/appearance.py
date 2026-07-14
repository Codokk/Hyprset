"""Appearance page: color scheme, GTK/icon/font theming, cursor theme
and size + Hyprland compositor look & feel."""

import os

from gi.repository import Adw, Gtk, Pango

from .. import ui
from ..hypr_schema import HYPRLAND_SCHEMA
from ..paths import HOME
from ..shell import sh
from ..system import apply_cursor_live, gsettings_interface, run_async
from .settings_base import SchemaSettingsPage

INTERFACE = "org.gnome.desktop.interface"
ICON_DIRS = ("~/.icons", "~/.local/share/icons", "/usr/share/icons")


def _list_gtk_themes() -> list:
    """Directories under the theme paths that ship a GTK 3/4 style."""
    found = {"Adwaita"}
    for base in ("/usr/share/themes", os.path.join(HOME, ".themes"),
                 os.path.join(HOME, ".local/share/themes")):
        try:
            names = os.listdir(base)
        except OSError:
            continue
        for name in names:
            d = os.path.join(base, name)
            if (os.path.isdir(os.path.join(d, "gtk-3.0"))
                    or os.path.isdir(os.path.join(d, "gtk-4.0"))):
                found.add(name)
    return sorted(found)


def _list_icon_themes() -> list:
    """Icon themes: index.theme plus at least one non-cursor directory
    (pure cursor themes live in the same paths)."""
    found = set()
    for base in ("/usr/share/icons", os.path.join(HOME, ".icons"),
                 os.path.join(HOME, ".local/share/icons")):
        try:
            names = os.listdir(base)
        except OSError:
            continue
        for name in names:
            d = os.path.join(base, name)
            if not os.path.isfile(os.path.join(d, "index.theme")):
                continue
            try:
                subdirs = [s for s in os.listdir(d)
                           if os.path.isdir(os.path.join(d, s))]
            except OSError:
                continue
            if any(s != "cursors" for s in subdirs):
                found.add(name)
    return sorted(found - {"default", "hicolor", "locolor"})


def _cursor_themes() -> list:
    """Icon-dir themes usable with `hyprctl setcursor` — hyprcursor themes
    (manifest.hl/.toml) plus classic XCursor themes (cursors/ dir)."""
    themes = []
    for base in ICON_DIRS:
        base = os.path.expanduser(base)
        try:
            entries = os.listdir(base)
        except OSError:
            continue
        for entry in entries:
            d = os.path.join(base, entry)
            if entry not in themes and (
                    os.path.isfile(os.path.join(d, "manifest.hl"))
                    or os.path.isfile(os.path.join(d, "manifest.toml"))
                    or os.path.isdir(os.path.join(d, "cursors"))):
                themes.append(entry)
    return sorted(themes, key=str.lower)


def _current_cursor():
    """(theme, size) from gsettings — the closest thing to a live query."""
    gs = gsettings_interface()
    theme = gs.get("cursor-theme", "")
    try:
        size = int(gs.get("cursor-size", ""))
    except ValueError:
        size = 24
    return theme or os.environ.get("HYPRCURSOR_THEME", "Adwaita"), size


class AppearancePage(SchemaSettingsPage):
    def __init__(self, win):
        gs = gsettings_interface()

        dark_group = Adw.PreferencesGroup(
            title="Color Scheme",
            description="Sets the system color scheme "
                        "(GTK apps follow via the desktop portal).")
        dark_row = Adw.SwitchRow(title="Dark mode",
                                 subtitle="prefer-dark color scheme")
        dark_row.set_active(gs.get("color-scheme") != "prefer-light")
        dark_group.add(dark_row)

        gtk_group = Adw.PreferencesGroup(
            title="Widgets, Icons and Fonts",
            description="Desktop-wide GTK theming (gsettings — applies "
                        "immediately, independent of the Hyprland theme).")
        theme_row, _ = ui.combo_row("GTK theme", _list_gtk_themes(),
                                    gs.get("gtk-theme", ""),
                                    subtitle="Legacy GTK 3 apps")
        gtk_group.add(theme_row)
        icon_row, _ = ui.combo_row("Icon theme", _list_icon_themes(),
                                   gs.get("icon-theme", ""))
        gtk_group.add(icon_row)
        font_row, font_btn = self._font_row("Interface font",
                                            gs.get("font-name", ""))
        gtk_group.add(font_row)
        mono_row, mono_btn = self._font_row(
            "Monospace font", gs.get("monospace-font-name", ""))
        gtk_group.add(mono_row)

        cursor_group = None
        self._cursor_themes = _cursor_themes()
        if self._cursor_themes:
            theme, size = _current_cursor()
            cursor_group = Adw.PreferencesGroup(
                title="Cursor",
                description="Theme and size cover Hyprland, hyprcursor "
                            "and GTK apps")
            self.cursor_theme_row, self._cursor_themes = ui.combo_row(
                "Cursor theme", self._cursor_themes, theme, search=True,
                on_select=lambda _t: self._cursor_changed())
            cursor_group.add(self.cursor_theme_row)
            self.cursor_size_row = Adw.SpinRow.new_with_range(16, 72, 2)
            self.cursor_size_row.set_title("Cursor size")
            self.cursor_size_row.set_value(size)
            cursor_group.add(self.cursor_size_row)

        super().__init__(win, HYPRLAND_SCHEMA,
                         extra_groups=[g for g in (dark_group, gtk_group,
                                                   cursor_group)
                                       if g is not None])

        if cursor_group is not None:
            self.cursor_size_row.connect(
                "notify::value", lambda r, _p: self._cursor_changed())

        dark_row.connect("notify::active", self._toggle_scheme)
        theme_row.connect("notify::selected",
                          lambda r, _p: self._set_gsetting(
                              "gtk-theme", r.get_selected_item().get_string()))
        icon_row.connect("notify::selected",
                         lambda r, _p: self._set_gsetting(
                             "icon-theme", r.get_selected_item().get_string()))
        font_btn.connect("notify::font-desc",
                         lambda b, _p: self._set_gsetting(
                             "font-name", b.get_font_desc().to_string()))
        mono_btn.connect("notify::font-desc",
                         lambda b, _p: self._set_gsetting(
                             "monospace-font-name",
                             b.get_font_desc().to_string()))

    @staticmethod
    def _font_row(title, current):
        row = Adw.ActionRow(title=title)
        btn = Gtk.FontDialogButton(dialog=Gtk.FontDialog(),
                                   valign=Gtk.Align.CENTER)
        if current:
            btn.set_font_desc(Pango.FontDescription.from_string(current))
        row.add_suffix(btn)
        return row, btn

    def _set_gsetting(self, key, value):
        sh(["gsettings", "set", INTERFACE, key, value])
        self.win.toast(f"{key}: {value}")

    def _toggle_scheme(self, row, _p):
        scheme = "prefer-dark" if row.get_active() else "prefer-light"
        self._set_gsetting("color-scheme", scheme)

    def _cursor_changed(self):
        if self._loading:
            return
        theme = self._cursor_themes[self.cursor_theme_row.get_selected()]
        size = int(self.cursor_size_row.get_value())
        # Show the wait cursor while applying, then drop back to the
        # default: an idle pointer keeps its already-loaded image, so
        # the shape round-trip is what makes the new theme/size show up
        # immediately instead of on the next natural cursor change.
        self.win.set_cursor_from_name("wait")
        run_async(lambda: apply_cursor_live(theme, size),
                  lambda _r: self.win.set_cursor(None))
        self.pending["setcursor"] = f"{theme} {size}"
        self._update_buttons()
