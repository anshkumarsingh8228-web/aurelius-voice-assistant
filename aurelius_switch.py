#!/usr/bin/env python3
"""Small always-on-top overlay switch for aurelius-voice.service."""

import os
import subprocess

SERVICE = "aurelius-voice.service"
DESKTOP_FILES = (
    os.path.expanduser("~/.local/share/applications/aurelius-toggle.desktop"),
    os.path.expanduser("~/Desktop/Aurelius-Toggle.desktop"),
)


def is_active() -> bool:
    return (
        subprocess.run(
            ["systemctl", "--user", "is-active", "--quiet", SERVICE],
            capture_output=True,
        ).returncode
        == 0
    )


def set_state(turn_on: bool) -> bool:
    cmd = "start" if turn_on else "stop"
    subprocess.run(["systemctl", "--user", cmd, SERVICE], capture_output=True)
    active = is_active()
    icon = "audio-input-microphone" if active else "microphone-sensitivity-muted"
    for path in DESKTOP_FILES:
        if os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    lines = fh.readlines()
                with open(path, "w", encoding="utf-8") as fh:
                    for ln in lines:
                        if ln.startswith("Icon="):
                            fh.write(f"Icon={icon}\n")
                        else:
                            fh.write(ln)
            except Exception:
                pass
    return active


def run_gtk() -> None:
    import gi

    gi.require_version("Gtk", "3.0")
    from gi.repository import GLib, Gtk

    win = Gtk.Window(title="Aurelius")
    win.set_default_size(270, 120)
    win.set_resizable(False)
    win.set_position(Gtk.WindowPosition.CENTER)
    win.set_keep_above(True)
    win.set_border_width(16)
    win.set_icon_name("audio-input-microphone")

    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    win.add(box)

    status_lbl = Gtk.Label()
    status_lbl.set_xalign(0.5)
    box.pack_start(status_lbl, False, False, 0)

    btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    btn_row.set_homogeneous(True)
    box.pack_start(btn_row, False, False, 0)

    toggle_btn = Gtk.Button()
    close_btn = Gtk.Button(label="Close")
    btn_row.pack_start(toggle_btn, True, True, 0)
    btn_row.pack_start(close_btn, True, True, 0)

    def refresh() -> bool:
        active = is_active()
        if active:
            status_lbl.set_markup(
                "<span foreground='#2ecc71' weight='bold' size='large'>● Aurelius: ON</span>\n"
                "<span size='small'>Listening for 'Hey Aurelius'</span>"
            )
            toggle_btn.set_label("Turn OFF")
        else:
            status_lbl.set_markup(
                "<span foreground='#e74c3c' weight='bold' size='large'>● Aurelius: OFF</span>\n"
                "<span size='small'>Voice assistant stopped</span>"
            )
            toggle_btn.set_label("Turn ON")
        return True

    def on_toggle(_btn):
        toggle_btn.set_sensitive(False)
        set_state(not is_active())
        refresh()
        toggle_btn.set_sensitive(True)

    toggle_btn.connect("clicked", on_toggle)
    close_btn.connect("clicked", lambda _b: Gtk.main_quit())
    win.connect("destroy", Gtk.main_quit)

    refresh()
    GLib.timeout_add(1500, refresh)
    win.show_all()
    Gtk.main()


if __name__ == "__main__":
    try:
        run_gtk()
    except Exception:
        active = is_active()
        action = "Turn OFF" if active else "Turn ON"
        msg = f"Aurelius is currently {'ON (Listening)' if active else 'OFF (Stopped)'}."
        res = subprocess.run(
            ["zenity", "--question", "--title=Aurelius", f"--text={msg}", f"--ok-label={action}", "--cancel-label=Close"],
            capture_output=True,
        )
        if res.returncode == 0:
            set_state(not active)
