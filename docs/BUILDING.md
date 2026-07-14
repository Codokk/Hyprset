# Building Hyprset

Hyprset ships as Arch packages built from a single split `PKGBUILD`
(`pkgbase=hyprset`) that produces two packages in one run:

| Package | What it is |
|---|---|
| `hyprset` | the settings app — wheel via `python -m build`, unpacked with `python -m installer`, plus the shared data from `data/` (themes, wallpapers, the starter Hyprland config, the SDDM greeter) |
| `hyprset-desktop` | meta-package for the full 3-step-install desktop (no code, just dependencies, a systemd preset, and an `.install` script) |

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

That's the whole workflow: `build.sh` builds out of tree, drops the
`*.pkg.tar.zst` files in `./out/` (gitignored), and cleans up after
itself. The version comes straight from `src/hyprset/__init__.py`, the
tarball is built from `git ls-files` (tracked + untracked files, minus
gitignored — uncommitted changes are included), and the `SKIP` checksum
means the local tarball validates without edits. It passes `-d` because
the meta-package's dependencies are install-time only; pacman still
enforces every dependency at install.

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

## Building for the AUR

One AUR repo (`hyprset`) carries the split package and provides both
`hyprset` and `hyprset-desktop`. The repo needs three files: `PKGBUILD`,
`hyprset-desktop.install`, and `.SRCINFO`. To publish a release:

1. Bump `__version__` in `src/hyprset/__init__.py`, commit, tag
   `v<version>`, push the tag — GitHub serves the tarball the PKGBUILD
   downloads.
2. **Set `pkgver=<version>` literally in the PKGBUILD.** The tracked
   file computes it with `sed` from `__init__.py`, which only works
   inside this repo — on an AUR builder's machine that file doesn't
   exist at parse time and the version comes out empty.
3. Fill in the real checksum: `updpkgsums` (replaces the `SKIP`).
4. Regenerate metadata and push to the AUR repo:

   ```sh
   makepkg --printsrcinfo > .SRCINFO
   git add PKGBUILD hyprset-desktop.install .SRCINFO
   git commit -m "v<version>" && git push
   ```

Because the packages are split from one base, they share `pkgver` and
`pkgrel`: a change that only touches the meta-package's dependency list
is a `pkgrel` bump.

There is no tracked VCS (`-git`) variant anymore. If a `hyprset-git`
AUR package is ever wanted, it lives only in its own AUR repo as a copy
of this PKGBUILD with the source swapped for `git+$url.git`, a
`pkgver()` function (`git describe`), and `provides=/conflicts=hyprset`.

## The desktop meta-package

`hyprset-desktop` is the "step 2 of 3" package: a meta-package that
turns a minimal Arch install into the complete desktop. It contains no
code — it pulls `hyprset` plus the entire runtime the pages manage
(Hyprland, SDDM, waybar, swaync, hyprlock/hypridle/hyprpaper, PipeWire,
NetworkManager, BlueZ, CUPS, UFW, fonts, the everyday apps), ships the
systemd preset, and its `.install` enables sddm / NetworkManager /
bluetooth / cups / avahi for the next boot.

Dependency policy when touching the list: prefer lightweight tools with
minimal transitive dependencies (`btop` over a GUI monitor), and never
make an AUR-only package a hard dependency — `pacman -U` alone must be
able to resolve everything from the official repos.

## Testing a build

The repo carries a QEMU harness that installs a fresh Arch (or Artix)
VM, installs the packages built from your working tree, and runs an
assertion suite — including an existing-dotfiles (ML4W-style) scenario
that proves first-run seeding and theme switching never destroy a
user's configs:

```sh
S=.claude/skills/fresh-install-test/scripts
$S/vm.sh setup && $S/vm.sh build && $S/vm.sh serve && $S/vm.sh seed
$S/vm.sh boot-iso arch        # unattended install, ~10–20 min
$S/vm.sh boot-disk arch && $S/vm.sh wait-ssh arch
$S/vm.sh ssh arch 'TIER=core bash -s' < $S/guest-test-hyprset.sh
$S/vm.sh ssh arch 'bash -s'   < $S/guest-test-ml4w.sh
```

`TIER=desktop` exercises the full meta-package (multi-GB download) and
should end with SDDM on the VM's screen.
