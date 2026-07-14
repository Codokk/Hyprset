"""Printers group for the Devices page: CUPS service state, installed
queues, and USB/network discovery with driverless install.

Everything shells out to the CUPS CLI (lpstat/lpinfo/lpadmin/lpoptions)
off the main thread. lpadmin works unprivileged when the user is in
cupsd's SystemGroup (wheel here); otherwise commands retry through pkexec
so the polkit agent can prompt.
"""

import os
import re
import shutil
import urllib.parse

from gi.repository import Adw, Gio, GLib, Gtk

from .. import ui
from ..shell import sh
from ..system import run_async

TESTPRINT = "/usr/share/cups/data/testprint"
WEB_CONSOLE = "http://localhost:631"
# lpinfo -v lists bare backends (network ipp, network beh, ...) alongside
# actual devices; only URIs with a host part are printers.
_SKIP_SCHEMES = ("file", "serial", "parallel", "beh", "hp", "hpfax")


def _admin(cmd: list):
    """Run a CUPS admin command, retrying via pkexec when cupsd says no
    (user not in SystemGroup)."""
    r = sh(cmd)
    err = (r.stderr or "") + (r.stdout or "")
    if r.returncode and re.search(r"forbidden|not authorized|unauthorized",
                                  err, re.I):
        return sh(["pkexec"] + cmd)
    return r


def _queues() -> list:
    """[(name, state_line, uri, is_default)] from lpstat."""
    printers = []
    out = sh(["lpstat", "-p"]).stdout or ""
    for line in out.splitlines():
        m = re.match(r"^printer (\S+) (.*)$", line.strip())
        if m:
            printers.append([m.group(1), m.group(2).rstrip("."), "", False])
    uris = {}
    for line in (sh(["lpstat", "-v"]).stdout or "").splitlines():
        m = re.match(r"^device for (\S+): (.+)$", line.strip())
        if m:
            uris[m.group(1)] = m.group(2)
    default = ""
    m = re.search(r"destination: (\S+)",
                  sh(["lpstat", "-d"]).stdout or "")
    if m:
        default = m.group(1)
    for p in printers:
        p[2] = uris.get(p[0], "")
        p[3] = p[0] == default
    return printers


def _discovered() -> list:
    """[(friendly_name, uri)] from `lpinfo -v` — covers usb:// (direct)
    and dnssd://, ipp://, socket:// (network, via avahi/snmp)."""
    try:
        out = sh(["lpinfo", "-v"], timeout=15).stdout or ""
    except Exception:
        return []
    found = []
    for line in out.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) != 2 or "://" not in parts[1]:
            continue
        uri = parts[1]
        scheme, rest = uri.split("://", 1)
        if scheme in _SKIP_SCHEMES or not rest.strip("/"):
            continue
        found.append((_friendly_name(uri), uri))
    return found


def _friendly_name(uri: str) -> str:
    scheme, rest = uri.split("://", 1)
    rest = rest.rstrip("/")
    if scheme == "dnssd":
        # dnssd://DYMO%20LabelWriter%20550...._pdl-datastream._tcp.local/
        service = urllib.parse.unquote(rest.split("._", 1)[0])
        return service or uri
    if scheme == "usb":
        # usb://Make/Model?serial=...
        return urllib.parse.unquote(
            rest.split("?", 1)[0].replace("/", " "))
    return urllib.parse.unquote(rest.split("/", 1)[0])  # host[:port]


def _queue_name(friendly: str) -> str:
    """A CUPS-legal queue name (no spaces, slashes or #)."""
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", friendly).strip("-._")
    return name[:100] or "printer"


class PrintersGroup(Adw.PreferencesGroup):
    def __init__(self, win):
        super().__init__(
            title="Printers",
            description="CUPS print queues and USB/network discovery")
        self.win = win
        self._rows = ui.RowSet(self)
        self._drivers = None  # lpinfo -m cache: [(id, description)]

        header = Gtk.Box(spacing=6)
        web = Gtk.Button(label="Web Console")
        web.set_tooltip_text(f"Open the CUPS admin interface "
                             f"({WEB_CONSOLE}) for anything this page "
                             f"doesn't cover")
        web.connect("clicked", lambda _b: Gio.AppInfo.launch_default_for_uri(
            WEB_CONSOLE, None))
        header.append(web)
        self.search_btn = Gtk.Button(label="Search for Printers")
        self.search_btn.connect("clicked", self.search)
        header.append(self.search_btn)
        self.set_header_suffix(header)

        if shutil.which("lpstat") is None:
            row = Adw.ActionRow(
                title="CUPS is not installed",
                subtitle="Install the cups package (and avahi for network "
                         "discovery), then come back")
            self._rows.add(row)
            self.search_btn.set_sensitive(False)
            return
        self.refresh()

    # ── service + queues ─────────────────────────────────────────────────

    def refresh(self):
        def probe():
            return {
                "active": sh(["systemctl", "is-active", "cups"])
                .stdout.strip(),
                "enabled": sh(["systemctl", "is-enabled", "cups"])
                .stdout.strip(),
                "avahi": sh(["systemctl", "is-active", "avahi-daemon"])
                .stdout.strip(),
                "queues": _queues(),
            }
        run_async(probe, self._refreshed)

    def _refreshed(self, state):
        if state is None:
            return
        self._rows.clear()

        running = state["active"] == "active"
        row = Adw.ActionRow(title="CUPS print service")
        if running:
            row.set_subtitle(
                "Running" + (" · starts at boot"
                             if state["enabled"] == "enabled"
                             else " · not enabled at boot"))
            icon = Gtk.Image.new_from_icon_name("emblem-ok-symbolic")
            icon.add_css_class("success")
            row.add_suffix(icon)
        else:
            row.set_subtitle("Not running — printing and discovery need "
                             "the cups service")
        if not running or state["enabled"] != "enabled":
            btn = Gtk.Button(label="Enable & Start",
                             valign=Gtk.Align.CENTER)
            btn.connect("clicked", self._enable_cups)
            row.add_suffix(btn)
        self._add_row(row)

        if state["avahi"] != "active" and running:
            self._add_row(Adw.ActionRow(
                title="Network discovery limited",
                subtitle="avahi-daemon is not running, so DNS-SD printers "
                         "won't be found"))

        for name, stateline, uri, is_default in state["queues"]:
            self._add_row(self._queue_row(name, stateline, uri, is_default))
        if running and not state["queues"]:
            self._add_row(Adw.ActionRow(
                title="No printers configured",
                subtitle="Use “Search for Printers” to find USB and "
                         "network printers"))

    def _add_row(self, row):
        self._rows.add(row)

    def _enable_cups(self, btn):
        btn.set_sensitive(False)
        run_async(
            lambda: sh(["pkexec", "systemctl", "enable", "--now",
                        "cups.service"]),
            lambda r: self._enabled(r))

    def _enabled(self, r):
        if r is not None and r.returncode == 0:
            self.win.toast("CUPS enabled and started")
        else:
            self.win.toast("Could not enable CUPS"
                           + (f": {r.stderr.strip()}" if r and r.stderr
                              else ""))
        GLib.timeout_add(800, lambda: (self.refresh(), False)[1])

    def _queue_row(self, name, stateline, uri, is_default):
        row = Adw.ActionRow(title=name + (" (default)" if is_default
                                          else ""))
        row.set_subtitle(f"{stateline}\n{uri}" if uri else stateline)
        row.add_prefix(Gtk.Image.new_from_icon_name("printer-symbolic"))

        test = Gtk.Button(label="Test Page", valign=Gtk.Align.CENTER)
        test.connect("clicked", lambda _b: self._test_page(name))
        row.add_suffix(test)
        if not is_default:
            default = Gtk.Button(label="Make Default",
                                 valign=Gtk.Align.CENTER)
            default.connect("clicked", lambda _b: self._make_default(name))
            row.add_suffix(default)
        row.add_suffix(ui.trash_button(
            lambda _b: self._confirm_remove(name),
            tooltip="Remove this printer", style="destructive-action"))
        return row

    def _test_page(self, name):
        if not os.path.isfile(TESTPRINT):
            self.win.toast("Test page file not found")
            return
        run_async(lambda: sh(["lp", "-d", name, TESTPRINT]),
                  lambda r: self.win.toast(
                      "Test page sent" if r and r.returncode == 0
                      else "Print failed: "
                           + (r.stderr.strip() if r else "unknown error")))

    def _make_default(self, name):
        run_async(lambda: sh(["lpoptions", "-d", name]),
                  lambda _r: self.refresh())

    def _confirm_remove(self, name):
        dialog = Adw.AlertDialog(
            heading=f"Remove {name}?",
            body="The queue and its settings are deleted; the printer can "
                 "be added again from discovery.")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("remove", "Remove")
        dialog.set_response_appearance("remove",
                                       Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.connect("response", self._remove_response, name)
        dialog.present(self.win)

    def _remove_response(self, _dialog, response, name):
        if response != "remove":
            return
        run_async(lambda: _admin(["lpadmin", "-x", name]),
                  lambda r: (self.win.toast(
                      f"Removed {name}" if r and r.returncode == 0
                      else "Remove failed: "
                           + (r.stderr.strip() if r else "unknown error")),
                      self.refresh()))

    # ── discovery + install ──────────────────────────────────────────────

    def search(self, _btn):
        self.search_btn.set_sensitive(False)
        self.search_btn.set_label("Searching…")
        # Warm the driver list in parallel; the install dialog needs it.
        if self._drivers is None:
            run_async(self._load_drivers,
                      lambda d: setattr(self, "_drivers", d or []))
        run_async(
            lambda: (_discovered(),
                     {uri for _n, _s, uri, _d in _queues()}),
            self._searched)

    @staticmethod
    def _load_drivers():
        out = sh(["lpinfo", "-m"], timeout=30).stdout or ""
        drivers = []
        for line in out.splitlines():
            parts = line.strip().split(None, 1)
            if len(parts) == 2:
                drivers.append((parts[0], parts[1]))
        return drivers

    def _searched(self, result):
        self.search_btn.set_sensitive(True)
        self.search_btn.set_label("Search for Printers")
        found, configured = result or ([], set())
        fresh = [(name, uri) for name, uri in found
                 if uri not in configured]
        if not fresh:
            self.win.toast("No new printers found"
                           if found else "No printers found")
            return
        for name, uri in fresh:
            row = Adw.ActionRow(title=name, subtitle=uri)
            row.add_prefix(Gtk.Image.new_from_icon_name(
                "printer-network-symbolic" if not uri.startswith("usb")
                else "printer-symbolic"))
            install = Gtk.Button(label="Install…", valign=Gtk.Align.CENTER)
            install.add_css_class("suggested-action")
            install.connect(
                "clicked",
                lambda _b, n=name, u=uri: self._install_dialog(n, u))
            row.add_suffix(install)
            self._add_row(row)

    def _install_dialog(self, friendly, uri):
        dialog = Adw.AlertDialog(
            heading="Install Printer", body=friendly,
            body_use_markup=False)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        group = Adw.PreferencesGroup()
        name_row = Adw.EntryRow(title="Queue name")
        name_row.set_text(_queue_name(friendly))
        group.add(name_row)

        # Driverless first; matching PPDs (by words from the printer name)
        # for printers that don't speak IPP Everywhere; raw as escape hatch.
        choices = [("everywhere", "IPP Everywhere (driverless, modern "
                                  "network printers)")]
        words = [w for w in re.split(r"[^A-Za-z0-9]+", friendly)
                 if len(w) >= 3][:4]
        for drv_id, desc in (self._drivers or []):
            if any(w.lower() in desc.lower() for w in words):
                choices.append((drv_id, desc))
                if len(choices) >= 25:
                    break
        choices.append(("", "Raw queue (no driver — device handles data "
                            "as-is)"))
        driver_row = Adw.ComboRow(title="Driver")
        driver_row.set_model(Gtk.StringList.new([c[1] for c in choices]))
        # Driverless only fits printers that actually speak IPP; USB and
        # raw-socket printers (_pdl-datastream) default to a matched
        # driver, or a raw queue when none matched.
        likely_ipp = ("._ipp" in uri
                      or uri.startswith(("ipp://", "ipps://")))
        if not likely_ipp:
            driver_row.set_selected(1 if len(choices) > 2
                                    else len(choices) - 1)
        group.add(driver_row)
        box.append(group)
        dialog.set_extra_child(box)

        dialog.add_response("cancel", "Cancel")
        dialog.add_response("install", "Install")
        dialog.set_response_appearance("install",
                                       Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("install")
        dialog.connect("response", self._install_response, uri, name_row,
                       driver_row, choices)
        dialog.present(self.win)

    def _install_response(self, _dialog, response, uri, name_row,
                          driver_row, choices):
        if response != "install":
            return
        name = _queue_name(name_row.get_text())
        driver = choices[driver_row.get_selected()][0]
        cmd = ["lpadmin", "-p", name, "-E", "-v", uri]
        if driver:
            cmd += ["-m", driver]
        self.win.toast(f"Installing {name}…")
        run_async(lambda: _admin(cmd),
                  lambda r: self._installed(r, name, driver))

    def _installed(self, r, name, driver):
        if r is not None and r.returncode == 0:
            self.win.toast(f"Installed {name}")
            self.refresh()
            return
        err = (r.stderr.strip() if r and r.stderr else "unknown error")
        if driver == "everywhere":
            self.win.toast(
                f"Driverless install failed ({err}) — try again with a "
                f"matching driver or a raw queue")
        else:
            self.win.toast(f"Install failed: {err}")
