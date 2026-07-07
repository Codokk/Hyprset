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

from gi.repository import Adw, Gio, GLib, Gtk

from .confs import read_defaults, write_defaults
from .paths import HOME
from .pages.applications import APP_CANDIDATES, APP_LABELS
from .system import list_browsers, run_async, sh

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


# ── Apply helpers (worker-thread safe: no GTK) ───────────────────────────────

def write_env(pairs: dict):
    os.makedirs(os.path.dirname(ENV_FILE), exist_ok=True)
    with open(ENV_FILE, "w") as f:
        f.write("# Environment written by Hyprset onboarding\n")
        f.write("# Applied by the systemd user session on next login\n")
        for k in sorted(pairs):
            f.write(f"{k}={pairs[k]}\n")


def _desktop_app(desktop_id: str):
    """DesktopAppInfo for an id, or None — .new() raises on a missing id."""
    try:
        return Gio.DesktopAppInfo.new(desktop_id)
    except TypeError:
        return None


def _first_app(candidates: list):
    for cid in candidates:
        app = _desktop_app(cid)
        if app is not None:
            return app
    return None


def _app_for_command(cmd: str):
    """Resolve a bare binary name (kitty, thunar) to its .desktop app."""
    if not cmd:
        return None
    app = _desktop_app(cmd + ".desktop")
    if app is not None:
        return app
    for a in Gio.AppInfo.get_all():
        ex = a.get_executable()
        if ex and os.path.basename(ex) == cmd:
            return a
    return None


def _set_default(app, mimes: list):
    if app is None:
        return
    for m in mimes:
        try:
            app.set_as_default_for_type(m)
        except GLib.Error:
            pass


def apply_handlers(browser_id: str, fm_cmd: str, editor_cmd: str):
    for cands, mimes in HANDLER_GROUPS:
        _set_default(_first_app(cands), mimes)

    browser = _desktop_app(browser_id) if browser_id else None
    _set_default(browser, ["text/html", "x-scheme-handler/http",
                           "x-scheme-handler/https"])
    if browser and _first_app(HANDLER_GROUPS[3][0]) is None:
        _set_default(browser, ["application/pdf"])

    _set_default(_app_for_command(fm_cmd), ["inode/directory"])
    _set_default(_app_for_command(editor_cmd),
                 ["text/plain", "text/markdown", "application/x-shellscript"])


def ensure_flatpak() -> str:
    """Install flatpak + GNOME Software and add the Flathub remote. Returns
    an empty string on success or a short error message."""
    r = sh(["pkexec", "pacman", "-S", "--needed", "--noconfirm",
            "flatpak", "gnome-software"])
    if r.returncode != 0:
        return (r.stderr or r.stdout or "pacman failed").strip()[:180]
    r = sh(["flatpak", "remote-add", "--if-not-exists", "flathub",
            "https://flathub.org/repo/flathub.flatpakrepo"])
    if r.returncode != 0:
        return (r.stderr or "flatpak remote-add failed").strip()[:180]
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
        self._last_input = 3

        self.stack = Gtk.Stack(hexpand=True, vexpand=True,
                               transition_type=Gtk.StackTransitionType.
                               SLIDE_LEFT_RIGHT)
        self.stack.add_named(self._welcome_page(), "step0")
        self.stack.add_named(self._apps_page(), "step1")
        self.stack.add_named(self._env_page(), "step2")
        self.stack.add_named(self._flatpak_page(), "step3")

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
                        "environment, and enable Flatpak. You can change "
                        "any of this later.")
        return page

    def _combo(self, group, title, installed, current):
        row = Adw.ComboRow(title=title)
        if current and current not in installed:
            installed.insert(0, current)
        row.set_model(Gtk.StringList.new(
            [c.removesuffix(".desktop") for c in installed]))
        if current in installed:
            row.set_selected(installed.index(current))
        group.add(row)
        return row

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
            row = self._combo(group, APP_LABELS[key], installed,
                              defaults.get(key))
            self.app_rows[key] = (row, installed)

        self.browsers = list_browsers()
        cur = sh(["xdg-settings", "get",
                  "default-web-browser"]).stdout.strip()
        self.browser_row = self._combo(group, "Web browser", self.browsers,
                                       cur)
        self.editors = [e for e in EDITOR_CANDIDATES if shutil.which(e)]
        self.editor_row = self._combo(group, "Text editor", self.editors,
                                      self.editors[0] if self.editors else "")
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
