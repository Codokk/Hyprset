"""Color conversions shared by the color widgets, theme editor, lock
screen and app styling.

Hex strings carry no '#' unless the docstring says otherwise; Gdk.RGBA is
the interchange type for widgets. The three hex layouts in play:
  AARRGGBB — Hyprland option/gradient order
  RRGGBBAA — the rgba(...) argument order (hyprlock, hl.config)
  RRGGBB   — theme palettes (conf.toml)
"""

from gi.repository import Gdk


def _rgba(r, g, b, a=255) -> Gdk.RGBA:
    c = Gdk.RGBA()
    c.red, c.green, c.blue, c.alpha = r / 255, g / 255, b / 255, a / 255
    return c


def rgba_from_argb(tok: str) -> Gdk.RGBA:
    """Gdk.RGBA from an 8-digit AARRGGBB hex string."""
    a, r, g, b = (int(tok[i:i + 2], 16) for i in (0, 2, 4, 6))
    return _rgba(r, g, b, a)


def rgba_from_hex8(tok: str) -> Gdk.RGBA:
    """Gdk.RGBA from an 8-digit RRGGBBAA hex string."""
    r, g, b, a = (int(tok[i:i + 2], 16) for i in (0, 2, 4, 6))
    return _rgba(r, g, b, a)


def rgba_from_hex6(val: str) -> Gdk.RGBA:
    """Gdk.RGBA from a 6-digit RRGGBB hex string; neutral gray when the
    value is absent or malformed (a palette key the theme doesn't set)."""
    rgba = Gdk.RGBA()
    if not (val and rgba.parse("#" + val)):
        rgba.parse("#808080")
    return rgba


def hex8_from_rgba(c) -> str:
    """'RRGGBBAA' hex (the rgba(...) argument order) from a Gdk.RGBA."""
    return "%02X%02X%02X%02X" % (round(c.red * 255), round(c.green * 255),
                                 round(c.blue * 255), round(c.alpha * 255))


def hex6_from_rgba(c) -> str:
    """'RRGGBB' hex (theme palette form) from a Gdk.RGBA."""
    return "%02X%02X%02X" % (round(c.red * 255), round(c.green * 255),
                             round(c.blue * 255))


def is_hex6(val) -> bool:
    """True for a well-formed bare RRGGBB palette value."""
    return bool(val) and len(val) == 6 and \
        all(ch in "0123456789abcdefABCDEF" for ch in val)


# ── '#RRGGBB' math (styling) ─────────────────────────────────────────────────

def _rgb(h: str) -> tuple:
    return tuple(int(h[i:i + 2], 16) / 255 for i in (1, 3, 5))


def lum(h: str) -> float:
    """Relative luminance of a '#RRGGBB' color (0 dark .. 1 light)."""
    r, g, b = _rgb(h)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def mix(h1: str, h2: str, t: float) -> str:
    """Blend '#RRGGBB' h1 toward h2 by t (0..1)."""
    c1, c2 = _rgb(h1), _rgb(h2)
    return "#%02x%02x%02x" % tuple(
        round((a + (b - a) * t) * 255) for a, b in zip(c1, c2))
