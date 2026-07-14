"""First-run setup wizard: pick default apps, write the XDG/GTK/Qt/KDE
environment, wire up default file handlers, and optionally install Flatpak.

Hyprset is often the first thing installed on a blank Hyprland box, so this
carousel walks a new user through the choices that make the desktop "just
work" out of the box. Environment variables land in
~/.config/environment.d/hyprset.conf (imported by uwsm/systemd on next
login) rather than the Lua Hyprland config, so nothing here depends on how
the compositor is wired up."""

import os
import shutil

from gi.repository import Adw, Gtk

from . import ui
from .confs import read_defaults, write_defaults
from .paths import HOME
from .pages.applications import APP_CANDIDATES, APP_LABELS
from .shell import err_text, sh
from .system import (app_for_command, desktop_app, first_app, list_browsers,
                     run_async, set_default_app)


def _strip_desktop(c: str) -> str:
    return c.removesuffix(".desktop")

EDITOR_CANDIDATES = ["code", "gnome-text-editor", "kate", "gedit", "micro",
                     "nvim", "nano", "vim"]

# Each group is one SwitchRow on the Environment step. The XDG identity group
# is the only one that's strictly required; the rest are Wayland tuning.
ENV_GROUPS = [
    ("Desktop identity",
     "Tell apps and portals they are running on Hyprland/Wayland",
     {"XDG_CURRENT_DESKTOP": "Hyprland",
      "XDG_SESSION_TYPE": "wayland",
      "XDG_SESSION_DESKTOP": "Hyprland"}),
    ("GTK &amp; Firefox on Wayland",
     "Native Wayland rendering for GTK apps and Firefox",
     {"GDK_BACKEND": "wayland,x11",
      "MOZ_ENABLE_WAYLAND": "1"}),
    ("Qt &amp; KDE apps on Wayland",
     "Wayland backend for Qt, GTK theming, no double titlebars",
     {"QT_QPA_PLATFORM": "wayland;xcb",
      "QT_QPA_PLATFORMTHEME": "gtk3",
      "QT_WAYLAND_DISABLE_WINDOWDECORATION": "1",
      "QT_AUTO_SCREEN_SCALE_FACTOR": "1"}),
    ("Electron, Java &amp; games on Wayland",
     "Ozone for Electron, non-reparenting Java, Wayland SDL",
     {"ELECTRON_OZONE_PLATFORM_HINT": "auto",
      "_JAVA_AWT_WM_NONREPARENTING": "1",
      "SDL_VIDEODRIVER": "wayland",
      "CLUTTER_BACKEND": "wayland"}),
]

# (candidate .desktop ids, [MIME types]) — the first installed app in each
# list becomes the default for its types.
HANDLER_GROUPS = [
    (["org.gnome.Loupe.desktop", "imv.desktop", "org.gnome.eog.desktop",
      "swayimg.desktop", "qimgv.desktop", "nsxiv.desktop", "feh.desktop"],
     ["image/jpeg", "image/png", "image/gif", "image/webp", "image/bmp",
      "image/svg+xml", "image/tiff"]),
    (["mpv.desktop", "io.github.celluloid.Celluloid.desktop", "vlc.desktop"],
     ["video/mp4", "video/x-matroska", "video/webm", "video/quicktime",
      "video/x-msvideo"]),
    (["mpv.desktop", "io.github.celluloid.Celluloid.desktop", "vlc.desktop",
      "audacious.desktop"],
     ["audio/mpeg", "audio/flac", "audio/x-wav", "audio/ogg"]),
    (["org.pwmt.zathura.desktop", "org.gnome.Evince.desktop",
      "org.gnome.Papers.desktop"],
     ["application/pdf", "application/epub+zip"]),
    (["org.gnome.FileRoller.desktop", "xarchiver.desktop",
      "org.kde.ark.desktop"],
     ["application/zip", "application/x-tar", "application/gzip",
      "application/x-7z-compressed", "application/vnd.rar"]),
]

ENV_FILE = os.path.join(HOME, ".config", "environment.d", "hyprset.conf")

# (unit, title, subtitle, safe to `--now`) — the System step offers to
# enable whichever of these are installed but disabled. sddm is never
# started immediately: bringing up a display manager would replace the
# session it's being configured from.
SERVICES = [
    ("NetworkManager.service", "Networking",
     "Wi-Fi and wired connections (NetworkManager)", True),
    ("bluetooth.service", "Bluetooth",
     "Pairing and audio devices (BlueZ)", True),
    ("cups.socket", "Printing",
     "Printer queues and discovery (CUPS)", True),
    ("avahi-daemon.service", "Network discovery",
     "Find network printers and shares (Avahi)", True),
    ("sddm.service", "Login screen",
     "Graphical login (SDDM) — takes effect on reboot", False),
]


# ── Apply helpers (worker-thread safe: no GTK) ───────────────────────────────

def write_env(pairs: dict):
    os.makedirs(os.path.dirname(ENV_FILE), exist_ok=True)
    with open(ENV_FILE, "w") as f:
        f.write("# Environment written by Hyprset onboarding\n")
        f.write("# Applied by the systemd user session on next login\n")
        for k in sorted(pairs):
            f.write(f"{k}={pairs[k]}\n")


def apply_handlers(browser_id: str, fm_cmd: str, editor_cmd: str):
    for cands, mimes in HANDLER_GROUPS:
        set_default_app(first_app(cands), mimes)

    browser = desktop_app(browser_id) if browser_id else None
    set_default_app(browser, ["text/html", "x-scheme-handler/http",
                              "x-scheme-handler/https"])
    if browser and first_app(HANDLER_GROUPS[3][0]) is None:
        set_default_app(browser, ["application/pdf"])

    set_default_app(app_for_command(fm_cmd), ["inode/directory"])
    set_default_app(app_for_command(editor_cmd),
                    ["text/plain", "text/markdown",
                     "application/x-shellscript"])


def service_states() -> dict:
    """unit -> `systemctl is-enabled` state; "" when the unit isn't
    installed (or systemd is absent)."""
    states = {}
    if not shutil.which("systemctl"):
        return states
    for unit, *_ in SERVICES:
        states[unit] = sh(["systemctl", "is-enabled", unit]).stdout.strip()
    return states


def enable_services(now_units: list, later_units: list) -> str:
    """Enable the units in one pkexec authorization. Returns an empty
    string on success or a short error message."""
    parts = []
    if now_units:
        parts.append("systemctl enable --now " + " ".join(now_units))
    if later_units:
        parts.append("systemctl enable " + " ".join(later_units))
    r = sh(["pkexec", "sh", "-c", " && ".join(parts)])
    if r.returncode != 0:
        return err_text(r, "systemctl failed")
    return ""


def ensure_flatpak() -> str:
    """Install flatpak + GNOME Software and add the Flathub remote. Returns
    an empty string on success or a short error message."""
    r = sh(["pkexec", "pacman", "-S", "--needed", "--noconfirm",
            "flatpak", "gnome-software"])
    if r.returncode != 0:
        return err_text(r, "pacman failed")
    r = sh(["flatpak", "remote-add", "--if-not-exists", "flathub",
            "https://flathub.org/repo/flathub.flatpakrepo"])
    if r.returncode != 0:
        return err_text(r, "flatpak remote-add failed")
    return ""


# ── Wizard ───────────────────────────────────────────────────────────────────

class OnboardingWindow(Adw.Window):
    """Modal first-run wizard opened from the About page."""

    def __init__(self, win):
        super().__init__(transient_for=win, modal=True,
                         title="Set up your system",
                         default_width=560, default_height=620)
        self.win = win
        self._done = False
        self._idx = 0
        self._last_input = 4

        self.stack = Gtk.Stack(hexpand=True, vexpand=True,
                               transition_type=Gtk.StackTransitionType.
                               SLIDE_LEFT_RIGHT)
        self.stack.add_named(self._welcome_page(), "step0")
        self.stack.add_named(self._apps_page(), "step1")
        self.stack.add_named(self._env_page(), "step2")
        self.stack.add_named(self._services_page(), "step3")
        self.stack.add_named(self._flatpak_page(), "step4")

        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        column.append(self.stack)
        column.append(self._nav_bar())

        # The wizard is a fixed-width column even when a tiling WM stretches
        # the modal across the screen, so rows never squash to a few pixels.
        clamp = Adw.Clamp(maximum_size=600, tightening_threshold=600)
        clamp.set_child(column)

        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(Adw.HeaderBar())
        toolbar.set_content(clamp)
        self.set_content(toolbar)
        self._update_nav()

    # ── Steps ─────────────────────────────────────────────────────────────────

    def _welcome_page(self):
        page = Adw.StatusPage(
            icon_name="dev.hyprset.Hyprset",
            title="Welcome to Hyprset",
            description="Let's get your desktop working out of the box: "
                        "pick your default apps, set up the Wayland "
                        "environment, turn on system services, and enable "
                        "Flatpak. You can change any of this later.")
        return page

    def _apps_page(self):
        page = Adw.PreferencesPage()
        group = Adw.PreferencesGroup(
            title="Default applications",
            description="Used by keybinds, theme bars and file handlers")
        page.add(group)

        defaults = read_defaults()
        self.app_rows = {}
        for key, candidates in APP_CANDIDATES.items():
            installed = [c for c in candidates if shutil.which(c)]
            row, installed = ui.combo_row(APP_LABELS[key], installed,
                                          defaults.get(key),
                                          display=_strip_desktop)
            group.add(row)
            self.app_rows[key] = (row, installed)

        cur = sh(["xdg-settings", "get",
                  "default-web-browser"]).stdout.strip()
        self.browser_row, self.browsers = ui.combo_row(
            "Web browser", list_browsers(), cur, display=_strip_desktop)
        group.add(self.browser_row)

        editors = [e for e in EDITOR_CANDIDATES if shutil.which(e)]
        self.editor_row, self.editors = ui.combo_row(
            "Text editor", editors, editors[0] if editors else "",
            display=_strip_desktop)
        group.add(self.editor_row)
        return page

    def _env_page(self):
        page = Adw.PreferencesPage()
        group = Adw.PreferencesGroup(
            title="System environment",
            description="Written to ~/.config/environment.d and applied "
                        "the next time you log in")
        page.add(group)
        self.env_switches = []
        for title, subtitle, pairs in ENV_GROUPS:
            row = Adw.SwitchRow(title=title, subtitle=subtitle, active=True)
            group.add(row)
            self.env_switches.append((row, pairs))

        handlers = Adw.PreferencesGroup(title="File handlers")
        self.handlers_switch = Adw.SwitchRow(
            title="Set default file handlers",
            subtitle="Open images, video, audio, PDFs and archives with "
                     "the best installed app",
            active=True)
        handlers.add(self.handlers_switch)
        page.add(handlers)
        return page

    def _services_page(self):
        """System doctor: offer to enable the background services a
        complete desktop needs, one pkexec authorization for all."""
        page = Adw.PreferencesPage()
        self.services_group = Adw.PreferencesGroup(
            title="System services",
            description="Background services a complete desktop needs "
                        "(asks for your password once)")
        page.add(self.services_group)
        self._svc_placeholder = Adw.ActionRow(
            title="Checking service status…")
        self.services_group.add(self._svc_placeholder)
        self.svc_rows = []
        run_async(service_states, self._fill_services)
        return page

    def _fill_services(self, states):
        self.services_group.remove(self._svc_placeholder)
        if not states:
            self.services_group.add(Adw.ActionRow(
                title="Could not check services",
                subtitle="systemctl is not available on this system"))
            return
        for unit, title, subtitle, now in SERVICES:
            state = states.get(unit, "")
            if not state:  # unit not installed on this box
                continue
            if state != "disabled":
                row = Adw.ActionRow(title=title, subtitle=subtitle)
                row.add_suffix(Gtk.Image.new_from_icon_name(
                    "emblem-ok-symbolic"))
                self.services_group.add(row)
                continue
            row = Adw.SwitchRow(title=title, subtitle=subtitle, active=True)
            self.services_group.add(row)
            self.svc_rows.append((row, unit, now))

    def _flatpak_page(self):
        page = Adw.PreferencesPage()
        group = Adw.PreferencesGroup(
            title="Flatpak",
            description="Flathub gives you thousands of apps that aren't in "
                        "the system repositories")
        page.add(group)
        self.flatpak_switch = Adw.SwitchRow(
            title="Enable Flatpak &amp; install a software store",
            subtitle="Installs flatpak and GNOME Software, then adds the "
                     "Flathub remote (asks for your password)",
            active=not _flatpak_ready())
        group.add(self.flatpak_switch)
        return page

    def _results_page(self, lines):
        page = Adw.StatusPage(
            icon_name="emblem-ok-symbolic",
            title="You're all set")
        group = Adw.PreferencesGroup()
        for ok, text in lines:
            row = Adw.ActionRow(title=text)
            row.add_prefix(Gtk.Image.new_from_icon_name(
                "emblem-ok-symbolic" if ok else "dialog-warning-symbolic"))
            group.add(row)
        clamp = Adw.Clamp(maximum_size=440)
        clamp.set_child(group)
        page.set_child(clamp)
        return page

    # ── Navigation ──────────────────────────────────────────────────────────

    def _nav_bar(self):
        bar = Gtk.Box(spacing=8, margin_top=12, margin_bottom=12,
                      margin_start=12, margin_end=12)
        self.back_btn = Gtk.Button(label="Back")
        self.back_btn.connect("clicked", self._on_back)
        bar.append(self.back_btn)

        self.step_label = Gtk.Label(hexpand=True)
        self.step_label.add_css_class("dim-label")
        bar.append(self.step_label)

        self.spinner = Gtk.Spinner()
        bar.append(self.spinner)

        self.next_btn = Gtk.Button(label="Next")
        self.next_btn.add_css_class("suggested-action")
        self.next_btn.connect("clicked", self._on_next)
        bar.append(self.next_btn)
        return bar

    def _update_nav(self):
        if self._done:
            return
        self.back_btn.set_visible(self._idx > 0)
        self.step_label.set_label(
            f"Step {self._idx + 1} of {self._last_input + 1}")
        self.next_btn.set_label(
            "Finish" if self._idx >= self._last_input else "Next")

    def _goto(self, idx):
        self._idx = idx
        self.stack.set_visible_child_name(f"step{idx}")
        self._update_nav()

    def _on_back(self, _btn):
        if self._idx > 0:
            self._goto(self._idx - 1)

    def _on_next(self, _btn):
        if self._done:
            self.close()
            return
        if self._idx >= self._last_input:
            self._apply()
        else:
            self._goto(self._idx + 1)

    # ── Apply ─────────────────────────────────────────────────────────────────

    def _apply(self):
        defaults = {key: installed[row.get_selected()]
                    for key, (row, installed) in self.app_rows.items()
                    if installed}
        browser_id = (self.browsers[self.browser_row.get_selected()]
                      if self.browsers else "")
        editor_cmd = (self.editors[self.editor_row.get_selected()]
                      if self.editors else "")
        fm_cmd = defaults.get("fileManager", "")

        env_pairs = {}
        for row, pairs in self.env_switches:
            if row.get_active():
                env_pairs.update(pairs)
        handlers = self.handlers_switch.get_active()
        flatpak = self.flatpak_switch.get_active()
        svc_now = [unit for row, unit, now in self.svc_rows
                   if row.get_active() and now]
        svc_later = [unit for row, unit, now in self.svc_rows
                     if row.get_active() and not now]

        self.back_btn.set_sensitive(False)
        self.next_btn.set_sensitive(False)
        self.next_btn.set_label("Applying…")
        self.spinner.start()

        def work():
            lines = []
            write_defaults(defaults)
            if browser_id:
                sh(["xdg-settings", "set", "default-web-browser", browser_id])
            lines.append((True, "Default applications saved"))
            if env_pairs:
                write_env(env_pairs)
                lines.append((True, f"{len(env_pairs)} environment "
                                    "variables written"))
            if handlers:
                apply_handlers(browser_id, fm_cmd, editor_cmd)
                lines.append((True, "Default file handlers set"))
            if svc_now or svc_later:
                err = enable_services(svc_now, svc_later)
                count = len(svc_now) + len(svc_later)
                if err:
                    lines.append((False, f"Enabling services failed: {err}"))
                else:
                    lines.append((True, f"{count} system service"
                                        f"{'s' if count != 1 else ''} "
                                        "enabled"))
            if flatpak:
                err = ensure_flatpak()
                if err:
                    lines.append((False, f"Flatpak setup failed: {err}"))
                else:
                    lines.append((True, "Flatpak, Flathub and GNOME "
                                        "Software ready"))
            return lines

        run_async(work, self._finished)

    def _finished(self, lines):
        self.spinner.stop()
        self._done = True
        if lines is None:
            lines = [(False, "Setup ran into an unexpected error")]
        self.stack.add_named(self._results_page(lines), "done")
        self.stack.set_visible_child_name("done")
        self.back_btn.set_visible(False)
        self.step_label.set_label("")
        self.next_btn.set_sensitive(True)
        self.next_btn.set_label("Close")
        self.win.toast("First-time setup applied")


def _flatpak_ready() -> bool:
    """Flatpak installed and Flathub already configured."""
    if not shutil.which("flatpak"):
        return False
    return "flathub" in sh(["flatpak", "remotes"]).stdout
