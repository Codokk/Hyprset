"""Accounts page: system user accounts, profile and security.

Modeled on macOS Users & Groups: every account is listed with an
Admin/Standard role, rows open an edit dialog, and users can be created
and deleted through AccountsService (polkit prompts for admin auth)."""

import os
import pwd
import re
import shutil
import subprocess

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from ..confs import read_defaults
from ..system import sh

ADMIN_GROUPS = ("wheel", "sudo")
USERNAME_RE = r"^[a-z_][a-z0-9_-]{0,31}$"


def _user_info():
    username = os.environ.get("USER") or os.environ.get("LOGNAME") or ""
    try:
        pw = pwd.getpwnam(username)
        realname = pw.pw_gecos.split(",")[0].strip() or username
        uid = pw.pw_uid
        shell = pw.pw_shell
    except (KeyError, AttributeError):
        realname = username
        uid = os.getuid()
        shell = ""
    groups = sorted(sh(["id", "-Gn", username]).stdout.strip().split())
    return username, realname, uid, shell, groups


def _manager_proxy():
    """Proxy for the AccountsService manager object, or None when the
    accounts daemon isn't available."""
    try:
        return Gio.DBusProxy.new_for_bus_sync(
            Gio.BusType.SYSTEM, Gio.DBusProxyFlags.NONE, None,
            "org.freedesktop.Accounts", "/org/freedesktop/Accounts",
            "org.freedesktop.Accounts", None)
    except GLib.Error:
        return None


def _user_proxy(path: str):
    try:
        return Gio.DBusProxy.new_for_bus_sync(
            Gio.BusType.SYSTEM, Gio.DBusProxyFlags.NONE, None,
            "org.freedesktop.Accounts", path,
            "org.freedesktop.Accounts.User", None)
    except GLib.Error:
        return None


def _prop(proxy, name: str):
    """Cached property value, with a direct Get fallback — right after
    D-Bus activation the daemon's first GetAll can be incomplete."""
    v = proxy.get_cached_property(name)
    if v is not None:
        return v.unpack()
    try:
        return proxy.call_sync(
            "org.freedesktop.DBus.Properties.Get",
            GLib.Variant("(ss)", ("org.freedesktop.Accounts.User", name)),
            Gio.DBusCallFlags.NONE, -1, None).unpack()[0]
    except GLib.Error:
        return None


def _is_admin(username: str) -> bool:
    groups = sh(["id", "-Gn", username]).stdout.split()
    return any(g in groups for g in ADMIN_GROUPS)


def _hash_password(pw: str) -> str:
    """SHA-512 crypt hash for AccountsService SetPassword (the stdlib
    crypt module is gone since Python 3.13)."""
    r = sh(["openssl", "passwd", "-6", "-stdin"], input=pw)
    return r.stdout.strip() if r.returncode == 0 else ""


def _list_users(mgr) -> list:
    """All human accounts as dicts (uid/name/real/admin/icon/proxy), from
    AccountsService when available, /etc/passwd UIDs 1000+ otherwise
    (read-only: no proxy, so no editing without the daemon)."""
    users = []
    if mgr:
        try:
            paths = mgr.call_sync(
                "ListCachedUsers", None, Gio.DBusCallFlags.NONE, -1,
                None).unpack()[0]
        except GLib.Error:
            paths = []
        for path in paths:
            p = _user_proxy(path)
            if p:
                users.append({"uid": _prop(p, "Uid"),
                              "name": _prop(p, "UserName"),
                              "real": _prop(p, "RealName"),
                              "admin": _prop(p, "AccountType") == 1,
                              "icon": _prop(p, "IconFile"),
                              "proxy": p})
    if not users:
        for pw in pwd.getpwall():
            if not 1000 <= pw.pw_uid < 60000:
                continue
            users.append({"uid": pw.pw_uid, "name": pw.pw_name,
                          "real": pw.pw_gecos.split(",")[0].strip(),
                          "admin": _is_admin(pw.pw_name), "icon": "",
                          "proxy": None})
    return users


def _form_list(*rows) -> Gtk.ListBox:
    lb = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
    lb.add_css_class("boxed-list")
    for row in rows:
        lb.append(row)
    return lb


class AccountsPage(Adw.PreferencesPage):
    def __init__(self, win):
        super().__init__()
        self.win = win
        username, realname, uid, shell, groups = _user_info()
        self._username = username
        self._mgr = _manager_proxy()
        self._accounts = _user_proxy(f"/org/freedesktop/Accounts/User{uid}") \
            if self._mgr else None

        # ── Accounts ──────────────────────────────────────────────────────────
        self._acc_group = Adw.PreferencesGroup(title="Accounts")
        self.add(self._acc_group)

        if self._mgr:
            add_btn = Gtk.Button(icon_name="list-add-symbolic",
                                 valign=Gtk.Align.CENTER)
            add_btn.add_css_class("flat")
            add_btn.set_tooltip_text("Create user…")
            add_btn.connect("clicked", self._create_dialog)
            self._acc_group.set_header_suffix(add_btn)

        self._user_rows = []
        self._reload_users()

        # ── Your account ──────────────────────────────────────────────────────
        me = Adw.PreferencesGroup(title="Your Account")
        self.add(me)

        self._name_row = Adw.EntryRow(title="Display name")
        self._name_row.set_show_apply_button(True)
        self._name_row.set_text(realname or "")
        self._name_row.connect("apply", self._apply_name)
        me.add(self._name_row)

        if shell:
            me.add(Adw.ActionRow(title="Login shell", subtitle=shell))

        if groups:
            gr = Adw.ActionRow(title="Groups",
                               subtitle=", ".join(groups))
            gr.set_subtitle_lines(3)
            me.add(gr)

        # ── Security ──────────────────────────────────────────────────────────
        sec = Adw.PreferencesGroup(title="Security")
        self.add(sec)

        passwd_row = Adw.ActionRow(
            title="Password",
            subtitle="Change your login password")
        btn = Gtk.Button(label="Change…", valign=Gtk.Align.CENTER)
        btn.add_css_class("pill")
        btn.connect("clicked", self._change_password)
        passwd_row.add_suffix(btn)
        passwd_row.set_activatable_widget(btn)
        sec.add(passwd_row)

        if self._accounts:
            self._auto_row = Adw.SwitchRow(
                title="Automatic login",
                subtitle="Log in without a password at startup "
                         "(needs display manager support, e.g. GDM)")
            self._block = True
            self._auto_row.set_active(
                bool(_prop(self._accounts, "AutomaticLogin")))
            self._block = False
            self._auto_row.connect("notify::active", self._toggle_autologin)
            sec.add(self._auto_row)

    # ── Account list ──────────────────────────────────────────────────────────

    def _reload_users(self):
        for row in self._user_rows:
            self._acc_group.remove(row)
        self._user_rows = []
        users = _list_users(self._mgr)
        users.sort(key=lambda u: (u["name"] != self._username,
                                  u["name"] or ""))
        for u in users:
            row = self._user_row(u)
            self._acc_group.add(row)
            self._user_rows.append(row)

    def _user_row(self, u) -> Adw.ActionRow:
        row = Adw.ActionRow(
            title=u["real"] or u["name"],
            subtitle="Admin" if u["admin"] else "Standard")

        avatar = Adw.Avatar(size=48, text=u["real"] or u["name"],
                            show_initials=True)
        icon = u["icon"] or ""
        if os.path.isfile(icon):
            try:
                avatar.set_custom_image(Gdk.Texture.new_from_filename(icon))
            except GLib.Error:
                pass
        if u["name"] == self._username and self._accounts:
            self._avatar = avatar
            row.add_prefix(self._edit_avatar_button(avatar))
        else:
            row.add_prefix(avatar)

        if u["proxy"]:
            row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
            row.set_activatable(True)
            row.connect("activated", self._edit_dialog, u)
        return row

    # ── Create / edit / delete ────────────────────────────────────────────────

    def _acc_calls(self, proxy, calls, done):
        """Run [(method, args_variant), ...] on proxy one after another,
        async so the UI stays responsive while polkit prompts (the first
        auth covers the rest via auth_admin_keep); done(error_or_None)."""
        if not calls:
            done(None)
            return
        method, args = calls[0]

        def cb(p, res):
            try:
                p.call_finish(res)
            except GLib.Error as e:
                done(e)
                return
            self._acc_calls(proxy, calls[1:], done)

        proxy.call(method, args,
                   Gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION, -1,
                   None, cb)

    def _create_dialog(self, _btn):
        user_row = Adw.EntryRow(title="Username")
        name_row = Adw.EntryRow(title="Full name")
        pw_row = Adw.PasswordEntryRow(title="Password")
        admin_row = Adw.SwitchRow(title="Administrator")

        dlg = Adw.AlertDialog(
            heading="New User",
            body="Without a password the account is created locked.")
        dlg.set_extra_child(_form_list(user_row, name_row, pw_row,
                                       admin_row))
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("create", "Create")
        dlg.set_response_appearance("create",
                                    Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("create")
        dlg.connect("response", self._create_response,
                    user_row, name_row, pw_row, admin_row)
        dlg.present(self.win)

    def _create_response(self, _dlg, resp, user_row, name_row, pw_row,
                         admin_row):
        if resp != "create":
            return
        name = user_row.get_text().strip()
        if not re.match(USERNAME_RE, name):
            self.win.toast("Invalid username — lowercase letters, digits, "
                           "- and _ only")
            return
        full = name_row.get_text().strip()
        pw = pw_row.get_text()
        acct = 1 if admin_row.get_active() else 0

        def created(p, res):
            try:
                path = p.call_finish(res).unpack()[0]
            except GLib.Error as e:
                self.win.toast(f"Create failed: {e.message}")
                return
            self._set_new_password(path, name, pw)

        self._mgr.call("CreateUser", GLib.Variant("(ssi)",
                                                  (name, full, acct)),
                       Gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION,
                       -1, None, created)

    def _set_new_password(self, path, name, pw):
        proxy = _user_proxy(path)
        hashed = _hash_password(pw) if pw else ""
        if not (proxy and hashed):
            if pw and not hashed:
                self.win.toast(f"Created {name}, but hashing the password "
                               "failed (openssl missing?) — account locked")
            else:
                self.win.toast(f"Created {name} (locked until a password "
                               "is set)")
            self._reload_users()
            return

        def done(err):
            if err:
                self.win.toast(f"Created {name}, but setting the password "
                               f"failed: {err.message}")
            else:
                self.win.toast(f"Created user {name}")
            self._reload_users()

        self._acc_calls(proxy,
                        [("SetPassword",
                          GLib.Variant("(ss)", (hashed, "")))], done)

    def _edit_dialog(self, _row, u):
        is_me = u["name"] == self._username
        name_row = Adw.EntryRow(title="Full name")
        name_row.set_text(u["real"] or "")
        admin_row = Adw.SwitchRow(title="Administrator")
        admin_row.set_active(u["admin"])
        if is_me:
            admin_row.set_sensitive(False)
            admin_row.set_subtitle("You can't change your own role")
        pw_row = Adw.PasswordEntryRow(title="New password")

        dlg = Adw.AlertDialog(heading=u["real"] or u["name"],
                              body=f"@{u['name']}")
        dlg.set_extra_child(_form_list(name_row, admin_row, pw_row))
        dlg.add_response("cancel", "Cancel")
        if not is_me:
            dlg.add_response("delete", "Delete…")
            dlg.set_response_appearance("delete",
                                        Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.add_response("apply", "Apply")
        dlg.set_response_appearance("apply",
                                    Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("apply")
        dlg.connect("response", self._edit_response,
                    u, name_row, admin_row, pw_row)
        dlg.present(self.win)

    def _edit_response(self, _dlg, resp, u, name_row, admin_row, pw_row):
        if resp == "delete":
            self._confirm_delete(u)
            return
        if resp != "apply":
            return
        calls = []
        real = name_row.get_text().strip()
        if real and real != (u["real"] or ""):
            calls.append(("SetRealName", GLib.Variant("(s)", (real,))))
        admin = admin_row.get_active()
        if admin != u["admin"]:
            calls.append(("SetAccountType",
                          GLib.Variant("(i)", (1 if admin else 0,))))
        pw = pw_row.get_text()
        if pw:
            hashed = _hash_password(pw)
            if hashed:
                calls.append(("SetPassword",
                              GLib.Variant("(ss)", (hashed, ""))))
            else:
                self.win.toast("openssl not found — password unchanged")
        if not calls:
            return

        def done(err):
            if err:
                self.win.toast(f"Update failed: {err.message}")
            else:
                self.win.toast(f"Updated {u['name']}")
            self._reload_users()

        self._acc_calls(u["proxy"], calls, done)

    def _confirm_delete(self, u):
        dlg = Adw.AlertDialog(
            heading=f"Delete “{u['name']}”?",
            body="The account is removed from this system. Its home "
                 "folder can be kept on disk or deleted with it.")
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("keep", "Keep Home Folder")
        dlg.add_response("wipe", "Delete Everything")
        dlg.set_response_appearance("wipe",
                                    Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")
        dlg.connect("response", self._delete_response, u)
        dlg.present(self.win)

    def _delete_response(self, _dlg, resp, u):
        if resp not in ("keep", "wipe"):
            return

        def cb(p, res):
            try:
                p.call_finish(res)
            except GLib.Error as e:
                self.win.toast(f"Delete failed: {e.message}")
            else:
                self.win.toast(f"Deleted {u['name']}")
            self._reload_users()

        self._mgr.call("DeleteUser",
                       GLib.Variant("(xb)", (u["uid"], resp == "wipe")),
                       Gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION,
                       -1, None, cb)

    # ── Avatar ────────────────────────────────────────────────────────────────

    def _edit_avatar_button(self, avatar):
        """Avatar wrapped in a flat button; hovering fades in a pencil
        overlay, clicking opens the avatar file picker."""
        overlay = Gtk.Overlay()
        overlay.set_child(avatar)
        pencil = Gtk.Image.new_from_icon_name("document-edit-symbolic")
        pencil.add_css_class("avatar-edit")
        overlay.add_overlay(pencil)

        btn = Gtk.Button(valign=Gtk.Align.CENTER)
        btn.add_css_class("avatar-btn")
        btn.add_css_class("flat")
        btn.set_tooltip_text("Change avatar")
        btn.set_child(overlay)
        btn.connect("clicked", self._pick_avatar)
        return btn

    def _pick_avatar(self, _btn):
        dialog = Gtk.FileDialog(title="Choose avatar")
        f = Gtk.FileFilter()
        f.set_name("Images")
        for pat in ("*.png", "*.jpg", "*.jpeg", "*.webp", "*.bmp"):
            f.add_pattern(pat)
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(f)
        dialog.set_filters(filters)
        dialog.open(self.win, None, self._avatar_picked)

    def _avatar_picked(self, dialog, result):
        try:
            file = dialog.open_finish(result)
        except GLib.Error:
            return
        if not file:
            return
        path = file.get_path()
        try:
            self._accounts.call_sync(
                "SetIconFile", GLib.Variant("(s)", (path,)),
                Gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION, -1, None)
        except GLib.Error as e:
            self.win.toast(f"Failed to set avatar: {e.message}")
            return
        try:
            self._avatar.set_custom_image(Gdk.Texture.new_from_filename(path))
        except GLib.Error:
            pass
        self.win.toast("Avatar updated")

    # ── Your account / security ───────────────────────────────────────────────

    # Autologin needs polkit admin auth; the call is async so the UI stays
    # responsive while the agent prompts, and ALLOW_INTERACTIVE_AUTHORIZATION
    # is what makes polkit prompt instead of flatly denying.
    def _toggle_autologin(self, row, _p):
        if self._block:
            return
        want = row.get_active()
        self._accounts.call(
            "SetAutomaticLogin", GLib.Variant("(b)", (want,)),
            Gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION, -1, None,
            self._autologin_done, want)

    def _autologin_done(self, proxy, result, want):
        try:
            proxy.call_finish(result)
        except GLib.Error as e:
            self._block = True
            self._auto_row.set_active(not want)
            self._block = False
            self.win.toast(f"Autologin change failed: {e.message}")
            return
        self.win.toast("Automatic login "
                       + ("enabled" if want else "disabled"))

    def _apply_name(self, row):
        name = row.get_text().strip()
        if not name:
            return
        username = os.environ.get("USER") or os.environ.get("LOGNAME") or ""
        r = sh(["chfn", "-f", name, username])
        if r.returncode == 0:
            self.win.toast(f'Display name updated to "{name}"')
        else:
            self.win.toast(
                "Failed to update name — may require sudo or PAM config")

    def _change_password(self, _btn):
        terms = [read_defaults()["terminal"], "ghostty", "kitty", "foot",
                 "alacritty", "wezterm", "xterm"]
        for term in terms:
            if shutil.which(term):
                subprocess.Popen([term, "-e", "passwd"])
                return
        self.win.toast("No terminal emulator found to launch passwd")
