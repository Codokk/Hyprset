"""Displays page: monitor arrangement, resolution, scale, rotation and more.

Features on par with / beyond nwg-displays:
  • Visual overhead canvas — drag monitors to reposition with edge-snapping
    (all edges + origin, nearest line wins), snap guides, hover/selection
    highlighting and live position readout while dragging
  • Identify — layer-shell overlays flash each monitor's name on the
    physical screen when touched on the canvas / selected in the list
  • Enable / disable per monitor
  • Resolution + refresh rate (populated from Hyprland's availableModes)
  • Fractional scale (0.05 steps; Hyprland snaps to the nearest clean value)
  • Rotation / transform (8 orientations)
  • Position X / Y (updated by canvas drag or manual entry, kept in sync)
  • Mirroring (monitor = ..., mirror, DP-1)
  • Color & HDR: 10-bit toggle, cm preset, SDR brightness / saturation
  • Brightness: backlight via brightnessctl, external monitors via DDC
  • Night light: hyprsunset temperature + schedule
  • VRR (FreeSync / G-Sync) toggle
  • DPMS (display power management) toggle
  • Live apply via hyprctl keyword monitor, with a "Keep these settings?"
    revert countdown after mode changes
  • Docking station profiles — fingerprint the exact set of external
    monitors, save desc:-addressed layouts + docked extras, auto-apply
  • Persist to theme/monitors.conf for permanent config
"""

import json
import os
import re
import shutil
import subprocess
import gi
# SEC: Version pinning
gi.require_version("Gtk4LayerShell", "1.0")
from gi.repository import Adw, Gdk, Gtk4LayerShell, GLib, Gtk, Pango, PangoCairo

from gi.repository import Gtk4LayerShell


from .. import ui
from ..confs import (active_theme, read_docks, write_docks,
                     write_monitor_conf)
from ..paths import HOME
from ..system import lua_value, run_async, sh

TRANSFORMS = [
    "Normal (0°)",
    "90° clockwise",
    "180°",
    "270° clockwise",
    "Flipped",
    "Flipped 90° CW",
    "Flipped 180°",
    "Flipped 270° CW",
]

# Per-monitor accent colours used by the canvas.
# Keep in sync with the .mon-ind-N border colors in style.py.
_PALETTE = [
    (0.26, 0.52, 0.96),
    (0.20, 0.78, 0.35),
    (0.97, 0.45, 0.23),
    (0.73, 0.33, 0.83),
    (0.96, 0.80, 0.20),
    (0.24, 0.72, 0.90),
]

_SNAP_PX = 18  # canvas pixels within which monitor edges snap together

CM_PRESETS = ["auto", "srgb", "wide", "edid", "hdr", "hdredid"]
CM_LABELS = ["Auto", "sRGB (default)", "Wide gamut", "EDID primaries",
             "HDR", "HDR (EDID luminances)"]

# Keys whose change can leave the screen unusable → revert countdown on Apply
_MODE_KEYS = ("width", "height", "refreshRate", "scale", "transform",
              "disabled", "mirrorOf", "bitdepth", "cm")
_REVERT_SECS = 15

_INTERNAL_PREFIXES = ("eDP", "LVDS", "DSI")

_HAS_DDCUTIL = shutil.which("ddcutil") is not None
_HAS_HYPRSUNSET = shutil.which("hyprsunset") is not None

HYPRSUNSET_CONF = os.path.join(HOME, ".config", "hypr", "hyprsunset.conf")


# ── Helpers ───────────────────────────────────────────────────────────────────

def _get_monitors():
    """Return all monitors (including disabled) reported by hyprctl."""
    out = sh(["hyprctl", "-j", "monitors", "all"]).stdout
    try:
        data = json.loads(out)
        return data if isinstance(data, list) else []
    except (json.JSONDecodeError, TypeError):
        return []


def _normalize(m):
    """Copy a hyprctl monitor dict, mapping reported fields onto the
    keyword-argument names the page edits (cm, sdrbrightness, bitdepth)."""
    st = dict(m)
    st["cm"] = m.get("colorManagementPreset") or "srgb"
    st["sdrbrightness"] = round(float(m.get("sdrBrightness", 1.0)), 2)
    st["sdrsaturation"] = round(float(m.get("sdrSaturation", 1.0)), 2)
    fmt = m.get("currentFormat", "")
    st["bitdepth"] = 10 if ("2101010" in fmt or "16161616" in fmt) else 8
    return st


def _parse_modes(mode_strs):
    """Parse ["2560x1440@143.86Hz", ...] into {res: [rate, ...]}
    high-to-low."""
    by_res = {}
    for s in mode_strs:
        m = re.match(r"(\d+x\d+)@([\d.]+)Hz", s)
        if not m:
            continue
        res = m.group(1)
        rate = round(float(m.group(2)), 2)
        by_res.setdefault(res, set()).add(rate)
    return {res: sorted(rates, reverse=True) for res, rates in by_res.items()}


def _mon_keyword(st, output=None):
    """Build the hyprctl monitor keyword payload from a state dict.
    `output` overrides the selector (e.g. a desc: address)."""
    out = output or st["name"]
    if st.get("disabled"):
        return f"{out},disable"
    res = f"{st['width']}x{st['height']}"
    rate = st.get("refreshRate", 60.0)
    x, y = int(st.get("x", 0)), int(st.get("y", 0))
    scale = st.get("scale", 1.0)
    kw = f"{out},{res}@{rate:.2f},{x}x{y},{scale:g}"
    mirror = st.get("mirrorOf", "none")
    if mirror and mirror != "none":
        kw += f",mirror,{mirror}"
    if int(st.get("bitdepth", 8)) == 10:
        kw += ",bitdepth,10"
    cm = st.get("cm", "srgb")
    if cm and cm != "srgb":
        kw += f",cm,{cm}"
    if float(st.get("sdrbrightness", 1.0)) != 1.0:
        kw += f",sdrbrightness,{st['sdrbrightness']:g}"
    if float(st.get("sdrsaturation", 1.0)) != 1.0:
        kw += f",sdrsaturation,{st['sdrsaturation']:g}"
    t = int(st.get("transform", 0))
    if t:
        kw += f",transform,{t}"
    if st.get("vrr"):
        kw += ",vrr,1"
    return kw


def _mon_lua(st, output=None):
    """Build an hl.monitor({...}) call for Lua-config Hyprland.  Every
    field is set explicitly: unlike the keyword (which replaces the whole
    rule), eval merges onto the live monitor, so an omitted field would
    keep its previous value instead of resetting to the default."""
    out = lua_value(str(output or st["name"]))
    if st.get("disabled"):
        return f"hl.monitor({{ output = {out}, disabled = true }})"
    fields = [
        f"output = {out}",
        f'mode = "{st["width"]}x{st["height"]}'
        f'@{st.get("refreshRate", 60.0):.2f}"',
        f'position = "{int(st.get("x", 0))}x{int(st.get("y", 0))}"',
        f'scale = {st.get("scale", 1.0):g}',
        f'transform = {int(st.get("transform", 0))}',
        f'bitdepth = {int(st.get("bitdepth", 8))}',
        f'cm = {lua_value(str(st.get("cm", "srgb") or "srgb"))}',
        f'sdrbrightness = {float(st.get("sdrbrightness", 1.0)):g}',
        f'sdrsaturation = {float(st.get("sdrsaturation", 1.0)):g}',
        f'vrr = {1 if st.get("vrr") else 0}',
        f'mirror = {lua_value(str(st.get("mirrorOf", "none") or "none"))}',
        "disabled = false",
    ]
    return "hl.monitor({ " + ", ".join(fields) + " })"


_use_eval = None  # None until the first apply detects the config parser


def _apply_monitor(st, output=None):
    """Apply one monitor state to the running session; returns an error
    string or "".  Legacy installs take the monitor keyword; Lua-config
    Hyprland rejects keywords, so those go through hl.monitor eval
    (detected once on the first apply)."""
    global _use_eval
    if _use_eval is None:
        r = sh(["hyprctl", "keyword", "monitor", _mon_keyword(st, output)])
        resp = (r.stdout or r.stderr or "").strip()
        if "non-legacy" not in resp:
            _use_eval = False
            return "" if resp in ("", "ok") else f"{st['name']}: {resp}"
        _use_eval = True
    if _use_eval:
        r = sh(["hyprctl", "eval", "--", _mon_lua(st, output)])
    else:
        r = sh(["hyprctl", "keyword", "monitor", _mon_keyword(st, output)])
    resp = (r.stdout or r.stderr or "").strip()
    return "" if resp in ("", "ok") else f"{st['name']}: {resp}"


# ── Docking helpers ───────────────────────────────────────────────────────────

def _is_internal(name):
    return name.startswith(_INTERNAL_PREFIXES)


def _dock_fingerprint(states):
    """Stable id for the attached dock: sorted descriptions
    (make/model/serial) of the external monitors — port-independent, so
    the profile matches the exact same physical setup every time."""
    descs = sorted(s.get("description") or s["name"]
                   for n, s in states.items() if not _is_internal(n))
    return "||".join(descs)


# Monitor state fields a dock profile snapshots; applied later with a
# desc: output address so the layout is exact across DP-* renumbering.
_PROFILE_KEYS = ("name", "description", "width", "height", "refreshRate",
                 "x", "y", "scale", "transform", "vrr", "disabled",
                 "mirrorOf", "bitdepth", "cm", "sdrbrightness",
                 "sdrsaturation")


def _profile_state(st):
    return {k: st[k] for k in _PROFILE_KEYS if k in st}


# ── Brightness helpers ────────────────────────────────────────────────────────

def _backlight_device():
    """First real backlight device known to brightnessctl, or None."""
    out = sh(["brightnessctl", "-m", "-l", "-c", "backlight"]).stdout or ""
    for line in out.splitlines():
        parts = line.split(",")
        if len(parts) >= 5 and parts[1] == "backlight":
            return parts[0]
    return None


def _backlight_percent(dev):
    out = sh(["brightnessctl", "-m", "-d", dev]).stdout or ""
    parts = out.strip().split(",")
    try:
        return int(parts[3].rstrip("%"))
    except (IndexError, ValueError):
        return None


def _ddc_detect():
    """{connector_name: i2c_bus} from `ddcutil detect` — takes seconds,
    call from a worker thread only."""
    buses = {}
    bus = None
    out = sh(["ddcutil", "detect", "--brief"]).stdout or ""
    for line in out.splitlines():
        s = line.strip()
        if s.startswith("I2C bus:"):
            bus = s.rsplit("-", 1)[-1]
        elif s.startswith("DRM connector:") and bus:
            conn = s.split()[-1]                 # e.g. card1-DP-9
            buses[conn.split("-", 1)[-1]] = bus
    return buses


def _ddc_get_brightness(bus):
    """Current brightness percent via DDC VCP 10, or None; slow — worker
    thread only."""
    out = sh(["ddcutil", "--bus", bus, "getvcp", "10", "--brief"]).stdout or ""
    parts = out.split()                          # VCP 10 C <cur> <max>
    try:
        cur, mx = int(parts[3]), int(parts[4])
        return round(cur * 100 / mx) if mx else None
    except (IndexError, ValueError):
        return None


# ── Night light helpers ───────────────────────────────────────────────────────

def _read_sunset_conf():
    """(temperature, start, stop, scheduled) parsed back out of the
    hyprsunset.conf this page writes; defaults when absent."""
    temp, start, stop = 3500, "21:00", "07:00"
    try:
        text = open(HYPRSUNSET_CONF).read()
    except OSError:
        return temp, start, stop, False
    m = re.search(r"temperature\s*=\s*(\d+)", text)
    if m:
        temp = int(m.group(1))
    times = re.findall(r"time\s*=\s*(\d{1,2}:\d{2})", text)
    if len(times) >= 2:
        return temp, times[1], times[0], True    # identity profile is first
    return temp, start, stop, False


def _write_sunset_conf(temp, start, stop):
    os.makedirs(os.path.dirname(HYPRSUNSET_CONF), exist_ok=True)
    with open(HYPRSUNSET_CONF, "w") as f:
        f.write("# Night light schedule written by Hyprset\n")
        f.write(f"profile {{\n    time = {stop}\n    identity = true\n}}\n")
        f.write(f"profile {{\n    time = {start}\n"
                f"    temperature = {temp}\n}}\n")


def _logical_rect(st):
    """Return (x, y, w, h) in logical pixels, accounting for scale and
    rotation.  Hyprland stores physical resolution in width/height and
    logical position in x/y, so we divide by scale and swap dimensions
    for 90°/270° transforms."""
    mon_scale = max(float(st.get("scale", 1.0) or 1.0), 0.01)
    w = st["width"] / mon_scale
    h = st["height"] / mon_scale
    t = int(st.get("transform", 0))
    if t in (1, 3, 5, 7):   # 90° or 270° clockwise (incl. flipped variants)
        w, h = h, w
    return st["x"], st["y"], w, h


# ── Monitor indicators ────────────────────────────────────────────────────────

def _gdk_monitor_for(name):
    """The Gdk.Monitor whose connector matches a Hyprland output name."""
    disp = Gdk.Display.get_default()
    if disp is None:
        return None
    mons = disp.get_monitors()
    for i in range(mons.get_n_items()):
        m = mons.get_item(i)
        if m.get_connector() == name:
            return m
    return None


class MonitorIndicator(Gtk.Window):
    """Layer-shell overlay flashed on the physical monitor, so the user
    can tell which real screen the canvas box or list row they are
    touching refers to (nwg-displays style)."""

    def __init__(self, gdk_mon, name, sub, color_idx):
        super().__init__()
        self._timer = 0
        Gtk4LayerShell.init_for_window(self)
        Gtk4LayerShell.set_layer(self, Gtk4LayerShell.Layer.OVERLAY)
        Gtk4LayerShell.set_monitor(self, gdk_mon)
        Gtk4LayerShell.set_namespace(self, "hyprset-indicator")

        self.add_css_class("mon-indicator-win")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        box.add_css_class("mon-indicator")
        box.add_css_class(f"mon-ind-{color_idx % len(_PALETTE)}")
        title = Gtk.Label(label=name)
        title.add_css_class("title")
        box.append(title)
        if sub:
            s = Gtk.Label(label=sub, ellipsize=Pango.EllipsizeMode.END,
                          max_width_chars=40)
            s.add_css_class("sub")
            box.append(s)
        self.set_child(box)

    def flash(self, ms=1200):
        self.set_visible(True)
        if self._timer:
            GLib.source_remove(self._timer)
        self._timer = GLib.timeout_add(ms, self._hide)

    def _hide(self):
        self._timer = 0
        self.set_visible(False)
        return GLib.SOURCE_REMOVE

    def dispose(self):
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
        self.destroy()


# ── Canvas ────────────────────────────────────────────────────────────────────

class DisplayCanvas(Gtk.DrawingArea):
    """Scaled overhead view of the virtual desktop; monitors are draggable."""

    def __init__(self, states, on_moved, on_selected):
        """
        states:      {name: state_dict} shared with DisplaysPage
        on_moved:    callback(name, new_x, new_y) when drag ends
        on_selected: callback(name) when a monitor is clicked or dragged
        """
        super().__init__()
        self._states = states
        self._on_moved = on_moved
        self._on_selected = on_selected
        self._vscale = 1.0
        self._voff = (0.0, 0.0)
        self._drag_name = None
        self._drag_start = (0.0, 0.0)
        self._drag_vox = 0.0
        self._drag_voy = 0.0
        self._selected = None
        self._hover = None
        self._guides = ([], [])   # snapped-to x/y lines, virtual coords

        self.set_draw_func(self._draw)
        self.set_hexpand(True)
        self.set_size_request(-1, 240)

        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._drag_begin)
        drag.connect("drag-update", self._drag_update)
        drag.connect("drag-end", self._drag_end)
        self.add_controller(drag)

        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._motion)
        motion.connect("leave", self._motion_leave)
        self.add_controller(motion)

    def refresh(self):
        self.queue_draw()

    def set_selected(self, name):
        """Highlight `name` on the canvas (kept in sync with the sidebar)."""
        if self._selected != name:
            self._selected = name
            self.queue_draw()

    # ── Hover ─────────────────────────────────────────────────────────────────

    def _motion(self, _ctl, x, y):
        if self._drag_name:
            return
        name = self._hit(x, y)
        if name != self._hover:
            self._hover = name
            self.set_cursor_from_name("grab" if name else "default")
            self.queue_draw()

    def _motion_leave(self, _ctl):
        if self._hover is not None:
            self._hover = None
            self.set_cursor_from_name("default")
            self.queue_draw()

    # ── Drawing ───────────────────────────────────────────────────────────────

    def _active(self):
        return [s for s in self._states.values() if not s.get("disabled")]

    def _virt_extent(self):
        active = self._active()
        if not active:
            return 0, 0, 1920, 1080
        rects = [_logical_rect(s) for s in active]
        x0 = min(r[0] for r in rects)
        y0 = min(r[1] for r in rects)
        x1 = max(r[0] + r[2] for r in rects)
        y1 = max(r[1] + r[3] for r in rects)
        return x0, y0, x1, y1

    def _draw(self, _area, ctx, w, h):
        # Freeze the view transform while a drag is in flight: refitting
        # every frame makes monitors swim away from the cursor.
        if self._drag_name is None:
            pad = 16
            x0, y0, x1, y1 = self._virt_extent()
            vw, vh = max(x1 - x0, 1), max(y1 - y0, 1)
            scale = min((w - 2 * pad) / vw, (h - 2 * pad) / vh)
            self._vscale = scale
            self._voff = (pad - x0 * scale, pad - y0 * scale)
        scale = self._vscale
        ox, oy = self._voff

        # Background
        ctx.set_source_rgb(0.09, 0.09, 0.09)
        ctx.rectangle(0, 0, w, h)
        ctx.fill()

        # Snap guides (drawn under the monitors, spanning the canvas)
        gx, gy = self._guides
        if self._drag_name and (gx or gy):
            ctx.set_source_rgba(1.0, 1.0, 1.0, 0.45)
            ctx.set_line_width(1.0)
            ctx.set_dash([4.0, 4.0])
            for vx in gx:
                ctx.move_to(vx * scale + ox, 0)
                ctx.line_to(vx * scale + ox, h)
            for vy in gy:
                ctx.move_to(0, vy * scale + oy)
                ctx.line_to(w, vy * scale + oy)
            ctx.stroke()
            ctx.set_dash([])

        # Selected monitor is drawn last so its highlight sits on top
        ordered = [(i, n, s) for i, (n, s) in enumerate(self._states.items())]
        ordered.sort(key=lambda t: t[1] == self._selected)

        for i, name, st in ordered:
            r, g, b = _PALETTE[i % len(_PALETTE)]
            if st.get("disabled"):
                r, g, b = 0.28, 0.28, 0.28
            selected = name == self._selected
            hover = name == self._hover or name == self._drag_name
            lx, ly, lw, lh = _logical_rect(st)
            cx = lx * scale + ox
            cy = ly * scale + oy
            cw = lw * scale
            ch = lh * scale

            # Fill — brighter when hovered / selected
            f = 0.36 if selected else 0.30 if hover else 0.22
            ctx.set_source_rgba(r * f, g * f, b * f, 1.0)
            ctx.rectangle(cx, cy, cw, ch)
            ctx.fill()

            # Selection glow just outside the border
            if selected:
                ctx.set_source_rgba(r, g, b, 0.35)
                ctx.set_line_width(6.0)
                ctx.rectangle(cx - 2, cy - 2, cw + 4, ch + 4)
                ctx.stroke()

            # Border
            ctx.set_source_rgb(r, g, b)
            ctx.set_line_width(3.0 if selected else 2.0)
            ctx.rectangle(cx + 1, cy + 1, cw - 2, ch - 2)
            ctx.stroke()

            # Monitor name
            layout = PangoCairo.create_layout(ctx)
            layout.set_text(name)
            layout.set_font_description(
                Pango.FontDescription.from_string("Sans Bold 9"))
            lw, lh = layout.get_pixel_size()
            ctx.set_source_rgb(1.0, 1.0, 1.0)
            ctx.move_to(cx + (cw - lw) / 2, cy + ch / 2 - lh)
            PangoCairo.show_layout(ctx, layout)

            # Resolution / status sub-label; position while dragging
            layout2 = PangoCairo.create_layout(ctx)
            if st.get("disabled"):
                sub = "Disabled"
            elif st.get("mirrorOf", "none") != "none":
                sub = f"Mirrors {st['mirrorOf']}"
            elif name == self._drag_name:
                sub = f"{int(st['x'])}, {int(st['y'])}"
            else:
                sub = f"{st['width']}×{st['height']}"
            layout2.set_text(sub)
            layout2.set_font_description(
                Pango.FontDescription.from_string("Sans 7"))
            lw2, _lh2 = layout2.get_pixel_size()
            ctx.set_source_rgba(1.0, 1.0, 1.0, 0.65)
            ctx.move_to(cx + (cw - lw2) / 2, cy + ch / 2 + 4)
            PangoCairo.show_layout(ctx, layout2)

    # ── Coordinate helpers ────────────────────────────────────────────────────

    def _canvas_to_virt(self, cx, cy):
        if self._vscale == 0:
            return 0.0, 0.0
        ox, oy = self._voff
        return (cx - ox) / self._vscale, (cy - oy) / self._vscale

    def _hit(self, cx, cy):
        vx, vy = self._canvas_to_virt(cx, cy)

        def contains(st):
            lx, ly, lw, lh = _logical_rect(st)
            return lx <= vx <= lx + lw and ly <= vy <= ly + lh

        # Prefer the selected monitor when boxes overlap — it is drawn on
        # top, so it should also be the one the cursor grabs.
        sel = self._states.get(self._selected)
        if sel is not None and not sel.get("disabled") and contains(sel):
            return self._selected
        for name, st in reversed(list(self._states.items())):
            if st.get("disabled"):
                continue
            if contains(st):
                return name
        return None

    # ── Edge snapping ─────────────────────────────────────────────────────────

    def _snap(self, name, x, y):
        """Snap the dragged monitor's edges to every edge of every other
        monitor plus the origin (nwg-displays style): both the leading and
        trailing edge are candidates against each snap line, and the
        nearest line within the threshold wins.  Records the engaged lines
        in self._guides for the draw function."""
        self._guides = ([], [])
        if self._vscale == 0:
            return x, y
        st = self._states[name]
        _, _, w, h = _logical_rect(st)
        thresh = _SNAP_PX / self._vscale
        xlines, ylines = [0.0], [0.0]
        for oname, other in self._states.items():
            if oname == name or other.get("disabled"):
                continue
            lx, ly, lw, lh = _logical_rect(other)
            xlines += [lx, lx + lw]
            ylines += [ly, ly + lh]

        def nearest(pos, size, lines):
            best = None    # (distance, snapped_pos, line)
            for line in lines:
                for cand in (line, line - size):   # leading / trailing edge
                    d = abs(pos - cand)
                    if d < thresh and (best is None or d < best[0]):
                        best = (d, cand, line)
            return best

        bx = nearest(x, w, xlines)
        by = nearest(y, h, ylines)
        if bx is not None:
            x = bx[1]
            self._guides[0].append(bx[2])
        if by is not None:
            y = by[1]
            self._guides[1].append(by[2])
        return int(round(x)), int(round(y))

    # ── Drag ─────────────────────────────────────────────────────────────────

    def _drag_begin(self, gesture, x, y):
        self._drag_start = (x, y)
        name = self._hit(x, y)
        self._drag_name = name
        if name:
            st = self._states[name]
            vx, vy = self._canvas_to_virt(x, y)
            self._drag_vox = vx - st["x"]
            self._drag_voy = vy - st["y"]
            self.set_cursor_from_name("grabbing")
            self._on_selected(name)

    def _drag_update(self, gesture, dx, dy):
        if not self._drag_name:
            return
        sx, sy = self._drag_start
        vx, vy = self._canvas_to_virt(sx + dx, sy + dy)
        nx = int(round(vx - self._drag_vox))
        ny = int(round(vy - self._drag_voy))
        nx, ny = self._snap(self._drag_name, nx, ny)
        st = self._states[self._drag_name]
        st["x"] = nx
        st["y"] = ny
        self.queue_draw()

    def _drag_end(self, gesture, dx, dy):
        if self._drag_name:
            st = self._states[self._drag_name]
            self._on_moved(self._drag_name, st["x"], st["y"])
        self._drag_name = None
        self._guides = ([], [])
        self.set_cursor_from_name(
            "grab" if self._hover else "default")
        self.queue_draw()   # unfreeze the view transform


# ── Per-monitor settings panel ────────────────────────────────────────────────

class MonitorPanel(Adw.PreferencesPage):
    """Settings rows for one monitor; calls on_changed(name) on any edit."""

    def __init__(self, st, modes, on_changed, mirror_names, bright):
        """
        st:           state dict for this monitor (shared, mutated on changes)
        modes:        {res_str: [rate_float, ...]} from availableModes
        on_changed:   callback(name) after any setting change
        mirror_names: other monitor names offered as mirror sources
        bright:       ("backlight", device) | ("ddc", i2c_bus) |
                      (None, reason_string) — how brightness is controlled
        """
        super().__init__()
        self._st = st
        self._modes = modes
        self._on_changed = on_changed
        self._mirror_names = mirror_names
        self._block = False
        self._rate_values = []
        self._bright_debounce = ui.Debouncer(250, self._bright_apply)

        cur_res = f"{st['width']}x{st['height']}"
        cur_rate = round(st.get("refreshRate", 60.0), 2)
        res_list = (
            sorted(modes.keys(),
                   key=lambda r: tuple(int(v) for v in r.split("x")),
                   reverse=True)
            if modes else [cur_res])
        self._res_list = res_list

        # ── Display ───────────────────────────────────────────────────────────
        disp = Adw.PreferencesGroup(title="Display")
        self.add(disp)

        self._enabled = Adw.SwitchRow(title="Enabled",
                                      subtitle="Activate this output")
        self._enabled.set_active(not st.get("disabled", False))
        self._enabled.connect("notify::active", self._emit)
        disp.add(self._enabled)

        self._res = Adw.ComboRow(title="Resolution")
        self._res.set_model(Gtk.StringList.new(res_list))
        sel_res = (cur_res if cur_res in res_list
                   else (res_list[0] if res_list else cur_res))
        self._res.set_selected(
            res_list.index(sel_res) if sel_res in res_list else 0)
        self._res.connect("notify::selected", self._res_changed)
        disp.add(self._res)

        self._rate = Adw.ComboRow(title="Refresh rate")
        self._populate_rates(sel_res, cur_rate)
        self._rate.connect("notify::selected", self._emit)
        disp.add(self._rate)

        self._scale = Adw.SpinRow.new_with_range(0.25, 4.0, 0.05)
        self._scale.set_digits(2)
        self._scale.set_title("Scale")
        self._scale.set_subtitle("Fractional values allowed (1.25, 1.6, …); "
                                 "Hyprland snaps to the nearest clean scale")
        self._scale.set_value(st.get("scale", 1.0))
        self._scale.connect("notify::value", self._emit)
        disp.add(self._scale)

        self._transform = Adw.ComboRow(title="Rotation")
        self._transform.set_model(Gtk.StringList.new(TRANSFORMS))
        self._transform.set_selected(
            min(max(int(st.get("transform", 0)), 0), len(TRANSFORMS) - 1))
        self._transform.connect("notify::selected", self._emit)
        disp.add(self._transform)

        self._mirror = Adw.ComboRow(
            title="Mirror",
            subtitle="Duplicate another monitor's output")
        self._mirror.set_model(Gtk.StringList.new(["None"] + mirror_names))
        cur_mirror = st.get("mirrorOf", "none")
        self._mirror.set_selected(
            mirror_names.index(cur_mirror) + 1
            if cur_mirror in mirror_names else 0)
        self._mirror.connect("notify::selected", self._emit)
        disp.add(self._mirror)

        # ── Position ─────────────────────────────────────────────────────────
        pos = Adw.PreferencesGroup(
            title="Position",
            description="Top-left corner offset on the virtual desktop (px)")
        self.add(pos)

        self._xpos = Adw.SpinRow.new_with_range(-16000, 16000, 1)
        self._xpos.set_title("X")
        self._xpos.set_value(st.get("x", 0))
        self._xpos.connect("notify::value", self._emit)
        pos.add(self._xpos)

        self._ypos = Adw.SpinRow.new_with_range(-16000, 16000, 1)
        self._ypos.set_title("Y")
        self._ypos.set_value(st.get("y", 0))
        self._ypos.connect("notify::value", self._emit)
        pos.add(self._ypos)

        # ── Color & HDR ──────────────────────────────────────────────────────
        color = Adw.PreferencesGroup(title="Color &amp; HDR")
        self.add(color)

        self._ten_bit = Adw.SwitchRow(
            title="10-bit color",
            subtitle="Higher color depth (bitdepth 10); some apps "
                     "misbehave with it")
        self._ten_bit.set_active(int(st.get("bitdepth", 8)) == 10)
        self._ten_bit.connect("notify::active", self._emit)
        color.add(self._ten_bit)

        self._cm = Adw.ComboRow(title="Color management",
                                subtitle="Output color space preset")
        self._cm.set_model(Gtk.StringList.new(CM_LABELS))
        cur_cm = st.get("cm", "srgb")
        self._cm.set_selected(
            CM_PRESETS.index(cur_cm) if cur_cm in CM_PRESETS else 1)
        self._cm.connect("notify::selected", self._cm_changed)
        color.add(self._cm)

        self._sdr_b = Adw.SpinRow.new_with_range(0.5, 3.0, 0.05)
        self._sdr_b.set_digits(2)
        self._sdr_b.set_title("SDR brightness")
        self._sdr_b.set_subtitle("Brightness multiplier for SDR content "
                                 "in HDR mode")
        self._sdr_b.set_value(float(st.get("sdrbrightness", 1.0)))
        self._sdr_b.connect("notify::value", self._emit)
        color.add(self._sdr_b)

        self._sdr_s = Adw.SpinRow.new_with_range(0.0, 2.0, 0.05)
        self._sdr_s.set_digits(2)
        self._sdr_s.set_title("SDR saturation")
        self._sdr_s.set_subtitle("Saturation multiplier for SDR content "
                                 "in HDR mode")
        self._sdr_s.set_value(float(st.get("sdrsaturation", 1.0)))
        self._sdr_s.connect("notify::value", self._emit)
        color.add(self._sdr_s)
        self._update_sdr_rows()

        # ── Brightness ───────────────────────────────────────────────────────
        bgrp = Adw.PreferencesGroup(title="Brightness")
        self.add(bgrp)

        self._bright_kind, self._bright_target = bright
        sub = ("Backlight via brightnessctl"
               if self._bright_kind == "backlight"
               else "DDC/CI via ddcutil" if self._bright_kind == "ddc"
               else self._bright_target)
        self._bright_row = Adw.ActionRow(title="Brightness", subtitle=sub)
        self._bright_scale = Gtk.Scale.new_with_range(
            Gtk.Orientation.HORIZONTAL, 1, 100, 1)
        self._bright_scale.set_size_request(220, -1)
        self._bright_scale.set_digits(0)
        self._bright_scale.set_draw_value(True)
        self._bright_scale.set_value_pos(Gtk.PositionType.LEFT)
        self._bright_scale.set_valign(Gtk.Align.CENTER)
        self._bright_scale.connect("value-changed", self._bright_changed)
        self._bright_row.add_suffix(self._bright_scale)
        bgrp.add(self._bright_row)

        if self._bright_kind == "backlight":
            v = _backlight_percent(self._bright_target)
            self._block = True
            self._bright_scale.set_value(v if v is not None else 50)
            self._block = False
        elif self._bright_kind == "ddc":
            self._bright_row.set_sensitive(False)
            run_async(lambda: _ddc_get_brightness(self._bright_target),
                      self._apply_ddc_brightness)
        else:
            self._bright_row.set_sensitive(False)

        # ── Features ─────────────────────────────────────────────────────────
        feat = Adw.PreferencesGroup(title="Features")
        self.add(feat)

        self._vrr = Adw.SwitchRow(
            title="VRR",
            subtitle="Variable refresh rate (FreeSync / G-Sync)")
        self._vrr.set_active(bool(st.get("vrr", False)))
        self._vrr.connect("notify::active", self._emit)
        feat.add(self._vrr)

        self._dpms = Adw.SwitchRow(
            title="DPMS",
            subtitle="Display power management signal (screen on/off)")
        self._dpms.set_active(bool(st.get("dpmsStatus", True)))
        self._dpms.connect("notify::active", self._dpms_toggled)
        feat.add(self._dpms)

    # ── Internal helpers ──────────────────────────────────────────────────────

    def _populate_rates(self, res, cur_rate):
        rates = self._modes.get(res, [])
        if not rates:
            rates = [cur_rate]
        self._rate_values = rates
        strs = [f"{r:.2f} Hz" for r in rates]
        self._rate.set_model(Gtk.StringList.new(strs))
        best = min(range(len(rates)),
                   key=lambda i: abs(rates[i] - cur_rate),
                   default=0)
        self._rate.set_selected(best)

    def _res_changed(self, row, _):
        if self._block:
            return
        res = self._res_list[row.get_selected()]
        self._block = True
        self._populate_rates(res, self._st.get("refreshRate", 60.0))
        self._block = False
        self._emit(row, _)

    def _cm_changed(self, row, p):
        self._update_sdr_rows()
        self._emit(row, p)

    def _update_sdr_rows(self):
        hdr = CM_PRESETS[self._cm.get_selected()].startswith("hdr")
        self._sdr_b.set_sensitive(hdr)
        self._sdr_s.set_sensitive(hdr)

    def _apply_ddc_brightness(self, v):
        """DDC brightness answered (or not): enable the row accordingly."""
        if v is None:
            self._bright_row.set_subtitle(
                "Monitor did not answer the DDC/CI query")
        else:
            self._block = True
            self._bright_scale.set_value(v)
            self._block = False
            self._bright_row.set_sensitive(True)

    def _bright_changed(self, _scale):
        if self._block or self._bright_kind is None:
            return
        self._bright_debounce.trigger()

    def _bright_apply(self):
        """Debounced; applies live (hardware setting, not part of the
        monitor keyword, so it is never staged)."""
        v = int(self._bright_scale.get_value())
        if self._bright_kind == "backlight":
            sh(["brightnessctl", "-q", "-d", self._bright_target,
                "set", f"{v}%"])
        elif self._bright_kind == "ddc":
            run_async(lambda: sh(["ddcutil", "--bus", self._bright_target,
                                  "setvcp", "10", str(v)]))

    def _emit(self, _row, _):
        if self._block:
            return
        st = self._st
        res = self._res_list[self._res.get_selected()]
        w, h = (int(v) for v in res.split("x"))
        rate_idx = self._rate.get_selected()
        rate = (self._rate_values[rate_idx]
                if self._rate_values and rate_idx < len(self._rate_values)
                else st.get("refreshRate", 60.0))
        st["width"] = w
        st["height"] = h
        st["refreshRate"] = rate
        st["scale"] = round(self._scale.get_value(), 2)
        st["x"] = int(self._xpos.get_value())
        st["y"] = int(self._ypos.get_value())
        st["transform"] = self._transform.get_selected()
        sel = self._mirror.get_selected()
        st["mirrorOf"] = "none" if sel == 0 else self._mirror_names[sel - 1]
        st["bitdepth"] = 10 if self._ten_bit.get_active() else 8
        st["cm"] = CM_PRESETS[self._cm.get_selected()]
        st["sdrbrightness"] = round(self._sdr_b.get_value(), 2)
        st["sdrsaturation"] = round(self._sdr_s.get_value(), 2)
        st["vrr"] = self._vrr.get_active()
        st["disabled"] = not self._enabled.get_active()
        self._on_changed(st["name"])

    def _dpms_toggled(self, row, _):
        sh(["hyprctl", "dispatch", "dpms",
            "on" if row.get_active() else "off", self._st["name"]])

    def update_position(self, x, y):
        """Update X/Y SpinRows from a canvas drag without re-firing
        on_changed."""
        self._block = True
        self._xpos.set_value(x)
        self._ypos.set_value(y)
        self._block = False


# ── Docked behavior dialog ────────────────────────────────────────────────────

class DockDialog(Adw.Dialog):
    """Per-docking-station monitor profiles.

    "Save current layout" captures every monitor's staged settings into a
    profile keyed by the dock fingerprint; externals are addressed by
    desc: so the layout comes back identical however ports enumerate.
    Docked extras (built-in display off, night light, a command) apply
    alongside the monitors.
    """

    def __init__(self, page):
        super().__init__(title="Docked Behavior", content_width=480)
        self._page = page
        self._fp = _dock_fingerprint(page._states)
        self._docks = read_docks()
        cur = self._docks.get(self._fp, {})

        tv = Adw.ToolbarView()
        tv.add_top_bar(Adw.HeaderBar())
        prefs = Adw.PreferencesPage()
        tv.set_content(prefs)
        self.set_child(tv)

        # ── This dock ─────────────────────────────────────────────────────────
        grp = Adw.PreferencesGroup(
            title="This dock",
            description="Matched by the exact set of external monitors "
                        "(make, model and serial), not port names")
        prefs.add(grp)

        for name, st in page._states.items():
            if _is_internal(name):
                continue
            row = Adw.ActionRow(
                title=st.get("description") or name,
                subtitle=f"{name} — {st['width']}×{st['height']}")
            row.add_css_class("property")
            grp.add(row)

        self._name = Adw.EntryRow(title="Profile name")
        self._name.set_text(cur.get("name", "My dock"))
        grp.add(self._name)

        self._no_internal = Adw.SwitchRow(
            title="Disable built-in display",
            subtitle="Turn the laptop screen off while this dock is "
                     "connected")
        self._no_internal.set_active(cur.get("internal") == "disable")
        grp.add(self._no_internal)

        self._auto = Adw.SwitchRow(
            title="Apply automatically",
            subtitle="Apply this profile whenever this dock is detected")
        self._auto.set_active(cur.get("autoapply", True))
        grp.add(self._auto)

        self._nl = Adw.SwitchRow(
            title="Night light while docked",
            subtitle="Set a hyprsunset temperature when this dock "
                     "connects")
        self._nl.set_active(cur.get("nightlight") is not None)
        self._nl.set_sensitive(_HAS_HYPRSUNSET)
        grp.add(self._nl)

        self._nl_temp = Adw.SpinRow.new_with_range(1500, 6500, 100)
        self._nl_temp.set_title("Night light temperature (K)")
        self._nl_temp.set_value(cur.get("nightlight") or 3500)
        self._nl_temp.set_sensitive(_HAS_HYPRSUNSET)
        grp.add(self._nl_temp)

        self._cmd = Adw.EntryRow(title="Run command on connect")
        self._cmd.set_text(cur.get("command", ""))
        grp.add(self._cmd)

        btns = Gtk.Box(spacing=8, halign=Gtk.Align.END, margin_top=12)
        save_btn = Gtk.Button(
            label="Save current layout" if not cur else "Update profile")
        save_btn.add_css_class("suggested-action")
        save_btn.set_tooltip_text(
            "Snapshot every monitor's current (staged) settings into "
            "this dock's profile")
        save_btn.connect("clicked", self._save)
        btns.append(save_btn)

        apply_btn = Gtk.Button(label="Apply profile")
        apply_btn.set_sensitive(bool(cur))
        apply_btn.connect("clicked", self._apply)
        btns.append(apply_btn)
        grp.add(btns)

        # ── Saved docks ───────────────────────────────────────────────────────
        self._saved_grp = Adw.PreferencesGroup(title="Saved docks")
        prefs.add(self._saved_grp)
        saved_any = False
        for fp, prof in self._docks.items():
            saved_any = True
            row = Adw.ActionRow(
                title=prof.get("name", "Unnamed"),
                subtitle=f"{len(prof.get('monitors', {}))} monitor(s)"
                         + (" — connected now" if fp == self._fp else ""))
            del_btn = Gtk.Button(icon_name="user-trash-symbolic",
                                 valign=Gtk.Align.CENTER)
            del_btn.add_css_class("flat")
            del_btn.set_tooltip_text("Delete this dock profile")
            del_btn.connect("clicked", self._delete, fp, row)
            row.add_suffix(del_btn)
            self._saved_grp.add(row)
        self._saved_grp.set_visible(saved_any)

    def _profile_from_ui(self):
        states = self._page._states
        monitors = {}
        for name, st in states.items():
            snap = _profile_state(st)
            if _is_internal(name):
                if self._no_internal.get_active():
                    snap["disabled"] = True
                monitors[name] = snap
            else:
                monitors[f"desc:{st.get('description') or name}"] = snap
        return {
            "name": self._name.get_text().strip() or "My dock",
            "monitors": monitors,
            "internal": ("disable" if self._no_internal.get_active()
                         else "keep"),
            "autoapply": self._auto.get_active(),
            "nightlight": (int(self._nl_temp.get_value())
                           if self._nl.get_active() else None),
            "command": self._cmd.get_text().strip(),
        }

    def _save(self, _btn):
        if not self._fp:
            self._page.win.toast("No external monitors connected")
            return
        self._docks[self._fp] = self._profile_from_ui()
        write_docks(self._docks)
        name = self._docks[self._fp]["name"]
        self._page.win.toast(f"Docked profile ‘{name}’ saved")
        self.close()

    def _apply(self, _btn):
        prof = self._docks.get(self._fp)
        if prof:
            self._page.apply_dock_profile(self._fp, prof)
            self._page.win.toast(
                f"Applied docked profile ‘{prof.get('name', '')}’")
        self.close()

    def _delete(self, _btn, fp, row):
        self._docks.pop(fp, None)
        write_docks(self._docks)
        self._saved_grp.remove(row)
        self._page.win.toast("Dock profile deleted")


# ── Main page ─────────────────────────────────────────────────────────────────

class DisplaysPage(Gtk.Box):
    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.win = win
        self._states = {}          # {name: state_dict} — shared with canvas
        self._applied_states = {}  # snapshot at last load/apply (for revert)
        self._dirty = set()        # names staged but not yet applied
        self._panel = None         # currently visible MonitorPanel
        self._panel_name = None
        self._ddc_map = None       # {connector: i2c_bus} once detect ran
        self._ddc_started = False
        self._cd_snapshot = None   # pre-apply states for the countdown
        self._cd_source = 0
        self._cd_secs = 0
        self._dock_applied = None  # fingerprint auto-applied this session
        self._indicators = {}      # {name: MonitorIndicator overlay}
        self._suppress_flash = False  # don't flash overlays during _load

        # ── Top bar ───────────────────────────────────────────────────────────
        bar = ui.action_bar(
            "Drag monitors to reposition. “Apply” commits changes to the "
            "session; “Persist” also saves them to the active theme.")

        refresh_btn = Gtk.Button(icon_name="view-refresh-symbolic")
        refresh_btn.set_tooltip_text("Re-read connected monitors")
        refresh_btn.connect("clicked", lambda _: self._load())
        bar.append(refresh_btn)

        identify_btn = Gtk.Button(label="Identify")
        identify_btn.set_tooltip_text(
            "Flash each monitor's name on the physical screen")
        identify_btn.connect("clicked", self._identify)
        identify_btn.set_visible(True)
        bar.append(identify_btn)

        self._dock_btn = Gtk.Button(label="Docked…")
        self._dock_btn.set_visible(False)
        self._dock_btn.set_tooltip_text(
            "Modify docked behavior — save a monitor profile for this "
            "exact docking station")
        self._dock_btn.connect("clicked", self._open_dock_dialog)
        bar.append(self._dock_btn)

        self._revert_btn = Gtk.Button(label="Revert")
        self._revert_btn.set_sensitive(False)
        self._revert_btn.set_tooltip_text(
            "Undo staged changes back to the last applied state")
        self._revert_btn.connect("clicked", self._revert)
        bar.append(self._revert_btn)

        self._apply_btn = Gtk.Button(label="Apply")
        self._apply_btn.add_css_class("suggested-action")
        self._apply_btn.set_sensitive(False)
        self._apply_btn.connect("clicked", self._apply)
        bar.append(self._apply_btn)

        self._persist_btn = Gtk.Button(label="Persist")
        self._persist_btn.set_sensitive(False)
        self._persist_btn.connect("clicked", self._persist)
        bar.append(self._persist_btn)

        self.append(bar)

        # ── Revert countdown ──────────────────────────────────────────────────
        self._cd_revealer = Gtk.Revealer(
            transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN)
        cd_bar = Gtk.Box(spacing=10, margin_start=16, margin_end=16,
                         margin_bottom=6)
        cd_bar.add_css_class("card")

        self._cd_label = Gtk.Label(xalign=0, hexpand=True, margin_top=10,
                                   margin_bottom=10, margin_start=12)
        cd_bar.append(self._cd_label)

        keep_btn = Gtk.Button(label="Keep changes", valign=Gtk.Align.CENTER)
        keep_btn.add_css_class("suggested-action")
        keep_btn.connect("clicked", self._cd_keep)
        cd_bar.append(keep_btn)

        revert_now_btn = Gtk.Button(label="Revert now",
                                    valign=Gtk.Align.CENTER, margin_end=12)
        revert_now_btn.connect("clicked", self._cd_revert)
        cd_bar.append(revert_now_btn)

        self._cd_revealer.set_child(cd_bar)
        self.append(self._cd_revealer)

        # ── Canvas ────────────────────────────────────────────────────────────
        canvas_box = Gtk.Box(margin_start=16, margin_end=16, margin_bottom=8)
        canvas_box.add_css_class("card")
        self._canvas = DisplayCanvas(
            self._states, self._canvas_moved, self._canvas_selected)
        canvas_box.append(self._canvas)
        self.append(canvas_box)

        # ── Paned (monitor list | settings panel) ─────────────────────────────
        paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL,
                          vexpand=True)
        paned.set_position(200)

        left_scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER)
        left_scroll.set_size_request(160, -1)
        self._mon_list = Gtk.ListBox(
            selection_mode=Gtk.SelectionMode.SINGLE)
        self._mon_list.add_css_class("navigation-sidebar")
        self._mon_list.connect("row-selected", self._on_selected)
        left_scroll.set_child(self._mon_list)
        paned.set_start_child(left_scroll)
        paned.set_shrink_start_child(False)

        self._right_scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
        self._right_scroll.set_size_request(320, -1)
        self._placeholder = Adw.StatusPage(
            title="No display selected",
            description="Select a monitor from the list",
            icon_name="preferences-desktop-display-symbolic")
        self._right_scroll.set_child(self._placeholder)
        paned.set_end_child(self._right_scroll)
        paned.set_shrink_end_child(False)

        self.append(paned)
        self.append(self._build_nightlight())
        self._load()

    # ── Data loading ──────────────────────────────────────────────────────────

    def _load(self):
        self._cd_stop()
        mons = _get_monitors()
        self._states.clear()
        for m in mons:
            self._states[m["name"]] = _normalize(m)

        if _HAS_DDCUTIL and not self._ddc_started:
            self._ddc_started = True
            run_async(_ddc_detect, self._apply_ddc_map)

        ui.clear_listbox(self._mon_list)
        for m in mons:
            self._mon_list.append(self._make_row(m))

        self._applied_states = {n: dict(s) for n, s in self._states.items()}
        self._canvas.refresh()
        self._dirty.clear()
        self._panel = None
        self._panel_name = None
        self._right_scroll.set_child(self._placeholder)
        self._update_buttons()
        self._rebuild_indicators()

        if mons:
            self._suppress_flash = True
            self._mon_list.select_row(self._mon_list.get_row_at_index(0))
            self._suppress_flash = False

        self._check_dock()
        return GLib.SOURCE_REMOVE

    # ── Monitor indicators ────────────────────────────────────────────────────

    def _rebuild_indicators(self):
        """One hidden layer-shell overlay per enabled monitor, recreated on
        every load since Gdk.Monitor objects change with the layout."""
        for ind in self._indicators.values():
            ind.dispose()
        self._indicators = {}
        for i, (name, st) in enumerate(self._states.items()):
            if st.get("disabled"):
                continue
            gdk_mon = _gdk_monitor_for(name)
            if gdk_mon is None:
                continue
            self._indicators[name] = MonitorIndicator(
                gdk_mon, name, st.get("description") or "", i)

    def _flash_indicator(self, name):
        ind = self._indicators.get(name)
        if ind is not None and not self._suppress_flash:
            ind.flash()

    def _identify(self, _btn):
        for ind in self._indicators.values():
            ind.flash(2000)

    # ── Docking ───────────────────────────────────────────────────────────────

    def _check_dock(self):
        """Show the Docked… button when external monitors are attached and
        auto-apply a matching saved profile (once per dock per session)."""
        fp = _dock_fingerprint(self._states)
        self._dock_btn.set_visible(bool(fp))
        if not fp or fp == self._dock_applied:
            return
        prof = read_docks().get(fp)
        if prof and prof.get("autoapply"):
            self.apply_dock_profile(fp, prof)
            self.win.toast(
                f"Docked — applied profile ‘{prof.get('name', '')}’")

    def apply_dock_profile(self, fp, prof):
        """Apply a saved dock profile: monitors (desc:-addressed) plus the
        docked extras, then reload actual state from hyprctl."""
        self._dock_applied = fp
        for out, snap in prof.get("monitors", {}).items():
            err = _apply_monitor(snap, output=out)
            if err:
                self.win.toast(err)
        nl = prof.get("nightlight")
        if nl and _HAS_HYPRSUNSET:
            self._nl_ensure_running()

            def set_temp():
                sh(["hyprctl", "hyprsunset", "temperature", str(int(nl))])
                return GLib.SOURCE_REMOVE

            GLib.timeout_add(400, set_temp)
            self._nl_block = True
            self._nl_switch.set_active(True)
            self._nl_temp.set_value(nl)
            self._nl_block = False
        cmd = (prof.get("command") or "").strip()
        if cmd:
            subprocess.Popen(cmd, shell=True, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
        GLib.timeout_add(800, self._load)

    def _open_dock_dialog(self, _btn):
        DockDialog(self).present(self.win)

    def _make_row(self, mon):
        row = Gtk.ListBoxRow()
        row.mon_name = mon["name"]
        box = Gtk.Box(spacing=8, margin_top=10, margin_bottom=10,
                      margin_start=12, margin_end=8)
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1,
                       hexpand=True)
        name_lbl = Gtk.Label(label=mon["name"], xalign=0)
        name_lbl.add_css_class("heading")
        left.append(name_lbl)
        desc = (mon.get("description") or
                f"{mon.get('make', '')} {mon.get('model', '')}".strip())
        if desc:
            sub = Gtk.Label(label=desc, xalign=0, ellipsize=3)
            sub.add_css_class("caption")
            sub.add_css_class("dim-label")
            left.append(sub)
        box.append(left)
        if mon.get("disabled"):
            badge = Gtk.Label(label="Off")
            badge.add_css_class("dim-label")
            badge.add_css_class("caption")
            box.append(badge)
        elif mon.get("focused"):
            badge = Gtk.Label(label="Active")
            badge.add_css_class("accent")
            badge.add_css_class("caption")
            box.append(badge)
        row.set_child(box)
        return row

    # ── Selection ─────────────────────────────────────────────────────────────

    def _on_selected(self, _box, row):
        if row is None:
            self._right_scroll.set_child(self._placeholder)
            self._panel = None
            self._panel_name = None
            self._canvas.set_selected(None)
            return
        if row.mon_name not in self._states:
            return
        self._panel_name = row.mon_name
        self._canvas.set_selected(row.mon_name)
        self._flash_indicator(row.mon_name)
        self._refresh_panel()

    def _refresh_panel(self):
        """(Re)build the settings panel for the selected monitor."""
        if not self._panel_name or self._panel_name not in self._states:
            return
        st = self._states[self._panel_name]
        modes = _parse_modes(st.get("availableModes", []))
        others = [n for n in self._states if n != self._panel_name]
        self._panel = MonitorPanel(st, modes, self._panel_changed, others,
                                   self._bright_ctl(self._panel_name))
        self._right_scroll.set_child(self._panel)

    # ── Brightness plumbing ───────────────────────────────────────────────────

    def _bright_ctl(self, name):
        """Brightness control descriptor for MonitorPanel (see its
        docstring)."""
        if _is_internal(name):
            dev = _backlight_device()
            return (("backlight", dev) if dev
                    else (None, "No backlight device found"))
        if not _HAS_DDCUTIL:
            return (None,
                    "Install ddcutil to control external monitor brightness")
        if self._ddc_map is None:
            return (None, "Scanning for DDC/CI support…")
        bus = self._ddc_map.get(name)
        return (("ddc", bus) if bus
                else (None, "Monitor does not respond to DDC/CI"))

    def _apply_ddc_map(self, buses):
        """Connector→i2c-bus map arrived: rebuild the panel if an external
        monitor is showing."""
        self._ddc_map = buses or {}
        if self._panel_name and not _is_internal(self._panel_name):
            self._refresh_panel()

    def _canvas_selected(self, name):
        """Select a monitor in the sidebar when it is clicked on the canvas."""
        i = 0
        row = self._mon_list.get_row_at_index(i)
        while row is not None:
            if getattr(row, "mon_name", None) == name:
                self._mon_list.select_row(row)
                break
            i += 1
            row = self._mon_list.get_row_at_index(i)

    # ── Change tracking ───────────────────────────────────────────────────────

    def _panel_changed(self, name):
        self._dirty.add(name)
        self._canvas.refresh()
        self._update_buttons()

    def _canvas_moved(self, name, x, y):
        st = self._states[name]
        st["x"] = x
        st["y"] = y
        self._dirty.add(name)
        if self._panel is not None and self._panel_name == name:
            self._panel.update_position(x, y)
        self._update_buttons()

    def _update_buttons(self):
        dirty = bool(self._dirty)
        self._apply_btn.set_sensitive(dirty)
        self._revert_btn.set_sensitive(dirty)
        theme = active_theme()
        self._apply_btn.set_tooltip_text(
            f"Apply {len(self._dirty)} staged change(s) to the running session"
            if dirty else "No staged changes")
        self._persist_btn.set_sensitive(bool(theme))
        self._persist_btn.set_tooltip_text(
            f"Apply and save monitor config to the ‘{theme}’ theme"
            if theme else "No active theme")

    # ── Apply / Revert / Persist ──────────────────────────────────────────────

    def _do_apply(self):
        """Commit all staged changes to the running Hyprland session;
        returns hyprctl error strings (e.g. an invalid fractional scale)."""
        errors = []
        for name in self._dirty:
            err = _apply_monitor(self._states[name])
            if err:
                errors.append(err)
        self._applied_states.update(
            {n: dict(self._states[n]) for n in self._dirty})
        self._dirty.clear()
        self._update_buttons()
        return errors

    def _mode_changed(self, name):
        old = self._applied_states.get(name, {})
        st = self._states[name]
        return any(st.get(k) != old.get(k) for k in _MODE_KEYS)

    def _apply(self, _btn):
        risky = {n for n in self._dirty if self._mode_changed(n)}
        if risky:
            if self._cd_snapshot is None:
                self._cd_snapshot = {}
            for n in risky:
                self._cd_snapshot.setdefault(
                    n, dict(self._applied_states[n]))
        errors = self._do_apply()
        if errors:
            self.win.toast(errors[0])
        if self._cd_snapshot:
            self._cd_start()
        elif not errors:
            self.win.toast("Monitor configuration applied")

    def _revert(self, _btn):
        for name, snap in self._applied_states.items():
            if name in self._states:
                self._states[name].update(snap)
        self._dirty.clear()
        self._canvas.refresh()
        self._refresh_panel()
        self._update_buttons()
        self.win.toast("Staged changes reverted")

    def _persist(self, _btn):
        theme = active_theme()
        if not theme:
            return
        self._cd_stop()   # persisting implies keeping the applied mode
        if self._dirty:
            self._do_apply()
        all_kws = {n: _mon_keyword(s) for n, s in self._states.items()}
        write_monitor_conf(theme, all_kws)
        self.win.toast(f"Monitor config saved to ‘{theme}’ theme")

    # ── Revert countdown ──────────────────────────────────────────────────────
    # A wrong mode can leave the screen unreadable, so mode-affecting applies
    # auto-revert unless confirmed — the snapshot holds the last *kept*
    # config even across a second Apply during the countdown.

    def _cd_start(self):
        self._cd_secs = _REVERT_SECS
        self._cd_label.set_label(
            f"Keep these display settings? Reverting in {self._cd_secs} s")
        self._cd_revealer.set_reveal_child(True)
        if self._cd_source:
            GLib.source_remove(self._cd_source)
        self._cd_source = GLib.timeout_add(1000, self._cd_tick)

    def _cd_tick(self):
        self._cd_secs -= 1
        if self._cd_secs <= 0:
            self._cd_source = 0
            self._cd_revert(None)
            return GLib.SOURCE_REMOVE
        self._cd_label.set_label(
            f"Keep these display settings? Reverting in {self._cd_secs} s")
        return GLib.SOURCE_CONTINUE

    def _cd_stop(self):
        if self._cd_source:
            GLib.source_remove(self._cd_source)
            self._cd_source = 0
        self._cd_snapshot = None
        self._cd_revealer.set_reveal_child(False)

    def _cd_keep(self, _btn):
        self._cd_stop()
        self.win.toast("Display settings kept")

    def _cd_revert(self, _btn):
        snap = self._cd_snapshot or {}
        self._cd_stop()
        for name, old in snap.items():
            if name not in self._states:
                continue
            self._states[name].update(old)
            self._applied_states[name] = dict(old)
            _apply_monitor(old)
        self._dirty.difference_update(snap)
        self._canvas.refresh()
        self._refresh_panel()
        self._update_buttons()
        self.win.toast("Reverted to previous display settings")

    # ── Night light ───────────────────────────────────────────────────────────
    # Global (not per-monitor), applied live through `hyprctl hyprsunset`;
    # the schedule persists as profiles in ~/.config/hypr/hyprsunset.conf.

    def _build_nightlight(self):
        temp, start, stop, scheduled = _read_sunset_conf()
        self._nl_block = True
        self._nl_debounce = ui.Debouncer(300, self._nl_apply_temp)

        nl = Gtk.Box(spacing=10, margin_start=16, margin_end=16,
                     margin_top=6, margin_bottom=12)
        nl.add_css_class("card")

        icon = Gtk.Image(icon_name="night-light-symbolic", margin_start=12,
                         margin_top=10, margin_bottom=10)
        nl.append(icon)

        lbl = Gtk.Label(label="Night light")
        lbl.add_css_class("heading")
        nl.append(lbl)

        self._nl_switch = Gtk.Switch(valign=Gtk.Align.CENTER)
        self._nl_switch.set_active(
            sh(["pgrep", "-x", "hyprsunset"]).returncode == 0)
        self._nl_switch.connect("notify::active", self._nl_toggled)
        nl.append(self._nl_switch)

        self._nl_temp = Gtk.Scale.new_with_range(
            Gtk.Orientation.HORIZONTAL, 1500, 6500, 100)
        self._nl_temp.set_hexpand(True)
        self._nl_temp.set_draw_value(True)
        self._nl_temp.set_value_pos(Gtk.PositionType.RIGHT)
        self._nl_temp.set_format_value_func(lambda _s, v: f"{int(v)} K")
        self._nl_temp.set_tooltip_text("Color temperature — lower is warmer")
        self._nl_temp.set_value(temp)
        self._nl_temp.connect("value-changed", self._nl_temp_changed)
        nl.append(self._nl_temp)

        self._nl_sched = Gtk.CheckButton(label="Schedule",
                                         valign=Gtk.Align.CENTER)
        self._nl_sched.set_active(scheduled)
        self._nl_sched.set_tooltip_text(
            "Turn night light on and off automatically at these times")
        self._nl_sched.connect("toggled", self._nl_sched_changed)
        nl.append(self._nl_sched)

        self._nl_start = Gtk.Entry(text=start, width_chars=5, max_length=5,
                                   valign=Gtk.Align.CENTER)
        self._nl_start.set_tooltip_text("Night light on (HH:MM)")
        self._nl_start.connect("activate", self._nl_sched_changed)
        nl.append(self._nl_start)

        nl.append(Gtk.Label(label="–"))

        self._nl_stop = Gtk.Entry(text=stop, width_chars=5, max_length=5,
                                  valign=Gtk.Align.CENTER, margin_end=12)
        self._nl_stop.set_tooltip_text("Night light off (HH:MM)")
        self._nl_stop.connect("activate", self._nl_sched_changed)
        nl.append(self._nl_stop)

        if not _HAS_HYPRSUNSET:
            nl.set_sensitive(False)
            nl.set_tooltip_text("hyprsunset is not installed")
        self._nl_block = False
        return nl

    def _nl_ensure_running(self):
        if sh(["pgrep", "-x", "hyprsunset"]).returncode != 0:
            subprocess.Popen(["hyprsunset"], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)

    def _nl_toggled(self, switch, _p):
        if self._nl_block:
            return
        if switch.get_active():
            self._nl_ensure_running()
            GLib.timeout_add(400, self._nl_set_temp)
        else:
            sh(["pkill", "-x", "hyprsunset"])

    def _nl_set_temp(self):
        sh(["hyprctl", "hyprsunset", "temperature",
            str(int(self._nl_temp.get_value()))])
        return GLib.SOURCE_REMOVE

    def _nl_temp_changed(self, _scale):
        if self._nl_block:
            return
        self._nl_debounce.trigger()

    def _nl_apply_temp(self):
        if self._nl_switch.get_active():
            self._nl_set_temp()
        if self._nl_sched.get_active():
            self._nl_write_conf()

    def _nl_sched_changed(self, _w):
        if self._nl_block:
            return
        if self._nl_sched.get_active():
            if not self._nl_write_conf():
                return
        else:
            try:
                os.remove(HYPRSUNSET_CONF)
            except OSError:
                pass
        if self._nl_switch.get_active():
            sh(["pkill", "-x", "hyprsunset"])
            GLib.timeout_add(300, self._nl_restart)

    def _nl_restart(self):
        """Restart hyprsunset so it re-reads its config."""
        self._nl_ensure_running()
        return GLib.SOURCE_REMOVE

    def _nl_write_conf(self):
        start = self._nl_start.get_text().strip()
        stop = self._nl_stop.get_text().strip()
        if not (re.match(r"^\d{1,2}:\d{2}$", start) and
                re.match(r"^\d{1,2}:\d{2}$", stop)):
            self.win.toast("Schedule times must be HH:MM")
            return False
        _write_sunset_conf(int(self._nl_temp.get_value()), start, stop)
        return True

    def theme_switched(self):
        self._dirty.clear()
        self._cd_stop()
        GLib.timeout_add(1800, self._load)
