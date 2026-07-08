"""GTK-free process helpers, shared by the GUI side (system.py) and the
theme switcher / CLI (switcher.py), which must never import gi.

Also owns the wallpaper pipeline both sides used to duplicate: kill
mpvpaper, hand the file to mpvpaper (animated) or hyprpaper (static),
then regenerate the matugen palette and poke kitty. Blocking — call it
from a worker thread on the GTK side.
"""

import json
import os
import subprocess
import time


def sh(cmd: list, **kw):
    """Run a command; a missing binary degrades to a returncode-127 result
    instead of raising, so callers stay usable on minimal installs (no
    bluez, no pactl, ...)."""
    try:
        return subprocess.run(cmd, capture_output=True, text=True, **kw)
    except FileNotFoundError:
        return subprocess.CompletedProcess(cmd, 127, "",
                                           f"{cmd[0]}: not found")


def spawn(cmd: list, env=None):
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
        if sh(["hyprctl", "version"], env=probe).returncode == 0:
            return probe
    return env


def apply_wallpaper(path: str, animated: bool, env=None):
    """Apply one wallpaper to the running session. Blocking (mpvpaper
    needs a beat after the pkill; matugen takes around a second)."""
    if env is None:
        env = hypr_env()
    sh(["pkill", "-SIGTERM", "mpvpaper"])
    if animated:
        time.sleep(0.3)
        spawn(["mpvpaper", "*", path, "--mpvpaper-opts=loop"], env)
        return
    try:
        monitors = [m["name"] for m in json.loads(
            sh(["hyprctl", "-j", "monitors"], env=env).stdout)]
    except (json.JSONDecodeError, KeyError, TypeError):
        monitors = []
    for mon in monitors:
        sh(["hyprctl", "hyprpaper", "wallpaper", f"{mon},{path}"], env=env)
    # Material You palette from the wallpaper (matugen can't sample video,
    # so animated wallpapers skip this); kitty live-reloads on SIGUSR1.
    sh(["matugen", "image", path, "--mode", "dark",
        "--prefer", "saturation", "--quiet"])
    sh(["pkill", "-SIGUSR1", "kitty"])
