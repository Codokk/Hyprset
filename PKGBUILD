# Maintainer: cmkrist <codokk101@gmail.com>
#
# AUR release PKGBUILD — builds from the tagged GitHub source tarball.
# After tagging a release, run `updpkgsums` to fill in the checksum.
#
# Dev builds from the working tree: the repo now has a real src/
# directory, which collides with makepkg's default $srcdir. Always
# build out of tree, e.g.:
#     BUILDDIR=/tmp/hyprset-build makepkg -si
# (with source=() swapped for the local tree this is not needed for
# the release PKGBUILD — makepkg extracts into $BUILDDIR/src anyway).

pkgname=hyprset
# Version: __init__.py
# NOTE: MUST SET VERSION MANUALLY BEFORE PUSH TO AUR, OR THE AUR WILL NOT UPDATE!
pkgver=$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' src/hyprset/__init__.py)
pkgrel=1
pkgdesc="All-in-one settings manager for the Hyprland ecosystem (GTK4/libadwaita)"
arch=('any')
url="https://github.com/Codokk/hyprset"
license=('MIT')
depends=('python' 'python-gobject' 'gtk4' 'libadwaita' 'hyprland')
makedepends=('python-build' 'python-installer' 'python-wheel' 'python-setuptools')
optdepends=('brightnessctl: laptop backlight control on the Displays page'
            'ddcutil: external monitor brightness via DDC/CI'
            'hyprsunset: night light temperature and schedule'
            'hyprpaper: static wallpaper switching'
            'mpvpaper: animated (video) wallpapers'
            'matugen: wallpaper-based color generation'
            'networkmanager: Wi-Fi and VPN controls on the Networking page'
            'util-linux: rfkill for airplane mode'
            'bluez-utils: Bluetooth toggle and paired device list'
            'overskride: full Bluetooth device management'
            'libpulse: output/input volume via pactl'
            'pipewire: application mixer and card profiles (pw-dump/wpctl)'
            'wireplumber: application mixer and card profiles (wpctl)'
            'pavucontrol: advanced audio routing'
            'sound-theme-freedesktop: speaker test samples'
            'accountsservice: user account management'
            'polkit: authentication for account changes'
            'xdg-utils: default browser handling and link opening'
            'openssl: password hashing when creating users')
source=("$pkgname-$pkgver.tar.gz::$url/archive/v$pkgver.tar.gz")
sha256sums=('SKIP')

build() {
    cd "$pkgname-$pkgver"
    python -m build --wheel --no-isolation
}

package() {
    cd "$pkgname-$pkgver"
    python -m installer --destdir="$pkgdir" dist/*.whl

    install -Dm644 data/dev.hyprset.Hyprset.desktop \
        "$pkgdir/usr/share/applications/dev.hyprset.Hyprset.desktop"
    install -Dm644 \
        data/icons/hicolor/scalable/apps/dev.hyprset.Hyprset.svg \
        "$pkgdir/usr/share/icons/hicolor/scalable/apps/dev.hyprset.Hyprset.svg"
    install -Dm644 LICENSE "$pkgdir/usr/share/licenses/$pkgname/LICENSE"
}
