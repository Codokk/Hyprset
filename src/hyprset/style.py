"""App CSS. Palette-dot colors for every theme are compiled into ONE provider
installed at startup (the old code added a display-wide provider per dot,
which accumulated dozens of providers).

The provider also skins the app itself from the ACTIVE theme's palette:
[Colors] keys are mapped onto libadwaita's named colors (accent, window,
headerbar, sidebar, card, popover), with the color scheme forced dark or
light to match PRI's luminance so Adwaita's derived shades stay coherent.
Themes without a palette keep stock Adwaita plus the Hyprland brand accent.
"""

from gi.repository import Adw, Gdk, Gtk

from .colorutil import is_hex6, lum, mix
from .confs import active_theme, read_conf
from .paths import PALETTE_KEYS, list_themes

# Component classes use named colors, so they follow the active palette.
CSS = """
.theme-card {
    border-radius: 12px;
    border: 2px solid alpha(@window_fg_color, 0.10);
    background: alpha(@window_fg_color, 0.04);
    transition: all 150ms ease;
}
.theme-card:hover {
    border-color: alpha(@window_fg_color, 0.28);
    background: alpha(@window_fg_color, 0.08);
}
.theme-card.active-theme {
    border-color: @accent_bg_color;
}
.theme-thumb {
    border-radius: 8px;
}
.theme-name {
    font-weight: 700;
    font-size: 15px;
}
.theme-sub {
    font-size: 12px;
    opacity: 0.6;
}
window.mon-indicator-win {
    background: transparent;
}
.mon-indicator {
    background: rgba(18, 18, 22, 0.92);
    border: 3px solid #4285f5;
    border-radius: 16px;
    padding: 18px 34px;
}
.mon-indicator .title {
    font-size: 26px;
    font-weight: 800;
    color: white;
}
.mon-indicator .sub {
    font-size: 13px;
    color: rgba(255, 255, 255, 0.65);
}
/* Border variants match _PALETTE in pages/displays.py */
.mon-indicator.mon-ind-0 { border-color: #4285f5; }
.mon-indicator.mon-ind-1 { border-color: #33c759; }
.mon-indicator.mon-ind-2 { border-color: #f7733b; }
.mon-indicator.mon-ind-3 { border-color: #ba54d4; }
.mon-indicator.mon-ind-4 { border-color: #f5cc33; }
.mon-indicator.mon-ind-5 { border-color: #3db8e6; }
.palette-dot {
    border-radius: 999px;
    border: 1px solid alpha(@window_fg_color, 0.25);
    min-width: 14px;
    min-height: 14px;
}
.active-badge {
    background: @accent_bg_color;
    color: @accent_fg_color;
    border-radius: 999px;
    padding: 2px 10px;
    font-size: 11px;
    font-weight: 700;
}
.wp-card {
    border-radius: 10px;
    border: 2px solid alpha(@window_fg_color, 0.10);
    padding: 4px;
}
.wp-card:hover {
    border-color: alpha(@window_fg_color, 0.32);
}
.wp-card.wp-current {
    border-color: @accent_bg_color;
}
.wp-card.wp-pending {
    border-color: @warning_color;
}
.wp-star {
    padding: 3px;
    margin: 8px;
    border-radius: 999px;
    background: alpha(black, 0.45);
    color: alpha(white, 0.75);
    -gtk-icon-size: 14px;
}
.wp-star:hover {
    color: white;
    background: alpha(black, 0.65);
}
.wp-star.wp-star-on {
    color: @yellow_3;
}
.avatar-btn {
    padding: 0;
    border-radius: 999px;
    background: none;
}
.avatar-btn .avatar-edit {
    border-radius: 999px;
    background: alpha(black, 0.55);
    color: white;
    opacity: 0;
    transition: opacity 150ms ease;
    -gtk-icon-size: 16px;
}
.avatar-btn:hover .avatar-edit {
    opacity: 1;
}
"""

# Hyprland brand cyan — the accent when the active theme has no palette.
_BRAND = {
    "accent_bg_color": "#00a5cc",
    "accent_fg_color": "#ffffff",
    "accent_color": "#35d2ff",
}


# ── Active-theme skin ────────────────────────────────────────────────────────

def _hex(val) -> str:
    """'#RRGGBB' from a palette value, or '' when absent/malformed."""
    return f"#{val}" if is_hex6(val) else ""

def _theme_colors(theme: str) -> tuple:
    """(named_color_overrides, dark) for the theme's palette.

    dark is True/False when the palette defines PRI (forces the matching
    color scheme), None when there is no palette (follow the system).
    Missing keys fall back per-key, so partial palettes still work.
    """
    conf = read_conf(theme)
    pri = _hex(conf.get("PRI"))
    sec = _hex(conf.get("SEC"))
    acc = _hex(conf.get("ACC"))
    txt = _hex(conf.get("TXT"))

    out = {}
    dark = lum(pri) < 0.5 if pri else None

    if acc:
        out["accent_bg_color"] = acc
        out["accent_fg_color"] = \
            "#ffffff" if lum(acc) < 0.55 else "#000000"
        # Standalone accent (links, focused labels) needs contrast against
        # the window background, not against the accent itself.
        if dark is None:
            out["accent_color"] = acc
        else:
            out["accent_color"] = mix(acc, "#ffffff" if dark else "#000000",
                                      0.25)

    if pri:
        fg = txt or ("#f0f0f0" if dark else "#1c1c1c")
        surface = sec or mix(pri, "#ffffff" if dark else "#000000", 0.07)
        out["window_bg_color"] = pri
        out["window_fg_color"] = fg
        out["view_bg_color"] = mix(pri, "#000000", 0.18) if dark \
            else mix(pri, "#ffffff", 0.55)
        out["view_fg_color"] = fg
        out["headerbar_bg_color"] = surface
        out["headerbar_fg_color"] = fg
        out["headerbar_backdrop_color"] = mix(surface, pri, 0.5)
        out["sidebar_bg_color"] = surface
        out["sidebar_fg_color"] = fg
        out["sidebar_backdrop_color"] = mix(surface, pri, 0.5)
        out["card_bg_color"] = surface
        out["card_fg_color"] = fg
        popover = mix(surface, "#ffffff", 0.06) if dark else "#ffffff"
        out["popover_bg_color"] = popover
        out["popover_fg_color"] = fg
        out["dialog_bg_color"] = popover
        out["dialog_fg_color"] = fg

    return out, dark


def _build_css(theme: str) -> tuple:
    """(full provider CSS, dark) for the given active theme."""
    colors, dark = _theme_colors(theme)
    merged = dict(_BRAND)
    merged.update(colors)
    defines = "\n".join(f"@define-color {name} {value};"
                        for name, value in merged.items())
    return "\n".join([defines, CSS, palette_css()]), dark


def palette_css() -> str:
    rules = []
    for theme in list_themes():
        conf = read_conf(theme)
        for key in PALETTE_KEYS:
            val = conf.get(key)
            if is_hex6(val):
                rules.append(f".dot-{theme}-{key} {{ background: #{val}; }}")
    return "\n".join(rules)


# ── Provider install / refresh ───────────────────────────────────────────────

_provider = None


def _apply(theme: str):
    css, dark = _build_css(theme)
    _provider.load_from_data(css.encode())
    manager = Adw.StyleManager.get_default()
    if dark is None:
        manager.set_color_scheme(Adw.ColorScheme.DEFAULT)
    else:
        manager.set_color_scheme(Adw.ColorScheme.FORCE_DARK if dark
                                 else Adw.ColorScheme.FORCE_LIGHT)


def install(display: Gdk.Display):
    global _provider
    _provider = Gtk.CssProvider()
    Gtk.StyleContext.add_provider_for_display(
        display, _provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    _apply(active_theme())


def refresh(theme: str = None):
    """Re-skin after a theme switch, palette edit, or theme import.

    theme: the theme to skin for. On a switch the .active-theme file on
    disk is written by the switch script a moment later, so the caller
    passes the target theme instead of relying on active_theme().
    """
    if _provider:
        _apply(theme or active_theme())
