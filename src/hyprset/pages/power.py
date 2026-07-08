"""Power & idle — hypridle timeouts, power profiles, battery status.

hypridle is a standalone daemon with its own config file; this page owns
the four idle actions it manages (dim, lock, screen off, suspend) plus the
sleep hooks, regenerating ~/.config/hypr/hypridle.conf on Apply. Listener
blocks the user added by hand are not preserved. Power profiles are applied
live through powerprofilesctl; battery is read-only from sysfs.
"""

import glob
import os
import re
import shutil

from gi.repository import Adw, GLib, Gtk

from .. import ui
from ..paths import HOME
from ..system import run_async, sh

HYPRIDLE_CONF = os.path.join(HOME, ".config", "hypr", "hypridle.conf")
LOCK_CMD = "pidof hyprlock || hyprlock"

# Each idle action: the on-timeout / on-resume commands hypridle runs, and
# how it is recognised when parsing an existing config back in.
ACTIONS = {
    "dim": {
        "title": "Dim the screen",
        "subtitle": "Lower the backlight (needs brightnessctl)",
        "on_timeout": "brightnessctl -s set 10%",
        "on_resume": "brightnessctl -r",
        "match": lambda c: "brightnessctl" in c and "set" in c,
        "default": (False, 3),
    },
    "lock": {
        "title": "Lock the screen",
        "subtitle": "Start hyprlock via the session lock",
        "on_timeout": "loginctl lock-session",
        "on_resume": "",
        "match": lambda c: "lock-session" in c or "hyprlock" in c,
        "default": (True, 5),
    },
    "dpms": {
        "title": "Turn off the screen",
        "subtitle": "Power down displays (DPMS)",
        "on_timeout": "hyprctl dispatch dpms off",
        "on_resume": "hyprctl dispatch dpms on",
        "match": lambda c: "dpms off" in c,
        "default": (True, 10),
    },
    "suspend": {
        "title": "Suspend the system",
        "subtitle": "Sleep the machine",
        "on_timeout": "systemctl suspend",
        "on_resume": "",
        "match": lambda c: "suspend" in c,
        "default": (False, 20),
    },
}
ACTION_ORDER = ["dim", "lock", "dpms", "suspend"]


# ── config parsing / rendering ───────────────────────────────────────────────

def read_hypridle() -> dict:
    m = {"lock_before_sleep": True, "dpms_after_sleep": True}
    for key in ACTION_ORDER:
        enabled, minutes = ACTIONS[key]["default"]
        m[f"{key}_enabled"], m[f"{key}_min"] = enabled, minutes
    try:
        text = open(HYPRIDLE_CONF).read()
    except OSError:
        return m

    gen = re.search(r"general\s*\{(.*?)\}", text, re.S)
    if gen:
        body = gen.group(1)
        m["lock_before_sleep"] = "before_sleep_cmd" in body
        m["dpms_after_sleep"] = "after_sleep_cmd" in body

    seen = set()
    for block in re.findall(r"listener\s*\{(.*?)\}", text, re.S):
        tm = re.search(r"timeout\s*=\s*(\d+)", block)
        cm = re.search(r"on-timeout\s*=\s*(.+)", block)
        if not tm or not cm:
            continue
        cmd = cm.group(1).strip()
        for key in ACTION_ORDER:
            if key not in seen and ACTIONS[key]["match"](cmd):
                seen.add(key)
                m[f"{key}_enabled"] = True
                m[f"{key}_min"] = max(1, round(int(tm.group(1)) / 60))
                break
    for key in ACTION_ORDER:
        if key not in seen:
            m[f"{key}_enabled"] = False
    return m


def render_hypridle(m: dict) -> str:
    out = ["# hypridle configuration written by Hyprset",
           "# https://wiki.hyprland.org/Hypr-Ecosystem/hypridle/", "",
           "general {",
           f"    lock_cmd = {LOCK_CMD}"]
    if m["lock_before_sleep"]:
        out.append("    before_sleep_cmd = loginctl lock-session")
    if m["dpms_after_sleep"]:
        out.append("    after_sleep_cmd = hyprctl dispatch dpms on")
    out += ["}", ""]
    for key in ACTION_ORDER:
        if not m[f"{key}_enabled"]:
            continue
        act = ACTIONS[key]
        out += ["listener {",
                f"    timeout = {m[f'{key}_min'] * 60}",
                f"    on-timeout = {act['on_timeout']}"]
        if act["on_resume"]:
            out.append(f"    on-resume = {act['on_resume']}")
        out += ["}", ""]
    return "\n".join(out) + "\n"


# ── logind (lid switch & power button) ───────────────────────────────────────
# System-wide behavior lives in systemd-logind, not Hyprland. The page
# manages one root-owned drop-in written through pkexec; logind re-reads
# its config on SIGHUP, so changes apply without a reboot.

LOGIND_DROPIN = "/etc/systemd/logind.conf.d/50-hyprset.conf"
LOGIND_ACTIONS = [
    ("Do nothing", "ignore"),
    ("Lock the session", "lock"),
    ("Suspend", "suspend"),
    ("Hibernate", "hibernate"),
    ("Suspend, then hibernate", "suspend-then-hibernate"),
    ("Power off", "poweroff"),
]
LOGIND_DEFAULTS = {"HandlePowerKey": "poweroff",
                   "HandleLidSwitch": "suspend",
                   "HandleLidSwitchExternalPower": "suspend"}


def _read_logind() -> dict:
    """Effective handle values: logind's built-in defaults, overridden by
    /etc/systemd/logind.conf, overridden by our drop-in."""
    values = dict(LOGIND_DEFAULTS)
    for path in ("/etc/systemd/logind.conf", LOGIND_DROPIN):
        try:
            with open(path) as f:
                for line in f:
                    k, _, v = line.strip().partition("=")
                    if k in values and v:
                        values[k] = v.strip()
        except OSError:
            pass
    return values


def _has_lid() -> bool:
    return bool(glob.glob("/proc/acpi/button/lid/*"))


# ── system probes ────────────────────────────────────────────────────────────

def _power_profiles() -> tuple:
    """(profiles, active) from powerprofilesctl, or ([], '') when absent."""
    if not shutil.which("powerprofilesctl"):
        return [], ""
    profiles = re.findall(r"^\s*\*?\s*([a-z-]+):",
                          sh(["powerprofilesctl", "list"]).stdout, re.M)
    active = sh(["powerprofilesctl", "get"]).stdout.strip()
    return profiles, active


def _battery_path() -> str:
    for p in sorted(glob.glob("/sys/class/power_supply/BAT*")):
        return p
    return ""


def _battery_status(path: str) -> str:
    def read(name):
        try:
            return open(os.path.join(path, name)).read().strip()
        except OSError:
            return ""
    cap, status = read("capacity"), read("status")
    if not cap:
        return "Unknown"
    return f"{cap}%  ·  {status}" if status else f"{cap}%"


# ── page ─────────────────────────────────────────────────────────────────────

class PowerPage(Gtk.Box):
    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.win = win
        self.m = read_hypridle()

        self.apply_btn = Gtk.Button(label="Apply")
        self.apply_btn.add_css_class("suggested-action")
        self.apply_btn.set_sensitive(False)
        self.apply_btn.connect("clicked", self._apply)
        self.append(ui.action_bar(
            "Idle actions are written to ~/.config/hypr/hypridle.conf "
            "and applied by restarting hypridle.", self.apply_btn))

        prefs = Adw.PreferencesPage()
        profiles = self._profile_group()
        if profiles is not None:
            prefs.add(profiles)
        battery = self._battery_group()
        if battery is not None:
            prefs.add(battery)
        prefs.add(self._idle_group())
        prefs.add(self._sleep_group())
        prefs.add(self._logind_group())
        prefs.add(self._daemon_group())
        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_child(prefs)
        self.append(scroll)

    # ── change plumbing ──────────────────────────────────────────────────────

    def _set(self, key, value):
        self.m[key] = value
        self.apply_btn.set_sensitive(True)

    # ── power profile (live) ─────────────────────────────────────────────────

    def _profile_group(self):
        profiles, active = _power_profiles()
        if not profiles:
            return None
        g = Adw.PreferencesGroup(title="Power profile")
        row = Adw.ComboRow(title="Profile",
                           subtitle="Applied immediately (power-profiles-daemon)")
        row.set_model(Gtk.StringList.new([p.capitalize() for p in profiles]))
        if active in profiles:
            row.set_selected(profiles.index(active))
        row.connect("notify::selected",
                    lambda r, _p: sh(["powerprofilesctl", "set",
                                      profiles[r.get_selected()]]))
        g.add(row)
        return g

    # ── battery (read-only) ──────────────────────────────────────────────────

    def _battery_group(self):
        path = _battery_path()
        if not path:
            return None
        g = Adw.PreferencesGroup(title="Battery")
        self._bat_path = path
        self._bat_row = Adw.ActionRow(title="Charge",
                                      subtitle=_battery_status(path))
        self._bat_row.add_prefix(
            Gtk.Image.new_from_icon_name("battery-symbolic"))
        g.add(self._bat_row)
        GLib.timeout_add_seconds(30, self._refresh_battery)
        return g

    def _refresh_battery(self):
        self._bat_row.set_subtitle(_battery_status(self._bat_path))
        return GLib.SOURCE_CONTINUE

    # ── idle timeouts ────────────────────────────────────────────────────────

    def _idle_group(self):
        g = Adw.PreferencesGroup(
            title="When idle",
            description="Each action fires after its own period of inactivity")
        for key in ACTION_ORDER:
            act = ACTIONS[key]
            row = Adw.ExpanderRow(title=act["title"], subtitle=act["subtitle"])
            row.set_show_enable_switch(True)
            row.set_enable_expansion(self.m[f"{key}_enabled"])
            row.connect("notify::enable-expansion",
                        lambda r, _p, k=key: self._set(f"{k}_enabled",
                                                       r.get_enable_expansion()))
            spin = Adw.SpinRow.new_with_range(1, 240, 1)
            spin.set_title("After (minutes)")
            spin.set_value(self.m[f"{key}_min"])
            spin.connect("notify::value",
                         lambda r, _p, k=key: self._set(f"{k}_min",
                                                        int(r.get_value())))
            row.add_row(spin)
            g.add(row)
        return g

    # ── sleep behavior ───────────────────────────────────────────────────────

    def _sleep_group(self):
        g = Adw.PreferencesGroup(title="Sleep behavior")
        lock = Adw.SwitchRow(title="Lock before sleep",
                             subtitle="Lock the session when suspending")
        lock.set_active(self.m["lock_before_sleep"])
        lock.connect("notify::active",
                     lambda r, _p: self._set("lock_before_sleep",
                                             r.get_active()))
        g.add(lock)
        dpms = Adw.SwitchRow(
            title="Wake displays after sleep",
            subtitle="Turn screens back on when resuming")
        dpms.set_active(self.m["dpms_after_sleep"])
        dpms.connect("notify::active",
                     lambda r, _p: self._set("dpms_after_sleep",
                                             r.get_active()))
        g.add(dpms)
        return g

    # ── lid & power button (logind) ──────────────────────────────────────────

    def _logind_group(self):
        self._logind = _read_logind()
        self._logind_rows = {}
        g = Adw.PreferencesGroup(
            title="Lid &amp; power button",
            description="System-wide (systemd-logind) — applying asks "
                        "for administrator access")
        btn = Gtk.Button(label="Apply", valign=Gtk.Align.CENTER)
        btn.add_css_class("suggested-action")
        btn.set_sensitive(False)
        btn.connect("clicked", self._apply_logind)
        self._logind_btn = btn
        g.set_header_suffix(btn)

        rows = [("HandlePowerKey", "Power button",
                 "Pressing the power button")]
        if _has_lid():
            rows += [("HandleLidSwitch", "Lid closed", "On battery"),
                     ("HandleLidSwitchExternalPower", "Lid closed on AC",
                      "Plugged in or docked")]
        values = [v for _label, v in LOGIND_ACTIONS]
        for key, title, sub in rows:
            row = Adw.ComboRow(title=title, subtitle=sub)
            row.set_model(Gtk.StringList.new(
                [label for label, _v in LOGIND_ACTIONS]))
            cur = self._logind.get(key)
            row.set_selected(values.index(cur) if cur in values else 0)
            row.connect("notify::selected",
                        lambda r, _p, k=key: self._logind_changed(k, r))
            self._logind_rows[key] = row
            g.add(row)
        return g

    def _logind_changed(self, key, row):
        self._logind[key] = LOGIND_ACTIONS[row.get_selected()][1]
        self._logind_btn.set_sensitive(True)

    def _apply_logind(self, _btn):
        lines = ["# Written by Hyprset — overrides /etc/systemd/logind.conf",
                 "[Login]"]
        lines += [f"{k}={self._logind[k]}" for k in self._logind_rows]
        content = "\n".join(lines) + "\n"
        # One pkexec covers the write and the HUP that makes logind
        # re-read its config; the content travels as $1, never through
        # shell interpolation.
        script = ("mkdir -p /etc/systemd/logind.conf.d && "
                  f"printf '%s' \"$1\" > {LOGIND_DROPIN} && "
                  "systemctl kill -s HUP systemd-logind")

        def done(r):
            if r and r.returncode == 0:
                self._logind_btn.set_sensitive(False)
                self.win.toast("Lid & power button behavior applied")
            else:
                err = r.stderr.strip().splitlines() if r and r.stderr else []
                self.win.toast(err[-1] if err
                               else "Authorization failed — nothing changed")

        run_async(lambda: sh(["pkexec", "sh", "-c", script, "sh", content]),
                  done)

    # ── daemon service ───────────────────────────────────────────────────────

    def _daemon_group(self):
        g = Adw.PreferencesGroup(
            title="Idle daemon",
            description="hypridle must be running for any of these to apply")
        enabled = sh(["systemctl", "--user", "is-enabled",
                      "hypridle"]).stdout.strip() == "enabled"
        row = Adw.SwitchRow(title="Start hypridle at login",
                            subtitle="Enable the hypridle user service")
        row.set_active(enabled)
        row.connect("notify::active", self._toggle_service)
        g.add(row)
        return g

    def _toggle_service(self, row, _p):
        verb = "enable" if row.get_active() else "disable"
        sh(["systemctl", "--user", verb, "--now", "hypridle"])

    # ── apply ────────────────────────────────────────────────────────────────

    def _apply(self, _btn):
        os.makedirs(os.path.dirname(HYPRIDLE_CONF), exist_ok=True)
        with open(HYPRIDLE_CONF, "w") as f:
            f.write(render_hypridle(self.m))
        sh(["systemctl", "--user", "try-restart", "hypridle"])
        self.apply_btn.set_sensitive(False)
        self.win.toast("Idle settings saved")
