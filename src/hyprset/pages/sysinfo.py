"""System Info page: read-only hardware and software details."""

import json
import os
import platform
import re
import shutil

from gi.repository import Adw, Gtk

from ..system import sh


# ── Probes ───────────────────────────────────────────────────────────────────

def _dmi(name: str) -> str:
    try:
        return open(f"/sys/devices/virtual/dmi/id/{name}").read().strip()
    except OSError:
        return ""


def _model() -> str:
    return " ".join(p for p in (_dmi("sys_vendor"), _dmi("product_name"))
                    if p)


def _cpu() -> str:
    model = ""
    try:
        for line in open("/proc/cpuinfo"):
            if line.startswith("model name"):
                model = line.split(":", 1)[1].strip()
                break
    except OSError:
        pass
    cores = os.cpu_count()
    if model and cores:
        return f"{model} × {cores}"
    return model


def _gpus() -> list:
    gpus = []
    for line in sh(["lspci"]).stdout.splitlines():
        if re.search(r"VGA|3D controller|Display controller", line):
            gpus.append(line.split(": ", 1)[-1])
    return gpus


def _memory() -> str:
    try:
        for line in open("/proc/meminfo"):
            if line.startswith("MemTotal:"):
                return f"{int(line.split()[1]) / 1048576:.1f} GiB"
    except (OSError, ValueError, IndexError):
        pass
    return ""


def _disk() -> str:
    try:
        u = shutil.disk_usage("/")
    except OSError:
        return ""
    return f"{u.free / 1024**3:.0f} GiB free of {u.total / 1024**3:.0f} GiB"


def _os_name() -> str:
    try:
        for line in open("/etc/os-release"):
            if line.startswith("PRETTY_NAME="):
                return line.split("=", 1)[1].strip().strip('"')
    except OSError:
        pass
    return ""


def _hyprland() -> str:
    try:
        tag = json.loads(sh(["hyprctl", "-j", "version"]).stdout).get("tag")
        if tag:
            return tag.lstrip("v")
    except json.JSONDecodeError:
        pass
    lines = sh(["hyprctl", "version"]).stdout.strip().splitlines()
    return lines[0] if lines else ""


def _uptime() -> str:
    try:
        secs = int(float(open("/proc/uptime").read().split()[0]))
    except (OSError, ValueError, IndexError):
        return ""
    d, rem = divmod(secs, 86400)
    h, rem = divmod(rem, 3600)
    if d:
        return f"{d} d {h} h {rem // 60} min"
    if h:
        return f"{h} h {rem // 60} min"
    return f"{rem // 60} min"


# ── Page ─────────────────────────────────────────────────────────────────────

class SystemInfoPage(Adw.PreferencesPage):
    def __init__(self, win):
        super().__init__()
        self.win = win

        hw = [("Hardware model", _model()),
              ("Processor", _cpu())]
        hw += [("Graphics", gpu) for gpu in _gpus()]
        hw += [("Memory", _memory()),
               ("Storage (/)", _disk())]

        sw = [("Operating system", _os_name()),
              ("Kernel", os.uname().release),
              ("Hyprland", _hyprland()),
              ("Desktop", os.environ.get("XDG_CURRENT_DESKTOP", "")),
              ("Session type", os.environ.get("XDG_SESSION_TYPE", "")),
              ("GTK", f"{Gtk.get_major_version()}.{Gtk.get_minor_version()}"
                      f".{Gtk.get_micro_version()}"),
              ("libadwaita", f"{Adw.get_major_version()}"
                             f".{Adw.get_minor_version()}"
                             f".{Adw.get_micro_version()}"),
              ("Python", platform.python_version()),
              ("Uptime", _uptime())]

        # Probes that came back empty (minimal install, no lspci, ...) are
        # dropped rather than shown as blank rows.
        self.sections = [("Hardware", [p for p in hw if p[1]]),
                         ("Software", [p for p in sw if p[1]])]

        for title, pairs in self.sections:
            group = Adw.PreferencesGroup(title=title)
            for name, value in pairs:
                row = Adw.ActionRow(title=name, subtitle=value)
                row.add_css_class("property")
                row.set_subtitle_selectable(True)
                group.add(row)
            self.add(group)

        copy_group = Adw.PreferencesGroup()
        btn = Gtk.Button(label="Copy to Clipboard", halign=Gtk.Align.END)
        btn.connect("clicked", self._copy)
        copy_group.add(btn)
        self.add(copy_group)

    def _copy(self, _btn):
        lines = []
        for title, pairs in self.sections:
            lines.append(f"{title}:")
            lines += [f"  {name}: {value}" for name, value in pairs]
        self.get_clipboard().set("\n".join(lines))
        self.win.toast("System info copied to clipboard")
