"""Autostart page: the programs `hyprset autostart run` launches at login.

The list itself is compositor-agnostic (autostart.json, see
hyprset/autostart.py); the page's only parser-specific bit is offering to
add the single exec-once hook line to a classic hyprland.conf. Lua-fork
setups get told what line to add instead — Hyprset never edits Lua
config.
"""

import os
import re

from gi.repository import Adw, Gio, Gtk

from .. import ui
from ..autostart import read_entries, write_entries
from ..paths import CONFIG_HOME

HYPRLAND_CONF = os.path.join(CONFIG_HOME, "hypr", "hyprland.conf")
HYPRLAND_LUA = os.path.join(CONFIG_HOME, "hypr", "hyprland.lua")
HOOK = "hyprset autostart run"
HOOK_LINE = f"exec-once = {HOOK}"


def _hook_present() -> bool:
    for path in (HYPRLAND_CONF, HYPRLAND_LUA):
        try:
            with open(path) as f:
                if HOOK in f.read():
                    return True
        except OSError:
            pass
    return False


def _clean_exec(cmdline: str) -> str:
    """Strip .desktop field codes (%u, %F, ...) from an Exec line."""
    return re.sub(r"\s+%[a-zA-Z]", "", cmdline or "").strip()


class AutostartPage(Gtk.Box):
    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.win = win

        self.prefs = Adw.PreferencesPage()
        self.hook_group = self._hook_group()
        if self.hook_group is not None:
            self.prefs.add(self.hook_group)

        self.group = Adw.PreferencesGroup(
            title="Login programs",
            description="Launched by `hyprset autostart run` when you "
                        "log in; changes take effect at the next login")
        add_app = Gtk.Button(icon_name="list-add-symbolic",
                             valign=Gtk.Align.CENTER, tooltip_text="Add "
                             "an installed application")
        add_app.add_css_class("flat")
        add_app.connect("clicked", self._app_picker)
        self.group.set_header_suffix(add_app)
        self.prefs.add(self.group)
        self._rows = ui.RowSet(self.group)

        entry_group = Adw.PreferencesGroup()
        self.cmd_entry = Adw.EntryRow(title="Add a custom command")
        self.cmd_entry.set_show_apply_button(True)
        self.cmd_entry.connect("apply", self._add_custom)
        entry_group.add(self.cmd_entry)
        self.prefs.add(entry_group)

        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_child(self.prefs)
        self.append(scroll)
        self._render()

    # ── hook status ──────────────────────────────────────────────────────────

    def _hook_group(self):
        if _hook_present():
            return None
        g = Adw.PreferencesGroup(title="Autostart hook")
        if os.path.isfile(HYPRLAND_CONF):
            row = Adw.ActionRow(
                title="Hyprland doesn't run this list yet",
                subtitle=f"Adds “{HOOK_LINE}” to hyprland.conf")
            ui.suffix_button(row, "Enable", self._add_hook,
                             style="suggested-action")
        else:
            row = Adw.ActionRow(
                title="Hyprland doesn't run this list yet",
                subtitle=f"Add “{HOOK_LINE}” to your Hyprland config "
                         "to launch these at login")
            row.add_prefix(Gtk.Image.new_from_icon_name(
                "dialog-information-symbolic"))
        g.add(row)
        return g

    def _add_hook(self, _btn):
        try:
            with open(HYPRLAND_CONF, "a") as f:
                f.write(f"\n# Login programs managed by Hyprset\n"
                        f"{HOOK_LINE}\n")
        except OSError as e:
            self.win.toast(f"Could not edit hyprland.conf: {e}")
            return
        self.prefs.remove(self.hook_group)
        self.hook_group = None
        self.win.toast("Autostart hook added — active from the next login")

    # ── entries ──────────────────────────────────────────────────────────────

    def _render(self):
        self._rows.clear()
        entries = read_entries()
        if not entries:
            self._rows.add(Adw.ActionRow(
                title="Nothing set to start at login",
                subtitle="Use + to pick an app, or add a command below"))
            return
        for i, e in enumerate(entries):
            row = Adw.ActionRow(title=e["command"])
            toggle = Gtk.Switch(active=e["enabled"],
                                valign=Gtk.Align.CENTER)
            toggle.connect("notify::active", self._toggled, i)
            row.add_suffix(toggle)
            row.set_activatable_widget(toggle)
            row.add_suffix(ui.trash_button(self._removed, i))
            self._rows.add(row)

    def _toggled(self, switch, _pspec, index):
        entries = read_entries()
        if index < len(entries):
            entries[index]["enabled"] = switch.get_active()
            write_entries(entries)

    def _removed(self, _btn, index):
        entries = read_entries()
        if index < len(entries):
            removed = entries.pop(index)
            write_entries(entries)
            self.win.toast(f"Removed {removed['command']}")
        self._render()

    def _add(self, command: str):
        command = command.strip()
        if not command:
            return
        entries = read_entries()
        if any(e["command"] == command for e in entries):
            self.win.toast("Already in the list")
            return
        entries.append({"command": command, "enabled": True})
        write_entries(entries)
        self._render()
        self.win.toast(f"{command} will start at login")

    def _add_custom(self, row):
        self._add(row.get_text())
        row.set_text("")

    # ── app picker ───────────────────────────────────────────────────────────

    def _app_picker(self, _btn):
        apps = sorted((a for a in Gio.AppInfo.get_all() if a.should_show()),
                      key=lambda a: (a.get_display_name() or "").lower())
        rows = []
        for app in apps:
            cmd = _clean_exec(app.get_commandline())
            if not cmd:
                continue
            row = Adw.ActionRow(title=app.get_display_name(),
                                subtitle=cmd, activatable=True)
            icon = app.get_icon()
            if icon is not None:
                row.add_prefix(Gtk.Image.new_from_gicon(icon))
            row.search_text = (app.get_display_name() or "").lower()
            row.app_cmd = cmd
            rows.append(row)

        def on_pick(dialog, row):
            self._add(row.app_cmd)
            dialog.close()

        ui.picker_dialog(self.win, "Add application",
                         "Search applications", rows, on_pick)
