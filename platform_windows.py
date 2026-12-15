"""Windows 10/11 desktop, audio, browser, and window-control adapter."""

import ctypes
import datetime
import io
import os
import subprocess
import threading
import time
import urllib.parse

APP_COMMANDS = {
    "chrome": ["cmd", "/c", "start", "", "chrome"],
    "edge": ["cmd", "/c", "start", "", "msedge"],
    "vscode": ["cmd", "/c", "start", "", "code"],
    "terminal": ["cmd", "/c", "start", "", "wt"],
    "files": ["explorer"],
    "calculator": ["calc"],
    "notepad": ["notepad"],
    "settings": ["cmd", "/c", "start", "", "ms-settings:"],
    "youtube": ["cmd", "/c", "start", "", "https://www.youtube.com"],
    "whatsapp": ["cmd", "/c", "start", "", "https://web.whatsapp.com"],
    "instagram": ["cmd", "/c", "start", "", "https://www.instagram.com"],
    "chatgpt": ["cmd", "/c", "start", "", "https://chatgpt.com"],
    "gemini": ["cmd", "/c", "start", "", "https://gemini.google.com"],
    "github": ["cmd", "/c", "start", "", "https://github.com"],
    "gmail": ["cmd", "/c", "start", "", "https://mail.google.com"],
    "drive": ["cmd", "/c", "start", "", "https://drive.google.com"],
}

APP_ALIASES = {
    "google_chrome": "chrome",
    "browser": "chrome",
    "yt": "youtube",
    "vs_code": "vscode",
    "code": "vscode",
    "file_manager": "files",
    "explorer": "files",
    "calc": "calculator",
    "youtube_pwa": "youtube",
}


def _norm(raw: str) -> str:
    clean = str(raw or "").strip().lower().replace(" ", "_").replace("-", "_")
    if clean.endswith("_pwa") and len(clean) > 4:
        clean = clean[:-4]
    return APP_ALIASES.get(clean, clean)


def _find_start_menu_shortcut(query: str) -> str | None:
    needle = query.lower().replace("_", "").replace("-", "").replace(" ", "")
    dirs = [
        os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), r"Microsoft\Windows\Start Menu\Programs"),
        os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs"),
    ]
    for base in dirs:
        if not os.path.isdir(base):
            continue
        for root, _, files in os.walk(base):
            for f in files:
                if f.lower().endswith(".lnk"):
                    stem = f[:-4].lower().replace(" ", "").replace("-", "").replace("_", "")
                    if needle in stem:
                        return os.path.join(root, f)
    return None


def _find_window(title_hint: str):
    import pygetwindow as gw
    hint = title_hint.lower()
    for w in gw.getAllWindows():
        if w.title and hint in w.title.lower():
            return w
    return None


def open_app(raw_name: str) -> dict:
    key = _norm(raw_name)
    cmd = APP_COMMANDS.get(key)
    if cmd:
        subprocess.Popen(cmd, shell=False)
        return {"ok": True, "launched": key}
    lnk = _find_start_menu_shortcut(key)
    if lnk:
        os.startfile(lnk)
        return {"ok": True, "launched": key}
    try:
        subprocess.Popen(["cmd", "/c", "start", "", key], shell=False)
        return {"ok": True, "launched": key}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def close_app(raw_name: str) -> dict:
    key = _norm(raw_name)
    w = _find_window("visual studio code" if key == "vscode" else key)
    if not w:
        return {"ok": False, "error": f"{key} window is not open."}
    w.close()
    return {"ok": True, "closed": key}


def _resolve_project_dir(target: str, projects: list[dict]) -> str:
    folder = os.path.expanduser("~")
    t_low = str(target or "").strip().lower()
    if not t_low or t_low in ("home", "~"):
        return folder
    for p in projects:
        if t_low in (str(p.get("name", "")).lower(), os.path.basename(str(p.get("path", ""))).lower()):
            cand = os.path.expanduser(str(p.get("path", "")))
            if os.path.isdir(cand):
                return cand
    return folder


def open_terminal(target: str, projects: list[dict]) -> dict:
    folder = _resolve_project_dir(target, projects)
    subprocess.Popen(["cmd", "/c", "start", "", "cmd", "/K", f"cd /d \"{folder}\""])
    return {"ok": True, "directory": folder}


def project_task(task: str, target: str, projects: list[dict]) -> dict:
    act = task.strip().lower()
    folder = _resolve_project_dir(target, projects)
    if act == "open_vscode":
        subprocess.Popen(["cmd", "/c", "start", "", "code", folder], shell=False)
        return {"ok": True, "task": "open_vscode", "directory": folder}
    if act == "git_status":
        r = subprocess.run(["git", "-C", folder, "status", "--porcelain"], capture_output=True, text=True, timeout=3)
        if r.returncode != 0:
            return {"ok": False, "error": f"'{os.path.basename(folder)}' is not a git repo."}
        lines = [ln for ln in (r.stdout or "").splitlines() if ln.strip()]
        return {"ok": True, "directory": os.path.basename(folder), "changed_files": len(lines)}
    return {"ok": False, "error": f"Unknown project task '{act}'"}


def open_url(url: str, new_tab: bool = False) -> dict:
    import pyautogui
    w = _find_window("chrome") or _find_window("edge")
    if w and not new_tab:
        w.activate()
        time.sleep(0.15)
        pyautogui.hotkey("ctrl", "l")
        time.sleep(0.08)
        pyautogui.write(url, interval=0.005)
        pyautogui.press("enter")
        return {"ok": True, "url": url, "reused_tab": True}
    subprocess.Popen(["cmd", "/c", "start", "", url])
    return {"ok": True, "url": url, "reused_tab": False}


def search_youtube(query: str) -> dict:
    import pyautogui
    if query.strip().lower() in ("home", "homepage", "youtube home", "home page"):
        return open_url("https://www.youtube.com/")
    w = _find_window("youtube")
    if not w:
        return open_url(f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(query)}")
    w.activate()
    if not query.strip():
        return {"ok": True, "opened": "youtube"}
    time.sleep(0.2)
    pyautogui.press("escape")
    pyautogui.press("/")
    time.sleep(0.12)
    pyautogui.hotkey("ctrl", "a")
    pyautogui.write(query, interval=0.01)
    pyautogui.press("enter")
    return {"ok": True, "searched": query}


def play_youtube_video(video_id: str) -> dict:
    return open_url(f"https://www.youtube.com/watch?v={video_id}")


def media_control(action: str, seconds=None, percent=None, yt_history: list | None = None) -> dict:
    import pyautogui
    act = action.strip().lower()
    sec = max(5, min(3600, int(seconds))) if isinstance(seconds, (int, float)) else 10
    yt = _find_window("youtube") or _find_window("chrome") or _find_window("edge") or _find_window("firefox") or _find_window("vlc")
    is_yt = bool(yt and "youtube" in (yt.title or "").lower())
    if act in ("forward", "forward_10s", "backward", "back_10s", "jump_start", "jump_end", "jump_percent", "fullscreen", "mute_tab", "theater", "cinema_mode"):
        if not yt:
            return {"ok": False, "error": "No browser or media window is open right now."}
        yt.activate()
        time.sleep(0.08)
        if act in ("forward", "forward_10s", "backward", "back_10s"):
            is_fwd = act in ("forward", "forward_10s")
            if is_yt:
                k10, k5 = ("l", "right") if is_fwd else ("j", "left")
                for _ in range(sec // 10):
                    pyautogui.press(k10)
                if sec % 10 >= 3:
                    pyautogui.press(k5)
            else:
                k5 = "right" if is_fwd else "left"
                for _ in range(max(1, min(120, round(sec / 5)))):
                    pyautogui.press(k5)
            return {"ok": True, "action": act, "seconds": sec}
        if act == "jump_start":
            pyautogui.press("0" if is_yt else "home")
            return {"ok": True, "action": act}
        if act == "jump_end":
            pyautogui.press("9")
            return {"ok": True, "action": act, "percent": 90}
        if act == "jump_percent":
            digit = str(min(9, max(0, round(int(percent or 50) / 10))))
            pyautogui.press(digit)
            return {"ok": True, "action": act, "percent": int(digit) * 10}
        key = "f" if act == "fullscreen" else ("t" if act in ("theater", "cinema_mode") else "m")
        pyautogui.press(key)
        return {"ok": True, "action": act}
    if yt and act == "previous":
        t_before = yt.title
        sw = ctypes.windll.user32.GetSystemMetrics(0)
        sh = ctypes.windll.user32.GetSystemMetrics(1)
        was_fs = yt.width >= sw - 8 and yt.height >= sh - 8
        yt.activate(); time.sleep(0.08)
        pyautogui.hotkey("shift", "p")
        time.sleep(0.35)
        if yt.title == t_before:
            if yt_history and len(yt_history) >= 2:
                yt_history.pop()
                prev_vid, prev_title = yt_history[-1]
                play_youtube_video(prev_vid)
                return {"ok": True, "action": "previous", "playing": prev_title}
            if was_fs:
                pyautogui.press("f"); time.sleep(0.15); pyautogui.hotkey("alt", "left")
                return {"ok": True, "action": "exited_fullscreen_back"}
            return {"ok": False, "error": "No previous video in history."}
        return {"ok": True, "action": "previous"}
    mkeys = {"play_pause": "playpause", "next": "nexttrack", "previous": "prevtrack"}
    if act in mkeys:
        pyautogui.press(mkeys[act])
        return {"ok": True, "action": act}
    return {"ok": False, "error": f"Unknown media action '{act}'"}


def window_control(action: str, app_name: str = "", second_app: str = "", steps=None, yt_history: list | None = None) -> dict:
    import pyautogui
    act = action.strip().lower()
    rep = max(1, min(15, int(steps))) if isinstance(steps, (int, float)) else 1
    if act == "next_workspace":
        pyautogui.hotkey("ctrl", "win", "right")
        return {"ok": True, "action": act}
    if act == "prev_workspace":
        pyautogui.hotkey("ctrl", "win", "left")
        return {"ok": True, "action": act}
    if act in ("page_back", "page_forward", "refresh", "close_tab", "scroll_down", "scroll_up", "scroll_top", "scroll_bottom"):
        w = _find_window("youtube") or _find_window("chrome") or _find_window("edge")
        if not w:
            return {"ok": False, "error": "No browser window is currently open."}
        w.activate()
        time.sleep(0.08)
        if act == "page_back":
            sw = ctypes.windll.user32.GetSystemMetrics(0)
            sh = ctypes.windll.user32.GetSystemMetrics(1)
            if w.width >= sw - 8 and w.height >= sh - 8:
                return media_control("previous", yt_history=yt_history)
            pyautogui.hotkey("alt", "left")
        elif act == "page_forward": pyautogui.hotkey("alt", "right")
        elif act == "refresh": pyautogui.hotkey("ctrl", "r")
        elif act == "close_tab": pyautogui.hotkey("ctrl", "w")
        elif act == "scroll_top": pyautogui.scroll(4000)
        elif act == "scroll_bottom": pyautogui.scroll(-4000)
        else:
            amt = min(3000, max(240, rep * 400))
            pyautogui.scroll(-amt if act == "scroll_down" else amt)
        return {"ok": True, "action": act}

    def _ensure(raw: str):
        k = _norm(raw)
        hint = "visual studio code" if k == "vscode" else k
        w = _find_window(hint)
        if not w:
            open_app(k)
            for _ in range(20):
                time.sleep(0.25)
                w = _find_window(hint)
                if w:
                    break
        return k, w

    if act == "split_screen":
        lk, lw = _ensure(app_name)
        rk, rw = _ensure(second_app)
        if not lw or not rw:
            return {"ok": False, "error": "Could not open or find both windows."}
        lw.activate(); time.sleep(0.15); pyautogui.hotkey("win", "left")
        time.sleep(0.2)
        rw.activate(); time.sleep(0.15); pyautogui.hotkey("win", "right")
        return {"ok": True, "action": "split_screen", "left": lk, "right": rk}
    if act in ("tile_left", "tile_right"):
        k, w = _ensure(app_name)
        if not w:
            return {"ok": False, "error": f"{k} not open."}
        w.activate(); time.sleep(0.15)
        pyautogui.hotkey("win", "left" if act == "tile_left" else "right")
        return {"ok": True, "action": act, "app": k}

    if act == "maximize":
        k, w = _ensure(app_name)
        if not w:
            return {"ok": False, "error": f"{k} not open."}
        w.activate(); w.maximize()
        return {"ok": True, "action": act, "app": k}
    k = _norm(app_name)
    w = _find_window("visual studio code" if k == "vscode" else k)
    if not w:
        return {"ok": False, "error": f"{k} is not open."}
    if act == "focus": w.activate()
    elif act == "minimize": w.minimize()
    else: return {"ok": False, "error": f"Unknown window action '{act}'"}
    return {"ok": True, "action": act, "app": k}


def bluetooth_control(action: str, device: str = "") -> dict:
    act = action.strip().lower()
    if act in ("on", "power_on", "enable", "off", "power_off", "disable"):
        state = "On" if act in ("on", "power_on", "enable") else "Off"
        ps = (
            "$op=[Windows.Devices.Radios.Radio,Windows.Devices.Radios,ContentType=WindowsRuntime]::GetRadiosAsync();"
            "while($op.Status -eq 'Started'){Start-Sleep -Milliseconds 50};"
            "$bt=$op.GetResults() | Where-Object {$_.Kind -eq 'Bluetooth'} | Select-Object -First 1;"
            f"if(-not $bt){{exit 1}}; $s=$bt.SetStateAsync('{state}');"
            "while($s.Status -eq 'Started'){Start-Sleep -Milliseconds 50}"
        )
        res = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=6)
        if res.returncode == 0:
            return {"ok": True, "action": f"power_{state.lower()}"}
        subprocess.Popen(["cmd", "/c", "start", "", "ms-settings:bluetooth"])
        return {"ok": True, "opened": "bluetooth_settings", "note": "Opened Windows Bluetooth settings."}
    subprocess.Popen(["cmd", "/c", "start", "", "ms-settings:bluetooth"])
    return {"ok": True, "opened": "bluetooth_settings", "note": "Opened Windows Bluetooth settings."}


def _volume_iface():
    from ctypes import cast, POINTER
    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    devices = AudioUtilities.GetSpeakers()
    iface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
    return cast(iface, POINTER(IAudioEndpointVolume))


def system_control(action: str, value=None, mode: str = "", save_to_disk: bool = False) -> dict:
    act = action.strip().lower()
    step = max(1, min(50, int(value))) if isinstance(value, (int, float)) else 15
    if act in ("volume_up", "volume_down", "volume_set", "mute", "unmute"):
        vol = _volume_iface()
        cur = vol.GetMasterVolumeLevelScalar()
        if act == "volume_up": vol.SetMasterVolumeLevelScalar(min(1.0, cur + step / 100.0), None)
        elif act == "volume_down": vol.SetMasterVolumeLevelScalar(max(0.0, cur - step / 100.0), None)
        elif act == "volume_set": vol.SetMasterVolumeLevelScalar(max(0.0, min(1.0, int(value or 50) / 100.0)), None)
        elif act == "mute": vol.SetMute(1, None)
        elif act == "unmute": vol.SetMute(0, None)
        return {"ok": True, "action": act}
    if act in ("brightness_up", "brightness_down", "brightness_set"):
        pct = max(5, min(100, int(value or 70))) if act == "brightness_set" else None
        ps = (
            f"(Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightnessMethods).WmiSetBrightness(1, {pct})"
            if pct is not None else
            f"$b=(Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightness).CurrentBrightness; "
            f"$n=[Math]::Max(5,[Math]::Min(100,$b{'+' if act=='brightness_up' else '-'}15)); "
            f"(Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightnessMethods).WmiSetBrightness(1,$n)"
        )
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True, timeout=4)
        return {"ok": True, "action": act}
    if act == "screenshot":
        from PIL import ImageGrab
        import win32clipboard
        img = ImageGrab.grab()
        saved = None
        if save_to_disk:
            out_dir = os.path.join(os.path.expanduser("~"), "Pictures", "Screenshots")
            os.makedirs(out_dir, exist_ok=True)
            saved = os.path.join(out_dir, f"Screenshot_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.png")
            img.save(saved, "PNG")
        buf = io.BytesIO()
        img.convert("RGB").save(buf, "BMP")
        data = buf.getvalue()[14:]
        win32clipboard.OpenClipboard()
        try:
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardData(win32clipboard.CF_DIB, data)
        finally:
            win32clipboard.CloseClipboard()
        res = {"ok": True, "action": "screenshot", "clipboard": True}
        if saved:
            res["saved_to"] = saved
        return res
    if act in ("hotspot_on", "hotspot_off"):
        method = "StartTetheringAsync" if act == "hotspot_on" else "StopTetheringAsync"
        ps = (
            "$p=[Windows.Networking.Connectivity.NetworkInformation,Windows.Networking.Connectivity,ContentType=WindowsRuntime]::GetInternetConnectionProfile();"
            "if(-not $p){exit 1};"
            "$m=[Windows.Networking.NetworkOperators.NetworkOperatorTetheringManager,Windows.Networking.NetworkOperators,ContentType=WindowsRuntime]::CreateFromConnectionProfile($p);"
            f"$op=$m.{method}(); while($op.Status -eq 'Started'){{Start-Sleep -Milliseconds 50}}"
        )
        res = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=8)
        if res.returncode == 0:
            return {"ok": True, "action": act}
        return {"ok": False, "error": "Could not toggle Windows Mobile Hotspot."}
    if act == "lock_screen":
        ctypes.windll.user32.LockWorkStation()
        return {"ok": True, "action": act}
    if act == "sleep":
        threading.Timer(0.8, lambda: ctypes.windll.powrprof.SetSuspendState(0, 0, 0)).start()
        return {"ok": True, "action": "sleep"}
    if act == "hibernate":
        threading.Timer(0.8, lambda: subprocess.Popen(["shutdown", "/h"])).start()
        return {"ok": True, "action": "hibernate"}
    if act == "health_status":
        return get_system_health()
    return {"ok": False, "error": f"Unknown system action '{act}'"}


def get_system_health() -> dict:
    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong),
            ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]
    stat = MEMORYSTATUSEX()
    stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
    total_gb = round(stat.ullTotalPhys / (1024 ** 3), 1)
    used_gb = round((stat.ullTotalPhys - stat.ullAvailPhys) / (1024 ** 3), 1)
    return {"ok": True, "ram_percent": float(stat.dwMemoryLoad), "ram_used_gb": used_gb, "ram_total_gb": total_gb}


def is_headphone_output() -> bool:
    return False


def duck_other_streams(state: dict) -> None:
    pass


def restore_ducked_streams(state: dict) -> None:
    pass


def get_clipboard_text() -> str:
    import win32clipboard
    try:
        win32clipboard.OpenClipboard()
        try:
            if win32clipboard.IsClipboardFormatAvailable(win32clipboard.CF_UNICODETEXT):
                data = win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT)
                return str(data or "")
        finally:
            win32clipboard.CloseClipboard()
    except Exception:
        pass
    return ""


def set_clipboard_text(text: str) -> bool:
    import win32clipboard
    try:
        win32clipboard.OpenClipboard()
        try:
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardData(win32clipboard.CF_UNICODETEXT, text)
            return True
        finally:
            win32clipboard.CloseClipboard()
    except Exception:
        return False


def paste_text(text: str) -> dict:
    import pyautogui
    clean = str(text or "").strip()
    if not clean:
        return {"ok": False, "error": "No text provided to type."}
    if not set_clipboard_text(clean):
        return {"ok": False, "error": "Could not write text to Windows clipboard."}
    time.sleep(0.05)
    pyautogui.hotkey("ctrl", "v")
    return {"ok": True, "typed": clean}


def notify(title: str, message: str) -> None:
    safe_t = title.replace("'", "''")
    safe_m = message.replace("'", "''")
    ps = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$n = New-Object System.Windows.Forms.NotifyIcon; "
        "$n.Icon = [System.Drawing.SystemIcons]::Information; "
        "$n.Visible = $true; "
        f"$n.ShowBalloonTip(5000, '{safe_t}', '{safe_m}', [System.Windows.Forms.ToolTipIcon]::Info); "
        "Start-Sleep -Seconds 6; $n.Dispose()"
    )
    try:
        subprocess.Popen(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps])
    except Exception:
        pass
