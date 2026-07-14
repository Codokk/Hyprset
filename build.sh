#!/bin/bash
# Build the hyprset packages from this working tree. The split PKGBUILD
# produces both hyprset and hyprset-desktop in one run; this script
# packs the working tree (including uncommitted changes) into the
# release tarball the PKGBUILD sources, so nothing is downloaded.
#
# Everything builds OUT of tree: makepkg's default $srcdir is ./src,
# which is the repo's real source directory — building in place would
# strew snapshots through the checkout.
#
#   ./build.sh                   build both packages → ./out
#   ./build.sh install           build, then install hyprset
#   ./build.sh desktop install   build, then install hyprset-desktop too
#
# Full guide (AUR, releases): docs/BUILDING.md
set -euo pipefail
cd "$(dirname "$(realpath "$0")")"

DESKTOP=0
INSTALL=0
for arg in "$@"; do
    case $arg in
        desktop) DESKTOP=1 ;;
        install) INSTALL=1 ;;
        *) echo "usage: ./build.sh [desktop] [install]" >&2; exit 2 ;;
    esac
done

ver=$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' src/hyprset/__init__.py)

BUILDDIR=$(mktemp -d "${TMPDIR:-/tmp}/hyprset-build.XXXXXX")
export BUILDDIR
export SRCDEST="$BUILDDIR/srcdest"
export PKGDEST="${PKGDEST:-$PWD/out}"
mkdir -p "$PKGDEST" "$SRCDEST"
trap 'rm -rf "$BUILDDIR"' EXIT

# Pre-seed the source tarball with the working tree (tracked + untracked
# files, minus gitignored) under the same top-level directory the GitHub
# release tarball would have; makepkg finds it in SRCDEST and skips the
# download.
git ls-files -zco --exclude-standard |
    tar --null -T - --transform "flags=r;s,^,hyprset-$ver/," \
        -czf "$SRCDEST/hyprset-$ver.tar.gz"

# -d: hyprset-desktop's dependencies are install-time only — nothing in
# the meta-package compiles. pacman still enforces them at install.
makepkg -fd

echo
echo "packages in $PKGDEST:"
ls -sh "$PKGDEST"

if ((INSTALL)); then
    pkgs=("$PKGDEST/hyprset-$ver-"*.pkg.tar.*)
    ((DESKTOP)) && pkgs+=("$PKGDEST/hyprset-desktop-$ver-"*.pkg.tar.*)
    sudo pacman -U "${pkgs[@]}"
fi
