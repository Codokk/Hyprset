"""Themes page: card grid, click to switch. Each card's ⋮ menu opens the
theme editor (name + palette) or duplicates/exports the theme; the toolbar
imports one from a tarball."""

import os
import tarfile

from gi.repository import Adw, Gio, GLib, Gtk

from .. import style, switcher, themetools, ui
from ..colorutil import hex6_from_rgba, rgba_from_hex6
from ..confs import active_theme, read_conf, write_conf_palette
from ..paths import IMAGE_EXT, KNOWN, PALETTE_KEYS, ordered_themes
from ..system import dominant_palette, run_async, thumb_texture_async

EDIT_KEYS = (
    ("PRI",  "Primary",       "Main background"),
    ("SEC",  "Secondary",     "Panels and surfaces"),
    ("ACC",  "Accent",        "Highlights and selection"),
    ("ACC2", "Second accent", "Alternate highlight"),
    ("TXT",  "Text",          "Foreground text"),
    ("TXT2", "Dim text",      "Secondary, muted text"),
)


# ── Theme editor ──────────────────────────────────────────────────────────────

class ThemeEditor(Adw.Window):
    """Modal editor for a theme's name and top-level [Colors] palette.

    Palette keys the conf doesn't define show a neutral gray and are only
    written if the user actually picks a color for them (or generates a
    palette), so saving untouched rows never invents a palette for a theme
    that had none. Renaming moves the theme directory.

    on_saved: callback(final_theme_name) after everything is written.
    """

    def __init__(self, win, theme: str, on_saved):
        super().__init__(transient_for=win, modal=True,
                         title=f"Edit {theme.capitalize()}",
                         default_width=440)
        self.win = win
        self.theme = theme
        self.on_saved = on_saved

        conf = read_conf(theme)
        self._existing = {k for k, _l, _s in EDIT_KEYS if conf.get(k)}
        self._touched = set()
        self.buttons = {}
        self._wp = conf.get("WALLPAPER", "")

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar(show_start_title_buttons=False,
                               show_end_title_buttons=False)
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda *_: self.close())
        header.pack_start(cancel)
        save = Gtk.Button(label="Save")
        save.add_css_class("suggested-action")
        save.connect("clicked", self.save)
        header.pack_end(save)
        toolbar.add_top_bar(header)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

        name_group = Adw.PreferencesGroup(
            margin_top=12, margin_start=18, margin_end=18)
        self.name_row = Adw.EntryRow(title="Name", text=theme)
        name_group.add(self.name_row)
        content.append(name_group)

        group = Adw.PreferencesGroup(
            title="Colors",
            margin_top=12, margin_bottom=18, margin_start=18, margin_end=18,
            description="Writes the [Colors] section of the theme's "
                        "conf.toml; switch to the theme to apply.")
        self.gen_btn = Gtk.Button(label="Generate from Wallpaper",
                                  valign=Gtk.Align.CENTER)
        if self._wp.lower().endswith(IMAGE_EXT) and os.path.isfile(self._wp):
            self.gen_btn.set_tooltip_text(
                "Fill the rows below with colors picked from the theme's "
                "wallpaper")
        else:
            self.gen_btn.set_sensitive(False)
            self.gen_btn.set_tooltip_text(
                "The theme has no image wallpaper to sample")
        self.gen_btn.connect("clicked", self.generate)
        group.set_header_suffix(self.gen_btn)

        for key, label, sub in EDIT_KEYS:
            row = Adw.ActionRow(title=label, subtitle=sub)
            btn = Gtk.ColorDialogButton(
                dialog=Gtk.ColorDialog(with_alpha=False),
                valign=Gtk.Align.CENTER)
            btn.set_rgba(rgba_from_hex6(conf.get(key, "")))
            btn.connect("notify::rgba",
                        lambda *_a, k=key: self._touched.add(k))
            row.add_suffix(btn)
            row.set_activatable_widget(btn)
            self.buttons[key] = btn
            group.add(row)
        content.append(group)
        toolbar.set_content(content)
        self.set_content(toolbar)

    def generate(self, _btn):
        self.gen_btn.set_sensitive(False)
        run_async(lambda: dominant_palette(self._wp), self._generated)

    def _generated(self, colors):
        self.gen_btn.set_sensitive(True)
        if not colors:
            self.win.toast("Could not read the wallpaper image")
            return
        # set_rgba fires notify::rgba, which marks each key as touched.
        for key, val in colors.items():
            btn = self.buttons.get(key)
            if btn is not None:
                btn.set_rgba(rgba_from_hex6(val))

    def save(self, _btn):
        colors = {k: hex6_from_rgba(self.buttons[k].get_rgba())
                  for k, _l, _s in EDIT_KEYS
                  if k in self._existing or k in self._touched}
        if colors:
            write_conf_palette(self.theme, colors)
        try:
            name = themetools.rename_theme(self.theme,
                                           self.name_row.get_text())
        except OSError as e:
            self.win.toast(f"Rename failed: {e}")
            name = self.theme
        self.on_saved(name)
        self.close()


# ── Cards ─────────────────────────────────────────────────────────────────────

class ThemeCard(Gtk.Box):
    """A Box (not a Button) so the ⋮ MenuButton inside it gets its own
    clicks; the card itself picks the theme via a click gesture."""

    def __init__(self, theme: str, on_pick, menu_model):
        super().__init__()
        self.theme = theme
        self.add_css_class("theme-card")
        self.set_cursor_from_name("pointer")

        click = Gtk.GestureClick()
        click.connect("released", lambda *_: on_pick(theme))
        self.add_controller(click)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                      margin_top=10, margin_bottom=10,
                      margin_start=10, margin_end=10, hexpand=True)

        conf = read_conf(theme)
        wp = conf.get("WALLPAPER", "")
        pic = Gtk.Picture()
        pic.add_css_class("theme-thumb")
        pic.set_size_request(240, 135)
        pic.set_content_fit(Gtk.ContentFit.COVER)
        if wp:
            thumb_texture_async(
                wp, lambda tex, p=pic: p.set_paintable(tex) if tex else None)
        box.append(pic)

        row = Gtk.Box(spacing=8)
        name = Gtk.Label(label=theme.capitalize(), xalign=0)
        name.add_css_class("theme-name")
        row.append(name)
        self.badge = Gtk.Label(label="Active")
        self.badge.add_css_class("active-badge")
        self.badge.set_visible(False)
        row.append(self.badge)
        row.append(Gtk.Box(hexpand=True))
        menu = Gtk.MenuButton(icon_name="view-more-symbolic",
                              menu_model=menu_model,
                              valign=Gtk.Align.CENTER)
        menu.add_css_class("flat")
        menu.set_cursor_from_name("default")
        row.append(menu)
        box.append(row)

        sub = Gtk.Label(label=KNOWN.get(theme, "Custom theme"), xalign=0)
        sub.add_css_class("theme-sub")
        box.append(sub)

        # Palette dots — classes come from the single provider in style.py
        dots = Gtk.Box(spacing=6)
        shown = 0
        for key in PALETTE_KEYS:
            if not conf.get(key):
                continue
            dot = Gtk.Box()
            dot.add_css_class("palette-dot")
            dot.add_css_class(f"dot-{theme}-{key}")
            dots.append(dot)
            shown += 1
        if shown:
            box.append(dots)

        self.append(box)

    def set_active(self, is_active: bool):
        self.badge.set_visible(is_active)
        if is_active:
            self.add_css_class("active-theme")
        else:
            self.remove_css_class("active-theme")


# ── Page ──────────────────────────────────────────────────────────────────────

class ThemesPage(Gtk.Box):
    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.win = win
        self.cards = {}

        group = Gio.SimpleActionGroup()
        for name, cb in (("edit", self.edit_palette),
                         ("duplicate", self.ask_duplicate),
                         ("export", self.export),
                         ("delete", self.ask_delete)):
            act = Gio.SimpleAction.new(name, GLib.VariantType.new("s"))
            act.connect("activate",
                        lambda _a, param, cb=cb: cb(param.get_string()))
            group.add_action(act)
        self.insert_action_group("theme", group)

        imp = Gtk.Button(label="Import Theme…")
        imp.set_tooltip_text("Add a theme from an exported .tar.gz")
        imp.connect("clicked", self.import_theme)
        self.append(ui.action_bar(
            "Click a card to switch — a card's ⋮ menu edits, duplicates, "
            "exports, or deletes it.", imp))

        self.flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE)
        self.flow.set_max_children_per_line(3)
        self.flow.set_min_children_per_line(2)
        self.flow.set_row_spacing(12)
        self.flow.set_column_spacing(12)
        for m in ("top", "bottom", "start", "end"):
            getattr(self.flow, f"set_margin_{m}")(16)
        self.flow.set_valign(Gtk.Align.START)
        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_child(self.flow)
        self.append(scroll)

        self.rebuild()

    def _card_menu(self, theme: str) -> Gio.Menu:
        menu = Gio.Menu()
        menu.append("Edit…", f"theme.edit('{theme}')")
        menu.append("Duplicate…", f"theme.duplicate('{theme}')")
        menu.append("Export…", f"theme.export('{theme}')")
        # Separate section so the destructive item stands apart.
        danger = Gio.Menu()
        danger.append("Delete…", f"theme.delete('{theme}')")
        menu.append_section(None, danger)
        return menu

    def rebuild(self):
        """Repopulate the grid after a theme is added, edited, or removed."""
        self.flow.remove_all()
        self.cards = {}
        for t in ordered_themes():
            card = ThemeCard(t, self.pick, self._card_menu(t))
            self.cards[t] = card
            self.flow.append(card)
        self.refresh()

    def refresh(self):
        current = active_theme()
        self.win.refresh_active_label()
        for name, card in self.cards.items():
            card.set_active(name == current)

    def pick(self, theme):
        def work():
            try:
                switcher.switch(theme)
                return None
            except switcher.SwitchError as e:
                return str(e)

        def done(err):
            if err:
                self.win.toast(err)

        run_async(work, done)
        self.win.theme_switched(theme)
        self.win.toast(f"Switching to {theme}…")
        GLib.timeout_add(1500, lambda: (self.refresh(), GLib.SOURCE_REMOVE)[1])

    def _theme_list_changed(self):
        style.refresh()
        self.rebuild()
        wallpaper = self.win.pages.get("wallpaper")
        if wallpaper is not None:
            wallpaper.refresh_themes()

    # ── Edit ──
    def edit_palette(self, theme):
        ThemeEditor(self.win, theme, self._edit_saved).present()

    def _edit_saved(self, name):
        self._theme_list_changed()
        self.win.toast(f"{name.capitalize()} updated")

    # ── Duplicate ──
    def ask_duplicate(self, theme):
        dialog = Adw.AlertDialog(heading=f"Duplicate {theme.capitalize()}",
                                 body="Name for the new theme:")
        entry = Gtk.Entry(text=f"{theme}-copy", activates_default=True)
        dialog.set_extra_child(entry)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("create", "Duplicate")
        dialog.set_response_appearance("create",
                                       Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("create")
        dialog.connect("response", self._duplicate_response, theme, entry)
        dialog.present(self.win)

    def _duplicate_response(self, _dialog, response, theme, entry):
        if response != "create":
            return
        try:
            name = themetools.duplicate_theme(theme, entry.get_text())
        except OSError as e:
            self.win.toast(f"Duplicate failed: {e}")
            return
        self._theme_list_changed()
        self.win.toast(f"Created {name} — edit its palette from the ⋮ menu")

    # ── Delete ──
    def ask_delete(self, theme):
        if theme == active_theme():
            self.win.toast("Can't delete the active theme — switch away "
                           "first")
            return
        dialog = Adw.AlertDialog(
            heading=f"Delete {theme.capitalize()}?",
            body="The theme directory and its settings are removed "
                 "permanently (wallpapers in ~/Pictures/Wallpapers are "
                 "kept). Export it first to keep a backup.")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("delete", "Delete")
        dialog.set_response_appearance("delete",
                                       Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.connect("response", self._delete_response, theme)
        dialog.present(self.win)

    def _delete_response(self, _dialog, response, theme):
        if response != "delete":
            return
        try:
            themetools.delete_theme(theme)
        except (ValueError, OSError) as e:
            self.win.toast(f"Delete failed: {e}")
            return
        self._theme_list_changed()
        self.win.toast(f"Deleted {theme}")

    # ── Export ──
    def export(self, theme):
        dialog = Gtk.FileDialog(title="Export theme",
                                initial_name=f"{theme}-theme.tar.gz")
        dialog.save(self.win, None,
                    lambda d, res: self._export_done(d, res, theme))

    def _export_done(self, dialog, result, theme):
        try:
            file = dialog.save_finish(result)
        except GLib.Error:
            return
        try:
            themetools.export_theme(theme, file.get_path())
        except OSError as e:
            self.win.toast(f"Export failed: {e}")
            return
        self.win.toast(f"Exported {theme} to {file.get_path()}")

    # ── Import ──
    def import_theme(self, _btn):
        dialog = ui.file_dialog("Import theme", "Theme tarballs",
                                ("*.tar.gz", "*.tgz", "*.tar"))
        dialog.open(self.win, None, self._import_done)

    def _import_done(self, dialog, result):
        try:
            file = dialog.open_finish(result)
        except GLib.Error:
            return
        try:
            name = themetools.import_theme(file.get_path())
        except (tarfile.TarError, ValueError, OSError) as e:
            self.win.toast(f"Import failed: {e}")
            return
        self._theme_list_changed()
        self.win.toast(f"Imported {name}")
