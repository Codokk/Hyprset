"""Window Rules page: per-window behavior (float, opacity, workspace…).

Hyprland has no hyprctl query for loaded window rules, so unlike the
Keybinds page there is no live browser — this page owns its rules
outright in a managed conf file sourced from hyprland.conf. Additions
apply instantly via `hyprctl keyword windowrule`; removals rewrite the
file and land on the next reload (there is no "unrule" keyword).

Rules use the Hyprland ≥ 0.51 field/value shape ("float true",
"match:class ^(kitty)$"); files written by older Hyprsets in the bare
flag / "class:" shape are migrated on first read so a stale managed
file can't fail the whole config load.

Classic parser only: the Lua config routes rules through themes
(hl.window_rule in hypr-conf.lua), so there the page is a pointer, same
as custom keybinds.
"""

import json
import os
import re

from gi.repository import Adw, Gtk

from .. import ui
from ..paths import CONFIG_HOME
from ..shell import sh
from ..system import (classic_parser, ensure_sourced, read_managed_conf,
                      run_async, write_managed_conf)

RULES_FILE = os.path.join(CONFIG_HOME, "hypr", "hyprset-windowrules.conf")

# (label, rule text, value hint) — value hint None means the rule is
# complete as-is; otherwise the dialog's value entry fills the "…".
RULES = [
    ("Float", "float true", None),
    ("Tile", "tile true", None),
    ("Pin to all workspaces", "pin true", None),
    ("Fullscreen", "fullscreen true", None),
    ("Maximize", "maximize true", None),
    ("Center on screen", "center true", None),
    ("No border", "border_size 0", None),
    ("No shadow", "no_shadow true", None),
    ("No blur", "no_blur true", None),
    ("Keep screen awake", "idle_inhibit always", None),
    ("Opacity…", "opacity", "0.0 – 1.0, e.g. 0.9"),
    ("Open on workspace…", "workspace", "number or name:web"),
    ("Size…", "size", "e.g. 800 600"),
    ("Custom rule…", "", "any windowrule, e.g. border_color rgb(ff0000)"),
]

# Pre-0.51 rule spellings → today's field/value form, for migrating
# managed files written before the Hyprland windowrule rework. Flags
# only fire on a bare rule (an already-migrated "float true" must not
# grow another "true"); field renames fire on the name alone.
_FLAG_RENAMES = {
    "float": "float true", "tile": "tile true", "pin": "pin true",
    "fullscreen": "fullscreen true", "maximize": "maximize true",
    "center": "center true", "noborder": "border_size 0",
    "noshadow": "no_shadow true", "noblur": "no_blur true",
    "nofocus": "no_focus true",
}
_FIELD_RENAMES = {
    "idleinhibit": "idle_inhibit", "bordercolor": "border_color",
    "suppressevent": "suppress_event",
}


def _normalize(rule: str, matcher: str) -> tuple:
    head, _, rest = rule.partition(" ")
    rest = rest.strip()
    if not rest and head in _FLAG_RENAMES:
        rule = _FLAG_RENAMES[head]
    else:
        rule = " ".join(filter(None, (_FIELD_RENAMES.get(head, head),
                                      rest)))
    # Only at the start or right after a separating comma — never inside
    # a matcher regex, which can itself contain "," and ":".
    matcher = re.sub(r"(^|,\s*)(class|title):", r"\1match:\2 ", matcher)
    return rule, matcher


def read_rules() -> list:
    """[(rule, matcher)] from the managed file, migrating any old-syntax
    lines — and the file itself — as a side effect."""
    stored = read_managed_conf(
        RULES_FILE, r"^windowrule\s*=\s*([^,]+),\s*(.+)$")
    rules = [_normalize(rule, matcher) for rule, matcher in stored]
    if rules != stored:
        write_rules(rules)
    return rules


def write_rules(rules: list):
    write_managed_conf(RULES_FILE, "Window rules written by Hyprset",
                       "windowrule = {}, {}", rules)


def running_classes() -> list:
    """Sorted unique window classes currently on screen, for the
    matcher picker."""
    try:
        clients = json.loads(sh(["hyprctl", "-j", "clients"]).stdout)
    except (ValueError, OSError):
        return []
    return sorted({c.get("class", "") for c in clients} - {""})


class WindowRulesPage(Gtk.Box):
    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.win = win

        self.prefs = Adw.PreferencesPage()
        self.group = Adw.PreferencesGroup(title="Window rules")
        self._rows = ui.RowSet(self.group)
        if classic_parser():
            self.group.set_description(
                "New rules apply to windows opened from now on; removals "
                "take effect at the next reload")
            add = Gtk.Button(icon_name="list-add-symbolic",
                             valign=Gtk.Align.CENTER)
            add.add_css_class("flat")
            add.connect("clicked", self._add_dialog)
            self.group.set_header_suffix(add)
            self._render()
        else:
            self.group.set_description(
                "This Hyprland uses the Lua config: window rules are "
                "managed by the active theme's hypr-conf.lua")
        self.prefs.add(self.group)
        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_child(self.prefs)
        self.append(scroll)

    def _render(self):
        self._rows.clear()
        rules = read_rules()
        if not rules:
            self._rows.add(Adw.ActionRow(
                title="No window rules yet",
                subtitle="Use + to give an app per-window behavior"))
            return
        for i, (rule, matcher) in enumerate(rules):
            row = Adw.ActionRow(title=rule, subtitle=matcher)
            row.add_suffix(ui.trash_button(self._removed, i))
            self._rows.add(row)

    def _removed(self, _btn, index):
        rules = read_rules()
        if index < len(rules):
            rules.pop(index)
            write_rules(rules)
            self.win.toast("Rule removed — takes effect at the next reload")
        self._render()

    # ── add dialog ───────────────────────────────────────────────────────────

    def _add_dialog(self, _btn):
        what = Adw.PreferencesGroup(title="Behavior")
        rule_row = Adw.ComboRow(title="Rule")
        rule_row.set_model(Gtk.StringList.new([r[0] for r in RULES]))
        value_row = Adw.EntryRow(title="Value", visible=False)

        def rule_changed(row, _p):
            hint = RULES[row.get_selected()][2]
            value_row.set_visible(hint is not None)
            if hint is not None:
                value_row.set_title(f"Value ({hint})")

        rule_row.connect("notify::selected", rule_changed)
        what.add(rule_row)
        what.add(value_row)

        which = Adw.PreferencesGroup(
            title="Which windows",
            description="Regular expressions; at least one is required")
        class_row = Adw.EntryRow(title="Window class")
        title_row = Adw.EntryRow(title="Window title")
        pick_row = Adw.ComboRow(
            title="Pick a running window",
            subtitle="Fills the class matcher for you")
        classes = ["(choose)"]
        pick_row.set_model(Gtk.StringList.new(classes))
        which.add(pick_row)
        which.add(class_row)
        which.add(title_row)

        def picked(row, _p):
            i = row.get_selected()
            if 0 < i < len(classes):
                class_row.set_text(f"^({re.escape(classes[i])})$")

        pick_row.connect("notify::selected", picked)

        def fill_picker(found):
            if not found:
                which.remove(pick_row)
                return
            classes.extend(found)
            pick_row.set_model(Gtk.StringList.new(classes))

        run_async(running_classes, fill_picker)

        def on_add(dialog):
            label, rule, hint = RULES[rule_row.get_selected()]
            value = value_row.get_text().strip()
            if hint is not None:
                if not value:
                    self.win.toast("This rule needs a value")
                    return
                rule = f"{rule} {value}".strip()
            matcher = []
            if class_row.get_text().strip():
                matcher.append(f"match:class {class_row.get_text().strip()}")
            if title_row.get_text().strip():
                matcher.append(f"match:title {title_row.get_text().strip()}")
            if not matcher:
                self.win.toast("Match on a class or a title")
                return
            matcher = ", ".join(matcher)
            rules = read_rules()
            rules.append((rule, matcher))
            write_rules(rules)
            ensure_sourced(RULES_FILE, "Window rules managed by Hyprset")
            sh(["hyprctl", "keyword", "windowrule", f"{rule}, {matcher}"])
            dialog.close()
            self._render()
            self.win.toast(f"Rule added: {rule}")

        ui.form_dialog(self.win, "Add window rule", [what, which],
                       "Add", on_add, width=440)
