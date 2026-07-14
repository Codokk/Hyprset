"""First-run seeding: populate the user's data dir from the files the
package ships in /usr/share/hyprset.

Hyprset is meant to be installable on a blank Arch box and produce a
working desktop on first login, so `hyprset` (GUI or CLI — the login
exec-once runs `hyprset theme switch` before the GUI ever opens) makes
sure the basics exist before doing anything else:

  - on a box that already has a desktop (ml4w, end-4, hand-rolled …),
    the user's current waybar/swaync/wallpaper is captured as the
    "default" theme — their own setup stays active and is always one
    switch away
  - <data>/themes seeded from the shipped themes when the user has none
  - .active-theme pointing at a real theme (captured "default" wins
    over the shipped "hyprset" theme)
  - ~/.config/hypr/hyprland.conf seeded from the starter config, but only
    when the user has no Hyprland config at all (stock .conf or Lua)

Everything here is idempotent, GTK-free and best-effort: a read-only
/usr/share or a weird $HOME must never stop the app from launching.
"""

import os
import shutil

from .paths import (ACTIVE_FILE, CONFIG_HOME, DEFAULT_WALLPAPER_DIRS,
                    THEMES_DIR, list_themes)

# The repo's data/ first: it only exists for source checkouts, where it
# must win over a (possibly older) installed package's /usr/share.
_SHARE_CANDIDATES = (
    os.path.normpath(os.path.join(os.path.dirname(__file__),
                                  "..", "..", "data")),
    "/usr/share/hyprset",
    "/usr/local/share/hyprset",
)


def share_dir() -> str:
    """The shipped-data directory, or "" when not installed and not in a
    dev checkout."""
    for cand in _SHARE_CANDIDATES:
        if os.path.isdir(cand):
            return cand
    return ""


# What _capture_default snapshots: component dir → the files the theme
# switcher manages for it.
_CAPTURE = {
    "waybar": ("config.jsonc", "style.css"),
    "swaync": ("config.json", "style.css"),
}


def _current_wallpaper() -> str:
    """Best-effort: the wallpaper hyprpaper is configured to show."""
    path = ""
    try:
        with open(os.path.join(CONFIG_HOME, "hypr",
                               "hyprpaper.conf")) as f:
            for line in f:
                s = line.strip()
                if s.startswith("wallpaper") and "=" in s:
                    path = s.split("=", 1)[1].rsplit(",", 1)[-1].strip()
    except OSError:
        return ""
    path = os.path.expanduser(path)
    return path if os.path.isfile(path) else ""


def _capture_default():
    """First contact on a box that already has a desktop (ml4w, end-4,
    hand-rolled …): snapshot the user's waybar/swaync — and the
    wallpaper, when hyprpaper knows it — into a theme named "default".
    Their own setup is the theme they start on, and switching to
    anything else is always reversible by switching back."""
    tdir = os.path.join(THEMES_DIR, "default")
    captured = False
    for comp, files in _CAPTURE.items():
        for fn in files:
            f = os.path.join(CONFIG_HOME, comp, fn)
            if os.path.isfile(f):
                os.makedirs(os.path.join(tdir, comp), exist_ok=True)
                shutil.copy2(f, os.path.join(tdir, comp, fn))
                captured = True
    if not captured:
        return
    with open(os.path.join(tdir, "conf.toml"), "w") as f:
        f.write('# "Default" — this system\'s setup as it was before '
                "Hyprset,\n# captured on first run. Switching back to it "
                "restores that look.\n"
                "[Colors]\n"
                'PRI="1A1B26"\nSEC="24283B"\nACC="7AA2F7"\n'
                'ACC2="BB9AF7"\nTXT="C0CAF5"\nTXT2="9AA5CE"\n'
                "\n[Wallpaper]\n"
                'WP_TYPE="Static"\n'
                f'WALLPAPER="{_current_wallpaper()}"\n')


def _seed_themes(share: str):
    src = os.path.join(share, "themes")
    if not os.path.isdir(src):
        return
    os.makedirs(THEMES_DIR, exist_ok=True)
    for name in sorted(os.listdir(src)):
        tdir = os.path.join(src, name)
        dst = os.path.join(THEMES_DIR, name)
        # Never overwrite a theme that already exists — most importantly
        # the captured "default" holding the user's own setup.
        if os.path.isdir(tdir) and not os.path.exists(dst):
            shutil.copytree(tdir, dst)


def _seed_wallpapers(share: str):
    """Copy shipped wallpapers into the picker's default directory. Only
    runs on the invocation that seeded the themes, so a user who deletes
    one doesn't get it resurrected forever."""
    src = os.path.join(share, "wallpapers")
    if not os.path.isdir(src):
        return
    dst = DEFAULT_WALLPAPER_DIRS[0]
    os.makedirs(dst, exist_ok=True)
    for name in os.listdir(src):
        target = os.path.join(dst, name)
        if not os.path.exists(target):
            shutil.copy(os.path.join(src, name), target)


def _seed_active():
    themes = list_themes()
    if not themes:
        return
    try:
        with open(ACTIVE_FILE) as f:
            if f.read().strip() in themes:
                return
    except OSError:
        pass
    # Captured "default" (the user's own setup) wins over the shipped
    # "hyprset" theme, so first contact never changes how the box looks.
    for name in ("default", "hyprset"):
        if name in themes:
            break
    else:
        name = themes[0]
    os.makedirs(os.path.dirname(ACTIVE_FILE), exist_ok=True)
    with open(ACTIVE_FILE, "w") as f:
        f.write(name + "\n")


def _seed_hyprland_conf(share: str):
    """Give a compositor with no config at all the starter hyprland.conf.
    A Lua-config setup (hyprland.lua) counts as configured — never touch
    it."""
    starter = os.path.join(share, "hypr", "hyprland.conf")
    hypr_dir = os.path.join(CONFIG_HOME, "hypr")
    if not os.path.isfile(starter):
        return
    for existing in ("hyprland.conf", "hyprland.lua"):
        if os.path.exists(os.path.join(hypr_dir, existing)):
            return
    os.makedirs(hypr_dir, exist_ok=True)
    shutil.copy(starter, os.path.join(hypr_dir, "hyprland.conf"))


def ensure_seeded():
    """Run every seeding step; called from the CLI entry point on every
    invocation (each step no-ops fast once its target exists)."""
    share = share_dir()
    if not share:
        return
    try:
        if not list_themes():
            _capture_default()
            _seed_themes(share)
            _seed_wallpapers(share)
        _seed_active()
        _seed_hyprland_conf(share)
    except OSError:
        pass
