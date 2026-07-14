"""Plugins page: hyprpm repositories and plugin toggles.

Everything shells out to hyprpm, which manages its own state under
~/.local/share/hyprpm — no root involved. Listing and toggling are fast;
adding a repository or updating compiles plugins, so those stream their
build output through ui.RunDialog. Enable/disable is followed by
`hyprpm reload` so the change is loaded immediately.
"""

import re
import shutil

from gi.repository import Adw, Gtk

from .. import ui
from ..shell import sh
from ..system import run_async

OFFICIAL_REPO = "https://github.com/hyprwm/hyprland-plugins"
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def list_plugins() -> list:
    """[{"name", "author", "plugins": [(plugin, enabled)]}] parsed from
    `hyprpm list`. None when hyprpm is missing."""
    if not shutil.which("hyprpm"):
        return None
    text = _ANSI.sub("", sh(["hyprpm", "list"]).stdout)
    repos = []
    plugin = ""
    for line in text.splitlines():
        m = re.match(r"\s*→\s*Repository\s+(\S+?)(?:\s+\(by\s+(.+)\))?:",
                     line)
        if m:
            repos.append({"name": m.group(1), "author": m.group(2) or "",
                          "plugins": []})
            continue
        m = re.match(r"\s*│\s*Plugin\s+(\S+)", line)
        if m:
            plugin = m.group(1)
            continue
        m = re.search(r"enabled:\s*(true|false)", line)
        if m and repos and plugin:
            repos[-1]["plugins"].append((plugin, m.group(1) == "true"))
            plugin = ""
    return repos


def _toggle(name: str, enable: bool) -> str:
    """Enable/disable + reload. Returns "" or an error message. Timeouts
    guard against hyprpm wedging on its state lock or a hidden prompt —
    a hang here would silently strand the worker thread forever."""
    r = sh(["hyprpm", "enable" if enable else "disable", name],
           timeout=60)
    out = _ANSI.sub("", (r.stdout or "") + (r.stderr or ""))
    if r.returncode != 0 or "error" in out.lower():
        return out.strip()[:180] or "hyprpm failed"
    sh(["hyprpm", "reload"], timeout=120)
    return ""


class PluginsPage(Gtk.Box):
    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.win = win

        self.prefs = Adw.PreferencesPage()
        self._groups = ui.RowSet(self.prefs)
        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_child(self.prefs)
        self.append(scroll)
        self.refresh()

    def refresh(self):
        self._groups.clear()
        g = Adw.PreferencesGroup()
        g.add(Adw.ActionRow(title="Asking hyprpm…"))
        self._groups.add(g)
        run_async(list_plugins, self._fill)

    def _fill(self, repos):
        self._groups.clear()
        if repos is None:
            g = Adw.PreferencesGroup()
            g.add(Adw.ActionRow(
                title="hyprpm is not installed",
                subtitle="It ships with Hyprland — this build seems to "
                         "not include it"))
            self._groups.add(g)
            return

        head = Adw.PreferencesGroup(
            title="Plugin repositories",
            description="Managed by hyprpm; builds run as your user")
        actions = Gtk.Box(spacing=6)
        update = Gtk.Button(label="Update All", valign=Gtk.Align.CENTER)
        update.connect("clicked", self._update_all)
        add = Gtk.Button(icon_name="list-add-symbolic",
                         valign=Gtk.Align.CENTER,
                         tooltip_text="Add a plugin repository")
        add.add_css_class("flat")
        add.connect("clicked", self._add_dialog)
        actions.append(update)
        actions.append(add)
        head.set_header_suffix(actions)

        if not repos:
            row = Adw.ActionRow(
                title="No plugin repositories yet",
                subtitle=f"Try the official set: {OFFICIAL_REPO}")
            head.add(row)
            self._groups.add(head)
            return
        self._groups.add(head)

        for repo in repos:
            g = Adw.PreferencesGroup()
            exp = Adw.ExpanderRow(
                title=repo["name"],
                subtitle=(f"by {repo['author']}" if repo["author"]
                          else None),
                expanded=True)
            exp.add_suffix(ui.trash_button(self._remove_repo,
                                           repo["name"]))
            for plugin, enabled in repo["plugins"]:
                row = Adw.SwitchRow(title=plugin, active=enabled)
                row.connect("notify::active", self._toggled, plugin)
                exp.add_row(row)
            g.add(exp)
            self._groups.add(g)

    # ── actions ──────────────────────────────────────────────────────────────

    def _toggled(self, row, _pspec, plugin):
        enable = row.get_active()

        def done(err):
            if err:
                self.win.toast(f"hyprpm: {err}")
                self.refresh()
            else:
                self.win.toast(f"{plugin} "
                               f"{'enabled' if enable else 'disabled'}")

        run_async(lambda: _toggle(plugin, enable), done)

    def _update_all(self, _btn):
        ui.RunDialog(self.win, "Updating plugins", ["hyprpm", "update"],
                     lambda _code: self.refresh())

    def _remove_repo(self, _btn, name):
        dialog = Adw.AlertDialog(
            heading=f"Remove {name}?",
            body="Its plugins are unloaded and their builds deleted; "
                 "adding the repository again rebuilds them.")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("remove", "Remove")
        dialog.set_response_appearance("remove",
                                       Adw.ResponseAppearance.DESTRUCTIVE)

        def response(_d, resp):
            if resp != "remove":
                return
            run_async(lambda: sh(["hyprpm", "remove", name]),
                      lambda _r: self.refresh())

        dialog.connect("response", response)
        dialog.present(self.win)

    def _add_dialog(self, _btn):
        g = Adw.PreferencesGroup(
            description="A git URL, e.g. the official "
                        "hyprwm/hyprland-plugins collection")
        url_row = Adw.EntryRow(title="Repository URL", text=OFFICIAL_REPO)
        g.add(url_row)

        def on_add(dialog):
            url = url_row.get_text().strip()
            if not url:
                return
            dialog.close()
            ui.RunDialog(self.win, "Building plugins",
                         ["hyprpm", "add", url],
                         lambda _code: self.refresh())

        ui.form_dialog(self.win, "Add plugin repository", [g],
                       "Add & Build", on_add, width=440)
