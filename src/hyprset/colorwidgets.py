"""Rows for Hyprland color and gradient options.

Hyprland reports gradients as "AARRGGBB [AARRGGBB ...] Ndeg" strings and
plain colors as 0xAARRGGBB ints, but hl.config wants "rgba(RRGGBBAA)"
strings (in a { colors = ..., angle = ... } table for gradients) — the
helpers here convert both ways so pages only ever see Gdk.RGBA.
"""

import math
import re
import shutil

import cairo
from gi.repository import Adw, Gdk, Gtk

from .system import Raw, gradient_lua, pick_color_async


def rgba_from_argb(tok: str):
    """Gdk.RGBA from an 8-digit AARRGGBB hex string."""
    c = Gdk.RGBA()
    a, r, g, b = (int(tok[i:i + 2], 16) for i in (0, 2, 4, 6))
    c.red, c.green, c.blue, c.alpha = r / 255, g / 255, b / 255, a / 255
    return c


def rgba_to_hex(c) -> str:
    """'RRGGBBAA' hex (the rgba(...) argument order) from a Gdk.RGBA."""
    return "%02X%02X%02X%02X" % (round(c.red * 255), round(c.green * 255),
                                 round(c.blue * 255), round(c.alpha * 255))


def parse_gradient(s: str) -> tuple:
    """'eec9a227 ee8c6d1f 45deg' → ([Gdk.RGBA, ...], angle)."""
    colors, angle = [], 0
    for tok in s.split():
        if tok.endswith("deg"):
            try:
                angle = int(tok[:-3])
            except ValueError:
                pass
        elif re.fullmatch(r"[0-9a-fA-F]{8}", tok):
            colors.append(rgba_from_argb(tok))
    if not colors:
        colors = [rgba_from_argb("ffffffff")]
    return colors, angle


def _color_button(rgba, on_rgba):
    btn = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog(with_alpha=True),
                                valign=Gtk.Align.CENTER)
    btn.set_rgba(rgba)
    btn.connect("notify::rgba", lambda b, _p: on_rgba(b.get_rgba()))
    return btn


def _eyedrop_button(on_rgb):
    """Flat hyprpicker button, or None when hyprpicker isn't installed.
    on_rgb('RRGGBB') fires on the main loop after a successful pick."""
    if not shutil.which("hyprpicker"):
        return None
    btn = Gtk.Button(icon_name="color-select-symbolic",
                     valign=Gtk.Align.CENTER)
    btn.add_css_class("flat")
    btn.set_tooltip_text("Pick a color from the screen (hyprpicker)")
    btn.connect("clicked",
                lambda _b: pick_color_async(lambda v: v and on_rgb(v)))
    return btn


# ── Gradient row ─────────────────────────────────────────────────────────────

class GradientRow(Adw.ExpanderRow):
    """Expander for a gradient option: one row per color stop, an angle
    row, and a live preview strip in the header.

    on_change: callback(Raw) with the hl.config gradient table after any
    user edit (stop color, stop count, angle).
    """

    MAX_STOPS = 4

    def __init__(self, on_change):
        super().__init__()
        self._on_change = on_change
        self._loading = False
        self._colors = [rgba_from_argb("ffffffff")]
        self._angle = 0
        self._stop_rows = []

        self._preview = Gtk.DrawingArea(content_width=72, content_height=22,
                                        valign=Gtk.Align.CENTER)
        self._preview.set_draw_func(self._draw_preview)
        self.add_suffix(self._preview)

        self._angle_row = Adw.SpinRow.new_with_range(0, 360, 5)
        self._angle_row.set_title("Angle")
        self._angle_row.set_subtitle("Gradient direction (degrees)")
        self._angle_row.connect("notify::value", self._angle_edited)

        add_row = Adw.ButtonRow(title="Add color stop",
                                start_icon_name="list-add-symbolic")
        add_row.connect("activated", self._add_stop)
        self._add_row = add_row

        self._built = False
        self._rebuild_rows()

    def set_from_option(self, gradient_str: str):
        self._loading = True
        self._colors, self._angle = parse_gradient(gradient_str)
        self._rebuild_rows()
        self._angle_row.set_value(self._angle)
        self._loading = False
        self._preview.queue_draw()

    # ── construction ─────────────────────────────────────────────────────────

    def _rebuild_rows(self):
        if self._built:
            for row in self._stop_rows:
                self.remove(row)
            self.remove(self._angle_row)
            self.remove(self._add_row)
        self._built = True
        self._stop_rows = []
        for i, rgba in enumerate(self._colors):
            row = self._stop_row(i, rgba)
            self._stop_rows.append(row)
            self.add_row(row)
        self.add_row(self._angle_row)
        self._add_row.set_visible(len(self._colors) < self.MAX_STOPS)
        self.add_row(self._add_row)

    def _stop_row(self, i, rgba):
        row = Adw.ActionRow(title=f"Color {i + 1}")
        eye = _eyedrop_button(lambda rgb, i=i: self._picked(i, rgb))
        if eye is not None:
            row.add_suffix(eye)
        row.add_suffix(_color_button(
            rgba, lambda c, i=i: self._stop_edited(i, c)))
        if len(self._colors) > 1:
            rm = Gtk.Button(icon_name="user-trash-symbolic",
                            valign=Gtk.Align.CENTER)
            rm.add_css_class("flat")
            rm.set_tooltip_text("Remove this color stop")
            rm.connect("clicked", lambda _b, i=i: self._remove_stop(i))
            row.add_suffix(rm)
        return row

    # ── edits ────────────────────────────────────────────────────────────────

    def _stop_edited(self, i, rgba):
        self._colors[i] = rgba
        self._emit()

    def _picked(self, i, rgb):
        """hyprpicker gives RGB only; the stop keeps its alpha."""
        c = rgba_from_argb("%02X%s" % (round(self._colors[i].alpha * 255),
                                       rgb))
        self._colors[i] = c
        self._loading = True
        self._rebuild_rows()
        self._loading = False
        self._emit()

    def _angle_edited(self, row, _p):
        self._angle = int(row.get_value())
        self._emit()

    def _add_stop(self, _row):
        self._colors.append(self._colors[-1].copy())
        self._loading = True
        self._rebuild_rows()
        self._loading = False
        self._emit()

    def _remove_stop(self, i):
        del self._colors[i]
        self._loading = True
        self._rebuild_rows()
        self._loading = False
        self._emit()

    def _emit(self):
        if self._loading:
            return
        self._preview.queue_draw()
        self._on_change(gradient_lua([rgba_to_hex(c) for c in self._colors],
                                     self._angle))

    # ── preview ──────────────────────────────────────────────────────────────

    def _draw_preview(self, _area, cr, w, h):
        r = 6
        cr.new_path()
        cr.arc(r, r, r, math.pi, 1.5 * math.pi)
        cr.arc(w - r, r, r, 1.5 * math.pi, 2 * math.pi)
        cr.arc(w - r, h - r, r, 0, 0.5 * math.pi)
        cr.arc(r, h - r, r, 0.5 * math.pi, math.pi)
        cr.close_path()
        rad = math.radians(self._angle)
        dx, dy = math.cos(rad), math.sin(rad)
        half = (abs(dx) * w + abs(dy) * h) / 2
        cx, cy = w / 2, h / 2
        grad = cairo.LinearGradient(cx - dx * half, cy + dy * half,
                                    cx + dx * half, cy - dy * half)
        n = len(self._colors)
        for i, c in enumerate(self._colors):
            grad.add_color_stop_rgba(i / max(n - 1, 1),
                                     *self._rgba_tuple(c))
        cr.set_source(grad)
        cr.fill()

    @staticmethod
    def _rgba_tuple(c):
        return (c.red, c.green, c.blue, c.alpha)


# ── Plain color row ──────────────────────────────────────────────────────────

class ColorRow(Adw.ActionRow):
    """Row for a plain color option (reported as a 0xAARRGGBB int).

    on_change: callback(Raw) with the color as a Lua hex integer.
    """

    def __init__(self, on_change):
        super().__init__()
        self._on_change = on_change
        self._loading = False

        eye = _eyedrop_button(self._picked)
        if eye is not None:
            self.add_suffix(eye)
        self._btn = _color_button(rgba_from_argb("ffffffff"), self._edited)
        self.add_suffix(self._btn)

    def set_from_option(self, value: int):
        self._loading = True
        self._btn.set_rgba(rgba_from_argb("%08X" % (int(value) & 0xFFFFFFFF)))
        self._loading = False

    def _edited(self, rgba):
        if self._loading:
            return
        self._on_change(Raw("0x%02X%02X%02X%02X" % (
            round(rgba.alpha * 255), round(rgba.red * 255),
            round(rgba.green * 255), round(rgba.blue * 255))))

    def _picked(self, rgb):
        alpha = round(self._btn.get_rgba().alpha * 255)
        self._btn.set_rgba(rgba_from_argb("%02X%s" % (alpha, rgb)))
