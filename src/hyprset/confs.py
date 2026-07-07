"""Reading/writing TechOS config files (conf.toml, defaults.conf,
per-theme hypr-settings.conf, docks.json)."""

import json
import os
import re

from .paths import DEFAULTS_FILE, ACTIVE_FILE, DOCKS_FILE, THEMES_DIR


def read_conf(theme: str) -> dict:
    """Parse KEY="VALUE" pairs from a theme's conf.toml.

    Section-aware: only the top-level [Colors] and [Wallpaper] sections are
    read, so [Colors.Dark]/[Colors.Light] variants don't clobber the main
    palette (the old flat parse had exactly that bug).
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
    return conf


def write_conf_wallpaper(theme: str, path: str, animated: bool):
    """Rewrite WALLPAPER/WP_TYPE lines in the theme's conf.toml in place."""
    conf_path = os.path.join(THEMES_DIR, theme, "conf.toml")
    try:
        lines = open(conf_path).readlines()
    except OSError:
        lines = ["# TechOS Configuration File\n", "[Wallpaper]\n"]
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
    open(conf_path, "w").writelines(out)


def write_conf_palette(theme: str, colors: dict):
    """Rewrite KEY="VALUE" lines in the top-level [Colors] section of the
    theme's conf.toml. Values are bare RRGGBB hex (no '#').

    Only the main [Colors] section is touched — [Colors.Dark] and
    [Colors.Light] variants keep their own values. Keys not already in the
    file are appended to the section; the section is created if missing.
    """
    conf_path = os.path.join(THEMES_DIR, theme, "conf.toml")
    try:
        lines = open(conf_path).readlines()
    except OSError:
        lines = ["# TechOS Configuration File\n"]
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
    open(conf_path, "w").writelines(out)


def active_theme() -> str:
    try:
        return open(ACTIVE_FILE).read().strip()
    except OSError:
        return ""


def read_defaults() -> dict:
    d = {"terminal": "kitty", "fileManager": "thunar",
         "menu": "hyprlauncher", "taskManager": "missioncenter"}
    try:
        for line in open(DEFAULTS_FILE):
            m = re.match(r"^(\w+)=(.+)$", line.strip())
            if m and m.group(1) in d:
                d[m.group(1)] = m.group(2)
    except OSError:
        pass
    return d


def write_defaults(d: dict):
    with open(DEFAULTS_FILE, "w") as f:
        f.write("# TechOS default applications "
                "(read by techeron/configuration.lua)\n")
        for k, v in d.items():
            f.write(f"{k}={v}\n")


# ── Per-theme Hyprland overrides ─────────────────────────────────────────────
# Written by the Hyprland settings page on "Update Theme"; applied by
# techeron/theme.lua after the theme's hypr-conf.lua on every (re)load.
# Format: one "section:sub:option=value" per line, hyprctl-style keys.

def hypr_settings_path(theme: str) -> str:
    return os.path.join(THEMES_DIR, theme, "hypr-settings.conf")


def read_hypr_settings(theme: str) -> dict:
    values = {}
    try:
        for line in open(hypr_settings_path(theme)):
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
        f.write("# Applied by techeron/theme.lua after the theme's "
                "hypr-conf.lua\n")
        for k in sorted(values):
            f.write(f"{k}={values[k]}\n")


# ── Per-theme monitor configuration ──────────────────────────────────────────
# Written by the Displays page on "Persist".  Add the line
#   source = ~/.config/techos/themes/<theme>/monitors.conf
# to your hyprland.conf (or hypr-conf.lua) to apply these on every load.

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
