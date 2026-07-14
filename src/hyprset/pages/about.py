""" About page
Scope: app identity, version, and pointers to the Hyprland docs.
"""

import os
import subprocess

from gi.repository import Adw, Gtk

from .. import __version__ as VERSION
from ..onboarding import OnboardingWindow

LINKS = [
    ("Hyprland", "The compositor this app configures",
     "https://hyprland.org"),
    ("Hyprland Wiki", "Reference for every configuration option",
     "https://wiki.hyprland.org"),
]


class AboutPage(Gtk.ScrolledWindow):
    def __init__(self, win):
        super().__init__()
        self.win = win

        status = Adw.StatusPage(
            title       = "Hyprset",
            description = "Hyprland Configuration Made Easy!"
        )
        status.set_icon_name("dev.hyprset.Hyprset")

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        # Onboarding
        setup = Adw.PreferencesGroup()
        setup_row = Adw.ActionRow(
            title="First-time setup",
            subtitle="Pick default apps, set up the environment &amp; Flatpak",
            activatable=True)
        setup_row.add_prefix(Gtk.Image.new_from_icon_name(
            "emblem-system-symbolic"))
        setup_row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        setup_row.connect("activated", self._onboard)
        setup.add(setup_row)
        box.append(setup)
        # Version
        group = Adw.PreferencesGroup()
        row = Adw.ActionRow(title="Version")
        label = Gtk.Label(label=VERSION)
        label.add_css_class("dim-label")
        row.add_suffix(label)
        group.add(row)
        box.append(group)
        # WIKI links
        links = Adw.PreferencesGroup(title="Links")
        for title, subtitle, url in LINKS:
            row = Adw.ActionRow(title=title, subtitle=subtitle,
                                activatable=True)
            row.add_suffix(Gtk.Image.new_from_icon_name(
                "adw-external-link-symbolic"))
            row.connect("activated", self._open, url)
            links.add(row)
        box.append(links)
        # Github
        note = Gtk.Label(label="https://github.com/Codokk/hyprset")
        note.add_css_class("dim-label")
        box.append(note)

        clamp = Adw.Clamp(maximum_size=480)
        clamp.set_child(box)
        status.set_child(clamp)
        self.set_child(status)

    def _onboard(self, _row):
        OnboardingWindow(self.win).present()

    def _open(self, _row, url):
        subprocess.Popen(["xdg-open", url])
