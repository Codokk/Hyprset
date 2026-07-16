#!/bin/bash
# Build the hyprset packages from this working tree. The split PKGBUILD
# produces both hyprset and hyprset-desktop in one run; this script
# first makes sure everything the build itself needs is installed, then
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

# Everything this script and the build itself need. Runtime dependencies
# are pacman's job when the package is installed.
mapfile -t makedeps < <(bash -c '. ./PKGBUILD; printf "%s\n" "${makedepends[@]}"')
deps=(git python fakeroot "${makedeps[@]}")
if ! missing=$(pacman -T "${deps[@]}"); then
    mapfile -t need <<<"$missing"
    echo ":: Installing missing build dependencies: ${need[*]}"
    sudo pacman -S --needed "${need[@]}"
fi

ver=$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' src/hyprset/__init__.py)

BUILDDIR=$(mktemp -d "${TMPDIR:-/tmp}/hyprset-build.XXXXXX")
export BUILDDIR
export SRCDEST="$BUILDDIR/srcdest"
export PKGDEST="${PKGDEST:-$PWD/out}"
mkdir -p "$PKGDEST" "$SRCDEST"
trap 'rm -rf "$BUILDDIR"' EXIT

# Pre-seed the source tarball with the working tree (tracked + untracked
# files, minus gitignored and minus files deleted from the working tree
# but not yet committed) under the same top-level directory the GitHub
# release tarball would have; makepkg finds it in SRCDEST and skips the
# download.
comm -z -23 <(git ls-files -zco --exclude-standard | sort -z) \
            <(git ls-files -zd | sort -z) |
    tar --null -T - --transform "flags=r;s,^,hyprset-$ver/," \
        -czf "$SRCDEST/hyprset-$ver.tar.gz"

# -d: runtime dependencies aren't needed to build a pure-python 'any'
# package, and the meta-package's are install-time only. pacman still
# enforces everything at install.
makepkg -fd

echo
echo "packages in $PKGDEST:"
ls -sh "$PKGDEST"

if ((INSTALL)); then
    pkgs=("$PKGDEST/hyprset-$ver-"*.pkg.tar.*)
    ((DESKTOP)) && pkgs+=("$PKGDEST/hyprset-desktop-$ver-"*.pkg.tar.*)
    sudo pacman -U "${pkgs[@]}"
fi
