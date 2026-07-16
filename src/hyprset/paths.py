"""Filesystem locations and shared constants.

Defaults live under ~/.config/hypr/hyprset (data) and ~/.cache/hyprset
(cache), honoring XDG_CONFIG_HOME/XDG_CACHE_HOME. Every location can be
overridden in ~/.config/hypr/hyprset.toml:

    [paths]
    data = "~/.config/hypr/hyprset"   # root: themes/, .active-theme,
                                      # defaults.conf, docks.json, ...
    # Per-item overrides (each defaults to a path under `data`):
    # themes = "..."   active_theme = "..."   defaults = "..."
    # docks = "..."    extensions = "..."
    # cache = "~/.cache/hyprset/thumbs"

Overriding only `data` relocates the whole tree — file names inside it
stay the same, so pointing it at an existing directory just works.
"""

import os
import sys
import tomllib

HOME = os.path.expanduser("~")
CONFIG_HOME = os.environ.get("XDG_CONFIG_HOME") or os.path.join(HOME,
                                                                ".config")
CACHE_HOME = os.environ.get("XDG_CACHE_HOME") or os.path.join(HOME, ".cache")
CONFIG_FILE = os.path.join(CONFIG_HOME, "hypr", "hyprset.toml")


def _load_paths() -> dict:
    try:
        with open(CONFIG_FILE, "rb") as f:
            paths = tomllib.load(f).get("paths", {})
        return paths if isinstance(paths, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, tomllib.TOMLDecodeError) as e:
        print(f"hyprset: ignoring unreadable {CONFIG_FILE}: {e}",
              file=sys.stderr)
        return {}


_overrides = _load_paths()


def _path(key: str, default: str) -> str:
    value = _overrides.get(key)
    if isinstance(value, str) and value:
        return os.path.expanduser(value)
    return default


DATA_DIR = _path("data", os.path.join(CONFIG_HOME, "hypr", "hyprset"))
THEMES_DIR = _path("themes", os.path.join(DATA_DIR, "themes"))
ACTIVE_FILE = _path("active_theme", os.path.join(DATA_DIR, ".active-theme"))
DEFAULTS_FILE = _path("defaults", os.path.join(DATA_DIR, "defaults.conf"))
DOCKS_FILE = _path("docks", os.path.join(DATA_DIR, "docks.json"))
EXTENSIONS_FILE = _path("extensions",
                        os.path.join(DATA_DIR, "extensions.conf"))
AUTOSTART_FILE = _path("autostart", os.path.join(DATA_DIR, "autostart.json"))
# One-shot stamp: firstboot onboarding writes it; the next
# `hyprset autostart run` opens the settings app once and removes it.
LAUNCH_ONCE_FILE = os.path.join(DATA_DIR, ".launch-once")
# Global monitor layout (bug fix: display settings used to be per-theme).
# The .conf is hyprland-sourceable keywords; the .json keeps the full state
# snapshots so the layout can be re-applied through hl.monitor eval too.
MONITORS_FILE = _path("monitors", os.path.join(DATA_DIR, "monitors.conf"))
MONITORS_JSON = _path("monitors_json",
                      os.path.join(DATA_DIR, "monitors.json"))
THUMB_CACHE = _path("cache", os.path.join(CACHE_HOME, "hyprset", "thumbs"))

# Wallpapers live outside the themes tree; the picker scans these unless the
# user saved their own list (wallpaper-dirs.conf, one directory per line).
WALLPAPER_DIRS_FILE = _path("wallpaper_dirs",
                            os.path.join(DATA_DIR, "wallpaper-dirs.conf"))
DEFAULT_WALLPAPER_DIRS = (os.path.join(HOME, "Pictures", "Wallpapers"),
                          os.path.join(HOME, "Videos", "Wallpapers"))

IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp", ".bmp")
VIDEO_EXT = (".mp4", ".webm", ".mkv", ".gif")

# Display order + subtitle flavor; anything on disk but not listed still shows.
KNOWN = {
    "default":   "Your original setup",
    "hyprset":   "Hyprset",
    "windows":   "Windows 11",
    "macos":     "macOS",
    "gnome":     "GNOME",
    "kde":       "KDE Plasma",
    "valorant":  "VALORANT",
    "warhammer": "Warhammer 40,000",
    "zelda":     "The Legend of Zelda",
}

PALETTE_KEYS = ("PRI", "SEC", "ACC", "ACC2", "TXT")


def list_themes() -> list:
    try:
        return sorted(t for t in os.listdir(THEMES_DIR)
                      if os.path.isdir(os.path.join(THEMES_DIR, t)))
    except OSError:
        return []


def ordered_themes() -> list:
    """KNOWN order first, then any extra themes alphabetically."""
    on_disk = set(list_themes())
    ordered = [t for t in KNOWN if t in on_disk]
    ordered += sorted(on_disk - set(KNOWN))
    return ordered
