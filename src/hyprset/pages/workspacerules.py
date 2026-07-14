"""Workspace Rules page: persistent workspaces and monitor binding.

Unlike window rules, the compositor reports these live
(`hyprctl -j workspacerules`), so the page shows everything that's
loaded — theme rules included — and manages its own additions in a
sourced conf file on the classic parser, applied instantly via
`hyprctl keyword workspace`. Removals of managed rules land at the next
reload; rules from other sources are read-only.
"""

import json
import os
import re

from gi.repository import Adw, Gtk

from .. import ui
from ..paths import CONFIG_HOME
from ..shell import sh
from ..system import (classic_parser, ensure_sourced, read_managed_conf,
                      run_async, write_managed_conf)

WS_FILE = os.path.join(CONFIG_HOME, "hypr", "hyprset-workspaces.conf")


def live_rules() -> list:
    """[(workspace, "prop, prop…")] from the compositor."""
    try:
        raw = json.loads(sh(["hyprctl", "-j", "workspacerules"]).stdout)
    except (ValueError, OSError):
        return []
    out = []
    for r in raw:
        props = []
        if r.get("monitor"):
            props.append(f"monitor {r['monitor']}")
        if r.get("persistent"):
            props.append("persistent")
        if r.get("default"):
            props.append("default")
        if r.get("defaultName"):
            props.append(f"name {r['defaultName']}")
        out.append((r.get("workspaceString", "?"),
                    ", ".join(props) or "no properties"))
    return out


def monitors() -> list:
    try:
        return [m["name"] for m in
                json.loads(sh(["hyprctl", "-j", "monitors"]).stdout)]
    except (ValueError, OSError, KeyError):
        return []


def read_managed() -> list:
    """[(workspace, rules-string)] from the managed file."""
    return read_managed_conf(
        WS_FILE, r"^workspace\s*=\s*([^,]+),\s*(.+)$")


def write_managed(rules: list):
    write_managed_conf(WS_FILE, "Workspace rules written by Hyprset",
                       "workspace = {}, {}", rules)


class WorkspaceRulesPage(Gtk.Box):
    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.win = win

        self.prefs = Adw.PreferencesPage()

        self.managed_group = Adw.PreferencesGroup(title="Your rules")
        self._managed_rows = ui.RowSet(self.managed_group)
        if classic_parser():
            self.managed_group.set_description(
                "Pin workspaces to monitors and keep them alive when "
                "empty; removals take effect at the next reload")
            add = Gtk.Button(icon_name="list-add-symbolic",
                             valign=Gtk.Align.CENTER)
            add.add_css_class("flat")
            add.connect("clicked", self._add_dialog)
            self.managed_group.set_header_suffix(add)
            self._render_managed()
        else:
            self.managed_group.set_description(
                "This Hyprland uses the Lua config: workspace rules are "
                "managed by the active theme's hypr-conf.lua")
        self.prefs.add(self.managed_group)

        self.live_group = Adw.PreferencesGroup(
            title="Active rules",
            description="Everything currently loaded, themes included")
        self.prefs.add(self.live_group)
        self._live_rows = ui.RowSet(self.live_group)

        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_child(self.prefs)
        self.append(scroll)
        self.refresh()

    def refresh(self):
        self._live_rows.clear()
        run_async(live_rules, self._fill_live)

    def theme_switched(self):
        self.refresh()

    def _fill_live(self, rules):
        if not rules:
            self._live_rows.add(
                Adw.ActionRow(title="No workspace rules are active"))
            return
        for ws, props in rules:
            self._live_rows.add(
                Adw.ActionRow(title=f"Workspace {ws}", subtitle=props))

    def _render_managed(self):
        self._managed_rows.clear()
        rules = read_managed()
        if not rules:
            self._managed_rows.add(Adw.ActionRow(
                title="No rules of your own yet",
                subtitle="Use + to bind a workspace to a monitor or make "
                         "it persistent"))
            return
        for i, (ws, opts) in enumerate(rules):
            row = Adw.ActionRow(title=f"Workspace {ws}", subtitle=opts)
            row.add_suffix(ui.trash_button(self._removed, i))
            self._managed_rows.add(row)

    def _removed(self, _btn, index):
        rules = read_managed()
        if index < len(rules):
            rules.pop(index)
            write_managed(rules)
            self.win.toast("Rule removed — takes effect at the next reload")
        self._render_managed()

    # ── add dialog ───────────────────────────────────────────────────────────

    def _add_dialog(self, _btn):
        g = Adw.PreferencesGroup()

        ws_row = Adw.EntryRow(title="Workspace (number or name:mail)")
        g.add(ws_row)

        mons = ["Any monitor"] + monitors()
        mon_row, _ = ui.combo_row("Bind to monitor", mons, None)
        g.add(mon_row)

        persist_row = Adw.SwitchRow(
            title="Persistent",
            subtitle="Keep the workspace alive even when empty")
        g.add(persist_row)
        default_row = Adw.SwitchRow(
            title="Default",
            subtitle="The workspace its monitor starts on")
        g.add(default_row)

        def on_add(dialog):
            ws = ws_row.get_text().strip()
            if not re.match(r"^(\d+|name:\S+)$", ws):
                self.win.toast("Workspace must be a number or name:…")
                return
            opts = []
            if mon_row.get_selected() > 0:
                opts.append(f"monitor:{mons[mon_row.get_selected()]}")
            if persist_row.get_active():
                opts.append("persistent:true")
            if default_row.get_active():
                opts.append("default:true")
            if not opts:
                self.win.toast("Pick at least one property")
                return
            opts = ", ".join(opts)
            rules = read_managed()
            rules.append((ws, opts))
            write_managed(rules)
            ensure_sourced(WS_FILE, "Workspace rules managed by Hyprset")
            sh(["hyprctl", "keyword", "workspace", f"{ws}, {opts}"])
            dialog.close()
            self._render_managed()
            self.refresh()
            self.win.toast(f"Rule added for workspace {ws}")

        ui.form_dialog(self.win, "Add workspace rule", [g], "Add",
                       on_add, width=440)
