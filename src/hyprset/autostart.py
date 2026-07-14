"""Login autostart list — the compositor-agnostic half.

Entries live in <data>/autostart.json and are launched by
`hyprset autostart run`, which any Hyprland config (classic conf or the
Lua fork) can call from a single exec-once line. That keeps the list
itself editable from the GUI without Hyprset ever rewriting compositor
config.

GTK-free: the CLI runs this at login before any GUI exists.
"""


from .paths import AUTOSTART_FILE
from .shell import hypr_env, read_json, spawn, write_json


def read_entries() -> list:
    """[{"command": str, "enabled": bool}] — malformed files read as
    empty so a bad edit can't break login."""
    entries = []
    for e in read_json(AUTOSTART_FILE, []):
        if isinstance(e, dict) and e.get("command"):
            entries.append({"command": str(e["command"]),
                            "enabled": bool(e.get("enabled", True))})
    return entries


def write_entries(entries: list):
    write_json(AUTOSTART_FILE, entries)


def run_all() -> int:
    """Spawn every enabled entry detached, through the shell so entries
    can use arguments and env vars. Returns the number launched."""
    env = hypr_env()
    count = 0
    for e in read_entries():
        if e["enabled"]:
            spawn(["sh", "-c", e["command"]], env)
            count += 1
    return count
