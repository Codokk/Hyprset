"""Reading/writing Hyprset config files (conf.toml, defaults.conf,
per-theme hypr-settings.conf, docks.json)."""

import os
import re

from .shell import atomic_write, read_json, write_json
from .paths import (ACTIVE_FILE, DEFAULT_WALLPAPER_DIRS, DEFAULTS_FILE,
                    DOCKS_FILE, EXTENSIONS_FILE, THEMES_DIR,
                    WALLPAPER_DIRS_FILE)


def read_conf(theme: str) -> dict:
    """Parse KEY="VALUE" pairs from a theme's conf.toml.

    Section-aware: only the top-level [Colors], [Wallpaper] and [Sounds]
    sections are read, so [Colors.Dark]/[Colors.Light] variants don't
    clobber the main palette (the old flat parse had exactly that bug).

    WALLPAPER and SOUNDS come back tilde-expanded, so callers can use them
    as real paths directly.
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
                if section not in ("", "Colors", "Wallpaper", "Sounds"):
                    continue
                m = re.match(r'^([A-Z0-9_]+)\s*=\s*"([^"]*)"', s)
                if m:
                    conf.setdefault(m.group(1), m.group(2))
    except OSError:
        pass
    for key in ("WALLPAPER", "SOUNDS"):
        if key in conf:
            conf[key] = os.path.expanduser(conf[key])
    return conf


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
    path = _contract_home(path)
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
    atomic_write(conf_path, "".join(out))


def _contract_home(path: str) -> str:
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path.startswith(home + "/") else path


def read_conf_favorites(theme: str) -> list:
    """Favorite wallpapers from the theme's conf.toml FAVORITES line
    (a TOML list of paths), tilde-expanded."""
    path = os.path.join(THEMES_DIR, theme, "conf.toml")
    try:
        with open(path) as f:
            for line in f:
                m = re.match(r"^\s*FAVORITES\s*=\s*\[(.*)\]", line)
                if m:
                    return [os.path.expanduser(p)
                            for p in re.findall(r'"([^"]*)"', m.group(1))]
    except OSError:
        pass
    return []


def write_conf_favorites(theme: str, favorites: list):
    """Rewrite the FAVORITES list in the theme's conf.toml (appended to the
    file — inside [Wallpaper] for the stock confs — when absent)."""
    conf_path = os.path.join(THEMES_DIR, theme, "conf.toml")
    entry = ("FAVORITES=["
             + ", ".join(f'"{_contract_home(p)}"' for p in favorites)
             + "]\n")
    try:
        with open(conf_path) as f:
            lines = f.readlines()
    except OSError:
        lines = ["# Hyprset theme configuration\n", "[Wallpaper]\n"]
    out, saw = [], False
    for ln in lines:
        if re.match(r"^\s*FAVORITES\s*=", ln):
            out.append(entry)
            saw = True
        else:
            out.append(ln)
    if not saw:
        out.append(entry)
    atomic_write(conf_path, "".join(out))


def read_wallpaper_dirs() -> list:
    """Directories the wallpaper picker scans: the user's saved list
    (one per line), or the ~/Pictures + ~/Videos Wallpapers defaults."""
    dirs = []
    try:
        with open(WALLPAPER_DIRS_FILE) as f:
            for line in f:
                s = line.strip()
                if s and not s.startswith("#"):
                    dirs.append(os.path.expanduser(s))
    except OSError:
        pass
    return dirs or list(DEFAULT_WALLPAPER_DIRS)


def write_wallpaper_dirs(dirs: list):
    with open(WALLPAPER_DIRS_FILE, "w") as f:
        f.write("# Directories scanned by the Wallpaper page\n")
        for d in dirs:
            f.write(f"{_contract_home(d)}\n")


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
    atomic_write(conf_path, "".join(out))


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


# ── Docking station profiles ─────────────────────────────────────────────────
# Written by the Displays page's "Docked Behavior" dialog.  Keyed by dock
# fingerprint — the sorted descriptions (make/model/serial) of the external
# monitors — so the same physical dock matches however DP-* gets numbered.

def read_docks() -> dict:
    return read_json(DOCKS_FILE, {})


def write_docks(docks: dict):
    write_json(DOCKS_FILE, docks)

# The global monitor layout (monitors.conf/monitors.json) lives in
# hyprset.monitorctl — display settings are no longer per-theme.
