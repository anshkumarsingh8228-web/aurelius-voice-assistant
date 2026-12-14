"""Linux desktop, audio, browser, and window-control adapter (X11 + PulseAudio/PipeWire)."""

import datetime
import os
import re
import shutil
import subprocess
import time

APP_ALIASES = {
    "google_chrome": "chrome",
    "browser": "chrome",
    "yt": "youtube",
    "vs_code": "vscode",
    "code": "vscode",
    "visual_studio_code": "vscode",
    "file_manager": "files",
    "calc": "calculator",
}

BUILTIN_WM_HINTS = {
    "chrome": "google-chrome",
    "vscode": "code",
    "terminal": "terminal",
    "files": "nemo",
}


def _gui_env() -> dict[str, str]:
    env = os.environ.copy()
    env.setdefault("DISPLAY", ":0")
    xauth = os.path.expanduser("~/.Xauthority")
    if os.path.exists(xauth):
        env.setdefault("XAUTHORITY", xauth)
    return env


def _spawn(cmd: list[str]) -> None:
    subprocess.Popen(cmd, env=_gui_env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def _norm(raw: str) -> str:
    clean = str(raw or "").strip().lower().replace(" ", "_").replace("-", "_")
    return APP_ALIASES.get(clean, clean)


def _find_desktop_entry(query: str) -> tuple[str | None, str | None]:
    needle = query.lower().replace("_", "").replace("-", "").replace(" ", "")
    if not needle:
        return None, None
    app_dirs = [
        os.path.expanduser("~/.local/share/applications"),
        "/usr/share/applications",
        "/var/lib/snapd/desktop/applications",
        "/var/lib/flatpak/exports/share/applications",
    ]
    best = None
    for d in app_dirs:
        if not os.path.isdir(d):
            continue
        try:
            for fname in os.listdir(d):
                if not fname.endswith(".desktop"):
                    continue
                fpath = os.path.join(d, fname)
                name_val = ""
                wm_val = ""
                no_display = False
                try:
                    with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                        for line in f:
                            if line.startswith("NoDisplay=true"):
                                no_display = True
                            elif line.startswith("Name=") and not name_val:
                                name_val = line.split("=", 1)[1].strip()
                            elif line.startswith("StartupWMClass="):
                                wm_val = line.split("=", 1)[1].strip()
                except OSError:
                    continue
                if no_display:
                    continue
                stem = fname[:-8].lower().replace("_", "").replace("-", "").replace(".", "")
                norm_name = name_val.lower().replace("_", "").replace("-", "").replace(" ", "")
                score = 3 if needle in (norm_name, stem) else (2 if needle in norm_name or needle in stem else 0)
                if score and (best is None or score > best[0]):
                    wm_hint = wm_val or fname[:-8]
                    best = (score, fname, wm_hint)
                    if score == 3:
                        return fname, wm_hint
        except OSError:
            continue
    return (best[1], best[2]) if best else (None, None)


def _find_windows_by_class(wm_class_substr: str) -> list[str]:
    res = subprocess.run(["wmctrl", "-l", "-x"], env=_gui_env(), capture_output=True, text=True, timeout=1.5)
    needle = wm_class_substr.lower()
    wids = []
    for line in (res.stdout or "").splitlines():
        parts = line.split(None, 3)
        if len(parts) >= 3 and needle in parts[2].lower():
            wids.append(parts[0])
    return wids


def _resolve_wm_class(key: str) -> str:
    _, wm_hint = _find_desktop_entry(key)
    return wm_hint or BUILTIN_WM_HINTS.get(key, key)


def _browser_bin() -> str:
    for b in ("google-chrome", "chromium", "chromium-browser", "firefox", "xdg-open"):
        p = shutil.which(b)
        if p:
            return p
    return "xdg-open"


def open_app(raw_name: str) -> dict:
    key = _norm(raw_name)
    if key == "terminal":
        for term in ("gnome-terminal", "xfce4-terminal", "konsole", "kitty", "alacritty", "x-terminal-emulator"):
            if shutil.which(term):
                _spawn([term])
                return {"ok": True, "launched": "terminal"}
        return {"ok": False, "error": "No supported terminal emulator found."}
    if key == "files":
        for fm in ("nemo", "nautilus", "dolphin", "thunar", "xdg-open"):
            if shutil.which(fm):
                _spawn([fm, os.path.expanduser("~")])
                return {"ok": True, "launched": "files"}
    desktop_id, _ = _find_desktop_entry("google-chrome" if key == "chrome" else key)
    if desktop_id:
        _spawn(["gtk-launch", desktop_id])
        return {"ok": True, "launched": key}
    if shutil.which(key):
        _spawn([key])
        return {"ok": True, "launched": key}
    return {"ok": False, "error": f"App '{key}' not found on system."}


def close_app(raw_name: str) -> dict:
    key = _norm(raw_name)
    wc = _resolve_wm_class("google-chrome" if key == "chrome" else key)
    wids = _find_windows_by_class(wc)
    if not wids:
        return {"ok": False, "error": f"{key} is not currently open."}
    targets = [wids[-1]] if key == "terminal" else wids
    env = _gui_env()
    for wid in targets:
        subprocess.run(["wmctrl", "-i", "-c", wid], env=env, timeout=1.5)
    return {"ok": True, "closed": key, "windows_closed": len(targets)}


def open_terminal(target: str, projects: list[dict]) -> dict:
    folder = os.path.expanduser("~")
    t_low = target.strip().lower()
    for p in projects:
        if t_low in (str(p.get("name", "")).lower(), os.path.basename(str(p.get("path", ""))).lower()):
            cand = os.path.expanduser(str(p.get("path", "")))
            if os.path.isdir(cand):
                folder = cand
                break
    for term in ("gnome-terminal", "xfce4-terminal", "konsole", "x-terminal-emulator"):
        if shutil.which(term):
            if term == "gnome-terminal":
                _spawn([term, f"--working-directory={folder}"])
            else:
                _spawn([term])
            return {"ok": True, "directory": folder}
    return {"ok": False, "error": "No terminal emulator found."}


def open_url(url: str, new_tab: bool = False) -> dict:
    env = _gui_env()
    wids = _find_windows_by_class("google-chrome") or _find_windows_by_class("chromium") or _find_windows_by_class("firefox")
    if wids and not new_tab:
        subprocess.run(["wmctrl", "-i", "-a", wids[-1]], env=env, timeout=1.5)
        time.sleep(0.15)
        subprocess.run(["xdotool", "key", "--clearmodifiers", "ctrl+l"], env=env, timeout=1.5)
        time.sleep(0.08)
        subprocess.run(["xdotool", "key", "--clearmodifiers", "ctrl+a"], env=env, timeout=1.5)
        time.sleep(0.05)
        subprocess.run(["xdotool", "type", "--clearmodifiers", "--delay", "4", url], env=env, timeout=4.0)
        time.sleep(0.05)
        subprocess.run(["xdotool", "key", "--clearmodifiers", "Return"], env=env, timeout=1.5)
        return {"ok": True, "url": url, "reused_tab": True}
    _spawn([_browser_bin(), url])
    return {"ok": True, "url": url, "reused_tab": False}


def _youtube_window_id() -> str | None:
    _, yt_wm = _find_desktop_entry("youtube")
    if yt_wm:
        wids = _find_windows_by_class(yt_wm)
        if wids:
            return wids[-1]
    res = subprocess.run(["wmctrl", "-l"], env=_gui_env(), capture_output=True, text=True, timeout=1.5)
    for line in (res.stdout or "").splitlines():
        if "youtube" in line.lower():
            return line.split(None, 1)[0]
    return None


def search_youtube(query: str) -> dict:
    env = _gui_env()
    wid = _youtube_window_id()
    if not wid:
        open_res = open_app("youtube")
        if open_res.get("ok"):
            for _ in range(16):
                time.sleep(0.25)
                wid = _youtube_window_id()
                if wid:
                    break
        if not wid:
            return open_url(f"https://www.youtube.com/results?search_query={query.replace(' ', '+')}")
        time.sleep(1.2)
    subprocess.run(["wmctrl", "-i", "-a", wid], env=env, timeout=1.5)
    time.sleep(0.2)
    subprocess.run(["xdotool", "key", "--clearmodifiers", "Escape"], env=env, timeout=1.5)
    time.sleep(0.05)
    subprocess.run(["xdotool", "key", "--clearmodifiers", "slash"], env=env, timeout=1.5)
    time.sleep(0.15)
    subprocess.run(["xdotool", "key", "--clearmodifiers", "ctrl+a"], env=env, timeout=1.5)
    time.sleep(0.05)
    subprocess.run(["xdotool", "type", "--clearmodifiers", "--delay", "10", query], env=env, timeout=3.0)
    time.sleep(0.05)
    subprocess.run(["xdotool", "key", "--clearmodifiers", "Return"], env=env, timeout=1.5)
    return {"ok": True, "searched": query}


def play_youtube_video(video_id: str) -> dict:
    url = f"https://www.youtube.com/watch?v={video_id}"
    desktop_id, _ = _find_desktop_entry("youtube")
    if desktop_id and desktop_id.startswith("chrome-") and shutil.which("google-chrome"):
        app_id = desktop_id.replace("chrome-", "").replace("-Default.desktop", "")
        wid = _youtube_window_id()
        if wid:
            subprocess.run(["wmctrl", "-i", "-c", wid], env=_gui_env(), timeout=1.5)
            time.sleep(0.25)
        _spawn(["google-chrome", "--profile-directory=Default", f"--app-id={app_id}", f"--app-launch-url-for-shortcuts-menu-item={url}"])
        return {"ok": True, "video_id": video_id}
    return open_url(url)


def _has_active_media_stream() -> bool:
    try:
        res = subprocess.run(["pactl", "list", "sink-inputs"], capture_output=True, text=True, timeout=0.8)
        for line in (res.stdout or "").splitlines():
            s = line.strip()
            if s.startswith("application.name = "):
                app = s.split("=", 1)[1].strip().strip('"')
                if "python3" not in app.lower():
                    return True
    except Exception:
        pass
    return False


def media_control(action: str, seconds=None, percent=None) -> dict:
    act = action.strip().lower()
    sec = max(5, min(3600, int(seconds))) if isinstance(seconds, (int, float)) else 10
    env = _gui_env()
    yt_wid = _youtube_window_id()

    if act in ("forward", "forward_10s", "backward", "back_10s", "jump_start", "jump_end", "jump_percent"):
        if not yt_wid:
            return {"ok": False, "error": "YouTube is not open right now."}
        subprocess.run(["wmctrl", "-i", "-a", yt_wid], env=env, timeout=1.5)
        time.sleep(0.08)
        if act in ("forward", "forward_10s", "backward", "back_10s"):
            is_fwd = act in ("forward", "forward_10s")
            k10, k5 = ("l", "Right") if is_fwd else ("j", "Left")
            rep10 = sec // 10
            if rep10 > 0:
                subprocess.run(["xdotool", "key", "--clearmodifiers", "--repeat", str(rep10), "--delay", "5", k10], env=env, timeout=5.0)
            if sec % 10 >= 3:
                subprocess.run(["xdotool", "key", "--clearmodifiers", k5], env=env, timeout=1.5)
            return {"ok": True, "action": act, "seconds": sec}
        if act == "jump_start":
            subprocess.run(["xdotool", "key", "--clearmodifiers", "0"], env=env, timeout=1.5)
            return {"ok": True, "action": "jump_start"}
        if act == "jump_end":
            subprocess.run(["xdotool", "key", "--clearmodifiers", "9"], env=env, timeout=1.5)
            return {"ok": True, "action": "jump_end", "percent": 90}
        digit = str(min(9, max(0, round((int(percent or 50)) / 10))))
        subprocess.run(["xdotool", "key", "--clearmodifiers", digit], env=env, timeout=1.5)
        return {"ok": True, "action": "jump_percent", "percent": int(digit) * 10}

    yt_keys = {"fullscreen": "f", "mute_tab": "m"}
    if act in yt_keys:
        if not yt_wid:
            return {"ok": False, "error": "YouTube is not open right now."}
        subprocess.run(["wmctrl", "-i", "-a", yt_wid], env=env, timeout=1.5)
        time.sleep(0.08)
        subprocess.run(["xdotool", "key", "--clearmodifiers", yt_keys[act]], env=env, timeout=1.5)
        return {"ok": True, "action": act}

    if yt_wid and act in ("play_pause", "next", "previous"):
        yt_nav = {"play_pause": "k", "next": "Shift+n", "previous": "Shift+p"}
        subprocess.run(["wmctrl", "-i", "-a", yt_wid], env=env, timeout=1.5)
        time.sleep(0.08)
        subprocess.run(["xdotool", "key", "--clearmodifiers", yt_nav[act]], env=env, timeout=1.5)
        return {"ok": True, "action": act}

    xf_keys = {"play_pause": "XF86AudioPlay", "next": "XF86AudioNext", "previous": "XF86AudioPrev"}
    if act in xf_keys:
        if not _has_active_media_stream():
            return {"ok": False, "error": "No video or audio is currently playing."}
        subprocess.run(["xdotool", "key", xf_keys[act]], env=env, timeout=1.5)
        return {"ok": True, "action": act}
    return {"ok": False, "error": f"Unknown media action '{act}'"}


def window_control(action: str, app_name: str = "", second_app: str = "", steps=None) -> dict:
    act = action.strip().lower()
    rep = max(1, min(15, int(steps))) if isinstance(steps, (int, float)) else 1
    env = _gui_env()
    if act == "next_workspace":
        subprocess.run(["xdotool", "key", "--clearmodifiers", "ctrl+alt+Right"], env=env, timeout=1.5)
        return {"ok": True, "action": act}
    if act == "prev_workspace":
        subprocess.run(["xdotool", "key", "--clearmodifiers", "ctrl+alt+Left"], env=env, timeout=1.5)
        return {"ok": True, "action": act}
    browser_keys = {
        "page_back": "Alt+Left", "page_forward": "Alt+Right", "refresh": "ctrl+r",
        "close_tab": "ctrl+w", "scroll_down": "Page_Down", "scroll_up": "Page_Up",
        "scroll_top": "Home", "scroll_bottom": "End",
    }
    if act in browser_keys:
        wids = _find_windows_by_class("google-chrome") or _find_windows_by_class("chromium") or _find_windows_by_class("firefox")
        if not wids:
            yt = _youtube_window_id()
            wids = [yt] if yt else []
        if not wids:
            return {"ok": False, "error": "No browser or YouTube window is currently open."}
        subprocess.run(["wmctrl", "-i", "-a", wids[-1]], env=env, timeout=1.5)
        time.sleep(0.08)
        for _ in range(rep if act in ("scroll_down", "scroll_up") else 1):
            subprocess.run(["xdotool", "key", "--clearmodifiers", browser_keys[act]], env=env, timeout=1.5)
        return {"ok": True, "action": act}

    def _ensure(raw: str) -> tuple[str, str | None]:
        k = _norm(raw)
        wc = _resolve_wm_class("google-chrome" if k == "chrome" else k)
        ws = _find_windows_by_class(wc)
        if not ws:
            if not open_app(k).get("ok"):
                return k, None
            for _ in range(20):
                time.sleep(0.25)
                ws = _find_windows_by_class(wc)
                if ws:
                    break
        return k, (ws[-1] if ws else None)

    def _tile(wid: str, side: str) -> None:
        subprocess.run(["wmctrl", "-i", "-r", wid, "-b", "remove,maximized_vert,maximized_horz"], env=env, timeout=1.5)
        subprocess.run(["wmctrl", "-i", "-a", wid], env=env, timeout=1.5)
        time.sleep(0.15)
        subprocess.run(["xdotool", "key", "--clearmodifiers", "Super_L+Left" if side == "left" else "Super_L+Right"], env=env, timeout=1.5)

    if act == "split_screen":
        lk, lw = _ensure(app_name)
        rk, rw = _ensure(second_app)
        if not lw or not rw:
            return {"ok": False, "error": "Could not open or find both windows."}
        _tile(lw, "left")
        time.sleep(0.2)
        _tile(rw, "right")
        return {"ok": True, "action": "split_screen", "left": lk, "right": rk}
    if act in ("tile_left", "tile_right"):
        k, w = _ensure(app_name)
        if not w:
            return {"ok": False, "error": f"Window for {k} not found."}
        _tile(w, "left" if act == "tile_left" else "right")
        return {"ok": True, "action": act, "app": k}

    k = _norm(app_name)
    ws = _find_windows_by_class(_resolve_wm_class("google-chrome" if k == "chrome" else k))
    if not ws:
        return {"ok": False, "error": f"{k} window is not open."}
    wid = ws[-1]
    if act == "focus":
        subprocess.run(["wmctrl", "-i", "-a", wid], env=env, timeout=1.5)
        return {"ok": True, "action": "focus", "app": k}
    if act == "minimize":
        subprocess.run(["xdotool", "windowminimize", wid], env=env, timeout=1.5)
        return {"ok": True, "action": "minimize", "app": k}
    if act == "maximize":
        subprocess.run(["wmctrl", "-i", "-r", wid, "-b", "toggle,maximized_vert,maximized_horz"], env=env, timeout=1.5)
        return {"ok": True, "action": "maximize", "app": k}
    return {"ok": False, "error": f"Unknown window action '{act}'"}


def bluetooth_control(action: str, device: str) -> dict:
    act = action.strip().lower()
    if act not in ("connect", "disconnect"):
        return {"ok": False, "error": f"Unknown bluetooth action '{act}'"}
    res = subprocess.run(["bluetoothctl", "devices"], capture_output=True, text=True, timeout=3)
    q = device.strip().lower()
    for line in (res.stdout or "").splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and parts[0] == "Device" and q in parts[2].lower():
            op = subprocess.run(["bluetoothctl", act, parts[1]], capture_output=True, text=True, timeout=10)
            if op.returncode == 0:
                return {"ok": True, "action": act, "device": parts[2]}
            return {"ok": False, "error": (op.stdout or op.stderr or "bluetoothctl failed").strip()}
    return {"ok": False, "error": f"Paired Bluetooth device '{device}' not found."}


def system_control(action: str, value=None, mode: str = "", save_to_disk: bool = False) -> dict:
    act = action.strip().lower()
    step = max(1, min(50, int(value))) if isinstance(value, (int, float)) else 15
    if act == "volume_up":
        subprocess.run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"+{step}%"], check=True, timeout=2)
        return {"ok": True, "action": act, "step": step}
    if act == "volume_down":
        subprocess.run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"-{step}%"], check=True, timeout=2)
        return {"ok": True, "action": act, "step": step}
    if act == "volume_set":
        pct = max(0, min(100, int(value) if isinstance(value, (int, float)) else 50))
        subprocess.run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{pct}%"], check=True, timeout=2)
        return {"ok": True, "action": act, "percent": pct}
    if act == "mute":
        subprocess.run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "1"], check=True, timeout=2)
        return {"ok": True, "action": act}
    if act == "unmute":
        subprocess.run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "0"], check=True, timeout=2)
        return {"ok": True, "action": act}
    if act in ("brightness_up", "brightness_down", "brightness_set"):
        if shutil.which("brightnessctl"):
            arg = f"{max(5, min(100, int(value or 70)))}%" if act == "brightness_set" else ("+15%" if act == "brightness_up" else "15%-")
            subprocess.run(["brightnessctl", "set", arg], check=True, timeout=2)
            return {"ok": True, "action": act}
        dest, path, iface = "org.cinnamon.SettingsDaemon.Power", "/org/cinnamon/SettingsDaemon/Power", "org.cinnamon.SettingsDaemon.Power.Screen"
        if act == "brightness_set":
            pct = max(5, min(100, int(value) if isinstance(value, (int, float)) else 70))
            subprocess.run(["gdbus", "call", "--session", "--dest", dest, "--object-path", path, "--method", f"{iface}.SetPercentage", str(pct)], env=_gui_env(), check=True, timeout=2)
            return {"ok": True, "action": act, "percent": pct}
        m = "StepUp" if act == "brightness_up" else "StepDown"
        for _ in range(2):
            subprocess.run(["gdbus", "call", "--session", "--dest", dest, "--object-path", path, "--method", f"{iface}.{m}"], env=_gui_env(), check=True, timeout=2)
        return {"ok": True, "action": act}
    if act == "power_profile":
        pmap = {"power-saver": "power-saver", "saver": "power-saver", "eco": "power-saver", "balanced": "balanced", "normal": "balanced", "performance": "performance", "high": "performance"}
        prof = pmap.get(mode.strip().lower())
        if not prof or not shutil.which("powerprofilesctl"):
            return {"ok": False, "error": "Invalid power profile or powerprofilesctl unavailable."}
        subprocess.run(["powerprofilesctl", "set", prof], check=True, timeout=2)
        return {"ok": True, "action": act, "mode": prof}
    if act == "screenshot":
        if save_to_disk:
            out_dir = os.path.expanduser("~/Pictures/Screenshots")
            os.makedirs(out_dir, exist_ok=True)
            out_file = os.path.join(out_dir, f"Screenshot_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.png")
            subprocess.run(["gnome-screenshot", "-f", out_file], env=_gui_env(), check=True, timeout=4)
            if shutil.which("xclip"):
                subprocess.run(["xclip", "-selection", "clipboard", "-t", "image/png", "-i", out_file], env=_gui_env(), timeout=2)
            return {"ok": True, "action": "screenshot", "saved_to": out_file, "clipboard": True}
        subprocess.run(["gnome-screenshot", "-c"], env=_gui_env(), check=True, timeout=4)
        return {"ok": True, "action": "screenshot", "clipboard": True}
    if act == "lock_screen":
        for cmd in (["loginctl", "lock-session"], ["cinnamon-screensaver-command", "-l"], ["xdg-screensaver", "lock"]):
            if shutil.which(cmd[0]):
                _spawn(cmd)
                return {"ok": True, "action": act}
        return {"ok": False, "error": "No screen lock command found."}
    return {"ok": False, "error": f"Unknown system action '{act}'"}


def is_headphone_output() -> bool:
    try:
        res = subprocess.run(["pactl", "get-default-sink"], capture_output=True, text=True, timeout=0.4)
        out = (res.stdout or "").lower()
        return "bluez_output." in out or "headphone" in out
    except Exception:
        return False


def duck_other_streams(state: dict) -> None:
    try:
        res = subprocess.run(["pactl", "list", "sink-inputs"], capture_output=True, text=True, timeout=0.8)
        cur_id, cur_vol, cur_app, entries = None, None, "", []
        for line in (res.stdout or "").splitlines():
            s = line.strip()
            if s.startswith("Sink Input #"):
                if cur_id:
                    entries.append((cur_id, cur_app, cur_vol))
                cur_id, cur_vol, cur_app = s.split("#", 1)[1].strip(), None, ""
            elif s.startswith("Volume:") and cur_vol is None:
                m = re.search(r"(\d+)%", s)
                if m:
                    cur_vol = int(m.group(1))
            elif s.startswith("application.name = "):
                cur_app = s.split("=", 1)[1].strip().strip('"')
        if cur_id:
            entries.append((cur_id, cur_app, cur_vol))
        for sid, app, vol in entries:
            if sid in state or "python3" in app.lower():
                continue
            if vol is not None and vol > 40:
                if subprocess.run(["pactl", "set-sink-input-volume", sid, "35%"], capture_output=True, timeout=0.6).returncode == 0:
                    state[sid] = f"{vol}%"
    except Exception:
        pass


def restore_ducked_streams(state: dict) -> None:
    for sid, orig in list(state.items()):
        try:
            subprocess.run(["pactl", "set-sink-input-volume", sid, orig], capture_output=True, timeout=0.6)
        except Exception:
            pass
    state.clear()
