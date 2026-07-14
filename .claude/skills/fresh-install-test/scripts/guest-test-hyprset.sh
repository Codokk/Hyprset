#!/bin/bash
# Hyprset assertion suite, run as root INSIDE the freshly installed guest
# (vm.sh ssh <name> 'TIER=core bash -s' < guest-test-hyprset.sh, or
# curl -s 10.0.2.2:8642/t | TIER=desktop bash).
#
#   TIER=core     hyprset + its hard deps only (fast, default)
#   TIER=desktop  the full hyprset-desktop meta-package (multi-GB)
#
# Init-agnostic: systemd checks only run when systemd is PID 1; on
# OpenRC the same functional checks run and the missing service wiring
# is reported as WARN (a known gap), not FAIL.
set -u

TIER="${TIER:-core}"
HOST="${HOST:-http://10.0.2.2:8642}"
PASS=0 FAIL=0 WARN=0

ok()   { echo "PASS: $*"; PASS=$((PASS + 1)); }
bad()  { echo "FAIL: $*"; FAIL=$((FAIL + 1)); }
warn() { echo "WARN: $*"; WARN=$((WARN + 1)); }
check() {  # check "label" cmd...
    local label="$1"; shift
    if "$@" >/dev/null 2>&1; then ok "$label"; else bad "$label"; fi
}

[ -d /run/systemd/system ] && SYSTEMD=1 || SYSTEMD=0
echo "== init: $([ $SYSTEMD = 1 ] && echo systemd || echo non-systemd)," \
     "tier: $TIER =="

# ── install ──────────────────────────────────────────────────────────────────
pacman -Sy --noconfirm >/dev/null 2>&1

cd /tmp
for p in $(curl -s "$HOST/pkgs/" |
           grep -o 'hyprset[^"]*\.pkg\.tar\.zst' | sort -u); do
    curl -sO "$HOST/pkgs/$p"
done

core_pkg=$(ls hyprset-[0-9]*.pkg.tar.zst 2>/dev/null | head -1)
[ -n "$core_pkg" ] || { bad "built package fetched from host"; exit 1; }

if pacman -U --noconfirm "$core_pkg" >/dev/null 2>&1; then
    ok "pacman -U hyprset (deps resolved from repos)"
else
    bad "pacman -U hyprset"; exit 1
fi

if [ "$TIER" = desktop ]; then
    desk_pkg=$(ls hyprset-desktop-*.pkg.tar.zst 2>/dev/null | head -1)
    if pacman -U --noconfirm "$desk_pkg" >/dev/null 2>&1; then
        ok "pacman -U hyprset-desktop"
        DESKTOP_OK=1
    else
        # Expected on Artix until deps are audited against its repos
        warn "hyprset-desktop install failed (check missing deps below)"
        pacman -U --print-format '%n' "$desk_pkg" 2>&1 | tail -5
        DESKTOP_OK=0
    fi
else
    DESKTOP_OK=0
fi

# ── shipped data ─────────────────────────────────────────────────────────────
check "shipped hyprset theme"   test -f /usr/share/hyprset/themes/hyprset/conf.toml
check "shipped wallpaper"      sh -c 'ls /usr/share/hyprset/wallpapers/*.png'
check "shipped starter config" test -f /usr/share/hyprset/hypr/hyprland.conf
check "shipped sddm greeter"   test -f /usr/share/sddm/themes/hyprset/Main.qml

# ── CLI + first-run seeding as a normal user ─────────────────────────────────
check "hyprset --version"      hyprset --version

run_tester() { sudo -u tester -H env HOME=/home/tester "$@"; }

if run_tester hyprset theme list 2>/dev/null | grep -qx hyprset; then
    ok "seeded theme list contains hyprset"
else
    bad "seeded theme list contains hyprset"
fi
check "seeded themes dir" \
    test -d /home/tester/.config/hypr/hyprset/themes/hyprset
if [ "$(cat /home/tester/.config/hypr/hyprset/.active-theme \
        2>/dev/null)" = hyprset ]; then
    ok "active theme is hyprset"
else
    bad "active theme is hyprset"
fi
check "seeded starter hyprland.conf" \
    test -f /home/tester/.config/hypr/hyprland.conf
check "seeded wallpaper in ~/Pictures" \
    sh -c 'ls /home/tester/Pictures/Wallpapers/*.png'

check "autostart run (empty list)"  run_tester hyprset autostart run
check "theme switch degrades gracefully (no compositor)" \
    run_tester hyprset theme switch hyprset

check "GTK-free modules import" \
    python -c "import hyprset.cli, hyprset.firstrun, hyprset.switcher, \
hyprset.autostart, hyprset.ipc"
check "GUI modules import (no display needed)" \
    python -c "import gi; gi.require_version('Gtk', '4.0'); \
gi.require_version('Adw', '1'); import hyprset.window"

# ── service wiring ───────────────────────────────────────────────────────────
if [ "$DESKTOP_OK" = 1 ]; then
    check "systemd preset shipped" \
        test -f /usr/lib/systemd/system-preset/80-hyprset.preset
    if [ $SYSTEMD = 1 ]; then
        for u in sddm NetworkManager bluetooth; do
            if systemctl is-enabled "$u" >/dev/null 2>&1; then
                ok "service enabled: $u"
            else
                bad "service enabled: $u"
            fi
        done
    else
        if rc-update show default 2>/dev/null | grep -q NetworkManager; then
            ok "openrc: NetworkManager in default runlevel"
        else
            warn "openrc: no service wiring (known gap — .install is systemd-only)"
        fi
    fi
fi

echo
echo "== RESULT: $PASS passed, $FAIL failed, $WARN warnings =="
[ $FAIL = 0 ]
