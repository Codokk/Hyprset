---
name: verify
description: Launch and drive Hyprset to verify changes in the real app
---

# Verifying Hyprset changes

Hyprset is a GTK4/libadwaita app; this machine runs a live Hyprland
session, so it can be launched and screenshotted for real — no xvfb.

## Launch + drive

Write a Python driver that imports the real app and steps through it on
GLib timeouts (widget `set_value`/`set_active`/`emit("clicked")` fire the
same signals user input does):

```python
sys.path.insert(0, "/home/cmkrist/Projects/Hyprset/src")
from hyprset.window import App
app = App()
app.connect("activate", lambda a: GLib.timeout_add(1200, first_step))
app.run([])
```

- `app.get_active_window()` is None until `do_activate` runs — always
  re-check on a timeout, never assume it exists in the activate handler.
- Navigate: `win.nav` rows have `.page_key`; select via
  `win.nav.select_row(row)`. Pages live in `win.pages[key]`.
- Screenshot: find the window in `hyprctl -j clients`
  (class `dev.hyprset.Hyprset`), then
  `grim -g "{x},{y} {w}x{h}" out.png`.
- `Adw.PreferencesPage` has its own internal `Gtk.ScrolledWindow`; to
  scroll a panel, walk its children for the ScrolledWindow — the outer
  page scroller won't move.

## Gotchas on this machine

- Hyprland here uses the **Lua config** (techeron): `hyprctl keyword`
  is rejected with "keyword can't work with non-legacy parsers. Use
  eval." — monitor changes must go through
  `hyprctl eval -- 'hl.monitor({...})'` (displays.py handles both).
- `hl.monitor` eval **merges** onto live state; set every field
  explicitly or old values stick.
- Safe live probes: toggling DP-9 bitdepth 10↔8 is visually invisible
  and cleanly revertible; backlight via `brightnessctl -d amdgpu_bl1`.
  Always restore what you change — this is the user's live desktop.
- `ddcutil` and `hyprsunset` are not installed; those paths degrade to
  insensitive rows (verify the subtitle text, not behavior).
- Clean up test artifacts in `~/.config/techos/docks.json`.
