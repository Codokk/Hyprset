"""Main Window"""

import os

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk

from . import ipc, style, ui
from .confs import active_theme
from .paths import ACTIVE_FILE, DEFAULTS_FILE
from .system import run_async
from .pages.about import AboutPage
from .pages.accessibility import AccessibilityPage
from .pages.animations import AnimationsPage
from .pages.appearance import AppearancePage
from .pages.applications import ApplicationsPage
from .pages.accounts import AccountsPage
from .pages.autostart import AutostartPage
from .pages.datetime import DateTimePage
from .pages.displays import DisplaysPage
from .pages.devices import DevicesPage
from .pages.environment import EnvironmentPage
from .pages.keybinds import KeybindsPage
from .pages.layouts import LayoutsPage
from .pages.lockscreen import LockscreenPage
from .pages.loginscreen import LoginScreenPage
from .pages.loginscreen import sync_now as login_sync_now
from .pages.loginscreen import sync_stale as login_sync_stale
from .pages.networking import NetworkingPage
from .pages.notifications import NotificationsPage
from .pages.plugins import PluginsPage
from .pages.power import PowerPage
from .pages.firewall import FirewallPage
from .pages.storage import StoragePage
from .pages.sound import SoundPage
from .pages.sysinfo import SystemInfoPage
from .pages.themes import ThemesPage
from .pages.updates import UpdatesPage
from .pages.wallpaper import WallpaperPage
from .pages.windowrules import WindowRulesPage
from .pages.workspacerules import WorkspaceRulesPage

SECTIONS = [
    ("", [ # Empty section for the first group
        ("about",        "About",        "help-about-symbolic",
         "Version & project info",
         AboutPage),
    ]),
    ("Look & Feel", [
        ("themes",       "Themes",       "applications-graphics-symbolic",
         "Choose your reality",
         ThemesPage),
        ("wallpaper",    "Wallpaper",
         "preferences-desktop-wallpaper-symbolic",
         "Per-theme backdrops",
         WallpaperPage),
        ("appearance",   "Appearance",   "weather-clear-night-symbolic",
         "Color scheme, cursor & compositor",
         AppearancePage),
        ("animations",   "Animations",   "emblem-synchronizing-symbolic",
         "Motion & easing curves",
         AnimationsPage),
        ("lockscreen",   "Lock Screen",  "system-lock-screen-symbolic",
         "hyprlock appearance & behavior",
         LockscreenPage),
        ("notifications", "Notifications",
         "preferences-system-notifications-symbolic",
         "Banners, do-not-disturb & styling",
         NotificationsPage),
    ]),
    ("Hardware", [
        ("displays",     "Displays",     "preferences-desktop-display-symbolic",
         "Monitor arrangement & output settings",
         DisplaysPage),
        ("sound",        "Sound",        "audio-speakers-symbolic",
         "Audio output, input & devices",
         SoundPage),
        ("devices",      "Devices & Printers",      "input-keyboard-symbolic",
         "Keyboard, mouse, touchpad & printers",
         DevicesPage),
        ("networking",   "Networking",   "network-wireless-symbolic",
         "Wi-Fi, Bluetooth & connections",
         NetworkingPage),
        ("power",        "Power & Idle", "battery-symbolic",
         "Idle timeouts, power profiles & battery",
         PowerPage),
        ("storage",      "Storage",      "drive-harddisk-symbolic",
         "Drives, snapshots & disk space",
         StoragePage),
    ]),
    ("Compositor", [
        ("layouts",      "Layouts",      "view-dual-symbolic",
         "Dwindle, master & scrolling",
         LayoutsPage),
        ("keybinds",     "Keybinds",
         "preferences-desktop-keyboard-shortcuts-symbolic",
         "Keyboard shortcuts & dispatchers",
         KeybindsPage),
        ("windowrules",  "Window Rules",
         "preferences-system-windows-symbolic",
         "Per-window behavior",
         WindowRulesPage),
        ("workspacerules", "Workspace Rules", "view-grid-symbolic",
         "Persistent workspaces & monitor binding",
         WorkspaceRulesPage),
        ("environment",  "Environment",  "utilities-terminal-symbolic",
         "Session environment variables",
         EnvironmentPage),
        ("plugins",      "Plugins",      "application-x-addon-symbolic",
         "hyprpm plugin management",
         PluginsPage),
    ]),
    ("System", [
        ("applications", "Default Apps", "application-x-executable-symbolic",
         "Everyday apps & file types",
         ApplicationsPage),
        ("autostart",    "Autostart",    "media-playback-start-symbolic",
         "Programs launched at login",
         AutostartPage),
        ("accounts",     "Accounts",     "system-users-symbolic",
         "User profile & security",
         AccountsPage),
        ("loginscreen",  "Login Screen", "dialog-password-symbolic",
         "SDDM greeter, autologin & theme sync",
         LoginScreenPage),
        ("datetime",     "Date & Time",  "preferences-system-time-symbolic",
         "Clock, time zone & language",
         DateTimePage),
        ("updates",      "Software Updates",
         "software-update-available-symbolic",
         "System, AUR & Flatpak updates",
         UpdatesPage),
        ("firewall",     "Firewall",     "security-high-symbolic",
         "UFW rules & protection",
         FirewallPage),
        ("accessibility", "Accessibility",
         "preferences-desktop-accessibility-symbolic",
         "Text size, contrast & motion",
         AccessibilityPage),
        ("sysinfo",      "System Info",  "computer-symbolic",
         "Hardware & software details",
         SystemInfoPage),
    ]),
]
PAGES = [entry for _title, entries in SECTIONS for entry in entries]


class HyprsetWindow(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Hyprset")
        self.set_default_size(1020, 680)

        self.toasts = Adw.ToastOverlay()
        self.split = Adw.OverlaySplitView()

        # Sidebar
        side_toolbar = Adw.ToolbarView()
        side_header = Adw.HeaderBar()
        # Subtitle shows the active theme, kept fresh by refresh_active_label()
        self.side_title = Adw.WindowTitle(title="Hyprset",
                                          subtitle=active_theme())
        side_header.set_title_widget(self.side_title)
        side_toolbar.add_top_bar(side_header)

        # Search filters the page list by title, subtitle and section.
        self._query = ""
        self._search = Gtk.SearchEntry(placeholder_text="Search settings",
                                       margin_start=8, margin_end=8,
                                       margin_top=4, margin_bottom=4)
        self._search.connect("search-changed", self._search_changed)
        self._search.connect("activate", self._search_activate)

        self.nav = Gtk.ListBox()
        self.nav.add_css_class("navigation-sidebar")
        for section, entries in SECTIONS:
            for key, label, icon, sub, _cls in entries:
                row = Gtk.ListBoxRow()
                row.page_key = key
                row.section = section
                # Plain and dehyphenated copies, so "wifi" finds "Wi-Fi".
                text = f"{label} {sub} {section}".lower()
                row.search_text = f"{text} {text.replace('-', '')}"
                box = Gtk.Box(spacing=10, margin_top=8, margin_bottom=8,
                              margin_start=6, margin_end=6)
                box.append(Gtk.Image.new_from_icon_name(icon))
                box.append(Gtk.Label(label=label, xalign=0))
                row.set_child(box)
                self.nav.append(row)
        self.nav.set_header_func(self._nav_header)
        self.nav.set_filter_func(self._nav_filter)
        self.nav.connect("row-selected", self.on_nav)
        nav_scroll = Gtk.ScrolledWindow(vexpand=True)
        nav_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        nav_scroll.set_child(self.nav)
        side_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        side_box.append(self._search)
        side_box.append(nav_scroll)
        side_toolbar.set_content(side_box)
        self.split.set_sidebar(side_toolbar)
        self.split.set_min_sidebar_width(200)

        # ── Content ──
        content = Adw.ToolbarView()
        header = Adw.HeaderBar()
        toggle = Gtk.ToggleButton(icon_name="sidebar-show-symbolic",
                                  active=True)
        self.split.bind_property(
            "show-sidebar", toggle, "active",
            GObject.BindingFlags.BIDIRECTIONAL
            | GObject.BindingFlags.SYNC_CREATE)
        header.pack_start(toggle)
        self.title_widget = Adw.WindowTitle(title="Themes",
                                            subtitle="Choose your reality")
        header.set_title_widget(self.title_widget)
        content.add_top_bar(header)

        self.stack = Gtk.Stack(
            transition_type=Gtk.StackTransitionType.CROSSFADE)

        # NOTE: Pages are built lazily
        self.pages = {}
        content.set_content(self.stack)

        self.toasts.set_child(content)
        self.split.set_content(self.toasts)
        self.set_content(self.split)

        # Breakpoint sizing
        bp = Adw.Breakpoint.new(
            Adw.BreakpointCondition.parse("max-width: 720sp"))
        bp.add_setter(self.split, "collapsed", True)
        bp.add_setter(self.split, "show-sidebar", False)
        self.add_breakpoint(bp)

        self._current_key = None
        self._nav_guard = False
        self.split.connect("notify::collapsed", self._on_collapse_changed)

        self.nav.select_row(self.nav.get_row_at_index(0))

        shortcuts = Gtk.ShortcutController()
        shortcuts.set_scope(Gtk.ShortcutScope.GLOBAL)
        shortcuts.add_shortcut(Gtk.Shortcut.new(
            Gtk.ShortcutTrigger.parse_string("<Control>f"),
            Gtk.CallbackAction.new(self._focus_search)))
        self.add_controller(shortcuts)

        self._known_theme = active_theme()
        self._switch_debounce = ui.Debouncer(200, self._external_switch_check)
        self._active_monitor = Gio.File.new_for_path(ACTIVE_FILE).monitor_file(
            Gio.FileMonitorFlags.NONE, None)
        self._active_monitor.connect(
            "changed", lambda *_args: self._switch_debounce.trigger())

    def _external_switch_check(self):
        theme = active_theme()
        if theme and theme != self._known_theme:
            self.theme_switched(theme)
            themes = self.pages.get("themes")
            if themes is not None:
                themes.refresh()

    # ── Search ──

    def _nav_filter(self, row):
        return all(t in row.search_text for t in self._query.split())

    def _search_changed(self, entry):
        self._query = entry.get_text().strip().lower()
        self.nav.invalidate_filter()
        self.nav.invalidate_headers()

    def _search_activate(self, _entry):
        i = 0
        while (row := self.nav.get_row_at_index(i)) is not None:
            if self._nav_filter(row):
                self.nav.select_row(row)
                return
            i += 1

    def _focus_search(self, *_args):
        if self.split.get_collapsed():
            self.split.set_show_sidebar(True)
        self._search.grab_focus()
        return True

    def _nav_header(self, row, before):
        if self._query or (before and before.section == row.section):
            row.set_header(None)
            return
        label = Gtk.Label(label=row.section, xalign=0,
                          margin_top=14 if before else 6,
                          margin_bottom=2, margin_start=12)
        label.add_css_class("caption-heading")
        label.add_css_class("dim-label")
        row.set_header(label)

    def ensure_page(self, key):
        """Build the page on first visit and add it to the stack."""
        page = self.pages.get(key)
        if page is None:
            cls = next(c for k, _l, _i, _s, c in PAGES if k == key)
            page = cls(self)
            self.pages[key] = page
            self.stack.add_named(page, key)
        return page

    def on_nav(self, _box, row):
        if not row or self._nav_guard or row.page_key == self._current_key:
            return
        self._current_key = row.page_key
        for key, label, _icon, sub, _cls in PAGES:
            if key == row.page_key:
                self.ensure_page(key)
                self.stack.set_visible_child_name(key)
                self.title_widget.set_title(label)
                self.title_widget.set_subtitle(sub)
                break
        if self.split.get_collapsed():
            self.split.set_show_sidebar(False)

    def _on_collapse_changed(self, *_args):
        self._nav_guard = True
        GLib.idle_add(self._restore_selection)

    def _restore_selection(self):
        for i in range(len(PAGES)):
            row = self.nav.get_row_at_index(i)
            if row is not None and row.page_key == self._current_key:
                if self.nav.get_selected_row() is not row:
                    self.nav.select_row(row)
                break
        self._nav_guard = False
        return GLib.SOURCE_REMOVE

    def show_page(self, key):
        i = 0
        while (row := self.nav.get_row_at_index(i)) is not None:
            if row.page_key == key:
                self.nav.select_row(row)
                return
            i += 1

    def refresh_active_label(self):
        self.side_title.set_subtitle(active_theme())

    def theme_switched(self, theme):
        self._known_theme = theme
        self.side_title.set_subtitle(theme)
        style.refresh(theme)
        wallpaper = self.pages.get("wallpaper")
        if wallpaper is not None:
            wallpaper.drop_pending(theme)
        for page in self.pages.values():
            if hasattr(page, "theme_switched"):
                page.theme_switched()

        # Login-screen Sync Fix for Root
        if login_sync_stale():
            toast = Adw.Toast(
                title="Login screen is still styled for the previous theme")
            toast.set_button_label("Sync")
            toast.connect("button-clicked", self._sync_login_screen)
            self.toasts.add_toast(toast)

    def _sync_login_screen(self, _toast):
        run_async(login_sync_now,
                  lambda err: self.toast(
                      f"Login screen: {err}" if err
                      else "Login screen synced"))

    def toast(self, text):
        self.toasts.add_toast(Adw.Toast(title=text))


class App(Adw.Application):
    def __init__(self, initial_page=None):
        super().__init__(application_id="dev.hyprset.Hyprset")
        self._ipc = None
        self._initial_page = initial_page

    def do_startup(self):
        Adw.Application.do_startup(self)
        Gtk.Window.set_default_icon_name("dev.hyprset.Hyprset")
        style.install(Gdk.Display.get_default())
        # IPC
        self._ipc = ipc.Server(handler=self._ipc_command)
        self._ipc.start()

    def _ipc_command(self, parts):
        """IPC thread → GTK loop for the GUI-only verbs; everything else
        is the same dispatch() the CLI runs locally."""
        if parts[0] == "page" and len(parts) == 2:
            key = parts[1]
            if not any(k == key for k, *_rest in PAGES):
                return f"error: unknown page: {key}"

            def go():
                self.activate()
                self.get_active_window().show_page(key)
                return GLib.SOURCE_REMOVE

            GLib.idle_add(go)
            return "ok"
        return ipc.dispatch(parts)

    def do_shutdown(self):
        if self._ipc is not None:
            self._ipc.stop()
        Adw.Application.do_shutdown(self)

    def do_activate(self):
        win = self.get_active_window()
        first_visit = not win
        if not win:
            win = HyprsetWindow(self)
        win.present()

        if self._initial_page is not None:
            win.show_page(self._initial_page)
            self._initial_page = None

        # Onboarding Detection
        if first_visit and not os.path.exists(DEFAULTS_FILE):
            from .onboarding import OnboardingWindow

            def show_wizard():
                OnboardingWindow(win).present()
                return GLib.SOURCE_REMOVE

            GLib.idle_add(show_wizard)


def main(page=None):
    GLib.set_prgname("hyprset")
    GLib.set_application_name("Hyprset")
    App(initial_page=page).run()
