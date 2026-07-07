"""Theme switching engine — the Python port of the old
scripts/switch-theme.sh, shared by the themes page, the IPC server and the
`hyprset theme switch` CLI.

Deliberately GTK-free: the CLI runs from keybinds and TTYs where importing
gi would be dead weight. Every step is best-effort except the theme
existing — a missing matugen or swaync degrades exactly like it did in the
shell script.
"""

import json
import os
import shutil
import subprocess
import time

from .confs import read_conf
from .paths import ACTIVE_FILE, DATA_DIR, HOME, THEMES_DIR


class SwitchError(Exception):
    pass


def _sh(cmd, env=None):
    """Run and capture; a missing binary degrades to returncode 127."""
    try:
        return subprocess.run(cmd, capture_output=True, text=True, env=env)
    except FileNotFoundError:
        return subprocess.CompletedProcess(cmd, 127, "",
                                           f"{cmd[0]}: not found")


def _spawn(cmd, env=None):
    """Launch detached (daemon-style: waybar, mpvpaper, swaync)."""
    try:
        subprocess.Popen(cmd, env=env, start_new_session=True,
                         stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
    except FileNotFoundError:
        pass


def hypr_env() -> dict:
    """Environment targeting the LIVE Hyprland instance.

    $HYPRLAND_INSTANCE_SIGNATURE in our environment can be stale, and the
    newest dir under $XDG_RUNTIME_DIR/hypr can be a crashed or nested
    instance's leftover — so probe candidates with `hyprctl version` until
    one answers. Falls back to the unmodified environment."""
    env = dict(os.environ)
    candidates = []
    if env.get("HYPRLAND_INSTANCE_SIGNATURE"):
        candidates.append(env["HYPRLAND_INSTANCE_SIGNATURE"])
    run = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    hyprdir = os.path.join(run, "hypr")
    try:
        dirs = sorted(
            (d for d in os.listdir(hyprdir)
             if os.path.isdir(os.path.join(hyprdir, d))),
            key=lambda d: os.path.getmtime(os.path.join(hyprdir, d)),
            reverse=True)
        candidates += [d for d in dirs if d not in candidates]
    except OSError:
        pass
    for sig in candidates:
        probe = {**env, "HYPRLAND_INSTANCE_SIGNATURE": sig}
        if _sh(["hyprctl", "version"], env=probe).returncode == 0:
            return probe
    return env


def _apply_wallpaper(tdir: str, conf: dict, env: dict):
    wallpaper = os.path.expanduser(conf.get("WALLPAPER", ""))
    if not wallpaper or not os.path.isfile(wallpaper):
        return
    _sh(["pkill", "-SIGTERM", "mpvpaper"])
    if conf.get("WP_TYPE") == "Animated":
        time.sleep(0.3)
        _spawn(["mpvpaper", "*", wallpaper, "--mpvpaper-opts=loop"], env)
    else:
        try:
            monitors = [m["name"] for m in json.loads(
                _sh(["hyprctl", "-j", "monitors"], env=env).stdout)]
        except (json.JSONDecodeError, KeyError, TypeError):
            monitors = []
        for mon in monitors:
            _sh(["hyprctl", "hyprpaper", "wallpaper",
                 f"{mon},{wallpaper}"], env=env)
    # Material You palette from the wallpaper; kitty live-reloads on SIGUSR1
    _sh(["matugen", "image", wallpaper, "--mode", "dark",
         "--prefer", "saturation", "--quiet"])
    _sh(["pkill", "-SIGUSR1", "kitty"])


def _apply_waybar(tdir: str, env: dict):
    src = os.path.join(tdir, "waybar")
    dst = os.path.join(HOME, ".config", "waybar")
    if os.path.isdir(src):
        os.makedirs(dst, exist_ok=True)
        for fn in ("style.css", "config.jsonc"):
            f = os.path.join(src, fn)
            if os.path.isfile(f):
                shutil.copy(f, os.path.join(dst, fn))
    _sh(["pkill", "-SIGTERM", "waybar"])
    time.sleep(0.3)
    _spawn(["waybar"], env)


def _apply_sounds(tdir: str, env: dict):
    """Repoint the stable .active-sounds symlink (used by play-sound.sh and
    the swaync notification-sound script) at this theme's sounds dir."""
    sounds = os.path.join(tdir, "sounds")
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
        _spawn([play, "switch"], env)


def _apply_swaync(tdir: str, env: dict):
    """Shared behavior config + per-theme CSS (and optional behavior
    override), then hot-reload or start swaync."""
    if shutil.which("swaync") is None:
        return
    dst = os.path.join(HOME, ".config", "swaync")
    os.makedirs(dst, exist_ok=True)
    shared = os.path.join(DATA_DIR, "config", "swaync", "config.json")
    if os.path.isfile(shared):
        shutil.copy(shared, os.path.join(dst, "config.json"))
    for fn in ("config.json", "style.css"):
        f = os.path.join(tdir, "swaync", fn)
        if os.path.isfile(f):
            shutil.copy(f, os.path.join(dst, fn))
    if _sh(["pgrep", "-x", "swaync"]).returncode == 0:
        _sh(["swaync-client", "--reload-config"], env=env)
        _sh(["swaync-client", "--reload-css"], env=env)
    else:
        _spawn(["swaync"], env)


def switch(theme: str, notify: bool = True):
    """Apply themes/<theme> to the session. Raises SwitchError only when
    the theme doesn't exist; individual apply steps are best-effort."""
    tdir = os.path.join(THEMES_DIR, theme)
    if not os.path.isdir(tdir):
        raise SwitchError(f"theme '{theme}' not found in {THEMES_DIR}")

    env = hypr_env()
    conf = read_conf(theme)

    _apply_wallpaper(tdir, conf, env)
    _apply_waybar(tdir, env)

    # Record the active theme, then reload: the Hyprland config picks up
    # the theme's hypr-conf.lua as part of the config load. A full reload
    # (not eval) drops the previous theme's binds and rules instead of
    # accumulating them.
    with open(ACTIVE_FILE, "w") as f:
        f.write(theme + "\n")
    if os.path.isfile(os.path.join(tdir, "hypr-conf.lua")):
        _sh(["hyprctl", "reload"], env=env)

    _apply_sounds(tdir, env)
    _apply_swaync(tdir, env)

    if notify:
        _sh(["notify-send", f"Theme: {theme}", "Applied successfully",
             "-t", "2000"], env=env)
