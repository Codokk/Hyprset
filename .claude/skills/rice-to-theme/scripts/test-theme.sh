#!/bin/bash
# test-theme.sh <theme-name> — verify a TechOS theme without risking the
# live session. Static checks, then the theme is loaded into disposable
# NESTED Hyprland instances (minimal config, then the full production
# config) and reloaded repeatedly — the reload path is where the Lua fork
# has crashed with heap corruption before.
#
# Exits 0 only if every phase passes. Never touches the live compositor.
set -u

THEME="${1:?usage: test-theme.sh <theme-name>}"
TDIR="$HOME/.config/techos/themes/$THEME"
ACTIVE="$HOME/.config/techos/.active-theme"
RUNDIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/hypr"
WORK="$(mktemp -d)"
NPID=""
ORIG_THEME=""

fail() { echo "FAIL: $*"; exit 1; }

cleanup() {
    [ -n "$NPID" ] && kill "$NPID" 2>/dev/null
    [ -n "$ORIG_THEME" ] && echo "$ORIG_THEME" > "$ACTIVE"
    rm -rf "$WORK"
}
trap cleanup EXIT

[ -d "$TDIR" ] || fail "no theme at $TDIR"

# ── Phase 1: static checks ───────────────────────────────────────────────────
echo "── phase 1: static checks"
[ -f "$TDIR/conf.toml" ] || fail "missing conf.toml"
python3 - "$TDIR/conf.toml" <<'PY' || fail "conf.toml does not parse"
import sys, tomllib
tomllib.load(open(sys.argv[1], "rb"))
PY
if [ -f "$TDIR/hypr-conf.lua" ]; then
    lua -e "assert(loadfile('$TDIR/hypr-conf.lua'))" || fail "hypr-conf.lua syntax"
    grep -q "pseudotile" "$TDIR/hypr-conf.lua" && \
        fail "dwindle.pseudotile is rejected by this fork"
fi
if [ -f "$TDIR/waybar/config.jsonc" ]; then
    sed 's|//.*||' "$TDIR/waybar/config.jsonc" | \
        python3 -c "import json,sys; json.load(sys.stdin)" || fail "waybar jsonc"
fi
for rasi in "$TDIR"/rofi/*.rasi; do
    [ -e "$rasi" ] || break
    command -v rofi >/dev/null && \
        { rofi -theme "$rasi" -dump-theme >/dev/null 2>&1 || fail "rofi theme $rasi"; }
done
echo "   static checks OK"

# ── Find the live instance (ls -t lies: crashed/nested leftovers sort first) ─
LIVE=""
for d in $(ls -t "$RUNDIR" 2>/dev/null); do
    if HYPRLAND_INSTANCE_SIGNATURE="$d" hyprctl version >/dev/null 2>&1; then
        LIVE="$d"; break
    fi
done
[ -n "$LIVE" ] || fail "no live Hyprland instance found"

# Locate the instance a just-launched nested compositor created: newest dir
# that responds and isn't the live one.
nested_sig() {
    for d in $(ls -t "$RUNDIR"); do
        [ "$d" = "$LIVE" ] && continue
        if HYPRLAND_INSTANCE_SIGNATURE="$d" hyprctl version >/dev/null 2>&1; then
            echo "$d"; return 0
        fi
    done
    return 1
}

# Launch a nested compositor ($1 = extra args), wait, verify it survives
# $2 reloads. Sets NPID/NSIG.
run_nested() {
    env HYPRLAND_INSTANCE_SIGNATURE="$LIVE" \
        WAYLAND_DISPLAY="${WAYLAND_DISPLAY:-wayland-1}" \
        Hyprland $1 > "$WORK/nested.log" 2>&1 &
    NPID=$!
    sleep 6
    kill -0 "$NPID" 2>/dev/null || fail "nested instance died on startup"
    grep -q "THEME LOAD FAILED" "$WORK/nested.log" && \
        fail "$(grep 'THEME LOAD FAILED' "$WORK/nested.log")"
    NSIG="$(nested_sig)" || fail "cannot find nested instance socket"
    for i in $(seq 1 "$2"); do
        HYPRLAND_INSTANCE_SIGNATURE="$NSIG" hyprctl reload >/dev/null 2>&1
        sleep 1.5
        kill -0 "$NPID" 2>/dev/null || fail "nested instance died on reload $i"
        echo "   reload $i: alive"
    done
    kill "$NPID" 2>/dev/null; wait "$NPID" 2>/dev/null; NPID=""
}

# ── Phase 2: minimal nested instance, theme only ─────────────────────────────
echo "── phase 2: minimal nested instance, 5 reloads"
cat > "$WORK/min.lua" <<EOF
hl.monitor({ output = "", mode = "preferred", position = "auto", scale = "1" })
local ok, err = pcall(dofile, "$TDIR/hypr-conf.lua")
if not ok then print("THEME LOAD FAILED: " .. tostring(err)) end
EOF
run_nested "--config $WORK/min.lua" 5

# ── Phase 3: full production config with this theme active ──────────────────
# .active-theme is flipped only while the nested instance runs (the live
# session reads it solely on reload); the trap restores it no matter what.
echo "── phase 3: full config nested instance, 3 reloads"
ORIG_THEME="$(cat "$ACTIVE" 2>/dev/null || echo macos)"
echo "$THEME" > "$ACTIVE"
run_nested "" 3
echo "$ORIG_THEME" > "$ACTIVE"
ORIG_THEME=""

echo "PASS: $THEME survived static checks + nested startup + 8 reloads"
echo "next: hyprset theme switch $THEME"
