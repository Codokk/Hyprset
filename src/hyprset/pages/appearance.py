"""Appearance page: color scheme, GTK/icon/font theming + Hyprland
compositor look & feel."""

import os

from gi.repository import Adw, Gtk, Pango

from ..hypr_schema import HYPRLAND_SCHEMA
from ..paths import HOME
from ..system import sh
from .settings_base import SchemaSettingsPage

INTERFACE = "org.gnome.desktop.interface"


def _gsetting(key: str) -> str:
    return sh(["gsettings", "get", INTERFACE, key]).stdout.strip().strip("'")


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


class AppearancePage(SchemaSettingsPage):
    def __init__(self, win):
        dark_group = Adw.PreferencesGroup(
            title="Color Scheme",
            description="Sets the system color scheme "
                        "(GTK apps follow via the desktop portal).")
        dark_row = Adw.SwitchRow(title="Dark mode",
                                 subtitle="prefer-dark color scheme")
        dark_row.set_active(_gsetting("color-scheme") != "prefer-light")
        dark_group.add(dark_row)

        gtk_group = Adw.PreferencesGroup(
            title="Widgets, Icons and Fonts",
            description="Desktop-wide GTK theming (gsettings — applies "
                        "immediately, independent of the Hyprland theme).")
        theme_row = self._theme_combo("GTK theme", "Legacy GTK 3 apps",
                                      _list_gtk_themes(),
                                      _gsetting("gtk-theme"))
        gtk_group.add(theme_row)
        icon_row = self._theme_combo("Icon theme", None,
                                     _list_icon_themes(),
                                     _gsetting("icon-theme"))
        gtk_group.add(icon_row)
        font_row, font_btn = self._font_row("Interface font",
                                            _gsetting("font-name"))
        gtk_group.add(font_row)
        mono_row, mono_btn = self._font_row("Monospace font",
                                            _gsetting("monospace-font-name"))
        gtk_group.add(mono_row)

        super().__init__(win, HYPRLAND_SCHEMA,
                         extra_groups=[dark_group, gtk_group])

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
    def _theme_combo(title, subtitle, choices, current):
        if current and current not in choices:
            choices = choices + [current]
        row = Adw.ComboRow(title=title)
        if subtitle:
            row.set_subtitle(subtitle)
        row.set_model(Gtk.StringList.new(choices))
        if current in choices:
            row.set_selected(choices.index(current))
        return row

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
