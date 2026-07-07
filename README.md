# Hyprset

Manage your Hyprland settings with style.

Hyprset is an all-in-one settings manager for the Hyprland ecosystem
(GTK4/libadwaita). The goal is a complete settings panel that allows
maximum customization with minimal configuration writing, while also
letting you define custom themes and files that load with the system.

### Roadmap

See [docs/ROADMAP.md](docs/ROADMAP.md).

### Technologies

Python 3, GTK 4, libadwaita — applied live through `hyprctl`.

### Running from the repo

```sh
python3 src/main.py
```

`hyprset theme ...` subcommands work the same way:
`python3 src/main.py theme list`.

### Installing (Arch)

From the AUR (once published):

```sh
paru -S hyprset   # or: yay -S hyprset
```

Or build the package yourself from a release tarball with the included
[PKGBUILD](PKGBUILD). Note: build out of tree, since the repo's `src/`
directory collides with makepkg's default `$srcdir`:

```sh
BUILDDIR=/tmp/hyprset-build makepkg -si
```

Installs the `hyprset` launcher, desktop entry, and icon system-wide.

### Installing (pip)

```sh
pip install .
```

Requires the distro's GTK stack (`python-gobject`, `gtk4`, `libadwaita`);
these are not pip-installable dependencies.

### License

[MIT](LICENSE)
