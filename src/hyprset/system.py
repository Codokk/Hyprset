"""GTK-side hyprctl helpers, worker-thread plumbing, thumbnail cache.

Process helpers live in shell.py (GTK-free, shared with the switcher and
CLI).
"""

import concurrent.futures
import hashlib
import json
import os
import re
import threading
import traceback

from gi.repository import Gdk, GdkPixbuf, Gio, GLib

from . import shell
from .paths import CONFIG_HOME, THUMB_CACHE
from .shell import Raw, lua_value, sh

HYPRLAND_CONF = os.path.join(CONFIG_HOME, "hypr", "hyprland.conf")

_classic_parser = None


def classic_parser() -> bool:
    """True when `hyprctl keyword` works (classic conf parser). Probed
    once with a no-op unbind; the Lua fork rejects keyword entirely
    ("keyword can't work with non-legacy parsers"). Shared by the pages
    that manage sourced conf snippets (keybinds, window rules, workspace
    rules)."""
    global _classic_parser
    if _classic_parser is None:
        r = sh(["hyprctl", "keyword", "unbind", ",hyprset_probe"])
        out = (r.stdout or "") + (r.stderr or "")
        _classic_parser = "non-legacy" not in out
    return _classic_parser


def ensure_sourced(managed_file: str, comment: str):
    """Make hyprland.conf source `managed_file`, creating the file first —
    Hyprland errors out on sourcing a path that doesn't exist. Classic
    parser only; callers gate on classic_parser()."""
    if not os.path.isfile(managed_file):
        os.makedirs(os.path.dirname(managed_file), exist_ok=True)
        with open(managed_file, "w") as f:
            f.write(f"# {comment}\n")
    home = os.path.expanduser("~")
    display = ("~" + managed_file[len(home):]
               if managed_file.startswith(home + "/") else managed_file)
    line = f"source = {display}"
    try:
        with open(HYPRLAND_CONF) as f:
            if line in f.read():
                return
        with open(HYPRLAND_CONF, "a") as f:
            f.write(f"\n# {comment}\n{line}\n")
    except OSError:
        pass


def read_managed_conf(path: str, pattern: str) -> list:
    """Tuples of regex groups, one per matching line of a Hyprset-managed
    conf snippet; a missing file reads as empty. Shared by keybinds,
    window rules and workspace rules so their formats can't drift."""
    entries = []
    try:
        with open(path) as f:
            for line in f:
                m = re.match(pattern, line.strip())
                if m:
                    entries.append(tuple(g.strip() for g in m.groups()))
    except OSError:
        pass
    return entries


def write_managed_conf(path: str, comment: str, template: str, entries):
    """Rewrite a managed snippet: `# comment`, then one formatted line
    per entry. Atomic — these files are sourced by hyprland.conf."""
    shell.atomic_write(path, f"# {comment}\n" + "".join(
        template.format(*e) + "\n" for e in entries))


def run_async(work, callback=None, pool=None):
    """Run work() off the main thread, then invoke callback(result) on the
    GTK main loop — the one pattern for everything that blocks (nmcli,
    pw-dump, ddcutil, thumbnail decoding). An exception in work() delivers
    None, so callbacks must tolerate it. callback=None fires and forgets;
    pool submits to an executor instead of spawning a thread, for work
    that needs bounded concurrency."""
    def runner():
        try:
            result = work()
        except Exception:
            traceback.print_exc()
            result = None
        if callback is None:
            return

        def deliver():
            callback(result)
            return GLib.SOURCE_REMOVE

        GLib.idle_add(deliver)

    if pool is not None:
        pool.submit(runner)
    else:
        threading.Thread(target=runner, daemon=True).start()


# ── Hyprland options ─────────────────────────────────────────────────────────

def _parse_option(data: dict):
    """(kind, value) from one getoption JSON reply, or None for shapes we
    don't handle. Gaps options report as css strings like "5 5 5 5" —
    collapsed to the first int."""
    if "int" in data:
        return ("int", int(data["int"]))
    if "float" in data:
        return ("float", float(data["float"]))
    if "bool" in data:
        return ("bool", bool(data["bool"]))
    if "str" in data:
        # Unset string options report the "[[EMPTY]]" placeholder
        s = data["str"]
        return ("str", "" if s == "[[EMPTY]]" else s)
    if "css" in data:
        try:
            return ("int", int(str(data["css"]).split()[0]))
        except (ValueError, IndexError):
            return None
    if "gradient" in data:
        # "AARRGGBB [AARRGGBB ...] Ndeg" — parsed by colorwidgets
        return ("gradient", data["gradient"])
    return None


def get_option(key: str):
    """Read one Hyprland option via `hyprctl -j getoption`.

    Returns (kind, value) where kind is int/float/bool/str/gradient, or
    None when the option doesn't exist in this Hyprland version (rows for
    it are skipped). For many options at once use get_options() — one
    hyprctl spawn instead of one per key.
    """
    out = sh(["hyprctl", "-j", "getoption", key]).stdout
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        return None
    return _parse_option(data)


def get_options(keys: list) -> dict:
    """{key: (kind, value) | None} for many options in ONE hyprctl spawn.

    Uses `hyprctl --batch`; replies are concatenated JSON objects that each
    carry their own "option" name (unknown options answer with plain text,
    which the scan skips). Spawning hyprctl per row made the schema pages
    take over a second to build."""
    results = {k: None for k in keys}
    if not keys:
        return results
    batch = "; ".join(f"getoption {k}" for k in keys)
    out = sh(["hyprctl", "-j", "--batch", batch]).stdout or ""
    dec = json.JSONDecoder()
    matched = False
    i = 0
    while True:
        j = out.find("{", i)
        if j < 0:
            break
        try:
            data, i = dec.raw_decode(out, j)
        except json.JSONDecodeError:
            i = j + 1
            continue
        key = data.get("option") if isinstance(data, dict) else None
        if key in results:
            results[key] = _parse_option(data)
            matched = True
    if not matched:
        # hyprctl build without --batch or "option" fields: fall back to
        # the slow one-spawn-per-key path rather than dropping every row.
        return {k: get_option(k) for k in keys}
    return results


def gsettings_interface() -> dict:
    """All org.gnome.desktop.interface keys in one gsettings spawn
    (string values unquoted). Pages read several keys at build time;
    one `list-recursively` beats a `get` per key."""
    out = sh(["gsettings", "list-recursively",
              "org.gnome.desktop.interface"]).stdout
    values = {}
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3:
            values[parts[1]] = parts[2].strip().strip("'")
    return values


def apply_option_live(key: str, value):
    """Temporarily apply one option to the running session via hl.config
    (hl.device for "device[name]:option" keys). Lost on the next
    reload/theme switch unless persisted to the theme."""
    m = re.match(r"^device\[(.+)\]:(\w+)$", key)
    if m:
        sh(["hyprctl", "eval", "--",
            f"hl.device({{ name = {lua_value(m.group(1))}, "
            f"{m.group(2)} = {lua_value(value)} }})"])
        return
    inner = lua_value(value)
    # Bracket-quote every part: keys like "col.active_border" aren't valid
    # bare Lua identifiers.
    for part in reversed(key.split(":")):
        inner = f'{{ ["{part}"] = {inner} }}'
    sh(["hyprctl", "eval", "--", f"hl.config({inner})"])


def gradient_lua(colors: list, angle: int) -> Raw:
    """hl.config gradient table from 'RRGGBBAA' hex strings + angle."""
    cols = ", ".join(f'"rgba({c})"' for c in colors)
    return Raw(f"{{ colors = {{ {cols} }}, angle = {int(angle)} }}")


# ── Animations ───────────────────────────────────────────────────────────────

def get_animations() -> tuple:
    """(animations, beziers) from `hyprctl -j animations`, with internal
    __* leaves filtered out. ([], []) when Hyprland isn't reachable."""
    try:
        anims, beziers = json.loads(sh(["hyprctl", "-j", "animations"]).stdout)
    except (json.JSONDecodeError, ValueError):
        return [], []
    return ([a for a in anims if not a["name"].startswith("__")], beziers)


def animation_lua(props: dict) -> Raw:
    """hl.animation props table (no leaf) from enabled/speed/bezier/style;
    empty bezier/style are omitted so the leaf keeps its inherited value."""
    body = (f"enabled = {lua_value(bool(props['enabled']))}, "
            f"speed = {props['speed']:g}")
    if props.get("bezier"):
        body += f", bezier = {lua_value(props['bezier'])}"
    if props.get("style"):
        body += f", style = {lua_value(props['style'])}"
    return Raw("{ " + body + " }")


def apply_animation_live(leaf: str, props: dict):
    sh(["hyprctl", "eval", "--",
        f"do local a = {animation_lua(props)} "
        f"a.leaf = {lua_value(leaf)} hl.animation(a) end"])


def curve_lua(points: tuple) -> Raw:
    """Flat {x0, y0, x1, y1} table — the persisted bezier form."""
    return Raw("{ %g, %g, %g, %g }" % tuple(points))


def apply_curve_live(name: str, points: tuple):
    x0, y0, x1, y1 = points
    sh(["hyprctl", "eval", "--",
        f"hl.curve({lua_value(name)}, {{ type = \"bezier\", "
        f"points = {{ {{{x0:g}, {y0:g}}}, {{{x1:g}, {y1:g}}} }} }})"])


def pick_color_async(callback):
    """Screen color pick via hyprpicker (blocks until the user clicks);
    callback('RRGGBB' | None) on the GTK main loop."""
    def work():
        out = sh(["hyprpicker", "-f", "hex", "-b"]).stdout
        m = re.search(r"([0-9a-fA-F]{6})", out)
        return m.group(1).upper() if m else None

    run_async(work, callback)


def apply_gesture_live(fingers: int, enabled: bool):
    """Replace the horizontal workspace-swipe gesture in the running
    session. Gestures can't be queried or updated in place, so any
    3-5 finger horizontal gesture is unset before re-adding."""
    lua = ("for f = 3, 5 do pcall(hl.gesture, { fingers = f, "
           'direction = "horizontal", action = "unset" }) end')
    if enabled:
        lua += (f" hl.gesture({{ fingers = {fingers}, "
                'direction = "horizontal", action = "workspace" })')
    sh(["hyprctl", "eval", "--", lua])


def apply_cursor_live(theme: str, size: int):
    """setcursor covers Hyprland + hyprcursor apps; gsettings covers GTK."""
    sh(["hyprctl", "setcursor", theme, str(size)])
    sh(["gsettings", "set", "org.gnome.desktop.interface",
        "cursor-theme", theme])
    sh(["gsettings", "set", "org.gnome.desktop.interface",
        "cursor-size", str(size)])


# ── Wallpaper ────────────────────────────────────────────────────────────────

def apply_wallpaper_live(path: str, animated: bool):
    """Apply a wallpaper to the running session, off the main thread
    (shell.apply_wallpaper blocks on mpvpaper settling and matugen)."""
    run_async(lambda: shell.apply_wallpaper(path, animated))


# ── Palette extraction ───────────────────────────────────────────────────────

def dominant_palette(path: str) -> dict:
    """Derive PRI/SEC/ACC/ACC2/TXT/TXT2 (bare RRGGBB hex, conf.toml style)
    from an image: the most frequent quantized color becomes the background,
    the most saturated common colors become the accents. Pixbuf-only, so
    safe to call from a worker thread; raises on unreadable files."""
    pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, 96, 96, True)
    data = pixbuf.get_pixels()
    nc, stride = pixbuf.get_n_channels(), pixbuf.get_rowstride()
    w, h = pixbuf.get_width(), pixbuf.get_height()

    counts = {}
    for y in range(h):
        row = y * stride
        for x in range(w):
            i = row + x * nc
            key = (data[i] >> 4, data[i + 1] >> 4, data[i + 2] >> 4)
            counts[key] = counts.get(key, 0) + 1
    ranked = sorted(counts.items(), key=lambda kv: -kv[1])
    total = w * h

    def rgb(key):
        return tuple(min(255, (v << 4) + 8) for v in key)

    def dist(a, b):
        return sum((x - y) ** 2 for x, y in zip(a, b)) ** 0.5

    def mix(c1, c2, t):
        return tuple(round(a + (b - a) * t) for a, b in zip(c1, c2))

    def vivid(exclude):
        """Most saturated color that's still common and unlike `exclude`."""
        best, score = None, 0.0
        for key, n in ranked:
            c = rgb(key)
            if any(dist(c, e) < 90 for e in exclude):
                continue
            mx, mn = max(c), min(c)
            sat = (mx - mn) / mx if mx else 0.0
            s = sat * sat * (n / total) ** 0.5
            if s > score:
                best, score = c, s
        return best

    pri = rgb(ranked[0][0])
    lum = (0.2126 * pri[0] + 0.7152 * pri[1] + 0.0722 * pri[2]) / 255
    toward = (255, 255, 255) if lum < 0.5 else (0, 0, 0)
    acc = vivid([pri]) or mix(pri, toward, 0.45)
    acc2 = vivid([pri, acc]) or mix(acc, toward, 0.25)
    sec = mix(pri, toward, 0.08)
    txt = (242, 242, 242) if lum < 0.5 else (20, 20, 20)
    txt2 = mix(txt, pri, 0.4)

    return {k: "%02X%02X%02X" % c for k, c in
            (("PRI", pri), ("SEC", sec), ("ACC", acc),
             ("ACC2", acc2), ("TXT", txt), ("TXT2", txt2))}


# ── Thumbnails ───────────────────────────────────────────────────────────────
# The wallpaper collections include 6K/12MB images; decoding them on the GTK
# main thread froze the app for seconds. Decode once at thumbnail width in a
# worker pool, cache the result on disk keyed by path+mtime, and deliver a
# Gdk.Texture back on the main loop.

_thumb_pool = None


def _pool():
    global _thumb_pool
    if _thumb_pool is None:
        _thumb_pool = concurrent.futures.ThreadPoolExecutor(
            max_workers=min(4, os.cpu_count() or 2),
            thread_name_prefix="thumb")
    return _thumb_pool


def _thumb_file(path: str, width: int) -> str:
    """Ensure the cached thumbnail PNG exists; worker-thread safe (no GTK
    widgets touched, atomic rename guards concurrent generation)."""
    mtime = int(os.stat(path).st_mtime)
    key = hashlib.sha1(f"{path}|{mtime}|{width}".encode()).hexdigest()
    cached = os.path.join(THUMB_CACHE, f"{key}.png")
    if not os.path.isfile(cached):
        pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, width, -1, True)
        os.makedirs(THUMB_CACHE, exist_ok=True)
        # Thread id too: two pool threads can decode the same key at once
        # (same wallpaper shown on two pages) and must not share a tmp.
        tmp = f"{cached}.tmp{os.getpid()}-{threading.get_ident()}"
        pixbuf.savev(tmp, "png", [], [])
        os.replace(tmp, cached)
    return cached


def thumb_texture(path: str, width: int = 480):
    """Synchronous variant — only cheap when the thumb is already cached."""
    try:
        return Gdk.Texture.new_from_filename(_thumb_file(path, width))
    except Exception:
        return None


def thumb_texture_async(path: str, callback, width: int = 480):
    """Decode + cache in the shared worker pool, then invoke
    callback(texture|None) on the GTK main loop. Callback should tolerate
    None (unreadable file)."""
    def deliver(cached):
        tex = None
        if cached:
            try:
                tex = Gdk.Texture.new_from_filename(cached)
            except Exception:
                tex = None
        callback(tex)

    run_async(lambda: _thumb_file(path, width), deliver, pool=_pool())


# ── Desktop apps ─────────────────────────────────────────────────────────────

def desktop_app(desktop_id: str):
    """DesktopAppInfo for an id, or None — .new() raises on a missing id."""
    try:
        return Gio.DesktopAppInfo.new(desktop_id)
    except TypeError:
        return None


def first_app(candidates: list):
    """The first candidate .desktop id that is actually installed."""
    for cid in candidates:
        app = desktop_app(cid)
        if app is not None:
            return app
    return None


def app_for_command(cmd: str):
    """Resolve a bare binary name (kitty, thunar) to its .desktop app."""
    if not cmd:
        return None
    app = desktop_app(cmd + ".desktop")
    if app is not None:
        return app
    for a in Gio.AppInfo.get_all():
        ex = a.get_executable()
        if ex and os.path.basename(ex) == cmd:
            return a
    return None


def set_default_app(app, mimes: list):
    """Make `app` the default handler for every type in `mimes`;
    best-effort (None app or an unwritable mimeapps.list is a no-op)."""
    if app is None:
        return
    for m in mimes:
        try:
            app.set_as_default_for_type(m)
        except GLib.Error:
            pass


def list_browsers() -> list:
    """Browser .desktop ids: apps registered for the http(s) URL schemes,
    via Gio so every XDG data dir counts (including Flatpak exports, which
    the old directory scan missed)."""
    found = []
    for ctype in ("x-scheme-handler/https", "x-scheme-handler/http"):
        for app in Gio.AppInfo.get_all_for_type(ctype):
            aid = app.get_id()
            if aid and aid not in found:
                found.append(aid)
    return sorted(found, key=str.lower)
