#!/bin/bash
# Existing-dotfiles scenario: a user with an ML4W-style Hyprland setup
# installs hyprset. Nothing of theirs may be lost. Run as root over ssh.
set -u
PASS=0 FAIL=0
ok()  { echo "PASS: $*"; PASS=$((PASS + 1)); }
bad() { echo "FAIL: $*"; FAIL=$((FAIL + 1)); }
check() { local l="$1"; shift; if "$@" >/dev/null 2>&1; then ok "$l"; else bad "$l"; fi; }

id ml4w >/dev/null 2>&1 || useradd -m ml4w
H=/home/ml4w
C=$H/.config
as_ml4w() { sudo -u ml4w env HOME=$H XDG_CONFIG_HOME=$C "$@"; }

# ── ML4W-style fixture ───────────────────────────────────────────────────────
mkdir -p $C/hypr/conf $C/waybar/themes/ml4w $C/swaync $C/ml4w/settings
cat > $C/hypr/hyprland.conf <<'EOF'
# ML4W Hyprland config
source = ~/.config/hypr/conf/keybindings.conf
exec-once = waybar
bind = SUPER, RETURN, exec, alacritty
EOF
echo 'bind = SUPER, B, exec, firefox' > $C/hypr/conf/keybindings.conf
echo '# ML4W hypridle' > $C/hypr/hypridle.conf
echo '# ML4W hyprlock' > $C/hypr/hyprlock.conf
echo '{"comment": "ML4W waybar", "height": 40}' > $C/waybar/config.jsonc
echo '/* ML4W waybar style */' > $C/waybar/style.css
echo '/* ml4w theme variant */' > $C/waybar/themes/ml4w/style.css
echo '{"comment": "ML4W swaync"}' > $C/swaync/config.json
echo '/* ML4W swaync style */' > $C/swaync/style.css
echo 'ml4w-setting=1' > $C/ml4w/settings/custom.conf
chown -R ml4w:ml4w $H

# hyprset's own data dir and backups are expected new files — the
# invariant is that the USER'S files never change.
snap() { find $C -path $C/hypr/hyprset -prune -o -name '*.pre-hyprset' -prune -o -type f -print0 | sort -z | xargs -0 sha256sum; }
BEFORE=$(snap)

# ── first hyprset contact (CLI triggers first-run seeding) ───────────────────
check "hyprset --version as dotfiles user" as_ml4w hyprset --version
AFTER=$(snap)
if [ "$BEFORE" = "$AFTER" ]; then ok "seeding changed no existing file"; else
    bad "seeding changed existing files"; diff <(echo "$BEFORE") <(echo "$AFTER"); fi
check "themes seeded alongside dotfiles" test -f $C/hypr/hyprset/themes/default/conf.toml
grep -q "ML4W Hyprland config" $C/hypr/hyprland.conf \
    && ok "hyprland.conf still ML4W's" || bad "hyprland.conf replaced!"

check "user's setup captured as default theme" \
    grep -q "ML4W waybar" $C/hypr/hyprset/themes/default/waybar/config.jsonc
[ "$(cat $C/hypr/hyprset/.active-theme)" = default ] \
    && ok "active theme is the captured default" || bad "active theme wrong"

# ── theme switch on top of foreign configs ───────────────────────────────────
check "theme switch runs (no compositor)" as_ml4w hyprset theme switch hyprset
grep -q "ML4W waybar" $C/waybar/config.jsonc.pre-hyprset 2>/dev/null \
    && ok "waybar original preserved in .pre-hyprset" \
    || bad "waybar backup missing or wrong"
grep -q "ML4W waybar" $C/waybar/config.jsonc 2>/dev/null \
    && bad "waybar config NOT switched (still ML4W)" \
    || ok "waybar config now hyprset theme's"
grep -q "ml4w theme variant" $C/waybar/themes/ml4w/style.css \
    && ok "ML4W's extra waybar files untouched" || bad "extra waybar files lost"
grep -q "ML4W swaync" $C/swaync/config.json \
    && ok "swaync behavior config untouched" || bad "swaync config clobbered"
# swaync isn't installed at this tier — the apply step must skip it
grep -q "ML4W swaync" $C/swaync/style.css \
    && ok "swaync style untouched (swaync absent => step skipped)" \
    || bad "swaync style changed despite swaync being absent"
grep -q "ML4W Hyprland config" $C/hypr/hyprland.conf \
    && ok "hyprland.conf survived theme switch" || bad "hyprland.conf clobbered"
[ "$(as_ml4w hyprset theme active)" = hyprset ] \
    && ok "active theme recorded" || bad "active theme wrong"

# second switch must not overwrite the backup
as_ml4w hyprset theme switch hyprset >/dev/null 2>&1
grep -q "ML4W waybar" $C/waybar/config.jsonc.pre-hyprset \
    && ok "second switch keeps original backup" || bad "backup clobbered on re-switch"

# the roundtrip: switching back to default restores their look
as_ml4w hyprset theme switch default >/dev/null 2>&1
grep -q "ML4W waybar" $C/waybar/config.jsonc \
    && ok "switch back to default restores ML4W waybar" \
    || bad "roundtrip did not restore ML4W waybar"

echo "== ML4W RESULT: $PASS passed, $FAIL failed =="
[ $FAIL = 0 ]
