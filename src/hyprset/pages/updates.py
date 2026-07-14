"""Software Updates page: pacman repos, the AUR and Flatpak in one place.

Checking is read-only and safe: `checkupdates` (pacman-contrib) syncs to
a temp DB, the fallback `pacman -Qu` just compares against the last sync,
AUR helpers do their own -Qua, and `flatpak remote-ls --updates` hits the
remotes. Installing streams live output into a dialog — repo upgrades run
`pkexec pacman -Syu --noconfirm`, Flatpak updates run unprivileged. AUR
rebuilds are never run as root or headless; that button opens the user's
terminal with the helper instead.
"""

import os
import shutil

from gi.repository import Adw, Gtk

from .. import ui
from ..confs import read_defaults
from ..shell import hypr_env, sh, spawn
from ..system import run_async


def _repo_updates() -> tuple:
    """(lines, stale) — "name old -> new" per update. checkupdates when
    available (fresh sync), else pacman -Qu against the last -Sy."""
    if shutil.which("checkupdates"):
        r = sh(["checkupdates", "--nocolor"])
        # exit 2 = no updates, 1 = error (offline, no tmpdir, ...)
        if r.returncode == 1:
            return [], False
        return [ln for ln in r.stdout.splitlines() if ln.strip()], False
    r = sh(["pacman", "-Qu"])
    return [ln for ln in r.stdout.splitlines() if ln.strip()], True


def _aur_helper() -> str:
    for helper in ("paru", "yay"):
        if shutil.which(helper):
            return helper
    return ""


def _aur_updates(helper: str) -> list:
    if not helper:
        return []
    r = sh([helper, "-Qua"])
    return [ln for ln in r.stdout.splitlines() if ln.strip()]


def _flatpak_updates() -> list:
    """["Name (version)"] pending Flatpak app updates."""
    if not shutil.which("flatpak"):
        return []
    r = sh(["flatpak", "remote-ls", "--updates", "--app",
            "--columns=name,version"])
    out = []
    for ln in r.stdout.splitlines():
        parts = ln.split("\t")
        if parts and parts[0].strip():
            name = parts[0].strip()
            ver = parts[1].strip() if len(parts) > 1 else ""
            out.append(f"{name} ({ver})" if ver else name)
    return out


def _reboot_needed() -> bool:
    """The running kernel's modules vanish when pacman replaces the
    kernel — the standard Arch 'reboot required' signal."""
    return not os.path.isdir(f"/usr/lib/modules/{os.uname().release}")


def _check_all() -> dict:
    helper = _aur_helper()
    repo, stale = _repo_updates()
    return {"repo": repo, "stale": stale, "helper": helper,
            "aur": _aur_updates(helper), "flatpak": _flatpak_updates(),
            "reboot": _reboot_needed()}


# ── page ─────────────────────────────────────────────────────────────────────

class UpdatesPage(Gtk.Box):
    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.win = win

        refresh = Gtk.Button(label="Check for Updates")
        refresh.connect("clicked", lambda _b: self.refresh())
        self.append(ui.action_bar(
            "Checking is read-only; installing asks for authorization.",
            refresh))

        self.prefs = Adw.PreferencesPage()
        self._groups = ui.RowSet(self.prefs)
        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_child(self.prefs)
        self.append(scroll)
        self.refresh()

    def refresh(self):
        self._groups.clear()
        g = Adw.PreferencesGroup()
        g.add(Adw.ActionRow(title="Checking for updates…",
                            subtitle="Repositories, AUR and Flatpak"))
        self._groups.add(g)
        run_async(_check_all, self._fill)

    def _fill(self, st):
        self._groups.clear()
        if st is None:
            g = Adw.PreferencesGroup()
            g.add(Adw.ActionRow(title="Update check failed"))
            self._groups.add(g)
            return
        self.st = st
        if st["reboot"]:
            self._groups.add(self._reboot_group())
        self._groups.add(self._repo_group(st))
        if st["helper"]:
            self._groups.add(self._aur_group(st))
        if shutil.which("flatpak"):
            self._groups.add(self._flatpak_group(st))

    # ── groups ───────────────────────────────────────────────────────────────

    def _reboot_group(self):
        g = Adw.PreferencesGroup()
        row = Adw.ActionRow(
            title="Restart required",
            subtitle="The kernel was updated; the running system can't "
                     "load drivers until you reboot")
        row.add_prefix(Gtk.Image.new_from_icon_name(
            "software-update-urgent-symbolic"))
        btn = Gtk.Button(label="Restart Now", valign=Gtk.Align.CENTER)
        btn.add_css_class("destructive-action")
        btn.connect("clicked",
                    lambda _b: sh(["systemctl", "reboot"]))
        row.add_suffix(btn)
        g.add(row)
        return g

    def _list_expander(self, title, lines):
        exp = Adw.ExpanderRow(title=title)
        for ln in lines:
            exp.add_row(Adw.ActionRow(title=ln))
        return exp

    def _repo_group(self, st):
        n = len(st["repo"])
        g = Adw.PreferencesGroup(title="System packages")
        if st["stale"]:
            g.set_description(
                "Counted against the last database sync — install "
                "pacman-contrib for live checks")
        if not n:
            row = Adw.ActionRow(title="System is up to date")
            row.add_prefix(Gtk.Image.new_from_icon_name(
                "emblem-ok-symbolic"))
            g.add(row)
            return g
        g.add(self._list_expander(
            f"{n} package update{'s' if n != 1 else ''}", st["repo"]))
        row = Adw.ActionRow(title="Install system updates",
                            subtitle="pacman -Syu (asks for your password)")
        ui.suffix_button(row, "Install", self._install_repo,
                         style="suggested-action")
        g.add(row)
        return g

    def _aur_group(self, st):
        n = len(st["aur"])
        g = Adw.PreferencesGroup(title="AUR packages")
        if not n:
            row = Adw.ActionRow(title="AUR packages are up to date")
            row.add_prefix(Gtk.Image.new_from_icon_name(
                "emblem-ok-symbolic"))
            g.add(row)
            return g
        g.add(self._list_expander(
            f"{n} AUR update{'s' if n != 1 else ''}", st["aur"]))
        row = Adw.ActionRow(
            title="Update AUR packages",
            subtitle=f"Builds run in your terminal with {st['helper']} — "
                     "never headless as root")
        ui.suffix_button(row, "Open Terminal", self._install_aur)
        g.add(row)
        return g

    def _flatpak_group(self, st):
        n = len(st["flatpak"])
        g = Adw.PreferencesGroup(title="Flatpak apps")
        if not n:
            row = Adw.ActionRow(title="Flatpak apps are up to date")
            row.add_prefix(Gtk.Image.new_from_icon_name(
                "emblem-ok-symbolic"))
            g.add(row)
            return g
        g.add(self._list_expander(
            f"{n} app update{'s' if n != 1 else ''}", st["flatpak"]))
        row = Adw.ActionRow(title="Update Flatpak apps",
                            subtitle="Runs without administrator rights")
        ui.suffix_button(row, "Update", self._install_flatpak,
                         style="suggested-action")
        g.add(row)
        return g

    # ── installs ─────────────────────────────────────────────────────────────

    def _install_repo(self, _btn):
        ui.RunDialog(self.win, "Installing system updates",
                  ["pkexec", "pacman", "-Syu", "--noconfirm"],
                  self._after_install)

    def _install_flatpak(self, _btn):
        ui.RunDialog(self.win, "Updating Flatpak apps",
                  ["flatpak", "update", "-y", "--noninteractive"],
                  self._after_install)

    def _install_aur(self, _btn):
        terminal = read_defaults().get("terminal", "kitty")
        if not shutil.which(terminal):
            self.win.toast(f"Terminal '{terminal}' not found — set one "
                           "on the Default Apps page")
            return
        spawn([terminal, "-e", self.st["helper"], "-Sua"], hypr_env())

    def _after_install(self, code):
        if code == 0:
            self.win.toast("Updates installed")
        self.refresh()
