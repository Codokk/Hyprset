"""GTK-free process helpers, shared by the GUI side (system.py) and the
theme switcher / CLI (switcher.py), which must never import gi.

Also owns the wallpaper pipeline both sides used to duplicate: kill
mpvpaper, hand the file to mpvpaper (animated) or hyprpaper (static),
then regenerate the matugen palette and poke kitty. Blocking — call it
from a worker thread on the GTK side.
"""

import json
import os
import shutil
import subprocess
import time


def backup_once(path: str):
    """Keep the original as <path>.pre-hyprset before Hyprset first
    overwrites a config file it didn't create — exactly once, so a box
    with existing dotfiles (ml4w, end-4, …) can always get back to where
    it was. Later overwrites see the backup and leave it alone."""
    backup = path + ".pre-hyprset"
    if os.path.isfile(path) and not os.path.exists(backup):
        try:
            shutil.copy2(path, backup)
        except OSError:
            pass


def atomic_write(path: str, text: str):
    """Write via temp file + rename so a crash mid-write can never leave
    a truncated file behind. Creates parent directories as needed."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.tmp{os.getpid()}"
    with open(tmp, "w") as f:
        f.write(text)
    os.replace(tmp, path)


def read_json(path: str, default):
    """Parse a JSON state file; missing, malformed or wrong-shaped files
    read as `default` (a bad edit must never break a page — or login)."""
    try:
        with open(path) as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return default
    if default is not None and not isinstance(data, type(default)):
        return default
    return data


def write_json(path: str, data):
    """Crash-safe JSON state write — every state file goes through here."""
    atomic_write(path, json.dumps(data, indent=2) + "\n")


class Raw(str):
    """A pre-formatted Lua snippet; lua_value passes it through unquoted."""


def lua_value(v) -> str:
    if isinstance(v, Raw):
        return str(v)
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return f"{v:g}" if isinstance(v, float) else str(v)
    return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'


def sh(cmd: list, **kw):
    """Run a command; a missing binary degrades to a returncode-127 result
    instead of raising, so callers stay usable on minimal installs (no
    bluez, no pactl, ...). Pass timeout= for tools that can wedge on a
    lock or a hidden prompt (hyprpm) — expiry degrades to returncode 124
    the same way."""
    try:
        return subprocess.run(cmd, capture_output=True, text=True, **kw)
    except FileNotFoundError:
        return subprocess.CompletedProcess(cmd, 127, "",
                                           f"{cmd[0]}: not found")
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "",
                                           f"{cmd[0]}: timed out")


def fmt_size(n: float) -> str:
    """Human-readable byte count: 512 B, 3.4 MB, 1.2 GB."""
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024


def err_text(r, fallback="failed") -> str:
    """One toast-sized line from a failed command result: stderr, else
    stdout, else `fallback`. Tolerates None (run_async delivers None
    when work() raised)."""
    if r is None:
        return fallback
    return (r.stderr or r.stdout or fallback).strip()[:180]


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


def _write_hyprpaper_conf(path: str):
    """Persist the wallpaper in hyprpaper.conf so a restarting hyprpaper
    (next login, crash) comes back showing it before any IPC runs."""
    config_home = os.environ.get("XDG_CONFIG_HOME") or os.path.join(
        os.path.expanduser("~"), ".config")
    conf = os.path.join(config_home, "hypr", "hyprpaper.conf")
    backup_once(conf)
    atomic_write(conf,
                 "# Managed by Hyprset — rewritten on every wallpaper "
                 "change.\n"
                 "splash = false\n"
                 f"preload = {path}\n"
                 f"wallpaper = , {path}\n")


def _ensure_hyprpaper(env: dict) -> bool:
    """hyprpaper up and its IPC answering — start it when missing (a
    fresh box, a crashed daemon) and ride out the startup race at login,
    where the theme switch runs in parallel with the autostarts."""
    if sh(["pgrep", "-x", "hyprpaper"]).returncode != 0:
        if shutil.which("hyprpaper") is None:
            return False
        spawn(["hyprpaper"], env)
    for _ in range(25):
        if sh(["hyprctl", "hyprpaper", "listactive"],
              env=env).returncode == 0:
            return True
        time.sleep(0.2)
    return False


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
    _write_hyprpaper_conf(path)
    if _ensure_hyprpaper(env):
        try:
            monitors = [m["name"] for m in json.loads(
                sh(["hyprctl", "-j", "monitors"], env=env).stdout)]
        except (json.JSONDecodeError, KeyError, TypeError):
            monitors = []
        for mon in monitors:
            sh(["hyprctl", "hyprpaper", "wallpaper", f"{mon},{path}"],
               env=env)
    # Material You palette from the wallpaper (matugen can't sample video,
    # so animated wallpapers skip this); kitty live-reloads on SIGUSR1.
    sh(["matugen", "image", path, "--mode", "dark",
        "--prefer", "saturation", "--quiet"])
    sh(["pkill", "-SIGUSR1", "kitty"])
