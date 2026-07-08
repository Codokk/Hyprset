"""Small shared GTK building blocks the pages kept hand-rolling."""

from gi.repository import Adw, Gio, GLib, Gtk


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


def combo_row(title, choices, current, subtitle=None, display=None):
    """Adw.ComboRow over `choices`, selecting `current`; a current value
    that isn't offered is prepended (a configured-but-uninstalled app
    still shows). Returns (row, choices) — the possibly-extended list
    backing the model, so callers can map get_selected() back to a value.

    display: optional callable mapping a choice to its model string
    (e.g. stripping a .desktop suffix)."""
    if current and current not in choices:
        choices = [current] + choices
    row = Adw.ComboRow(title=title)
    if subtitle:
        row.set_subtitle(subtitle)
    row.set_model(Gtk.StringList.new(
        [display(c) if display else c for c in choices]))
    if current in choices:
        row.set_selected(choices.index(current))
    return row, choices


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
