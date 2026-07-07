"""Wallpaper page: preview live, persist only on "Update Theme".

The theme dropdown only chooses which theme's wallpaper COLLECTION you are
browsing. Clicking a wallpaper always previews/applies it on the ACTIVE
theme — so you can borrow, say, a macOS backdrop for the warhammer theme.
"""

import os

from gi.repository import Gio, GLib, Gtk

from ..confs import active_theme, read_conf, write_conf_wallpaper
from ..paths import IMAGE_EXT, THEMES_DIR, VIDEO_EXT, list_themes
from ..system import apply_wallpaper_live, thumb_texture_async


class WallpaperPage(Gtk.Box):
    """Clicking a wallpaper only previews it on the active theme. Nothing
    touches conf.toml until 'Update Theme' is pressed, so previews naturally
    revert on the next theme switch or login."""

    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.win = win
        self.pending = {}  # active theme -> previewed wallpaper path
        self._gen = 0      # invalidates in-flight thumbnail loads on reload

        bar = Gtk.Box(spacing=8, margin_top=12, margin_bottom=6,
                      margin_start=16, margin_end=16)
        bar.append(Gtk.Label(label="Browse:"))
        self.theme_names = list_themes()
        self.theme_drop = Gtk.DropDown.new_from_strings(self.theme_names)
        self.theme_drop.connect("notify::selected", lambda *_: self.reload())
        bar.append(self.theme_drop)
        bar.append(Gtk.Box(hexpand=True))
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

        self.scroll = Gtk.ScrolledWindow(vexpand=True)
        self.append(self.scroll)

        current = active_theme()
        if current in self.theme_names:
            self.theme_drop.set_selected(self.theme_names.index(current))
        self.reload()

    def _browse_theme(self):
        """The theme whose wallpaper collection is being shown."""
        return self.theme_names[self.theme_drop.get_selected()]

    def refresh_themes(self):
        """Pick up themes duplicated/imported on the Themes page."""
        current = self._browse_theme()
        self.theme_names = list_themes()
        self.theme_drop.set_model(Gtk.StringList.new(self.theme_names))
        if current in self.theme_names:
            self.theme_drop.set_selected(self.theme_names.index(current))

    def reload(self):
        browse_theme = self._browse_theme()
        target = active_theme()
        current_wp = read_conf(target).get("WALLPAPER", "")
        pending = self.pending.get(target)
        wp_dir = os.path.join(THEMES_DIR, browse_theme, "wallpapers")

        self.hint.set_label(
            f"Browsing {browse_theme}'s wallpapers — clicking previews on the "
            f"active theme ({target}) for this session only. Press "
            f"“Update Theme” to keep it.")

        flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE)
        flow.set_max_children_per_line(4)
        flow.set_min_children_per_line(2)
        flow.set_row_spacing(10)
        flow.set_column_spacing(10)
        for m in ("top", "bottom", "start", "end"):
            getattr(flow, f"set_margin_{m}")(16)
        flow.set_valign(Gtk.Align.START)

        files = []
        if os.path.isdir(wp_dir):
            for root, dirs, fns in os.walk(wp_dir):
                dirs[:] = [d for d in dirs if d != ".git"]
                for fn in sorted(fns):
                    if fn.lower().endswith(IMAGE_EXT + VIDEO_EXT):
                        files.append(os.path.join(root, fn))

        # Cards appear immediately with empty pictures; thumbnails stream in
        # from the worker pool. A stale generation means the user changed the
        # dropdown again before these finished — drop those results.
        self._gen += 1
        gen = self._gen
        for path in files:
            btn = Gtk.Button()
            btn.add_css_class("wp-card")
            if path == pending and path != current_wp:
                btn.add_css_class("wp-pending")   # previewed, not saved
            elif path == current_wp:
                btn.add_css_class("wp-current")   # saved in the active theme
            btn.set_has_frame(False)
            if path.lower().endswith(IMAGE_EXT):
                pic = Gtk.Picture()
                pic.set_size_request(190, 107)
                pic.set_content_fit(Gtk.ContentFit.COVER)
                btn.set_child(pic)
                thumb_texture_async(
                    path,
                    lambda tex, p=pic, g=gen: self._thumb_ready(p, tex, g))
            else:
                btn.set_child(Gtk.Label(label="▶ " + os.path.basename(path)))
            btn.set_tooltip_text(os.path.basename(path))
            btn.connect("clicked", lambda _b, p=path: self.pick(p))
            flow.append(btn)

        if not files:
            flow.append(Gtk.Label(
                label=f"No wallpapers in {wp_dir}", margin_top=30))
        self.scroll.set_child(flow)

        has_pending = pending not in (None, current_wp)
        self.update_btn.set_sensitive(has_pending)
        self.revert_btn.set_sensitive(has_pending)
        self.update_btn.set_tooltip_text(
            f"Save the previewed wallpaper into the '{target}' theme"
            if has_pending else "No preview to save")

    def _thumb_ready(self, pic, tex, gen):
        if gen == self._gen and tex is not None:
            pic.set_paintable(tex)

    def browse(self, _btn):
        dialog = Gtk.FileDialog(title="Choose wallpaper")
        f = Gtk.FileFilter()
        f.set_name("Images & video")
        for pat in ("*.png", "*.jpg", "*.jpeg", "*.webp", "*.bmp",
                    "*.mp4", "*.webm", "*.mkv", "*.gif"):
            f.add_pattern(pat)
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(f)
        dialog.set_filters(filters)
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
        self.reload()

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
        self.reload()

    def revert(self, _btn):
        target = active_theme()
        self.pending.pop(target, None)
        saved = read_conf(target).get("WALLPAPER", "")
        if saved and os.path.isfile(saved):
            apply_wallpaper_live(saved, saved.lower().endswith(VIDEO_EXT))
        self.win.toast("Preview discarded")
        self.reload()

    def drop_pending(self, theme):
        """Called when a theme switch re-applies saved config anyway."""
        self.pending.pop(theme, None)
        self.reload()
