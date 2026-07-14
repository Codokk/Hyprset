# Maintainer: cmkrist <codokk101@gmail.com>
#
# One PKGBUILD, two packages (split package):
#   hyprset          the settings app itself
#   hyprset-desktop  meta-package pulling the complete Hyprset desktop
#
# Sources the tagged GitHub release tarball. Development builds use the
# same file: ./build.sh packs the working tree into the tarball makepkg
# expects and pre-seeds it in SRCDEST, so nothing is downloaded — see
# BUILDING.md.
#
# Never run bare `makepkg` in the repo: its default $srcdir is ./src,
# the repo's real Python source directory. Always set BUILDDIR to a
# temp directory (build.sh does this for you).
#
# AUR: push this file as PKGBUILD together with hyprset-desktop.install
# and .SRCINFO. Before pushing, set pkgver literally and run updpkgsums
# — see "Building for the AUR" in BUILDING.md.

pkgbase=hyprset
pkgname=('hyprset' 'hyprset-desktop')
# NOTE: MUST SET VERSION LITERALLY BEFORE PUSHING TO THE AUR — on an AUR
# builder src/hyprset/__init__.py doesn't exist at parse time and the
# version comes out empty.
pkgver=$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' src/hyprset/__init__.py)
pkgrel=1
arch=('any')
url="https://github.com/Codokk/hyprset"
license=('MIT')
makedepends=('python-build' 'python-installer' 'python-wheel' 'python-setuptools')
source=("$pkgbase-$pkgver.tar.gz::$url/archive/v$pkgver.tar.gz")
sha256sums=('SKIP')

build() {
    cd "$pkgbase-$pkgver"
    python -m build --wheel --no-isolation
}

package_hyprset() {
    pkgdesc="All-in-one settings manager for the Hyprland ecosystem (GTK4/libadwaita)"
    depends=('python' 'python-gobject' 'python-cairo' 'gtk4' 'libadwaita'
             'gtk4-layer-shell' 'hyprland'
             # hyprctl setcursor needs it for compositor-side cursor themes
             # (the Appearance page's cursor picker)
             'hyprcursor')
    optdepends=('brightnessctl: laptop backlight control on the Displays page'
                'ddcutil: external monitor brightness via DDC/CI'
                'hyprsunset: night light temperature and schedule'
                'hyprpaper: static wallpaper switching'
                'mpvpaper: animated (video) wallpapers'
                'matugen: wallpaper-based color generation'
                'networkmanager: Wi-Fi and VPN controls on the Networking page'
                'util-linux: rfkill for airplane mode'
                'bluez-utils: Bluetooth toggle and paired device list'
                'libpulse: output/input volume via pactl'
                'pipewire: application mixer and card profiles (pw-dump/wpctl)'
                'wireplumber: application mixer and card profiles (wpctl)'
                'pavucontrol: advanced audio routing'
                'sound-theme-freedesktop: speaker test samples'
                'accountsservice: user account management'
                'hyprpolkitagent: authentication for account changes'
                'xdg-utils: default browser handling and link opening'
                'openssl: password hashing when creating users'
                'ufw: firewall toggle and rules on the Firewall page')

    cd "$pkgbase-$pkgver"
    python -m installer --destdir="$pkgdir" dist/*.whl

    install -Dm644 data/dev.hyprset.Hyprset.desktop \
        "$pkgdir/usr/share/applications/dev.hyprset.Hyprset.desktop"
    install -Dm644 \
        data/icons/hicolor/scalable/apps/dev.hyprset.Hyprset.svg \
        "$pkgdir/usr/share/icons/hicolor/scalable/apps/dev.hyprset.Hyprset.svg"
    install -Dm644 LICENSE "$pkgdir/usr/share/licenses/hyprset/LICENSE"

    # Shipped defaults, seeded into the user's config on first run:
    # themes/ (default theme), wallpapers/, hypr/ (starter hyprland.conf)
    install -d "$pkgdir/usr/share/hyprset"
    cp -r data/themes data/wallpapers data/hypr "$pkgdir/usr/share/hyprset/"

    # SDDM greeter theme (the Login Screen page's "match desktop" target)
    install -d "$pkgdir/usr/share/sddm/themes"
    cp -r data/sddm/hyprset "$pkgdir/usr/share/sddm/themes/hyprset"
}

# The three-step install story: (1) minimal Arch, (2) this package,
# (3) reboot into a working desktop. It pulls the entire stack the
# Hyprset pages manage, ships a systemd preset, and enables the core
# system services (sddm, NetworkManager, bluetooth, cups, avahi) in
# post_install.
package_hyprset-desktop() {
    pkgdesc="Complete Hyprland desktop managed by Hyprset (meta-package)"
    install=hyprset-desktop.install
    depends=(
        'hyprset'
        # Compositor & login
        'hyprland' 'sddm'
        # Shell: bar, notifications, lock, idle, wallpaper, colors, launcher
        'waybar' 'swaync' 'hyprlock' 'hypridle' 'hyprpaper' 'hyprsunset'
        'matugen' 'rofi'
        # Desktop plumbing
        'hyprpolkitagent' 'xdg-desktop-portal-hyprland' 'xdg-desktop-portal-gtk'
        'xdg-utils' 'xdg-user-dirs' 'qt5-wayland' 'qt6-wayland'
        # Audio
        'pipewire' 'pipewire-pulse' 'pipewire-alsa' 'wireplumber' 'libpulse'
        'pavucontrol' 'sound-theme-freedesktop' 'playerctl'
        # Network, Bluetooth, printing
        'networkmanager' 'bluez' 'bluez-utils' 'cups' 'cups-pdf' 'udisks2'
        'avahi' 'nss-mdns'
        # Power & hardware
        'power-profiles-daemon' 'brightnessctl' 'accountsservice' 'openssl'
        # Software updates (checkupdates)
        'pacman-contrib'
        # Screenshots & clipboard (bound in the starter config)
        'grim' 'slurp' 'wl-clipboard' 'cliphist'
        # Everyday apps (the onboarding wizard's preferred candidates)
        'kitty' 'thunar' 'thunar-volman' 'gvfs' 'tumbler'
        'firefox' 'mpv' 'loupe' 'gnome-text-editor' 'file-roller' 'papers'
        'btop'
        # Fonts (waybar icons need the nerd symbols)
        'noto-fonts' 'noto-fonts-emoji' 'ttf-nerd-fonts-symbols'
        'otf-font-awesome'
    )
    optdepends=('mpvpaper: animated (video) wallpapers (AUR)'
                'missioncenter: task manager bound in themes (AUR)'
                'ddcutil: external monitor brightness via DDC/CI'
                'flatpak: Flathub apps via the onboarding wizard'
                'gnome-software: graphical app store for Flatpak')

    # Preset consumed by post_install's `systemctl preset`; also makes a
    # later `systemctl preset-all` keep these units enabled.
    install -Dm644 "$srcdir/$pkgbase-$pkgver/LICENSE" "$pkgdir/usr/share/licenses/hyprset-desktop/LICENSE"
    install -d "$pkgdir/usr/lib/systemd/system-preset"
    cat > "$pkgdir/usr/lib/systemd/system-preset/80-hyprset.preset" <<'EOF'
# Services the Hyprset desktop expects to be running
enable sddm.service
enable NetworkManager.service
enable bluetooth.service
enable cups.socket
enable avahi-daemon.service
EOF
}
