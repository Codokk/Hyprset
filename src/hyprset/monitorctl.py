"""Monitor configuration engine — GTK-free, shared by the Displays page,
the theme switcher and the `hyprset dock watch` daemon.

Display settings are global (not per-theme): "Persist" on the Displays
page snapshots every monitor into <data>/monitors.json (full state, for
hl.monitor eval on the Lua fork) and <data>/monitors.conf (plain monitor
keywords, sourceable from a classic hyprland.conf). Theme switches reload
the compositor config, so the switcher calls restore() afterwards to put
the saved layout back.

Docking station profiles stay separate (docks.json, keyed by the sorted
descriptions of the attached external monitors) and win over the global
layout whenever their dock is plugged in — watch() listens on Hyprland's
event socket and auto-applies them on hotplug.
"""

import json
import os
import socket
import time

from .confs import read_docks
from .paths import CONFIG_HOME, MONITORS_FILE, MONITORS_JSON
from .shell import (atomic_write, hypr_env, lua_value, read_json,
                    sh, spawn, write_json)

_INTERNAL_PREFIXES = ("eDP", "LVDS", "DSI")

HYPRLAND_CONF = os.path.join(CONFIG_HOME, "hypr", "hyprland.conf")
SOURCE_LINE = "source = ~/.config/hypr/hyprset/monitors.conf"

# Monitor state fields a snapshot keeps; dock profiles apply them with a
# desc: output address so the layout is exact across DP-* renumbering.
PROFILE_KEYS = ("name", "description", "width", "height", "refreshRate",
                "x", "y", "scale", "transform", "vrr", "disabled",
                "mirrorOf", "bitdepth", "cm", "sdrbrightness",
                "sdrsaturation")


def is_internal(name: str) -> bool:
    return name.startswith(_INTERNAL_PREFIXES)


def profile_state(st: dict) -> dict:
    return {k: st[k] for k in PROFILE_KEYS if k in st}


def dock_fingerprint(states: dict) -> str:
    """Stable id for the attached dock: sorted descriptions
    (make/model/serial) of the external monitors — port-independent, so
    the profile matches the exact same physical setup every time."""
    descs = sorted(s.get("description") or s["name"]
                   for n, s in states.items() if not is_internal(n))
    return "||".join(descs)


# ── building & applying monitor config ───────────────────────────────────────

def mon_keyword(st: dict, output=None) -> str:
    """Build the hyprctl monitor keyword payload from a state dict.
    `output` overrides the selector (e.g. a desc: address)."""
    out = output or st["name"]
    if st.get("disabled"):
        return f"{out},disable"
    res = f"{st['width']}x{st['height']}"
    rate = st.get("refreshRate", 60.0)
    x, y = int(st.get("x", 0)), int(st.get("y", 0))
    scale = st.get("scale", 1.0)
    kw = f"{out},{res}@{rate:.2f},{x}x{y},{scale:g}"
    mirror = st.get("mirrorOf", "none")
    if mirror and mirror != "none":
        kw += f",mirror,{mirror}"
    if int(st.get("bitdepth", 8)) == 10:
        kw += ",bitdepth,10"
    cm = st.get("cm", "srgb")
    if cm and cm != "srgb":
        kw += f",cm,{cm}"
    if float(st.get("sdrbrightness", 1.0)) != 1.0:
        kw += f",sdrbrightness,{st['sdrbrightness']:g}"
    if float(st.get("sdrsaturation", 1.0)) != 1.0:
        kw += f",sdrsaturation,{st['sdrsaturation']:g}"
    t = int(st.get("transform", 0))
    if t:
        kw += f",transform,{t}"
    if st.get("vrr"):
        kw += ",vrr,1"
    return kw


def mon_lua(st: dict, output=None) -> str:
    """Build an hl.monitor({...}) call for Lua-config Hyprland.  Every
    field is set explicitly: unlike the keyword (which replaces the whole
    rule), eval merges onto the live monitor, so an omitted field would
    keep its previous value instead of resetting to the default."""
    out = lua_value(str(output or st["name"]))
    if st.get("disabled"):
        return f"hl.monitor({{ output = {out}, disabled = true }})"
    fields = [
        f"output = {out}",
        f'mode = "{st["width"]}x{st["height"]}'
        f'@{st.get("refreshRate", 60.0):.2f}"',
        f'position = "{int(st.get("x", 0))}x{int(st.get("y", 0))}"',
        f'scale = {st.get("scale", 1.0):g}',
        f'transform = {int(st.get("transform", 0))}',
        f'bitdepth = {int(st.get("bitdepth", 8))}',
        f'cm = {lua_value(str(st.get("cm", "srgb") or "srgb"))}',
        f'sdrbrightness = {float(st.get("sdrbrightness", 1.0)):g}',
        f'sdrsaturation = {float(st.get("sdrsaturation", 1.0)):g}',
        f'vrr = {1 if st.get("vrr") else 0}',
        f'mirror = {lua_value(str(st.get("mirrorOf", "none") or "none"))}',
        "disabled = false",
    ]
    return "hl.monitor({ " + ", ".join(fields) + " })"


_use_eval = None  # None until the first apply detects the config parser


def apply_monitor(st: dict, output=None, env=None) -> str:
    """Apply one monitor state to the running session; returns an error
    string or "".  Legacy installs take the monitor keyword; Lua-config
    Hyprland rejects keywords, so those go through hl.monitor eval
    (detected once on the first apply)."""
    global _use_eval
    if _use_eval is None:
        r = sh(["hyprctl", "keyword", "monitor", mon_keyword(st, output)],
               env=env)
        resp = (r.stdout or r.stderr or "").strip()
        if "non-legacy" not in resp:
            _use_eval = False
            return "" if resp in ("", "ok") else f"{st['name']}: {resp}"
        _use_eval = True
    if _use_eval:
        r = sh(["hyprctl", "eval", "--", mon_lua(st, output)], env=env)
    else:
        r = sh(["hyprctl", "keyword", "monitor", mon_keyword(st, output)],
               env=env)
    resp = (r.stdout or r.stderr or "").strip()
    return "" if resp in ("", "ok") else f"{st['name']}: {resp}"


# ── global persisted layout ──────────────────────────────────────────────────

def save_monitors(states: dict):
    """Persist every monitor's state globally: full snapshots to
    monitors.json plus keyword lines to monitors.conf for classic-parser
    boots."""
    snaps = {name: profile_state(st) for name, st in states.items()}
    write_json(MONITORS_JSON, snaps)

    atomic_write(MONITORS_FILE,
                 "# Monitor configuration written by Hyprset (global — "
                 "applies to every theme)\n"
                 + "".join(f"monitor={mon_keyword(st)}\n"
                           for st in states.values()))


def load_monitors() -> dict:
    return read_json(MONITORS_JSON, {})


def ensure_sourced():
    """Make a classic hyprland.conf source monitors.conf so the layout
    also holds across compositor restarts. No-op without hyprland.conf
    (the Lua fork gets the layout re-applied by restore() instead)."""
    if not os.path.isfile(HYPRLAND_CONF):
        return
    try:
        with open(HYPRLAND_CONF) as f:
            if SOURCE_LINE in f.read():
                return
        with open(HYPRLAND_CONF, "a") as f:
            f.write(f"\n# Monitor layout managed by Hyprset\n"
                    f"{SOURCE_LINE}\n")
    except OSError:
        pass


def current_states(env=None) -> dict:
    try:
        mons = json.loads(sh(["hyprctl", "-j", "monitors", "all"],
                             env=env).stdout)
        return {m["name"]: m for m in mons}
    except (ValueError, KeyError, TypeError):
        return {}


def apply_dock_profile(prof: dict, env=None):
    """The daemon-side subset of a dock profile: monitors, night-light
    temperature and the custom command (the GUI adds its own UI sync on
    top when it applies one)."""
    for out, snap in prof.get("monitors", {}).items():
        apply_monitor(snap, output=out, env=env)
    nl = prof.get("nightlight")
    if nl:
        if sh(["pgrep", "-x", "hyprsunset"]).returncode != 0:
            spawn(["hyprsunset"], env)
            time.sleep(0.5)
        sh(["hyprctl", "hyprsunset", "temperature", str(int(nl))], env=env)
    cmd = (prof.get("command") or "").strip()
    if cmd:
        spawn(["sh", "-c", cmd], env)


def restore(env=None) -> str:
    """Bring the session back to the saved state: the global layout for
    monitors no dock profile covers, then the matching auto-apply dock
    profile. Docked monitors skip the global pass entirely — bouncing
    them through the undocked layout first made every theme switch
    visibly reset the monitors before the dock settings landed. Returns
    the fingerprint of the dock profile applied, if any."""
    if env is None:
        env = hypr_env()
    fp = dock_fingerprint(current_states(env))
    prof = read_docks().get(fp) if fp else None
    if not (prof and prof.get("autoapply")):
        prof, fp = None, ""
    covered = {snap.get("description") or snap.get("name")
               for snap in (prof.get("monitors", {}) if prof
                            else {}).values()}
    for st in load_monitors().values():
        if (st.get("description") or st.get("name")) not in covered:
            apply_monitor(st, env=env)
    if prof:
        apply_dock_profile(prof, env)
    return fp


# ── hotplug watcher (hyprset dock watch) ─────────────────────────────────────

def _socket2_path(env: dict) -> str:
    run = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    sig = env.get("HYPRLAND_INSTANCE_SIGNATURE", "")
    return os.path.join(run, "hypr", sig, ".socket2.sock")


def watch():
    """Blocking loop: restore the saved layout once, then auto-apply dock
    profiles as monitors come and go. Exits when Hyprland does."""
    env = hypr_env()
    applied = restore(env)

    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.connect(_socket2_path(env))
    except OSError as e:
        return f"error: cannot reach Hyprland event socket ({e})"

    buf = b""
    while True:
        try:
            chunk = sock.recv(4096)
        except OSError:
            return ""
        if not chunk:
            return ""  # compositor went away
        buf += chunk
        lines, _, buf = buf.rpartition(b"\n")
        if not any(ln.split(b">>")[0] in (b"monitoradded",
                                          b"monitorremoved")
                   for ln in lines.split(b"\n")):
            continue
        # Let the burst settle (docks bring up ports one by one), then
        # drain whatever queued while we slept.
        time.sleep(1.5)
        sock.setblocking(False)
        try:
            while sock.recv(4096):
                pass
        except OSError:
            pass
        sock.setblocking(True)

        fp = dock_fingerprint(current_states(env))
        if not fp:
            applied = ""
            continue
        if fp == applied:
            continue
        prof = read_docks().get(fp)
        if prof and prof.get("autoapply"):
            apply_dock_profile(prof, env)
            applied = fp
            sh(["notify-send", "Hyprset",
                f"Docked — applied profile ‘{prof.get('name', 'dock')}’",
                "-t", "2500"], env=env)
