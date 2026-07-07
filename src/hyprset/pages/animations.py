"""Animations page: per-leaf animation tree + bezier curve presets.

Live edits go through hl.animation / hl.curve (hyprctl eval); persisted
entries are animation:<leaf>= and bezier:<name>= lines in the theme's
hypr-settings.conf, which theme.lua replays (curves before animations) on
every reload. Editing a spring-driven leaf rewrites it as bezier-driven —
the JSON side of hyprctl only reports beziers.
"""

import re

from gi.repository import Adw, Gtk

from ..system import (animation_lua, apply_animation_live, apply_curve_live,
                      curve_lua, get_animations)
from .settings_base import SchemaSettingsPage

FAMILIES = [
    ("Global and Borders", ("global", "border", "borderangle",
                            "zoomFactor")),
    ("Windows", ("windows", "windowsIn", "windowsOut", "windowsMove")),
    ("Fade", ("fade", "fadeIn", "fadeOut", "fadeSwitch", "fadeShadow",
              "fadeDim", "fadeGlow")),
    ("Workspaces", ("workspaces", "workspacesIn", "workspacesOut",
                    "specialWorkspace", "specialWorkspaceIn",
                    "specialWorkspaceOut")),
    ("Layers and Misc", ("layers", "layersIn", "layersOut", "fadeLayersIn",
                         "fadeLayersOut", "monitorAdded")),
]

PRESET_CURVES = [
    ("linear",         (0.0, 0.0, 1.0, 1.0)),
    ("ease",           (0.25, 0.1, 0.25, 1.0)),
    ("easeIn",         (0.42, 0.0, 1.0, 1.0)),
    ("easeOut",        (0.0, 0.0, 0.58, 1.0)),
    ("easeInOut",      (0.42, 0.0, 0.58, 1.0)),
    ("easeOutQuint",   (0.23, 1.0, 0.32, 1.0)),
    ("easeInOutCubic", (0.65, 0.05, 0.36, 1.0)),
    ("easeOutBack",    (0.34, 1.56, 0.64, 1.0)),
]


def _style_hint(leaf: str):
    """Valid style values for a leaf, or None when it takes no style."""
    for prefix, hint in (("windows", "slide, popin 80%, gnomed"),
                         ("specialWorkspace", "slide, slidevert, fade"),
                         ("workspaces", "slide, slidevert, fade, slidefade"),
                         ("layers", "slide, popin, fade"),
                         ("borderangle", "once, loop")):
        if leaf.startswith(prefix):
            return hint
    return None


def _points_label(points) -> str:
    return ", ".join("%g" % p for p in points)


# ── Curve preview ────────────────────────────────────────────────────────────

class CurvePreview(Gtk.DrawingArea):
    """Cubic-bezier thumbnail: the easing curve from (0,0) to (1,1)."""

    def __init__(self, points, width=64, height=44):
        super().__init__(content_width=width, content_height=height,
                         valign=Gtk.Align.CENTER)
        self._points = points
        self.set_draw_func(self._draw)

    def set_points(self, points):
        self._points = points
        self.queue_draw()

    def _draw(self, _area, cr, w, h):
        pad = 6
        x0, y0, x1, y1 = self._points

        def px(x):
            return pad + x * (w - 2 * pad)

        def py(y):
            return h - pad - y * (h - 2 * pad)

        c = self.get_color()
        cr.set_source_rgba(c.red, c.green, c.blue, 0.25)
        cr.set_line_width(1)
        cr.move_to(px(0), py(0))
        cr.line_to(px(1), py(1))
        cr.stroke()
        cr.set_source_rgba(c.red, c.green, c.blue, 0.9)
        cr.set_line_width(2)
        cr.move_to(px(0), py(0))
        cr.curve_to(px(x0), py(y0), px(x1), py(y1), px(1), py(1))
        cr.stroke()


# ── Per-leaf row ─────────────────────────────────────────────────────────────

class AnimRow(Adw.ExpanderRow):
    """One animation leaf: enable switch in the header; speed, curve and
    (for leaves that take one) style rows inside.

    on_change: callback(leaf, props) with the full row state
    (enabled/speed/bezier/style) after any user edit.
    """

    def __init__(self, anim, bezier_model, on_change):
        super().__init__(title=anim["name"], show_enable_switch=True)
        self.leaf = anim["name"]
        self._on_change = on_change
        self._model = bezier_model
        self._loading = True

        self._speed = Adw.SpinRow.new_with_range(0.1, 20, 0.1)
        self._speed.set_digits(2)
        self._speed.set_title("Speed")
        self._speed.set_subtitle("Duration (1 = 100 ms)")
        self._speed.connect("notify::value", self._edited)
        self.add_row(self._speed)

        self._curve = Adw.ComboRow(title="Curve", model=bezier_model)
        self._curve.connect("notify::selected", self._edited)
        self.add_row(self._curve)

        self._style = None
        hint = _style_hint(self.leaf)
        if hint:
            self._style = Adw.EntryRow(title=f"Style — {hint}")
            self._style.set_show_apply_button(True)
            self._style.connect("apply", self._edited)
            self.add_row(self._style)

        self.connect("notify::enable-expansion", self._edited)
        self.set_state(anim)

    def set_state(self, anim):
        self._loading = True
        self.set_enable_expansion(bool(anim["enabled"]))
        self._speed.set_value(max(anim["speed"], 0.1))
        names = [self._model.get_string(i)
                 for i in range(self._model.get_n_items())]
        bezier = anim["bezier"] if anim["bezier"] in names else "default"
        if bezier in names:
            self._curve.set_selected(names.index(bezier))
        if self._style is not None:
            self._style.set_text(anim["style"])
        self._loading = False

    def _edited(self, *_args):
        if self._loading:
            return
        item = self._curve.get_selected_item()
        self._on_change(self.leaf, {
            "enabled": self.get_enable_expansion(),
            "speed": round(self._speed.get_value(), 2),
            "bezier": item.get_string() if item else "",
            "style": self._style.get_text().strip() if self._style else "",
        })


# ── Page ─────────────────────────────────────────────────────────────────────

class AnimationsPage(SchemaSettingsPage):
    def __init__(self, win):
        self._anims, beziers = get_animations()
        self._bezier_model = Gtk.StringList.new([b["name"] for b in beziers])
        self._curves_group = None
        self._curve_rows = {}    # name -> (row, preview)
        self._curve_points = {}  # name -> (x0, y0, x1, y1)
        self._anim_rows = {}     # leaf -> AnimRow
        self._pending_beziers = beziers

        present = [a["name"] for a in self._anims]
        assigned, families = set(), []
        for title, leaves in FAMILIES:
            members = [l for l in leaves if l in present]
            assigned.update(members)
            families.append((title, members))
        extras = sorted(set(present) - assigned)
        families[-1] = (families[-1][0], families[-1][1] + extras)

        schema = [
            ("General", None, [
                ("animations:enabled", "Animations",
                 "Master switch for all animations", "bool", None)]),
            self._build_curves_group,
        ]
        schema += [lambda t=title, m=members: self._build_family_group(t, m)
                   for title, members in families if members]
        super().__init__(win, schema)

    # ── group construction ───────────────────────────────────────────────────

    def _build_curves_group(self):
        group = Adw.PreferencesGroup(
            title="Easing Curves",
            description="Bezier presets available to the animations below.")
        add = Gtk.Button(icon_name="list-add-symbolic",
                         valign=Gtk.Align.CENTER)
        add.add_css_class("flat")
        add.set_tooltip_text("Define a new easing curve")
        add.connect("clicked", lambda _b: self._open_curve_dialog(None))
        group.set_header_suffix(add)
        self._curves_group = group
        for b in self._pending_beziers:
            self._add_curve_row(b["name"],
                                (b["X0"], b["Y0"], b["X1"], b["Y1"]))
        return group

    def _add_curve_row(self, name, points):
        row = Adw.ActionRow(title=name, subtitle=_points_label(points))
        preview = CurvePreview(points)
        row.add_suffix(preview)
        edit = Gtk.Button(icon_name="document-edit-symbolic",
                          valign=Gtk.Align.CENTER)
        edit.add_css_class("flat")
        edit.set_tooltip_text("Edit this curve")
        edit.connect("clicked", lambda _b, n=name: self._open_curve_dialog(n))
        row.add_suffix(edit)
        self._curves_group.add(row)
        self._curve_rows[name] = (row, preview)
        self._curve_points[name] = points

    def _build_family_group(self, title, members):
        group = Adw.PreferencesGroup(title=title)
        by_name = {a["name"]: a for a in self._anims}
        for leaf in members:
            row = AnimRow(by_name[leaf], self._bezier_model,
                          self._anim_changed)
            self._anim_rows[leaf] = row
            group.add(row)
        return group

    # ── edits ────────────────────────────────────────────────────────────────

    def _anim_changed(self, leaf, props):
        apply_animation_live(leaf, props)
        self.pending[f"animation:{leaf}"] = animation_lua(props)
        self._update_buttons()

    def _curve_applied(self, name, points):
        apply_curve_live(name, points)
        self.pending[f"bezier:{name}"] = curve_lua(points)
        if name in self._curve_rows:
            row, preview = self._curve_rows[name]
            row.set_subtitle(_points_label(points))
            preview.set_points(points)
            self._curve_points[name] = points
        else:
            self._add_curve_row(name, points)
            self._bezier_model.append(name)
        self._update_buttons()

    # ── curve dialog ─────────────────────────────────────────────────────────

    def _open_curve_dialog(self, name):
        points = self._curve_points.get(name, (0.25, 0.1, 0.25, 1.0))
        dlg = Adw.AlertDialog(heading="Edit Curve" if name else "New Curve")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)

        preview = CurvePreview(points, width=220, height=130)
        preview.set_halign(Gtk.Align.CENTER)
        box.append(preview)

        group = Adw.PreferencesGroup()
        name_row = Adw.EntryRow(title="Name")
        if name:
            name_row.set_text(name)
            name_row.set_editable(False)
        group.add(name_row)

        preset_row = Adw.ComboRow(title="Preset")
        preset_row.set_model(Gtk.StringList.new(
            ["Custom"] + [p for p, _pts in PRESET_CURVES]))
        group.add(preset_row)

        spins, loading = [], [False]
        for label, val, lo, hi in (("X1", points[0], 0, 1),
                                   ("Y1", points[1], -2, 2),
                                   ("X2", points[2], 0, 1),
                                   ("Y2", points[3], -2, 2)):
            spin = Adw.SpinRow.new_with_range(lo, hi, 0.01)
            spin.set_digits(2)
            spin.set_title(label)
            spin.set_value(val)
            spins.append(spin)
            group.add(spin)
        box.append(group)

        def current():
            return tuple(round(s.get_value(), 2) for s in spins)

        def spin_edited(_row, _p):
            if loading[0]:
                return
            preview.set_points(current())
            loading[0] = True
            preset_row.set_selected(0)
            loading[0] = False

        def preset_selected(row, _p):
            if loading[0] or row.get_selected() == 0:
                return
            pname, pts = PRESET_CURVES[row.get_selected() - 1]
            loading[0] = True
            for s, v in zip(spins, pts):
                s.set_value(v)
            loading[0] = False
            preview.set_points(pts)
            if name_row.get_editable() and not name_row.get_text():
                name_row.set_text(pname)

        for s in spins:
            s.connect("notify::value", spin_edited)
        preset_row.connect("notify::selected", preset_selected)

        dlg.set_extra_child(box)
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("save", "Save")
        dlg.set_response_appearance("save",
                                    Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("save")
        dlg.set_close_response("cancel")

        def on_response(_dlg, response):
            if response != "save":
                return
            cname = re.sub(r"[^A-Za-z0-9_-]", "", name_row.get_text())
            if not cname:
                self.win.toast("The curve needs a name")
                return
            self._curve_applied(cname, current())

        dlg.connect("response", on_response)
        dlg.present(self.win)

    # ── refresh ──────────────────────────────────────────────────────────────

    def _refresh_values(self):
        for row in self._anim_rows.values():
            row._loading = True
        anims, beziers = get_animations()
        self._refresh_curves(beziers)
        by_name = {a["name"]: a for a in anims}
        for leaf, row in self._anim_rows.items():
            anim = by_name.get(leaf)
            if anim is not None:
                row.set_state(anim)
            else:
                row._loading = False
        return super()._refresh_values()

    def _refresh_curves(self, beziers):
        fresh = {b["name"]: (b["X0"], b["Y0"], b["X1"], b["Y1"])
                 for b in beziers}
        for name in list(self._curve_rows):
            if name not in fresh:
                self._curves_group.remove(self._curve_rows.pop(name)[0])
                del self._curve_points[name]
        for name, points in fresh.items():
            if name in self._curve_rows:
                row, preview = self._curve_rows[name]
                row.set_subtitle(_points_label(points))
                preview.set_points(points)
                self._curve_points[name] = points
            else:
                self._add_curve_row(name, points)
        names = [self._bezier_model.get_string(i)
                 for i in range(self._bezier_model.get_n_items())]
        if names != list(fresh):
            self._bezier_model.splice(0, len(names), list(fresh))
