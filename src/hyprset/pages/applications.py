"""Applications page: default terminal / file manager / launcher / browser.
Explicit Apply — nothing changes until the button is pressed."""

import shutil

from gi.repository import Adw, Gtk

from .. import ui
from ..confs import read_defaults, write_defaults
from ..system import list_browsers, sh

APP_CANDIDATES = {
    "terminal":    ["kitty", "alacritty", "foot", "wezterm", "ghostty",
                    "konsole"],
    "fileManager": ["thunar", "nautilus", "dolphin", "nemo", "pcmanfm"],
    "menu":        ["hyprlauncher", "rofi", "anyrun", "wofi", "fuzzel"],
    "taskManager": ["missioncenter", "btop", "htop", "gnome-system-monitor"],
}
APP_LABELS = {
    "terminal": "Terminal",
    "fileManager": "File manager",
    "menu": "App Launcher",
    "taskManager": "Task manager",
}


class ApplicationsPage(Adw.PreferencesPage):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.rows = {}

        group = Adw.PreferencesGroup(
            title="Default applications",
            description="Used by keybinds and theme bars. "
                        "Applied via a Hyprland reload.")
        self.add(group)

        defaults = read_defaults()
        for key, candidates in APP_CANDIDATES.items():
            installed = [c for c in candidates if shutil.which(c)]
            row, installed = ui.combo_row(APP_LABELS[key], installed,
                                          defaults.get(key))
            self.rows[key] = (row, installed)
            group.add(row)

        # Browser (xdg default; the bars' browser buttons use xdg-open)
        cur = sh(["xdg-settings", "get", "default-web-browser"]).stdout.strip()
        self.browser_row, self.browsers = ui.combo_row(
            "Web browser", list_browsers(), cur,
            display=lambda b: b.removesuffix(".desktop"))
        group.add(self.browser_row)

        apply_group = Adw.PreferencesGroup()
        btn = Gtk.Button(label="Apply", halign=Gtk.Align.END)
        btn.add_css_class("suggested-action")
        btn.connect("clicked", self.apply)
        apply_group.add(btn)
        self.add(apply_group)

    def apply(self, _btn):
        d = {}
        for key, (row, installed) in self.rows.items():
            d[key] = installed[row.get_selected()]
        write_defaults(d)

        if self.browsers:
            browser = self.browsers[self.browser_row.get_selected()]
            sh(["xdg-settings", "set", "default-web-browser", browser])

        sh(["hyprctl", "reload"])
        self.win.toast("Defaults applied (Hyprland reloaded)")
