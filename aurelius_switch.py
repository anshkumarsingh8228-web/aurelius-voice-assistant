#!/usr/bin/env python3
"""Small always-on-top overlay switch for aurelius-voice.service."""

import subprocess
import threading

SERVICE = "aurelius-voice.service"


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
    return is_active()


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

    last_state: list[bool | None] = [None]
    busy = [False]

    def apply_ui(active: bool) -> None:
        if active == last_state[0]:
            return
        last_state[0] = active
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

    def refresh() -> bool:
        if not busy[0]:
            apply_ui(is_active())
        return True

    def on_toggle(_btn):
        if busy[0]:
            return
        busy[0] = True
        toggle_btn.set_sensitive(False)
        target = not is_active()

        def worker():
            active = set_state(target)
            def done():
                apply_ui(active)
                toggle_btn.set_sensitive(True)
                busy[0] = False
                return False
            GLib.idle_add(done)

        threading.Thread(target=worker, daemon=True).start()

    toggle_btn.connect("clicked", on_toggle)
    close_btn.connect("clicked", lambda _b: Gtk.main_quit())
    win.connect("destroy", Gtk.main_quit)

    apply_ui(is_active())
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
