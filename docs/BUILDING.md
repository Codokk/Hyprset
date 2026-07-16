# Building Hyprset

Hyprset ships as Arch packages built from a single split `PKGBUILD`
(`pkgbase=hyprset`) that produces two packages in one run:

| Package | What it is |
|---|---|
| `hyprset` | the settings app — wheel via `python -m build`, unpacked with `python -m installer`, plus the shared data from `data/` (themes, wallpapers, the starter Hyprland config, the SDDM greeter) |
| `hyprset-desktop` | meta-package for the full 3-step-install desktop (no code, just dependencies, a systemd preset, and an `.install` script that arms first-boot onboarding) |

The PKGBUILD sources the tagged GitHub release tarball, so the tracked
file is AUR-ready as-is. Development builds use the *same file*:
`build.sh` packs the working tree into a tarball with the exact name
makepkg expects and drops it in `SRCDEST`, so makepkg uses it instead of
downloading anything.

**One rule applies to every build: never run bare `makepkg` in the
repo.** makepkg's default `$srcdir` is `./src` — the repo's actual
Python source directory — and an in-tree run scatters build snapshots
through the checkout. `build.sh` and the commands below all set
`BUILDDIR` to a temp directory for exactly this reason.

## Building locally (development)

```sh
./build.sh                   # build both packages from the working tree → ./out
./build.sh install           # build, then install hyprset
./build.sh desktop install   # build, then install hyprset-desktop too
```

That's the whole workflow: `build.sh` first checks that everything the
build itself needs is installed (the PKGBUILD's `makedepends` plus
git/python/fakeroot, offering a `pacman -S --needed` for anything
missing), builds out of tree, drops the `*.pkg.tar.zst` files in
`./out/` (gitignored), and cleans up after itself. The version comes
straight from `src/hyprset/__init__.py`, the tarball is built from
`git ls-files` (tracked + untracked files, minus gitignored and minus
uncommitted deletions), and the `SKIP` checksum means the local tarball
validates without edits. It passes `-d` because runtime dependencies
aren't needed to *build* a pure-python `any` package and the
meta-package's are install-time only; pacman still enforces every
dependency at install.

For quick iteration without packaging at all, run the app directly from
the tree: `python3 src/main.py`.

## Building from a release tarball

Outside the repo, the PKGBUILD needs `pkgver` set literally (the sed
that reads it from `__init__.py` only resolves inside this repo). With
that done, a plain out-of-tree makepkg downloads the tagged tarball from
GitHub and builds both packages:

```sh
BUILDDIR=/tmp/hyprset-build makepkg -s
sudo pacman -U hyprset-<version>-*.pkg.tar.zst   # add hyprset-desktop-… if wanted
```

(Avoid `makepkg -i` unless you want *both* packages installed —
`hyprset-desktop` pulls the entire desktop stack.)

## Publishing to the AUR

One AUR repo (`hyprset`) carries the split package and provides both
`hyprset` and `hyprset-desktop`. The repo needs three files: `PKGBUILD`,
`hyprset-desktop.install`, and `.SRCINFO`.

Publishing is automated: pushing a version tag runs
`.github/workflows/aur-publish.yml`, so a release is just

1. Bump `__version__` in `src/hyprset/__init__.py`, commit.
2. Tag `v<version>` and push the tag — GitHub serves the tarball the
   PKGBUILD downloads, and the workflow does the rest.

The workflow refuses a tag that doesn't match `__version__`, then
performs the old manual steps: it **sets `pkgver=<version>` literally**
(the tracked PKGBUILD computes it with `sed` from `__init__.py`, which
only resolves inside this repo — on an AUR builder that file doesn't
exist at parse time and the version comes out empty), replaces the
`SKIP` checksum via `updpkgsums`, regenerates `.SRCINFO` with
`makepkg --printsrcinfo`, and pushes all three files to the AUR as a
`v<version>` commit. It authenticates with the `AUR_SSH_PRIVATE_KEY`
repository secret — an SSH private key whose public half is registered
on the AUR account owning the `hyprset` package base.

Because the packages are split from one base, they share `pkgver` and
`pkgrel`: a change that only touches the meta-package's dependency list
or `.install` script is a `pkgrel` bump. A pkgrel-only bump has no new
tag, so it's the one case still pushed by hand:

```sh
# in a clone of ssh://aur@aur.archlinux.org/hyprset.git, after copying
# in the updated PKGBUILD (pkgver set literally, pkgrel bumped,
# checksum filled via updpkgsums) and hyprset-desktop.install:
makepkg --printsrcinfo > .SRCINFO
git add PKGBUILD hyprset-desktop.install .SRCINFO
git commit -m "v<version>-<pkgrel>" && git push
```

There is no tracked VCS (`-git`) variant anymore. If a `hyprset-git`
AUR package is ever wanted, it lives only in its own AUR repo as a copy
of this PKGBUILD with the source swapped for `git+$url.git`, a
`pkgver()` function (`git describe`), and `provides=/conflicts=hyprset`.

## The desktop meta-package

`hyprset-desktop` is the "step 2 of 3" package: a meta-package that
turns a minimal Arch install into the complete desktop. It pulls
`hyprset` plus the entire runtime the pages manage (Hyprland, SDDM,
waybar, swaync, hyprlock/hypridle/hyprpaper, hyprshot/hyprshutdown,
PipeWire, NetworkManager, BlueZ, CUPS, fonts, the everyday apps —
thunar with every optdepend it lists) and ships two files of its own:
the systemd preset and the **"Hyprset" SDDM session**
(`/usr/share/wayland-sessions/hyprset.desktop` →
`/usr/bin/hyprset-session`), a wrapper that runs `hyprset seed` before
`exec Hyprland` so a fresh box boots straight into the seeded starter
config — Hyprland never gets to write its autogenerated one, and the
firstboot onboarding needs no manual app launch. Its `.install` does
two things on `post_install`:

- `systemctl preset` on the shipped
  `/usr/lib/systemd/system-preset/80-hyprset.preset`, enabling sddm /
  NetworkManager / bluetooth / cups / avahi for the next boot (skipped
  on systemd-less boxes).
- Plants the **firstboot tag** (`/var/lib/hyprset/firstboot`,
  world-writable on purpose — hyprset runs as the user and consumes it
  by emptying it). The first `hyprset` invocation after install
  (normally the session wrapper's `hyprset seed`) then runs the
  one-time onboarding: XDG user dirs, de-warning an autogenerated
  Hyprland config and wiring the hyprset hooks into it (exec-once
  lines in a classic conf; the start hook plus the theme-loader
  `dofile` line at the bottom of an autogenerated `hyprland.lua`),
  seeding the default login autostarts (the polkit auth agent,
  hyprpaper, waybar, swaync), and opening the settings app once at the
  next login. Boxes with a hand-written Hyprland config (conf or Lua)
  are left untouched.

Dependency policy when touching the list: prefer lightweight tools with
minimal transitive dependencies (`btop` over a GUI monitor), and never
make an AUR-only package a hard dependency — `pacman -U` alone must be
able to resolve everything from the official repos.

## Testing a build

Test installs against a clean VM, not the host: the `iso/` directory
carries Arch and Artix (OpenRC) images for exactly that. The key
scenarios are a truly fresh install of `hyprset-desktop` (firstboot tag
→ autostarts seeded, settings app opens once at the next login) and an
existing-dotfiles box (ML4W-style) getting bare `hyprset`, which must
come through with its configs untouched.
