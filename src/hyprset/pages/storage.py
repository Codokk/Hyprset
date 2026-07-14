"""Storage page: drives, mounting, btrfs snapshots and a space explorer.

Drives come from lsblk's JSON; usage bars from statvfs on the mounted
ones. Removable media mounts through udisksctl, which raises its own
polkit prompt when needed. Btrfs snapshot listing/deleting is the one
root-only area (subvolume commands), so it sits behind explicit buttons
— one pkexec each. The explorer is ncdu-in-GTK: `du -x` one level at a
time, biggest first, click a row to descend.
"""

import json
import os
import shutil

from gi.repository import Adw, Gtk

from .. import ui
from ..paths import HOME
from ..shell import err_text, fmt_size, sh
from ..system import run_async


def _devices() -> list:
    """lsblk's tree, disks with their partitions, usage attached."""
    r = sh(["lsblk", "-J", "-o",
            "NAME,PATH,SIZE,TYPE,MOUNTPOINTS,LABEL,FSTYPE,RM,MODEL"])
    try:
        tree = json.loads(r.stdout)["blockdevices"]
    except (ValueError, KeyError):
        return []
    disks = []
    for dev in tree:
        if dev.get("type") != "disk":
            continue
        parts = []
        for p in dev.get("children") or []:
            # btrfs partitions mount several subvolumes; show the
            # top-most path ("/" over "/var/log"), not list order.
            mounts = sorted((m for m in (p.get("mountpoints") or [])
                             if m and m != "[SWAP]"), key=len)
            usage = None
            if mounts:
                try:
                    st = os.statvfs(mounts[0])
                    total = st.f_blocks * st.f_frsize
                    free = st.f_bavail * st.f_frsize
                    usage = (total - free, total)
                except OSError:
                    pass
            parts.append({"path": p.get("path", ""),
                          "size": p.get("size", ""),
                          "label": p.get("label") or "",
                          "fstype": p.get("fstype") or "",
                          "mount": mounts[0] if mounts else "",
                          "usage": usage})
        disks.append({"path": dev.get("path", ""),
                      "size": dev.get("size", ""),
                      "model": dev.get("model") or "Disk",
                      "removable": bool(dev.get("rm")),
                      "parts": parts})
    return disks


def _btrfs_mounts() -> list:
    seen = []
    try:
        with open("/proc/mounts") as f:
            for line in f:
                parts = line.split()
                if len(parts) > 2 and parts[2] == "btrfs" \
                        and parts[1] not in seen:
                    seen.append(parts[1])
    except OSError:
        pass
    return seen


def _list_snapshots(mount: str):
    """[(subvol path, otime)] via one pkexec, or an error string."""
    r = sh(["pkexec", "btrfs", "subvolume", "list", "-s", "-o", mount])
    if r.returncode != 0:
        return err_text(r, "btrfs failed")
    snaps = []
    for line in r.stdout.splitlines():
        path = otime = ""
        parts = line.split()
        for i, tok in enumerate(parts):
            if tok == "path" and i + 1 < len(parts):
                path = parts[i + 1]
            if tok == "otime" and i + 2 < len(parts):
                otime = f"{parts[i + 1]} {parts[i + 2]}"
        if path:
            snaps.append((path, otime))
    return snaps


def _delete_snapshot(mount: str, subvol: str) -> str:
    r = sh(["pkexec", "btrfs", "subvolume", "delete",
            os.path.join(mount, subvol)])
    return "" if r.returncode == 0 else err_text(r, "delete failed")


_DISK_FS = {"btrfs", "ext2", "ext3", "ext4", "xfs", "f2fs", "vfat",
            "exfat", "ntfs", "ntfs3", "zfs", "bcachefs"}


def _disk_mounts() -> list:
    """Mount points of real-disk filesystems (no proc/sys/tmpfs noise)."""
    mounts = []
    try:
        with open("/proc/self/mounts") as f:
            for line in f:
                parts = line.split()
                if len(parts) >= 3 and parts[2] in _DISK_FS:
                    mounts.append(parts[1])
    except OSError:
        pass
    return mounts


def _du(path: str) -> dict:
    """One explorer level: total bytes of `path` and its child dirs,
    biggest first. Unreadable subtrees just count what du could see."""
    r = sh(["du", "-x", "-B1", "--max-depth=1", path], timeout=300)
    total = 0
    children = []
    for line in r.stdout.splitlines():
        size, _, p = line.partition("\t")
        try:
            size = int(size)
        except ValueError:
            continue
        if os.path.normpath(p) == os.path.normpath(path):
            total = size
        else:
            children.append((size, os.path.basename(p)))
    # du -x won't cross filesystems, which hides mount points and btrfs
    # subvolumes (/home on a fresh install) from their parent level —
    # after navigating to / there was no way back into home. Measure
    # each real-disk mount sitting directly under `path` explicitly.
    listed = {name for _s, name in children}
    norm = os.path.normpath(path)
    for mnt in _disk_mounts():
        if (mnt != norm and os.path.dirname(mnt) == norm
                and os.path.basename(mnt) not in listed):
            rm = sh(["du", "-xs", "-B1", mnt], timeout=300)
            try:
                size = int(rm.stdout.split()[0])
            except (ValueError, IndexError):
                continue
            children.append((size, os.path.basename(mnt)))
            total += size
    children.sort(reverse=True)
    files = total - sum(s for s, _n in children)
    return {"path": path, "total": total, "children": children,
            "files": max(0, files)}


class StoragePage(Gtk.Box):
    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.win = win
        self._du_path = HOME

        self.prefs = Adw.PreferencesPage()
        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_child(self.prefs)
        self.append(scroll)

        self.drives_group = Adw.PreferencesGroup(title="Drives")
        self.prefs.add(self.drives_group)
        self._drive_rows = ui.RowSet(self.drives_group)

        self.snap_group = self._snapshots_group()
        if self.snap_group is not None:
            self.prefs.add(self.snap_group)

        self.prefs.add(self._explorer_group())
        self.refresh()

    # ── drives ───────────────────────────────────────────────────────────────

    def refresh(self):
        run_async(_devices, self._fill_drives)

    def _fill_drives(self, disks):
        self._drive_rows.clear()
        for disk in disks or []:
            exp = Adw.ExpanderRow(
                title=f"{disk['model']}  ·  {disk['size']}",
                subtitle=disk["path"]
                + ("  ·  removable" if disk["removable"] else ""),
                expanded=True)
            for p in disk["parts"]:
                exp.add_row(self._part_row(p))
            if not disk["parts"]:
                exp.add_row(Adw.ActionRow(title="No partitions"))
            self._drive_rows.add(exp)

    def _part_row(self, p):
        name = p["label"] or p["path"]
        row = Adw.ActionRow(title=f"{name}  ·  {p['size']}"
                            + (f"  ·  {p['fstype']}" if p["fstype"]
                               else ""))
        if p["usage"]:
            used, total = p["usage"]
            row.set_subtitle(f"{p['mount']}  —  {fmt_size(used)} of "
                             f"{fmt_size(total)} used")
            bar = Gtk.LevelBar(min_value=0, max_value=1,
                               value=used / total if total else 0,
                               valign=Gtk.Align.CENTER,
                               width_request=120)
            row.add_suffix(bar)
        elif p["mount"]:
            row.set_subtitle(p["mount"])
        elif p["fstype"]:
            row.set_subtitle("Not mounted")
            btn = Gtk.Button(label="Mount", valign=Gtk.Align.CENTER)
            btn.connect("clicked", self._mount, p["path"], True)
            row.add_suffix(btn)
        if p["mount"] and p["mount"] != "/":
            btn = Gtk.Button(icon_name="media-eject-symbolic",
                             valign=Gtk.Align.CENTER,
                             tooltip_text="Unmount")
            btn.add_css_class("flat")
            btn.connect("clicked", self._mount, p["path"], False)
            row.add_suffix(btn)
        return row

    def _mount(self, _btn, path, mount):
        verb = "mount" if mount else "unmount"

        def done(r):
            if r is not None and r.returncode == 0:
                self.win.toast(f"{path} {verb}ed")
            else:
                self.win.toast(f"{verb} failed: {err_text(r)}")
            self.refresh()

        run_async(lambda: sh(["udisksctl", verb, "-b", path],
                             timeout=60), done)

    # ── btrfs snapshots ──────────────────────────────────────────────────────

    def _snapshots_group(self):
        self._btrfs = _btrfs_mounts()
        if not self._btrfs or not shutil.which("btrfs"):
            return None
        g = Adw.PreferencesGroup(
            title="Btrfs snapshots",
            description="Old snapshots quietly hold on to disk space — "
                        "deleting ones you no longer need frees it")
        row = Adw.ActionRow(
            title="Show snapshots",
            subtitle=f"On {', '.join(self._btrfs)} (asks for your "
                     "password)")
        ui.suffix_button(row, "List", self._list_snaps)
        g.add(row)
        self._snap_rows = ui.RowSet(g)
        return g

    def _list_snaps(self, _btn):
        mount = self._btrfs[0]

        def done(result):
            self._snap_rows.clear()
            if isinstance(result, str):
                self.win.toast(f"Snapshots: {result}")
                return
            if not result:
                self._snap_rows.add(Adw.ActionRow(title="No snapshots found"))
                return
            for subvol, otime in result:
                row = Adw.ActionRow(title=subvol, subtitle=otime or None)
                row.add_suffix(ui.trash_button(self._delete_snap,
                                               mount, subvol))
                self._snap_rows.add(row)

        run_async(lambda: _list_snapshots(mount), done)

    def _delete_snap(self, _btn, mount, subvol):
        dialog = Adw.AlertDialog(
            heading="Delete this snapshot?",
            body=f"{subvol}\n\nThe files it preserves are gone for good; "
                 "the space comes back.")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("delete", "Delete")
        dialog.set_response_appearance("delete",
                                       Adw.ResponseAppearance.DESTRUCTIVE)

        def response(_d, resp):
            if resp != "delete":
                return

            def done(err):
                self.win.toast(f"Snapshot: {err}" if err
                               else "Snapshot deleted")
                if not err:
                    self._list_snaps(None)

            run_async(lambda: _delete_snapshot(mount, subvol), done)

        dialog.connect("response", response)
        dialog.present(self.win)

    # ── space explorer ───────────────────────────────────────────────────────

    def _explorer_group(self):
        g = Adw.PreferencesGroup(
            title="What's using space",
            description="Folder sizes, biggest first — open a folder to "
                        "drill down")
        self.up_btn = Gtk.Button(icon_name="go-up-symbolic",
                                 valign=Gtk.Align.CENTER,
                                 tooltip_text="Parent folder")
        self.up_btn.add_css_class("flat")
        self.up_btn.connect("clicked", lambda _b: self._explore(
            os.path.dirname(self._du_path)))
        g.set_header_suffix(self.up_btn)
        self.du_title = Adw.ActionRow(title=HOME)
        g.add(self.du_title)
        self.explorer_group = g
        self._du_rows = ui.RowSet(g)
        self._explore(HOME)
        return g

    def _explore(self, path):
        self._du_path = path
        self.du_title.set_title(path)
        self.du_title.set_subtitle("Measuring…")
        self._du_rows.clear()
        self.up_btn.set_sensitive(path != "/")
        run_async(lambda: _du(path), self._fill_du)

    def _fill_du(self, res):
        if res is None or res["path"] != self._du_path:
            return
        self.du_title.set_subtitle(f"{fmt_size(res['total'])} total")
        total = res["total"] or 1
        entries = res["children"][:25]
        if res["files"]:
            entries = sorted(entries + [(res["files"], None)],
                             reverse=True)
        for size, name in entries:
            is_dir = name is not None
            row = Adw.ActionRow(
                title=name if is_dir else "(files in this folder)",
                subtitle=fmt_size(size), activatable=is_dir)
            if is_dir:
                row.add_prefix(Gtk.Image.new_from_icon_name(
                    "folder-symbolic"))
                target = os.path.join(res["path"], name)
                row.connect("activated",
                            lambda _r, t=target: self._explore(t))
            bar = Gtk.LevelBar(min_value=0, max_value=1,
                               value=size / total,
                               valign=Gtk.Align.CENTER,
                               width_request=140)
            row.add_suffix(bar)
            self._du_rows.add(row)
        hidden = len(res["children"]) - 25
        if hidden > 0:
            self._du_rows.add(
                Adw.ActionRow(title=f"… {hidden} smaller folders"))