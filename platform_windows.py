"""Windows 10/11 desktop, audio, browser, and window-control adapter."""

import base64
import ctypes
import datetime
import io
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.parse
import winreg

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

_PS_AWAIT_HELPER = (
    "Add-Type -AssemblyName System.Runtime.WindowsRuntime\n"
    "$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {\n"
    "    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and "
    "$_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'\n"
    "})[0]\n"
    "function Await($WinRtTask, $ResultType) {\n"
    "    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)\n"
    "    $netTask = $asTask.Invoke($null, @($WinRtTask))\n"
    "    $netTask.Wait(-1) | Out-Null\n"
    "    return $netTask.Result\n"
    "}\n"
)


def _run_quiet(cmd: list[str], timeout: int = 6) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, creationflags=_NO_WINDOW)


def _popen_quiet(cmd: list[str]) -> subprocess.Popen:
    return subprocess.Popen(cmd, shell=False, creationflags=_NO_WINDOW)


def _run_ps_script(script: str, timeout: int = 8) -> subprocess.CompletedProcess:
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return _run_quiet(["powershell", "-NoProfile", "-EncodedCommand", encoded], timeout=timeout)


def _find_app_path_reg(exe_name: str) -> str | None:
    exe = exe_name if exe_name.lower().endswith(".exe") else f"{exe_name}.exe"
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe}") as k:
                val, _ = winreg.QueryValueEx(k, "")
                if val and os.path.exists(val.strip('"')):
                    return val.strip('"')
        except OSError:
            pass
    return None


_START_APPS_CACHE: tuple[float, list[tuple[str, str]]] = (0.0, [])
_RECENT_LAUNCHES: dict[str, float] = {}


def _get_start_apps() -> list[tuple[str, str]]:
    global _START_APPS_CACHE
    now = time.monotonic()
    if _START_APPS_CACHE[1] and (now - _START_APPS_CACHE[0]) < 60.0:
        return _START_APPS_CACHE[1]
    ps = "$apps = Get-StartApps; foreach ($a in $apps) { Write-Output ($a.Name + '|' + $a.AppID) }"
    items: list[tuple[str, str]] = []
    try:
        res = _run_ps_script(ps, timeout=6)
        if res.returncode == 0:
            for line in (res.stdout or "").splitlines():
                if "|" not in line:
                    continue
                name, app_id = line.split("|", 1)
                norm_name = name.strip().lower().replace("_", "").replace("-", "").replace(" ", "")
                if norm_name and app_id.strip():
                    items.append((norm_name, app_id.strip()))
            if items:
                _START_APPS_CACHE = (now, items)
    except Exception:
        pass
    return items


def _find_start_app_id(query: str, pwa_only: bool = False) -> str | None:
    needle = query.lower().replace("_", "").replace("-", "").replace(" ", "")
    if not needle:
        return None
    best: tuple[tuple[int, int], str] | None = None
    for norm_name, app_id in _get_start_apps():
        base_name = re.sub(r"\(\d+\)$", "", norm_name)
        is_pwa = "_crx_" in app_id.lower()
        if pwa_only and not (is_pwa or base_name == needle):
            continue
        if base_name == needle:
            score = 4
        elif base_name.startswith(needle):
            score = 3
        elif needle in base_name:
            score = 2
        else:
            continue
        if is_pwa:
            score += 1
        rank = (score, -len(base_name))
        if best is None or rank > best[0]:
            best = (rank, app_id)
    return best[1] if best else None

APP_URLS = {
    "settings": "ms-settings:",
    "youtube": "https://www.youtube.com",
    "whatsapp": "https://web.whatsapp.com",
    "instagram": "https://www.instagram.com",
    "chatgpt": "https://chatgpt.com",
    "gemini": "https://gemini.google.com",
    "github": "https://github.com",
    "gmail": "https://mail.google.com",
    "drive": "https://drive.google.com",
}

APP_EXES = {
    "chrome": "chrome.exe",
    "edge": "msedge.exe",
    "vscode": "code",
    "files": "explorer.exe",
    "calculator": "calc.exe",
    "notepad": "notepad.exe",
}

APP_ALIASES = {
    "google_chrome": "chrome",
    "browser": "chrome",
    "yt": "youtube",
    "you_tube": "youtube",
    "chat_gpt": "chatgpt",
    "vs_code": "vscode",
    "code": "vscode",
    "file_manager": "files",
    "explorer": "files",
    "calc": "calculator",
    "youtube_pwa": "youtube",
    "local_send": "localsend",
    "store": "microsoft_store",
    "ms_store": "microsoft_store",
    "command_prompt": "cmd",
    "cmd_prompt": "cmd",
    "cmd_terminal": "cmd",
    "windows_powershell": "powershell",
    "power_shell": "powershell",
    "powershell_terminal": "powershell",
    "pwsh": "powershell",
    "windows_terminal": "terminal",
}


def _norm(raw: str) -> str:
    clean = str(raw or "").strip().lower().replace(" ", "_").replace("-", "_")
    if clean.endswith("_pwa") and len(clean) > 4:
        clean = clean[:-4]
    return APP_ALIASES.get(clean, clean)


def _compact(raw: str) -> str:
    return str(raw or "").strip().lower().replace(" ", "").replace("_", "").replace("-", "")


def _find_start_menu_shortcut(query: str) -> str | None:
    needle = query.lower().replace("_", "").replace("-", "").replace(" ", "")
    if not needle:
        return None
    dirs = [
        os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs"),
        os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), r"Microsoft\Windows\Start Menu\Programs"),
    ]
    best: tuple[tuple[int, int], str] | None = None
    for base in dirs:
        if not base or not os.path.isdir(base):
            continue
        for root, _, files in os.walk(base):
            for f in files:
                if not f.lower().endswith(".lnk"):
                    continue
                tokens = set(re.split(r"[^a-z0-9]+", f[:-4].lower()))
                stem = f[:-4].lower().replace(" ", "").replace("-", "").replace("_", "")
                if needle not in stem:
                    continue
                if "uninstall" in tokens and "uninstall" not in needle:
                    continue
                if stem == needle:
                    score = 4
                elif stem.startswith(needle):
                    score = 3
                else:
                    score = 2
                # Avoid picking PowerShell ISE or (x86) variants unless explicitly requested
                if "ise" in tokens and "ise" not in needle:
                    score -= 2
                if "x86" in tokens and "x86" not in needle:
                    score -= 1
                rank = (score, -len(stem))
                if best is None or rank > best[0]:
                    best = (rank, os.path.join(root, f))
    return best[1] if best else None


_NEW_CONSOLE = getattr(subprocess, "CREATE_NEW_CONSOLE", 0x00000010)
_TERMINAL_EXES = {"windowsterminal", "cmd", "powershell", "pwsh", "mintty", "bash"}
_TERMINAL_ANCESTOR_EXES = _TERMINAL_EXES | {"conhost", "openconsole"}
_TERMINAL_CLASSES = {"ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS"}
_TERMINAL_TARGET_KEYS = {"terminal", "cmd", "powershell"}
_LAUNCHED_TERMINAL_PIDS: list[int] = []


def _track_terminal_pid(pid: int) -> None:
    if pid and pid > 0:
        if pid in _LAUNCHED_TERMINAL_PIDS:
            _LAUNCHED_TERMINAL_PIDS.remove(pid)
        _LAUNCHED_TERMINAL_PIDS.append(pid)
        if len(_LAUNCHED_TERMINAL_PIDS) > 20:
            del _LAUNCHED_TERMINAL_PIDS[:-20]


def _get_ancestor_pids() -> set[int]:
    import ctypes.wintypes as wt

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wt.DWORD),
            ("cntUsage", wt.DWORD),
            ("th32ProcessID", wt.DWORD),
            ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
            ("th32ModuleID", wt.DWORD),
            ("cntThreads", wt.DWORD),
            ("th32ParentProcessID", wt.DWORD),
            ("pcPriClassBase", wt.LONG),
            ("dwFlags", wt.DWORD),
            ("szExeFile", wt.WCHAR * 260),
        ]

    ancestors: set[int] = set()
    try:
        k32 = ctypes.windll.kernel32
        snap = k32.CreateToolhelp32Snapshot(0x00000002, 0)
        if snap in (0, -1, ctypes.c_void_p(-1).value):
            return ancestors
        try:
            parents: dict[int, int] = {}
            pe = PROCESSENTRY32W()
            pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
            if k32.Process32FirstW(snap, ctypes.byref(pe)):
                while True:
                    parents[int(pe.th32ProcessID)] = int(pe.th32ParentProcessID)
                    if not k32.Process32NextW(snap, ctypes.byref(pe)):
                        break
            cur = os.getpid()
            while cur and cur not in ancestors:
                ancestors.add(cur)
                cur = parents.get(cur, 0)
        finally:
            k32.CloseHandle(snap)
    except Exception:
        pass
    return ancestors


def _is_terminal_window(w) -> bool:
    if w.exe:
        return w.exe in _TERMINAL_EXES
    return w.cls in _TERMINAL_CLASSES


def _own_console_hwnd() -> int:
    try:
        return int(ctypes.windll.kernel32.GetConsoleWindow() or 0)
    except Exception:
        return 0


def _is_own_terminal(w, own_hwnd: int | None = None, ancestors: set[int] | None = None) -> bool:
    if own_hwnd is None:
        own_hwnd = _own_console_hwnd()
    if own_hwnd and w._hWnd == own_hwnd:
        return True
    if ancestors is None:
        ancestors = _get_ancestor_pids()
    return bool(w.pid and w.pid in ancestors and (w.exe in _TERMINAL_ANCESTOR_EXES or w.cls in _TERMINAL_CLASSES))


def _matches_terminal_key(w, key: str) -> bool:
    if not _is_terminal_window(w):
        return False
    if key == "terminal":
        return True
    if key == "cmd":
        if w.exe == "cmd":
            return True
        if w.exe == "windowsterminal":
            tc = _compact(w.title)
            return "commandprompt" in tc or "cmd" in tc
        return not w.exe and "cmd" in _compact(w.title)
    if key == "powershell":
        if w.exe in ("powershell", "pwsh"):
            return True
        if w.exe == "windowsterminal":
            return "powershell" in _compact(w.title)
        return not w.exe and "powershell" in _compact(w.title)
    return False


def _find_wt_exe() -> str | None:
    wt = shutil.which("wt") or _find_app_path_reg("wt")
    if wt:
        return wt
    cand = os.path.join(os.environ.get("LOCALAPPDATA", ""), r"Microsoft\WindowsApps\wt.exe")
    return cand if os.path.exists(cand) else None


def _launch_shell(shell: str, folder: str | None = None, raw_name: str = "") -> dict:
    target_dir = folder if (folder and os.path.isdir(folder)) else os.path.expanduser("~")
    if shell == "powershell":
        sys_ps = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), r"System32\WindowsPowerShell\v1.0\powershell.exe")
        if "pwsh" in raw_name.lower():
            exe = shutil.which("pwsh") or shutil.which("powershell.exe") or sys_ps
        else:
            exe = shutil.which("powershell.exe") or (sys_ps if os.path.exists(sys_ps) else None) or shutil.which("pwsh")
        if not exe:
            return {"ok": False, "error": "PowerShell executable could not be found."}
    else:
        exe = shutil.which("cmd.exe") or "cmd.exe"

    wt = _find_wt_exe()
    if wt:
        proc = _popen_quiet([wt, "-w", "new", "-d", target_dir, exe])
        _track_terminal_pid(proc.pid)
        return {"ok": True, "launched": shell, "terminal": "windows_terminal", "directory": target_dir, "pid": proc.pid}

    if shell == "powershell":
        proc = subprocess.Popen([exe], cwd=target_dir, creationflags=_NEW_CONSOLE)
    else:
        proc = subprocess.Popen([exe, "/K", f'cd /d "{target_dir}"'], cwd=target_dir, creationflags=_NEW_CONSOLE)
    _track_terminal_pid(proc.pid)
    return {"ok": True, "launched": shell, "directory": target_dir, "pid": proc.pid}


_WINDOW_HINTS = {
    "terminal": ("windowsterminal", "cmd", "commandprompt", "powershell", "pwsh", "terminal", "gitbash", "mingw", "wsl"),
    "powershell": ("windowspowershell", "powershell", "pwsh"),
    "cmd": ("commandprompt", "cmd.exe", "cmd"),
    "vscode": ("visualstudiocode", "code"),
    "microsoft_store": ("microsoftstore", "winstore"),
    "localsend": ("localsend",),
    "files": ("fileexplorer", "explorer"),
}

_WINDOW_EXES = {
    "terminal": ("windowsterminal", "cmd", "powershell", "pwsh", "mintty", "bash"),
    "powershell": ("powershell", "pwsh"),
    "cmd": ("cmd",),
    "chrome": ("chrome",),
    "edge": ("msedge",),
    "firefox": ("firefox",),
    "vscode": ("code",),
    "vlc": ("vlc",),
    "notepad": ("notepad",),
    "calculator": ("calculatorapp", "calc"),
    "microsoft_store": ("winstore.app",),
    "localsend": ("localsend_app", "localsend"),
    "files": ("explorer",),
}

_SKIP_CLASSES = {"Progman", "WorkerW", "Windows.UI.Core.CoreWindow", "MSCTFIME UI", "IME", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}


class _WinInfo:
    """Lightweight Win32 window wrapper preserving Z-order and exe metadata."""

    def __init__(self, hwnd: int, title: str, exe: str, cls: str, pid: int, rect: tuple[int, int, int, int]):
        self._hWnd = hwnd
        self.title = title
        self.exe = exe
        self.cls = cls
        self.pid = pid
        self.left, self.top, right, bottom = rect
        self.width = right - self.left
        self.height = bottom - self.top

    @property
    def isMinimized(self) -> bool:
        return bool(ctypes.windll.user32.IsIconic(self._hWnd))

    def restore(self) -> None:
        ctypes.windll.user32.ShowWindow(self._hWnd, 9)

    def minimize(self) -> None:
        ctypes.windll.user32.ShowWindow(self._hWnd, 6)

    def maximize(self) -> None:
        ctypes.windll.user32.ShowWindow(self._hWnd, 3)

    def activate(self) -> None:
        ctypes.windll.user32.SetForegroundWindow(self._hWnd)

    def close(self) -> None:
        ctypes.windll.user32.PostMessageW(self._hWnd, 0x0010, 0, 0)


def _exe_for_pid(pid: int) -> str:
    import win32api
    import win32con
    import win32process
    try:
        h = win32api.OpenProcess(win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        try:
            path = win32process.GetModuleFileNameEx(h, 0)
            return os.path.splitext(os.path.basename(path))[0].lower()
        finally:
            win32api.CloseHandle(h)
    except Exception:
        return ""


def _iter_visible_windows() -> list[_WinInfo]:
    import win32gui
    import win32process
    wins: list[_WinInfo] = []

    def cb(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return
        title = (win32gui.GetWindowText(hwnd) or "").strip()
        if not title:
            return
        cls = win32gui.GetClassName(hwnd) or ""
        if cls in _SKIP_CLASSES:
            return
        rect = win32gui.GetWindowRect(hwnd)
        if rect[2] - rect[0] <= 0 or rect[3] - rect[1] <= 0:
            return
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        exe = _exe_for_pid(pid)
        if exe == "textinputhost":
            return
        wins.append(_WinInfo(hwnd, title, exe, cls, pid, rect))

    win32gui.EnumWindows(cb, None)
    return wins


def _find_matching_windows(title_hint: str) -> list[_WinInfo]:
    import win32gui
    raw = str(title_hint or "").strip().lower()
    wins = _iter_visible_windows()
    if not raw:
        fg = win32gui.GetForegroundWindow()
        for w in wins:
            if w._hWnd == fg:
                return [w]
        return wins[:1]

    key = _norm(raw)
    comp = _compact(raw)
    hints = [_compact(h) for h in _WINDOW_HINTS.get(key, (comp,))]
    if comp and comp not in hints:
        hints.append(comp)
    exe_targets = set(_WINDOW_EXES.get(key, ()))
    if comp:
        exe_targets.add(comp)

    if key in _TERMINAL_TARGET_KEYS:
        own_hwnd = _own_console_hwnd()
        ancestors = _get_ancestor_pids()
        non_own = [w for w in wins if _matches_terminal_key(w, key) and not _is_own_terminal(w, own_hwnd, ancestors)]
        if non_own:
            return non_own
        return [w for w in wins if _matches_terminal_key(w, key)]

    exact_title = [w for w in wins if w.title.strip().lower() == raw]
    if exact_title:
        return exact_title

    exe_matches = [w for w in wins if w.exe and w.exe in exe_targets]
    if exe_matches:
        return exe_matches

    title_matches = [w for w in wins if any(h and h in _compact(w.title) for h in hints)]
    if title_matches:
        return title_matches

    # Multi-word fallback: e.g. "chrome youtube" matches exe/title containing all tokens
    tokens = [t for t in re.split(r"[^a-z0-9]+", raw) if t]
    if len(tokens) > 1:
        tok_matches = [
            w for w in wins
            if all(t in f"{w.exe} {w.title}".lower() for t in tokens)
        ]
        if tok_matches:
            return tok_matches
    return []


def _find_window(title_hint: str):
    matches = _find_matching_windows(title_hint)
    return matches[0] if matches else None


def _activate_window(w) -> None:
    if not w:
        return
    hwnd = getattr(w, "_hWnd", None)
    if not hwnd:
        return
    user32 = ctypes.windll.user32
    try:
        if w.isMinimized:
            user32.ShowWindow(hwnd, 9)
        if not user32.SetForegroundWindow(hwnd):
            # Fallback: brief Alt press unlocks foreground restriction on Windows
            user32.keybd_event(0x12, 0, 0, 0)
            user32.keybd_event(0x12, 0, 2, 0)
            user32.SetForegroundWindow(hwnd)
        for _ in range(10):
            if user32.GetForegroundWindow() == hwnd:
                break
            time.sleep(0.05)
    except Exception:
        pass


_LAST_SCREENSHOT_PATH = [""]


def open_app(raw_name: str, new_window: bool = False) -> dict:
    key = _norm(raw_name)
    if not key:
        return {"ok": False, "error": "No app name provided."}
    if not new_window and key not in ("terminal", "powershell", "cmd"):
        existing = _find_matching_windows(key) or _find_matching_windows(raw_name)
        if existing:
            _activate_window(existing[0])
            return {"ok": True, "reused": key, "already_open": True}
    if key == "settings":
        os.startfile(APP_URLS[key])
        return {"ok": True, "launched": key}
    if key in APP_URLS:
        _RECENT_LAUNCHES[key] = time.monotonic()
        lnk = _find_start_menu_shortcut(key)
        if lnk:
            os.startfile(lnk)
            return {"ok": True, "launched": key, "pwa": True}
        app_id = _find_start_app_id(key, pwa_only=True)
        if app_id:
            _popen_quiet(["explorer.exe", f"shell:AppsFolder\\{app_id}"])
            return {"ok": True, "launched": key, "pwa": True}
        os.startfile(APP_URLS[key])
        return {"ok": True, "launched": key}
    if key in ("powershell", "cmd"):
        return _launch_shell(key, raw_name=raw_name)
    if key == "terminal":
        wt = _find_wt_exe()
        if wt:
            _popen_quiet([wt, "-w", "new", "-d", os.path.expanduser("~")])
            return {"ok": True, "launched": "terminal"}
        app_id = _find_start_app_id("terminal")
        if app_id:
            _popen_quiet(["explorer.exe", f"shell:AppsFolder\\{app_id}"])
            return {"ok": True, "launched": "terminal"}
        return _launch_shell("cmd")
    exe_hint = APP_EXES.get(key)
    if exe_hint:
        exe_path = shutil.which(exe_hint) or _find_app_path_reg(exe_hint)
        if exe_path:
            _popen_quiet([exe_path])
            return {"ok": True, "launched": key}
    lnk = _find_start_menu_shortcut(key)
    if lnk:
        os.startfile(lnk)
        return {"ok": True, "launched": key}
    app_id = _find_start_app_id(key)
    if app_id:
        _popen_quiet(["explorer.exe", f"shell:AppsFolder\\{app_id}"])
        return {"ok": True, "launched": key}
    direct = shutil.which(key) or _find_app_path_reg(key)
    if direct:
        _popen_quiet([direct])
        return {"ok": True, "launched": key}
    return {"ok": False, "error": f"App '{raw_name}' is not installed or could not be found."}


def _is_process_elevated(pid: int) -> bool:
    """Return True if the given PID is running elevated (or inaccessible due to UIPI)."""
    if not pid or pid <= 0:
        return False
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    TOKEN_QUERY = 0x0008
    TokenElevation = 20
    k32 = ctypes.windll.kernel32
    adv = ctypes.windll.advapi32
    h_proc = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h_proc:
        err = k32.GetLastError()
        # ERROR_ACCESS_DENIED (5) from non-elevated caller indicates protected/elevated process
        return err == 5
    try:
        h_tok = ctypes.c_void_p()
        if not adv.OpenProcessToken(h_proc, TOKEN_QUERY, ctypes.byref(h_tok)):
            return False
        try:
            elev = ctypes.c_uint32(0)
            ret_len = ctypes.c_uint32(0)
            ok = adv.GetTokenInformation(h_tok, TokenElevation, ctypes.byref(elev), ctypes.sizeof(elev), ctypes.byref(ret_len))
            return bool(ok and elev.value)
        finally:
            k32.CloseHandle(h_tok)
    finally:
        k32.CloseHandle(h_proc)


def _uipi_blocked_error(w: _WinInfo) -> dict | None:
    if w and w.pid and _is_process_elevated(w.pid) and not _is_process_elevated(os.getpid()):
        return {
            "ok": False,
            "elevated": True,
            "error": f"'{w.title}' is running as Administrator; Aurelius cannot control elevated windows from a non-admin session.",
        }
    return None


def _close_window_obj(w: _WinInfo, label: str) -> dict:
    uipi = _uipi_blocked_error(w)
    if uipi:
        return uipi
    hwnd = w._hWnd
    user32 = ctypes.windll.user32
    user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
    for _ in range(12):
        time.sleep(0.05)
        if not user32.IsWindow(hwnd) or not user32.IsWindowVisible(hwnd):
            if w.pid in _LAUNCHED_TERMINAL_PIDS:
                _LAUNCHED_TERMINAL_PIDS.remove(w.pid)
            return {"ok": True, "closed": label, "title": w.title}
    user32.PostMessageW(hwnd, 0x0112, 0xF060, 0)  # WM_SYSCOMMAND SC_CLOSE
    for _ in range(6):
        time.sleep(0.05)
        if not user32.IsWindow(hwnd) or not user32.IsWindowVisible(hwnd):
            if w.pid in _LAUNCHED_TERMINAL_PIDS:
                _LAUNCHED_TERMINAL_PIDS.remove(w.pid)
            return {"ok": True, "closed": label, "title": w.title}
    return {"ok": False, "error": f"Could not close {label} ('{w.title}'). It may require confirmation or elevated privileges."}


def _close_terminal_app(raw_name: str) -> dict | None:
    key = _norm(raw_name)
    raw_low = str(raw_name or "").strip().lower()
    if "ise" in re.split(r"[^a-z0-9]+", raw_low):
        return None
    own_hwnd = _own_console_hwnd()
    ancestors = _get_ancestor_pids()
    all_terms = [w for w in _iter_visible_windows() if _is_terminal_window(w) and not _is_own_terminal(w, own_hwnd, ancestors)]

    if key in ("opened_terminal", "last_terminal", "recent_terminal", "aurelius_terminal"):
        by_pid = {w.pid: w for w in all_terms}
        for pid in reversed(_LAUNCHED_TERMINAL_PIDS):
            if pid in by_pid:
                w = by_pid[pid]
                return _close_window_obj(w, w.exe or "terminal")
        return {"ok": False, "error": "No terminal opened by Aurelius is currently open."}

    if key in _TERMINAL_TARGET_KEYS:
        matches = [w for w in all_terms if _matches_terminal_key(w, key)]
    else:
        exact_title = [w for w in all_terms if w.title.strip().lower() == raw_low]
        if exact_title:
            matches = exact_title
        elif any(tok in raw_low for tok in ("terminal", "powershell", "pwsh", "cmd", "command prompt", "administrator:", "system32", "bash", "mintty", "wsl")):
            sub_title = [w for w in all_terms if raw_low and raw_low in w.title.strip().lower()]
            if not sub_title:
                return None
            matches = sub_title
        else:
            return None

    if not matches:
        label = {"terminal": "other terminal", "cmd": "Command Prompt (cmd)", "powershell": "PowerShell"}.get(key, raw_name)
        return {"ok": False, "error": f"No {label} window is open."}
    if len(matches) == 1:
        return _close_window_obj(matches[0], key if key in _TERMINAL_TARGET_KEYS else (matches[0].exe or "terminal"))

    terms_info = [
        {
            "title": w.title,
            "type": w.exe or "terminal",
            "opened_by_aurelius": w.pid in _LAUNCHED_TERMINAL_PIDS,
        }
        for w in matches
    ]
    desc = "; ".join(
        f"{i + 1}) {t['title']} ({t['type']}" + (", opened by Aurelius" if t["opened_by_aurelius"] else "") + ")"
        for i, t in enumerate(terms_info)
    )
    return {
        "ok": False,
        "needs_clarification": True,
        "open_terminals": terms_info,
        "error": (
            f"Multiple terminal windows are open ({len(matches)}): {desc}. "
            "Ask the user which specific terminal to close (do not guess)."
        ),
    }


def close_app(raw_name: str) -> dict:
    raw_low = str(raw_name or "").strip().lower()
    if raw_low in ("", "current", "active", "this", "app", "window", "application"):
        own_hwnd = _own_console_hwnd()
        ancestors = _get_ancestor_pids()
        all_wins = [w for w in _iter_visible_windows() if not _is_own_terminal(w, own_hwnd, ancestors)]
        if not all_wins:
            return {"ok": False, "error": "No open application windows found."}
        fs_win = next((w for w in all_wins if _is_fullscreen_win(w)), None)
        if fs_win:
            return _close_window_obj(fs_win, fs_win.exe or "app")
        vis = [w for w in all_wins if not w.isMinimized] or all_wins
        if len(vis) == 1:
            return _close_window_obj(vis[0], vis[0].exe or "app")
        wins_info = [{"title": w.title, "app": w.exe} for w in vis[:6]]
        desc = "; ".join(f"{i + 1}) {item['title']}" for i, item in enumerate(wins_info))
        return {
            "ok": False,
            "needs_clarification": True,
            "open_windows": wins_info,
            "error": f"Multiple windows are open ({len(vis)}): {desc}. Ask the user which one to close.",
        }
    term_res = _close_terminal_app(raw_name)
    if term_res is not None:
        return term_res
    key = _norm(raw_name)
    matches = _find_matching_windows(raw_name)
    if not matches and key != str(raw_name or "").strip().lower():
        matches = _find_matching_windows(key)
    if not matches:
        return {"ok": False, "error": f"{key} window is not open."}
    if key not in ("chrome", "msedge", "firefox", "youtube", "youtube_studio", "whatsapp", "instagram", "gmail", "drive", "chatgpt", "gemini", "github") and matches[0].exe in ("chrome", "msedge", "firefox"):
        import pyautogui
        _activate_window(matches[0])
        time.sleep(0.12)
        pyautogui.hotkey("ctrl", "w")
        return {"ok": True, "closed_tab": key, "tabs_closed": 1}
    # Disambiguate when multiple distinct top-level windows match an app (unless exact title was given)
    if len(matches) > 1 and matches[0].title.strip().lower() != str(raw_name or "").strip().lower():
        wins_info = [{"title": w.title, "exe": w.exe} for w in matches[:6]]
        desc = "; ".join(f"{i + 1}) {item['title']}" for i, item in enumerate(wins_info))
        return {
            "ok": False,
            "needs_clarification": True,
            "open_windows": wins_info,
            "error": (
                f"Multiple {key} windows are open ({len(matches)}): {desc}. "
                "Ask the user which specific window to close."
            ),
        }
    return _close_window_obj(matches[0], key)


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
    t_low = str(target or "home").strip().lower()
    if t_low in ("", "home", "current", "same", "active", "existing"):
        own_hwnd = _own_console_hwnd()
        ancestors = _get_ancestor_pids()
        terms = [w for w in _iter_visible_windows() if _is_terminal_window(w) and not _is_own_terminal(w, own_hwnd, ancestors)]
        if terms:
            _activate_window(terms[0])
            return {"ok": True, "directory": os.path.expanduser("~"), "reused": True}
    t_norm = _norm(target)
    if t_norm == "powershell":
        return _launch_shell("powershell", raw_name=target)
    folder = _resolve_project_dir(target, projects)
    res = _launch_shell("cmd", folder=folder)
    return {"ok": res["ok"], "directory": folder, "pid": res.get("pid"), "reused": False}


def project_task(task: str, target: str, projects: list[dict]) -> dict:
    act = task.strip().lower()
    folder = _resolve_project_dir(target, projects)
    if act == "open_vscode":
        code_path = shutil.which("code") or _find_app_path_reg("code")
        if not code_path:
            return {"ok": False, "error": "VS Code ('code') is not installed or not in PATH."}
        _popen_quiet([code_path, folder])
        return {"ok": True, "task": "open_vscode", "directory": folder}
    if act == "git_status":
        r = _run_quiet(["git", "-C", folder, "status", "--porcelain"], timeout=3)
        if r.returncode != 0:
            return {"ok": False, "error": f"'{os.path.basename(folder)}' is not a git repo."}
        lines = [ln for ln in (r.stdout or "").splitlines() if ln.strip()]
        return {"ok": True, "directory": os.path.basename(folder), "changed_files": len(lines)}
    return {"ok": False, "error": f"Unknown project task '{act}'"}


def _is_fullscreen_win(w) -> bool:
    import win32gui
    if not w or not getattr(w, "_hWnd", None):
        return False
    sw = ctypes.windll.user32.GetSystemMetrics(0)
    sh = ctypes.windll.user32.GetSystemMetrics(1)
    try:
        l, t, r, b = win32gui.GetWindowRect(w._hWnd)
        return (r - l) >= sw - 8 and (b - t) >= sh - 8
    except Exception:
        return bool(w.width >= sw - 8 and w.height >= sh - 8)


def _is_yt_watch_ready(title: str) -> bool:
    tl = title.strip().lower()
    return " - youtube" in tl and not tl.startswith("youtube.com/")


def _live_title(hwnd: int) -> str:
    import win32gui
    try:
        return (win32gui.GetWindowText(hwnd) or "").strip()
    except Exception:
        return ""


def _find_browser_window():
    for w in _iter_visible_windows():
        if w.exe in ("chrome", "msedge", "firefox"):
            tl = (w.title or "").strip().lower()
            if tl.endswith((" - google chrome", " - microsoft edge", " - mozilla firefox")) or tl in ("new tab", "google chrome", "microsoft edge"):
                return w
    return None


def _url_site_keyword(url: str) -> str:
    host = urllib.parse.urlparse(url).netloc.lower()
    host = re.sub(r"^(www\.|m\.|web\.|mail\.|studio\.|chat\.)", "", host)
    return host.split(".")[0] if host else ""


def open_url(url: str, new_tab: bool = False) -> dict:
    import pyautogui
    w = _find_browser_window()
    if w:
        _activate_window(w)
        time.sleep(0.18)
        if _is_fullscreen_win(w):
            pyautogui.press("f")
            time.sleep(0.25)
        open_new = new_tab
        if not open_new:
            site_kw = _url_site_keyword(url)
            active_title = _live_title(w._hWnd).lower()
            blank_tab = not active_title or "new tab" in active_title or active_title in ("google chrome", "microsoft edge", "mozilla firefox")
            same_site = bool(site_kw and site_kw in active_title)
            if not blank_tab and not same_site:
                open_new = True
        if open_new:
            pyautogui.hotkey("ctrl", "t")
            time.sleep(0.12)
        else:
            pyautogui.hotkey("ctrl", "l")
            time.sleep(0.1)
        prev_clip = get_clipboard_text()
        if set_clipboard_text(url):
            pyautogui.hotkey("ctrl", "a")
            pyautogui.hotkey("ctrl", "v")
            time.sleep(0.05)
            pyautogui.press("enter")
            if prev_clip:
                time.sleep(0.15)
                set_clipboard_text(prev_clip)
        else:
            pyautogui.write(url, interval=0.005)
            pyautogui.press("enter")
        return {"ok": True, "url": url, "reused_tab": not open_new}
    os.startfile(url)
    return {"ok": True, "url": url, "reused_tab": False}


def search_microsoft_store(query: str) -> dict:
    q = (query or "").strip()
    if not q:
        return open_app("microsoft_store")
    os.startfile(f"ms-windows-store://search/?query={urllib.parse.quote(q)}")
    return {"ok": True, "searched": q, "app": "microsoft_store"}


_APP_SEARCH_SHORTCUTS = {
    "files": ("ctrl", "e"),
    "explorer": ("ctrl", "e"),
    "outlook": ("ctrl", "e"),
    "teams": ("ctrl", "e"),
    "spotify": ("ctrl", "k"),
    "discord": ("ctrl", "k"),
    "slack": ("ctrl", "k"),
    "notion": ("ctrl", "k"),
    "obsidian": ("ctrl", "o"),
    "chrome": ("ctrl", "l"),
    "edge": ("ctrl", "l"),
    "firefox": ("ctrl", "l"),
}


def search_in_app(app_name: str, query: str) -> dict:
    import pyautogui
    key = _norm(app_name)
    q = (query or "").strip()
    if key == "youtube":
        return search_youtube(q)
    if key == "microsoft_store":
        return search_microsoft_store(q)
    if not key:
        return {"ok": False, "error": "No app name provided."}
    w = _find_window(key)
    if not w:
        opened = open_app(key)
        if not opened.get("ok"):
            return opened
        for _ in range(20):
            time.sleep(0.25)
            w = _find_window(key)
            if w:
                break
    if not w:
        return {"ok": False, "error": f"Could not find window for '{app_name}' after opening."}
    uipi = _uipi_blocked_error(w)
    if uipi:
        return uipi
    if not q:
        _activate_window(w)
        return {"ok": True, "opened": key, "window": w.title}
    _activate_window(w)
    time.sleep(0.2)
    hotkey = _APP_SEARCH_SHORTCUTS.get(key, ("ctrl", "f"))
    pyautogui.hotkey(*hotkey)
    time.sleep(0.18)
    pyautogui.hotkey("ctrl", "a")
    if not _send_unicode_text(q):
        prev_clip = get_clipboard_text()
        if set_clipboard_text(q):
            pyautogui.hotkey("ctrl", "v")
            if prev_clip:
                time.sleep(0.1)
                set_clipboard_text(prev_clip)
        else:
            pyautogui.write(q, interval=0.01)
    time.sleep(0.05)
    pyautogui.press("enter")
    return {"ok": True, "app": key, "searched": q, "window": w.title}


def _uia_list_elements(hwnd: int, max_items: int = 80) -> list[dict]:
    ps = (
        "Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes\n"
        f"$el = [System.Windows.Automation.AutomationElement]::FromHandle([IntPtr]::new({int(hwnd)}))\n"
        "if (-not $el) { exit 1 }\n"
        "$types = @('Button','MenuItem','Hyperlink','ListItem','TabItem','CheckBox','RadioButton','ComboBox','Edit')\n"
        "$all = $el.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)\n"
        "$count = 0\n"
        "foreach ($item in $all) {\n"
        "  try {\n"
        "    if ($item.Current.IsOffscreen -or -not $item.Current.IsEnabled) { continue }\n"
        "    $ct = $item.Current.ControlType.ProgrammaticName -replace '^ControlType\\.',''\n"
        "    if ($types -notcontains $ct) { continue }\n"
        "    $name = ($item.Current.Name -replace '[\\r\\n\\t]+',' ').Trim()\n"
        "    if (-not $name) { continue }\n"
        "    $r = $item.Current.BoundingRectangle\n"
        "    if ([double]::IsInfinity($r.Width) -or $r.Width -lt 4 -or $r.Height -lt 4) { continue }\n"
        "    $cx = [int]($r.Left + $r.Width / 2)\n"
        "    $cy = [int]($r.Top + $r.Height / 2)\n"
        "    Write-Output ($ct + '|' + $cx + '|' + $cy + '|' + $name)\n"
        "    $count++\n"
        f"    if ($count -ge {int(max_items)}) {{ break }}\n"
        "  } catch {}\n"
        "}\n"
    )
    res = _run_ps_script(ps, timeout=8)
    items: list[dict] = []
    if res.returncode != 0:
        return items
    for line in (res.stdout or "").splitlines():
        parts = line.split("|", 3)
        if len(parts) != 4:
            continue
        try:
            items.append({"type": parts[0], "x": int(parts[1]), "y": int(parts[2]), "name": parts[3].strip()})
        except ValueError:
            continue
    return items


def _resolve_user_folder(location: str) -> str:
    loc = (location or "downloads").strip().lower()
    mapping = {
        "downloads": "Downloads", "download": "Downloads",
        "desktop": "Desktop",
        "documents": "Documents", "docs": "Documents",
        "pictures": "Pictures", "photos": "Pictures",
        "screenshots": os.path.join("Pictures", "Screenshots"),
        "screenshot": os.path.join("Pictures", "Screenshots"),
        "videos": "Videos", "music": "Music",
    }
    home = os.path.expanduser("~")
    if loc in ("home", "~"):
        return home
    sub = mapping.get(loc)
    return os.path.join(home, sub) if sub else os.path.join(home, "Downloads")


def file_action(action: str, target: str = "", location: str = "downloads", content: str = "") -> dict:
    act = (action or "").strip().lower()
    folder = _resolve_user_folder(location)
    if not os.path.isdir(folder):
        return {"ok": False, "error": f"Folder '{folder}' does not exist."}

    if act in ("list", "ls", "dir"):
        entries = []
        for name in os.listdir(folder):
            if name.startswith("."):
                continue
            fp = os.path.join(folder, name)
            try:
                entries.append((os.path.getmtime(fp), name, "folder" if os.path.isdir(fp) else "file"))
            except OSError:
                pass
        entries.sort(reverse=True)
        return {
            "ok": True,
            "action": "list",
            "folder": os.path.basename(folder),
            "count": len(entries),
            "items": [{"name": n, "type": tp} for _, n, tp in entries[:15]],
        }

    if act in ("open_latest", "latest"):
        files = [
            os.path.join(folder, f)
            for f in os.listdir(folder)
            if not f.startswith(".") and os.path.isfile(os.path.join(folder, f))
        ]
        if not files:
            return {"ok": False, "error": f"No files found in {os.path.basename(folder)}."}
        latest = max(files, key=os.path.getmtime)
        os.startfile(latest)
        return {"ok": True, "action": "open_latest", "opened": os.path.basename(latest), "path": latest}

    if act in ("create_folder", "mkdir", "new_folder"):
        name = re.sub(r'[<>:"/\\|?*]+', "", (target or "").strip())
        if not name:
            return {"ok": False, "error": "Folder name is empty."}
        dest = os.path.join(_resolve_user_folder(location or "desktop"), name)
        os.makedirs(dest, exist_ok=True)
        return {"ok": True, "action": "create_folder", "path": dest}

    if act in ("create_file", "new_file", "write_file"):
        name = re.sub(r'[<>:"/\\|?*]+', "", (target or "").strip())
        if not name:
            return {"ok": False, "error": "File name is empty."}
        if "." not in name:
            name = f"{name}.txt"
        dest_dir = _resolve_user_folder(location or "desktop")
        os.makedirs(dest_dir, exist_ok=True)
        dest = os.path.join(dest_dir, name)
        with open(dest, "w", encoding="utf-8") as f:
            f.write(str(content or ""))
        return {"ok": True, "action": "create_file", "file": name, "path": dest}

    if act in ("search", "find", "open", "open_file", "read", "read_file", "create_shortcut", "shortcut"):
        needle = (target or "").strip().lower()
        if not needle:
            return {"ok": False, "error": "Provide a file name or keyword."}
        search_dirs = [folder] if location.strip() else [
            _resolve_user_folder("downloads"),
            _resolve_user_folder("desktop"),
            _resolve_user_folder("documents"),
            _resolve_user_folder("pictures"),
            _resolve_user_folder("screenshots"),
        ]
        # Fallback across user folders if not found in the single specified location
        if location.strip():
            for extra in (_resolve_user_folder("downloads"), _resolve_user_folder("desktop"), _resolve_user_folder("documents"), _resolve_user_folder("pictures"), _resolve_user_folder("screenshots")):
                if extra not in search_dirs:
                    search_dirs.append(extra)
        matches: list[tuple[float, str]] = []
        for base in search_dirs:
            if not os.path.isdir(base):
                continue
            for root, dirs, files in os.walk(base):
                # Keep search fast and shallow (max depth 2)
                depth = root[len(base):].count(os.sep)
                if depth >= 2:
                    dirs[:] = []
                for fname in files:
                    if needle in fname.lower():
                        fp = os.path.join(root, fname)
                        try:
                            matches.append((os.path.getmtime(fp), fp))
                        except OSError:
                            pass
        if not matches:
            return {"ok": False, "error": f"No file matching '{target}' found."}
        matches.sort(reverse=True)
        if act in ("create_shortcut", "shortcut"):
            chosen = matches[0][1]
            desk = _resolve_user_folder("desktop")
            os.makedirs(desk, exist_ok=True)
            disp = os.path.splitext(os.path.basename(chosen))[0] or "Shortcut"
            safe_name = re.sub(r'[<>:"/\\|?*]+', "_", disp)
            lnk_path = os.path.join(desk, f"{safe_name}.lnk")
            ps = (
                f"$ws = New-Object -ComObject WScript.Shell; "
                f"$s = $ws.CreateShortcut('{lnk_path.replace(chr(39), chr(39)*2)}'); "
                f"$s.TargetPath = '{chosen.replace(chr(39), chr(39)*2)}'; $s.Save()"
            )
            r = _run_ps_script(ps, timeout=6)
            if r.returncode == 0 and os.path.exists(lnk_path):
                return {"ok": True, "action": "create_shortcut", "shortcut": lnk_path, "target": chosen}
            return {"ok": False, "error": f"Could not create shortcut for '{os.path.basename(chosen)}'."}
        if act in ("read", "read_file"):
            chosen = matches[0][1]
            if os.path.getsize(chosen) > 512_000:
                return {"ok": False, "error": f"'{os.path.basename(chosen)}' is too large to read aloud directly."}
            with open(chosen, "r", encoding="utf-8", errors="replace") as f:
                raw_txt = f.read(801)
            truncated = len(raw_txt) > 800
            return {
                "ok": True,
                "action": "read_file",
                "file": os.path.basename(chosen),
                "text": raw_txt[:800] + ("..." if truncated else ""),
                "truncated": truncated,
            }
        if act in ("open", "open_file"):
            chosen = matches[0][1]
            os.startfile(chosen)
            return {"ok": True, "action": "open_file", "opened": os.path.basename(chosen), "path": chosen}
        return {
            "ok": True,
            "action": "search",
            "count": len(matches),
            "files": [{"name": os.path.basename(p), "folder": os.path.basename(os.path.dirname(p))} for _, p in matches[:8]],
        }

    return {"ok": False, "error": f"Unknown file_action '{action}'."}


_LOCALSEND_CERT_PAIR: tuple[str, str] | None = None


def _localsend_cert_pair() -> tuple[str, str] | None:
    """Return cached self-signed (cert_pem, key_pem) paths for LocalSend v2 mTLS."""
    global _LOCALSEND_CERT_PAIR
    if _LOCALSEND_CERT_PAIR and all(os.path.exists(p) for p in _LOCALSEND_CERT_PAIR):
        return _LOCALSEND_CERT_PAIR
    data_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "aurelius_data")
    os.makedirs(data_dir, exist_ok=True)
    cert_path = os.path.join(data_dir, "localsend_cert.pem")
    key_path = os.path.join(data_dir, "localsend_key.pem")
    if os.path.exists(cert_path) and os.path.exists(key_path):
        _LOCALSEND_CERT_PAIR = (cert_path, key_path)
        return _LOCALSEND_CERT_PAIR
    try:
        from cryptography import x509
        from cryptography.x509.oid import NameOID
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Aurelius")])
        now = datetime.datetime.now(datetime.timezone.utc)
        cert = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now)
            .not_valid_after(now + datetime.timedelta(days=3650))
            .sign(key, hashes.SHA256())
        )
        with open(cert_path, "wb") as f:
            f.write(cert.public_bytes(serialization.Encoding.PEM))
        with open(key_path, "wb") as f:
            f.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        _LOCALSEND_CERT_PAIR = (cert_path, key_path)
        return _LOCALSEND_CERT_PAIR
    except Exception:
        return None


def _localsend_cert_fingerprints(cert_path: str) -> tuple[str, str]:
    import hashlib
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import serialization
        with open(cert_path, "rb") as f:
            cert = x509.load_pem_x509_certificate(f.read())
        fp_cert = hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()
        fp_spki = hashlib.sha256(
            cert.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
        ).hexdigest()
        return fp_cert, fp_spki
    except Exception:
        return "", ""


def _localsend_probe_ip(ip: str, timeout: float = 0.35) -> dict | None:
    import socket
    import httpx
    cert_pair = _localsend_cert_pair()
    for port in (53317,):
        try:
            with socket.create_connection((ip, port), timeout=timeout):
                pass
        except OSError:
            return None
        for proto in ("https", "http"):
            try:
                kw = {"timeout": 1.2, "verify": False}
                if proto == "https" and cert_pair:
                    kw["cert"] = cert_pair
                with httpx.Client(**kw) as client:
                    r = client.get(f"{proto}://{ip}:{port}/api/localsend/v2/info")
                if r.status_code == 200:
                    data = r.json()
                    if isinstance(data, dict) and data.get("alias"):
                        return {
                            "alias": str(data.get("alias", "")),
                            "deviceModel": str(data.get("deviceModel", "")),
                            "deviceType": str(data.get("deviceType", "")),
                            "ip": ip,
                            "port": port,
                            "protocol": proto,
                        }
            except Exception:
                continue
    return None


def _localsend_discover(timeout: float = 1.6) -> list[dict]:
    import concurrent.futures
    import json
    import socket
    import uuid

    found: dict[str, dict] = {}
    local_ips: set[str] = {"127.0.0.1"}
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            local_ips.add(info[4][0])
    except Exception:
        pass

    # 1) UDP multicast listen/announce on 224.0.0.167:53317
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.settimeout(0.4)
        cert_pair = _localsend_cert_pair()
        fp_cert = _localsend_cert_fingerprints(cert_pair[0])[0] if cert_pair else uuid.uuid4().hex[:16]
        payload = json.dumps({
            "alias": "Aurelius",
            "version": "2.1",
            "deviceModel": "Windows",
            "deviceType": "desktop",
            "fingerprint": fp_cert or uuid.uuid4().hex[:16],
            "port": 53317,
            "protocol": "https",
            "download": False,
            "announce": True,
        }).encode("utf-8")
        sock.sendto(payload, ("224.0.0.167", 53317))
        deadline = time.monotonic() + min(1.0, timeout)
        while time.monotonic() < deadline:
            try:
                raw, addr = sock.recvfrom(4096)
                ip = addr[0]
                if ip in local_ips:
                    continue
                msg = json.loads(raw.decode("utf-8", errors="ignore"))
                if isinstance(msg, dict) and msg.get("alias"):
                    found[ip] = {
                        "alias": str(msg.get("alias", "")),
                        "deviceModel": str(msg.get("deviceModel", "")),
                        "deviceType": str(msg.get("deviceType", "")),
                        "ip": ip,
                        "port": int(msg.get("port", 53317) or 53317),
                        "protocol": str(msg.get("protocol", "https") or "https"),
                    }
            except socket.timeout:
                break
            except Exception:
                continue
        sock.close()
    except Exception:
        pass

    # 2) Fast ARP-table probe on port 53317 (catches devices even when multicast is blocked)
    arp_ips: list[str] = []
    try:
        out = _run_quiet(["arp", "-a"], timeout=2).stdout or ""
        for m in re.finditer(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b", out):
            ip = m.group(1)
            if ip in local_ips or ip in found or ip.startswith(("224.", "239.", "255.")) or ip.endswith(".255"):
                continue
            if ip not in arp_ips:
                arp_ips.append(ip)
    except Exception:
        pass

    if arp_ips:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(24, len(arp_ips))) as pool:
            for res in pool.map(_localsend_probe_ip, arp_ips[:48]):
                if res and res["ip"] not in found:
                    found[res["ip"]] = res

    return list(found.values())


def _resolve_localsend_file(file_query: str) -> str | None:
    q = (file_query or "").strip()
    if q and os.path.isfile(q):
        return q
    if "screenshot" in q.lower() and _LAST_SCREENSHOT_PATH[0] and os.path.isfile(_LAST_SCREENSHOT_PATH[0]):
        return _LAST_SCREENSHOT_PATH[0]
    scan_dirs = [
        _resolve_user_folder("downloads"),
        _resolve_user_folder("desktop"),
        _resolve_user_folder("pictures"),
        _resolve_user_folder("screenshots"),
        _resolve_user_folder("documents"),
    ]
    all_files: list[str] = []
    for base in scan_dirs:
        if not os.path.isdir(base):
            continue
        for fname in os.listdir(base):
            if fname.startswith("."):
                continue
            fp = os.path.join(base, fname)
            if os.path.isfile(fp):
                all_files.append(fp)
    if "screenshot" in q.lower():
        ss = [p for p in all_files if p.lower().endswith((".png", ".jpg", ".jpeg")) and ("screenshot" in p.lower() or "screenshots" in p.lower())]
        if ss:
            return max(ss, key=os.path.getmtime)
    if not q or q.lower() in ("latest", "last", "recent", "newest"):
        return max(all_files, key=os.path.getmtime) if all_files else None
    needle = q.lower()
    matches: list[tuple[float, str]] = []
    for base in (scan_dirs[0], scan_dirs[1], scan_dirs[4]):
        if not os.path.isdir(base):
            continue
        for root, dirs, files in os.walk(base):
            if root[len(base):].count(os.sep) >= 2:
                dirs[:] = []
            for fname in files:
                if needle in fname.lower():
                    fp = os.path.join(root, fname)
                    try:
                        matches.append((os.path.getmtime(fp), fp))
                    except OSError:
                        pass
    if matches:
        matches.sort(reverse=True)
        return matches[0][1]
    return None


def localsend_send(action: str = "send_file", target_device: str = "", file_query: str = "", text: str = "") -> dict:
    import mimetypes
    import uuid
    import httpx

    act = (action or "send_file").strip().lower()
    devices = _localsend_discover()
    if act in ("list", "list_devices", "discover", "devices"):
        return {"ok": True, "count": len(devices), "devices": devices}

    if not devices:
        return {
            "ok": False,
            "error": "No nearby LocalSend devices found on Wi-Fi. Make sure LocalSend is open on the receiving phone/PC on the same network.",
        }

    chosen = None
    td = (target_device or "").strip().lower()
    if td:
        for d in devices:
            if td in d["alias"].lower() or td in d["deviceModel"].lower():
                chosen = d
                break
        if not chosen:
            return {
                "ok": False,
                "error": f"Device '{target_device}' not found on LocalSend.",
                "available_devices": [d["alias"] for d in devices],
            }
    elif len(devices) == 1:
        chosen = devices[0]
    else:
        return {
            "ok": False,
            "needs_clarification": True,
            "available_devices": [f"{d['alias']} ({d['deviceModel']})" for d in devices],
            "error": f"Multiple LocalSend devices found: {', '.join(d['alias'] for d in devices)}. Ask which device to send to.",
        }

    is_text = act in ("send_text", "text", "clipboard")
    if is_text:
        msg_text = (text or "").strip() or get_clipboard_text().strip()
        if not msg_text:
            return {"ok": False, "error": "No text provided and clipboard is empty."}
        data_bytes = msg_text.encode("utf-8")
        fid = uuid.uuid4().hex[:12]
        files_meta = {
            fid: {
                "id": fid,
                "fileName": "message.txt",
                "size": len(data_bytes),
                "fileType": "text/plain",
                "preview": msg_text[:200],
            }
        }
        payload_name = "clipboard/text"
    else:
        fpath = _resolve_localsend_file(file_query)
        if not fpath:
            return {"ok": False, "error": f"Could not find file '{file_query or 'latest'}' to send."}
        fid = uuid.uuid4().hex[:12]
        mime, _ = mimetypes.guess_type(fpath)
        files_meta = {
            fid: {
                "id": fid,
                "fileName": os.path.basename(fpath),
                "size": os.path.getsize(fpath),
                "fileType": mime or "application/octet-stream",
            }
        }
        payload_name = os.path.basename(fpath)

    cert_pair = _localsend_cert_pair()
    fp_cert, fp_spki = _localsend_cert_fingerprints(cert_pair[0]) if cert_pair else ("", "")
    base_url = f"{chosen['protocol']}://{chosen['ip']}:{chosen['port']}/api/localsend/v2"
    prep_body = {
        "info": {
            "alias": "Aurelius",
            "version": "2.1",
            "deviceModel": "Windows",
            "deviceType": "desktop",
            "fingerprint": fp_cert or uuid.uuid4().hex[:16],
            "port": 53317,
            "protocol": "https",
            "download": False,
        },
        "files": files_meta,
    }
    try:
        ckw = {"verify": False, "timeout": 30.0}
        if chosen["protocol"] == "https" and cert_pair:
            ckw["cert"] = cert_pair
        with httpx.Client(**ckw) as client:
            prep = None
            for try_fp in ([fp_cert, fp_spki, fp_cert.upper()] if fp_cert else [uuid.uuid4().hex[:16]]):
                if not try_fp:
                    continue
                prep_body["info"]["fingerprint"] = try_fp
                prep = client.post(f"{base_url}/prepare-upload", json=prep_body)
                if prep.status_code in (200, 204):
                    break
                if prep.status_code != 403 or "fingerprint" not in (prep.text or "").lower():
                    break
            if prep.status_code == 204:
                return {"ok": True, "sent": payload_name, "to": chosen["alias"], "note": "Text delivered."}
            if prep.status_code != 200:
                detail = (prep.text or "").strip()[:160]
                return {"ok": False, "error": f"{chosen['alias']} rejected or timed out (HTTP {prep.status_code}{': ' + detail if detail else ''})."}
            resp_data = prep.json()
            sid = resp_data.get("sessionId", "")
            tok = (resp_data.get("files") or {}).get(fid, "")
            if is_text:
                up = client.post(f"{base_url}/upload", params={"sessionId": sid, "fileId": fid, "token": tok}, content=data_bytes)
            else:
                with open(fpath, "rb") as f:
                    up = client.post(f"{base_url}/upload", params={"sessionId": sid, "fileId": fid, "token": tok}, content=f.read())
            if up.status_code not in (200, 204):
                return {"ok": False, "error": f"Upload failed (HTTP {up.status_code})."}
            return {"ok": True, "sent": payload_name, "to": chosen["alias"]}
    except Exception as exc:
        return {"ok": False, "error": f"LocalSend transfer failed: {exc}"}


def startup_control(action: str) -> dict:
    act = (action or "status").strip().lower()
    startup_dir = os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup")
    lnk_path = os.path.join(startup_dir, "Aurelius.lnk")
    if act in ("status", "check"):
        return {"ok": True, "enabled": os.path.exists(lnk_path), "shortcut": lnk_path}
    if act in ("off", "disable", "remove"):
        if os.path.exists(lnk_path):
            os.remove(lnk_path)
            return {"ok": True, "enabled": False, "action": "startup_off"}
        return {"ok": True, "enabled": False, "note": "Aurelius was not in Windows Startup."}
    if act in ("on", "enable", "add"):
        base_dir = os.path.dirname(os.path.abspath(__file__))
        pythonw = os.path.join(base_dir, ".venv", "Scripts", "pythonw.exe")
        bat_path = os.path.join(base_dir, "run_aurelius.bat")
        if os.path.exists(pythonw):
            target_path = pythonw
            args = "aurelius.py"
        elif os.path.exists(bat_path):
            target_path = bat_path
            args = ""
        else:
            return {"ok": False, "error": f"Could not find launcher in {base_dir}."}
        os.makedirs(startup_dir, exist_ok=True)
        import win32com.client
        _com_init()
        sc = win32com.client.Dispatch("WScript.Shell").CreateShortcut(lnk_path)
        sc.TargetPath = target_path
        sc.Arguments = args
        sc.WorkingDirectory = base_dir
        sc.WindowStyle = 7  # Minimized
        sc.Save()
        return {"ok": True, "enabled": True, "action": "startup_on", "shortcut": lnk_path}
    return {"ok": False, "error": f"Unknown startup action '{action}'."}


def ui_action(action: str, app_name: str = "", target: str = "") -> dict:
    import pyautogui
    act = (action or "").strip().lower()
    w = _find_window(app_name) if app_name.strip() else _find_window("")
    if not w:
        return {"ok": False, "error": f"No open window found for '{app_name or 'active window'}'."}
    uipi = _uipi_blocked_error(w)
    if uipi:
        return uipi
    _activate_window(w)
    time.sleep(0.15)
    elements = _uia_list_elements(w._hWnd)
    if act in ("list", "list_elements", "inspect"):
        return {
            "ok": True,
            "window": w.title,
            "count": len(elements),
            "elements": [{"name": e["name"], "type": e["type"]} for e in elements[:35]],
        }
    if act in ("click", "press", "select"):
        needle = (target or "").strip().lower()
        if not needle:
            return {"ok": False, "error": "No target UI element name provided."}
        best: tuple[tuple[int, int], dict] | None = None
        for e in elements:
            en = e["name"].lower()
            if en == needle:
                score = 4
            elif en.startswith(needle):
                score = 3
            elif needle in en:
                score = 2
            else:
                continue
            rank = (score, -len(en))
            if best is None or rank > best[0]:
                best = (rank, e)
        if not best:
            sample = [e["name"] for e in elements[:12]]
            return {"ok": False, "window": w.title, "error": f"Could not find UI element '{target}' in {w.title}.", "available": sample}
        chosen = best[1]
        pyautogui.click(chosen["x"], chosen["y"])
        return {"ok": True, "action": "click", "window": w.title, "clicked": chosen["name"], "type": chosen["type"]}
    return {"ok": False, "error": f"Unknown ui_action '{action}'. Use 'list_elements' or 'click'."}


def _launch_youtube_pwa_url(url: str) -> dict | None:
    import shlex
    import pyautogui
    lnk = _find_start_menu_shortcut("youtube")
    if not lnk:
        return None
    try:
        import win32com.client
        _com_init()
        sc = win32com.client.Dispatch("WScript.Shell").CreateShortcut(lnk)
        target = (sc.TargetPath or "").strip()
        args = shlex.split(sc.Arguments or "")
    except Exception:
        return None
    if not target or not os.path.exists(target) or not any("--app-id=" in a for a in args):
        return None

    w_pwa = _find_window("youtube")
    pwa_side = None
    if w_pwa and not (w_pwa.title or "").lower().endswith((" - google chrome", " - microsoft edge")):
        sw = ctypes.windll.user32.GetSystemMetrics(0)
        if w_pwa.width < sw * 0.75:
            pwa_side = "right" if w_pwa.left >= sw // 3 else ("left" if w_pwa.left < sw // 4 else None)
        _close_window_obj(w_pwa, "youtube")
        time.sleep(0.25)

    _popen_quiet([target, *args, f"--app-launch-url-for-shortcuts-menu-item={url}"])
    w_new = None
    for _ in range(20):
        time.sleep(0.2)
        cand = _find_window("youtube")
        if cand and not (cand.title or "").lower().endswith((" - google chrome", " - microsoft edge")):
            w_new = cand
            break
    if w_new and pwa_side:
        _activate_window(w_new)
        time.sleep(0.12)
        pyautogui.hotkey("win", pwa_side)
        time.sleep(0.15)
        pyautogui.press("escape")
    elif w_new:
        for _ in range(12):
            if _is_yt_watch_ready(_live_title(w_new._hWnd)):
                time.sleep(0.2)
                break
            time.sleep(0.2)
    return {"ok": True, "url": url, "pwa": True, "reused_tab": False}


def search_youtube(query: str) -> dict:
    import pyautogui
    q = query.strip()
    if q.lower() in ("home", "homepage", "youtube home", "home page"):
        w_yt = _find_window("youtube")
        if not w_yt:
            return open_app("youtube")
        t_low = (w_yt.title or "").lower()
        if not t_low.endswith((" - google chrome", " - microsoft edge")):
            _activate_window(w_yt)
            return {"ok": True, "opened": "youtube", "pwa": True}
        return open_url("https://www.youtube.com/")
    w = _find_window("youtube")
    if not w:
        if not q:
            return open_app("youtube")
        search_url = f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(q)}"
        pwa_res = _launch_youtube_pwa_url(search_url)
        return pwa_res if pwa_res is not None else open_url(search_url)
    _activate_window(w)
    if not q:
        return {"ok": True, "opened": "youtube", "note": "Focused existing YouTube tab (use query='home' to navigate to YouTube homepage)."}
    time.sleep(0.2)
    if _is_fullscreen_win(w):
        pyautogui.press("f")
        time.sleep(0.25)
    pyautogui.press("escape")
    pyautogui.press("/")
    time.sleep(0.12)
    pyautogui.hotkey("ctrl", "a")
    if not _send_unicode_text(q):
        pyautogui.write(q, interval=0.01)
    pyautogui.press("enter")
    return {"ok": True, "searched": q}


def play_youtube_video(video_id: str) -> dict:
    import pyautogui
    url = f"https://www.youtube.com/watch?v={video_id}"
    pwa_res = _launch_youtube_pwa_url(url)
    if pwa_res is not None:
        return pwa_res

    w = _find_browser_window()
    w_pwa = _find_window("youtube")
    pwa_side = None
    if w_pwa and not (w_pwa.title or "").lower().endswith((" - google chrome", " - microsoft edge")):
        sw = ctypes.windll.user32.GetSystemMetrics(0)
        if w_pwa.width < sw * 0.75:
            pwa_side = "right" if w_pwa.left >= sw // 3 else ("left" if w_pwa.left < sw // 4 else None)
    else:
        w_pwa = None

    t_before = _live_title(w._hWnd) if w else ""
    res = open_url(url)
    if w and res.get("reused_tab"):
        navigated = False
        for _ in range(10):
            time.sleep(0.2)
            nt = _live_title(w._hWnd)
            if nt and nt != t_before and nt.lower() not in ("youtube - google chrome", "new tab - google chrome", "new tab"):
                navigated = True
                break
        if not navigated:
            # Cold-start Chrome missed Ctrl+L; open directly via OS handler
            os.startfile(url)
            res["reused_tab"] = False
        # Wait briefly for YouTube watch page title to finish loading so player shortcuts work immediately
        for _ in range(18):
            if _is_yt_watch_ready(_live_title(w._hWnd)):
                time.sleep(0.3)
                break
            time.sleep(0.2)
    else:
        w_new = None
        for _ in range(15):
            time.sleep(0.2)
            w_new = _find_browser_window()
            if w_new:
                break
        if w_new and pwa_side:
            _activate_window(w_new)
            time.sleep(0.12)
            pyautogui.hotkey("win", pwa_side)
            time.sleep(0.15)
            pyautogui.press("escape")
            if w_pwa and w_pwa._hWnd != w_new._hWnd:
                _close_window_obj(w_pwa, "youtube")
        elif not w_new:
            time.sleep(1.5)
    return res


def media_control(action: str, seconds=None, percent=None, yt_history: list | None = None) -> dict:
    import pyautogui
    act = action.strip().lower()
    sec = max(5, min(3600, int(seconds))) if isinstance(seconds, (int, float)) else 10
    yt = _find_window("youtube") or _find_window("chrome") or _find_window("edge") or _find_window("firefox") or _find_window("vlc")
    is_yt = bool(yt and "youtube" in (yt.title or "").lower())
    if act in ("forward", "forward_10s", "backward", "back_10s", "jump_start", "jump_end", "jump_percent", "fullscreen", "mute_tab", "theater", "cinema_mode", "volume_up", "volume_down"):
        if not yt:
            return {"ok": False, "error": "No browser or media window is open right now."}
        _activate_window(yt)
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
        if act == "fullscreen":
            if is_yt or _live_title(yt._hWnd).lower().startswith("youtube.com/"):
                for _ in range(15):
                    cur_t = _live_title(yt._hWnd)
                    if _is_yt_watch_ready(cur_t):
                        break
                    time.sleep(0.2)
            if _is_fullscreen_win(yt):
                return {"ok": True, "action": act, "already_fullscreen": True}
            pyautogui.press("f")
            for _ in range(6):
                time.sleep(0.15)
                if _is_fullscreen_win(yt):
                    return {"ok": True, "action": act}
            # Focus player once and retry 'f' if page was still settling
            time.sleep(0.3)
            pyautogui.press("f")
            time.sleep(0.4)
            if _is_fullscreen_win(yt):
                return {"ok": True, "action": act}
            return {"ok": False, "error": "Could not activate fullscreen on the video window."}
        if act in ("volume_up", "volume_down"):
            pyautogui.press("up" if act == "volume_up" else "down")
            return {"ok": True, "action": act}
        key = "t" if act in ("theater", "cinema_mode") else "m"
        pyautogui.press(key)
        return {"ok": True, "action": act}
    if yt and act in ("play_pause", "next", "previous"):
        _activate_window(yt)
        time.sleep(0.08)
        if act == "play_pause":
            pyautogui.press("k" if is_yt else "space")
            return {"ok": True, "action": act}
        t_before = _live_title(yt._hWnd)
        if act == "next":
            if is_yt:
                pyautogui.hotkey("shift", "n")
                for _ in range(9):
                    time.sleep(0.2)
                    nt = _live_title(yt._hWnd)
                    if nt and nt != t_before:
                        return {"ok": True, "action": "next", "playing": nt}
                return {"ok": True, "action": "next"}
            pyautogui.press("n" if yt.exe == "vlc" else "nexttrack")
            return {"ok": True, "action": "next"}
        was_fs = _is_fullscreen_win(yt)
        if is_yt:
            pyautogui.hotkey("shift", "p")
            for _ in range(9):
                time.sleep(0.2)
                nt = _live_title(yt._hWnd)
                if nt and nt != t_before:
                    return {"ok": True, "action": "previous", "playing": nt}
            if yt_history and len(yt_history) >= 2:
                yt_history.pop()
                prev_vid, prev_title = yt_history[-1]
                play_youtube_video(prev_vid)
                return {"ok": True, "action": "previous", "playing": prev_title}
            if was_fs:
                pyautogui.press("f")
                time.sleep(0.2)
            # Native WM_APPCOMMAND APPCOMMAND_BROWSER_BACKWARD (never sends Left arrow key)
            ctypes.windll.user32.PostMessageW(yt._hWnd, 0x0319, yt._hWnd, 1 << 16)
            time.sleep(0.5)
            nt = _live_title(yt._hWnd)
            if nt and nt != t_before:
                return {"ok": True, "action": "previous", "playing": nt}
            return {"ok": False, "error": "No previous video in history."}
        pyautogui.press("p" if yt.exe == "vlc" else "prevtrack")
        return {"ok": True, "action": "previous"}
    mkeys = {"play_pause": "playpause", "next": "nexttrack", "previous": "prevtrack"}
    if act in mkeys:
        pyautogui.press(mkeys[act])
        return {"ok": True, "action": act}
    return {"ok": False, "error": f"Unknown media action '{act}'"}


def window_control(action: str, app_name: str = "", second_app: str = "", steps=None, yt_history: list | None = None) -> dict:
    import pyautogui
    act = action.strip().lower()
    if act in ("list_open", "list_windows", "open_apps", "list"):
        own_hwnd = _own_console_hwnd()
        ancestors = _get_ancestor_pids()
        items = []
        for w in _iter_visible_windows()[:25]:
            entry: dict = {"title": w.title, "app": w.exe or "app", "minimized": w.isMinimized}
            if _is_terminal_window(w):
                if _is_own_terminal(w, own_hwnd, ancestors):
                    entry["own_aurelius_console"] = True
                elif w.pid in _LAUNCHED_TERMINAL_PIDS:
                    entry["opened_by_aurelius"] = True
            items.append(entry)
        return {"ok": True, "open_windows": items}
    rep = max(1, min(15, int(steps))) if isinstance(steps, (int, float)) else 1
    if act == "next_workspace":
        pyautogui.hotkey("ctrl", "win", "right")
        return {"ok": True, "action": act}
    if act == "prev_workspace":
        pyautogui.hotkey("ctrl", "win", "left")
        return {"ok": True, "action": act}
    if act in ("page_back", "page_forward", "refresh", "close_tab"):
        w = _find_window("youtube") or _find_window("chrome") or _find_window("edge")
        if not w:
            return {"ok": False, "error": "No browser window is currently open."}
        _activate_window(w)
        time.sleep(0.08)
        if act == "page_back":
            if _is_fullscreen_win(w):
                return media_control("previous", yt_history=yt_history)
            ctypes.windll.user32.PostMessageW(w._hWnd, 0x0319, w._hWnd, 1 << 16)
        elif act == "page_forward":
            ctypes.windll.user32.PostMessageW(w._hWnd, 0x0319, w._hWnd, 2 << 16)
        if act == "close_tab":
            if app_name.strip() and app_name.strip().lower() not in ("chrome", "google chrome", "edge", "browser", "google", "tab"):
                if app_name.strip().lower() not in _live_title(w._hWnd).lower():
                    return {"ok": False, "error": f"Active tab is not '{app_name}'; switch to that tab first."}
            pyautogui.hotkey("ctrl", "w")
        elif act == "refresh": pyautogui.hotkey("ctrl", "r")
        return {"ok": True, "action": act}
    if act in ("scroll_down", "scroll_up", "scroll_top", "scroll_bottom"):
        w = _find_window(app_name) if app_name.strip() else _find_window("")
        if not w:
            w = _find_window("youtube") or _find_window("chrome") or _find_window("edge")
        if not w:
            return {"ok": False, "error": "No open window found to scroll."}
        uipi = _uipi_blocked_error(w)
        if uipi:
            return uipi
        _activate_window(w)
        time.sleep(0.08)
        cx = w.left + max(50, w.width // 2)
        cy = w.top + max(50, w.height // 2)
        pyautogui.moveTo(cx, cy)
        if act == "scroll_top":
            pyautogui.scroll(4000)
        elif act == "scroll_bottom":
            pyautogui.scroll(-4000)
        elif w.cls == "ApplicationFrameWindow" or w.exe in ("applicationframehost", "winstore.app") or "microsoft store" in (w.title or "").lower():
            # UWP/WinUI ScrollViewers handle discrete 120-unit wheel ticks reliably
            tick = -120 if act == "scroll_down" else 120
            for _ in range(max(3, rep * 3)):
                pyautogui.scroll(tick)
                time.sleep(0.018)
        else:
            amt = min(3000, max(240, rep * 400))
            pyautogui.scroll(-amt if act == "scroll_down" else amt)
        return {"ok": True, "action": act, "window": w.title}

    def _ensure(raw: str):
        k = _norm(raw)
        w = _find_window(k)
        if not w and (time.monotonic() - _RECENT_LAUNCHES.get(k, 0.0)) < 4.0:
            for _ in range(10):
                time.sleep(0.25)
                w = _find_window(k)
                if w:
                    break
        if not w:
            if not open_app(k).get("ok"):
                return k, None
            for _ in range(20):
                time.sleep(0.25)
                w = _find_window(k)
                if w:
                    break
        return k, w

    if act == "split_screen":
        lk, lw = _ensure(app_name)
        if not lw:
            return {"ok": False, "error": f"Could not open or find {lk or app_name}."}
        _activate_window(lw); time.sleep(0.10); pyautogui.hotkey("win", "left")
        time.sleep(0.15); pyautogui.press("escape")
        rk, rw = _ensure(second_app)
        if not rw:
            return {"ok": False, "error": f"Could not open or find {rk or second_app}."}
        _activate_window(rw); time.sleep(0.10); pyautogui.hotkey("win", "right")
        time.sleep(0.15); pyautogui.press("escape")
        return {"ok": True, "action": "split_screen", "left": lk, "right": rk}
    if act in ("tile_left", "tile_right"):
        k, w = _ensure(app_name)
        if not w:
            return {"ok": False, "error": f"{k} not open."}
        _activate_window(w); time.sleep(0.15)
        pyautogui.hotkey("win", "left" if act == "tile_left" else "right")
        return {"ok": True, "action": act, "app": k}

    if act == "maximize":
        k, w = _ensure(app_name)
        if not w:
            return {"ok": False, "error": f"{k} not open."}
        _activate_window(w); w.maximize()
        return {"ok": True, "action": act, "app": k}
    k = _norm(app_name)
    w = _find_window(k)
    if not w:
        return {"ok": False, "error": f"{k or 'active window'} is not open."}
    if act == "focus":
        _activate_window(w)
        return {"ok": True, "action": act, "app": k or w.title}
    if act == "minimize":
        user32 = ctypes.windll.user32
        user32.ShowWindow(w._hWnd, 6)  # SW_MINIMIZE
        time.sleep(0.15)
        if not user32.IsIconic(w._hWnd):
            user32.PostMessageW(w._hWnd, 0x0112, 0xF020, 0)  # WM_SYSCOMMAND SC_MINIMIZE
            time.sleep(0.15)
        if user32.IsIconic(w._hWnd) or not user32.IsWindowVisible(w._hWnd):
            return {"ok": True, "action": act, "app": k or w.title}
        return {"ok": False, "error": f"Could not minimize {k or w.title}."}
    return {"ok": False, "error": f"Unknown window action '{act}'"}


def bluetooth_control(action: str, device: str = "") -> dict:
    act = action.strip().lower()
    if act in ("list", "list_devices", "devices", "paired"):
        ps = (
            "$devs = Get-PnpDevice -Class Bluetooth -ErrorAction SilentlyContinue | "
            "Where-Object { $_.FriendlyName -and $_.FriendlyName -notmatch 'Enumerator|Radio|Adapter|Protocol|Transport|Service' } | "
            "Select-Object FriendlyName, Status; "
            "$devs | ForEach-Object { ($_.FriendlyName + '|' + $_.Status) }"
        )
        res = _run_ps_script(ps, timeout=6)
        dev_list = []
        seen = set()
        for ln in (res.stdout or "").splitlines():
            if "|" in ln:
                nm, st = ln.split("|", 1)
                nm = nm.strip()
                if nm and nm not in seen:
                    seen.add(nm)
                    dev_list.append({"name": nm, "connected": st.strip().upper() == "OK"})
        return {"ok": True, "devices": dev_list, "connected": [d["name"] for d in dev_list if d["connected"]]}
    if act in ("on", "power_on", "enable", "off", "power_off", "disable"):
        state = "On" if act in ("on", "power_on", "enable") else "Off"
        ps = (
            _PS_AWAIT_HELPER
            + "[Windows.Devices.Radios.Radio,Windows.Devices.Radios,ContentType=WindowsRuntime] | Out-Null\n"
            "$access = Await ([Windows.Devices.Radios.Radio]::RequestAccessAsync()) ([Windows.Devices.Radios.RadioAccessStatus])\n"
            "$radios = Await ([Windows.Devices.Radios.Radio]::GetRadiosAsync()) ([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]])\n"
            "$bt = $radios | Where-Object { $_.Kind -eq 'Bluetooth' } | Select-Object -First 1\n"
            "if (-not $bt) { Write-Output 'BT_ERR:no_adapter'; exit 1 }\n"
            f"$res = Await ($bt.SetStateAsync([Windows.Devices.Radios.RadioState]::{state})) ([Windows.Devices.Radios.RadioAccessStatus])\n"
            "Write-Output ('BT_STATE:' + $bt.State + '|ACCESS:' + $res)\n"
            f"if ($bt.State -eq '{state}') {{ Write-Output 'BT_OK' }} else {{ exit 2 }}\n"
        )
        res = _run_ps_script(ps, timeout=10)
        out = (res.stdout or "").strip()
        if res.returncode == 0 and "BT_OK" in out:
            return {"ok": True, "action": f"power_{state.lower()}", "state": state.lower()}
        return {
            "ok": False,
            "error": f"Could not turn Bluetooth {state.lower()} automatically ({out or res.stderr.strip() or 'access denied'}).",
        }
    os.startfile("ms-settings:bluetooth")
    return {
        "ok": False,
        "opened": "bluetooth_settings",
        "error": "Automatic device connect/disconnect is not supported; opened Windows Bluetooth settings so the user can select the device.",
    }


def _com_init() -> None:
    try:
        import comtypes
        comtypes.CoInitialize()
    except Exception:
        pass


def _volume_iface():
    from ctypes import cast, POINTER
    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    _com_init()
    devices = AudioUtilities.GetSpeakers()
    if hasattr(devices, "EndpointVolume"):
        return devices.EndpointVolume
    raw = getattr(devices, "_dev", devices)
    iface = raw.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
    return cast(iface, POINTER(IAudioEndpointVolume))


def _set_power_profile(mode: str) -> dict:
    import re
    import uuid
    pmap = {
        "power-saver": "power-saver", "saver": "power-saver", "eco": "power-saver",
        "balanced": "balanced", "normal": "balanced",
        "performance": "performance", "high": "performance",
    }
    prof = pmap.get((mode or "").strip().lower())
    if not prof:
        return {"ok": False, "error": f"Unknown power profile '{mode}'."}
    scheme_names = {"power-saver": "power saver", "balanced": "balanced", "performance": "high performance"}
    lst = _run_quiet(["powercfg", "/list"], timeout=3).stdout or ""
    for line in lst.splitlines():
        if scheme_names[prof] in line.lower():
            m = re.search(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})", line)
            if m:
                r = _run_quiet(["powercfg", "/setactive", m.group(1)], timeout=3)
                if r.returncode == 0:
                    return {"ok": True, "action": "power_profile", "mode": prof}
    overlay_guids = {
        "power-saver": "961cc777-2547-4f9d-8174-7d86181b8a7a",
        "balanced": "00000000-0000-0000-0000-000000000000",
        "performance": "ded574b5-45a0-4f42-8737-46345c09c238",
    }
    try:
        fn = getattr(ctypes.windll.powrprof, "PowerSetActiveOverlayScheme", None)
        if fn:
            raw_guid = uuid.UUID(overlay_guids[prof]).bytes_le
            rc = fn(ctypes.create_string_buffer(raw_guid))
            if rc == 0:
                return {"ok": True, "action": "power_profile", "mode": prof}
    except Exception:
        pass
    return {"ok": False, "error": f"Power profile '{prof}' is not supported by this Windows power plan."}


def system_control(action: str, value=None, mode: str = "", save_to_disk: bool = True) -> dict:
    act = action.strip().lower()
    try:
        num_val = int(float(str(value).strip())) if value is not None and str(value).strip() != "" else None
    except Exception:
        num_val = None
    step = max(1, min(50, num_val)) if num_val is not None else 15
    if act in ("volume_up", "volume_down", "volume_set", "mute", "unmute"):
        vol = _volume_iface()
        cur = vol.GetMasterVolumeLevelScalar()
        if act == "volume_up": vol.SetMasterVolumeLevelScalar(min(1.0, cur + step / 100.0), None)
        elif act == "volume_down": vol.SetMasterVolumeLevelScalar(max(0.0, cur - step / 100.0), None)
        elif act == "volume_set":
            pct = max(0, min(100, num_val)) if num_val is not None else 50
            vol.SetMasterVolumeLevelScalar(pct / 100.0, None)
        elif act == "mute": vol.SetMute(1, None)
        elif act == "unmute": vol.SetMute(0, None)
        return {"ok": True, "action": act}
    if act in ("brightness_up", "brightness_down", "brightness_set"):
        pct = max(0, min(100, num_val)) if (act == "brightness_set" and num_val is not None) else (70 if act == "brightness_set" else None)
        ps = (
            f"(Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightnessMethods).WmiSetBrightness(1, {pct})"
            if pct is not None else
            f"$b=(Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightness).CurrentBrightness; "
            f"$n=[Math]::Max(0,[Math]::Min(100,$b{'+' if act=='brightness_up' else '-'}15)); "
            f"(Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightnessMethods).WmiSetBrightness(1,$n)"
        )
        res = _run_ps_script(ps, timeout=6)
        if res.returncode != 0:
            return {"ok": False, "error": "Brightness control is not supported on this display."}
        return {"ok": True, "action": act}
    if act == "screenshot":
        from PIL import ImageGrab
        import win32clipboard
        img = ImageGrab.grab()
        saved = None
        save_error = None
        fallback_note = None
        if save_to_disk:
            fname = f"Screenshot_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
            candidate_dirs = [
                os.path.join(os.path.expanduser("~"), "Pictures", "Screenshots"),
                os.path.join(os.path.expanduser("~"), "Pictures"),
                os.path.join(os.path.expanduser("~"), "Downloads"),
                os.path.join(os.path.dirname(os.path.abspath(__file__)), "aurelius_data", "screenshots"),
            ]
            last_exc = None
            for idx, target_dir in enumerate(candidate_dirs):
                try:
                    os.makedirs(target_dir, exist_ok=True)
                    cand_path = os.path.join(target_dir, fname)
                    img.save(cand_path, "PNG")
                    saved = cand_path
                    _LAST_SCREENSHOT_PATH[0] = cand_path
                    if idx > 0:
                        fallback_note = f"Saved to {target_dir} because Pictures is protected by Windows Controlled Folder Access."
                    break
                except OSError as exc:
                    last_exc = exc
            if not saved and last_exc is not None:
                save_error = f"Could not save screenshot to disk: {last_exc}"
        buf = io.BytesIO()
        img.convert("RGB").save(buf, "BMP")
        data = buf.getvalue()[14:]
        copied = False
        if _open_clipboard_retry():
            try:
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardData(win32clipboard.CF_DIB, data)
                copied = True
            finally:
                try:
                    win32clipboard.CloseClipboard()
                except Exception:
                    pass
        res = {"ok": copied or bool(saved), "action": "screenshot", "clipboard": copied}
        if saved:
            res["saved_to"] = saved
        if fallback_note:
            res["fallback_note"] = fallback_note
        elif save_error:
            res["save_error"] = save_error
        return res
    if act in ("hotspot_on", "hotspot_off"):
        method = "StartTetheringAsync" if act == "hotspot_on" else "StopTetheringAsync"
        ps = (
            _PS_AWAIT_HELPER
            + "$p=[Windows.Networking.Connectivity.NetworkInformation,Windows.Networking.Connectivity,ContentType=WindowsRuntime]::GetInternetConnectionProfile()\n"
            "if(-not $p){ Write-Output 'HS_ERR:no_internet_profile'; exit 1 }\n"
            "$m=[Windows.Networking.NetworkOperators.NetworkOperatorTetheringManager,Windows.Networking.NetworkOperators,ContentType=WindowsRuntime]::CreateFromConnectionProfile($p)\n"
            f"$r=Await ($m.{method}()) ([Windows.Networking.NetworkOperators.NetworkOperatorTetheringOperationResult])\n"
            "Write-Output ('HS_STATUS:' + $r.Status)\n"
            "if($r.Status -eq 'Success'){ Write-Output 'HS_OK' } else { exit 2 }\n"
        )
        res = _run_ps_script(ps, timeout=10)
        if res.returncode == 0 and "HS_OK" in (res.stdout or ""):
            return {"ok": True, "action": act}
        return {"ok": False, "error": f"Could not toggle Windows Mobile Hotspot ({(res.stdout or '').strip() or 'failed'})."}
    if act == "startup_on":
        return startup_control("on")
    if act == "startup_off":
        return startup_control("off")
    if act == "startup_status":
        return startup_control("status")
    if act == "screen_off":
        ctypes.windll.user32.SendNotifyMessageW(0xFFFF, 0x0112, 0xF170, 2)
        return {"ok": True, "action": act}
    if act == "screen_on":
        ctypes.windll.kernel32.SetThreadExecutionState(0x00000002)
        ctypes.windll.user32.SendNotifyMessageW(0xFFFF, 0x0112, 0xF170, -1)
        ctypes.windll.user32.mouse_event(1, 0, 0, 0, 0)
        return {"ok": True, "action": act}
    if act == "lock_screen":
        ctypes.windll.user32.LockWorkStation()
        return {"ok": True, "action": act}
    if act == "sleep":
        threading.Timer(0.8, lambda: ctypes.windll.powrprof.SetSuspendState(0, 0, 0)).start()
        return {"ok": True, "action": "sleep"}
    if act == "hibernate":
        threading.Timer(0.8, lambda: _popen_quiet(["shutdown", "/h"])).start()
        return {"ok": True, "action": "hibernate"}
    if act == "power_profile":
        return _set_power_profile(mode)
    if act == "health_status":
        return get_system_health()
    return {"ok": False, "error": f"Unknown system action '{act}'"}


def get_system_health() -> dict:
    import csv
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
    res = {"ok": True, "ram_percent": float(stat.dwMemoryLoad), "ram_used_gb": used_gb, "ram_total_gb": total_gb}
    try:
        ps = _run_ps_script(
            "Get-CimInstance -Namespace root/WMI -ClassName MSAcpi_ThermalZoneTemperature -ErrorAction SilentlyContinue | Select-Object -ExpandProperty CurrentTemperature",
            timeout=4,
        )
        temps = []
        for ln in (ps.stdout or "").splitlines():
            ln = ln.strip()
            if ln.isdigit():
                c = (int(ln) / 10.0) - 273.15
                if 10.0 <= c <= 120.0:
                    temps.append(c)
        if temps:
            res["temp_c"] = round(max(temps), 1)
    except Exception:
        pass
    try:
        tl = _run_quiet(["tasklist", "/FO", "CSV", "/NH"], timeout=3)
        totals: dict[str, int] = {}
        for row in csv.reader((tl.stdout or "").splitlines()):
            if len(row) >= 5:
                name = row[0].strip()
                kb_str = "".join(ch for ch in row[4] if ch.isdigit())
                if name and kb_str:
                    totals[name] = totals.get(name, 0) + int(kb_str)
        if totals and stat.ullTotalPhys > 0:
            top_app, top_kb = max(totals.items(), key=lambda x: x[1])
            res["top_ram_app"] = top_app
            res["top_ram_percent"] = round((top_kb * 1024 / stat.ullTotalPhys) * 100.0, 1)
    except Exception:
        pass
    return res


def is_headphone_output() -> bool:
    try:
        from pycaw.pycaw import AudioUtilities
        _com_init()
        sp = AudioUtilities.GetSpeakers()
        name = str(getattr(sp, "FriendlyName", "") or "").lower()
        return any(k in name for k in ("headphone", "headset", "earbud", "airpod", "bluetooth", "hands-free", "buds"))
    except Exception:
        return False


_DUCK_STATE_FILE = os.path.join(os.path.expanduser("~"), ".cache", "aurelius-ducked.json")


def duck_other_streams(state: dict) -> None:
    try:
        from pycaw.pycaw import AudioUtilities
        _com_init()
        my_pid = os.getpid()
        for sess in AudioUtilities.GetAllSessions():
            proc = getattr(sess, "Process", None)
            sav = getattr(sess, "SimpleAudioVolume", None)
            if not proc or not sav or proc.pid == my_pid:
                continue
            pid = str(proc.pid)
            if pid in state:
                continue
            vol = float(sav.GetMasterVolume())
            if vol > 0.20:
                sav.SetMasterVolume(0.15, None)
                try:
                    pname = proc.name()
                except Exception:
                    pname = ""
                state[pid] = {"vol": vol, "name": pname}
        if state:
            os.makedirs(os.path.dirname(_DUCK_STATE_FILE), exist_ok=True)
            with open(_DUCK_STATE_FILE, "w", encoding="utf-8") as fh:
                json.dump(state, fh)
    except Exception:
        pass


def restore_ducked_streams(state: dict) -> None:
    items = dict(state or {})
    if not items and os.path.exists(_DUCK_STATE_FILE):
        try:
            with open(_DUCK_STATE_FILE, "r", encoding="utf-8") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, dict):
                items = loaded
        except Exception:
            items = {}
    if not items:
        return

    missing_apps: dict[str, float] = {}
    try:
        from pycaw.pycaw import AudioUtilities
        _com_init()
        by_pid: dict[str, object] = {}
        by_name: dict[str, list[object]] = {}
        for sess in AudioUtilities.GetAllSessions():
            proc = getattr(sess, "Process", None)
            sav = getattr(sess, "SimpleAudioVolume", None)
            if proc and sav:
                by_pid[str(proc.pid)] = sav
                try:
                    pname = proc.name()
                except Exception:
                    pname = ""
                if pname:
                    by_name.setdefault(pname, []).append(sav)

        for pid, info in items.items():
            orig = float(info.get("vol", 1.0)) if isinstance(info, dict) else float(info)
            pname = info.get("name", "") if isinstance(info, dict) else ""
            sav = by_pid.get(str(pid))
            restored = False
            if sav:
                try:
                    sav.SetMasterVolume(orig, None)
                    restored = True
                except Exception:
                    pass
            if not restored and pname:
                for alt_sav in by_name.get(pname, []):
                    try:
                        if float(alt_sav.GetMasterVolume()) <= 0.20:
                            alt_sav.SetMasterVolume(orig, None)
                            restored = True
                    except Exception:
                        pass
                if not restored:
                    missing_apps[pname] = orig
    except Exception:
        pass
    finally:
        state.clear()
        try:
            if missing_apps:
                os.makedirs(os.path.dirname(_DUCK_STATE_FILE), exist_ok=True)
                pending = {f"app:{name}": {"vol": vol, "name": name} for name, vol in missing_apps.items()}
                with open(_DUCK_STATE_FILE, "w", encoding="utf-8") as fh:
                    json.dump(pending, fh)
            elif os.path.exists(_DUCK_STATE_FILE):
                os.remove(_DUCK_STATE_FILE)
        except Exception:
            pass


def _open_clipboard_retry(retries: int = 6) -> bool:
    import win32clipboard
    for _ in range(retries):
        try:
            win32clipboard.OpenClipboard()
            return True
        except Exception:
            time.sleep(0.025)
    return False


def get_clipboard_text() -> str:
    import win32clipboard
    if not _open_clipboard_retry():
        return ""
    try:
        if win32clipboard.IsClipboardFormatAvailable(win32clipboard.CF_UNICODETEXT):
            data = win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT)
            return str(data or "")
    except Exception:
        pass
    finally:
        try:
            win32clipboard.CloseClipboard()
        except Exception:
            pass
    return ""


def set_clipboard_text(text: str) -> bool:
    import win32clipboard
    if not _open_clipboard_retry():
        return False
    try:
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardData(win32clipboard.CF_UNICODETEXT, text)
        return True
    except Exception:
        return False
    finally:
        try:
            win32clipboard.CloseClipboard()
        except Exception:
            pass


def _send_unicode_text(text: str) -> bool:
    """Type Unicode text directly via Win32 SendInput without touching the clipboard."""
    PUL = ctypes.POINTER(ctypes.c_ulong)

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", ctypes.c_ushort),
            ("wScan", ctypes.c_ushort),
            ("dwFlags", ctypes.c_ulong),
            ("time", ctypes.c_ulong),
            ("dwExtraInfo", PUL),
        ]

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", ctypes.c_long),
            ("dy", ctypes.c_long),
            ("mouseData", ctypes.c_ulong),
            ("dwFlags", ctypes.c_ulong),
            ("time", ctypes.c_ulong),
            ("dwExtraInfo", PUL),
        ]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [("uMsg", ctypes.c_ulong), ("wParamL", ctypes.c_short), ("wParamH", ctypes.c_ushort)]

    class INPUT_UNION(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", ctypes.c_ulong), ("union", INPUT_UNION)]

    KEYEVENTF_KEYUP = 0x0002
    KEYEVENTF_UNICODE = 0x0004
    events: list[INPUT] = []
    for ch in text:
        if ch == "\n":
            for flag in (0, KEYEVENTF_KEYUP):
                inp = INPUT(type=1)
                inp.union.ki = KEYBDINPUT(wVk=0x0D, wScan=0, dwFlags=flag, time=0, dwExtraInfo=None)
                events.append(inp)
            continue
        code = ord(ch)
        for flag in (KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP):
            inp = INPUT(type=1)
            inp.union.ki = KEYBDINPUT(wVk=0, wScan=code, dwFlags=flag, time=0, dwExtraInfo=None)
            events.append(inp)
    if not events:
        return True
    arr = (INPUT * len(events))(*events)
    sent = ctypes.windll.user32.SendInput(len(events), arr, ctypes.sizeof(INPUT))
    return sent == len(events)


def paste_text(text: str, press_enter: bool = False) -> dict:
    import pyautogui
    import win32gui
    raw = str(text or "")
    if raw in ("\n", "\r", "\r\n", "\\n") or raw.strip().lower() in ("enter", "return"):
        pyautogui.press("enter")
        return {"ok": True, "pressed": "enter"}
    if raw.endswith("\\n"):
        raw = raw[:-2]
    clean = raw.rstrip("\r\n").strip()
    if not clean:
        return {"ok": False, "error": "No text provided to type."}
    if len(clean) <= 300 and _send_unicode_text(clean + ("\n" if press_enter else "")):
        return {"ok": True, "typed": clean, "method": "sendinput"}
    prev_clip = get_clipboard_text()
    if not set_clipboard_text(clean):
        return {"ok": False, "error": "Could not write text to Windows clipboard."}
    time.sleep(0.05)
    fg_cls = ""
    try:
        fg_cls = win32gui.GetClassName(win32gui.GetForegroundWindow())
    except Exception:
        pass
    if fg_cls == "ConsoleWindowClass":
        pyautogui.hotkey("shift", "insert")
    else:
        pyautogui.hotkey("ctrl", "v")
    if press_enter:
        time.sleep(0.05)
        pyautogui.press("enter")
    if prev_clip:
        time.sleep(0.15)
        set_clipboard_text(prev_clip)
    return {"ok": True, "typed": clean, "method": "clipboard"}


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
        encoded = base64.b64encode(ps.encode("utf-16-le")).decode("ascii")
        _popen_quiet(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-EncodedCommand", encoded])
    except Exception:
        pass
