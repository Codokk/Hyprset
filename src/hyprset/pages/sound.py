"""Sound page: devices, per-application mixer, balance, speaker test and
card profiles (pactl + wpctl/pw-dump, PipeWire).

Sink/source volume and balance go through pactl because its values are
already cubic-mapped percentages; streams and card profiles come from one
pw-dump pass and are applied with wpctl.  Stream channelVolumes in pw-dump
are linear, so they are cube-rooted before display to match what wpctl and
pavucontrol show.

pw-dump and the pactl listings run in worker threads via run_async (pw-dump
alone can take hundreds of ms); widgets are only touched back on the main
loop, and stale loads are dropped with a sequence counter.
"""

import json
import os
import shlex
import subprocess

from gi.repository import Adw, GLib, Gtk

from ..system import run_async, sh

SOUND_DIR = "/usr/share/sounds/freedesktop/stereo"
CHANNEL_SOUNDS = {
    "front-left": "audio-channel-front-left.oga",
    "front-right": "audio-channel-front-right.oga",
    "front-center": "audio-channel-front-center.oga",
    "rear-left": "audio-channel-rear-left.oga",
    "rear-right": "audio-channel-rear-right.oga",
    "rear-center": "audio-channel-rear-center.oga",
    "side-left": "audio-channel-side-left.oga",
    "side-right": "audio-channel-side-right.oga",
}


# ── pactl helpers ─────────────────────────────────────────────────────────────

def _pactl_json(*args):
    out = sh(["pactl", "--format=json", *args]).stdout
    try:
        return json.loads(out)
    except (json.JSONDecodeError, TypeError):
        return []


def _vol_pct(entry):
    """Loudest-channel percent from a pactl volume dict (0-65536 per
    channel) — the max, not the mean, so a balanced-off sink still reports
    the master level pavucontrol shows."""
    vols = entry.get("volume", {})
    if not vols:
        return 0
    return round(max(ch["value"] for ch in vols.values()) / 65536 * 100)


def _get_sinks():
    default = sh(["pactl", "get-default-sink"]).stdout.strip()
    result = []
    for s in _pactl_json("list", "sinks"):
        result.append({
            "name": s["name"],
            "description": s.get("description", s["name"]),
            "volume": _vol_pct(s),
            "muted": bool(s.get("mute", False)),
            "balance": round(s.get("balance", 0.0), 2),
            "channel_map": s.get("channel_map", "").split(","),
            "is_default": s["name"] == default,
        })
    return result


def _get_sources():
    default = sh(["pactl", "get-default-source"]).stdout.strip()
    result = []
    for s in _pactl_json("list", "sources"):
        if s["name"].endswith(".monitor"):
            continue  # skip loopback monitor pseudo-sources
        result.append({
            "name": s["name"],
            "description": s.get("description", s["name"]),
            "volume": _vol_pct(s),
            "muted": bool(s.get("mute", False)),
            "is_default": s["name"] == default,
        })
    return result


# ── pw-dump helpers ───────────────────────────────────────────────────────────

def _pw_dump():
    out = sh(["pw-dump"]).stdout
    try:
        return json.loads(out)
    except (json.JSONDecodeError, TypeError):
        return []


def _get_streams(objs):
    """Playback stream nodes: one row per application in the mixer."""
    streams = []
    for obj in objs:
        if obj.get("type") != "PipeWire:Interface:Node":
            continue
        info = obj.get("info") or {}
        props = info.get("props") or {}
        if props.get("media.class") != "Stream/Output/Audio":
            continue
        volume, muted = 100, False
        for p in (info.get("params") or {}).get("Props", []):
            if "channelVolumes" in p:
                ch = p["channelVolumes"] or [1.0]
                volume = round((sum(ch) / len(ch)) ** (1 / 3) * 100)
                muted = bool(p.get("mute", False))
                break
        streams.append({
            "id": obj["id"],
            "app": (props.get("application.name")
                    or props.get("node.name", f"Stream {obj['id']}")),
            "media": props.get("media.name", ""),
            "icon": props.get("application.icon-name", ""),
            "volume": min(volume, 100),
            "muted": muted,
        })
    return streams


def _get_cards(objs):
    """Audio devices with their selectable profiles (HDMI, analog, ...)."""
    cards = []
    for obj in objs:
        if obj.get("type") != "PipeWire:Interface:Device":
            continue
        info = obj.get("info") or {}
        props = info.get("props") or {}
        if props.get("media.class") != "Audio/Device":
            continue
        params = info.get("params") or {}
        active = next((p.get("index")
                       for p in params.get("Profile", [])), None)
        profiles = [(p["index"], p.get("description", p.get("name", "")))
                    for p in params.get("EnumProfile", [])
                    if p.get("available") != "no"]
        if not profiles:
            continue
        cards.append({
            "id": obj["id"],
            "description": props.get("device.description",
                                     props.get("device.name", "Audio card")),
            "profiles": profiles,
            "active": active,
        })
    return cards


# ── Page ──────────────────────────────────────────────────────────────────────

class SoundPage(Adw.PreferencesPage):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self._loading = False
        self._sinks = []
        self._sources = []
        self._streams = []
        self._cards = []
        self._stream_rows = []
        self._card_rows = []
        self._load_seq = 0
        self._poll_pending = False

        # ── Output ────────────────────────────────────────────────────────────
        out_group = Adw.PreferencesGroup(title="Output")
        refresh_btn = Gtk.Button(icon_name="view-refresh-symbolic",
                                 valign=Gtk.Align.CENTER,
                                 tooltip_text="Refresh audio devices")
        refresh_btn.connect("clicked", lambda _btn: self._load())
        out_group.set_header_suffix(refresh_btn)
        self.add(out_group)

        self._out_device = Adw.ComboRow(title="Output device")
        self._out_device.connect("notify::selected", self._out_device_changed)
        out_group.add(self._out_device)

        self._out_vol = Adw.SpinRow.new_with_range(0, 150, 1)
        self._out_vol.set_title("Volume")
        self._out_vol.set_subtitle("Output level (0–150%)")
        self._out_vol.connect("notify::value", self._out_vol_changed)
        out_group.add(self._out_vol)

        self._balance_row = Adw.ActionRow(
            title="Balance", subtitle="Left / right output balance")
        self._balance = Gtk.Scale.new_with_range(
            Gtk.Orientation.HORIZONTAL, -1, 1, 0.05)
        self._balance.set_size_request(220, -1)
        self._balance.set_valign(Gtk.Align.CENTER)
        self._balance.add_mark(0, Gtk.PositionType.BOTTOM, None)
        self._balance.connect("value-changed", self._balance_changed)
        self._balance_row.add_suffix(self._balance)
        out_group.add(self._balance_row)

        self._out_mute = Adw.SwitchRow(title="Mute output")
        self._out_mute.connect("notify::active", self._out_mute_changed)
        out_group.add(self._out_mute)

        test_row = Adw.ActionRow(
            title="Test speakers",
            subtitle="Play a sample on each channel of the selected output")
        test_btn = Gtk.Button(label="Test", valign=Gtk.Align.CENTER)
        test_btn.connect("clicked", self._test_speakers)
        test_row.add_suffix(test_btn)
        out_group.add(test_row)

        # ── Input ─────────────────────────────────────────────────────────────
        in_group = Adw.PreferencesGroup(title="Input")
        self.add(in_group)

        self._in_device = Adw.ComboRow(title="Input device")
        self._in_device.connect("notify::selected", self._in_device_changed)
        in_group.add(self._in_device)

        self._in_vol = Adw.SpinRow.new_with_range(0, 150, 1)
        self._in_vol.set_title("Volume")
        self._in_vol.set_subtitle("Microphone / capture level (0–150%)")
        self._in_vol.connect("notify::value", self._in_vol_changed)
        in_group.add(self._in_vol)

        self._in_mute = Adw.SwitchRow(title="Mute input")
        self._in_mute.connect("notify::active", self._in_mute_changed)
        in_group.add(self._in_mute)

        # ── Mixer ─────────────────────────────────────────────────────────────
        self._mixer_group = Adw.PreferencesGroup(
            title="Applications",
            description="Playback volume per application")
        self.add(self._mixer_group)

        # ── Profiles ──────────────────────────────────────────────────────────
        self._profiles_group = Adw.PreferencesGroup(
            title="Device profiles",
            description="Card output mode — HDMI, analog, surround, off")
        self.add(self._profiles_group)

        # ── Advanced ──────────────────────────────────────────────────────────
        adv_group = Adw.PreferencesGroup(title="Advanced")
        self.add(adv_group)

        pvc_row = Adw.ActionRow(
            title="PulseAudio Volume Control",
            subtitle="Recording streams, equalizer and advanced routing")
        pvc_row.set_activatable(True)
        pvc_row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        pvc_row.connect("activated", lambda _row: self._open_pavucontrol())
        adv_group.add(pvc_row)

        self._load()
        GLib.timeout_add_seconds(2, self._poll_streams)

    # ── Load ──────────────────────────────────────────────────────────────────

    def _load(self):
        self._load_seq += 1
        seq = self._load_seq

        def work():
            objs = _pw_dump()
            return (_get_sinks(), _get_sources(),
                    _get_streams(objs), _get_cards(objs))

        def deliver(result):
            if result is not None and seq == self._load_seq:
                self._apply_state(*result)

        run_async(work, deliver)

    def _apply_state(self, sinks, sources, streams, cards):
        self._loading = True

        self._sinks = sinks
        sink_names = [s["description"] for s in self._sinks]
        self._out_device.set_model(Gtk.StringList.new(sink_names))
        idx = next((i for i, s in enumerate(self._sinks)
                   if s["is_default"]), 0)
        self._out_device.set_selected(idx)
        if self._sinks:
            self._show_sink(self._sinks[idx])

        self._sources = sources
        src_names = [s["description"] for s in self._sources]
        self._in_device.set_model(Gtk.StringList.new(src_names))
        idx2 = next((i for i, s in enumerate(self._sources)
                    if s["is_default"]), 0)
        self._in_device.set_selected(idx2)
        if self._sources:
            self._in_vol.set_value(self._sources[idx2]["volume"])
            self._in_mute.set_active(self._sources[idx2]["muted"])

        self._streams = streams
        self._rebuild_streams()
        self._cards = cards
        self._rebuild_cards()

        self._loading = False

    def _show_sink(self, sink):
        self._out_vol.set_value(sink["volume"])
        self._out_mute.set_active(sink["muted"])
        self._balance.set_value(sink["balance"])
        stereo = sink["channel_map"] == ["front-left", "front-right"]
        self._balance_row.set_sensitive(stereo)
        if not stereo:
            self._balance_row.set_subtitle("Only available on stereo outputs")
        else:
            self._balance_row.set_subtitle("Left / right output balance")

    # ── Output handlers ───────────────────────────────────────────────────────

    def _current_sink(self):
        idx = self._out_device.get_selected()
        return self._sinks[idx] if idx < len(self._sinks) else None

    def _out_device_changed(self, row, _p):
        if self._loading or not self._sinks:
            return
        sink = self._sinks[row.get_selected()]
        sh(["pactl", "set-default-sink", sink["name"]])
        self._loading = True
        self._show_sink(sink)
        self._loading = False

    def _apply_out_volume(self):
        """Write per-channel volumes so volume and balance survive each
        other — a flat set-sink-volume N% would recenter the balance."""
        sink = self._current_sink()
        if sink is None:
            return
        vol = int(self._out_vol.get_value())
        bal = self._balance.get_value()
        if self._balance_row.get_sensitive() and abs(bal) > 0.01:
            left = round(vol * min(1, 1 - bal))
            right = round(vol * min(1, 1 + bal))
            sh(["pactl", "set-sink-volume", sink["name"],
                f"{left}%", f"{right}%"])
        else:
            sh(["pactl", "set-sink-volume", sink["name"], f"{vol}%"])
        sink["volume"], sink["balance"] = vol, round(bal, 2)

    def _out_vol_changed(self, _row, _p):
        if self._loading or not self._sinks:
            return
        self._apply_out_volume()

    def _balance_changed(self, _scale):
        if self._loading or not self._sinks:
            return
        self._apply_out_volume()

    def _out_mute_changed(self, row, _p):
        if self._loading or not self._sinks:
            return
        sink = self._current_sink()
        if sink is not None:
            sh(["pactl", "set-sink-mute", sink["name"],
                "1" if row.get_active() else "0"])

    def _test_speakers(self, _btn):
        sink = self._current_sink()
        if sink is None:
            return
        plays = []
        for ch in sink["channel_map"]:
            path = os.path.join(
                SOUND_DIR, CHANNEL_SOUNDS.get(ch, "audio-test-signal.oga"))
            if os.path.isfile(path):
                plays.append(
                    f"pw-play --target {shlex.quote(sink['name'])} "
                    f"--channel-map {shlex.quote(ch)} {shlex.quote(path)}")
        if not plays:
            self.win.toast(
                "Test sounds not found — install sound-theme-freedesktop")
            return
        subprocess.Popen(["sh", "-c", "; ".join(plays)],
                         stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
        self.win.toast(f"Testing {len(plays)} channel(s)")

    # ── Input handlers ────────────────────────────────────────────────────────

    def _in_device_changed(self, row, _p):
        if self._loading or not self._sources:
            return
        src = self._sources[row.get_selected()]
        sh(["pactl", "set-default-source", src["name"]])
        self._loading = True
        self._in_vol.set_value(src["volume"])
        self._in_mute.set_active(src["muted"])
        self._loading = False

    def _in_vol_changed(self, row, _p):
        if self._loading or not self._sources:
            return
        idx = self._in_device.get_selected()
        if idx < len(self._sources):
            sh(["pactl", "set-source-volume",
                self._sources[idx]["name"], f"{int(row.get_value())}%"])

    def _in_mute_changed(self, row, _p):
        if self._loading or not self._sources:
            return
        idx = self._in_device.get_selected()
        if idx < len(self._sources):
            sh(["pactl", "set-source-mute",
                self._sources[idx]["name"],
                "1" if row.get_active() else "0"])

    # ── Mixer ─────────────────────────────────────────────────────────────────

    def _rebuild_streams(self):
        for row in self._stream_rows:
            self._mixer_group.remove(row)
        self._stream_rows = []

        if not self._streams:
            row = Adw.ActionRow(title="No applications are playing audio")
            row.add_css_class("dim-label")
            self._mixer_group.add(row)
            self._stream_rows.append(row)
            return

        theme = Gtk.IconTheme.get_for_display(self.get_display())
        for st in self._streams:
            row = Adw.ActionRow(title=st["app"], subtitle=st["media"])
            icon = st["icon"] if st["icon"] and theme.has_icon(st["icon"]) \
                else "audio-x-generic-symbolic"
            row.add_prefix(Gtk.Image.new_from_icon_name(icon))

            scale = Gtk.Scale.new_with_range(
                Gtk.Orientation.HORIZONTAL, 0, 100, 1)
            scale.set_size_request(180, -1)
            scale.set_valign(Gtk.Align.CENTER)
            scale.set_value(st["volume"])
            scale.connect(
                "value-changed",
                lambda s, sid=st["id"]:
                    None if self._loading else
                    sh(["wpctl", "set-volume", str(sid),
                        f"{int(s.get_value())}%"]))
            row.add_suffix(scale)

            mute = Gtk.ToggleButton(icon_name="audio-volume-muted-symbolic",
                                    active=st["muted"],
                                    valign=Gtk.Align.CENTER,
                                    tooltip_text="Mute this application")
            mute.add_css_class("flat")
            mute.connect(
                "toggled",
                lambda b, sid=st["id"]:
                    None if self._loading else
                    sh(["wpctl", "set-mute", str(sid),
                        "1" if b.get_active() else "0"]))
            row.add_suffix(mute)

            self._mixer_group.add(row)
            self._stream_rows.append(row)

    def _poll_streams(self):
        """Keep the mixer in sync with apps starting/stopping playback.
        pw-dump runs in a worker thread (skipped while one is in flight)
        and rows are only rebuilt when the stream set changes, so a scale
        the user is dragging is never destroyed under the pointer."""
        if not self.get_mapped() or self._poll_pending:
            return GLib.SOURCE_CONTINUE
        self._poll_pending = True

        def deliver(streams):
            self._poll_pending = False
            if streams is None:
                return
            key = [(s["id"], s["app"], s["media"]) for s in streams]
            old = [(s["id"], s["app"], s["media"]) for s in self._streams]
            if key != old:
                self._streams = streams
                self._loading = True
                self._rebuild_streams()
                self._loading = False

        run_async(lambda: _get_streams(_pw_dump()), deliver)
        return GLib.SOURCE_CONTINUE

    # ── Profiles ──────────────────────────────────────────────────────────────

    def _rebuild_cards(self):
        for row in self._card_rows:
            self._profiles_group.remove(row)
        self._card_rows = []

        for card in self._cards:
            row = Adw.ComboRow(title=card["description"])
            row.set_model(Gtk.StringList.new(
                [desc for _idx, desc in card["profiles"]]))
            active = next((i for i, (idx, _d) in enumerate(card["profiles"])
                          if idx == card["active"]), 0)
            row.set_selected(active)
            row.connect("notify::selected", self._profile_changed, card)
            self._profiles_group.add(row)
            self._card_rows.append(row)

    def _profile_changed(self, row, _p, card):
        if self._loading:
            return
        idx, desc = card["profiles"][row.get_selected()]
        sh(["wpctl", "set-profile", str(card["id"]), str(idx)])
        self.win.toast(f"{card['description']}: {desc}")
        # A profile switch tears down and recreates the card's sinks —
        # reload once the new nodes exist.
        GLib.timeout_add(700, self._load)

    def _open_pavucontrol(self):
        try:
            subprocess.Popen(["pavucontrol"])
        except FileNotFoundError:
            self.win.toast("pavucontrol not found in PATH")
