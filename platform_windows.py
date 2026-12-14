"""Windows 10/11 desktop, audio, browser, and window-control adapter."""

import ctypes
import datetime
import io
import os
import subprocess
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
}


def _norm(raw: str) -> str:
    clean = str(raw or "").strip().lower().replace(" ", "_").replace("-", "_")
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


def open_terminal(target: str, projects: list[dict]) -> dict:
    folder = os.path.expanduser("~")
    t_low = target.strip().lower()
    for p in projects:
        if t_low in (str(p.get("name", "")).lower(), os.path.basename(str(p.get("path", ""))).lower()):
            cand = os.path.expanduser(str(p.get("path", "")))
            if os.path.isdir(cand):
                folder = cand
                break
    subprocess.Popen(["cmd", "/c", "start", "", "cmd", "/K", f"cd /d \"{folder}\""])
    return {"ok": True, "directory": folder}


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
    w = _find_window("youtube")
    if not w:
        return open_url(f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(query)}")
    w.activate()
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


def media_control(action: str, seconds=None, percent=None) -> dict:
    import pyautogui
    act = action.strip().lower()
    sec = max(5, min(3600, int(seconds))) if isinstance(seconds, (int, float)) else 10
    yt = _find_window("youtube")
    if act in ("forward", "forward_10s", "backward", "back_10s", "jump_start", "jump_end", "jump_percent", "fullscreen", "mute_tab"):
        if not yt:
            return {"ok": False, "error": "YouTube is not open right now."}
        yt.activate()
        time.sleep(0.08)
        if act in ("forward", "forward_10s", "backward", "back_10s"):
            is_fwd = act in ("forward", "forward_10s")
            k10, k5 = ("l", "right") if is_fwd else ("j", "left")
            for _ in range(sec // 10):
                pyautogui.press(k10)
            if sec % 10 >= 3:
                pyautogui.press(k5)
            return {"ok": True, "action": act, "seconds": sec}
        if act == "jump_start":
            pyautogui.press("0")
            return {"ok": True, "action": act}
        if act == "jump_end":
            pyautogui.press("9")
            return {"ok": True, "action": act, "percent": 90}
        if act == "jump_percent":
            digit = str(min(9, max(0, round(int(percent or 50) / 10))))
            pyautogui.press(digit)
            return {"ok": True, "action": act, "percent": int(digit) * 10}
        pyautogui.press("f" if act == "fullscreen" else "m")
        return {"ok": True, "action": act}
    mkeys = {"play_pause": "playpause", "next": "nexttrack", "previous": "prevtrack"}
    if act in mkeys:
        pyautogui.press(mkeys[act])
        return {"ok": True, "action": act}
    return {"ok": False, "error": f"Unknown media action '{act}'"}


def window_control(action: str, app_name: str = "", second_app: str = "", steps=None) -> dict:
    import pyautogui
    act = action.strip().lower()
    rep = max(1, min(15, int(steps))) if isinstance(steps, (int, float)) else 1
    if act in ("page_back", "page_forward", "refresh", "close_tab", "scroll_down", "scroll_up", "scroll_top", "scroll_bottom"):
        w = _find_window("chrome") or _find_window("edge") or _find_window("youtube")
        if not w:
            return {"ok": False, "error": "No browser window is currently open."}
        w.activate()
        time.sleep(0.08)
        if act == "page_back": pyautogui.hotkey("alt", "left")
        elif act == "page_forward": pyautogui.hotkey("alt", "right")
        elif act == "refresh": pyautogui.hotkey("ctrl", "r")
        elif act == "close_tab": pyautogui.hotkey("ctrl", "w")
        elif act == "scroll_top": pyautogui.press("home")
        elif act == "scroll_bottom": pyautogui.press("end")
        else:
            for _ in range(rep):
                pyautogui.press("pagedown" if act == "scroll_down" else "pageup")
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

    k = _norm(app_name)
    w = _find_window("visual studio code" if k == "vscode" else k)
    if not w:
        return {"ok": False, "error": f"{k} is not open."}
    if act == "focus": w.activate()
    elif act == "minimize": w.minimize()
    elif act == "maximize": w.maximize()
    else: return {"ok": False, "error": f"Unknown window action '{act}'"}
    return {"ok": True, "action": act, "app": k}


def bluetooth_control(action: str, device: str) -> dict:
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
    if act == "lock_screen":
        ctypes.windll.user32.LockWorkStation()
        return {"ok": True, "action": act}
    return {"ok": False, "error": f"Unknown system action '{act}'"}


def is_headphone_output() -> bool:
    return False


def duck_other_streams(state: dict) -> None:
    pass


def restore_ducked_streams(state: dict) -> None:
    pass
