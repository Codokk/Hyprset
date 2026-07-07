# Hyprset roadmap

Feature ideas and improvements, drawn from the Hyprland wiki
(Configuring/*, Hypr Ecosystem/*) and from what KDE System Settings,
GNOME Settings/Tweaks, and Windows Settings/Control Panel do well.

## Deepen existing pages

### Displays
- ~~**Scale** (including fractional) per monitor~~ — done (0.05-step
  SpinRow; hyprctl errors from invalid scales surface as toasts).
- ~~**Mirroring** (`monitor = ..., mirror, DP-1`)~~ — done.
- ~~**Color & HDR**: 10-bit toggle, `bitdepth`, `cm`, `sdrbrightness` /
  `sdrsaturation`~~ — done.
- ~~**Brightness**: backlight via `brightnessctl`, external monitors via
  DDC (`ddcutil`)~~ — done.
- ~~**Night light**: `hyprsunset` temperature + schedule~~ — done
  (writes profiles to `~/.config/hypr/hyprsunset.conf`).
- ~~**"Keep these settings?" revert countdown** after applying a mode
  change~~ — done (15 s auto-revert bar).
- ~~**Docking station detection**~~ — done ("Docked…" dialog; profiles
  keyed by the exact external-monitor set (desc:, not DP-*), stored in
  `docks.json`, auto-applied on detection, with docked extras: built-in
  display off, night light, run-command).

### Input
- **Per-device settings** (wiki: Devices) — `device[name]` sections so a
  gaming mouse and touchpad get different sensitivity.
- **XKB layout picker** with real layout/variant names (parse
  `evdev.xml`) instead of a free-text entry; layout test field.
- **Gestures section**: workspace swipe, fingers, distance, thresholds
  (wiki: Gestures).
- **Cursor**: hyprcursor theme + size picker, `cursor:zoom_factor`,
  inactive timeout (GNOME Tweaks covers cursor theme; wiki: hyprcursor).
- `accel_profile` as a combo (flat/adaptive) rather than free text.

### Appearance
- ~~**Border colors** with a real color picker (`general:col.active_border`,
  gradients + angle), optionally eyedropper via `hyprpicker`.~~ — done
  (GradientRow: per-stop color pickers, angle, live preview strip, and a
  hyprpicker eyedropper when installed).
- ~~**Animation editor**: per-animation tree (windows, workspaces, fade),
  bezier presets with a preview curve (wiki: Animations).~~ — done
  (Animations page: per-leaf enable/speed/curve/style rows grouped by
  family, editable bezier presets with drawn curve previews).
- ~~**Groups**: `group:` + `groupbar:` styling (auto-group, tab bar colors,
  height) — currently entirely unexposed.~~ — done (Window Groups + Group
  Bar groups on the Appearance page).
- ~~**Per-layout options**: dwindle / master / scrolling subpages (wiki:
  Layouts).~~ — done (Layouts page).
- ~~**Blur extras**: noise, contrast, xray, special-workspace blur.~~ —
  done (added to the Appearance Blur group).
- ~~**GTK/icon/font theming** (gsettings): GNOME Tweaks' core feature and a
  natural fit next to the Hyprland look controls.~~ — done (Widgets, Icons
  and Fonts group on the Appearance page).

### Sound
- **Per-application volume mixer** (`wpctl` / pw-dump) — the Windows
  volume mixer feature everyone expects.
- Output **balance** and a **speaker test** button.
- Device **profiles** (HDMI vs. analog) like KDE's audio KCM.

### Networking
- **Wi-Fi network list** with scan/connect/forget (`nmcli`) instead of
  only a status row + external app.
- **VPN** connections list, **airplane mode**, connection details
  (IP, DNS, MAC).

### Accounts
- **Avatar** via AccountsService (shows up in hyprlock/SDDM).
- Autologin toggle.

### Themes / Wallpaper
- ~~**Theme creator/editor**: duplicate an existing theme, edit palette
  with color pickers, import/export as a tarball.~~ *Done — per-card
  ⋮ menu on the Themes page, Import button in its toolbar.*
- Per-monitor wallpapers (hyprpaper supports it; the keyword is already
  per-monitor).

## New pages

- **Keybinds** — searchable list from `hyprctl binds -j`, grouped by
  dispatcher, with conflict detection and an editor writing to the theme.
  Every settings app the size of this one has a shortcuts page (KDE's is
  the model).
- **Window Rules** — `windowrule` editor; "pick a running window" via
  `hyprctl clients -j` to prefill class/title (wiki: Window-Rules).
- **Workspace Rules** — persistent workspaces, bind to monitor,
  per-workspace gaps/borders (wiki: Workspace-Rules).
- **Autostart** — manage `exec-once` lines plus XDG autostart entries;
  Windows Task Manager's Startup page / KDE Autostart KCM.
- **Power & Idle** — `hypridle` timeouts (dim, lock, DPMS, suspend), lid
  switch, power profiles (`powerprofilesctl`), battery status. Windows
  "Power & battery" is the reference.
- **Lock Screen** — `hyprlock` appearance and behavior (wiki: hyprlock).
- **Plugins** — `hyprpm` list/enable/update, like KDE's "Get New Stuff".
- **Environment** — editor for `env =` lines with common presets
  (wiki: Environment-variables) and XWayland toggles (wiki: XWayland).
- **Default apps by file type** — MIME associations beyond the current
  five roles (Control Panel's "file type associations").

## App-wide UX

- **Search** (Ctrl+F) across all pages and rows — the defining feature
  of KDE System Settings and Windows Settings; the schema already gives
  labels/subtitles to index.
- **Highlight non-default values** and per-row "reset to default"
  (KDE highlights changed settings; `hyprctl getoption` knows the
  defaults... via `set: false`? needs a shipped-defaults table).
- **Config snapshots**: back up written files before every change, with
  a "restore previous" — the System Restore instinct, cheap to build
  since all writes already funnel through `confs.py`.
- **Live refresh**: listen on Hyprland's socket2 events so monitor
  hot-plugs and external reloads update pages without reopening.
- **Deep links**: `hyprset --page displays` (like `ms-settings:` URIs /
  `gnome-control-center display`), useful for binding a key or bar
  widget straight to a page.
- **Wiki links per row**: a small "?" opening the relevant wiki section
  — the schema keys map 1:1 to wiki anchors.
- **Raw config escape hatch**: view the generated files
  (hypr-settings.conf, monitors.conf) in-app before applying.
- **Adaptive layout** (`Adw.Breakpoint`) so the window works half-tiled
  — it is a tiling-WM app, it will live at odd sizes.
- Toasts with an **Undo** button where the write is cheap to reverse.

## Engineering

- ~~Package: PKGBUILD (target audience), `hyprset` launcher script,
  install icon + desktop file~~ — done (`makepkg -si` from the repo
  root); AUR upload still open.
- Tests for the pure parsing/writing layer (`confs.py`, schema apply).
- i18n (gettext) once strings settle.
- Consider `hyprland-guiutils` / `hyprsysteminfo` from the ecosystem for
  overlap before building more system-facing pages.
