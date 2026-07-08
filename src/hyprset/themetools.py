"""Theme directory operations: duplicate, export/import as .tar.gz.

Archives hold the theme directory itself as their single top-level entry
(theme-name/conf.toml, ...), so a tarball is self-describing and extracts
cleanly next to the existing themes.
"""

import os
import re
import shutil
import tarfile
import tempfile

from .paths import ACTIVE_FILE, THEMES_DIR


def sanitize_name(name: str) -> str:
    name = name.strip().lower().replace(" ", "-")
    return re.sub(r"[^a-z0-9_-]", "", name)


def unique_name(name: str) -> str:
    if not os.path.exists(os.path.join(THEMES_DIR, name)):
        return name
    n = 2
    while os.path.exists(os.path.join(THEMES_DIR, f"{name}-{n}")):
        n += 1
    return f"{name}-{n}"


def _rewrite_conf_paths(theme: str, old: str):
    """Point conf.toml paths that referenced the old directory name at the
    new one (wallpaper paths break otherwise after a rename)."""
    conf = os.path.join(THEMES_DIR, theme, "conf.toml")
    try:
        with open(conf) as f:
            text = f.read()
        with open(conf, "w") as f:
            f.write(text.replace(f"/themes/{old}/", f"/themes/{theme}/"))
    except OSError:
        pass


def duplicate_theme(src: str, new_name: str) -> str:
    """Copy themes/<src> under a new name; returns the name actually used
    (sanitized, de-duplicated with a -N suffix on collision)."""
    name = unique_name(sanitize_name(new_name) or f"{src}-copy")
    shutil.copytree(os.path.join(THEMES_DIR, src),
                    os.path.join(THEMES_DIR, name),
                    ignore=shutil.ignore_patterns(".git"))
    _rewrite_conf_paths(name, src)
    return name


def rename_theme(src: str, new_name: str) -> str:
    """Rename themes/<src>; returns the name actually used (sanitized,
    de-duplicated). A no-op name change returns src unchanged. If src was
    the active theme, .active-theme is repointed so the session doesn't
    lose its theme."""
    name = sanitize_name(new_name)
    if not name or name == src:
        return src
    name = unique_name(name)
    os.rename(os.path.join(THEMES_DIR, src),
              os.path.join(THEMES_DIR, name))
    _rewrite_conf_paths(name, src)
    try:
        with open(ACTIVE_FILE) as f:
            active = f.read().strip()
        if active == src:
            with open(ACTIVE_FILE, "w") as f:
                f.write(name + "\n")
    except OSError:
        pass
    return name


def delete_theme(theme: str):
    """Remove themes/<theme> permanently. The active theme is refused —
    the running session's config still sources it, and .active-theme
    would point at nothing."""
    try:
        with open(ACTIVE_FILE) as f:
            active = f.read().strip()
    except OSError:
        active = ""
    if theme == active:
        raise ValueError("this theme is active — switch away first")
    tdir = os.path.join(THEMES_DIR, theme)
    if not os.path.isdir(tdir):
        raise ValueError(f"theme '{theme}' not found")
    shutil.rmtree(tdir)


def export_theme(theme: str, dest: str):
    """Write themes/<theme> to a gzipped tarball at dest."""

    def skip_git(info):
        return None if ".git" in info.name.split("/") else info

    with tarfile.open(dest, "w:gz") as tar:
        tar.add(os.path.join(THEMES_DIR, theme), arcname=theme,
                filter=skip_git)


def import_theme(tarball: str) -> str:
    """Extract a theme tarball into THEMES_DIR; returns the theme name
    actually used. Raises ValueError if the archive isn't shaped like a
    theme (one top-level directory containing a conf.toml).

    Extraction goes through a temp directory inside THEMES_DIR so a
    half-extracted or name-colliding archive never leaves a broken theme
    behind; tarfile's "data" filter rejects absolute paths and traversal.
    """
    with tarfile.open(tarball) as tar:
        names = [m.name for m in tar.getmembers()]
        tops = {n.split("/")[0] for n in names}
        if len(tops) != 1 or "." in tops:
            raise ValueError("archive must contain one theme directory")
        src = tops.pop()
        if f"{src}/conf.toml" not in names:
            raise ValueError("no conf.toml inside — not a theme archive")
        name = unique_name(sanitize_name(src) or "imported")
        tmp = tempfile.mkdtemp(dir=THEMES_DIR, prefix=".import-")
        try:
            tar.extractall(tmp, filter="data")
            os.rename(os.path.join(tmp, src),
                      os.path.join(THEMES_DIR, name))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    if name != src:
        _rewrite_conf_paths(name, src)
    return name
