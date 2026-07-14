"""Environment page: session variables in ~/.config/environment.d.

Manages the same hyprset.conf the onboarding wizard writes — systemd
imports it at login, so every change here applies at the next login.
The wizard's Wayland preset groups show as switches (on = every pair in
the group is set to its preset value); anything else in the file is
listed as a custom variable.
"""

import re

from gi.repository import Adw, Gtk

from .. import ui
from ..onboarding import ENV_FILE, ENV_GROUPS, write_env

_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def read_env() -> dict:
    pairs = {}
    try:
        with open(ENV_FILE) as f:
            for line in f:
                s = line.strip()
                if s and not s.startswith("#") and "=" in s:
                    k, _, v = s.partition("=")
                    pairs[k.strip()] = v.strip()
    except OSError:
        pass
    return pairs


def _preset_keys() -> set:
    keys = set()
    for _t, _s, pairs in ENV_GROUPS:
        keys |= pairs.keys()
    return keys


class EnvironmentPage(Gtk.Box):
    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.win = win
        self.env = read_env()

        self.prefs = Adw.PreferencesPage()
        self.prefs.add(self._presets_group())
        self.custom_group = self._custom_group()
        self.prefs.add(self.custom_group)
        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_child(self.prefs)
        self.append(scroll)

    def _save(self):
        write_env(self.env)
        self.win.toast("Saved — applies at your next login")

    # ── preset groups (shared with onboarding) ───────────────────────────────

    def _presets_group(self):
        g = Adw.PreferencesGroup(
            title="Wayland presets",
            description="The recommended variable sets from first-run "
                        "setup — stored in ~/.config/environment.d")
        for title, subtitle, pairs in ENV_GROUPS:
            active = all(self.env.get(k) == v for k, v in pairs.items())
            row = Adw.SwitchRow(title=title, subtitle=subtitle,
                                active=active)
            row.connect("notify::active", self._preset_toggled, pairs)
            g.add(row)
        return g

    def _preset_toggled(self, row, _pspec, pairs):
        if row.get_active():
            self.env.update(pairs)
        else:
            for k in pairs:
                self.env.pop(k, None)
        self._save()

    # ── custom variables ─────────────────────────────────────────────────────

    def _custom_group(self):
        g = Adw.PreferencesGroup(
            title="Custom variables",
            description="Anything else exported to the session")
        self.add_entry = Adw.EntryRow(title="Add variable (NAME=value)")
        self.add_entry.set_show_apply_button(True)
        self.add_entry.connect("apply", self._added)
        # Entry first so re-renders keep a stable order (rows can only be
        # appended to a PreferencesGroup).
        g.add(self.add_entry)
        self._custom_rows = ui.RowSet(g)
        self._render_custom()
        return g

    def _render_custom(self):
        self._custom_rows.clear()
        preset = _preset_keys()
        for key in sorted(self.env):
            if key in preset:
                continue
            row = Adw.ActionRow(title=key, subtitle=self.env[key])
            row.add_suffix(ui.trash_button(self._removed, key))
            self._custom_rows.add(row)

    def _added(self, entry):
        text = entry.get_text().strip()
        name, _, value = text.partition("=")
        name = name.strip()
        if not _NAME.match(name) or not value:
            self.win.toast("Use NAME=value (letters, digits, _)")
            return
        self.env[name] = value.strip()
        entry.set_text("")
        self._save()
        self._render_custom()

    def _removed(self, _btn, key):
        self.env.pop(key, None)
        self._save()
        self._render_custom()
