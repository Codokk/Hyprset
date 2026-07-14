"""Theme switching engine — the Python port of the old
scripts/switch-theme.sh, shared by the themes page, the IPC server and the
`hyprset theme switch` CLI.

Deliberately GTK-free: the CLI runs from keybinds and TTYs where importing
gi would be dead weight. Every step is best-effort except the theme
existing — a missing matugen or swaync degrades exactly like it did in the
shell script.
"""

import os
import shutil
import time

from .confs import read_conf
from .monitorctl import restore as restore_monitors
from .paths import ACTIVE_FILE, DATA_DIR, HOME, THEMES_DIR, list_themes
from .shell import apply_wallpaper, backup_once, hypr_env, sh, spawn


class SwitchError(Exception):
    pass


def _apply_wallpaper(conf: dict, env: dict):
    wallpaper = conf.get("WALLPAPER", "")
    if wallpaper and os.path.isfile(wallpaper):
        apply_wallpaper(wallpaper, conf.get("WP_TYPE") == "Animated", env)


def _apply_waybar(tdir: str, env: dict):
    src = os.path.join(tdir, "waybar")
    dst = os.path.join(HOME, ".config", "waybar")
    if os.path.isdir(src):
        os.makedirs(dst, exist_ok=True)
        for fn in ("style.css", "config.jsonc"):
            f = os.path.join(src, fn)
            if os.path.isfile(f):
                backup_once(os.path.join(dst, fn))
                shutil.copy(f, os.path.join(dst, fn))
    sh(["pkill", "-SIGTERM", "waybar"])
    time.sleep(0.3)
    spawn(["waybar"], env)


def _apply_sounds(conf: dict, env: dict):
    """Repoint the stable .active-sounds symlink (used by play-sound.sh and
    the swaync notification-sound script) at this theme's sounds dir —
    conf.toml SOUNDS (themes keep their sounds under ~/Music/Sounds)."""
    sounds = conf.get("SOUNDS", "")
    link = os.path.join(DATA_DIR, ".active-sounds")
    tmp = link + ".tmp"
    try:
        if os.path.isdir(sounds):
            if os.path.lexists(tmp):
                os.remove(tmp)
            os.symlink(sounds, tmp)
            os.replace(tmp, link)
        elif os.path.islink(link):
            os.remove(link)
    except OSError:
        pass
    play = os.path.join(DATA_DIR, "scripts", "play-sound.sh")
    if os.access(play, os.X_OK):
        spawn([play, "switch"], env)


def _apply_swaync(tdir: str, env: dict):
    """Shared behavior config + per-theme CSS (and optional behavior
    override), then hot-reload or start swaync."""
    if shutil.which("swaync") is None:
        return
    dst = os.path.join(HOME, ".config", "swaync")
    os.makedirs(dst, exist_ok=True)
    shared = os.path.join(DATA_DIR, "config", "swaync", "config.json")
    if os.path.isfile(shared):
        backup_once(os.path.join(dst, "config.json"))
        shutil.copy(shared, os.path.join(dst, "config.json"))
    for fn in ("config.json", "style.css"):
        f = os.path.join(tdir, "swaync", fn)
        if os.path.isfile(f):
            backup_once(os.path.join(dst, fn))
            shutil.copy(f, os.path.join(dst, fn))
    if sh(["pgrep", "-x", "swaync"]).returncode == 0:
        sh(["swaync-client", "--reload-config"], env=env)
        sh(["swaync-client", "--reload-css"], env=env)
    else:
        spawn(["swaync"], env)


def switch(theme: str, notify: bool = True):
    """Apply themes/<theme> to the session. Raises SwitchError only when
    the theme doesn't exist; individual apply steps are best-effort."""
    # Membership in list_themes() (not just isdir) so names arriving over
    # the IPC socket can't smuggle path segments like "../..".
    if theme not in list_themes():
        raise SwitchError(f"theme '{theme}' not found in {THEMES_DIR}")
    tdir = os.path.join(THEMES_DIR, theme)

    env = hypr_env()
    conf = read_conf(theme)

    _apply_wallpaper(conf, env)
    _apply_waybar(tdir, env)

    # Record the active theme, then reload: the Hyprland config picks up
    # the theme's hypr-conf.lua as part of the config load. A full reload
    # (not eval) drops the previous theme's binds and rules instead of
    # accumulating them.
    with open(ACTIVE_FILE, "w") as f:
        f.write(theme + "\n")
    if os.path.isfile(os.path.join(tdir, "hypr-conf.lua")):
        sh(["hyprctl", "reload"], env=env)
        # The reload re-ran the base config's monitor rules, clobbering
        # anything applied live — put the user's saved global layout (and
        # the dock profile, if docked) back. Display settings are global,
        # themes must not change them.
        restore_monitors(env)

    _apply_sounds(conf, env)
    _apply_swaync(tdir, env)

    if notify:
        sh(["notify-send", f"Theme: {theme}", "Applied successfully",
            "-t", "2000"], env=env)
