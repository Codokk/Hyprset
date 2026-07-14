"""Keybinds page: browse and search the live compositor binds, and manage
custom launch shortcuts.

Reading is parser-agnostic — `hyprctl -j binds` reflects whatever the
config (classic or Lua) registered, including binds added at runtime. On
the Lua fork dispatchers show up as opaque `__lua` callbacks, so the
description is the primary label wherever one exists.

Custom shortcuts are only offered on the classic parser: they're applied
live with `hyprctl keyword bind` and persisted to a dedicated conf file
sourced from hyprland.conf (the source line is added on first use). The
Lua fork routes binds through themes instead, so there the section is a
pointer, not a form.
"""

import json
import os

from gi.repository import Adw, Gtk

from .. import ui
from ..paths import CONFIG_HOME
from ..shell import sh
from ..system import (classic_parser, ensure_sourced, read_managed_conf,
                      run_async, write_managed_conf)

BINDS_FILE = os.path.join(CONFIG_HOME, "hypr", "hyprset-binds.conf")

# hyprctl modmask bits → display names, most significant mods first.
MODS = [(64, "Super"), (4, "Ctrl"), (8, "Alt"), (1, "Shift"),
        (2, "Caps"), (16, "Mod2"), (32, "Mod3"), (128, "AltGr")]

KEY_NAMES = {
    "mouse:272": "Left Click", "mouse:273": "Right Click",
    "mouse:274": "Middle Click", "mouse_down": "Scroll Down",
    "mouse_up": "Scroll Up",
}


def _mod_names(mask: int) -> list:
    return [name for bit, name in MODS if mask & bit]


def _key_name(b: dict) -> str:
    key = b.get("key", "")
    if not key and b.get("keycode"):
        return f"code {b['keycode']}"
    key = KEY_NAMES.get(key, key)
    return key if len(key) > 1 else key.upper()


def _action_text(b: dict) -> str:
    if b.get("has_description") and b.get("description"):
        return b["description"]
    dsp = b.get("dispatcher", "")
    if dsp == "__lua":
        return "Lua config action"
    arg = b.get("arg", "")
    return f"{dsp} {arg}".strip() or "(no action)"


def get_binds() -> list:
    """Live binds as display dicts, sorted by modifier count then key."""
    try:
        raw = json.loads(sh(["hyprctl", "-j", "binds"]).stdout)
    except (ValueError, OSError):
        return []
    binds = []
    for b in raw:
        mods = _mod_names(b.get("modmask", 0))
        key = _key_name(b)
        if not key:
            continue
        dsp = b.get("dispatcher", "")
        # "__lua 42" is an internal callback id, not useful as a subtitle
        raw = ("" if dsp == "__lua"
               else f"{dsp} {b.get('arg', '')}".strip())
        binds.append({
            "keys": mods + [key],
            "action": _action_text(b),
            "raw": raw,
            "submap": b.get("submap", ""),
            "mouse": b.get("mouse", False),
        })
    binds.sort(key=lambda x: (len(x["keys"]), x["keys"]))
    return binds


# ── classic-parser custom binds ──────────────────────────────────────────────

def read_custom() -> list:
    """[(mods, key, command)] from the managed binds file."""
    return read_managed_conf(
        BINDS_FILE,
        r"^bind\s*=\s*([^,]*),\s*([^,]+),\s*exec\s*,\s*(.+)$")


def write_custom(entries: list):
    write_managed_conf(BINDS_FILE, "Custom keybinds written by Hyprset",
                       "bind = {}, {}, exec, {}", entries)


# ── page ─────────────────────────────────────────────────────────────────────

class KeybindsPage(Gtk.Box):
    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.win = win

        self._search = Gtk.SearchEntry(
            placeholder_text="Search shortcuts", hexpand=True)
        self._search.connect("search-changed", self._filter)
        bar = Gtk.Box(spacing=8, margin_top=12, margin_bottom=6,
                      margin_start=16, margin_end=16)
        bar.append(self._search)
        self.append(bar)

        self.prefs = Adw.PreferencesPage()
        self.custom_group = self._custom_group()
        self.prefs.add(self.custom_group)
        self.binds_group = Adw.PreferencesGroup(
            title="Active shortcuts",
            description="Everything the compositor is listening for "
                        "right now")
        self.prefs.add(self.binds_group)
        self._rows = ui.RowSet(self.binds_group)
        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_child(self.prefs)
        self.append(scroll)

        self._spinner_row = Adw.ActionRow(title="Reading shortcuts…")
        self.binds_group.add(self._spinner_row)
        run_async(get_binds, self._fill)

    def refresh(self):
        self._rows.clear()
        run_async(get_binds, self._fill)

    def theme_switched(self):
        self.refresh()

    def _fill(self, binds):
        if self._spinner_row is not None:
            self.binds_group.remove(self._spinner_row)
            self._spinner_row = None
        for b in binds or []:
            title = b["action"]
            if b["submap"]:
                title += f"  ·  {b['submap']} mode"
            row = Adw.ActionRow(title=title, subtitle=b["raw"] or None)
            keys = Gtk.Box(spacing=4, valign=Gtk.Align.CENTER)
            for part in b["keys"]:
                cap = Gtk.Label(label=part)
                cap.add_css_class("keycap")
                keys.append(cap)
            row.add_suffix(keys)
            row.search_text = (" ".join(b["keys"]) + " " + b["action"]
                               + " " + b["raw"]).lower()
            self._rows.add(row)
        self._filter(self._search)

    def _filter(self, entry):
        query = entry.get_text().strip().lower().split()
        for row in self._rows:
            row.set_visible(all(t in row.search_text for t in query))

    # ── custom shortcuts ─────────────────────────────────────────────────────

    def _custom_group(self):
        g = Adw.PreferencesGroup(title="Custom shortcuts")
        if not classic_parser():
            g.set_description(
                "This Hyprland uses the Lua config: shortcuts are managed "
                "by the active theme's hypr-conf.lua")
            return g
        g.set_description("Launch commands with your own key combination "
                          "— applied instantly and kept across restarts")
        add = Gtk.Button(icon_name="list-add-symbolic",
                         valign=Gtk.Align.CENTER)
        add.add_css_class("flat")
        add.connect("clicked", self._add_dialog)
        g.set_header_suffix(add)
        self._custom_rows = ui.RowSet(g)
        self._render_custom()
        return g

    def _render_custom(self):
        self._custom_rows.clear()
        entries = read_custom()
        if not entries:
            self._custom_rows.add(Adw.ActionRow(
                title="No custom shortcuts yet",
                subtitle="Use + to bind a command to a key combination"))
            return
        for mods, key, cmd in entries:
            row = Adw.ActionRow(title=cmd, subtitle=f"{mods} + {key}"
                                if mods else key)
            row.add_suffix(ui.trash_button(self._remove_custom,
                                           mods, key))
            self._custom_rows.add(row)

    def _remove_custom(self, _btn, mods, key):
        entries = [e for e in read_custom() if (e[0], e[1]) != (mods, key)]
        write_custom(entries)
        sh(["hyprctl", "keyword", "unbind", f"{mods}, {key}"])
        self._render_custom()
        self.refresh()
        self.win.toast("Shortcut removed")

    def _add_dialog(self, _btn):
        g = Adw.PreferencesGroup(
            description="Modifiers use Hyprland names (SUPER, SHIFT, "
                        "CTRL, ALT), separated by spaces")
        mods_row = Adw.EntryRow(title="Modifiers", text="SUPER")
        key_row = Adw.EntryRow(title="Key")
        cmd_row = Adw.EntryRow(title="Command")
        for r in (mods_row, key_row, cmd_row):
            g.add(r)

        def on_add(dialog):
            mods = mods_row.get_text().strip().upper()
            key = key_row.get_text().strip()
            cmd = cmd_row.get_text().strip()
            if not key or not cmd:
                self.win.toast("A key and a command are required")
                return
            entries = read_custom()
            entries.append((mods, key, cmd))
            write_custom(entries)
            ensure_sourced(BINDS_FILE, "Custom keybinds managed by Hyprset")
            sh(["hyprctl", "keyword", "bind",
                f"{mods}, {key}, exec, {cmd}"])
            dialog.close()
            self._render_custom()
            self.refresh()
            self.win.toast(f"Bound {mods + ' + ' if mods else ''}{key}")

        ui.form_dialog(self.win, "Add shortcut", [g], "Add", on_add)
