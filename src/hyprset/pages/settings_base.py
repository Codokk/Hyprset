"""Shared machinery for schema-driven Hyprland settings pages.

Every change is applied to the running session immediately (hl.config via
hyprctl eval) but is TEMPORARY — a reload or theme switch restores the
config. "Update Theme" persists the changed values into the active theme's
hypr-settings.conf, which the Hyprland config applies on every load.
"""

from gi.repository import Adw, GLib, Gtk

from ..colorwidgets import ColorRow, GradientRow
from ..confs import active_theme, write_hypr_settings
from ..system import apply_option_live, get_options, lua_value, sh


class SchemaSettingsPage(Gtk.Box):
    """A page of Adwaita preference rows generated from a schema list."""

    def __init__(self, win, schema, extra_groups=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.win = win
        self.pending = {}   # option key -> python value
        self.rows = {}      # option key -> (row, kind, extra)
        self._loading = False
        # Prefetch every option the declarative schema entries need in one
        # hyprctl spawn; callable (custom) groups batch their own keys on
        # first use through _add_rows.
        self._opt_cache = get_options(
            [opt[0] for entry in schema if not callable(entry)
             for opt in entry[2]])

        bar = Gtk.Box(spacing=8, margin_top=12, margin_bottom=6,
                      margin_start=16, margin_end=16)
        hint = Gtk.Label(
            label="Changes apply to this session only — press "
                  "“Update Theme” to keep them in the active theme.",
            xalign=0, hexpand=True, wrap=True)
        hint.add_css_class("theme-sub")
        bar.append(hint)
        self.revert_btn = Gtk.Button(label="Revert")
        self.revert_btn.set_sensitive(False)
        self.revert_btn.set_tooltip_text(
            "Reload Hyprland config, discarding session tweaks")
        self.revert_btn.connect("clicked", self.revert)
        bar.append(self.revert_btn)
        self.update_btn = Gtk.Button(label="Update Theme")
        self.update_btn.add_css_class("suggested-action")
        self.update_btn.set_sensitive(False)
        self.update_btn.connect("clicked", self.persist)
        bar.append(self.update_btn)
        self.append(bar)

        prefs = Adw.PreferencesPage()
        for group in (extra_groups or []):
            prefs.add(group)
        for entry in schema:
            if callable(entry):
                group = entry()
            else:
                group_title, group_desc, options = entry
                group = Adw.PreferencesGroup(title=group_title)
                if group_desc:
                    group.set_description(group_desc)
                if not self._add_rows(group, options):
                    group = None
            if group is not None:
                prefs.add(group)

        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_child(prefs)
        self.append(scroll)
        self._update_buttons()

    # ── row construction ─────────────────────────────────────────────────────

    def _add_rows(self, group, options):
        """Build rows for schema option tuples into `group`; options this
        Hyprland build doesn't know are skipped. Returns the count added."""
        missing = [key for key, *_rest in options
                   if key not in self._opt_cache]
        if missing:
            self._opt_cache.update(get_options(missing))
        added = 0
        for key, label, subtitle, kind, extra in options:
            current = self._opt_cache[key]
            if current is None:
                continue
            row = self._make_row(key, label, subtitle, kind, extra,
                                 current[1])
            if row is None:
                continue
            group.add(row)
            self.rows[key] = (row, kind, extra)
            added += 1
        return added

    def _make_row(self, key, label, subtitle, kind, extra, value):
        if kind == "int" or kind == "float":
            lo, hi, step = extra
            row = Adw.SpinRow.new_with_range(lo, hi, step)
            if kind == "float":
                row.set_digits(2)
            row.set_value(value)
            row.connect("notify::value",
                        lambda r, _p: self._changed(key, self._num(r, kind)))
        elif kind == "bool":
            row = Adw.SwitchRow()
            row.set_active(bool(value))
            row.connect("notify::active",
                        lambda r, _p: self._changed(key, r.get_active()))
        elif kind == "combo":
            row = Adw.ComboRow()
            row.set_model(Gtk.StringList.new(
                [c[0] if isinstance(c, tuple) else c for c in extra]))
            idx = self._combo_index(extra, value)
            if idx is not None:
                row.set_selected(idx)
            row.connect(
                "notify::selected",
                lambda r, _p: self._changed(key, self._combo(r, extra)))
        elif kind == "text":
            row = Adw.EntryRow()
            row.set_show_apply_button(True)
            row.set_text(str(value))
            row.connect("apply",
                        lambda r: self._changed(key, r.get_text()))
        elif kind == "gradient":
            row = GradientRow(lambda lua, k=key: self._changed(k, lua))
            row.set_from_option(value)
        elif kind == "color":
            row = ColorRow(lambda lua, k=key: self._changed(k, lua))
            row.set_from_option(value)
        else:
            return None
        row.set_title(label)
        if subtitle and kind != "text":
            row.set_subtitle(subtitle)
        return row

    @staticmethod
    def _num(row, kind):
        v = row.get_value()
        return round(v, 2) if kind == "float" else int(v)

    @staticmethod
    def _combo(row, choices):
        # (label, value) combos apply the value; numeric combos
        # (follow_mouse) the index; plain string combos the text itself
        choice = choices[row.get_selected()]
        if isinstance(choice, tuple):
            return choice[1]
        return row.get_selected() if choice[0].isdigit() else choice

    @staticmethod
    def _combo_index(choices, value):
        """Index to select for `value` in a plain or (label, value) combo."""
        if choices and isinstance(choices[0], tuple):
            values = [v for _label, v in choices]
            return values.index(value) if value in values else None
        if isinstance(value, int):
            return min(max(value, 0), len(choices) - 1)
        return choices.index(value) if value in choices else None

    @classmethod
    def _set_row_value(cls, row, kind, extra, value):
        """Programmatic value update; callers hold self._loading."""
        if kind in ("int", "float"):
            row.set_value(value)
        elif kind == "bool":
            row.set_active(bool(value))
        elif kind == "combo":
            idx = cls._combo_index(extra, value)
            if idx is not None:
                row.set_selected(idx)
        elif kind == "text":
            row.set_text(str(value))
        elif kind in ("gradient", "color"):
            row.set_from_option(value)

    # ── change / persist / revert ────────────────────────────────────────────

    def _changed(self, key, value):
        if self._loading:
            return
        apply_option_live(key, value)
        self.pending[key] = value
        self._update_buttons()

    def _update_buttons(self):
        has = bool(self.pending)
        self.update_btn.set_sensitive(has)
        self.revert_btn.set_sensitive(has)
        theme = active_theme()
        self.update_btn.set_tooltip_text(
            f"Save {len(self.pending)} change(s) into the '{theme}' theme"
            if has else "No session changes to save")

    def persist(self, _btn):
        theme = active_theme()
        if not theme or not self.pending:
            return
        write_hypr_settings(theme,
                            {k: lua_value(v) for k, v in self.pending.items()})
        self.pending.clear()
        self._update_buttons()
        self.win.toast(f"{theme.capitalize()} theme updated")

    def revert(self, _btn):
        self.pending.clear()
        sh(["hyprctl", "reload"])
        GLib.timeout_add(900, self._refresh_values)
        self.win.toast("Session tweaks discarded")

    def theme_switched(self):
        """A theme switch reloads the config; session tweaks are gone."""
        self.pending.clear()
        GLib.timeout_add(1800, self._refresh_values)

    def _refresh_values(self):
        self._loading = True
        fresh = get_options(list(self.rows))
        for key, (row, kind, extra) in self.rows.items():
            current = fresh.get(key)
            if current is None:
                continue
            self._set_row_value(row, kind, extra, current[1])
        self._loading = False
        self._update_buttons()
        return GLib.SOURCE_REMOVE
