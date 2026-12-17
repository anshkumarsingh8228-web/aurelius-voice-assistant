"""Linux desktop, audio, browser, and window-control adapter (X11 + PulseAudio/PipeWire)."""

import datetime
import os
import re
import shutil
import subprocess
import threading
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
    "youtube_pwa": "youtube",
    "vlc_media_player": "vlc",
}

BUILTIN_WM_HINTS = {
    "chrome": "google-chrome",
    "vscode": "code",
    "terminal": "terminal",
    "files": "nemo",
}

PWA_FRESH_WATCH = [False]
_LAST_SCREENSHOT_PATH = [""]
_LAST_TERMINAL_WID = [""]
PWA_FALLBACK_URLS: dict[str, str] = {
    "youtube": "https://www.youtube.com/",
    "youtube_studio": "https://studio.youtube.com/",
    "whatsapp": "https://web.whatsapp.com/",
    "instagram": "https://www.instagram.com/",
    "gmail": "https://mail.google.com/",
    "drive": "https://drive.google.com/",
    "chatgpt": "https://chatgpt.com/",
    "gemini": "https://gemini.google.com/",
    "deepseek": "https://chat.deepseek.com/",
    "ai_studio": "https://aistudio.google.com/",
    "github": "https://github.com/",
}


def _find_app_windows(key: str, wm_class: str) -> list[str]:
    wids = _find_windows_by_class(wm_class)
    if wids:
        return wids
    res = subprocess.run(["wmctrl", "-l"], env=_gui_env(), capture_output=True, text=True, timeout=1.5)
    needle = key.replace("_", " ").lower()
    for line in (res.stdout or "").splitlines():
        low = line.lower()
        if needle in low or key.lower() in low:
            wids.append(line.split(None, 1)[0])
    if wids:
        return wids
    for w in _list_open_windows():
        wa = (w.get("app") or "").lower()
        wt = (w.get("title") or "").lower()
        if needle == wa or key.lower() == wa or needle in wa or needle in wt:
            wids.append(w["wid"])
    return wids


def _is_window_fullscreen(wid: str, env: dict[str, str]) -> bool:
    try:
        out = subprocess.run(["xprop", "-id", wid, "_NET_WM_STATE"], env=env, capture_output=True, text=True, timeout=1.0).stdout
        return "_NET_WM_STATE_FULLSCREEN" in out
    except Exception:
        return False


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
    if clean.endswith("_pwa") and len(clean) > 4:
        clean = clean[:-4]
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


def open_app(raw_name: str, new_window: bool = False) -> dict:
    key = _norm(raw_name)
    env = _gui_env()
    if not new_window:
        wc = _resolve_wm_class("google-chrome" if key == "chrome" else key)
        existing = _find_app_windows(key, wc)
        if existing:
            subprocess.run(["wmctrl", "-i", "-a", existing[-1]], env=env, timeout=1.5)
            return {"ok": True, "reused": key, "already_open": True}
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
    if key in PWA_FALLBACK_URLS:
        return open_url(PWA_FALLBACK_URLS[key], new_tab=new_window)
    return {"ok": False, "error": f"App '{key}' not found on system."}


def _list_open_windows() -> list[dict]:
    env = _gui_env()
    res = subprocess.run(["wmctrl", "-lp"], env=env, capture_output=True, text=True, timeout=1.5)
    items: list[dict] = []
    for line in (res.stdout or "").splitlines():
        parts = line.split(None, 4)
        if len(parts) < 5:
            continue
        wid, _desk, pid_str, _host, title = parts
        title = title.strip()
        if not title:
            continue
        app = ""
        try:
            wc = subprocess.run(["xprop", "-id", wid, "WM_CLASS"], env=env, capture_output=True, text=True, timeout=0.6).stdout
            m = re.findall(r'"([^"]+)"', wc)
            if m:
                app = m[-1].lower()
        except Exception:
            pass
        if not app and pid_str.isdigit():
            try:
                with open(f"/proc/{pid_str}/comm", "r", encoding="utf-8") as f:
                    app = f.read().strip().lower()
            except Exception:
                pass
        if app in ("nemo-desktop", "xfdesktop", "desktop_window"):
            continue
        t_low = title.lower()
        if "google-chrome" in app and (t_low == "youtube" or t_low.endswith("- youtube")):
            app = "youtube"
        items.append({"wid": wid, "pid": int(pid_str) if pid_str.isdigit() else 0, "title": title, "app": app or "app"})
    return items


def close_app(raw_name: str) -> dict:
    raw_low = str(raw_name or "").strip().lower()
    env = _gui_env()
    if raw_low in ("", "current", "active", "this", "app", "window", "application"):
        all_wins = _list_open_windows()
        if not all_wins:
            return {"ok": False, "error": "No open application windows found."}
        fs_win = next((w for w in all_wins if _is_window_fullscreen(w["wid"], env)), None)
        if fs_win:
            wids = [fs_win["wid"]]
            key = fs_win.get("app") or "app"
        else:
            if len(all_wins) == 1:
                wids = [all_wins[0]["wid"]]
                key = all_wins[0].get("app") or "app"
            else:
                wins_info = [{"title": w["title"], "app": w["app"]} for w in all_wins[:6]]
                desc = "; ".join(f"{i + 1}) {item['title']}" for i, item in enumerate(wins_info))
                return {
                    "ok": False,
                    "needs_clarification": True,
                    "open_windows": wins_info,
                    "error": f"Multiple windows are open ({len(all_wins)}): {desc}. Ask the user which one to close.",
                }
    else:
        key = _norm(raw_name)
        wc = _resolve_wm_class("google-chrome" if key == "chrome" else key)
        wids = _find_app_windows(key, wc)
        if not wids:
            return {"ok": False, "error": f"{key} is not currently open."}
    if len(wids) > 1 and key != "terminal":
        by_wid = {item["wid"]: item for item in _list_open_windows()}
        matches = [by_wid[w] for w in wids if w in by_wid]
        exact = [m for m in matches if m["title"].lower() == raw_low]
        if exact:
            wids = [exact[0]["wid"]]
        elif len(matches) > 1:
            wins_info = [{"title": m["title"], "app": m["app"]} for m in matches[:6]]
            desc = "; ".join(f"{i + 1}) {item['title']}" for i, item in enumerate(wins_info))
            return {
                "ok": False,
                "needs_clarification": True,
                "open_windows": wins_info,
                "error": f"Multiple {key} windows are open ({len(matches)}): {desc}. Ask the user which specific window to close.",
            }
    targets = [wids[-1]] if key == "terminal" else wids
    chrome_wids = set(_find_windows_by_class("google-chrome"))
    closed_tabs = 0
    for wid in targets:
        if key not in ("chrome", "google-chrome", "youtube", "youtube_studio", "whatsapp", "instagram", "gmail", "drive", "chatgpt", "gemini", "github") and wid in chrome_wids:
            subprocess.run(["wmctrl", "-i", "-a", wid], env=env, timeout=1.5)
            time.sleep(0.12)
            subprocess.run(["xdotool", "key", "--clearmodifiers", "ctrl+w"], env=env, timeout=1.5)
            closed_tabs += 1
        else:
            subprocess.run(["wmctrl", "-i", "-c", wid], env=env, timeout=1.5)
    if key == "youtube":
        PWA_FRESH_WATCH[0] = False
    if closed_tabs:
        return {"ok": True, "closed_tab": key, "tabs_closed": closed_tabs}
    return {"ok": True, "closed": key, "windows_closed": len(targets)}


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
    use_existing = t_low in ("", "home", "current", "same", "active", "existing")
    term_wids = []
    for term_cls in ("gnome-terminal", "xfce4-terminal", "konsole", "kitty", "alacritty"):
        term_wids.extend(_find_windows_by_class(term_cls))
    if use_existing and term_wids:
        wid = _LAST_TERMINAL_WID[0] if _LAST_TERMINAL_WID[0] in term_wids else term_wids[-1]
        subprocess.run(["wmctrl", "-i", "-a", wid], env=_gui_env(), timeout=1.5)
        _LAST_TERMINAL_WID[0] = wid
        return {"ok": True, "directory": os.path.expanduser("~"), "reused": True}
    folder = _resolve_project_dir(target, projects)
    for term in ("gnome-terminal", "xfce4-terminal", "konsole", "x-terminal-emulator"):
        if shutil.which(term):
            if term == "gnome-terminal":
                _spawn([term, f"--working-directory={folder}"])
            else:
                _spawn([term])
            return {"ok": True, "directory": folder, "reused": False}
    return {"ok": False, "error": "No terminal emulator found."}


def project_task(task: str, target: str, projects: list[dict]) -> dict:
    act = task.strip().lower()
    folder = _resolve_project_dir(target, projects)
    if act == "open_vscode":
        if not shutil.which("code"):
            return {"ok": False, "error": "VS Code ('code') CLI not found."}
        _spawn(["code", folder])
        return {"ok": True, "task": "open_vscode", "directory": folder}
    if act == "git_status":
        r = subprocess.run(["git", "-C", folder, "status", "--porcelain"], capture_output=True, text=True, timeout=3)
        if r.returncode != 0:
            return {"ok": False, "error": f"'{os.path.basename(folder)}' is not a git repo."}
        lines = [ln for ln in (r.stdout or "").splitlines() if ln.strip()]
        return {"ok": True, "directory": os.path.basename(folder), "changed_files": len(lines)}
    return {"ok": False, "error": f"Unknown project task '{act}'"}


def _url_site_keyword(url: str) -> str:
    import urllib.parse
    host = urllib.parse.urlparse(url).netloc.lower()
    host = re.sub(r"^(www\.|m\.|web\.|mail\.|studio\.|chat\.)", "", host)
    return host.split(".")[0] if host else ""


def open_url(url: str, new_tab: bool = False) -> dict:
    env = _gui_env()
    wids = _find_windows_by_class("google-chrome") or _find_windows_by_class("chromium") or _find_windows_by_class("firefox")
    if wids:
        wid = wids[-1]
        subprocess.run(["wmctrl", "-i", "-a", wid], env=env, timeout=1.5)
        time.sleep(0.15)
        open_new = new_tab
        if not open_new:
            site_kw = _url_site_keyword(url)
            active_title = subprocess.run(["xdotool", "getwindowname", wid], env=env, capture_output=True, text=True, timeout=1.0).stdout.strip().lower()
            blank_tab = not active_title or "new tab" in active_title or active_title in ("google chrome", "chromium", "mozilla firefox")
            same_site = bool(site_kw and site_kw in active_title)
            if not blank_tab and not same_site:
                open_new = True
        if open_new:
            subprocess.run(["xdotool", "key", "--clearmodifiers", "ctrl+t"], env=env, timeout=1.5)
            time.sleep(0.12)
        else:
            subprocess.run(["xdotool", "key", "--clearmodifiers", "ctrl+l"], env=env, timeout=1.5)
            time.sleep(0.08)
        subprocess.run(["xdotool", "key", "--clearmodifiers", "ctrl+a"], env=env, timeout=1.5)
        time.sleep(0.05)
        subprocess.run(["xdotool", "type", "--clearmodifiers", "--delay", "4", url], env=env, timeout=4.0)
        time.sleep(0.05)
        subprocess.run(["xdotool", "key", "--clearmodifiers", "Return"], env=env, timeout=1.5)
        return {"ok": True, "url": url, "reused_tab": not open_new}
    _spawn([_browser_bin(), url])
    return {"ok": True, "url": url, "reused_tab": False}


def _youtube_window_id() -> str | None:
    _, yt_wm = _find_desktop_entry("youtube")
    if yt_wm:
        wids = _find_windows_by_class(yt_wm)
        if wids:
            return wids[-1]
    res = subprocess.run(["wmctrl", "-l", "-x"], env=_gui_env(), capture_output=True, text=True, timeout=1.5)
    for line in (res.stdout or "").splitlines():
        parts = line.split(None, 4)
        if len(parts) >= 5:
            t = parts[4].strip().lower()
            if "google-chrome" in parts[2].lower() and (t == "youtube" or t.endswith("- youtube")):
                return parts[0]
    return None


def search_youtube(query: str) -> dict:
    env = _gui_env()
    PWA_FRESH_WATCH[0] = False
    if query.strip().lower() in ("home", "homepage", "youtube home", "home page"):
        desktop_id, _ = _find_desktop_entry("youtube")
        if desktop_id and desktop_id.startswith("chrome-") and shutil.which("google-chrome"):
            app_id = desktop_id.replace("chrome-", "").replace("-Default.desktop", "")
            wid = _youtube_window_id()
            if wid:
                subprocess.run(["wmctrl", "-i", "-c", wid], env=env, timeout=1.5)
                for _ in range(10):
                    time.sleep(0.15)
                    if not _youtube_window_id():
                        break
            _spawn(["google-chrome", "--profile-directory=Default", f"--app-id={app_id}", "--app-launch-url-for-shortcuts-menu-item=https://www.youtube.com/"])
            return {"ok": True, "page": "home"}
        return open_url("https://www.youtube.com/")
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
    if not query.strip():
        return {"ok": True, "opened": "youtube"}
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
            for _ in range(10):
                time.sleep(0.15)
                if not _youtube_window_id():
                    break
        PWA_FRESH_WATCH[0] = True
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


def media_control(action: str, seconds=None, percent=None, yt_history: list | None = None) -> dict:
    act = action.strip().lower()
    sec = max(5, min(3600, int(seconds))) if isinstance(seconds, (int, float)) else 10
    env = _gui_env()
    yt_wid = _youtube_window_id()
    browser_wids = _find_windows_by_class("google-chrome") or _find_windows_by_class("chromium") or _find_windows_by_class("firefox")
    player_wids = []
    for cls in ("vlc", "celluloid", "mpv"):
        player_wids.extend(_find_windows_by_class(cls))
    all_media = ([yt_wid] if yt_wid else []) + browser_wids + player_wids
    vid_wid = all_media[-1] if all_media else None
    if len(all_media) > 1:
        try:
            act_dec = int(subprocess.run(["xdotool", "getactivewindow"], env=env, capture_output=True, text=True, timeout=1.0).stdout.strip())
            vid_wid = next((w for w in all_media if int(w, 16) == act_dec), yt_wid or all_media[-1])
        except Exception:
            vid_wid = yt_wid or all_media[-1]
    is_yt = bool(yt_wid and vid_wid == yt_wid)
    if vid_wid and not is_yt:
        try:
            wtitle = subprocess.run(["xdotool", "getwindowname", vid_wid], env=env, capture_output=True, text=True, timeout=1.0).stdout.lower()
            is_yt = "youtube" in wtitle
        except Exception:
            pass

    if act in ("forward", "forward_10s", "backward", "back_10s", "jump_start", "jump_end", "jump_percent"):
        if not vid_wid:
            return {"ok": False, "error": "No video or browser window is open right now."}
        subprocess.run(["wmctrl", "-i", "-a", vid_wid], env=env, timeout=1.5)
        time.sleep(0.08)
        if act in ("forward", "forward_10s", "backward", "back_10s"):
            is_fwd = act in ("forward", "forward_10s")
            if is_yt:
                k10, k5 = ("l", "Right") if is_fwd else ("j", "Left")
                rep10 = sec // 10
                if rep10 > 0:
                    subprocess.run(["xdotool", "key", "--clearmodifiers", "--repeat", str(rep10), "--delay", "5", k10], env=env, timeout=5.0)
                if sec % 10 >= 3:
                    subprocess.run(["xdotool", "key", "--clearmodifiers", k5], env=env, timeout=1.5)
            else:
                k5 = "Right" if is_fwd else "Left"
                rep5 = max(1, min(120, round(sec / 5)))
                subprocess.run(["xdotool", "key", "--clearmodifiers", "--repeat", str(rep5), "--delay", "10", k5], env=env, timeout=5.0)
            return {"ok": True, "action": act, "seconds": sec}
        if act == "jump_start":
            subprocess.run(["xdotool", "key", "--clearmodifiers", "0" if is_yt else "Home"], env=env, timeout=1.5)
            return {"ok": True, "action": "jump_start"}
        if act == "jump_end":
            subprocess.run(["xdotool", "key", "--clearmodifiers", "9"], env=env, timeout=1.5)
            return {"ok": True, "action": "jump_end", "percent": 90}
        digit = str(min(9, max(0, round((int(percent or 50)) / 10))))
        subprocess.run(["xdotool", "key", "--clearmodifiers", digit], env=env, timeout=1.5)
        return {"ok": True, "action": "jump_percent", "percent": int(digit) * 10}

    yt_keys = {"fullscreen": "f", "mute_tab": "m", "theater": "t", "cinema_mode": "t", "volume_up": "Up", "volume_down": "Down"}
    if act in yt_keys:
        if not vid_wid:
            return {"ok": False, "error": "No video or browser window is open right now."}
        subprocess.run(["wmctrl", "-i", "-a", vid_wid], env=env, timeout=1.5)
        time.sleep(0.08)
        subprocess.run(["xdotool", "key", "--clearmodifiers", yt_keys[act]], env=env, timeout=1.5)
        return {"ok": True, "action": act}

    if vid_wid and act in ("play_pause", "next", "previous"):
        if act == "previous":
            t_before = subprocess.run(["xdotool", "getwindowname", vid_wid], env=env, capture_output=True, text=True, timeout=1.0).stdout.strip()
            was_fs = _is_window_fullscreen(vid_wid, env)
            subprocess.run(["wmctrl", "-i", "-a", vid_wid], env=env, timeout=1.5)
            time.sleep(0.08)
            subprocess.run(["xdotool", "key", "--clearmodifiers", "Shift+p"], env=env, timeout=1.5)
            time.sleep(0.35)
            t_after = subprocess.run(["xdotool", "getwindowname", vid_wid], env=env, capture_output=True, text=True, timeout=1.0).stdout.strip()
            if t_before == t_after:
                if yt_history and len(yt_history) >= 2:
                    yt_history.pop()
                    prev_vid, prev_title = yt_history[-1]
                    play_youtube_video(prev_vid)
                    return {"ok": True, "action": "previous", "playing": prev_title}
                if was_fs:
                    subprocess.run(["xdotool", "key", "--clearmodifiers", "f"], env=env, timeout=1.5)
                    time.sleep(0.15)
                    if yt_wid and vid_wid == yt_wid and PWA_FRESH_WATCH[0]:
                        PWA_FRESH_WATCH[0] = False
                        return search_youtube("home")
                    subprocess.run(["xdotool", "key", "--clearmodifiers", "Alt+Left"], env=env, timeout=1.5)
                    return {"ok": True, "action": "exited_fullscreen_back"}
                return {"ok": False, "error": "No previous video in history."}
            return {"ok": True, "action": "previous"}
        key_to_send = ("k" if is_yt else "space") if act == "play_pause" else "Shift+n"
        subprocess.run(["wmctrl", "-i", "-a", vid_wid], env=env, timeout=1.5)
        time.sleep(0.08)
        subprocess.run(["xdotool", "key", "--clearmodifiers", key_to_send], env=env, timeout=1.5)
        return {"ok": True, "action": act}

    xf_keys = {"play_pause": "XF86AudioPlay", "next": "XF86AudioNext", "previous": "XF86AudioPrev"}
    if act in xf_keys:
        if not _has_active_media_stream():
            return {"ok": False, "error": "No video or audio is currently playing."}
        subprocess.run(["xdotool", "key", xf_keys[act]], env=env, timeout=1.5)
        return {"ok": True, "action": act}
    return {"ok": False, "error": f"Unknown media action '{act}'"}


def window_control(action: str, app_name: str = "", second_app: str = "", steps=None, yt_history: list | None = None) -> dict:
    act = action.strip().lower()
    if act in ("list_open", "list_windows", "open_apps", "list"):
        items = [{"title": w["title"], "app": w["app"], "minimized": False} for w in _list_open_windows()[:25]]
        return {"ok": True, "open_windows": items}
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
        yt = _youtube_window_id()
        target_wid = None
        if act in ("scroll_down", "scroll_up", "scroll_top", "scroll_bottom") and app_name.strip():
            k_app = _norm(app_name)
            ws = _find_app_windows(k_app, _resolve_wm_class("google-chrome" if k_app == "chrome" else k_app))
            if ws:
                target_wid = ws[-1]
        if not target_wid:
            ch_wids = _find_windows_by_class("google-chrome") or _find_windows_by_class("chromium") or _find_windows_by_class("firefox")
            all_wids = ([yt] if yt else []) + ch_wids
            if not all_wids and act in ("scroll_down", "scroll_up", "scroll_top", "scroll_bottom"):
                try:
                    aw = subprocess.run(["xdotool", "getactivewindow"], env=env, capture_output=True, text=True, timeout=1.0).stdout.strip()
                    if aw.isdigit():
                        target_wid = hex(int(aw))
                except Exception:
                    pass
            elif all_wids:
                try:
                    active_dec = int(subprocess.run(["xdotool", "getactivewindow"], env=env, capture_output=True, text=True, timeout=1.0).stdout.strip())
                    target_wid = next((w for w in all_wids if int(w, 16) == active_dec), all_wids[0])
                except Exception:
                    target_wid = all_wids[0]
        if not target_wid:
            return {"ok": False, "error": "No browser or target window is currently open."}
        if act == "close_tab" and app_name.strip() and app_name.strip().lower() not in ("chrome", "google chrome", "browser", "google", "tab"):
            win_title = subprocess.run(["xdotool", "getwindowname", target_wid], env=env, capture_output=True, text=True, timeout=1.0).stdout.strip().lower()
            if app_name.strip().lower() not in win_title:
                return {"ok": False, "error": f"Active tab is not '{app_name}'; switch to that tab first."}
        subprocess.run(["wmctrl", "-i", "-a", target_wid], env=env, timeout=1.5)
        time.sleep(0.08)
        if act in ("scroll_down", "scroll_up", "scroll_top", "scroll_bottom"):
            try:
                geo = subprocess.run(["xdotool", "getwindowgeometry", "--shell", target_wid], env=env, capture_output=True, text=True, timeout=1.0).stdout
                wm = re.search(r"WIDTH=(\d+)", geo)
                hm = re.search(r"HEIGHT=(\d+)", geo)
                cx = int(wm.group(1)) // 2 if wm else 500
                cy = int(hm.group(1)) // 2 if hm else 400
                subprocess.run(["xdotool", "mousemove", "--sync", "--window", target_wid, str(cx), str(cy)], env=env, timeout=1.5)
            except Exception:
                pass
            btn = "5" if act in ("scroll_down", "scroll_bottom") else "4"
            is_edge = act in ("scroll_top", "scroll_bottom")
            clicks = 60 if is_edge else min(45, max(4, rep * 6))
            delay = "5" if is_edge else "12"
            subprocess.run(["xdotool", "click", "--repeat", str(clicks), "--delay", delay, btn], env=env, timeout=3.0)
            return {"ok": True, "action": act, "clicks": clicks}
        if act == "page_back":
            if _is_window_fullscreen(target_wid, env):
                return media_control("previous", yt_history=yt_history)
            if yt and target_wid == yt and PWA_FRESH_WATCH[0]:
                PWA_FRESH_WATCH[0] = False
                if yt_history and len(yt_history) >= 2:
                    yt_history.pop()
                    prev_vid, prev_title = yt_history[-1]
                    play_youtube_video(prev_vid)
                    return {"ok": True, "action": "page_back", "playing": prev_title}
                return search_youtube("home")
        subprocess.run(["xdotool", "key", "--clearmodifiers", browser_keys[act]], env=env, timeout=1.5)
        return {"ok": True, "action": act}

    def _ensure(raw: str) -> tuple[str, str | None]:
        k = _norm(raw)
        wc = _resolve_wm_class("google-chrome" if k == "chrome" else k)
        ws = _find_app_windows(k, wc)
        if not ws:
            if not open_app(k).get("ok"):
                return k, None
            for _ in range(20):
                time.sleep(0.25)
                ws = _find_app_windows(k, wc)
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

    if act == "maximize":
        k, w = _ensure(app_name)
        if not w:
            return {"ok": False, "error": f"{k} window not found."}
        subprocess.run(["wmctrl", "-i", "-r", w, "-b", "add,maximized_vert,maximized_horz"], env=env, timeout=1.5)
        subprocess.run(["wmctrl", "-i", "-a", w], env=env, timeout=1.5)
        return {"ok": True, "action": "maximize", "app": k}
    k = _norm(app_name)
    ws = _find_app_windows(k, _resolve_wm_class("google-chrome" if k == "chrome" else k))
    if not ws:
        return {"ok": False, "error": f"{k} window is not open."}
    wid = ws[-1]
    if act == "focus":
        subprocess.run(["wmctrl", "-i", "-a", wid], env=env, timeout=1.5)
        return {"ok": True, "action": "focus", "app": k}
    if act == "minimize":
        subprocess.run(["xdotool", "windowminimize", wid], env=env, timeout=1.5)
        return {"ok": True, "action": "minimize", "app": k}
    return {"ok": False, "error": f"Unknown window action '{act}'"}


def bluetooth_control(action: str, device: str = "") -> dict:
    import difflib
    act = action.strip().lower()
    if act in ("on", "power_on", "enable"):
        if shutil.which("rfkill"):
            subprocess.run(["rfkill", "unblock", "bluetooth"], capture_output=True, timeout=2)
            time.sleep(0.5)
        op = subprocess.run(["bluetoothctl", "power", "on"], capture_output=True, text=True, timeout=5)
        if op.returncode == 0:
            return {"ok": True, "action": "power_on"}
        time.sleep(0.4)
        show_out = subprocess.run(["bluetoothctl", "show"], capture_output=True, text=True, timeout=3).stdout
        if "Powered: yes" in (show_out or ""):
            return {"ok": True, "action": "power_on"}
        return {"ok": False, "error": (op.stdout or op.stderr or "bluetoothctl power on failed").strip()}
    if act in ("off", "power_off", "disable"):
        op = subprocess.run(["bluetoothctl", "power", "off"], capture_output=True, text=True, timeout=5)
        if op.returncode == 0:
            return {"ok": True, "action": "power_off"}
        return {"ok": False, "error": (op.stdout or op.stderr or "bluetoothctl power off failed").strip()}

    res = subprocess.run(["bluetoothctl", "devices", "Paired"], capture_output=True, text=True, timeout=3)
    if res.returncode != 0 or not (res.stdout or "").strip():
        res = subprocess.run(["bluetoothctl", "devices"], capture_output=True, text=True, timeout=3)
    paired = []
    for line in (res.stdout or "").splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and parts[0] == "Device":
            paired.append((parts[1], parts[2]))

    def _bt_info(mac_addr: str) -> tuple[str, bool]:
        try:
            info_out = subprocess.run(["bluetoothctl", "info", mac_addr], capture_output=True, text=True, timeout=2).stdout
            icon = ""
            conn = False
            for ln in (info_out or "").splitlines():
                s = ln.strip()
                if s.startswith("Icon:"):
                    icon = s.split(":", 1)[1].strip().lower()
                elif s.startswith("Connected:"):
                    conn = "yes" in s.lower()
            return icon, conn
        except Exception:
            return "", False

    if act in ("list", "list_devices", "devices", "paired"):
        dev_list = [{"name": dname, "connected": _bt_info(mac)[1]} for mac, dname in paired]
        return {"ok": True, "devices": dev_list, "connected": [d["name"] for d in dev_list if d["connected"]]}
    if act not in ("connect", "disconnect"):
        return {"ok": False, "error": f"Unknown bluetooth action '{act}'"}
    q = device.strip().lower()
    generic_audio = {"", "headphones", "headphone", "earbuds", "earbud", "airbuds", "headset", "speaker", "speakers", "audio", "bluetooth", "device"}
    target = None
    if q in generic_audio:
        if act == "disconnect":
            connected = [(mac, dname) for mac, dname in paired if _bt_info(mac)[1]]
            if len(connected) == 1:
                target = connected[0]
            elif len(connected) > 1:
                names = ", ".join(d for _, d in connected)
                return {"ok": False, "needs_clarification": True, "devices": [d for _, d in connected], "error": f"Multiple Bluetooth devices are connected ({names}). Ask which one to disconnect."}
            else:
                return {"ok": False, "error": "No Bluetooth device is currently connected."}
        else:
            audio_icons = {"audio-headset", "audio-headphones", "audio-card", "audio-speakers"}
            audio_devs = [(mac, dname) for mac, dname in paired if _bt_info(mac)[0] in audio_icons] or paired
            if len(audio_devs) == 1:
                target = audio_devs[0]
            elif len(audio_devs) > 1:
                names = ", ".join(d for _, d in audio_devs)
                return {"ok": False, "needs_clarification": True, "devices": [d for _, d in audio_devs], "error": f"Multiple audio devices paired ({names}). Ask which one to connect."}
    else:
        target = next(((mac, dname) for mac, dname in paired if q in dname.lower()), None)
        if not target and paired:
            best = max(paired, key=lambda d: difflib.SequenceMatcher(None, q, d[1].lower()).ratio())
            if difflib.SequenceMatcher(None, q, best[1].lower()).ratio() >= 0.55:
                target = best
    if target:
        mac, dname = target
        op = subprocess.run(["bluetoothctl", act, mac], capture_output=True, text=True, timeout=10)
        if op.returncode == 0:
            return {"ok": True, "action": act, "device": dname}
        return {"ok": False, "error": (op.stdout or op.stderr or "bluetoothctl failed").strip()}
    for mgr in (["blueberry"], ["blueman-manager"], ["gnome-control-center", "bluetooth"]):
        if shutil.which(mgr[0]):
            _spawn(mgr)
            return {"ok": False, "error": f"'{device or 'Device'}' is not paired yet; opened Bluetooth manager."}
    return {"ok": False, "error": f"Paired Bluetooth device '{device}' not found."}


def system_control(action: str, value=None, mode: str = "", save_to_disk: bool = True) -> dict:
    act = action.strip().lower()
    try:
        num_val = int(float(str(value).strip())) if value is not None and str(value).strip() != "" else None
    except Exception:
        num_val = None
    step = max(1, min(50, num_val)) if num_val is not None else 15
    if act == "volume_up":
        subprocess.run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"+{step}%"], check=True, timeout=2)
        return {"ok": True, "action": act, "step": step}
    if act == "volume_down":
        subprocess.run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"-{step}%"], check=True, timeout=2)
        return {"ok": True, "action": act, "step": step}
    if act == "volume_set":
        pct = max(0, min(100, num_val if num_val is not None else 50))
        subprocess.run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{pct}%"], check=True, timeout=2)
        return {"ok": True, "action": act, "percent": pct}
    if act == "mute":
        subprocess.run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "1"], check=True, timeout=2)
        return {"ok": True, "action": act}
    if act == "unmute":
        subprocess.run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "0"], check=True, timeout=2)
        return {"ok": True, "action": act}
    if act in ("brightness_up", "brightness_down", "brightness_set"):
        pct = max(0, min(100, num_val if num_val is not None else 70)) if act == "brightness_set" else None
        if shutil.which("brightnessctl"):
            arg = f"{pct}%" if pct is not None else ("+15%" if act == "brightness_up" else "15%-")
            subprocess.run(["brightnessctl", "set", arg], check=True, timeout=2)
            return {"ok": True, "action": act}
        dest, path, iface = "org.cinnamon.SettingsDaemon.Power", "/org/cinnamon/SettingsDaemon/Power", "org.cinnamon.SettingsDaemon.Power.Screen"
        if act == "brightness_set":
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
        pic_dir = os.path.expanduser("~/Pictures")
        try:
            xd = subprocess.run(["xdg-user-dir", "PICTURES"], capture_output=True, text=True, timeout=0.6).stdout.strip()
            if xd and os.path.isdir(xd):
                pic_dir = xd
        except Exception:
            pass
        out_dir = os.path.join(pic_dir, "Screenshots")
        os.makedirs(out_dir, exist_ok=True)
        out_file = os.path.join(out_dir, f"Screenshot_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.png")
        subprocess.run(["gnome-screenshot", "-f", out_file], env=_gui_env(), check=True, timeout=4)
        clip_ok = os.path.exists(out_file)
        if clip_ok:
            _LAST_SCREENSHOT_PATH[0] = out_file
            if shutil.which("xclip"):
                subprocess.Popen(
                    ["xclip", "-selection", "clipboard", "-t", "image/png", "-i", out_file],
                    env=_gui_env(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                )
        return {"ok": True, "action": "screenshot", "path": out_file, "clipboard": clip_ok}
    if act == "hotspot_on":
        if not shutil.which("nmcli"):
            return {"ok": False, "error": "NetworkManager (nmcli) not available."}
        devs = subprocess.run(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE", "device"], capture_output=True, text=True, timeout=3).stdout
        wifi_devs = [ln.split(":") for ln in devs.splitlines() if ":wifi:" in ln]
        if not wifi_devs:
            return {"ok": False, "error": "No Wi-Fi device found for hotspot."}
        chosen = next((d for d in wifi_devs if d[2] in ("unmanaged", "disconnected")), wifi_devs[0])
        if chosen[2] == "unmanaged":
            subprocess.run(["nmcli", "dev", "set", chosen[0], "managed", "yes"], capture_output=True, timeout=4)
        cons = subprocess.run(["nmcli", "-t", "-f", "NAME", "con", "show"], capture_output=True, text=True, timeout=3).stdout.splitlines()
        if "Hotspot" in cons:
            op = subprocess.run(["nmcli", "con", "up", "Hotspot"], capture_output=True, text=True, timeout=8)
        else:
            op = subprocess.run(["nmcli", "device", "wifi", "hotspot", "ifname", chosen[0], "ssid", "Aurelius-Hotspot"], capture_output=True, text=True, timeout=10)
        if op.returncode == 0:
            return {"ok": True, "action": "hotspot_on", "device": chosen[0]}
        return {"ok": False, "error": (op.stderr or op.stdout or "Could not start hotspot.").strip()}
    if act == "hotspot_off":
        if not shutil.which("nmcli"):
            return {"ok": False, "error": "NetworkManager (nmcli) not available."}
        op = subprocess.run(["nmcli", "con", "down", "Hotspot"], capture_output=True, text=True, timeout=6)
        if op.returncode == 0:
            return {"ok": True, "action": "hotspot_off"}
        return {"ok": False, "error": (op.stderr or op.stdout or "Hotspot is not active.").strip()}
    if act in ("screen_off", "screen_on"):
        if not shutil.which("xset"):
            return {"ok": False, "error": "xset is not installed for display power control."}
        dpms_mode = "off" if act == "screen_off" else "on"
        op = subprocess.run(["xset", "dpms", "force", dpms_mode], env=_gui_env(), capture_output=True, text=True, timeout=5)
        if op.returncode != 0:
            err = (op.stderr or op.stdout or "Display power control failed (may be unsupported on Wayland).").strip()
            return {"ok": False, "error": err}
        return {"ok": True, "action": act}
    if act == "lock_screen":
        for cmd in (["loginctl", "lock-session"], ["cinnamon-screensaver-command", "-l"], ["xdg-screensaver", "lock"]):
            if shutil.which(cmd[0]):
                _spawn(cmd)
                return {"ok": True, "action": act}
        return {"ok": False, "error": "No screen lock command found."}
    if act == "sleep":
        threading.Timer(0.8, lambda: subprocess.Popen(["systemctl", "suspend"])).start()
        return {"ok": True, "action": "sleep"}
    if act == "hibernate":
        try:
            with open("/sys/power/state", "r", encoding="utf-8") as f:
                states = f.read().split()
        except Exception:
            states = []
        if "disk" not in states:
            return {"ok": False, "error": "Hibernate is not enabled on this Linux system."}
        threading.Timer(0.8, lambda: subprocess.Popen(["systemctl", "hibernate"])).start()
        return {"ok": True, "action": "hibernate"}
    if act == "startup_on":
        return startup_control("on")
    if act == "startup_off":
        return startup_control("off")
    if act == "startup_status":
        return startup_control("status")
    if act == "health_status":
        return get_system_health()
    return {"ok": False, "error": f"Unknown system action '{act}'"}


def get_system_health() -> dict:
    ram_pct, used_gb, total_gb = 0.0, 0.0, 0.0
    try:
        meminfo = {}
        with open("/proc/meminfo", "r", encoding="utf-8") as f:
            for line in f:
                parts = line.split()
                if len(parts) >= 2:
                    meminfo[parts[0].rstrip(":")] = int(parts[1])
        total_kb = meminfo.get("MemTotal", 0)
        avail_kb = meminfo.get("MemAvailable", meminfo.get("MemFree", 0))
        if total_kb > 0:
            used_kb = max(0, total_kb - avail_kb)
            ram_pct = round((used_kb / total_kb) * 100, 1)
            used_gb = round(used_kb / (1024 * 1024), 1)
            total_gb = round(total_kb / (1024 * 1024), 1)
    except Exception:
        pass
    max_temp = None
    try:
        for entry in os.listdir("/sys/class/thermal"):
            if entry.startswith("thermal_zone"):
                try:
                    with open(os.path.join("/sys/class/thermal", entry, "temp"), "r", encoding="utf-8") as f:
                        val = int(f.read().strip()) / 1000.0
                    if 10.0 <= val <= 120.0:
                        max_temp = val if max_temp is None else max(max_temp, val)
                except Exception:
                    pass
    except Exception:
        pass
    top_app, top_pct = "", 0.0
    try:
        ps = subprocess.run(["ps", "-eo", "comm,%mem", "--sort=-%mem"], capture_output=True, text=True, timeout=1.5)
        lines = (ps.stdout or "").splitlines()
        if len(lines) >= 2:
            parts = lines[1].split()
            if len(parts) >= 2:
                top_app, top_pct = parts[0], float(parts[1])
    except Exception:
        pass
    res = {"ok": True, "ram_percent": ram_pct, "ram_used_gb": used_gb, "ram_total_gb": total_gb}
    if max_temp is not None:
        res["temp_c"] = round(max_temp, 1)
    if top_app:
        res["top_ram_app"] = top_app
        res["top_ram_percent"] = top_pct
    return res


def is_headphone_output() -> bool:
    try:
        res = subprocess.run(["pactl", "get-default-sink"], capture_output=True, text=True, timeout=0.4)
        out = (res.stdout or "").lower()
        return "bluez_output." in out or "headphone" in out
    except Exception:
        return False


_DUCK_STATE_FILE = os.path.expanduser("~/.cache/aurelius-ducked.json")


def _list_sink_inputs() -> list[tuple[str, str, str, int | None]]:
    res = subprocess.run(["pactl", "list", "sink-inputs"], capture_output=True, text=True, timeout=0.8)
    cur_id, cur_vol, cur_app, cur_node, entries = None, None, "", "", []
    for line in (res.stdout or "").splitlines():
        s = line.strip()
        if s.startswith("Sink Input #"):
            if cur_id:
                entries.append((cur_id, cur_app, cur_node, cur_vol))
            cur_id, cur_vol, cur_app, cur_node = s.split("#", 1)[1].strip(), None, "", ""
        elif s.startswith("Volume:") and cur_vol is None:
            m = re.search(r"(\d+)%", s)
            if m:
                cur_vol = int(m.group(1))
        elif s.startswith("application.name = "):
            cur_app = s.split("=", 1)[1].strip().strip('"')
        elif s.startswith("node.name = "):
            cur_node = s.split("=", 1)[1].strip().strip('"')
    if cur_id:
        entries.append((cur_id, cur_app, cur_node, cur_vol))
    return entries


def duck_other_streams(state: dict) -> None:
    try:
        for sid, app_name, node_name, vol in _list_sink_inputs():
            ident = f"{app_name} {node_name}".lower()
            if sid in state or "python3" in ident or "echo-cancel" in ident:
                continue
            if vol is not None and vol > 20:
                if subprocess.run(["pactl", "set-sink-input-volume", sid, "15%"], capture_output=True, timeout=0.6).returncode == 0:
                    state[sid] = {"vol": f"{vol}%", "app": app_name}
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

    missing_apps: dict[str, str] = {}
    for sid, info in items.items():
        orig = info.get("vol") if isinstance(info, dict) else str(info)
        app_name = info.get("app", "") if isinstance(info, dict) else ""
        if not orig:
            continue
        try:
            r = subprocess.run(["pactl", "set-sink-input-volume", sid, orig], capture_output=True, timeout=0.6)
            if r.returncode != 0 and app_name:
                missing_apps[app_name] = orig
        except Exception:
            if app_name:
                missing_apps[app_name] = orig

    if missing_apps:
        try:
            for sid, app_name, _node, vol in _list_sink_inputs():
                if app_name in missing_apps and (vol is None or vol <= 20):
                    r = subprocess.run(["pactl", "set-sink-input-volume", sid, missing_apps[app_name]], capture_output=True, timeout=0.6)
                    if r.returncode == 0:
                        missing_apps.pop(app_name, None)
        except Exception:
            pass

    if missing_apps:
        try:
            wp_file = os.path.expanduser("~/.local/state/wireplumber/restore-stream")
            if os.path.exists(wp_file):
                with open(wp_file, "r", encoding="utf-8") as fh:
                    wp_lines = fh.readlines()
                changed = False
                for i, line in enumerate(wp_lines):
                    for app_name, orig in missing_apps.items():
                        esc = app_name.replace(" ", r"\s")
                        key = f"Output/Audio:application.name:{esc}:channelVolumes="
                        if line.startswith(key):
                            try:
                                first_v = float(line.split("=", 1)[1].split(";")[0])
                                pct = float(orig.rstrip("%")) / 100.0
                                if first_v <= 0.01 and pct > 0.2:
                                    lin = f"{pct ** 3:.6f}"
                                    wp_lines[i] = f"{key}{lin};{lin};\n"
                                    changed = True
                            except Exception:
                                pass
                if changed:
                    with open(wp_file, "w", encoding="utf-8") as fh:
                        fh.writelines(wp_lines)
        except Exception:
            pass

    state.clear()
    try:
        if missing_apps:
            os.makedirs(os.path.dirname(_DUCK_STATE_FILE), exist_ok=True)
            pending = {f"app:{app}": {"vol": vol, "app": app} for app, vol in missing_apps.items()}
            with open(_DUCK_STATE_FILE, "w", encoding="utf-8") as fh:
                json.dump(pending, fh)
        elif os.path.exists(_DUCK_STATE_FILE):
            os.remove(_DUCK_STATE_FILE)
    except Exception:
        pass


def get_clipboard_text() -> str:
    env = _gui_env()
    for cmd in (["xclip", "-selection", "clipboard", "-o"], ["xsel", "-ob"], ["wl-paste", "-n"]):
        if shutil.which(cmd[0]):
            try:
                res = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=2.0)
                if res.returncode == 0:
                    return res.stdout or ""
            except Exception:
                pass
    return ""


def set_clipboard_text(text: str) -> bool:
    env = _gui_env()
    for cmd in (["xclip", "-selection", "clipboard"], ["xsel", "-ib"], ["wl-copy"]):
        if shutil.which(cmd[0]):
            try:
                res = subprocess.run(cmd, input=text, env=env, text=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2.0)
                if res.returncode == 0:
                    return True
            except Exception:
                pass
    return False


def paste_text(text: str, press_enter: bool = False) -> dict:
    env = _gui_env()
    raw = str(text or "")
    if raw in ("\n", "\r", "\r\n", "\\n") or raw.strip().lower() in ("enter", "return"):
        subprocess.run(["xdotool", "key", "--clearmodifiers", "Return"], env=env, timeout=2.0)
        return {"ok": True, "pressed": "enter"}
    if raw.endswith("\\n"):
        raw = raw[:-2]
    clean = raw.rstrip("\r\n").strip()
    if not clean:
        return {"ok": False, "error": "No text provided to type."}
    prev_clip = get_clipboard_text()
    if not set_clipboard_text(clean):
        return {"ok": False, "error": "Clipboard tool (xclip/xsel/wl-copy) not found."}
    time.sleep(0.05)
    paste_key = "ctrl+v"
    try:
        wid = subprocess.run(["xdotool", "getactivewindow"], env=env, capture_output=True, text=True, timeout=1.0).stdout.strip()
        if wid:
            wc = subprocess.run(["xprop", "-id", wid, "WM_CLASS"], env=env, capture_output=True, text=True, timeout=1.0).stdout.lower()
            if any(t in wc for t in ("terminal", "konsole", "kitty", "alacritty", "xterm", "tilix", "wezterm")):
                paste_key = "ctrl+shift+v"
    except Exception:
        pass
    subprocess.run(["xdotool", "key", "--clearmodifiers", paste_key], env=env, timeout=2.0)
    if press_enter:
        time.sleep(0.05)
        subprocess.run(["xdotool", "key", "--clearmodifiers", "Return"], env=env, timeout=1.5)
    if prev_clip:
        time.sleep(0.15)
        set_clipboard_text(prev_clip)
    return {"ok": True, "typed": clean, "shortcut": paste_key}


def notify(title: str, message: str) -> None:
    if shutil.which("notify-send"):
        try:
            _spawn(["notify-send", "-a", "Aurelius", title, message])
        except Exception:
            pass


_APP_SEARCH_SHORTCUTS = {
    "files": "ctrl+f",
    "nemo": "ctrl+f",
    "nautilus": "ctrl+f",
    "thunar": "ctrl+f",
    "dolphin": "ctrl+f",
    "vscode": "ctrl+shift+f",
    "spotify": "ctrl+k",
    "discord": "ctrl+k",
    "slack": "ctrl+k",
    "telegram": "ctrl+k",
    "obsidian": "ctrl+o",
    "notion": "ctrl+k",
    "whatsapp": "ctrl+alt+slash",
    "vlc": "ctrl+f",
}


def search_in_app(app_name: str, query: str) -> dict:
    key = _norm(app_name)
    q = (query or "").strip()
    if not q:
        return open_app(key)
    env = _gui_env()
    wids = _find_app_windows(key, _resolve_wm_class("google-chrome" if key == "chrome" else key))
    if not wids:
        res = open_app(key)
        if not res.get("ok"):
            return res
        for _ in range(16):
            time.sleep(0.25)
            wids = _find_app_windows(key, _resolve_wm_class("google-chrome" if key == "chrome" else key))
            if wids:
                break
    if not wids:
        return {"ok": False, "error": f"Could not find an open {key} window to search in."}
    subprocess.run(["wmctrl", "-i", "-a", wids[-1]], env=env, timeout=1.5)
    time.sleep(0.15)
    shortcut = _APP_SEARCH_SHORTCUTS.get(key, "ctrl+f")
    subprocess.run(["xdotool", "key", "--clearmodifiers", shortcut], env=env, timeout=1.5)
    time.sleep(0.15)
    subprocess.run(["xdotool", "key", "--clearmodifiers", "ctrl+a"], env=env, timeout=1.5)
    prev_clip = get_clipboard_text()
    if set_clipboard_text(q):
        time.sleep(0.05)
        subprocess.run(["xdotool", "key", "--clearmodifiers", "ctrl+v"], env=env, timeout=1.5)
        if prev_clip:
            time.sleep(0.15)
            set_clipboard_text(prev_clip)
    else:
        subprocess.run(["xdotool", "type", "--delay", "10", q], env=env, timeout=2.5)
    time.sleep(0.1)
    subprocess.run(["xdotool", "key", "--clearmodifiers", "Return"], env=env, timeout=1.5)
    return {"ok": True, "app": key, "searched": q}


def _atspi_list_elements(app_hint: str, max_items: int = 80) -> list[dict]:
    py_bin = "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else "python3"
    helper = (
        "import sys, pyatspi\n"
        "hint = (sys.argv[1] or '').strip().lower()\n"
        "max_items = int(sys.argv[2])\n"
        "roles = {'push button','toggle button','menu','menu item','page tab','link','check box','radio button','combo box','text','list item','table cell','icon'}\n"
        "desk = pyatspi.Registry.getDesktop(0)\n"
        "apps = [a for a in desk if a and getattr(a, 'name', '')]\n"
        "if hint:\n"
        "    exact = [a for a in apps if a.name.lower() == hint]\n"
        "    apps = exact or [a for a in apps if hint in a.name.lower()] or apps\n"
        "out = []\n"
        "def walk(node, depth=0):\n"
        "    if len(out) >= max_items or depth > 20:\n"
        "        return\n"
        "    try:\n"
        "        if depth > 0:\n"
        "            st = node.getState()\n"
        "            if not st.contains(pyatspi.STATE_SHOWING) or not st.contains(pyatspi.STATE_VISIBLE):\n"
        "                return\n"
        "        rn = node.getRoleName()\n"
        "        nm = ' '.join((node.name or '').split())\n"
        "        if rn in roles and nm:\n"
        "            comp = node.queryComponent()\n"
        "            ext = comp.getExtents(pyatspi.DESKTOP_COORDS)\n"
        "            if ext.width >= 4 and ext.height >= 4 and ext.x >= 0 and ext.y >= 0:\n"
        "                out.append((rn, int(ext.x + ext.width / 2), int(ext.y + ext.height / 2), nm))\n"
        "    except Exception:\n"
        "        pass\n"
        "    try:\n"
        "        for i in range(node.childCount):\n"
        "            if len(out) >= max_items: break\n"
        "            walk(node[i], depth + 1)\n"
        "    except Exception:\n"
        "        pass\n"
        "for a in apps[:3]:\n"
        "    walk(a)\n"
        "    if out: break\n"
        "for rn, cx, cy, nm in out:\n"
        "    print(f'{rn}|{cx}|{cy}|{nm}')\n"
    )
    try:
        res = subprocess.run([py_bin, "-c", helper, app_hint, str(max_items)], env=_gui_env(), capture_output=True, text=True, timeout=6)
    except Exception:
        return []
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


def ui_action(action: str, app_name: str = "", target: str = "") -> dict:
    act = (action or "").strip().lower()
    env = _gui_env()
    wins = _list_open_windows()
    target_win = None
    if app_name.strip():
        k = _norm(app_name)
        wids = _find_app_windows(k, _resolve_wm_class("google-chrome" if k == "chrome" else k))
        if wids:
            by_wid = {w["wid"]: w for w in wins}
            target_win = by_wid.get(wids[-1]) or {"wid": wids[-1], "title": app_name, "app": k}
    else:
        try:
            aw = subprocess.run(["xdotool", "getactivewindow"], env=env, capture_output=True, text=True, timeout=1.0).stdout.strip()
            if aw.isdigit():
                aw_hex = hex(int(aw))
                target_win = next((w for w in wins if int(w["wid"], 16) == int(aw_hex, 16)), None)
        except Exception:
            pass
        if not target_win and wins:
            target_win = wins[0]
    if not target_win:
        return {"ok": False, "error": f"No open window found for '{app_name or 'active window'}'."}
    subprocess.run(["wmctrl", "-i", "-a", target_win["wid"]], env=env, timeout=1.5)
    time.sleep(0.15)
    hint = (target_win.get("app") or app_name or "").strip()
    elements = _atspi_list_elements(hint)
    if not elements:
        return {"ok": False, "window": target_win["title"], "error": f"No accessible UI elements exposed for '{target_win['title']}' on Linux AT-SPI2."}
    if act in ("list", "list_elements", "inspect"):
        return {
            "ok": True,
            "window": target_win["title"],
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
            score = 4 if en == needle else (3 if en.startswith(needle) else (2 if needle in en else 0))
            if not score:
                continue
            rank = (score, -len(en))
            if best is None or rank > best[0]:
                best = (rank, e)
        if not best:
            return {"ok": False, "window": target_win["title"], "error": f"Could not find UI element '{target}' in {target_win['title']}.", "available": [e["name"] for e in elements[:12]]}
        chosen = best[1]
        subprocess.run(["xdotool", "mousemove", "--sync", str(chosen["x"]), str(chosen["y"]), "click", "1"], env=env, timeout=2.0)
        return {"ok": True, "action": "click", "window": target_win["title"], "clicked": chosen["name"], "type": chosen["type"]}
    return {"ok": False, "error": f"Unknown ui_action '{action}'. Use 'list_elements' or 'click'."}


def _resolve_user_folder(location: str) -> str:
    home = os.path.expanduser("~")
    loc = (location or "downloads").strip().lower()
    pic_dir = os.path.join(home, "Pictures")
    try:
        xd = subprocess.run(["xdg-user-dir", "PICTURES"], capture_output=True, text=True, timeout=0.6).stdout.strip()
        if xd and os.path.isdir(xd):
            pic_dir = xd
    except Exception:
        pass
    mapping = {
        "downloads": os.path.join(home, "Downloads"),
        "download": os.path.join(home, "Downloads"),
        "desktop": os.path.join(home, "Desktop"),
        "documents": os.path.join(home, "Documents"),
        "docs": os.path.join(home, "Documents"),
        "pictures": pic_dir,
        "screenshots": os.path.join(pic_dir, "Screenshots"),
        "screenshot": os.path.join(pic_dir, "Screenshots"),
        "videos": os.path.join(home, "Videos"),
        "home": home,
    }
    cand = mapping.get(loc)
    if cand and os.path.isdir(cand):
        return cand
    return os.path.join(home, "Downloads") if os.path.isdir(os.path.join(home, "Downloads")) else home


def file_action(action: str, target: str = "", location: str = "downloads", content: str = "") -> dict:
    act = (action or "").strip().lower()
    base = _resolve_user_folder(location)
    q = (target or "").strip()

    if act in ("list", "ls"):
        try:
            entries = [os.path.join(base, name) for name in os.listdir(base) if not name.startswith(".")]
            entries.sort(key=lambda p: os.path.getmtime(p), reverse=True)
            items = [{"name": os.path.basename(p), "type": "folder" if os.path.isdir(p) else "file"} for p in entries[:15]]
            return {"ok": True, "location": base, "items": items}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    if act == "create_folder":
        if not q:
            return {"ok": False, "error": "Provide a folder name to create."}
        safe = re.sub(r'[<>:"/\\|?*]', "_", q)
        dest = os.path.join(base, safe)
        os.makedirs(dest, exist_ok=True)
        return {"ok": True, "created_folder": dest}

    if act == "create_file":
        if not q:
            return {"ok": False, "error": "Provide a file name to create."}
        safe = re.sub(r'[<>:"/\\|?*]', "_", q)
        if "." not in safe:
            safe += ".txt"
        dest = os.path.join(base, safe)
        with open(dest, "w", encoding="utf-8") as f:
            f.write(content or "")
        return {"ok": True, "created_file": dest}

    matches: list[str] = []
    q_low = q.lower()
    for root, dirs, files in os.walk(base):
        depth = root[len(base):].count(os.sep)
        if depth > 2:
            dirs[:] = []
            continue
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for name in files + dirs:
            if name.startswith("."):
                continue
            if not q_low or q_low in name.lower():
                matches.append(os.path.join(root, name))
                if len(matches) >= 30:
                    break
        if len(matches) >= 30:
            break

    if act == "search":
        matches.sort(key=lambda p: os.path.getmtime(p), reverse=True)
        return {"ok": True, "location": base, "matches": [os.path.basename(p) for p in matches[:12]]}

    if not matches and q_low and act in ("open", "read", "read_file", "create_shortcut", "shortcut"):
        for loc in ("downloads", "desktop", "documents", "pictures", "screenshots", "videos"):
            alt = _resolve_user_folder(loc)
            if alt == base or not os.path.isdir(alt):
                continue
            for name in os.listdir(alt):
                if not name.startswith(".") and q_low in name.lower():
                    matches.append(os.path.join(alt, name))

    if act in ("create_shortcut", "shortcut"):
        if not q:
            return {"ok": False, "error": "Provide file, folder, or app name for shortcut."}
        desk = _resolve_user_folder("desktop")
        os.makedirs(desk, exist_ok=True)
        target_path = matches[0] if matches else (q if os.path.exists(q) else "")
        if not target_path:
            return {"ok": False, "error": f"Could not find '{q}' to create a Desktop shortcut."}
        disp = os.path.splitext(os.path.basename(target_path))[0] or "Shortcut"
        safe_name = re.sub(r'[<>:"/\\|?*]', "_", disp)
        sc_path = os.path.join(desk, f"{safe_name}.desktop")
        with open(sc_path, "w", encoding="utf-8") as f:
            f.write(
                f"[Desktop Entry]\nType=Application\nName={disp}\n"
                f'Exec=xdg-open "{target_path}"\nIcon={"folder" if os.path.isdir(target_path) else "text-x-generic"}\nTerminal=false\n'
            )
        os.chmod(sc_path, 0o755)
        return {"ok": True, "action": "create_shortcut", "shortcut": sc_path, "target": target_path}

    if act in ("open_latest", "latest"):
        files_only = [os.path.join(base, name) for name in os.listdir(base) if not name.startswith(".") and os.path.isfile(os.path.join(base, name))]
        if not files_only:
            return {"ok": False, "error": f"No files found in {base}."}
        newest = max(files_only, key=os.path.getmtime)
        _spawn(["xdg-open", newest])
        return {"ok": True, "opened": newest}

    if act == "open":
        if not matches:
            return {"ok": False, "error": f"No file or folder matching '{q}' in {base}."}
        matches.sort(key=lambda p: (0 if os.path.basename(p).lower() == q_low else 1, -os.path.getmtime(p)))
        _spawn(["xdg-open", matches[0]])
        return {"ok": True, "opened": matches[0]}

    if act in ("read", "read_file"):
        file_matches = [p for p in matches if os.path.isfile(p)]
        if not file_matches:
            return {"ok": False, "error": f"No file matching '{q}' in {base}."}
        file_matches.sort(key=lambda p: (0 if os.path.basename(p).lower() == q_low else 1, -os.path.getmtime(p)))
        chosen = file_matches[0]
        try:
            with open(chosen, "r", encoding="utf-8", errors="replace") as f:
                txt = f.read(850)
            return {"ok": True, "file": os.path.basename(chosen), "content": txt[:800], "truncated": len(txt) > 800}
        except Exception as exc:
            return {"ok": False, "error": f"Could not read '{os.path.basename(chosen)}': {exc}"}

    return {"ok": False, "error": f"Unknown file_action '{action}'."}


def startup_control(action: str) -> dict:
    act = (action or "status").strip().lower()
    unit = "aurelius-voice.service"
    unit_file = os.path.join(os.path.expanduser("~"), ".config", "systemd", "user", unit)
    autostart_dir = os.path.join(os.path.expanduser("~"), ".config", "autostart")
    desktop_path = os.path.join(autostart_dir, "aurelius.desktop")

    if os.path.exists(unit_file) and shutil.which("systemctl"):
        if act in ("status", "check"):
            r = subprocess.run(["systemctl", "--user", "is-enabled", unit], capture_output=True, text=True, timeout=3)
            enabled = r.returncode == 0 and r.stdout.strip() == "enabled"
            return {"ok": True, "enabled": enabled, "service": unit}
        if act in ("on", "enable", "add"):
            r = subprocess.run(["systemctl", "--user", "enable", unit], capture_output=True, text=True, timeout=4)
            return {"ok": r.returncode == 0, "enabled": r.returncode == 0, "action": "startup_on", "service": unit}
        if act in ("off", "disable", "remove"):
            r = subprocess.run(["systemctl", "--user", "disable", unit], capture_output=True, text=True, timeout=4)
            return {"ok": r.returncode == 0, "enabled": False, "action": "startup_off", "service": unit}
        return {"ok": False, "error": f"Unknown startup action '{action}'."}

    if act in ("status", "check"):
        return {"ok": True, "enabled": os.path.exists(desktop_path), "desktop": desktop_path}
    if act in ("off", "disable", "remove"):
        if os.path.exists(desktop_path):
            os.remove(desktop_path)
            return {"ok": True, "enabled": False, "action": "startup_off"}
        return {"ok": True, "enabled": False, "note": "Aurelius was not in Linux autostart."}
    if act in ("on", "enable", "add"):
        base_dir = os.path.dirname(os.path.abspath(__file__))
        py_bin = os.path.join(base_dir, ".venv", "bin", "python")
        if not os.path.exists(py_bin):
            py_bin = shutil.which("python3") or "python3"
        os.makedirs(autostart_dir, exist_ok=True)
        with open(desktop_path, "w", encoding="utf-8") as f:
            f.write(
                "[Desktop Entry]\nType=Application\nName=Aurelius Voice Assistant\n"
                f"Exec={py_bin} {os.path.join(base_dir, 'aurelius.py')}\n"
                f"Path={base_dir}\nX-GNOME-Autostart-enabled=true\n"
            )
        return {"ok": True, "enabled": True, "action": "startup_on", "desktop": desktop_path}
    return {"ok": False, "error": f"Unknown startup action '{action}'."}


def _localsend_cert_pair() -> tuple[str, str] | None:
    data_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "aurelius_data")
    cert_path = os.path.join(data_dir, "localsend_cert.pem")
    key_path = os.path.join(data_dir, "localsend_key.pem")
    if os.path.exists(cert_path) and os.path.exists(key_path):
        return cert_path, key_path
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import NameOID
        os.makedirs(data_dir, exist_ok=True)
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Aurelius")])
        now = datetime.datetime.now(datetime.timezone.utc)
        cert = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(issuer)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=3650))
            .sign(key, hashes.SHA256())
        )
        with open(key_path, "wb") as f:
            f.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        with open(cert_path, "wb") as f:
            f.write(cert.public_bytes(serialization.Encoding.PEM))
        return cert_path, key_path
    except Exception:
        return None


def _localsend_cert_fingerprints(cert_path: str) -> tuple[str, str]:
    import hashlib
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import serialization
        with open(cert_path, "rb") as f:
            cert_obj = x509.load_pem_x509_certificate(f.read())
        fp_cert = hashlib.sha256(cert_obj.public_bytes(serialization.Encoding.DER)).hexdigest()
        fp_spki = hashlib.sha256(
            cert_obj.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
        ).hexdigest()
        return fp_cert, fp_spki
    except Exception:
        return "", ""


def _localsend_probe_ip(ip: str, timeout: float = 0.35) -> dict | None:
    import socket
    import httpx
    cert_pair = _localsend_cert_pair()
    port = 53317
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            pass
    except OSError:
        return None
    for proto in ("https", "http"):
        try:
            kw: dict = {"timeout": 1.2, "verify": False}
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
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            local_ips.add(info[4][0])
    except Exception:
        pass
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.settimeout(0.4)
        cert_pair = _localsend_cert_pair()
        fp_cert = _localsend_cert_fingerprints(cert_pair[0])[0] if cert_pair else uuid.uuid4().hex[:16]
        payload = json.dumps({
            "alias": "Aurelius", "version": "2.1", "deviceModel": "Linux", "deviceType": "desktop",
            "fingerprint": fp_cert or uuid.uuid4().hex[:16], "port": 53317, "protocol": "https", "download": False, "announce": True,
        }).encode("utf-8")
        if_ips = [ip for ip in local_ips if ip != "127.0.0.1"]
        for if_ip in (if_ips or ["0.0.0.0"]):
            try:
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(if_ip))
                sock.sendto(payload, ("224.0.0.167", 53317))
            except Exception:
                pass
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
    arp_ips: list[str] = []
    try:
        with open("/proc/net/arp", "r", encoding="utf-8") as f:
            for line in f.readlines()[1:]:
                ip = line.split()[0]
                if ip not in local_ips and ip not in found and ip not in arp_ips:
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
    dirs = []
    for loc in ("downloads", "desktop", "pictures", "screenshots", "documents", "videos"):
        d = _resolve_user_folder(loc)
        if d not in dirs and os.path.isdir(d):
            dirs.append(d)
    all_files: list[str] = []
    for d in dirs:
        for name in os.listdir(d):
            if name.startswith("."):
                continue
            p = os.path.join(d, name)
            if os.path.isfile(p):
                all_files.append(p)
    if not all_files:
        return None
    ql = q.lower()
    if "screenshot" in ql:
        ss = [p for p in all_files if p.lower().endswith((".png", ".jpg", ".jpeg")) and ("screenshot" in p.lower() or "screenshots" in p.lower())]
        if ss:
            return max(ss, key=os.path.getmtime)
    if not q or ql in ("latest", "newest", "recent", "last"):
        return max(all_files, key=os.path.getmtime)
    matches = [p for p in all_files if ql in os.path.basename(p).lower()]
    if not matches:
        return None
    matches.sort(key=lambda p: (0 if os.path.basename(p).lower() == ql else 1, -os.path.getmtime(p)))
    return matches[0]


def localsend_send(action: str = "send_file", target_device: str = "", file_query: str = "", text: str = "") -> dict:
    import mimetypes
    import uuid
    import httpx

    act = (action or "send_file").strip().lower()
    devices = _localsend_discover()
    if act in ("list", "list_devices", "discover", "devices"):
        if not devices:
            return {"ok": False, "error": "No nearby LocalSend devices found on Wi-Fi. Make sure LocalSend is open on the target device."}
        return {"ok": True, "devices": [{"alias": d["alias"], "model": d["deviceModel"], "ip": d["ip"]} for d in devices]}
    if not devices:
        return {"ok": False, "error": "No nearby LocalSend devices found on Wi-Fi. Make sure LocalSend is open on the receiving phone/PC on the same network."}
    chosen = None
    td = (target_device or "").strip().lower()
    if td:
        for d in devices:
            if td in d["alias"].lower() or td in d["deviceModel"].lower():
                chosen = d
                break
        if not chosen:
            return {"ok": False, "error": f"Device '{target_device}' not found on LocalSend.", "available_devices": [d["alias"] for d in devices]}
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
        files_meta = {fid: {"id": fid, "fileName": "message.txt", "size": len(data_bytes), "fileType": "text/plain", "preview": msg_text[:200]}}
        payload_name = "clipboard/text"
    else:
        fpath = _resolve_localsend_file(file_query)
        if not fpath:
            return {"ok": False, "error": f"Could not find file '{file_query or 'latest'}' to send."}
        fid = uuid.uuid4().hex[:12]
        mime, _ = mimetypes.guess_type(fpath)
        files_meta = {fid: {"id": fid, "fileName": os.path.basename(fpath), "size": os.path.getsize(fpath), "fileType": mime or "application/octet-stream"}}
        payload_name = os.path.basename(fpath)
    cert_pair = _localsend_cert_pair()
    fp_cert, fp_spki = _localsend_cert_fingerprints(cert_pair[0]) if cert_pair else ("", "")
    base_url = f"{chosen['protocol']}://{chosen['ip']}:{chosen['port']}/api/localsend/v2"
    prep_body = {
        "info": {"alias": "Aurelius", "version": "2.1", "deviceModel": "Linux", "deviceType": "desktop", "fingerprint": fp_cert or uuid.uuid4().hex[:16], "port": 53317, "protocol": "https", "download": False},
        "files": files_meta,
    }
    try:
        ckw: dict = {"verify": False, "timeout": 30.0}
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
