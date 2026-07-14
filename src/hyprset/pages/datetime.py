"""Date & Time page: clock, timezone, NTP and system language.

Timezone/NTP/manual time go through `timedatectl` and language through
`localectl` — both talk to systemd's D-Bus services, which raise their
own polkit prompts, so no pkexec is involved. The one exception is
generating a new locale: /etc/locale.gen is a plain root-owned file, so
enabling a line and running locale-gen goes through pkexec.

All reads and writes run off the main thread; timedatectl can block for
seconds while polkit waits for the user.
"""

import re
import time

from gi.repository import Adw, GLib, Gtk

from .. import ui
from ..shell import err_text, sh
from ..system import run_async

LOCALE_GEN = "/etc/locale.gen"


# ── reads (worker thread) ────────────────────────────────────────────────────

def _status() -> dict:
    """One dict driving the whole page; empty when timedatectl is
    missing (non-systemd box)."""
    show = sh(["timedatectl", "show"]).stdout
    if not show:
        return {}
    props = dict(line.split("=", 1) for line in show.splitlines()
                 if "=" in line)
    zones = sh(["timedatectl", "list-timezones"]).stdout.split()
    locales = sh(["localectl", "list-locales"]).stdout.split()
    lang = ""
    m = re.search(r"LANG=(\S+)", sh(["localectl", "status"]).stdout)
    if m:
        lang = m.group(1)
    return {"tz": props.get("Timezone", ""),
            "ntp": props.get("NTP", "no") == "yes",
            "synced": props.get("NTPSynchronized", "no") == "yes",
            "zones": zones, "locales": locales, "lang": lang}


def _available_locales() -> list:
    """UTF-8 locales offered by /etc/locale.gen that aren't generated
    yet (still commented out)."""
    out = []
    try:
        with open(LOCALE_GEN) as f:
            for line in f:
                m = re.match(r"^#\s*([A-Za-z_@.0-9-]+\.UTF-8)\s+UTF-8",
                             line)
                if m:
                    out.append(m.group(1))
    except OSError:
        pass
    return out


def _generate_locale(locale: str) -> str:
    """Uncomment `locale` in locale.gen and run locale-gen. Returns ""
    or an error message."""
    # The locale reaches the script as "$1", never spliced into the shell
    # text; re.escape only neutralizes sed-regex chars (the "." mostly).
    r = sh(["pkexec", "sh", "-c",
            'sed -i "s|^#\\s*\\($1 \\)|\\1|" '
            f"{LOCALE_GEN} && locale-gen",
            "_", re.escape(locale)])
    if r.returncode != 0:
        return err_text(r, "locale-gen failed")
    return ""


# ── page ─────────────────────────────────────────────────────────────────────

class DateTimePage(ui.AsyncPage):
    LOADING = "Reading system clock…"

    def __init__(self, win):
        super().__init__(win)
        self._start(_status)

    def _build(self, st):
        if not st:
            g = Adw.PreferencesGroup()
            g.add(Adw.ActionRow(
                title="Clock settings unavailable",
                subtitle="timedatectl was not found on this system"))
            self.prefs.add(g)
            return
        self.st = st
        self.prefs.add(self._clock_group(st))
        self.prefs.add(self._manual_group(st))
        self.prefs.add(self._language_group(st))

    # ── clock, NTP, timezone ─────────────────────────────────────────────────

    def _clock_group(self, st):
        g = Adw.PreferencesGroup(title="Date &amp; time")

        self.clock_row = Adw.ActionRow(title="Current time")
        self.clock_row.add_prefix(Gtk.Image.new_from_icon_name(
            "preferences-system-time-symbolic"))
        self._tick()
        GLib.timeout_add_seconds(1, self._tick)
        g.add(self.clock_row)

        ntp = Adw.SwitchRow(
            title="Set time automatically",
            subtitle="Sync over the network (NTP)" +
                     ("" if st["synced"] or not st["ntp"]
                      else " — not synchronized yet"),
            active=st["ntp"])
        ntp.connect("notify::active", self._ntp_changed)
        g.add(ntp)
        self.ntp_row = ntp

        # The current zone can be a legacy alias (US/Michigan) that
        # list-timezones omits — combo_row keeps it selectable rather
        # than showing the wrong zone.
        tz, st["zones"] = ui.combo_row(
            "Time zone", st["zones"], st["tz"], search=True,
            on_select=self._tz_selected)
        g.add(tz)
        return g

    def _tick(self):
        self.clock_row.set_subtitle(time.strftime("%A %B %-d %Y  ·  %H:%M:%S"))
        return GLib.SOURCE_CONTINUE

    def _ntp_changed(self, row, _pspec):
        on = row.get_active()
        self.manual_group.set_sensitive(not on)

        def work():
            return sh(["timedatectl", "set-ntp", "true" if on else "false"])

        run_async(work, lambda r: self._report(
            r, f"Automatic time {'on' if on else 'off'}"))

    def _tz_selected(self, zone):
        if zone == self.st["tz"]:
            return
        self.st["tz"] = zone
        run_async(lambda: sh(["timedatectl", "set-timezone", zone]),
                  lambda r: self._report(r, f"Time zone set to {zone}"))

    # ── manual date/time ─────────────────────────────────────────────────────

    def _manual_group(self, st):
        g = Adw.PreferencesGroup(
            title="Set manually",
            description="Only when automatic time is off")
        g.set_sensitive(not st["ntp"])
        self.date_entry = Adw.EntryRow(title="Date (YYYY-MM-DD)",
                                       text=time.strftime("%Y-%m-%d"))
        self.time_entry = Adw.EntryRow(title="Time (HH:MM)",
                                       text=time.strftime("%H:%M"))
        g.add(self.date_entry)
        g.add(self.time_entry)

        row = Adw.ActionRow(title="Apply date &amp; time")
        ui.suffix_button(row, "Set", self._set_time,
                         style="suggested-action")
        g.add(row)
        self.manual_group = g
        return g

    def _set_time(self, _btn):
        date = self.date_entry.get_text().strip()
        clock = self.time_entry.get_text().strip()
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", date) or \
                not re.match(r"^\d{1,2}:\d{2}(:\d{2})?$", clock):
            self.win.toast("Use YYYY-MM-DD and HH:MM")
            return
        if len(clock) <= 5:
            clock += ":00"
        run_async(lambda: sh(["timedatectl", "set-time",
                              f"{date} {clock}"]),
                  lambda r: self._report(r, "Clock updated"))

    # ── language ─────────────────────────────────────────────────────────────

    def _language_group(self, st):
        g = Adw.PreferencesGroup(
            title="Language",
            description="Applies to newly started apps; log out and back "
                        "in for everything")
        self.lang_row, st["locales"] = ui.combo_row(
            "System language", st["locales"], st["lang"], search=True,
            on_select=self._lang_selected)
        g.add(self.lang_row)

        row = Adw.ActionRow(
            title="Add a language",
            subtitle="Generate another locale from /etc/locale.gen")
        btn = Gtk.Button(icon_name="list-add-symbolic",
                         valign=Gtk.Align.CENTER)
        btn.add_css_class("flat")
        btn.connect("clicked", self._locale_picker)
        row.add_suffix(btn)
        row.set_activatable_widget(btn)
        g.add(row)
        return g

    def _lang_selected(self, locale):
        if locale == self.st["lang"]:
            return
        self.st["lang"] = locale
        run_async(lambda: sh(["localectl", "set-locale", f"LANG={locale}"]),
                  lambda r: self._report(r, f"Language set to {locale}"))

    def _locale_picker(self, _btn):
        available = _available_locales()
        if not available:
            self.win.toast("No additional locales offered by "
                           "/etc/locale.gen")
            return
        rows = []
        for loc in available:
            row = Adw.ActionRow(title=loc, activatable=True)
            row.locale = loc
            rows.append(row)

        def on_pick(dialog, row):
            loc = row.locale
            dialog.close()
            self.win.toast(f"Generating {loc}…")

            def done(err):
                if err:
                    self.win.toast(f"Locale generation failed: {err}")
                    return
                self.st["locales"].append(loc)
                self.lang_row.set_model(
                    Gtk.StringList.new(self.st["locales"]))
                if self.st["lang"] in self.st["locales"]:
                    self.lang_row.set_selected(
                        self.st["locales"].index(self.st["lang"]))
                self.win.toast(f"{loc} is ready to use")

            run_async(lambda: _generate_locale(loc), done)

        ui.picker_dialog(self.win, "Add a language", "Search locales",
                         rows, on_pick)

    # ── shared ───────────────────────────────────────────────────────────────

    def _report(self, r, ok_msg):
        if r is None or r.returncode != 0:
            err = (r.stderr.strip() if r is not None and r.stderr
                   else "authorization failed or command missing")
            self.win.toast(f"Change failed: {err[:120]}")
        else:
            self.win.toast(ok_msg)
