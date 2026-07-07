# Hyprset Style Guide

The purpose of this document is to ensure consistency across the project. All existing and new code in this codebase should follow these guidelines. 

## Module layout

Every module opens with a one-line (occasionally two-paragraph) docstring
stating what the file is for. Add a second paragraph only to record a
non-obvious constraint or a bug the current design avoids — not to restate
the module's contents.

```python
"""Shell/hyprctl helpers, live wallpaper application, thumbnail cache."""
```

Import order, blank-line separated:

1. stdlib (`os`, `json`, `re`, `subprocess`, ...)
2. `gi.repository` imports (`from gi.repository import Adw, Gdk, Gtk`)
3. package-relative imports (`from ..confs import ...`, `from .settings_base import ...`)

```python
import json
import re

from gi.repository import Adw, GLib, Gtk, Pango, PangoCairo

from ..confs import active_theme, write_monitor_conf
from ..system import sh
```

Module-level constants (`TRANSFORMS`, `PALETTE_KEYS`, `_SNAP_PX`) go right
after imports, before any function or class.

## Section banners

Inside a file with more than one logical section (helpers, a widget class,
a page class), mark the boundary with an em-dash banner padded to 80
columns:

```python
# ── Canvas ────────────────────────────────────────────────────────────────────
```

One file = one topic, so most files don't need banners at all (`input.py`,
`appearance.py`). Reach for them once a file mixes free functions with a
class, or a class has distinct phases (construction / drawing / drag
handling), as in `pages/displays.py`.

## Naming

- Module-level helpers not meant for import elsewhere are prefixed `_`
  (`_get_monitors`, `_signal_icon`).
- Instance attributes and methods private to a class are prefixed `_`
  (`self._loading`, `self._update_buttons`). Attributes another object is
  expected to read (`self.win`, `self.pending`, `self.rows`) are not.
- GTK signal handlers take the widget/event args the signal defines even
  when unused — name unused ones `_btn`, `_row`, `_p`, `_area`, matching
  what they are, not a generic `_`.
- Booleans read like predicates without a `get_`/`is_` prefix clutter:
  `_wifi_enabled()`, `_bt_powered()`.

## Line length and wrapping

Target 79 columns for code and prose; the 80-column banners are the one
deliberate exception. `hypr_schema.py` is also exempt — it's a declarative
table where keeping each tuple on one line makes the columns scannable,
which matters more there than the limit.

When a call needs to wrap, hang the continuation under the first argument
(not a fixed 4-space indent):

```python
box = Gtk.Box(spacing=10, margin_top=8, margin_bottom=8,
              margin_start=6, margin_end=6)
```

Prefer breaking at the outermost comma before shortening strings or adding
backslashes.

## Comments

Default to none. Add one only when it carries information the code can't:
a hidden constraint, the reason a workaround exists, or a warning about a
past bug. The header comment on `pages/system.py`'s thumbnail cache
(`_thumb_pool` section) is the model to follow — it explains *why* decoding
happens off the GTK thread, not *that* it does.

Do not add comments that restate the next line, reference "the fix" for a
task, or describe what a well-named function already says.

## Error handling

File and subprocess I/O that can plausibly fail (missing conf file, no
`hyprctl` running yet) catches narrowly and degrades to an empty/default
value — never a bare `except:` and never a try/except around code that
can't actually raise:

```python
try:
    return open(ACTIVE_FILE).read().strip()
except OSError:
    return ""
```

`system.sh()` is the single choke point for synchronous subprocess calls
(`subprocess.run(cmd, capture_output=True, text=True)`); use it instead of
calling `subprocess.run` directly so timeouts/encoding stay uniform. Use
raw `subprocess.Popen` only for fire-and-forget launches (opening an
external app, starting `mpvpaper`) that the caller doesn't wait on.

## GTK widget construction

Build a widget, set the properties the constructor didn't take, connect
its signal, then append it — in that order, one widget per paragraph:

```python
self.revert_btn = Gtk.Button(label="Revert")
self.revert_btn.set_sensitive(False)
self.revert_btn.set_tooltip_text("Reload Hyprland config, discarding session tweaks")
self.revert_btn.connect("clicked", self.revert)
bar.append(self.revert_btn)
```

Constructor keyword args are fine for anything the widget's `__init__`
actually accepts (`Gtk.Box(spacing=8, margin_top=12)`); don't chain
`set_*` calls for properties the constructor already exposes.

Pages are `Gtk.Box`/`Gtk.ScrolledWindow`/`Adw.PreferencesPage` subclasses
that take `win` (the `HyprsetWindow`) as their only required constructor
argument and store it as `self.win`, so any page can call
`self.win.toast(...)` or reach sibling pages via `self.win.pages[...]`.

## State and change tracking

Pages that stage edits before persisting them follow one pattern
throughout (`settings_base.py`, `displays.py`, `wallpaper.py`):

- a `pending` dict/set holding uncommitted changes
- an `_update_buttons()` method that enables/disables Update/Revert based
  on whether `pending` is non-empty
- a `_loading` (or `_block`) guard flag set around programmatic widget
  updates, so `notify::*` handlers triggered by *code* don't get treated
  as *user* edits

Reuse this shape for new staged-edit pages rather than inventing another
one.

## Callback contracts

When a class takes callbacks in its constructor, document their signature
in the class or `__init__` docstring, not inline at each call site:

```python
class DisplayCanvas(Gtk.DrawingArea):
    def __init__(self, states, on_moved, on_selected):
        """
        states:      {name: state_dict} shared with DisplaysPage
        on_moved:    callback(name, new_x, new_y) when drag ends
        on_selected: callback(name) when a monitor is clicked or dragged
        """
```

## Type hints

Used on free functions with a non-obvious return shape, with plain
built-in names (`-> dict`, `-> list`, `theme: str`), not parameterized
generics. Skip them on GTK signal handlers and other methods whose
signature is dictated by the widget/signal — the win from annotating
`def _emit(self, _row, _):` is near zero.

## What not to do

- Don't add a new abstraction (base class, config schema, plugin system)
  for a single page's needs — `SchemaSettingsPage` earned its abstraction
  by serving three schema-driven pages (`appearance`, `input`, and
  anything future using `hypr_schema.py`); a one-off page stays a plain
  `Gtk.Box`/`Adw.PreferencesPage` subclass.
- Don't introduce a formatter/linter config or reformat files wholesale —
  match the surrounding hand-formatted style instead.
- Don't add validation or exception handling for states the GTK/hyprctl
  contract already rules out.
