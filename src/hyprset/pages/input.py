"""Input page: keyboard layout, mouse/touchpad, gestures, cursor and
per-device overrides.

Gesture and per-device state can't be read back from Hyprland, so those
rows show the active theme's persisted values (hypr-settings.conf) over
the base-config defaults; the cursor theme comes from gsettings.
"""

import json
import os
import re
import xml.etree.ElementTree as ET

from gi.repository import Adw, GLib, Gtk

from ..confs import active_theme, read_hypr_settings
from ..hypr_schema import (ACCEL_PROFILES, CURSOR_OPTIONS, GESTURE_OPTIONS,
                           INPUT_SCHEMA)
from ..system import (apply_cursor_live, apply_gesture_live, get_option, sh)
from .settings_base import SchemaSettingsPage

XKB_RULES = "/usr/share/X11/xkb/rules/evdev.xml"
ICON_DIRS = ("~/.icons", "~/.local/share/icons", "/usr/share/icons")

# Overrides offered per pointer device: (option, label, subtitle, kind,
# extra, default). Defaults match Hyprland's own.
DEVICE_OPTIONS = [
    ("enabled",        "Enabled",              None,          "bool",  None, True),
    ("sensitivity",    "Sensitivity",          "-1.0 to 1.0", "float", (-1.0, 1.0, 0.1), 0.0),
    ("accel_profile",  "Acceleration profile", None,          "combo", ACCEL_PROFILES, ""),
    ("natural_scroll", "Natural scrolling",    None,          "bool",  None, False),
    ("left_handed",    "Left handed",          None,          "bool",  None, False),
    ("scroll_factor",  "Scroll speed",         "Multiplier",  "float", (0.1, 3.0, 0.1), 1.0),
]


def _xkb_layouts() -> list:
    """[(code, description, [(variant_code, variant_desc), ...])] from the
    system XKB registry, sorted by description."""
    try:
        root = ET.parse(XKB_RULES).getroot()
    except (OSError, ET.ParseError):
        return [("us", "English (US)", [])]
    layouts = []
    for layout in root.iterfind("layoutList/layout"):
        code = layout.findtext("configItem/name")
        if not code:
            continue
        desc = layout.findtext("configItem/description") or code
        variants = []
        for var in layout.iterfind("variantList/variant"):
            vcode = var.findtext("configItem/name")
            if vcode:
                variants.append(
                    (vcode, var.findtext("configItem/description") or vcode))
        variants.sort(key=lambda v: v[1])
        layouts.append((code, desc, variants))
    return sorted(layouts, key=lambda l: l[1])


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


def _pointer_devices() -> list:
    """Pointer names from `hyprctl -j devices`. Consumer-control interfaces
    keyboards expose as pseudo-mice are filtered out."""
    try:
        mice = json.loads(sh(["hyprctl", "-j", "devices"]).stdout)["mice"]
    except (json.JSONDecodeError, TypeError, KeyError):
        return []
    return [m["name"] for m in mice if "consumer-control" not in m["name"]]


def _parse_value(raw: str):
    raw = raw.strip('"')
    if raw in ("true", "false"):
        return raw == "true"
    try:
        return float(raw) if "." in raw else int(raw)
    except ValueError:
        return raw


def _saved_devices(theme: str) -> dict:
    """(device, option) -> value from the theme's device[...] lines."""
    saved = {}
    for key, val in read_hypr_settings(theme).items():
        m = re.match(r"^device\[(.+)\]:(\w+)$", key)
        if m:
            saved[(m.group(1), m.group(2))] = _parse_value(val)
    return saved


def _current_cursor():
    """(theme, size) from gsettings — the closest thing to a live query."""
    theme = sh(["gsettings", "get", "org.gnome.desktop.interface",
                "cursor-theme"]).stdout.strip().strip("'")
    try:
        size = int(sh(["gsettings", "get", "org.gnome.desktop.interface",
                       "cursor-size"]).stdout.strip())
    except ValueError:
        size = 24
    return theme or os.environ.get("HYPRCURSOR_THEME", "Adwaita"), size


def _searchable(row):
    row.set_enable_search(True)
    row.set_expression(
        Gtk.PropertyExpression.new(Gtk.StringObject, None, "string"))


class InputPage(SchemaSettingsPage):
    def __init__(self, win):
        self._layouts = _xkb_layouts()
        self._themes = []
        self.layout_row = None
        self.variant_row = None
        self.swipe_row = None
        self.fingers_row = None
        self.cursor_theme_row = None
        self.cursor_size_row = None
        self.device_rows = {}   # (device, option) -> (row, kind, extra, default)
        super().__init__(win, [self._layout_group] + INPUT_SCHEMA +
                              [self._gestures_group, self._cursor_group,
                               self._devices_group])

    # ── keyboard layout ──────────────────────────────────────────────────────

    def _layout_group(self):
        current = get_option("input:kb_layout")
        if current is None or not self._layouts:
            return None
        idx = self._layout_index(str(current[1]).split(",")[0].strip())
        variant = get_option("input:kb_variant")
        cur_variant = str(variant[1]).split(",")[0].strip() if variant else ""

        group = Adw.PreferencesGroup(title="Keyboard Layout")

        self.layout_row = Adw.ComboRow(title="Layout")
        self.layout_row.set_model(Gtk.StringList.new(
            [f"{desc}  ·  {code}" for code, desc, _v in self._layouts]))
        _searchable(self.layout_row)
        self.layout_row.set_selected(idx)
        self.layout_row.connect("notify::selected", self._layout_selected)
        group.add(self.layout_row)

        self.variant_row = Adw.ComboRow(title="Variant")
        self._fill_variants(idx, cur_variant)
        self.variant_row.connect("notify::selected", self._variant_selected)
        group.add(self.variant_row)

        group.add(Adw.EntryRow(title="Type here to test the layout"))
        return group

    def _layout_index(self, code):
        for i, (c, _desc, _variants) in enumerate(self._layouts):
            if c == code:
                return i
        return 0

    def _fill_variants(self, layout_idx, select_code):
        variants = self._layouts[layout_idx][2]
        self.variant_row.set_model(Gtk.StringList.new(
            ["Default"] + [desc for _c, desc in variants]))
        self.variant_row.set_selected(
            next((i + 1 for i, (c, _d) in enumerate(variants)
                  if c == select_code), 0))

    def _layout_selected(self, row, _p):
        if self._loading:
            return
        self._loading = True
        self._fill_variants(row.get_selected(), "")
        self._loading = False
        self._changed("input:kb_variant", "")
        self._changed("input:kb_layout", self._layouts[row.get_selected()][0])

    def _variant_selected(self, row, _p):
        if self._loading:
            return
        variants = self._layouts[self.layout_row.get_selected()][2]
        sel = row.get_selected()
        self._changed("input:kb_variant", variants[sel - 1][0] if sel else "")

    # ── gestures ─────────────────────────────────────────────────────────────

    def _gestures_group(self):
        group = Adw.PreferencesGroup(title="Gestures",
                                     description="Touchpad workspace swipe")
        enabled, fingers = self._saved_gesture()

        self.swipe_row = Adw.SwitchRow(
            title="Workspace swipe",
            subtitle="Swipe horizontally to switch workspaces")
        self.swipe_row.set_active(enabled)
        self.swipe_row.connect("notify::active",
                               lambda r, _p: self._gesture_changed())
        group.add(self.swipe_row)

        self.fingers_row = Adw.SpinRow.new_with_range(3, 5, 1)
        self.fingers_row.set_title("Swipe fingers")
        self.fingers_row.set_value(fingers)
        self.fingers_row.connect("notify::value",
                                 lambda r, _p: self._gesture_changed())
        group.add(self.fingers_row)

        self._add_rows(group, GESTURE_OPTIONS)
        return group

    def _saved_gesture(self):
        """(enabled, fingers) from the theme's persisted gesture line;
        the base config's 3-finger swipe is the fallback."""
        raw = read_hypr_settings(active_theme()).get("gesture", "").strip('"')
        if raw == "off":
            return False, 3
        m = re.match(r"^(\d+),", raw)
        return True, min(max(int(m.group(1)), 3), 5) if m else 3

    def _gesture_changed(self):
        if self._loading:
            return
        enabled = self.swipe_row.get_active()
        fingers = int(self.fingers_row.get_value())
        apply_gesture_live(fingers, enabled)
        self.pending["gesture"] = (f"{fingers},horizontal,workspace"
                                   if enabled else "off")
        self._update_buttons()

    # ── cursor ───────────────────────────────────────────────────────────────

    def _cursor_group(self):
        group = Adw.PreferencesGroup(
            title="Cursor",
            description="Theme and size cover Hyprland and GTK apps")
        self._themes = _cursor_themes()
        theme, size = _current_cursor()
        if self._themes:
            self.cursor_theme_row = Adw.ComboRow(title="Cursor theme")
            self.cursor_theme_row.set_model(Gtk.StringList.new(self._themes))
            _searchable(self.cursor_theme_row)
            if theme in self._themes:
                self.cursor_theme_row.set_selected(self._themes.index(theme))
            self.cursor_theme_row.connect(
                "notify::selected", lambda r, _p: self._cursor_changed())
            group.add(self.cursor_theme_row)

            self.cursor_size_row = Adw.SpinRow.new_with_range(16, 72, 2)
            self.cursor_size_row.set_title("Cursor size")
            self.cursor_size_row.set_value(size)
            self.cursor_size_row.connect(
                "notify::value", lambda r, _p: self._cursor_changed())
            group.add(self.cursor_size_row)
        if not self._add_rows(group, CURSOR_OPTIONS) and not self._themes:
            return None
        return group

    def _cursor_changed(self):
        if self._loading:
            return
        theme = self._themes[self.cursor_theme_row.get_selected()]
        size = int(self.cursor_size_row.get_value())
        apply_cursor_live(theme, size)
        self.pending["setcursor"] = f"{theme} {size}"
        self._update_buttons()

    # ── per-device overrides ─────────────────────────────────────────────────

    def _devices_group(self):
        devices = _pointer_devices()
        if not devices:
            return None
        group = Adw.PreferencesGroup(
            title="Per-device Settings",
            description="Overrides for individual pointers; untouched "
                        "options follow the Mouse/Touchpad sections")
        saved = _saved_devices(active_theme())
        for name in devices:
            exp = Adw.ExpanderRow(title=name)
            exp.set_subtitle("Touchpad" if "touchpad" in name else "Mouse")
            for opt, label, subtitle, kind, extra, default in DEVICE_OPTIONS:
                row = self._make_row(f"device[{name}]:{opt}", label,
                                     subtitle, kind, extra,
                                     saved.get((name, opt), default))
                exp.add_row(row)
                self.device_rows[(name, opt)] = (row, kind, extra, default)
            group.add(exp)
        return group

    # ── refresh after revert / theme switch ──────────────────────────────────

    def _refresh_values(self):
        super()._refresh_values()
        self._loading = True
        if self.layout_row is not None:
            current = get_option("input:kb_layout")
            if current is not None:
                idx = self._layout_index(
                    str(current[1]).split(",")[0].strip())
                self.layout_row.set_selected(idx)
                variant = get_option("input:kb_variant")
                self._fill_variants(
                    idx,
                    str(variant[1]).split(",")[0].strip() if variant else "")
        if self.swipe_row is not None:
            enabled, fingers = self._saved_gesture()
            self.swipe_row.set_active(enabled)
            self.fingers_row.set_value(fingers)
        if self.cursor_theme_row is not None:
            theme, size = _current_cursor()
            if theme in self._themes:
                self.cursor_theme_row.set_selected(self._themes.index(theme))
            self.cursor_size_row.set_value(size)
        saved = _saved_devices(active_theme())
        for (name, opt), (row, kind, extra, default) in \
                self.device_rows.items():
            self._set_row_value(row, kind, extra,
                                saved.get((name, opt), default))
        self._loading = False
        return GLib.SOURCE_REMOVE
