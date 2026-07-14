"""Networking page: Wi-Fi, VPN, airplane mode (NetworkManager) and
Bluetooth (BlueZ).

Wi-Fi/VPN controls use nmcli, airplane mode uses rfkill (the rfkill device
carries the uaccess tag, so seated users can write it without polkit).
Bluetooth is fully inline through bluetoothctl's non-interactive mode:
scan, pair (JustWorks — devices that demand a passkey display need a
richer agent), trust, connect and remove. Secured networks trigger a
password dialog before attempting nmcli connect.

All status reads (nmcli dev wifi can take seconds mid-scan) run in worker
threads via run_async; each section drops stale results with a sequence
counter and only touches widgets back on the main loop.
"""

import shutil

from gi.repository import Adw, GLib, Gtk

from .. import ui
from ..shell import sh
from ..system import run_async
from ..ui import clear_listbox


# ── nmcli / bluetoothctl helpers ──────────────────────────────────────────────

def _wifi_enabled():
    return sh(["nmcli", "radio", "wifi"]).stdout.strip() == "enabled"


def _get_wifi_networks(rescan=False):
    """Return dicts sorted by active-first then signal desc. rescan=True
    forces a fresh AP scan (blocks for its duration — worker thread only);
    the default reuses NetworkManager's cache like plain `nmcli dev wifi`."""
    out = sh(["nmcli", "--terse", "--fields",
              "active,ssid,signal,security", "dev", "wifi", "list",
              "--rescan", "yes" if rescan else "auto"]).stdout
    networks, seen = [], set()
    for line in out.splitlines():
        parts = line.split(":", 3)
        if len(parts) < 3:
            continue
        active = parts[0] == "yes"
        ssid = parts[1]
        if not ssid or ssid in seen:
            continue
        seen.add(ssid)
        try:
            signal = int(parts[2])
        except ValueError:
            signal = 0
        security = parts[3].strip() if len(parts) > 3 else ""
        networks.append({"active": active, "ssid": ssid,
                         "signal": signal, "security": security})
    return sorted(networks, key=lambda n: (-n["active"], -n["signal"]))


def _airplane_on():
    """True when every rfkill radio is soft-blocked."""
    states = sh(["rfkill", "-n", "-o", "SOFT"]).stdout.split()
    return bool(states) and all(s == "blocked" for s in states)


def _saved_wifi() -> set:
    """Names of saved Wi-Fi connection profiles (usually the SSID)."""
    saved = set()
    for line in sh(["nmcli", "-t", "-f", "name,type",
                    "connection", "show"]).stdout.splitlines():
        name, _, ctype = line.rpartition(":")
        if ctype == "802-11-wireless":
            saved.add(name.replace("\\:", ":"))
    return saved


def _vpns() -> list:
    vpns = []
    for line in sh(["nmcli", "-t", "-f", "name,type,active",
                    "connection", "show"]).stdout.splitlines():
        parts = line.rsplit(":", 2)
        if len(parts) == 3 and parts[1] in ("vpn", "wireguard"):
            vpns.append({"name": parts[0].replace("\\:", ":"),
                         "type": parts[1],
                         "active": parts[2] == "yes"})
    return vpns


def _active_device(dev_type: str) -> str:
    for line in sh(["nmcli", "-t", "-f", "device,type,state",
                    "dev", "status"]).stdout.splitlines():
        parts = line.split(":")
        if len(parts) >= 3 and parts[1] == dev_type \
                and parts[2] == "connected":
            return parts[0]
    return ""


def _eth_state() -> tuple:
    """(device, connected) for the first ethernet interface, else ("",
    False) — used to hide the Wired section on ethernet-less machines."""
    for line in sh(["nmcli", "-t", "-f", "device,type,state",
                    "dev", "status"]).stdout.splitlines():
        parts = line.split(":")
        if len(parts) >= 3 and parts[1] == "ethernet":
            return parts[0], parts[2] == "connected"
    return "", False


def _device_details(dev: str) -> dict:
    """IP/gateway/DNS/MAC and connection name for one device."""
    out = sh(["nmcli", "-t", "-f",
              "GENERAL.HWADDR,GENERAL.CONNECTION,IP4.ADDRESS,"
              "IP4.GATEWAY,IP4.DNS", "device", "show", dev]).stdout
    info = {"dns": []}
    for line in out.splitlines():
        key, _, val = line.partition(":")
        val = val.replace("\\:", ":")
        if key == "GENERAL.HWADDR":
            info["mac"] = val
        elif key == "GENERAL.CONNECTION":
            info["connection"] = val
        elif key.startswith("IP4.ADDRESS"):
            info.setdefault("ip", val)
        elif key == "IP4.GATEWAY":
            info["gateway"] = val
        elif key.startswith("IP4.DNS"):
            info["dns"].append(val)
    return info


def _property_rows(info: dict) -> list:
    rows = []
    for label, value in (("IP address", info.get("ip", "")),
                         ("Gateway", info.get("gateway", "")),
                         ("DNS", ", ".join(info["dns"])),
                         ("MAC address", info.get("mac", ""))):
        if not value:
            continue
        row = Adw.ActionRow(title=label, subtitle=value)
        row.add_css_class("property")
        row.set_subtitle_selectable(True)
        rows.append(row)
    return rows


def _bt_powered():
    for line in sh(["bluetoothctl", "show"]).stdout.splitlines():
        if "Powered:" in line:
            return line.split(":", 1)[1].strip().lower() == "yes"
    return False


def _bt_devices(kind: str) -> list:
    """[(mac, name)] from `bluetoothctl devices <kind>` (Paired,
    Connected, or "" for everything bluetoothctl has seen)."""
    cmd = ["bluetoothctl", "devices"] + ([kind] if kind else [])
    devices = []
    for line in sh(cmd).stdout.splitlines():
        parts = line.strip().split(" ", 2)
        if len(parts) == 3 and parts[0] == "Device":
            devices.append((parts[1], parts[2]))
    return devices


def _bt_paired():
    """[(mac, name, connected)] for the paired list."""
    connected = {mac for mac, _n in _bt_devices("Connected")}
    return [(mac, name, mac in connected)
            for mac, name in _bt_devices("Paired")]


def _bt_scan() -> list:
    """Block scanning for a few seconds, then report discovered,
    unpaired devices that broadcast a real name (a name that's just the
    MAC with dashes is an anonymous beacon — noise)."""
    sh(["bluetoothctl", "--timeout", "10", "scan", "on"], timeout=30)
    paired = {mac for mac, _n in _bt_devices("Paired")}
    found = []
    for mac, name in _bt_devices(""):
        if mac not in paired and name.replace("-", ":") != mac:
            found.append((mac, name))
    return found


def _bt_pair(mac: str) -> str:
    """Pair + trust + connect. Returns "" or a short error."""
    r = sh(["bluetoothctl", "--timeout", "45", "pair", mac], timeout=60)
    out = (r.stdout or "") + (r.stderr or "")
    if "Pairing successful" not in out and "AlreadyExists" not in out:
        return out.strip().splitlines()[-1][:120] if out.strip() \
            else "pairing failed"
    sh(["bluetoothctl", "trust", mac], timeout=15)
    sh(["bluetoothctl", "--timeout", "20", "connect", mac], timeout=30)
    return ""


def _signal_icon(sig):
    if sig >= 80:
        return "network-wireless-signal-excellent-symbolic"
    if sig >= 60:
        return "network-wireless-signal-good-symbolic"
    if sig >= 40:
        return "network-wireless-signal-ok-symbolic"
    if sig >= 20:
        return "network-wireless-signal-weak-symbolic"
    return "network-wireless-signal-none-symbolic"


# ── Layout helpers ────────────────────────────────────────────────────────────

def _heading(text, suffix=None):
    box = Gtk.Box(spacing=8, margin_bottom=6)
    lbl = Gtk.Label(label=text, xalign=0, hexpand=True)
    lbl.add_css_class("heading")
    box.append(lbl)
    if suffix:
        box.append(suffix)
    return box


# ── Page ──────────────────────────────────────────────────────────────────────

class NetworkingPage(Gtk.Box):
    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.win = win
        self._loading = False
        self._seq = {"radios": 0, "wired": 0, "wifi": 0, "vpn": 0, "bt": 0}

        scroll = Gtk.ScrolledWindow(
            vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        clamp = Adw.Clamp()
        clamp.set_maximum_size(640)
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20,
                        margin_top=24, margin_bottom=24,
                        margin_start=12, margin_end=12)

        # ── Airplane mode ─────────────────────────────────────────────────────
        air_box = Gtk.ListBox()
        air_box.add_css_class("boxed-list")
        air_box.set_selection_mode(Gtk.SelectionMode.NONE)

        self._air_sw = Adw.SwitchRow(
            title="Airplane mode",
            subtitle="Disable all wireless radios")
        self._air_sw.add_prefix(
            Gtk.Image.new_from_icon_name("airplane-mode-symbolic"))
        self._air_sw.connect("notify::active", self._toggle_airplane)
        if shutil.which("rfkill") is None:
            self._air_sw.set_sensitive(False)
            self._air_sw.set_subtitle("rfkill is not installed")
        air_box.append(self._air_sw)
        outer.append(air_box)

        # ── Wired ─────────────────────────────────────────────────────────────
        self._wired_heading = _heading("Wired")
        self._wired_box = Gtk.ListBox()
        self._wired_box.add_css_class("boxed-list")
        self._wired_box.set_selection_mode(Gtk.SelectionMode.NONE)

        self._wired_status = Adw.ExpanderRow(title="Wired")
        self._wired_status.add_prefix(
            Gtk.Image.new_from_icon_name("network-wired-symbolic"))
        self._wired_rows = ui.RowSet(self._wired_status)
        self._wired_box.append(self._wired_status)

        # Hidden until the async device probe says an ethernet port exists.
        self._wired_heading.set_visible(False)
        self._wired_box.set_visible(False)

        outer.append(self._wired_heading)
        outer.append(self._wired_box)

        # ── Wi-Fi ─────────────────────────────────────────────────────────────
        wifi_static = Gtk.ListBox()
        wifi_static.add_css_class("boxed-list")
        wifi_static.set_selection_mode(Gtk.SelectionMode.NONE)

        self._wifi_sw = Adw.SwitchRow(title="Wi-Fi",
                                      subtitle="Enable wireless networking")
        self._wifi_sw.connect("notify::active", self._toggle_wifi)
        if shutil.which("nmcli") is None:
            self._wifi_sw.set_sensitive(False)
            self._wifi_sw.set_subtitle("NetworkManager is not installed")
        wifi_static.append(self._wifi_sw)

        self._wifi_icon = Gtk.Image.new_from_icon_name(
            "network-wireless-offline-symbolic")
        # Expander: connection details (IP/DNS/MAC) live inside as rows
        # rebuilt on every refresh.
        self._wifi_status = Adw.ExpanderRow(title="Not connected")
        self._wifi_status.add_prefix(self._wifi_icon)
        self._detail_rows = ui.RowSet(self._wifi_status)
        wifi_static.append(self._wifi_status)

        rescan_btn = Gtk.Button(icon_name="view-refresh-symbolic",
                                valign=Gtk.Align.CENTER,
                                tooltip_text="Rescan")
        rescan_btn.connect("clicked",
                           lambda _: self._refresh_wifi(rescan=True))

        self._net_list = Gtk.ListBox()
        self._net_list.add_css_class("boxed-list")
        self._net_list.set_selection_mode(Gtk.SelectionMode.NONE)

        outer.append(_heading("Wi-Fi"))
        outer.append(wifi_static)
        outer.append(_heading("Available Networks", rescan_btn))
        outer.append(self._net_list)

        # ── VPN ───────────────────────────────────────────────────────────────
        self._vpn_list = Gtk.ListBox()
        self._vpn_list.add_css_class("boxed-list")
        self._vpn_list.set_selection_mode(Gtk.SelectionMode.NONE)

        outer.append(_heading("VPN"))
        outer.append(self._vpn_list)

        # ── Bluetooth ─────────────────────────────────────────────────────────
        bt_static = Gtk.ListBox()
        bt_static.add_css_class("boxed-list")
        bt_static.set_selection_mode(Gtk.SelectionMode.NONE)

        self._bt_sw = Adw.SwitchRow(title="Bluetooth",
                                    subtitle="Enable Bluetooth adapter")
        self._bt_sw.connect("notify::active", self._toggle_bluetooth)
        if shutil.which("bluetoothctl") is None:
            self._bt_sw.set_sensitive(False)
            self._bt_sw.set_subtitle("BlueZ is not installed")
        bt_static.append(self._bt_sw)

        self._bt_list = Gtk.ListBox()
        self._bt_list.add_css_class("boxed-list")
        self._bt_list.set_selection_mode(Gtk.SelectionMode.NONE)

        self._bt_avail = Gtk.ListBox()
        self._bt_avail.add_css_class("boxed-list")
        self._bt_avail.set_selection_mode(Gtk.SelectionMode.NONE)

        self._scan_btn = Gtk.Button(label="Scan")
        self._scan_btn.add_css_class("pill")
        self._scan_btn.connect("clicked", self._bt_scan_clicked)
        if shutil.which("bluetoothctl") is None:
            self._scan_btn.set_sensitive(False)

        outer.append(_heading("Bluetooth"))
        outer.append(bt_static)
        outer.append(_heading("Paired Devices"))
        outer.append(self._bt_list)
        outer.append(_heading("Nearby Devices", self._scan_btn))
        outer.append(self._bt_avail)

        clamp.set_child(outer)
        scroll.set_child(clamp)
        self.append(scroll)

        self._refresh_radios()
        self._refresh_wired()
        self._refresh_wifi()
        self._refresh_vpn()
        self._refresh_bt()

    # ── Async fetch ───────────────────────────────────────────────────────────

    def _fetch(self, key, work, apply):
        """Run work() off the main thread; drop the result if a newer
        refresh of the same section started meanwhile."""
        self._seq[key] += 1
        seq = self._seq[key]
        run_async(work, lambda result: apply(result)
                  if seq == self._seq[key] else None)

    def _refresh_radios(self):
        self._fetch("radios",
                    lambda: (_airplane_on(), _wifi_enabled(), _bt_powered()),
                    self._apply_radios)

    def _apply_radios(self, state):
        if state is None:
            return
        air, wifi, bt = state
        self._loading = True
        self._air_sw.set_active(air)
        self._wifi_sw.set_active(wifi)
        self._bt_sw.set_active(bt)
        self._loading = False

    # ── Wi-Fi ─────────────────────────────────────────────────────────────────

    def _toggle_airplane(self, row, _):
        if self._loading:
            return
        sh(["rfkill", "block" if row.get_active() else "unblock", "all"])
        GLib.timeout_add(800, self._sync_radios)

    def _sync_radios(self):
        """Reflect radio state after an airplane-mode flip."""
        self._refresh_radios()
        self._refresh_wifi()
        self._refresh_bt()
        return GLib.SOURCE_REMOVE

    def _toggle_wifi(self, row, _):
        if self._loading:
            return
        sh(["nmcli", "radio", "wifi", "on" if row.get_active() else "off"])
        if row.get_active():
            GLib.timeout_add(2000, self._refresh_wifi)
        else:
            clear_listbox(self._net_list)
            self._wifi_status.set_title("Wi-Fi disabled")
            self._wifi_status.set_subtitle("")

    def _refresh_wifi(self, rescan=False):
        clear_listbox(self._net_list)
        self._detail_rows.clear()
        placeholder = Adw.ActionRow(title="Scanning…")
        placeholder.set_sensitive(False)
        self._net_list.append(placeholder)

        def work():
            if not _wifi_enabled():
                return {"enabled": False}
            networks = _get_wifi_networks(rescan)
            conn = next((n for n in networks if n["active"]), None)
            details = {}
            if conn:
                dev = _active_device("wifi")
                details = _device_details(dev) if dev else {}
            return {"enabled": True, "networks": networks,
                    "saved": _saved_wifi(), "details": details}

        self._fetch("wifi", work, self._apply_wifi)

    def _apply_wifi(self, data):
        clear_listbox(self._net_list)
        self._detail_rows.clear()

        if not data or not data["enabled"]:
            self._wifi_status.set_enable_expansion(False)
            return

        networks = data["networks"]
        saved = data["saved"]
        conn = next((n for n in networks if n["active"]), None)
        if conn:
            self._wifi_status.set_title(conn["ssid"])
            self._wifi_status.set_subtitle(
                f"Connected · {conn['signal']}%")
            self._wifi_icon.set_from_icon_name(_signal_icon(conn["signal"]))
            self._fill_details(conn["ssid"], data["details"])
            self._wifi_status.set_enable_expansion(True)
        else:
            self._wifi_status.set_title("Not connected")
            self._wifi_status.set_subtitle("")
            self._wifi_icon.set_from_icon_name(
                "network-wireless-offline-symbolic")
            self._wifi_status.set_expanded(False)
            self._wifi_status.set_enable_expansion(False)

        for net in networks:
            if not net["active"]:
                self._net_list.append(self._make_wifi_row(net, saved))

        hidden = Adw.ActionRow(
            title="Join hidden network…",
            subtitle="Connect to a network that doesn't broadcast its name")
        hidden.set_activatable(True)
        hidden.add_prefix(
            Gtk.Image.new_from_icon_name("network-wireless-symbolic"))
        hidden.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        hidden.connect("activated", lambda _r: self._join_hidden())
        self._net_list.append(hidden)

    def _refresh_wired(self):
        def work():
            dev, connected = _eth_state()
            info = _device_details(dev) if dev and connected else {}
            return dev, connected, info

        self._fetch("wired", work, self._apply_wired)

    def _apply_wired(self, state):
        self._wired_rows.clear()

        dev, connected, info = state or ("", False, {})
        self._wired_heading.set_visible(bool(dev))
        self._wired_box.set_visible(bool(dev))
        if not dev:
            return
        if connected:
            self._wired_status.set_title(info.get("connection") or "Wired")
            self._wired_status.set_subtitle(f"Connected · {dev}")
            for row in _property_rows(info):
                self._wired_rows.add(row)
            self._wired_status.set_enable_expansion(True)
        else:
            self._wired_status.set_title("Cable unplugged")
            self._wired_status.set_subtitle(dev)
            self._wired_status.set_expanded(False)
            self._wired_status.set_enable_expansion(False)

    def _fill_details(self, ssid, info):
        for row in _property_rows(info):
            self._detail_rows.add(row)

        conname = info.get("connection") or ssid
        act = Adw.ActionRow()
        dis = Gtk.Button(label="Disconnect", valign=Gtk.Align.CENTER)
        dis.add_css_class("pill")
        dis.connect("clicked", lambda _b: self._disconnect_wifi(conname))
        act.add_suffix(dis)
        forget = Gtk.Button(label="Forget", valign=Gtk.Align.CENTER)
        forget.add_css_class("pill")
        forget.add_css_class("destructive-action")
        forget.connect("clicked", lambda _b: self._forget_wifi(conname))
        act.add_suffix(forget)
        self._detail_rows.add(act)

    def _make_wifi_row(self, net, saved):
        row = Adw.ActionRow(title=net["ssid"])
        row.set_subtitle(f"{net['signal']}%"
                         + (" · Saved" if net["ssid"] in saved else ""))
        row.add_prefix(
            Gtk.Image.new_from_icon_name(_signal_icon(net["signal"])))
        if net["security"] not in ("", "--"):
            row.add_suffix(
                Gtk.Image.new_from_icon_name("channel-secure-symbolic"))
        if net["ssid"] in saved:
            row.add_suffix(ui.trash_button(
                lambda _b, n=net["ssid"]: self._forget_wifi(n),
                tooltip="Forget this network"))
        btn = Gtk.Button(label="Connect", valign=Gtk.Align.CENTER)
        btn.add_css_class("pill")
        btn.connect("clicked",
                    lambda _b, n=net: self._connect_wifi(n["ssid"], n))
        row.add_suffix(btn)
        return row

    # nmcli writes (connect/disconnect/up/down) can block for seconds, so
    # they all run through run_async; the completion callback (already on
    # the main loop) toasts and refreshes instead of a guessed timer.

    def _disconnect_wifi(self, name):
        def done(r):
            self.win.toast(f'Disconnected from "{name}"'
                           if r and r.returncode == 0
                           else f'Could not disconnect "{name}"')
            self._refresh_wifi()

        run_async(lambda: sh(["nmcli", "connection", "down", name]), done)

    def _forget_wifi(self, name):
        def done(r):
            self.win.toast(f'Forgot "{name}"' if r and r.returncode == 0
                           else f'Could not forget "{name}"')
            self._refresh_wifi()

        run_async(lambda: sh(["nmcli", "connection", "delete", name]), done)

    def _connect_wifi(self, ssid, net):
        self.win.toast(f'Connecting to "{ssid}"…')

        def done(r):
            if r and r.returncode == 0:
                self.win.toast(f'Connected to "{ssid}"')
                self._refresh_wifi()
            elif net["security"] not in ("", "--"):
                self._ask_password(ssid)
            else:
                self.win.toast(f'Could not connect to "{ssid}"')

        run_async(lambda: sh(["nmcli", "dev", "wifi", "connect", ssid]),
                  done)

    def _ask_password(self, ssid):
        dialog = Adw.AlertDialog(
            heading=f"Connect to {ssid}",
            body="Enter the Wi-Fi password:")

        pw = Gtk.PasswordEntry()
        pw.set_show_peek_icon(True)
        dialog.set_extra_child(pw)

        dialog.add_response("cancel", "Cancel")
        dialog.add_response("connect", "Connect")
        dialog.set_default_response("connect")
        dialog.set_response_appearance("connect",
                                       Adw.ResponseAppearance.SUGGESTED)

        def done(r):
            self.win.toast(f'Connected to "{ssid}"'
                           if r and r.returncode == 0
                           else f'Wrong password for "{ssid}"')
            self._refresh_wifi()

        def on_response(_d, resp):
            if resp == "connect":
                password = pw.get_text()
                if password:
                    self.win.toast(f'Connecting to "{ssid}"…')
                    run_async(
                        lambda: sh(["nmcli", "dev", "wifi", "connect",
                                    ssid, "password", password]), done)

        dialog.connect("response", on_response)
        dialog.present(self.win)

    def _join_hidden(self):
        ssid_row = Adw.EntryRow(title="Network name (SSID)")
        pw_row = Adw.PasswordEntryRow(title="Password — leave empty if open")
        form = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        form.add_css_class("boxed-list")
        form.append(ssid_row)
        form.append(pw_row)

        dialog = Adw.AlertDialog(heading="Join Hidden Network")
        dialog.set_extra_child(form)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("connect", "Connect")
        dialog.set_default_response("connect")
        dialog.set_response_appearance("connect",
                                       Adw.ResponseAppearance.SUGGESTED)

        def done(ssid, r):
            self.win.toast(f'Connected to "{ssid}"'
                           if r and r.returncode == 0
                           else f'Could not connect to "{ssid}"')
            self._refresh_wifi()

        def on_response(_d, resp):
            if resp != "connect":
                return
            ssid = ssid_row.get_text().strip()
            if not ssid:
                self.win.toast("Enter the network name")
                return
            cmd = ["nmcli", "dev", "wifi", "connect", ssid]
            if pw_row.get_text():
                cmd += ["password", pw_row.get_text()]
            cmd += ["hidden", "yes"]
            self.win.toast(f'Connecting to "{ssid}"…')
            run_async(lambda: sh(cmd), lambda r: done(ssid, r))

        dialog.connect("response", on_response)
        dialog.present(self.win)

    # ── VPN ───────────────────────────────────────────────────────────────────

    def _refresh_vpn(self):
        self._fetch("vpn", _vpns, self._apply_vpn)

    def _apply_vpn(self, vpns):
        clear_listbox(self._vpn_list)
        if not vpns:
            row = Adw.ActionRow(
                title="No VPN connections",
                subtitle="Import one with nmcli or nm-connection-editor")
            row.set_sensitive(False)
            self._vpn_list.append(row)
            return
        for vpn in vpns:
            row = Adw.SwitchRow(
                title=vpn["name"],
                subtitle="WireGuard" if vpn["type"] == "wireguard"
                else "VPN")
            row.add_prefix(
                Gtk.Image.new_from_icon_name("network-vpn-symbolic"))
            self._loading = True
            row.set_active(vpn["active"])
            self._loading = False
            row.connect("notify::active", self._toggle_vpn, vpn["name"])
            self._vpn_list.append(row)

    def _toggle_vpn(self, row, _p, name):
        if self._loading:
            return
        up = row.get_active()
        row.set_sensitive(False)

        def done(r):
            row.set_sensitive(True)
            if r and r.returncode == 0:
                self.win.toast(f'"{name}" '
                               + ("connected" if up else "disconnected"))
                return
            self._loading = True
            row.set_active(not up)
            self._loading = False
            err = r.stderr.strip().splitlines() if r else []
            self.win.toast(err[-1] if err else f'Could not change "{name}"')

        run_async(lambda: sh(["nmcli", "--wait", "15", "connection",
                              "up" if up else "down", name]), done)

    # ── Bluetooth ─────────────────────────────────────────────────────────────

    def _toggle_bluetooth(self, row, _):
        if self._loading:
            return
        run_async(lambda: sh(["bluetoothctl", "power",
                              "on" if row.get_active() else "off"]),
                  lambda _r: self._refresh_bt())

    def _refresh_bt(self):
        def work():
            return _bt_paired() if _bt_powered() else []

        self._fetch("bt", work, self._apply_bt)

    def _apply_bt(self, devices):
        clear_listbox(self._bt_list)
        if not devices:
            row = Adw.ActionRow(title="No paired devices",
                                subtitle="Scan below to pair one")
            self._bt_list.append(row)
            return
        for addr, name, connected in devices:
            row = Adw.ActionRow(title=name,
                                subtitle=f"{addr}"
                                         f"{'  ·  connected' if connected else ''}")
            row.add_prefix(Gtk.Image.new_from_icon_name(
                "bluetooth-active-symbolic" if connected
                else "bluetooth-disabled-symbolic"))
            btn = Gtk.Button(
                label="Disconnect" if connected else "Connect",
                valign=Gtk.Align.CENTER)
            btn.add_css_class("pill")
            btn.connect("clicked", lambda _b, a=addr, c=connected:
                        self._bt_connect(a, not c))
            row.add_suffix(btn)
            row.add_suffix(ui.trash_button(
                lambda _b, a=addr: self._bt_remove(a)))
            self._bt_list.append(row)

    def _bt_connect(self, addr, connect=True):
        verb = "connect" if connect else "disconnect"
        self.win.toast(f"{verb.capitalize()}ing Bluetooth device…")

        def done(r):
            self.win.toast("Bluetooth device "
                           f"{verb}ed" if r and r.returncode == 0
                           else f"Bluetooth {verb} failed")
            self._refresh_bt()

        run_async(lambda: sh(["bluetoothctl", "--timeout", "20", verb,
                              addr], timeout=30), done)

    def _bt_remove(self, addr):
        def done(_r):
            self.win.toast("Device removed")
            self._refresh_bt()

        run_async(lambda: sh(["bluetoothctl", "remove", addr],
                             timeout=15), done)

    def _bt_scan_clicked(self, btn):
        btn.set_sensitive(False)
        btn.set_label("Scanning…")
        clear_listbox(self._bt_avail)
        self._bt_avail.append(Adw.ActionRow(
            title="Scanning for 10 seconds…"))

        def done(found):
            btn.set_sensitive(True)
            btn.set_label("Scan")
            clear_listbox(self._bt_avail)
            if not found:
                self._bt_avail.append(Adw.ActionRow(
                    title="Nothing new found",
                    subtitle="Put the device in pairing mode and scan "
                             "again"))
                return
            for mac, name in found:
                row = Adw.ActionRow(title=name, subtitle=mac)
                pair = Gtk.Button(label="Pair", valign=Gtk.Align.CENTER)
                pair.add_css_class("pill")
                pair.connect("clicked", lambda _b, m=mac, r=row:
                             self._bt_pair_clicked(m, r))
                row.add_suffix(pair)
                self._bt_avail.append(row)

        run_async(_bt_scan, done)

    def _bt_pair_clicked(self, mac, row):
        row.set_subtitle(f"{mac}  ·  pairing…")

        def done(err):
            if err:
                self.win.toast(f"Pairing failed: {err}")
                row.set_subtitle(mac)
            else:
                self.win.toast("Paired and connected")
                self._bt_avail.remove(row)
                self._refresh_bt()

        run_async(lambda: _bt_pair(mac), done)
