"""Small shared GTK building blocks the pages kept hand-rolling."""

import os
import pty
import re
import signal
import subprocess
import threading

from gi.repository import Adw, Gio, GLib, Gtk

from .system import run_async

# Colors, cursor moves, OSC titles and carriage-return spinners — a pty
# makes tools emit all of it, and none of it belongs in a TextView.
_TERM_NOISE = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]|\x1b\][^\x07]*\x07|\r")


class RunDialog(Adw.Dialog):
    """Run one command, streaming its output live into a monospace view.
    Used for anything that builds or installs (pacman -Syu, flatpak
    update, hyprpm add/update).

    The child runs on its own pty so tools stream in real time instead
    of block-buffering into silence, and anything that insists on
    prompting shows its prompt instead of hanging invisibly. The button
    is Cancel (kills the process group) while running, Close after.
    on_done(returncode) fires on the main loop."""

    def __init__(self, parent, title, cmd, on_done):
        super().__init__(title=title, content_width=560,
                         content_height=420, can_close=False)
        self._on_done = on_done
        self._proc = None
        self._done = False

        self.view = Gtk.TextView(editable=False, monospace=True,
                                 cursor_visible=False,
                                 left_margin=8, right_margin=8,
                                 top_margin=8, bottom_margin=8)
        self.view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.scroll = Gtk.ScrolledWindow(vexpand=True)
        self.scroll.set_child(self.view)

        self.btn = Gtk.Button(label="Cancel", halign=Gtk.Align.END,
                              margin_top=8, margin_end=12,
                              margin_bottom=12)
        self.btn.connect("clicked", self._cancel_or_close)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(self.scroll)
        box.append(self.btn)
        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(Adw.HeaderBar())
        toolbar.set_content(box)
        self.set_child(toolbar)
        self.present(parent)

        threading.Thread(target=self._run, args=(cmd,),
                         daemon=True).start()

    def _cancel_or_close(self, _btn):
        if self._done:
            self.close()
            return
        if self._proc is not None:
            try:
                os.killpg(self._proc.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                pass

    def _append(self, text):
        buf = self.view.get_buffer()
        buf.insert(buf.get_end_iter(), text)
        vadj = self.scroll.get_vadjustment()
        vadj.set_value(vadj.get_upper())
        return GLib.SOURCE_REMOVE

    def _run(self, cmd):
        master, slave = pty.openpty()
        try:
            # New session + pty stdin: the slave becomes the child's
            # controlling terminal, so even /dev/tty prompts land in the
            # view (and block cancellably) instead of failing invisibly.
            self._proc = subprocess.Popen(cmd, stdout=slave, stderr=slave,
                                          stdin=slave,
                                          start_new_session=True)
        except OSError as e:
            os.close(master)
            os.close(slave)
            GLib.idle_add(self._append, f"error: {e}\n")
            GLib.idle_add(self._finish, 127)
            return
        os.close(slave)
        while True:
            try:
                data = os.read(master, 4096)
            except OSError:  # EIO when the child side closes
                break
            if not data:
                break
            GLib.idle_add(self._append,
                          _TERM_NOISE.sub("",
                                          data.decode(errors="replace")))
        os.close(master)
        GLib.idle_add(self._finish, self._proc.wait())

    def _finish(self, code):
        self._done = True
        self._append("\n✓ Finished\n" if code == 0
                     else f"\n✗ Exited with code {code}\n")
        self.set_can_close(True)
        self.btn.set_label("Close")
        self._on_done(code)
        return GLib.SOURCE_REMOVE


def action_bar(hint: str, *buttons) -> Gtk.Box:
    """The standard page top bar: a wrapping hint label on the left,
    action buttons trailing on the right."""
    bar = Gtk.Box(spacing=8, margin_top=12, margin_bottom=6,
                  margin_start=16, margin_end=16)
    label = Gtk.Label(label=hint, xalign=0, hexpand=True, wrap=True)
    label.add_css_class("theme-sub")
    bar.append(label)
    for btn in buttons:
        bar.append(btn)
    return bar


def combo_row(title, choices, current, subtitle=None, display=None,
              search=False, on_select=None):
    """Adw.ComboRow over `choices`, selecting `current`; a current value
    that isn't offered is prepended (a configured-but-uninstalled app
    still shows). Returns (row, choices) — the possibly-extended list
    backing the model, so callers can map get_selected() back to a value.

    display: optional callable mapping a choice to its model string
    (e.g. stripping a .desktop suffix).
    search: type-to-filter popup, for long lists (timezones, locales).
    on_select(value): connected AFTER the initial set_selected, so it
    only fires for user changes — hand-rolled rows kept getting this
    ordering wrong and firing on build."""
    if current and current not in choices:
        choices = [current] + choices
    row = Adw.ComboRow(title=title)
    if subtitle:
        row.set_subtitle(subtitle)
    if search:
        row.set_enable_search(True)
        expr = Gtk.PropertyExpression.new(Gtk.StringObject, None, "string")
        row.set_expression(expr)
    row.set_model(Gtk.StringList.new(
        [display(c) if display else c for c in choices]))
    if current in choices:
        row.set_selected(choices.index(current))
    if on_select is not None:
        row.connect(
            "notify::selected",
            lambda r, _p: on_select(choices[r.get_selected()]))
    return row, choices


def form_dialog(parent, title, groups, action_label, on_submit, width=420):
    """The Add-something form dialog pages kept hand-rolling: a
    PreferencesPage of `groups` with one suggested-action button at the
    bottom. on_submit(dialog) validates, applies and closes the dialog
    itself — returning without closing keeps it open for a fix-up."""
    dialog = Adw.Dialog(title=title, content_width=width)
    page = Adw.PreferencesPage()
    for g in groups:
        page.add(g)
    btn = Gtk.Button(label=action_label, halign=Gtk.Align.END,
                     margin_top=8, margin_end=12, margin_bottom=12)
    btn.add_css_class("suggested-action")
    btn.connect("clicked", lambda _b: on_submit(dialog))
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    box.append(page)
    box.append(btn)
    toolbar = Adw.ToolbarView()
    toolbar.add_top_bar(Adw.HeaderBar())
    toolbar.set_content(box)
    dialog.set_child(toolbar)
    dialog.present(parent)
    return dialog


def picker_dialog(parent, title, placeholder, rows, on_pick):
    """Search-and-activate picker: a filtered boxed list of ActionRows.
    Rows carry their own payload attributes; matching uses row.search_text
    when set, else the title. on_pick(dialog, row) fires on activation."""
    dialog = Adw.Dialog(title=title, content_width=420, content_height=520)
    search = Gtk.SearchEntry(placeholder_text=placeholder,
                             margin_top=8, margin_start=12, margin_end=12)
    listbox = Gtk.ListBox(margin_top=8, margin_start=12,
                          margin_end=12, margin_bottom=12)
    listbox.add_css_class("boxed-list")
    listbox.set_selection_mode(Gtk.SelectionMode.NONE)
    for row in rows:
        listbox.append(row)

    def on_search(entry):
        q = entry.get_text().strip().lower()
        i = 0
        while (row := listbox.get_row_at_index(i)) is not None:
            text = getattr(row, "search_text",
                           None) or row.get_title().lower()
            row.set_visible(q in text)
            i += 1

    search.connect("search-changed", on_search)
    listbox.connect("row-activated", lambda _lb, row: on_pick(dialog, row))

    scroll = Gtk.ScrolledWindow(vexpand=True)
    scroll.set_child(listbox)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    box.append(search)
    box.append(scroll)
    toolbar = Adw.ToolbarView()
    toolbar.add_top_bar(Adw.HeaderBar())
    toolbar.set_content(box)
    dialog.set_child(toolbar)
    dialog.present(parent)
    return dialog


def trash_button(callback, *args, tooltip=None, style="flat"):
    """The trailing trash-can delete button rows kept hand-rolling;
    clicked → callback(button, *args). Caller adds it with add_suffix."""
    btn = Gtk.Button(icon_name="user-trash-symbolic",
                     valign=Gtk.Align.CENTER)
    btn.add_css_class(style)
    if tooltip:
        btn.set_tooltip_text(tooltip)
    btn.connect("clicked", callback, *args)
    return btn


def suffix_button(row, label, callback, style=None):
    """Trailing action button on an ActionRow, also made the row's
    activatable widget so clicking anywhere on the row triggers it.
    Returns the button (callers keep it to flip sensitivity/visibility)."""
    btn = Gtk.Button(label=label, valign=Gtk.Align.CENTER)
    if style:
        btn.add_css_class(style)
    btn.connect("clicked", callback)
    row.add_suffix(btn)
    row.set_activatable_widget(btn)
    return btn


class AsyncPage(Gtk.Box):
    """Base for pages whose whole body waits on one blocking probe — the
    async sibling of SchemaSettingsPage. Shows LOADING in a placeholder
    group, runs the probe in a worker thread, then calls _build(state)
    on the main loop with the placeholder gone. state is None when the
    probe raised; _build owns the not-installed/unavailable copy."""

    LOADING = "Loading…"

    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.win = win

    def _start(self, work):
        """Call at the end of subclass __init__, after any top bars."""
        self.prefs = Adw.PreferencesPage()
        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_child(self.prefs)
        self.append(scroll)
        self._loading = Adw.PreferencesGroup()
        self._loading.add(Adw.ActionRow(title=self.LOADING))
        self.prefs.add(self._loading)
        run_async(work, self._built)

    def _built(self, state):
        self.prefs.remove(self._loading)
        self._build(state)


class RowSet:
    """Rows added to a rebuild-on-refresh container (PreferencesGroup,
    PreferencesPage, ExpanderRow, …): remembers what it added so clear()
    removes exactly that and nothing else."""

    def __init__(self, group):
        self._group = group
        # ExpanderRow spells its add "add_row"; remove is uniform.
        self._add = getattr(group, "add_row", None) or group.add
        self._rows = []

    def add(self, row):
        self._add(row)
        self._rows.append(row)
        return row

    def clear(self):
        for row in self._rows:
            self._group.remove(row)
        self._rows.clear()

    def __iter__(self):
        return iter(self._rows)

    def __len__(self):
        return len(self._rows)


def clear_listbox(lb: Gtk.ListBox):
    row = lb.get_row_at_index(0)
    while row is not None:
        lb.remove(row)
        row = lb.get_row_at_index(0)


def file_dialog(title: str, filter_name: str, patterns) -> Gtk.FileDialog:
    """Gtk.FileDialog with a single pattern filter attached."""
    dialog = Gtk.FileDialog(title=title)
    f = Gtk.FileFilter()
    f.set_name(filter_name)
    for pat in patterns:
        f.add_pattern(pat)
    filters = Gio.ListStore.new(Gtk.FileFilter)
    filters.append(f)
    dialog.set_filters(filters)
    return dialog


class Debouncer:
    """Collapse a burst of events into one callback() after `ms` idle."""

    def __init__(self, ms: int, callback):
        self._ms = ms
        self._callback = callback
        self._source = 0

    def trigger(self):
        if self._source:
            GLib.source_remove(self._source)
        self._source = GLib.timeout_add(self._ms, self._fire)

    def cancel(self):
        if self._source:
            GLib.source_remove(self._source)
            self._source = 0

    def _fire(self):
        self._source = 0
        self._callback()
        return GLib.SOURCE_REMOVE
