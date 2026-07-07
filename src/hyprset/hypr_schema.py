"""Declarative catalog of Hyprland options.

Each entry: (option_key, label, subtitle, kind, extra)
  kind "int"   → SpinRow;   extra = (min, max, step)
  kind "float" → SpinRow;   extra = (min, max, step)  (2 decimals)
  kind "bool"  → SwitchRow
  kind "combo" → ComboRow;  extra = list of choices. Ints apply as the
                             selected index, strings as the choice itself,
                             ("label", value) tuples as the value.
  kind "text"  → EntryRow with apply button
  kind "gradient" → GradientRow (color stops + angle)
  kind "color"    → ColorRow (single 0xAARRGGBB color)

Keys are hyprctl-style ("section:sub:option"). Options that this Hyprland
build doesn't know (getoption fails) are skipped automatically, so the
schema can stay ahead of or behind the installed version safely.

HYPRLAND_SCHEMA feeds the Appearance page, INPUT_SCHEMA the Input page,
LAYOUT_SCHEMA the Layouts page; all persist into the same per-theme
hypr-settings.conf.
"""

HYPRLAND_SCHEMA = [
    ("General", "Gaps, borders and layout", [
        ("general:gaps_in",          "Inner gaps",        "Between windows",            "int",   (0, 50, 1)),
        ("general:gaps_out",         "Outer gaps",        "Between windows and screen edges", "int", (0, 100, 1)),
        ("general:border_size",      "Border size",       "Window border thickness (px)", "int", (0, 12, 1)),
        ("general:resize_on_border", "Resize on border",  "Drag window borders to resize", "bool", None),
        ("general:layout",           "Tiling layout",     None,                         "combo", ["dwindle", "master", "scrolling", "monocle"]),
    ]),
    ("Borders", "Window border colors", [
        ("general:col.active_border",   "Active border",   "Focused window border",   "gradient", None),
        ("general:col.inactive_border", "Inactive border", "Unfocused window border", "gradient", None),
    ]),
    ("Decoration", "Rounding and opacity", [
        ("decoration:rounding",         "Corner rounding",   "Window corner radius (px)", "int",   (0, 30, 1)),
        ("decoration:active_opacity",   "Active opacity",    "Focused window opacity",    "float", (0.3, 1.0, 0.05)),
        ("decoration:inactive_opacity", "Inactive opacity",  "Unfocused window opacity",  "float", (0.3, 1.0, 0.05)),
        ("decoration:dim_inactive",     "Dim inactive",      "Darken unfocused windows",  "bool",  None),
        ("decoration:dim_strength",     "Dim strength",      None,                        "float", (0.0, 1.0, 0.05)),
    ]),
    ("Shadows", None, [
        ("decoration:shadow:enabled",      "Shadows",       None,                    "bool", None),
        ("decoration:shadow:range",        "Shadow range",  "Size/softness (px)",    "int",  (0, 60, 1)),
        ("decoration:shadow:render_power", "Shadow falloff", "Higher = sharper edge", "int",  (1, 4, 1)),
    ]),
    ("Blur", "Background blur behind translucent surfaces", [
        ("decoration:blur:enabled",  "Blur",          None,                        "bool",  None),
        ("decoration:blur:size",     "Blur size",     "Radius per pass",           "int",   (1, 20, 1)),
        ("decoration:blur:passes",   "Blur passes",   "More passes = smoother, slower", "int", (1, 4, 1)),
        ("decoration:blur:vibrancy", "Vibrancy",      "Color saturation boost",    "float", (0.0, 1.0, 0.05)),
        ("decoration:blur:noise",    "Noise",         "Film grain over the blur",  "float", (0.0, 1.0, 0.01)),
        ("decoration:blur:contrast", "Contrast",      None,                        "float", (0.0, 2.0, 0.05)),
        ("decoration:blur:brightness", "Brightness",  None,                        "float", (0.0, 2.0, 0.05)),
        ("decoration:blur:xray",     "X-ray",         "Blur shows the wallpaper, not the windows behind", "bool", None),
        ("decoration:blur:special",  "Blur special workspace", "Blur behind the special workspace", "bool", None),
        ("decoration:blur:ignore_opacity", "Ignore opacity", "Blur behind transparent surfaces regardless of their opacity", "bool", None),
    ]),
    ("Window Groups", "Tabbed window groups", [
        ("group:auto_group",          "Auto group",            "New windows join the focused group", "bool", None),
        ("group:col.border_active",   "Active group border",   None, "gradient", None),
        ("group:col.border_inactive", "Inactive group border", None, "gradient", None),
    ]),
    ("Group Bar", "The tab bar shown on grouped windows", [
        ("group:groupbar:enabled",       "Group bar",       None,                  "bool", None),
        ("group:groupbar:height",        "Height",          "Tab bar height (px)", "int",  (3, 40, 1)),
        ("group:groupbar:render_titles", "Show titles",     "Window titles inside the tabs", "bool", None),
        ("group:groupbar:font_size",     "Title font size", None,                  "int",  (6, 24, 1)),
        ("group:groupbar:gradients",     "Tab gradients",   "Draw the tabs with gradients", "bool", None),
        ("group:groupbar:text_color",    "Title color",     None,                  "color", None),
        ("group:groupbar:col.active",    "Active tab",      None,                  "gradient", None),
        ("group:groupbar:col.inactive",  "Inactive tab",    None,                  "gradient", None),
    ]),
    ("Misc", None, [
        ("misc:disable_hyprland_logo", "Hide Hyprland logo", "No logo on empty workspaces", "bool", None),
        ("misc:focus_on_activate",     "Focus on activate",  "Apps requesting attention grab focus", "bool", None),
    ]),
]

LAYOUT_SCHEMA = [
    ("Dwindle", "Binary-split tiling (the default layout)", [
        ("dwindle:force_split",            "Split direction",        None, "combo", [("Follow the mouse", 0), ("Always left/top", 1), ("Always right/bottom", 2)]),
        ("dwindle:preserve_split",         "Preserve split",         "Keep the split direction when windows close", "bool", None),
        ("dwindle:smart_split",            "Smart split",            "Split direction from the cursor's position in the window", "bool", None),
        ("dwindle:split_width_multiplier", "Split width multiplier", "Bias for the first split's size", "float", (0.1, 3.0, 0.05)),
        ("dwindle:pseudotile",             "Pseudotiling",           "Pseudotiled windows keep their floating size", "bool", None),
    ]),
    ("Master", "One master window plus a stack of slaves", [
        ("master:new_status",  "New window role", "Where newly opened windows go", "combo", ["master", "slave", "inherit"]),
        ("master:new_on_top",  "New on top",      "New windows join the top of the stack", "bool", None),
        ("master:mfact",       "Master area",     "Fraction of the screen for the master window", "float", (0.05, 0.95, 0.05)),
        ("master:orientation", "Master position", None, "combo", ["left", "right", "top", "bottom", "center"]),
    ]),
    ("Scrolling", "An endless horizontal strip of columns", [
        ("scrolling:column_width",             "Column width", "Default width as a fraction of the screen", "float", (0.1, 1.0, 0.05)),
        ("scrolling:fullscreen_on_one_column", "Fullscreen single column", "A lone column fills the whole screen", "bool", None),
    ]),
]

ACCEL_PROFILES = [("Device default", ""), ("Flat", "flat"), ("Adaptive", "adaptive")]

INPUT_SCHEMA = [
    ("Keyboard", None, [
        ("input:repeat_rate",   "Key repeat rate",   "Repeats per second",    "int",   (5, 100, 1)),
        ("input:repeat_delay",  "Key repeat delay",  "Before repeat starts (ms)", "int", (100, 2000, 25)),
        ("input:numlock_by_default", "Numlock on start", None, "bool", None),
    ]),
    ("Mouse", None, [
        ("input:follow_mouse",  "Focus follows mouse", None, "combo",
         ["0 · click to focus", "1 · follow mouse", "2 · click focuses keyboard", "3 · hover only"]),
        ("input:sensitivity",   "Mouse sensitivity", "-1.0 to 1.0",           "float", (-1.0, 1.0, 0.1)),
        ("input:accel_profile", "Acceleration profile", "Flat disables pointer acceleration", "combo", ACCEL_PROFILES),
        ("input:left_handed",   "Left handed",       "Swap mouse buttons",    "bool", None),
    ]),
    ("Touchpad", None, [
        ("input:touchpad:natural_scroll", "Natural scrolling", None, "bool", None),
        ("input:touchpad:tap_to_click",   "Tap to click",      None, "bool", None),
        ("input:touchpad:disable_while_typing", "Disable while typing", None, "bool", None),
        ("input:touchpad:scroll_factor",  "Scroll speed",      "Multiplier",  "float", (0.1, 3.0, 0.1)),
    ]),
]

# Swipe tuning rows appended to the Input page's custom Gestures group; the
# gesture itself (on/off + finger count) is the `gesture` keyword, not an
# option, so the page manages it outside this schema.
GESTURE_OPTIONS = [
    ("gestures:workspace_swipe_distance",           "Swipe distance",     "Touchpad travel for a full swipe (px)", "int",   (100, 1000, 25)),
    ("gestures:workspace_swipe_cancel_ratio",       "Cancel threshold",   "Fraction to swipe before it commits",   "float", (0.0, 1.0, 0.05)),
    ("gestures:workspace_swipe_min_speed_to_force", "Force speed",        "Speed that overrides the threshold (0 = off)", "int", (0, 200, 5)),
    ("gestures:workspace_swipe_create_new",         "Swipe to new workspace", "Swiping past the last workspace creates one", "bool", None),
    ("gestures:workspace_swipe_forever",            "Endless swipe",      "Keep switching while swiping",          "bool",  None),
]

# Cursor option rows appended to the Input page's custom Cursor group
# (after the hyprcursor theme + size pickers).
CURSOR_OPTIONS = [
    ("cursor:zoom_factor",      "Zoom factor",        "Magnify around the cursor", "float", (1.0, 5.0, 0.1)),
    ("cursor:inactive_timeout", "Hide when inactive", "Seconds until an idle cursor hides (0 = never)", "int", (0, 120, 1)),
]
