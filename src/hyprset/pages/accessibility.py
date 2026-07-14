"""Accessibility page
Scope: live control of text scaling, cursor size, high contrast, animations, and overlay scrollbars.
NOTE: gnome-settings-daemon is not used, so sticky keys and slow keys are not available.
"""

from gi.repository import Adw

from .. import ui
from ..shell import sh
from ..system import (apply_cursor_live, apply_option_live,
                      gsettings_interface, run_async)

A11Y_SCHEMA = "org.gnome.desktop.a11y.interface"
IFACE = "org.gnome.desktop.interface"


def _gset(schema: str, key: str, value: str):
    sh(["gsettings", "set", schema, key, value])


def _read_state() -> dict:
    iface = gsettings_interface()
    hc = sh(["gsettings", "get", A11Y_SCHEMA,
             "high-contrast"]).stdout.strip()
    try:
        scale = float(iface.get("text-scaling-factor", 1.0))
    except ValueError:
        scale = 1.0
    try:
        cursor = int(iface.get("cursor-size", 24))
    except ValueError:
        cursor = 24
    return {
        "scale": scale,
        "cursor": cursor,
        "cursor_theme": iface.get("cursor-theme", "Adwaita"),
        "animations": iface.get("enable-animations", "true") == "true",
        "overlay_scroll": iface.get("overlay-scrolling",
                                    "true") == "true",
        "high_contrast": hc == "true",
    }


class AccessibilityPage(ui.AsyncPage):
    LOADING = "Reading settings…"

    def __init__(self, win):
        super().__init__(win)
        self._start(_read_state)

    def _build(self, st):
        if st is None:
            g = Adw.PreferencesGroup()
            g.add(Adw.ActionRow(title="gsettings is not available"))
            self.prefs.add(g)
            return
        self.prefs.add(self._seeing_group(st))
        self.prefs.add(self._motion_group(st))

    def _seeing_group(self, st):
        g = Adw.PreferencesGroup(
            title="Seeing",
            description="Applies to apps immediately; some pick it up "
                        "on their next start")

        scale = Adw.SpinRow.new_with_range(0.75, 2.0, 0.05)
        scale.set_title("Text size")
        scale.set_subtitle("1.00 is the normal size")
        scale.set_digits(2)
        scale.set_value(st["scale"])
        scale.connect("notify::value", lambda r, _p: run_async(
            lambda: _gset(IFACE, "text-scaling-factor",
                          f"{r.get_value():.2f}")))
        g.add(scale)

        contrast = Adw.SwitchRow(
            title="High contrast",
            subtitle="Stronger colors and outlines in GTK apps",
            active=st["high_contrast"])
        contrast.connect("notify::active", lambda r, _p: run_async(
            lambda: _gset(A11Y_SCHEMA, "high-contrast",
                          "true" if r.get_active() else "false")))
        g.add(contrast)

        # apply_cursor_live, not a bare gsettings write: hyprctl
        # setcursor is what actually resizes the compositor cursor —
        # gsettings alone only reaches GTK apps. The wait-cursor
        # round-trip forces the idle pointer to reload at the new size.
        def resize(s):
            self.win.set_cursor_from_name("wait")
            run_async(lambda: apply_cursor_live(st["cursor_theme"], s),
                      lambda _r: self.win.set_cursor(None))

        cursor, _ = ui.combo_row(
            "Cursor size", [24, 32, 48, 64], st["cursor"],
            display=lambda s: f"{s} px", on_select=resize)
        g.add(cursor)

        scrollbars = Adw.SwitchRow(
            title="Always show scrollbars",
            subtitle="Instead of the thin overlay that appears on "
                     "hover",
            active=not st["overlay_scroll"])
        scrollbars.connect("notify::active", lambda r, _p: run_async(
            lambda: _gset(IFACE, "overlay-scrolling",
                          "false" if r.get_active() else "true")))
        g.add(scrollbars)
        return g

    def _motion_group(self, st):
        g = Adw.PreferencesGroup(title="Motion")

        anim = Adw.SwitchRow(
            title="Reduce motion",
            subtitle="Turn off app and window animations",
            active=not st["animations"])

        def toggled(row, _pspec):
            off = row.get_active()

            def work():
                _gset(IFACE, "enable-animations",
                      "false" if off else "true")
                apply_option_live("animations:enabled",
                                  "0" if off else "1")

            run_async(work)

        anim.connect("notify::active", toggled)
        g.add(anim)
        return g
