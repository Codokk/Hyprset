---
name: rice-to-theme
description: Find a Hyprland rice/dotfiles repo on GitHub, convert it into a self-contained TechOS theme, and verify it in nested Hyprland before applying live. Use for "convert this rice", "import these dotfiles as a theme", "make a theme from <repo>", or "test this theme".
---

# Converting a Hyprland rice into a TechOS theme

A theme is a directory under `~/.config/techos/themes/<name>/` applied by
`~/.config/techos/scripts/switch-theme.sh`. The hard requirement is
**independence**: switching themes must leave zero trace of the previous
one — if a theme has no rofi config, rofi must never run while another
theme is active.

## 1. Find and mine the repo

- Search: `gh search repos "hyprland dotfiles" --sort stars` or WebSearch
  ("hyprland rice github <aesthetic>"). If the user gave a URL, use it.
- Shallow-clone into the scratchpad. Inventory: `hypr/`, `waybar/`,
  `rofi/` (or wofi/fuzzel), `swaync/`/`dunst/`/`mako/`, wallpapers (often
  `walls/`, `look/`, `assets/`, or a lockscreen PNG in `hypr/`).
- READ the README screenshots (Read tool renders images) — they tell you
  the real aesthetic and which bar/launcher the rice actually uses.
- Identify the palette. It's usually a named scheme (catppuccin, gruvbox,
  nord, ayu, rosé pine) declared in waybar/rofi CSS `@define-color`
  blocks or the kitty theme. Screenshots ≠ wallpapers: repo "preview"
  images usually have windows in them; pick clean art only.

## 2. Theme anatomy (what switch-theme.sh consumes)

```
themes/<name>/
  conf.toml          required: [Colors] PRI/SEC/ACC/ACC2/TXT/TXT2 (hex, no #),
                     optional [Colors.Dark]/[Colors.Light], [Wallpaper]
                     WP_TYPE="Static"|"Animated", WALLPAPER="~/..." (theme-abs path)
  hypr-conf.lua      Hyprland look/binds/rules; reloaded on every switch
  waybar/config.jsonc + style.css     copied to ~/.config/waybar/
  swaync/style.css   ALWAYS ship one — switch-theme.sh only overwrites swaync
                     CSS when the incoming theme provides it, so omitting it
                     leaks the previous theme's notification styling
  rofi/*.rasi + launcher.sh           launched only via binds in hypr-conf.lua
  wallpapers/  sounds/  scripts/      optional
```

Light variant: if the rice ships light+dark terminal themes, map the
light one to `[Colors.Light]` (e.g. Catppuccin Mocha/Latte pairing).

## 3. Independence rules

- Binds, window rules, and layer rules in hypr-conf.lua rebuild from
  scratch on every reload — they are the ONLY safe way to wire launchers
  and helper scripts. Put launcher/record scripts *inside the theme dir*
  and bind to them; never drop scripts into shared locations.
- hypr-conf.lua must self-locate (renames/duplicates rewrite only
  conf.toml):
  ```lua
  local f = io.open(os.getenv("HOME") .. "/.config/techos/.active-theme")
  local name = f and f:read("*l") or "<fallback>"
  ```
- Do NOT port: gsettings/GTK/cursor themes, kitty/ghostty/starship/nvim
  configs, hypridle/hyprlock, exec-once daemons. Nothing reverts them on
  switch. Terminal colors come from matugen off the wallpaper for free.
- Fix portability while porting: hardcoded `wlan0`, `intel_backlight`,
  `/home/<owner>` paths, missing `@keyframes`.

## 4. Fork safety (this machine's Lua-config Hyprland)

The fork has crashed with **heap corruption (SIGABRT at random teardown
points)** when a theme used unproven constructs; a bad theme in
`.active-theme` crash-loops the login. Rules:

- Use only constructs already present in working themes
  (`macos`, `windows`, `valorant`, `warhammer`, `zelda`) or the base
  config `~/.config/hypr/techeron/`: `hl.config` (general, decoration,
  animations, dwindle.preserve_split, misc), `hl.curve`, `hl.animation`
  with leaves the themes use, gradient tables
  `{ colors = {...}, angle = N }`, `hl.bind` with
  exec/description/repeating, `hl.window_rule` matching class,
  `hl.layer_rule`.
- Known rejected: `dwindle.pseudotile` ("unknown config key").
- Unproven / crash suspects — leave commented out:
  `fadeLayersIn`/`fadeLayersOut`/`zoomFactor` leaves,
  `match = { fullscreen = true }` rules, parametrized
  `hl.dsp.window.resize({x=..,y=..})` key binds.
- NEVER validate by `hyprctl eval -- dofile(...)` + `hyprctl reload` on
  the live session — that exact sequence corrupted the heap and killed
  the session. Test nested (below).

## 5. Verify — run the test script

```sh
.claude/skills/rice-to-theme/scripts/test-theme.sh <theme-name>
```

It does static checks (toml/lua/jsonc/rasi), then boots the theme in
disposable **nested Hyprland instances** — minimal config + 5 reloads,
then the full production config + 3 reloads (flipping `.active-theme`
only while nested runs, restored by trap). Only after PASS, apply live.

## 6. Apply live + independence round-trip

- `hyprset theme switch <name>` (repo: `python3 src/main.py theme switch <name>`).
  It routes through the running app's IPC socket or acts locally, and its
  switcher probes for the live Hyprland instance itself — no
  HYPRLAND_INSTANCE_SIGNATURE juggling. `hyprset theme list` / `theme
  active` for queries. (switch-theme.sh is now a deprecated shim.)
- For raw `hyprctl` verification calls you still need the live instance —
  `ls -t $XDG_RUNTIME_DIR/hypr` is polluted by dead/nested leftovers;
  probe each dir with `HYPRLAND_INSTANCE_SIGNATURE=$d hyprctl version`
  until one responds.
- Verify: compositor alive, `hyprctl binds | grep -c "<name> theme"`,
  `hyprctl getoption` for a distinctive value (set:true),
  `hyprctl hyprpaper listactive`, launcher daemon NOT running.
- Round-trip: switch to another theme → themed bind count must be 0 and
  its look restored; switch back.

## Recovery (if the live session ever dies)

`echo macos > ~/.config/techos/.active-theme` from any TTY/session, then
log in. Crash-loop symptoms: `--safe-mode` restarts dying in Mesa —
that's wedged GPU fallout, a reboot clears it. Diagnose with
`coredumpctl list /usr/bin/Hyprland` + `coredumpctl info <pid>`.
