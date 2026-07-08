"""Reading/writing Hyprset config files (conf.toml, defaults.conf,
per-theme hypr-settings.conf, docks.json)."""

import json
import os
import re

from .paths import (ACTIVE_FILE, DEFAULTS_FILE, DOCKS_FILE, EXTENSIONS_FILE,
                    THEMES_DIR)


def read_conf(theme: str) -> dict:
    """Parse KEY="VALUE" pairs from a theme's conf.toml.

    Section-aware: only the top-level [Colors] and [Wallpaper] sections are
    read, so [Colors.Dark]/[Colors.Light] variants don't clobber the main
    palette (the old flat parse had exactly that bug).

    WALLPAPER comes back tilde-expanded, so callers can use it as a real
    path directly.
    """
    conf = {}
    path = os.path.join(THEMES_DIR, theme, "conf.toml")
    section = ""
    try:
        with open(path) as f:
            for line in f:
                s = line.strip()
                m = re.match(r"^\[([^\]]+)\]", s)
                if m:
                    section = m.group(1)
                    continue
                if section not in ("", "Colors", "Wallpaper"):
                    continue
                m = re.match(r'^([A-Z0-9_]+)\s*=\s*"([^"]*)"', s)
                if m:
                    conf.setdefault(m.group(1), m.group(2))
    except OSError:
        pass
    if "WALLPAPER" in conf:
        conf["WALLPAPER"] = os.path.expanduser(conf["WALLPAPER"])
    return conf


def _atomic_write(path: str, lines):
    """Write via temp file + rename so a crash mid-write can never leave a
    truncated theme conf behind."""
    tmp = f"{path}.tmp{os.getpid()}"
    with open(tmp, "w") as f:
        f.writelines(lines)
    os.replace(tmp, path)


def write_conf_wallpaper(theme: str, path: str, animated: bool):
    """Rewrite WALLPAPER/WP_TYPE lines in the theme's conf.toml in place."""
    conf_path = os.path.join(THEMES_DIR, theme, "conf.toml")
    try:
        with open(conf_path) as f:
            lines = f.readlines()
    except OSError:
        lines = ["# Hyprset theme configuration\n", "[Wallpaper]\n"]
    wp_type = "Animated" if animated else "Static"
    out, saw_wp, saw_type = [], False, False
    for ln in lines:
        if re.match(r'^\s*WALLPAPER\s*=', ln):
            out.append(f'WALLPAPER="{path}"\n')
            saw_wp = True
        elif re.match(r'^\s*WP_TYPE\s*=', ln):
            out.append(f'WP_TYPE="{wp_type}" '
                       '# Static or Animated (mpvpaper or hyprpaper)\n')
            saw_type = True
        else:
            out.append(ln)
    if not saw_type:
        out.append(f'WP_TYPE="{wp_type}"\n')
    if not saw_wp:
        out.append(f'WALLPAPER="{path}"\n')
    _atomic_write(conf_path, out)


def write_conf_palette(theme: str, colors: dict):
    """Rewrite KEY="VALUE" lines in the top-level [Colors] section of the
    theme's conf.toml. Values are bare RRGGBB hex (no '#').

    Only the main [Colors] section is touched — [Colors.Dark] and
    [Colors.Light] variants keep their own values. Keys not already in the
    file are appended to the section; the section is created if missing.
    """
    conf_path = os.path.join(THEMES_DIR, theme, "conf.toml")
    try:
        with open(conf_path) as f:
            lines = f.readlines()
    except OSError:
        lines = ["# Hyprset theme configuration\n"]
    remaining = dict(colors)
    out, section, colors_end = [], "", None
    for ln in lines:
        m = re.match(r"^\s*\[([^\]]+)\]", ln)
        if m:
            if section == "Colors" and colors_end is None:
                colors_end = len(out)
            section = m.group(1)
            out.append(ln)
            continue
        if section == "Colors":
            m = re.match(r"^\s*([A-Z0-9_]+)\s*=", ln)
            if m and m.group(1) in remaining:
                out.append(f'{m.group(1)}="{remaining.pop(m.group(1))}"\n')
                continue
        out.append(ln)
    if section == "Colors" and colors_end is None:
        colors_end = len(out)
    if remaining:
        extra = [f'{k}="{v}"\n' for k, v in remaining.items()]
        if colors_end is None:
            out += ["\n[Colors]\n"] + extra
        else:
            while colors_end and not out[colors_end - 1].strip():
                colors_end -= 1
            out[colors_end:colors_end] = extra
    _atomic_write(conf_path, out)


def active_theme() -> str:
    try:
        with open(ACTIVE_FILE) as f:
            return f.read().strip()
    except OSError:
        return ""


def read_defaults() -> dict:
    d = {"terminal": "kitty", "fileManager": "thunar",
         "menu": "hyprlauncher", "taskManager": "missioncenter"}
    try:
        with open(DEFAULTS_FILE) as f:
            for line in f:
                m = re.match(r"^(\w+)=(.+)$", line.strip())
                if m and m.group(1) in d:
                    d[m.group(1)] = m.group(2)
    except OSError:
        pass
    return d


def write_defaults(d: dict):
    with open(DEFAULTS_FILE, "w") as f:
        f.write("# Default applications written by Hyprset\n")
        for k, v in d.items():
            f.write(f"{k}={v}\n")


def read_extensions() -> list:
    """User-added file extensions for the Default Apps Advanced list,
    one bare extension (no dot) per line."""
    exts = []
    try:
        with open(EXTENSIONS_FILE) as f:
            for line in f:
                s = line.strip().lstrip(".").lower()
                if s and not s.startswith("#") and s not in exts:
                    exts.append(s)
    except OSError:
        pass
    return exts


def write_extensions(exts: list):
    with open(EXTENSIONS_FILE, "w") as f:
        f.write("# Extra file extensions shown on the Default Apps page\n")
        for e in exts:
            f.write(f"{e}\n")


# ── Per-theme Hyprland overrides ─────────────────────────────────────────────
# Written by the Hyprland settings page on "Update Theme"; applied by
# the Hyprland config after the theme's hypr-conf.lua on every (re)load.
# Format: one "section:sub:option=value" per line, hyprctl-style keys.

def hypr_settings_path(theme: str) -> str:
    return os.path.join(THEMES_DIR, theme, "hypr-settings.conf")


def read_hypr_settings(theme: str) -> dict:
    values = {}
    try:
        with open(hypr_settings_path(theme)) as f:
            for line in f:
                s = line.strip()
                if not s or s.startswith("#"):
                    continue
                key, _, val = s.partition("=")
                if key and val:
                    values[key] = val
    except OSError:
        pass
    return values


def write_hypr_settings(theme: str, updates: dict):
    """Merge `updates` into the theme's saved overrides."""
    values = read_hypr_settings(theme)
    values.update(updates)
    with open(hypr_settings_path(theme), "w") as f:
        f.write("# Hyprland overrides written by Hyprset\n")
        f.write("# Applied by the Hyprland config after the theme's "
                "hypr-conf.lua\n")
        for k in sorted(values):
            f.write(f"{k}={values[k]}\n")


# ── Per-theme monitor configuration ──────────────────────────────────────────
# Written by the Displays page on "Persist".  Source
#   <themes dir>/<theme>/monitors.conf
# from your hyprland.conf (or hypr-conf.lua) to apply these on every load.

def monitor_conf_path(theme: str) -> str:
    return os.path.join(THEMES_DIR, theme, "monitors.conf")


# ── Docking station profiles ─────────────────────────────────────────────────
# Written by the Displays page's "Docked Behavior" dialog.  Keyed by dock
# fingerprint — the sorted descriptions (make/model/serial) of the external
# monitors — so the same physical dock matches however DP-* gets numbered.

def read_docks() -> dict:
    try:
        with open(DOCKS_FILE) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def write_docks(docks: dict):
    with open(DOCKS_FILE, "w") as f:
        json.dump(docks, f, indent=2)


def write_monitor_conf(theme: str, keywords: dict):
    """Write all monitor keyword strings to theme/monitors.conf.

    keywords: {monitor_name: keyword_string}  (complete picture of all
    monitors)
    """
    path = monitor_conf_path(theme)
    with open(path, "w") as f:
        f.write("# Monitor configuration written by Hyprset\n")
        f.write(f"# source = {path}\n")
        for kw in keywords.values():
            f.write(f"monitor={kw}\n")
