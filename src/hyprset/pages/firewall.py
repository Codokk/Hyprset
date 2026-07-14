"""Firewall page — UFW, degrading to a hint when it isn't installed.

Whether the firewall is on is readable without root (/etc/ufw/ufw.conf
is world-readable), but every ufw command — status included — needs
root, so rules live behind explicit actions. Each action bundles its
follow-up `ufw status numbered` into the same pkexec, so one press is
one prompt and the list is never stale.
"""

import re
import shutil

from gi.repository import Adw, Gtk

from .. import ui
from ..shell import err_text, sh
from ..system import run_async

UFW_CONF = "/etc/ufw/ufw.conf"


def firewall_enabled() -> bool:
    try:
        with open(UFW_CONF) as f:
            return "ENABLED=yes" in f.read()
    except OSError:
        return False


def _parse_rules(text: str) -> list:
    """[(number, rule, action, source)] from `ufw status numbered`."""
    rules = []
    for line in text.splitlines():
        m = re.match(r"^\[\s*(\d+)\]\s+(.+?)\s{2,}(ALLOW|DENY|LIMIT|"
                     r"REJECT)(?:\s+IN|\s+OUT)?\s{2,}(.+)$", line.strip())
        if m:
            rules.append((int(m.group(1)), m.group(2).strip(),
                          m.group(3), m.group(4).strip()))
    return rules


def _run_ufw(commands: list):
    """Run ufw commands + a status read in ONE pkexec. Returns
    (rules, enabled) or an error string."""
    script = " && ".join(commands + ["ufw status numbered"]) \
        if commands else "ufw status numbered"
    r = sh(["pkexec", "sh", "-c", script])
    if r.returncode != 0:
        return err_text(r, "ufw failed")
    return _parse_rules(r.stdout), "Status: active" in r.stdout


class FirewallPage(Gtk.Box):
    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.win = win

        self.prefs = Adw.PreferencesPage()
        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_child(self.prefs)
        self.append(scroll)

        if shutil.which("ufw") is None:
            g = Adw.PreferencesGroup()
            g.add(Adw.ActionRow(
                title="UFW is not installed",
                subtitle="Install ufw to manage the firewall from here"))
            self.prefs.add(g)
            return

        g = Adw.PreferencesGroup(title="Firewall")
        self.enable_row = Adw.SwitchRow(
            title="Firewall enabled",
            subtitle="UFW blocks unsolicited incoming connections",
            active=firewall_enabled())
        self.enable_row.connect("notify::active", self._toggled)
        g.add(self.enable_row)
        self.prefs.add(g)

        self.rules_group = Adw.PreferencesGroup(
            title="Rules",
            description="Reading and changing rules asks for your "
                        "password")
        add = Gtk.Button(icon_name="list-add-symbolic",
                         valign=Gtk.Align.CENTER,
                         tooltip_text="Add a rule")
        add.add_css_class("flat")
        add.connect("clicked", self._add_dialog)
        self.rules_group.set_header_suffix(add)

        row = Adw.ActionRow(title="Show rules")
        ui.suffix_button(row, "Load", lambda _b: self._refresh([]))
        self.rules_group.add(row)
        self._load_row = row
        self.prefs.add(self.rules_group)
        self._rule_rows = ui.RowSet(self.rules_group)

    # ── actions ──────────────────────────────────────────────────────────────

    def _toggled(self, row, _pspec):
        want = row.get_active()
        if want == firewall_enabled():
            return

        def done(r):
            ok = r is not None and r.returncode == 0
            if ok:
                self.win.toast("Firewall "
                               + ("enabled" if want else "disabled"))
            else:
                self.win.toast(f"Firewall: {err_text(r)}")
                row.set_active(firewall_enabled())

        cmd = ["pkexec", "ufw"] + (["--force", "enable"] if want
                                   else ["disable"])
        run_async(lambda: sh(cmd), done)

    def _refresh(self, commands):
        """Run `commands` (may be empty) and repopulate the rule list —
        one pkexec for the whole round trip."""
        def done(result):
            self._rule_rows.clear()
            if result is None or isinstance(result, str):
                self.win.toast(f"Firewall: {result or 'failed'}")
                return
            rules, active = result
            self._load_row.set_visible(False)
            self.enable_row.set_active(active)
            if not rules:
                row = Adw.ActionRow(
                    title="No rules",
                    subtitle="Default policy: deny incoming, allow "
                             "outgoing")
                self._rule_rows.add(row)
                return
            for num, target, action, src in rules:
                row = Adw.ActionRow(title=f"{action}  {target}",
                                    subtitle=f"from {src}")
                row.add_suffix(ui.trash_button(
                    lambda _b, n=num: self._refresh(
                        [f"ufw --force delete {n}"])))
                self._rule_rows.add(row)

        run_async(lambda: _run_ufw(commands), done)

    def _add_dialog(self, _btn):
        g = Adw.PreferencesGroup(
            description="Port number (e.g. 22), port/protocol (443/tcp) "
                        "or a service name ufw knows (ssh)")
        action_row, _ = ui.combo_row(
            "Action", ["Allow", "Deny", "Limit (rate-limit brute force)"],
            None)
        g.add(action_row)
        port_row = Adw.EntryRow(title="Port / service")
        g.add(port_row)

        def on_add(dialog):
            target = port_row.get_text().strip()
            if not re.match(r"^[A-Za-z0-9./_-]+$", target):
                self.win.toast("That doesn't look like a port or service")
                return
            verb = ("allow", "deny", "limit")[action_row.get_selected()]
            dialog.close()
            self._refresh([f"ufw {verb} {target}"])

        ui.form_dialog(self.win, "Add firewall rule", [g], "Add",
                       on_add)