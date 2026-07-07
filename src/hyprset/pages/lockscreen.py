"""hyprlock appearance & behavior — writes ~/.config/hypr/hyprlock.conf.

hyprlock is a standalone tool with its own config file (not part of the
Lua Hyprland config), so this page owns that whole file: it parses the
keys it manages back out on load and regenerates the file on Apply. Any
extra widgets a user hand-added are not preserved.
"""

import os
import re
import shutil
import subprocess

from gi.repository import Adw, Gdk, Gtk

from ..colorwidgets import rgba_to_hex
from ..paths import HOME

HYPRLOCK_CONF = os.path.join(HOME, ".config", "hypr", "hyprlock.conf")

# Fixed vertical anchors (px above screen centre) for the label stack, so
# the page can expose per-label content without a position picker per row.
_CLOCK_Y, _DATE_Y, _GREET_Y, _INPUT_Y = 180, 110, 55, -40

DEFAULTS = {
    "font": "Monospace",
    "hide_cursor": True,
    "ignore_empty_input": False,
    "fail_timeout": 2000,
    "fp_enabled": False,
    "fp_ready": "Scan fingerprint to unlock",
    "bg_mode": "screenshot",           # screenshot | image | color
    "bg_path": "",
    "bg_color": "111111FF",
    "blur_passes": 3,
    "blur_size": 8,
    "brightness": 0.82,
    "vibrancy": 0.17,
    "noise": 0.012,
    "if_size": "20%, 5%",
    "outline_thickness": 3,
    "if_rounding": 15,
    "inner_color": "1E1E2ECC",
    "outer_color": "89B4FAFF",
    "check_color": "A6E3A1FF",
    "fail_color": "F38BA8FF",
    "font_color": "CDD6F4FF",
    "placeholder": "Input password...",
    "hide_input": False,
    "fade_on_empty": False,
    "if_valign": "center",
    "clock_enabled": True,
    "clock_size": 90,
    "clock_color": "CDD6F4FF",
    "date_enabled": True,
    "date_format": "%A, %d %B %Y",
    "date_size": 22,
    "greet_enabled": False,
    "greet_text": "Hello $USER",
    "greet_size": 24,
}

_VALIGN = ["top", "center", "bottom"]


# ── config parsing / rendering ───────────────────────────────────────────────

def _b(v) -> str:
    return "true" if v else "false"

def _truthy(s: str) -> bool:
    return s.strip().lower() in ("true", "1", "yes", "on")

def _col(hexstr: str) -> str:
    return f"rgba({hexstr.lower()})"

def _parse_color(s: str, default: str) -> str:
    """Any hyprlock color literal → 'RRGGBBAA' hex (uppercase)."""
    s = s.strip()
    m = re.match(r"rgba\(\s*([0-9a-fA-F]{8})\s*\)", s)
    if m:
        return m.group(1).upper()
    m = re.match(r"rgb\(\s*([0-9a-fA-F]{6})\s*\)", s)
    if m:
        return (m.group(1) + "FF").upper()
    m = re.match(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)"
                 r"\s*(?:,\s*([\d.]+))?\s*\)", s)
    if m:
        a = round(float(m.group(4)) * 255) if m.group(4) else 255
        return "%02X%02X%02X%02X" % (int(m.group(1)), int(m.group(2)),
                                     int(m.group(3)), a)
    m = re.match(r"0x([0-9a-fA-F]{8})", s)   # 0xAARRGGBB
    if m:
        argb = m.group(1)
        return (argb[2:] + argb[:2]).upper()
    return default


def _parse_tree(text: str) -> dict:
    """Brace-block parse into {name -> keys dict} plus a 'labels' list and
    the '$font' variable. Handles the single nested block (auth.fingerprint).
    """
    root = {"keys": {}, "children": []}
    stack = [root]
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if line.endswith("{"):
            node = {"name": line[:-1].strip(), "keys": {}, "children": []}
            stack[-1]["children"].append(node)
            stack.append(node)
        elif line == "}":
            if len(stack) > 1:
                stack.pop()
        elif "=" in line:
            k, v = line.split("=", 1)
            stack[-1]["keys"][k.strip()] = v.strip()
    return root


def read_hyprlock() -> dict:
    m = dict(DEFAULTS)
    try:
        text = open(HYPRLOCK_CONF).read()
    except OSError:
        return m

    fm = re.search(r"^\s*\$font\s*=\s*(.+)$", text, re.M)
    if fm:
        m["font"] = fm.group(1).strip()

    tree = _parse_tree(text)
    by_name = {}
    labels = []
    fp = {}
    for node in tree["children"]:
        if node["name"] == "label":
            labels.append(node["keys"])
        elif node["name"] == "auth":
            for child in node["children"]:
                if child["name"] == "fingerprint":
                    fp = child["keys"]
        else:
            by_name[node["name"]] = node["keys"]

    g = by_name.get("general", {})
    if "hide_cursor" in g:
        m["hide_cursor"] = _truthy(g["hide_cursor"])
    if "ignore_empty_input" in g:
        m["ignore_empty_input"] = _truthy(g["ignore_empty_input"])
    if g.get("fail_timeout", "").isdigit():
        m["fail_timeout"] = int(g["fail_timeout"])

    if "enabled" in fp:
        m["fp_enabled"] = _truthy(fp["enabled"])
    if "ready_message" in fp:
        m["fp_ready"] = fp["ready_message"]

    bg = by_name.get("background", {})
    path = bg.get("path", "").strip()
    if "color" in bg and not path:
        m["bg_mode"] = "color"
        m["bg_color"] = _parse_color(bg["color"], m["bg_color"])
    elif path == "screenshot":
        m["bg_mode"] = "screenshot"
    elif path:
        m["bg_mode"] = "image"
        m["bg_path"] = path
    _int(bg, "blur_passes", m); _int(bg, "blur_size", m)
    _float(bg, "brightness", m); _float(bg, "vibrancy", m)
    _float(bg, "noise", m)

    f = by_name.get("input-field", {})
    if "size" in f:
        m["if_size"] = f["size"]
    _int(f, "outline_thickness", m)
    if "rounding" in f and _isint(f["rounding"]):
        m["if_rounding"] = int(f["rounding"])
    for key, mk in (("inner_color", "inner_color"),
                    ("outer_color", "outer_color"),
                    ("check_color", "check_color"),
                    ("fail_color", "fail_color"),
                    ("font_color", "font_color")):
        if key in f:
            m[mk] = _parse_color(f[key], m[mk])
    if "placeholder_text" in f:
        m["placeholder"] = re.sub(r"</?i>", "", f["placeholder_text"]).strip()
    if "hide_input" in f:
        m["hide_input"] = _truthy(f["hide_input"])
    if "fade_on_empty" in f:
        m["fade_on_empty"] = _truthy(f["fade_on_empty"])
    if f.get("valign") in _VALIGN:
        m["if_valign"] = f["valign"]

    _read_labels(labels, m)
    return m


def _read_labels(labels, m):
    m["clock_enabled"] = m["date_enabled"] = m["greet_enabled"] = False
    for lb in labels:
        text = lb.get("text", "")
        size = lb.get("font_size", "")
        if "$TIME" in text:
            m["clock_enabled"] = True
            if size.isdigit():
                m["clock_size"] = int(size)
            if "color" in lb:
                m["clock_color"] = _parse_color(lb["color"], m["clock_color"])
        elif text.startswith("cmd"):
            dm = re.search(r'date\s+\+"?([^"]+)"?', text)
            if dm:
                m["date_enabled"] = True
                m["date_format"] = dm.group(1)
                if size.isdigit():
                    m["date_size"] = int(size)
        elif text:
            m["greet_enabled"] = True
            m["greet_text"] = text
            if size.isdigit():
                m["greet_size"] = int(size)


def _isint(s: str) -> bool:
    return re.fullmatch(r"-?\d+", s.strip()) is not None

def _int(src, key, m):
    if key in src and _isint(src[key]):
        m[key] = int(src[key])

def _float(src, key, m):
    try:
        m[key] = float(src[key])
    except (KeyError, ValueError):
        pass


def render_hyprlock(m: dict) -> str:
    out = ["# hyprlock configuration written by Hyprset",
           "# https://wiki.hyprland.org/Hypr-Ecosystem/hyprlock/", "",
           f"$font = {m['font']}", "",
           "general {",
           f"    hide_cursor = {_b(m['hide_cursor'])}",
           f"    ignore_empty_input = {_b(m['ignore_empty_input'])}",
           f"    fail_timeout = {m['fail_timeout']}",
           "}", "",
           "auth {", "    fingerprint {",
           f"        enabled = {_b(m['fp_enabled'])}",
           f"        ready_message = {m['fp_ready']}",
           "    }", "}", "",
           "background {", "    monitor ="]
    if m["bg_mode"] == "color":
        out.append(f"    color = {_col(m['bg_color'])}")
    else:
        path = "screenshot" if m["bg_mode"] == "screenshot" else m["bg_path"]
        out += [f"    path = {path}",
                f"    blur_passes = {m['blur_passes']}",
                f"    blur_size = {m['blur_size']}",
                f"    brightness = {m['brightness']:g}",
                f"    vibrancy = {m['vibrancy']:g}",
                f"    noise = {m['noise']:g}"]
    out += ["}", "",
            "input-field {", "    monitor =",
            f"    size = {m['if_size']}",
            f"    outline_thickness = {m['outline_thickness']}",
            f"    rounding = {m['if_rounding']}",
            f"    inner_color = {_col(m['inner_color'])}",
            f"    outer_color = {_col(m['outer_color'])}",
            f"    check_color = {_col(m['check_color'])}",
            f"    fail_color = {_col(m['fail_color'])}",
            f"    font_color = {_col(m['font_color'])}",
            "    font_family = $font",
            f"    placeholder_text = <i>{m['placeholder']}</i>",
            f"    hide_input = {_b(m['hide_input'])}",
            f"    fade_on_empty = {_b(m['fade_on_empty'])}",
            f"    position = 0, {_INPUT_Y}",
            "    halign = center",
            f"    valign = {m['if_valign']}",
            "}"]
    if m["clock_enabled"]:
        out += _label("$TIME", m["clock_size"], _CLOCK_Y,
                      color=m["clock_color"])
    if m["date_enabled"]:
        fmt = m["date_format"]
        out += _label(f'cmd[update:60000] date +"{fmt}"', m["date_size"],
                      _DATE_Y)
    if m["greet_enabled"]:
        out += _label(m["greet_text"], m["greet_size"], _GREET_Y)
    return "\n".join(out) + "\n"


def _label(text, size, y, color=None):
    lines = ["", "label {", "    monitor =", f"    text = {text}",
             f"    font_size = {size}", "    font_family = $font"]
    if color:
        lines.append(f"    color = {_col(color)}")
    lines += [f"    position = 0, {y}", "    halign = center",
              "    valign = center", "}"]
    return lines


# ── colour row ───────────────────────────────────────────────────────────────

def _rgba(hexstr: str):
    c = Gdk.RGBA()
    r, g, b, a = (int(hexstr[i:i + 2], 16) for i in (0, 2, 4, 6))
    c.red, c.green, c.blue, c.alpha = r / 255, g / 255, b / 255, a / 255
    return c


class _ColorRow(Adw.ActionRow):
    """Row with a color button; on_change('RRGGBBAA') after each edit."""

    def __init__(self, title, subtitle, value, on_change):
        super().__init__(title=title, subtitle=subtitle)
        self._on_change = on_change
        self._loading = False
        self._btn = Gtk.ColorDialogButton(
            dialog=Gtk.ColorDialog(with_alpha=True), valign=Gtk.Align.CENTER)
        self._btn.set_rgba(_rgba(value))
        self._btn.connect("notify::rgba", self._edited)
        self.add_suffix(self._btn)

    def _edited(self, _btn, _p):
        if not self._loading:
            self._on_change(rgba_to_hex(self._btn.get_rgba()))


# ── page ─────────────────────────────────────────────────────────────────────

class LockscreenPage(Gtk.Box):
    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.win = win
        self.m = read_hyprlock()
        self._dirty = False

        bar = Gtk.Box(spacing=8, margin_top=12, margin_bottom=6,
                      margin_start=16, margin_end=16)
        hint = Gtk.Label(
            label="Settings are written to ~/.config/hypr/hyprlock.conf.",
            xalign=0, hexpand=True, wrap=True)
        hint.add_css_class("theme-sub")
        bar.append(hint)
        self.test_btn = Gtk.Button(label="Test Lock")
        self.test_btn.set_tooltip_text(
            "Lock the screen now to preview (unlock with your password)")
        self.test_btn.set_sensitive(shutil.which("hyprlock") is not None)
        self.test_btn.connect("clicked", self._test)
        bar.append(self.test_btn)
        self.apply_btn = Gtk.Button(label="Apply")
        self.apply_btn.add_css_class("suggested-action")
        self.apply_btn.set_sensitive(False)
        self.apply_btn.connect("clicked", self._apply)
        bar.append(self.apply_btn)
        self.append(bar)

        prefs = Adw.PreferencesPage()
        prefs.add(self._general_group())
        prefs.add(self._background_group())
        prefs.add(self._input_group())
        prefs.add(self._labels_group())
        prefs.add(self._auth_group())
        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_child(prefs)
        self.append(scroll)

    # ── change plumbing ──────────────────────────────────────────────────────

    def _set(self, key, value):
        self.m[key] = value
        self._dirty = True
        self.apply_btn.set_sensitive(True)

    def _switch(self, key, title, subtitle):
        row = Adw.SwitchRow(title=title, subtitle=subtitle)
        row.set_active(bool(self.m[key]))
        row.connect("notify::active",
                    lambda r, _p: self._set(key, r.get_active()))
        return row

    def _spin(self, key, title, subtitle, lo, hi, step):
        row = Adw.SpinRow.new_with_range(lo, hi, step)
        row.set_title(title)
        row.set_subtitle(subtitle)
        row.set_value(self.m[key])
        row.connect("notify::value",
                    lambda r, _p: self._set(key, int(r.get_value())))
        return row

    def _entry(self, key, title):
        row = Adw.EntryRow(title=title)
        row.set_text(str(self.m[key]))
        row.connect("changed", lambda r: self._set(key, r.get_text()))
        return row

    def _color(self, key, title, subtitle):
        return _ColorRow(title, subtitle, self.m[key],
                         lambda hexstr: self._set(key, hexstr))

    # ── groups ───────────────────────────────────────────────────────────────

    def _general_group(self):
        g = Adw.PreferencesGroup(title="General")
        g.add(self._entry("font", "Font family"))
        g.add(self._switch("hide_cursor", "Hide cursor",
                           "Don't show the mouse pointer on the lock screen"))
        g.add(self._switch("ignore_empty_input", "Ignore empty submit",
                           "Pressing Enter with no password does nothing"))
        g.add(self._spin("fail_timeout", "Fail message timeout",
                        "How long a failed attempt is shown (ms)",
                        500, 10000, 250))
        return g

    def _background_group(self):
        g = Adw.PreferencesGroup(
            title="Background",
            description="What is drawn behind the lock screen")
        combo = Adw.ComboRow(title="Source")
        combo.set_model(Gtk.StringList.new(
            ["Blurred screenshot", "Image file", "Solid color"]))
        combo.set_selected(["screenshot", "image", "color"]
                           .index(self.m["bg_mode"]))
        combo.connect("notify::selected", self._bg_mode_changed)
        g.add(combo)

        self._bg_path_row = self._entry("bg_path", "Image path")
        g.add(self._bg_path_row)
        self._bg_color_row = self._color("bg_color", "Fill color", "")
        g.add(self._bg_color_row)

        self._blur_rows = [
            self._spin("blur_passes", "Blur passes",
                      "More passes = softer blur (0 disables)", 0, 10, 1),
            self._spin("blur_size", "Blur size", "Blur radius", 1, 30, 1),
        ]
        for row in self._blur_rows:
            g.add(row)
        self._update_bg_rows()
        return g

    def _bg_mode_changed(self, combo, _p):
        self._set("bg_mode", ["screenshot", "image", "color"]
                  [combo.get_selected()])
        self._update_bg_rows()

    def _update_bg_rows(self):
        mode = self.m["bg_mode"]
        self._bg_path_row.set_visible(mode == "image")
        self._bg_color_row.set_visible(mode == "color")
        for row in self._blur_rows:
            row.set_visible(mode != "color")

    def _input_group(self):
        g = Adw.PreferencesGroup(
            title="Password field",
            description="The box you type your password into")
        g.add(self._entry("if_size", "Size (width, height)"))
        valign = Adw.ComboRow(title="Vertical position")
        valign.set_model(Gtk.StringList.new(["Top", "Center", "Bottom"]))
        valign.set_selected(_VALIGN.index(self.m["if_valign"]))
        valign.connect("notify::selected",
                       lambda r, _p: self._set("if_valign",
                                               _VALIGN[r.get_selected()]))
        g.add(valign)
        g.add(self._spin("outline_thickness", "Outline thickness", "",
                        0, 20, 1))
        g.add(self._spin("if_rounding", "Corner rounding",
                        "-1 for a fully rounded pill", -1, 50, 1))
        g.add(self._entry("placeholder", "Placeholder text"))
        g.add(self._color("inner_color", "Fill color", "Field background"))
        g.add(self._color("outer_color", "Outline color", ""))
        g.add(self._color("font_color", "Text color", ""))
        g.add(self._color("check_color", "Checking color",
                         "Shown while verifying the password"))
        g.add(self._color("fail_color", "Fail color", "Shown on a wrong "
                         "password"))
        g.add(self._switch("hide_input", "Hide input length",
                           "Don't reveal how many characters were typed"))
        g.add(self._switch("fade_on_empty", "Fade when empty",
                           "Fade the field out after a moment of inactivity"))
        return g

    def _labels_group(self):
        g = Adw.PreferencesGroup(
            title="Clock & labels",
            description="Text widgets shown above the password field")

        clock = Adw.ExpanderRow(title="Clock", subtitle="Large $TIME display")
        clock.set_show_enable_switch(True)
        clock.set_enable_expansion(self.m["clock_enabled"])
        clock.connect("notify::enable-expansion",
                      lambda r, _p: self._set("clock_enabled",
                                              r.get_enable_expansion()))
        clock.add_row(self._spin("clock_size", "Font size", "", 8, 240, 2))
        clock.add_row(self._color("clock_color", "Color", ""))
        g.add(clock)

        date = Adw.ExpanderRow(title="Date", subtitle="Updated every minute")
        date.set_show_enable_switch(True)
        date.set_enable_expansion(self.m["date_enabled"])
        date.connect("notify::enable-expansion",
                     lambda r, _p: self._set("date_enabled",
                                             r.get_enable_expansion()))
        date.add_row(self._entry("date_format", "Format (date +…)"))
        date.add_row(self._spin("date_size", "Font size", "", 8, 120, 2))
        g.add(date)

        greet = Adw.ExpanderRow(title="Greeting",
                                subtitle="A message such as “Hello $USER”")
        greet.set_show_enable_switch(True)
        greet.set_enable_expansion(self.m["greet_enabled"])
        greet.connect("notify::enable-expansion",
                      lambda r, _p: self._set("greet_enabled",
                                              r.get_enable_expansion()))
        greet.add_row(self._entry("greet_text", "Text"))
        greet.add_row(self._spin("greet_size", "Font size", "", 8, 120, 2))
        g.add(greet)
        return g

    def _auth_group(self):
        g = Adw.PreferencesGroup(
            title="Authentication",
            description="Fingerprint unlock requires fprintd and an enrolled "
                        "finger")
        g.add(self._switch("fp_enabled", "Fingerprint unlock",
                           "Allow unlocking with a fingerprint reader"))
        g.add(self._entry("fp_ready", "Prompt message"))
        return g

    # ── actions ──────────────────────────────────────────────────────────────

    def _apply(self, _btn):
        os.makedirs(os.path.dirname(HYPRLOCK_CONF), exist_ok=True)
        with open(HYPRLOCK_CONF, "w") as f:
            f.write(render_hyprlock(self.m))
        self._dirty = False
        self.apply_btn.set_sensitive(False)
        self.win.toast("Lock screen settings saved")

    def _test(self, _btn):
        if self._dirty:
            self._apply(None)
        subprocess.Popen(["hyprlock"], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
