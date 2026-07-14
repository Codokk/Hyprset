"""Wallpaper page: preview live, persist only on "Update Theme".

Wallpapers live in shared directories (~/Pictures/Wallpapers and
~/Videos/Wallpapers by default, configurable) instead of per-theme
collections. Favorites are saved per theme in its conf.toml and sort to
the top of the grid. Clicking a wallpaper always previews/applies it on
the ACTIVE theme.

The shared collection is 1000+ files, so the grid is a virtualized
Gtk.GridView over a ListStore: cells are recycled, thumbnails decode in
the worker pool only for cells actually bound, and the directory scan
runs off the main thread.
"""

import os

from gi.repository import Gio, GLib, GObject, Gtk

from .. import ui
from ..confs import (active_theme, read_conf, read_conf_favorites,
                     read_wallpaper_dirs, write_conf_favorites,
                     write_conf_wallpaper, write_wallpaper_dirs)
from ..paths import IMAGE_EXT, VIDEO_EXT
from ..system import apply_wallpaper_live, run_async, thumb_texture_async


class WpItem(GObject.Object):
    path = GObject.Property(type=str, default="")

    def __init__(self, path):
        super().__init__()
        self.props.path = path


class WallpaperPage(Gtk.Box):
    """Clicking a wallpaper only previews it on the active theme. Nothing
    touches conf.toml until 'Update Theme' is pressed, so previews naturally
    revert on the next theme switch or login. Starring persists immediately
    (it's a bookmark, not a wallpaper change)."""

    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.win = win
        self.pending = {}   # active theme -> previewed wallpaper path
        self._gen = 0       # invalidates in-flight scans
        self._files = []    # last scan result, unordered
        self._favs = []     # active theme's favorites (existing files)
        self._current = ""  # active theme's saved wallpaper

        bar = Gtk.Box(spacing=8, margin_top=12, margin_bottom=6,
                      margin_start=16, margin_end=16)
        bar.append(Gtk.Box(hexpand=True))
        folder = Gtk.Button(label="Wallpaper Folder…")
        folder.set_tooltip_text(
            "Choose the directory the grid is built from (edit "
            "wallpaper-dirs.conf in the Hyprset data dir to scan several)")
        folder.connect("clicked", self.choose_folder)
        bar.append(folder)
        browse = Gtk.Button(label="Browse files…")
        browse.connect("clicked", self.browse)
        bar.append(browse)
        self.revert_btn = Gtk.Button(label="Revert")
        self.revert_btn.set_sensitive(False)
        self.revert_btn.set_tooltip_text(
            "Discard the preview and restore the active theme's saved "
            "wallpaper")
        self.revert_btn.connect("clicked", self.revert)
        bar.append(self.revert_btn)
        self.update_btn = Gtk.Button(label="Update Theme")
        self.update_btn.add_css_class("suggested-action")
        self.update_btn.set_sensitive(False)
        self.update_btn.connect("clicked", self.persist)
        bar.append(self.update_btn)
        self.append(bar)

        self.hint = Gtk.Label(xalign=0, margin_start=16, margin_bottom=6,
                              wrap=True)
        self.hint.add_css_class("theme-sub")
        self.append(self.hint)

        self.store = Gio.ListStore(item_type=WpItem)
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._cell_setup)
        factory.connect("bind", self._cell_bind)
        self.grid = Gtk.GridView(model=Gtk.NoSelection(model=self.store),
                                 factory=factory)
        self.grid.set_min_columns(2)
        self.grid.set_max_columns(4)
        self.grid.set_single_click_activate(True)
        self.grid.connect("activate", self._activated)
        for m in ("top", "bottom", "start", "end"):
            getattr(self.grid, f"set_margin_{m}")(12)

        self.scroll = Gtk.ScrolledWindow(vexpand=True)
        self.scroll.set_child(self.grid)
        self.append(self.scroll)
        self.reload()

    def refresh_themes(self):
        """Active theme changed (switch/duplicate/delete on the Themes
        page): favorites and the current marker move with it."""
        self.reload()

    # ── Scanning / model ─────────────────────────────────────────────────

    def reload(self):
        """Rescan the wallpaper dirs off the main thread and rebuild the
        model (favorites first)."""
        dirs = read_wallpaper_dirs()
        self._gen += 1
        gen = self._gen

        def scan():
            files = []
            for wp_dir in dirs:
                if not os.path.isdir(wp_dir):
                    continue
                for root, subdirs, fns in os.walk(wp_dir):
                    subdirs[:] = sorted(d for d in subdirs
                                        if not d.startswith("."))
                    for fn in sorted(fns):
                        if fn.lower().endswith(IMAGE_EXT + VIDEO_EXT):
                            files.append(os.path.join(root, fn))
            return files

        run_async(scan, lambda files: self._scanned(files, dirs, gen))

    def _scanned(self, files, dirs, gen):
        if gen != self._gen:
            return
        self._files = files or []
        self.hint.set_label(
            f"Showing {', '.join(dirs)} ({len(self._files)} wallpapers) — "
            f"clicking previews on the active theme for this session only. "
            f"Press “Update Theme” to keep it; ★ pins a favorite to the "
            f"top for this theme.")
        self._rebuild_model()

    def _rebuild_model(self):
        """Refresh state and reorder the model: favorites, then the rest.
        Only visible cells rebind, so this is cheap even at 1000+ items."""
        target = active_theme()
        self._current = read_conf(target).get("WALLPAPER", "")
        self._favs = [p for p in read_conf_favorites(target)
                      if os.path.isfile(p)]
        fav_set = set(self._favs)
        # A starred file picked via "Browse files…" outside the scanned
        # dirs still shows (at the top, like any favorite).
        ordered = self._favs + [p for p in self._files if p not in fav_set]
        self.store.splice(0, self.store.get_n_items(),
                          [WpItem(p) for p in ordered])

        pending = self.pending.get(target)
        has_pending = pending not in (None, self._current)
        self.update_btn.set_sensitive(has_pending)
        self.revert_btn.set_sensitive(has_pending)
        self.update_btn.set_tooltip_text(
            f"Save the previewed wallpaper into the '{target}' theme"
            if has_pending else "No preview to save")

    # ── Cells ────────────────────────────────────────────────────────────

    def _cell_setup(self, _factory, item):
        pic = Gtk.Picture()
        pic.set_size_request(190, 107)
        pic.set_content_fit(Gtk.ContentFit.COVER)
        name = Gtk.Label(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER,
                         visible=False, wrap=True)
        star = Gtk.Button(halign=Gtk.Align.END, valign=Gtk.Align.START)
        star.add_css_class("wp-star")
        star.set_has_frame(False)
        star.connect("clicked", self._star_clicked, item)
        overlay = Gtk.Overlay()
        overlay.add_css_class("wp-card")
        overlay.set_child(pic)
        overlay.add_overlay(name)
        overlay.add_overlay(star)
        item.set_child(overlay)
        item.pic, item.name, item.star = pic, name, star

    def _cell_bind(self, _factory, item):
        path = item.get_item().props.path
        overlay, pic, name, star = item.get_child(), item.pic, \
            item.name, item.star
        overlay.set_tooltip_text(os.path.basename(path))

        overlay.remove_css_class("wp-pending")
        overlay.remove_css_class("wp-current")
        pending = self.pending.get(active_theme())
        if path == pending and path != self._current:
            overlay.add_css_class("wp-pending")   # previewed, not saved
        elif path == self._current:
            overlay.add_css_class("wp-current")   # saved in active theme

        fav = path in self._favs
        star.set_icon_name("starred-symbolic" if fav
                           else "non-starred-symbolic")
        (star.add_css_class if fav else star.remove_css_class)("wp-star-on")
        star.set_tooltip_text("Remove from favorites" if fav
                              else "Add to this theme's favorites")

        pic.set_paintable(None)
        if path.lower().endswith(IMAGE_EXT):
            name.set_visible(False)
            # The cell recycles: only apply the texture if this cell still
            # shows the path it was requested for.
            pic._want = path
            thumb_texture_async(
                path, lambda tex, p=pic, w=path: self._thumb_ready(p, tex, w))
        else:
            pic._want = None
            name.set_label("▶ " + os.path.basename(path))
            name.set_visible(True)

    def _thumb_ready(self, pic, tex, want):
        if getattr(pic, "_want", None) == want and tex is not None:
            pic.set_paintable(tex)

    def _refresh_cells(self):
        """Rebind visible cells so current/pending borders and stars track
        state changes without rebuilding the model."""
        n = self.store.get_n_items()
        if n:
            self.store.items_changed(0, n, n)

    def _activated(self, _grid, position):
        self.pick(self.store.get_item(position).props.path)

    def _star_clicked(self, _btn, item):
        if item.get_item() is not None:
            self.toggle_favorite(item.get_item().props.path)

    # ── Actions ──────────────────────────────────────────────────────────

    def toggle_favorite(self, path):
        target = active_theme()
        favorites = read_conf_favorites(target)
        if path in favorites:
            favorites.remove(path)
        else:
            favorites.append(path)
        write_conf_favorites(target, favorites)
        self._rebuild_model()

    def choose_folder(self, _btn):
        dialog = Gtk.FileDialog(title="Choose wallpaper folder")
        dialog.select_folder(self.win, None, self._folder_chosen)

    def _folder_chosen(self, dialog, result):
        try:
            folder = dialog.select_folder_finish(result)
        except GLib.Error:
            return
        if folder and folder.get_path():
            write_wallpaper_dirs([folder.get_path()])
            self.win.toast(f"Wallpaper folder set to {folder.get_path()}")
            self.reload()

    def browse(self, _btn):
        dialog = ui.file_dialog("Choose wallpaper", "Images & video",
                                ["*" + e for e in IMAGE_EXT + VIDEO_EXT])
        dialog.open(self.win, None, self._browsed)

    def _browsed(self, dialog, result):
        try:
            file = dialog.open_finish(result)
        except GLib.Error:
            return
        if file:
            self.pick(file.get_path())

    def pick(self, path):
        target = active_theme()
        self.pending[target] = path
        apply_wallpaper_live(path, path.lower().endswith(VIDEO_EXT))
        self.win.toast(
            f"Previewing on {target} — press “Update Theme” to keep it")
        has_pending = path != self._current
        self.update_btn.set_sensitive(has_pending)
        self.revert_btn.set_sensitive(has_pending)
        self._refresh_cells()

    def persist(self, _btn):
        target = active_theme()
        path = self.pending.get(target)
        if not path:
            return
        write_conf_wallpaper(target, path, path.lower().endswith(VIDEO_EXT))
        del self.pending[target]
        self.win.toast(f"{target.capitalize()} theme updated")
        self.win.refresh_active_label()
        themes = self.win.pages.get("themes")
        if themes is not None:
            themes.rebuild()
        self._rebuild_model()

    def revert(self, _btn):
        target = active_theme()
        self.pending.pop(target, None)
        saved = read_conf(target).get("WALLPAPER", "")
        if saved and os.path.isfile(saved):
            apply_wallpaper_live(saved, saved.lower().endswith(VIDEO_EXT))
        self.win.toast("Preview discarded")
        self._rebuild_model()

    def drop_pending(self, theme):
        """Called when a theme switch re-applies saved config anyway."""
        self.pending.pop(theme, None)
        self._rebuild_model()
