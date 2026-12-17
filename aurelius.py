#!/usr/bin/env python3
"""
Aurelius - Free Hands-Free Gemini Live Voice Assistant (Linux & Windows)
- Low-CPU offline wake word (Silero VAD + Vosk)
- Real-time bidirectional Native Audio via Google Gemini Live API
- Cross-platform desktop, browser, YouTube, media, timer/alarm, voice typing, notes, and system control
"""

import asyncio
import collections
import datetime
import io
import json
import logging
from logging.handlers import RotatingFileHandler
import os
import queue
import re
import signal
import sys
import threading
import time
import urllib.parse
import wave
import xml.etree.ElementTree as ET

import httpx
import numpy as np
import onnxruntime as ort

if sys.platform != "win32" and "ALSA_CONFIG_PATH" not in os.environ and (
    os.path.isfile("/usr/lib/x86_64-linux-gnu/alsa-lib/libasound_module_pcm_pipewire.so")
    or os.path.isfile("/usr/share/alsa/alsa.conf.d/99-pipewire-default.conf")
):
    try:
        _alsa_cfg = os.path.expanduser("~/.cache/aurelius-alsa.conf")
        os.makedirs(os.path.dirname(_alsa_cfg), exist_ok=True)
        with open(_alsa_cfg, "w", encoding="utf-8") as _fh:
            _fh.write('pcm.!default {\n    type pipewire\n    playback_node "-1"\n    capture_node "-1"\n}\nctl.!default {\n    type pipewire\n}\n')
        os.environ["ALSA_CONFIG_PATH"] = _alsa_cfg
    except Exception:
        pass

import sounddevice as sd
import vosk

if sys.platform == "win32":
    import platform_windows as plat
else:
    import platform_linux as plat

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MODELS_DIR = os.path.join(BASE_DIR, "models")
DATA_DIR = os.path.join(BASE_DIR, "aurelius_data")
NOTES_PATH = os.path.join(DATA_DIR, "notes.json")
ALERTS_PATH = os.path.join(DATA_DIR, "alerts.json")
HISTORY_PATH = os.path.join(BASE_DIR, "history.json")
PROJECTS_PATH = os.path.join(BASE_DIR, "projects.json")

os.makedirs(DATA_DIR, exist_ok=True)
_log_handlers: list[logging.Handler] = [
    RotatingFileHandler(os.path.join(DATA_DIR, "aurelius.log"), maxBytes=1_000_000, backupCount=2, encoding="utf-8")
]
if sys.stdout is not None:
    _log_handlers.append(logging.StreamHandler(sys.stdout))
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=_log_handlers,
)

INPUT_RATE = 16000
OUTPUT_RATE = 24000
LIVE_CHUNK = 512  # 32 ms @ 16 kHz (Silero VAD frame size)
MAX_HISTORY_TURNS = 10


def _load_dotenv() -> None:
    env_path = os.path.join(BASE_DIR, ".env")
    if not os.path.exists(env_path):
        return
    with open(env_path, "r", encoding="utf-8") as f:
        for line in f:
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, v = s.split("=", 1)
            k, v = k.strip(), v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v


_load_dotenv()

MODEL_ID = os.environ.get("GEMINI_LIVE_MODEL", "gemini-2.5-flash-native-audio-preview-12-2025")
VOICE_NAME = os.environ.get("VOICE_NAME", "Puck")
INACTIVITY_TIMEOUT_SEC = float(os.environ.get("INACTIVITY_TIMEOUT_SEC", "90"))
DEFAULT_SAVE_SCREENSHOT = os.environ.get("SCREENSHOT_SAVE", "true").lower() in ("1", "true", "yes")

BASE_SYSTEM_PROMPT = (
    f"You are Aurelius, a fast, friendly live voice buddy on the user's {'Windows' if sys.platform == 'win32' else 'Linux'} computer. "
    "LANGUAGE & TONE: Talk naturally like a close friend, matching the user's language (English -> English, Hindi/Hinglish -> everyday Hinglish mix); NEVER speak pure/formal Hindi, and avoid forced slang. Call tools SILENTLY first—NEVER say filler like 'Trying to...' or 'Opening...' before a tool runs—then give ONE brief confirmation (2-6 words) in the user's language ONCE only (never repeat). "
    "HONESTY & TOOL USE: NEVER claim an action succeeded or say 'searching / opened / closed / not open' unless its tool was actually called in this turn and returned ok=true. If a tool returns ok=false, clearly tell the user it did not succeed and state the reason from error. Whenever the user asks to open/close an app, open a website/YouTube, search, play, or control anything, you MUST call the matching tool FIRST before speaking; ALWAYS call window_control(list_open) before claiming what is open; NEVER invent screen items, mouse positions, or window states. "
    "MULTI-COMMAND: Execute ALL commands in the user's request in order before replying. "
    "RULES: close_app to close apps/PWAs/windows (use window_control(close_tab) ONLY for browser tabs, never for Files/desktop apps; never pass 'close'/'band' to open_web; when closing without an app name or if multiple windows match, ask the user which one); open_app reuses an already-open window by default unless new_window=true; refuse any request to delete files for safety reasons; "
    "open_terminal (never pass open_terminal to window_control) reuses an open terminal for 'home'/'current'/'existing' or opens a new one when requested; NEVER call open_terminal/open_app when user refers to focusing an already-open window ('upar lao', 'samne lao', 'switch karo' = window_control(focus)); "
    "window_control(page_back) for plain 'back karo', window_control(split_screen, app_name=LEFT_app, second_app=RIGHT_app) auto-opens both apps (always put left window in app_name and right window in second_app!), window_control(tile_left/tile_right, app_name=...) ALWAYS needs app_name (NEVER call tile_left/tile_right with empty app_name, and NEVER call open_app/open_web before split_screen or tile_left/tile_right), window_control(scroll_down/scroll_up, app_name=...) works in any active or named app (always pass app_name when user names a window like PowerShell/YouTube), window_control(list_open) lists open windows, media_control(backward/forward) ONLY for timed seek ('10s piche'), media_control(previous) for 'pichhla video'; "
    "open_web(site='youtube', query_or_url='home') for YouTube homepage ('home page pe jao/wapas aao'—NEVER pass empty ''), open_web(site='youtube', query_or_url=...) for YouTube search, open_web(site='microsoft_store', query_or_url=...) for searching inside Microsoft Store, open_web(site='<app_name>', query_or_url=...) to search inside any open/installed app (Spotify, Files, VS Code, WhatsApp, etc.), ui_action(action='click', app_name=..., target=...) to click a button/tab/item inside any open app (or action='list_elements' first if unsure), play_youtube for playing a video/creator-latest (when user asks to open YouTube AND play/search a video, call ONLY play_youtube or open_web search—NEVER call open_web(home) before play_youtube); "
    "type_text uses Roman/English letters only (never Devanagari; set press_enter=false by default—ONLY set press_enter=true when user explicitly says 'send', 'run', or 'press enter'; NEVER press enter when pasting/typing plain text or notes); when user asks to paste/write a summary or noticed problems into terminal/editor, summarize concisely in plain English/Roman text and call type_text directly (never refuse); brightness_set and volume_set accept 0 to 100 ('zero'=0, 'full'=100—execute directly without asking); set_timer/set_alarm/set_reminder support Hinglish times; when user says 'alarm band karo' / 'timer band karo' / 'stop alarm', call alarm_control(action='stop') directly FIRST (never call list first when stopping, and never assume no alarm is ringing); end_call only on goodbye ('bye', 'so jao')."
)

YT_HISTORY: list[tuple[str, str]] = []
WAKE_GREETINGS = ("hey", "hi")
WAKE_FOLLOWERS = (
    "aurelius", "aurelio", "aurelia", "cornelius", "delirious",
    "elias", "julius", "or elias", "our elias", "are elias",
    "our alias", "or alias", "are alias",
)
WAKE_PHRASES = tuple(f"{g} {w}" for g in WAKE_GREETINGS for w in WAKE_FOLLOWERS)

ALERTS_LOCK = threading.Lock()
ACTIVE_TIMERS: dict[str, dict] = {}
ALERT_RINGING = threading.Event()
ALERT_RING_LABEL = ["Alert"]
_ALERT_SEQ = 0


class SileroVAD:
    """Single-threaded neural voice activity detector (low CPU)."""

    def __init__(self, model_path: str):
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 1
        opts.inter_op_num_threads = 1
        opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
        opts.add_session_config_entry("session.inter_op.allow_spinning", "0")
        self.session = ort.InferenceSession(model_path, sess_options=opts, providers=["CPUExecutionProvider"])
        self.sr = np.array(INPUT_RATE, dtype=np.int64)
        self._is_v5 = any(i.name == "state" for i in self.session.get_inputs())
        self.reset()

    def reset(self) -> None:
        if self._is_v5:
            self.state = np.zeros((2, 1, 128), dtype=np.float32)
            self._context = np.zeros((1, 64), dtype=np.float32)
        else:
            self.h = np.zeros((2, 1, 64), dtype=np.float32)
            self.c = np.zeros((2, 1, 64), dtype=np.float32)

    def prob(self, pcm_int16: np.ndarray) -> float:
        audio = (pcm_int16.astype(np.float32) / 32768.0).reshape(1, -1)
        if self._is_v5:
            x = np.concatenate([self._context, audio], axis=1)
            out, self.state = self.session.run(
                None, {"input": x, "sr": self.sr, "state": self.state}
            )
            self._context = x[:, -64:]
        else:
            out, self.h, self.c = self.session.run(
                None, {"input": audio, "sr": self.sr, "h": self.h, "c": self.c}
            )
        return float(out[0, 0])


def load_history() -> list[dict[str, str]]:
    try:
        if os.path.exists(HISTORY_PATH):
            with open(HISTORY_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    return data[-MAX_HISTORY_TURNS:]
    except Exception:
        pass
    return []


def save_history(history: list[dict[str, str]]) -> None:
    try:
        with open(HISTORY_PATH, "w", encoding="utf-8") as f:
            json.dump(history[-MAX_HISTORY_TURNS:], f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def build_system_prompt(history: list[dict[str, str]], speaker_mode: bool = False) -> str:
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M (%A)")
    header = f"{BASE_SYSTEM_PROMPT}\nCurrent local time: {now_str}"
    if speaker_mode:
        header += (
            "\nAudio output: Speakers (voice mid-interruption is disabled on speakers). "
            "Never warn during normal chat; ONLY when starting a story or detailed explanation (>3 sentences), "
            "first tell the user naturally in 1 short line that mid-way interruption is only possible on headphones/earphones."
        )
    if not history:
        return header
    lines = [
        header,
        "\nRecent conversation context (past memory ONLY—for current apps, windows, Bluetooth, alarms, or files ALWAYS call live tools and trust live tool output over this history):",
    ]
    for item in history[-6:]:
        role = "User" if item.get("role") == "user" else "Aurelius"
        txt = (item.get("text") or "").strip()
        if txt:
            lines.append(f"- {role}: {txt}")
    return "\n".join(lines)


_CHIME_WAV_KEEPALIVE = [b""]


def _find_duplicate_split(cur_text: str, tool_turn: bool = False) -> int | None:
    """Return char index where a repeated or redundant confirmation begins, or None."""
    fixed = re.sub(r"([a-z0-9.!?।])([A-Z])", r"\1 \2", cur_text)
    parts = [p.strip() for p in re.split(r"(?<=[.!?।])\s*", fixed) if p.strip()]
    if len(parts) >= 2:
        prev_sents = parts[:-1]
        tail = parts[-1]
        tail_words = re.findall(r"[^\W_]+", tail.lower())
        if tool_turn and len(tail_words) <= 4 and any(
            w in ("done", "enjoy", "gaya", "diya", "ready", "ok", "okay", "playing", "opened", "closed")
            for w in tail_words
        ):
            idx = fixed.rfind(tail)
            return idx if idx > 0 else len(cur_text) // 2
        if len(tail_words) >= 2:
            for prev in prev_sents:
                prev_words = re.findall(r"[^\W_]+", prev.lower())
                if len(prev_words) < 2:
                    continue
                if tail_words[:2] == prev_words[:2] or (
                    len(tail_words) >= 3 and len(set(tail_words) & set(prev_words)) / len(set(tail_words)) >= 0.60
                ):
                    idx = fixed.rfind(tail)
                    return idx if idx > 0 else len(cur_text) // 2

    # Catch unpunctuated repeats like "Dhruv Rathee ka ... play ho gayaDhruv Rathee ka ..."
    word_matches = list(re.finditer(r"[^\W_]+", fixed))
    if len(word_matches) >= 4:
        words = [m.group(0).lower() for m in word_matches]
        plen = 3 if len(words) >= 6 else 2
        prefix = words[:plen]
        for i in range(plen, len(words) - plen + 1):
            if words[i : i + plen] == prefix:
                return min(len(cur_text), word_matches[i].start())
    return None


def _is_duplicate_reply(cur_text: str) -> bool:
    return _find_duplicate_split(cur_text) is not None


def play_chime(
    freq_start: float = 520.0,
    freq_end: float = 780.0,
    duration: float = 0.20,
    blocking: bool = True,
    volume: float = 0.35,
) -> None:
    try:
        gain = max(0.0, min(1.0, float(volume)))
        note_dur = max(0.02, float(duration) / 2.0)
        rate = 44100 if sys.platform == "win32" else OUTPUT_RATE

        def _make_note(freq: float) -> np.ndarray:
            n = max(1, int(rate * note_dur))
            t = np.linspace(0.0, note_dur, n, endpoint=False)
            wave_arr = np.sin(2 * np.pi * freq * t)
            env = np.linspace(1.0, 0.35, n)
            fade_in = min(n // 4, int(rate * 0.008))
            fade_out = min(n // 3, int(rate * 0.015))
            if fade_in > 0:
                env[:fade_in] *= np.linspace(0.0, 1.0, fade_in)
            if fade_out > 0:
                env[-fade_out:] *= np.linspace(1.0, 0.0, fade_out)
            return wave_arr * env

        pad = np.zeros(int(rate * 0.04), dtype=np.float32)
        tone = np.clip(
            np.concatenate([pad, (_make_note(freq_start) * gain).astype(np.float32), (_make_note(freq_end) * gain).astype(np.float32), pad]),
            -1.0,
            1.0,
        )
        if sys.platform == "win32":
            import winsound
            pcm = (tone * 32767.0).astype(np.int16)
            buf = io.BytesIO()
            with wave.open(buf, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(rate)
                wf.writeframes(pcm.tobytes())
            wav_bytes = buf.getvalue()
            _CHIME_WAV_KEEPALIVE[0] = wav_bytes
            flags = winsound.SND_MEMORY | (0 if blocking else winsound.SND_ASYNC)
            winsound.PlaySound(wav_bytes, flags)
            return
        sd.play(tone, samplerate=rate, blocking=blocking)
    except Exception as exc:
        logging.warning("Chime playback failed: %s", exc)


def _fetch_channel_latest_rss(query: str, headers: dict[str, str]) -> list[tuple[str, str]]:
    try:
        ch_url = f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(query)}&sp=EgIQAg%253D%253D"
        r = httpx.get(ch_url, follow_redirects=True, timeout=5.0, headers=headers)
        m = re.search(r'"channelId":"(UC[a-zA-Z0-9_-]{22})"', r.text)
        if not m:
            return []
        rss = httpx.get(f"https://www.youtube.com/feeds/videos.xml?channel_id={m.group(1)}", timeout=5.0)
        root = ET.fromstring(rss.text)
        ns = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}
        out: list[tuple[str, str]] = []
        for entry in root.findall("a:entry", ns)[:10]:
            vid_el = entry.find("yt:videoId", ns)
            title_el = entry.find("a:title", ns)
            if vid_el is not None and title_el is not None and vid_el.text and title_el.text:
                out.append((vid_el.text.strip(), title_el.text.strip()))
        return out
    except Exception:
        return []


def fetch_yt_results(query: str, latest: bool = False) -> list[tuple[str, str]]:
    headers = {
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36",
        "Accept-Language": "en-US,en;q=0.9",
        "Cookie": "SOCS=CAI",
    }
    if latest:
        rss = _fetch_channel_latest_rss(query, headers)
        if rss:
            return rss
    url = f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(query)}"
    if latest:
        url += "&sp=CAI%253D"
    resp = httpx.get(url, follow_redirects=True, timeout=6.0, headers=headers)
    data = None
    m = re.search(r'(?:var\s+ytInitialData|window\["ytInitialData"\])\s*=\s*\{', resp.text)
    if m:
        try:
            data, _ = json.JSONDecoder().raw_decode(resp.text, m.end() - 1)
        except Exception:
            data = None
    if not isinstance(data, dict):
        logging.warning("YouTube ytInitialData parse failed for query=%r (len=%d)", query, len(resp.text))
        return []
    results: list[tuple[str, str]] = []
    seen: set[str] = set()

    def walk(obj):
        if len(results) >= 10:
            return
        if isinstance(obj, dict):
            for key in ("videoRenderer", "compactVideoRenderer", "gridVideoRenderer"):
                if key in obj:
                    vr = obj[key]
                    vid = vr.get("videoId")
                    title = "".join(r.get("text", "") for r in vr.get("title", {}).get("runs", [])).strip() or vr.get("title", {}).get("simpleText", "").strip()
                    if vid and title and vid not in seen:
                        seen.add(vid)
                        results.append((vid, title))
                    return
            if "lockupViewModel" in obj:
                lv = obj["lockupViewModel"]
                vid = lv.get("contentId")
                title = (
                    lv.get("metadata", {})
                    .get("lockupMetadataViewModel", {})
                    .get("title", {})
                    .get("content", "")
                    .strip()
                )
                if vid and title and len(vid) == 11 and vid not in seen:
                    seen.add(vid)
                    results.append((vid, title))
                return
            for v in obj.values():
                walk(v)
        elif isinstance(obj, list):
            for x in obj:
                walk(x)

    walk(data)
    return results


def _load_projects() -> list[dict]:
    try:
        if os.path.exists(PROJECTS_PATH):
            with open(PROJECTS_PATH, "r", encoding="utf-8") as f:
                return json.load(f).get("projects", [])
    except Exception:
        pass
    return []


def _health_monitor_loop(stop_flag: list[bool]) -> None:
    last_warn = {"temp": 0.0, "ram": 0.0}
    while not stop_flag[0]:
        for _ in range(30):
            if stop_flag[0]:
                return
            time.sleep(2.0)
        try:
            h = plat.get_system_health()
            now = time.monotonic()
            temp_c = h.get("temp_c")
            ram_pct = h.get("ram_percent", 0.0)
            if temp_c is not None and temp_c >= 85.0 and (now - last_warn["temp"]) >= 600.0:
                last_warn["temp"] = now
                msg = f"Laptop temperature {int(round(temp_c))} degree Celsius pahunch gaya hai, thoda check kar lo."
                logging.warning("HEALTH ALERT: %s", msg)
                plat.notify("High Temperature Alert", msg)
                threading.Thread(target=_speak_reminder, args=(msg,), daemon=True).start()
            elif ram_pct >= 90.0 and (now - last_warn["ram"]) >= 600.0:
                last_warn["ram"] = now
                app = h.get("top_ram_app", "background app")
                msg = f"RAM {int(round(ram_pct))} percent full ho gaya hai, {app} sabse zyada memory use kar raha hai."
                logging.warning("HEALTH ALERT: %s", msg)
                plat.notify("High RAM Alert", msg)
                threading.Thread(target=_speak_reminder, args=(msg,), daemon=True).start()
        except Exception:
            pass


def _alarm_ring_loop() -> None:
    deadline = time.monotonic() + 60.0
    while ALERT_RINGING.is_set() and time.monotonic() < deadline:
        play_chime(880.0, 1175.0, duration=0.22, blocking=True)
        for _ in range(7):
            if not ALERT_RINGING.is_set():
                return
            time.sleep(0.1)
    ALERT_RINGING.clear()


def _save_alerts_locked() -> None:
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        data = [
            {"id": v["id"], "type": v["type"], "label": v["label"], "trigger_at": v["trigger_at"]}
            for v in ACTIVE_TIMERS.values()
        ]
        with open(ALERTS_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as exc:
        logging.debug("Could not save alerts: %s", exc)


def _speak_reminder(message: str) -> None:
    play_chime(587.0, 880.0, duration=0.18, blocking=True, volume=0.30)
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return

    async def _tts() -> bytes:
        from google import genai
        from google.genai import types
        client = genai.Client(api_key=api_key, http_options={"api_version": "v1alpha"})
        cfg = types.LiveConnectConfig(
            response_modalities=["AUDIO"],
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=VOICE_NAME))
            ),
            thinking_config=types.ThinkingConfig(thinking_budget=0),
        )
        pcm_parts: list[bytes] = []
        async with client.aio.live.connect(model=MODEL_ID, config=cfg) as s:
            prompt = f"Speak this scheduled reminder warmly in everyday Hinglish in 1 short sentence: {message}"
            await s.send_client_content(
                turns=types.Content(role="user", parts=[types.Part.from_text(text=prompt)]),
                turn_complete=True,
            )
            async for resp in s.receive():
                sc = getattr(resp, "server_content", None)
                if not sc:
                    continue
                mt = getattr(sc, "model_turn", None)
                if mt and getattr(mt, "parts", None):
                    for p in mt.parts:
                        inline = getattr(p, "inline_data", None)
                        if inline and getattr(inline, "data", None):
                            pcm_parts.append(inline.data)
                if getattr(sc, "turn_complete", False):
                    break
        return b"".join(pcm_parts)

    try:
        audio_bytes = asyncio.run(asyncio.wait_for(_tts(), timeout=12.0))
        if audio_bytes:
            arr = np.frombuffer(audio_bytes, dtype=np.int16)
            sd.play(arr, samplerate=OUTPUT_RATE, blocking=True)
    except Exception as exc:
        logging.debug("Spoken reminder fallback to chime/notification: %s", exc)


def _trigger_alert(alert_id: str, label: str, alert_type: str = "timer") -> None:
    with ALERTS_LOCK:
        ACTIVE_TIMERS.pop(alert_id, None)
        _save_alerts_locked()
    ALERT_RING_LABEL[0] = label
    logging.info("%s TRIGGERED: %s", alert_type.upper(), label)
    plat.notify("Aurelius Reminder" if alert_type == "reminder" else "Aurelius Alert", label)
    if alert_type == "reminder":
        threading.Thread(target=_speak_reminder, args=(label,), daemon=True).start()
        return
    if not ALERT_RINGING.is_set():
        ALERT_RINGING.set()
        threading.Thread(target=_alarm_ring_loop, daemon=True).start()


def _schedule_alert(aid: str, alert_type: str, label: str, trigger_ts: float, save: bool = True) -> None:
    delay = max(0.5, trigger_ts - time.time())
    with ALERTS_LOCK:
        t = threading.Timer(delay, _trigger_alert, args=(aid, label, alert_type))
        t.daemon = True
        ACTIVE_TIMERS[aid] = {"id": aid, "type": alert_type, "label": label, "trigger_at": trigger_ts, "timer": t}
        t.start()
        if save:
            _save_alerts_locked()


def load_saved_alerts() -> None:
    global _ALERT_SEQ
    if not os.path.exists(ALERTS_PATH):
        return
    try:
        with open(ALERTS_PATH, "r", encoding="utf-8") as f:
            items = json.load(f)
        if not isinstance(items, list):
            return
    except Exception:
        return
    now = time.time()
    restored = 0
    for item in items:
        aid = str(item.get("id", ""))
        atype = str(item.get("type", "timer"))
        label = str(item.get("label", "Alert"))
        ts = float(item.get("trigger_at", 0) or 0)
        m = re.search(r"(\d+)$", aid)
        if m:
            _ALERT_SEQ = max(_ALERT_SEQ, int(m.group(1)))
        if ts > now + 1.0:
            _schedule_alert(aid, atype, label, ts, save=False)
            restored += 1
        elif atype == "reminder" and (now - ts) <= 3600:
            plat.notify("Missed Reminder", label)
    with ALERTS_LOCK:
        _save_alerts_locked()
    if restored:
        logging.info("Restored %d pending alert(s) from disk.", restored)


def set_timer(seconds: int, label: str = "Timer") -> dict:
    global _ALERT_SEQ
    sec = int(seconds)
    if sec < 1 or sec > 86400:
        return {"ok": False, "error": "Timer duration must be between 1 second and 24 hours."}
    clean_label = (label or "Timer").strip() or "Timer"
    with ALERTS_LOCK:
        _ALERT_SEQ += 1
        aid = f"timer_{_ALERT_SEQ}"
    _schedule_alert(aid, "timer", clean_label, time.time() + sec)
    return {"ok": True, "id": aid, "seconds": sec, "label": clean_label}


def set_alarm(time_hhmm: str, label: str = "Alarm") -> dict:
    global _ALERT_SEQ
    m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*$", str(time_hhmm or ""))
    if not m:
        return {"ok": False, "error": "Provide alarm time in 24-hour HH:MM format."}
    hh, mm = int(m.group(1)), int(m.group(2))
    if hh > 23 or mm > 59:
        return {"ok": False, "error": "Invalid hour or minute for alarm."}
    now = datetime.datetime.now()
    target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if target <= now:
        target += datetime.timedelta(days=1)
    clean_label = (label or f"Alarm {hh:02d}:{mm:02d}").strip()
    with ALERTS_LOCK:
        _ALERT_SEQ += 1
        aid = f"alarm_{_ALERT_SEQ}"
    _schedule_alert(aid, "alarm", clean_label, target.timestamp())
    return {"ok": True, "id": aid, "time": f"{hh:02d}:{mm:02d}", "label": clean_label}


def set_reminder(datetime_str: str, message: str) -> dict:
    global _ALERT_SEQ
    msg = (message or "").strip()
    if not msg:
        return {"ok": False, "error": "Reminder message is empty."}
    raw = str(datetime_str or "").strip()
    now = datetime.datetime.now()
    target = None
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            target = datetime.datetime.strptime(raw, fmt)
            break
        except ValueError:
            pass
    if target is None:
        m = re.match(r"^(\d{1,2}):(\d{2})$", raw)
        if m:
            hh, mm = int(m.group(1)), int(m.group(2))
            if hh <= 23 and mm <= 59:
                target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
                if target <= now:
                    target += datetime.timedelta(days=1)
    if target is None:
        return {"ok": False, "error": "Provide datetime_str as 'YYYY-MM-DD HH:MM' or 'HH:MM'."}
    delay = (target - now).total_seconds()
    if delay <= 0 or delay > 365 * 86400:
        return {"ok": False, "error": "Reminder time must be in the future (within 1 year)."}
    with ALERTS_LOCK:
        _ALERT_SEQ += 1
        aid = f"rem_{_ALERT_SEQ}"
    _schedule_alert(aid, "reminder", msg, target.timestamp())
    return {"ok": True, "id": aid, "scheduled_for": target.strftime("%Y-%m-%d %H:%M"), "message": msg}


def alarm_control(action: str, snooze_minutes: int = 5) -> dict:
    act = (action or "").strip().lower()
    if act == "stop":
        was_ringing = ALERT_RINGING.is_set()
        ALERT_RINGING.clear()
        if was_ringing:
            return {"ok": True, "action": "stopped_ringing", "label": ALERT_RING_LABEL[0]}
        with ALERTS_LOCK:
            count = len(ACTIVE_TIMERS)
            for item in ACTIVE_TIMERS.values():
                item["timer"].cancel()
            ACTIVE_TIMERS.clear()
            _save_alerts_locked()
        return {"ok": True, "action": "cancelled_all", "cancelled": count}
    if act == "snooze":
        mins = max(1, min(60, int(snooze_minutes or 5)))
        ALERT_RINGING.clear()
        return set_timer(mins * 60, label=f"{ALERT_RING_LABEL[0]} (Snoozed)")
    if act == "cancel":
        was_ringing = ALERT_RINGING.is_set()
        ALERT_RINGING.clear()
        with ALERTS_LOCK:
            count = len(ACTIVE_TIMERS)
            for item in ACTIVE_TIMERS.values():
                item["timer"].cancel()
            ACTIVE_TIMERS.clear()
            _save_alerts_locked()
        res = {"ok": True, "action": "stopped_ringing" if was_ringing and count == 0 else "cancelled_all", "cancelled": count}
        if was_ringing:
            res["stopped_ringing"] = True
            res["label"] = ALERT_RING_LABEL[0]
        return res
    if act == "list":
        with ALERTS_LOCK:
            items = [
                {"id": v["id"], "type": v["type"], "label": v["label"], "remaining_sec": max(0, int(v["trigger_at"] - time.time()))}
                for v in ACTIVE_TIMERS.values()
            ]
        ringing = ALERT_RINGING.is_set()
        res = {"ok": True, "ringing": ringing, "active": items}
        if ringing:
            res["ringing_label"] = ALERT_RING_LABEL[0]
            res["status"] = f"RINGING_NOW: '{ALERT_RING_LABEL[0]}' is currently ringing; call alarm_control(action='stop') to stop it."
        return res
    return {"ok": False, "error": f"Unknown alarm action '{act}'"}


def open_copied_link() -> dict:
    clip = plat.get_clipboard_text().strip()
    m = re.search(r"https?://[^\s<>\"']+", clip)
    if not m:
        return {"ok": False, "error": "No valid http or https link found in clipboard."}
    url = m.group(0).rstrip(".,);]")
    res = plat.open_url(url, new_tab=True)
    if res.get("ok"):
        res["opened_url"] = url
    return res


def _load_notes() -> list[dict]:
    try:
        if os.path.exists(NOTES_PATH):
            with open(NOTES_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    return data
    except Exception:
        pass
    return []


def _save_notes(notes: list[dict]) -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(NOTES_PATH, "w", encoding="utf-8") as f:
        json.dump(notes, f, ensure_ascii=False, indent=2)


def notes_memory(action: str, content: str = "", query: str = "") -> dict:
    act = (action or "").strip().lower()
    notes = _load_notes()
    if act == "save":
        txt = (content or "").strip()
        if not txt:
            return {"ok": False, "error": "Note content is empty."}
        entry = {"id": int(time.time() * 1000), "timestamp": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), "text": txt}
        notes.append(entry)
        _save_notes(notes)
        return {"ok": True, "saved": entry}
    if act == "list":
        return {"ok": True, "count": len(notes), "notes": notes[-10:]}
    if act == "search":
        q = (query or content or "").strip().lower()
        if not q:
            return {"ok": True, "count": len(notes), "notes": notes[-10:]}
        matches = [n for n in notes if q in str(n.get("text", "")).lower()]
        return {"ok": True, "count": len(matches), "notes": matches[-10:]}
    if act in ("delete", "clear"):
        q = (query or content or "").strip().lower()
        if act == "clear" or q == "all":
            _save_notes([])
            return {"ok": True, "cleared": len(notes)}
        kept = [n for n in notes if q not in str(n.get("text", "")).lower()]
        removed = len(notes) - len(kept)
        _save_notes(kept)
        return {"ok": True, "removed": removed}
    return {"ok": False, "error": f"Unknown notes action '{act}'"}


def execute_tool(name: str, args: dict) -> dict:
    try:
        if name == "open_app":
            new_win = bool(args.get("new_window", False))
            try:
                return plat.open_app(str(args.get("app_name", "")), new_window=new_win)
            except TypeError:
                return plat.open_app(str(args.get("app_name", "")))
        if name == "close_app":
            return plat.close_app(str(args.get("app_name", "")))
        if name == "open_terminal":
            target = str(args.get("target", "home")).strip()
            projects = _load_projects()
            return plat.open_terminal(target, projects)
        if name == "open_web":
            q = str(args.get("query_or_url", "")).strip()
            site = str(args.get("site", "google")).strip().lower()
            new_tab = bool(args.get("new_tab", False))
            if site in ("chrome", "browser", "edge"):
                site = "google"
            if site == "youtube" and not q.startswith(("http://", "https://")):
                return plat.search_youtube(q)
            if site in ("microsoft_store", "store", "ms_store", "microsoft store") and hasattr(plat, "search_microsoft_store"):
                return plat.search_microsoft_store(q)
            if site not in ("google", "", "flipkart", "amazon", "github") and not q.startswith(("http://", "https://")) and hasattr(plat, "search_in_app"):
                return plat.search_in_app(site, q)
            pwa_hosts = {
                "gemini": "gemini", "googlegemini": "gemini", "gemini.google.com": "gemini",
                "chatgpt": "chatgpt", "chatgpt.com": "chatgpt", "chat.openai.com": "chatgpt",
                "whatsapp": "whatsapp", "web.whatsapp.com": "whatsapp",
                "youtube": "youtube", "youtube.com": "youtube", "www.youtube.com": "youtube",
                "instagram": "instagram", "instagram.com": "instagram", "www.instagram.com": "instagram",
                "github": "github", "github.com": "github",
                "gmail": "gmail", "mail.google.com": "gmail",
                "drive": "drive", "googledrive": "drive", "drive.google.com": "drive",
            }
            q_clean = re.sub(r"^https?://", "", q.lower()).strip("/")
            q_compact = re.sub(r"[\s_-]+", "", q_clean)
            matched_pwa = pwa_hosts.get(q_clean) or pwa_hosts.get(q_compact)
            if matched_pwa and site in ("google", "", matched_pwa):
                res = plat.open_app(matched_pwa)
                if res.get("ok"):
                    return res
            site_search = {
                "flipkart": f"https://www.flipkart.com/search?q={urllib.parse.quote_plus(q)}",
                "amazon": f"https://www.amazon.in/s?k={urllib.parse.quote_plus(q)}",
                "github": f"https://github.com/search?q={urllib.parse.quote_plus(q)}",
            }
            if site in site_search and not q.startswith(("http://", "https://")):
                url = site_search[site]
            elif q.startswith(("http://", "https://")):
                url = q
            elif "." in q and " " not in q:
                url = f"https://{q}"
            else:
                url = f"https://www.google.com/search?q={urllib.parse.quote_plus(q)}"
            return plat.open_url(url, new_tab=new_tab)
        if name == "play_youtube":
            query = str(args.get("query", "")).strip()
            latest = bool(args.get("latest", False))
            if not query:
                return {"ok": False, "error": "Provide a video topic, name, or creator to play."}
            results = fetch_yt_results(query, latest=latest)
            if not results:
                return {"ok": False, "error": "No matching YouTube video found."}
            vid, vtitle = results[0]
            res = plat.play_youtube_video(vid)
            if res.get("ok"):
                res["playing"] = vtitle
                if not YT_HISTORY or YT_HISTORY[-1][0] != vid:
                    YT_HISTORY.append((vid, vtitle))
                    if len(YT_HISTORY) > 20:
                        YT_HISTORY.pop(0)
            return res
        if name == "media_control":
            return plat.media_control(
                str(args.get("action", "")),
                seconds=args.get("seconds"),
                percent=args.get("percent"),
                yt_history=YT_HISTORY,
            )
        if name == "window_control":
            return plat.window_control(
                str(args.get("action", "")),
                app_name=str(args.get("app_name", "")),
                second_app=str(args.get("second_app", "")),
                steps=args.get("steps"),
                yt_history=YT_HISTORY,
            )
        if name == "ui_action":
            if hasattr(plat, "ui_action"):
                return plat.ui_action(
                    str(args.get("action", "click")),
                    str(args.get("app_name", "")),
                    str(args.get("target", "")),
                )
            return {"ok": False, "error": "UI element automation is currently supported on Windows only."}
        if name == "bluetooth_control":
            return plat.bluetooth_control(str(args.get("action", "connect")), str(args.get("device", "")))
        if name == "project_task":
            return plat.project_task(str(args.get("task", "")), str(args.get("target", "home")), _load_projects())
        if name == "system_control":
            save_shot = bool(args.get("save_to_disk", DEFAULT_SAVE_SCREENSHOT))
            return plat.system_control(
                str(args.get("action", "")),
                value=args.get("value"),
                mode=str(args.get("mode", "")),
                save_to_disk=save_shot,
            )
        if name == "set_timer":
            return set_timer(int(args.get("seconds", 0) or 0), str(args.get("label", "Timer")))
        if name == "set_alarm":
            return set_alarm(str(args.get("time_hhmm", "")), str(args.get("label", "Alarm")))
        if name == "alarm_control":
            return alarm_control(str(args.get("action", "stop")), int(args.get("snooze_minutes", 5) or 5))
        if name == "set_reminder":
            return set_reminder(str(args.get("datetime_str", "")), str(args.get("message", "")))
        if name == "type_text":
            return plat.paste_text(str(args.get("text", "")), bool(args.get("press_enter", False)))
        if name == "open_copied_link":
            return open_copied_link()
        if name == "read_clipboard":
            txt = (plat.get_clipboard_text() or "").strip() if hasattr(plat, "get_clipboard_text") else ""
            if not txt:
                return {"ok": False, "error": "Clipboard is empty."}
            clipped = txt[:600] + ("..." if len(txt) > 600 else "")
            return {"ok": True, "text": clipped, "truncated": len(txt) > 600}
        if name == "file_action":
            if hasattr(plat, "file_action"):
                return plat.file_action(
                    str(args.get("action", "")),
                    str(args.get("target", "")),
                    str(args.get("location", "downloads")),
                    str(args.get("content", "")),
                )
            return {"ok": False, "error": "File quick-actions are currently supported on Windows only."}
        if name == "localsend_send":
            if hasattr(plat, "localsend_send"):
                return plat.localsend_send(
                    action=str(args.get("action", "send_file")),
                    target_device=str(args.get("target_device", "")),
                    file_query=str(args.get("file_query", "")),
                    text=str(args.get("text", "")),
                )
            return {"ok": False, "error": "LocalSend LAN transfer is currently supported on Windows only."}
        if name == "notes_memory":
            return notes_memory(str(args.get("action", "list")), str(args.get("content", "")), str(args.get("query", "")))
    except Exception as exc:
        logging.warning("Tool %s error: %s", name, exc)
        return {"ok": False, "error": str(exc)}
    return {"ok": False, "error": f"Unknown tool '{name}'"}


def _contains_wake_word(json_str: str, min_conf: float = 0.36) -> bool:
    try:
        data = json.loads(json_str)
        txt = " ".join((data.get("text") or "").lower().split())
        if not any(p in txt for p in WAKE_PHRASES):
            return False
        words = data.get("result")
        if isinstance(words, list) and words:
            for i, w in enumerate(words):
                if w.get("word", "").lower() in WAKE_GREETINGS and float(w.get("conf", 1.0)) >= 0.42:
                    tail = words[i + 1 : i + 5]
                    tail_txt = " ".join(t.get("word", "").lower() for t in tail)
                    if any(tail_txt.startswith(f) for f in WAKE_FOLLOWERS):
                        matched_len = next(len(f.split()) for f in WAKE_FOLLOWERS if tail_txt.startswith(f))
                        confs = [float(t.get("conf", 1.0)) for t in tail[:matched_len]]
                        if confs and (sum(confs) / len(confs)) >= min_conf:
                            return True
            return False
        return True
    except Exception:
        return False


def _contains_partial_wake_word(json_str: str) -> bool:
    try:
        part = " ".join((json.loads(json_str).get("partial") or "").lower().split())
        if not part:
            return False
        return any(part == p or part.endswith(" " + p) for p in WAKE_PHRASES)
    except Exception:
        return False


def wait_for_wake_word(vad: SileroVAD, vosk_rec, stop_flag: list[bool]) -> bool:
    audio_q: queue.Queue[np.ndarray] = queue.Queue(maxsize=32)

    def callback(indata, frames, time_info, status):
        try:
            audio_q.put_nowait(indata[:, 0].copy())
        except queue.Full:
            pass

    vad.reset()
    vosk_rec.Reset()
    speech_active = False
    hangover = 0
    pre_roll: collections.deque[bytes] = collections.deque(maxlen=8)

    logging.info("Listening offline (low-CPU) for wake word 'Hey Aurelius'...")
    with sd.InputStream(samplerate=INPUT_RATE, channels=1, dtype="int16", blocksize=1024, callback=callback):
        while not stop_flag[0]:
            try:
                pcm = audio_q.get(timeout=0.3)
            except queue.Empty:
                continue
            p1 = vad.prob(pcm[:LIVE_CHUNK])
            p2 = vad.prob(pcm[LIVE_CHUNK:])
            raw = pcm.tobytes()

            if max(p1, p2) >= 0.26:
                if not speech_active:
                    speech_active = True
                    for prev in pre_roll:
                        vosk_rec.AcceptWaveform(prev)
                    pre_roll.clear()
                hangover = 5
                if vosk_rec.AcceptWaveform(raw):
                    if _contains_wake_word(vosk_rec.Result()):
                        logging.info("Wake word 'Hey Aurelius' detected!")
                        return True
            elif speech_active:
                hangover -= 1
                if vosk_rec.AcceptWaveform(raw):
                    if _contains_wake_word(vosk_rec.Result()):
                        logging.info("Wake word 'Hey Aurelius' detected!")
                        return True
                if hangover <= 0:
                    if _contains_wake_word(vosk_rec.FinalResult()):
                        logging.info("Wake word 'Hey Aurelius' detected!")
                        return True
                    speech_active = False
                    vosk_rec.Reset()
            else:
                pre_roll.append(raw)
    return False


async def run_live_session(api_key: str, vad: SileroVAD, stop_flag: list[bool]) -> None:
    from google import genai
    from google.genai import types

    history = load_history()
    system_prompt = build_system_prompt(history, speaker_mode=not plat.is_headphone_output())

    tools = types.Tool(
        function_declarations=[
            types.FunctionDeclaration(name="end_call", description="End voice call after YouTube playback or goodbye."),
            types.FunctionDeclaration(
                name="open_app",
                description="Open or focus an app/PWA (reuses existing window by default unless new_window=true).",
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={
                        "app_name": types.Schema(type=types.Type.STRING),
                        "new_window": types.Schema(type=types.Type.BOOLEAN),
                    },
                    required=["app_name"],
                ),
            ),
            types.FunctionDeclaration(
                name="close_app",
                description="Close an open app, PWA, or specific window (ask if multiple windows match or no app name given with 2+ open).",
                parameters=types.Schema(type=types.Type.OBJECT, properties={"app_name": types.Schema(type=types.Type.STRING)}, required=["app_name"]),
            ),
            types.FunctionDeclaration(
                name="open_terminal",
                description="Focus existing terminal for 'home'/'current'/'existing', or open a NEW terminal window in home/project folder.",
                parameters=types.Schema(type=types.Type.OBJECT, properties={"target": types.Schema(type=types.Type.STRING)}, required=["target"]),
            ),
            types.FunctionDeclaration(
                name="open_web",
                description="Search inside YouTube (site='youtube'), Microsoft Store (site='microsoft_store'), any local app like Spotify/Files/VS Code/WhatsApp (site='<app_name>'), go to YouTube homepage (site='youtube', query_or_url='home' — NEVER leave query_or_url empty when user asks for homepage), or open URL/search google/flipkart/amazon/github in single tab.",
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={
                        "query_or_url": types.Schema(type=types.Type.STRING),
                        "site": types.Schema(type=types.Type.STRING),
                        "new_tab": types.Schema(type=types.Type.BOOLEAN),
                    },
                    required=["query_or_url"],
                ),
            ),
            types.FunctionDeclaration(
                name="ui_action",
                description="Inspect or click a button, tab, menu, or list item inside any open app: action='list_elements' (lists clickable items) or action='click' (pass target element text, e.g. 'Install', 'Get', 'Send', 'Settings').",
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={
                        "action": types.Schema(type=types.Type.STRING),
                        "app_name": types.Schema(type=types.Type.STRING),
                        "target": types.Schema(type=types.Type.STRING),
                    },
                    required=["action"],
                ),
            ),
            types.FunctionDeclaration(
                name="play_youtube",
                description="Play a YouTube video by topic, song/video name, or latest=true from a creator (NOT for searching—use open_web site='youtube' for searches).",
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={
                        "query": types.Schema(type=types.Type.STRING),
                        "latest": types.Schema(type=types.Type.BOOLEAN),
                    },
                    required=["query"],
                ),
            ),
            types.FunctionDeclaration(
                name="media_control",
                description="Video/media across YouTube/Chrome/Firefox/VLC/Celluloid/MPV: play_pause, next, previous, forward (seconds), backward (seconds), jump_start, jump_end, jump_percent (percent), fullscreen, theater (cinema mode), mute_tab, volume_up, volume_down.",
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={
                        "action": types.Schema(type=types.Type.STRING),
                        "seconds": types.Schema(type=types.Type.INTEGER),
                        "percent": types.Schema(type=types.Type.INTEGER),
                    },
                    required=["action"],
                ),
            ),
            types.FunctionDeclaration(
                name="window_control",
                description="Window/browser: list_open (list currently open windows/apps), split_screen (app_name=LEFT_window, second_app=RIGHT_window), tile_left (pass app_name), tile_right (pass app_name), focus, minimize, maximize, next_workspace, prev_workspace, page_back, page_forward, refresh, close_tab, scroll_down (pass app_name if user names a window, steps: 1=small, 3-5=large), scroll_up (pass app_name if user names a window, steps: 1=small, 3-5=large), scroll_top, scroll_bottom.",
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={
                        "action": types.Schema(type=types.Type.STRING),
                        "app_name": types.Schema(type=types.Type.STRING),
                        "second_app": types.Schema(type=types.Type.STRING),
                        "steps": types.Schema(type=types.Type.INTEGER),
                    },
                    required=["action"],
                ),
            ),
            types.FunctionDeclaration(
                name="project_task",
                description="Project task: open_vscode (target project folder in VS Code), git_status (target).",
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={
                        "task": types.Schema(type=types.Type.STRING),
                        "target": types.Schema(type=types.Type.STRING),
                    },
                    required=["task"],
                ),
            ),
            types.FunctionDeclaration(
                name="bluetooth_control",
                description="Bluetooth: power_on, power_off, list_devices, connect (device), disconnect (device).",
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={"action": types.Schema(type=types.Type.STRING), "device": types.Schema(type=types.Type.STRING)},
                    required=["action"],
                ),
            ),
            types.FunctionDeclaration(
                name="system_control",
                description="System actions: volume_up, volume_down, volume_set, mute (ENTIRE system—only when asked 'system mute', NOT for YouTube), unmute, brightness_up, brightness_down, brightness_set, power_profile (mode), hotspot_on, hotspot_off, screenshot (save_to_disk=true to also save file), startup_on (auto-start Aurelius on login/boot), startup_off, startup_status, screen_off, screen_on, lock_screen, sleep, hibernate, health_status (RAM & temperature).",
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={
                        "action": types.Schema(type=types.Type.STRING),
                        "value": types.Schema(type=types.Type.INTEGER),
                        "mode": types.Schema(type=types.Type.STRING),
                        "save_to_disk": types.Schema(type=types.Type.BOOLEAN),
                    },
                    required=["action"],
                ),
            ),
            types.FunctionDeclaration(
                name="set_timer",
                description="Start a countdown timer in seconds with an optional label.",
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={"seconds": types.Schema(type=types.Type.INTEGER), "label": types.Schema(type=types.Type.STRING)},
                    required=["seconds"],
                ),
            ),
            types.FunctionDeclaration(
                name="set_alarm",
                description="Set a 24-hour HH:MM alarm with an optional label.",
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={"time_hhmm": types.Schema(type=types.Type.STRING), "label": types.Schema(type=types.Type.STRING)},
                    required=["time_hhmm"],
                ),
            ),
            types.FunctionDeclaration(
                name="alarm_control",
                description="Stop (use action='stop' directly whenever user says stop/band alarm or timer—even if ringing), snooze, list, or cancel active alarms, timers, and reminders.",
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={"action": types.Schema(type=types.Type.STRING), "snooze_minutes": types.Schema(type=types.Type.INTEGER)},
                    required=["action"],
                ),
            ),
            types.FunctionDeclaration(
                name="set_reminder",
                description="Schedule a spoken reminder at 'YYYY-MM-DD HH:MM' (or 'HH:MM') that speaks aloud if the laptop is on.",
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={"datetime_str": types.Schema(type=types.Type.STRING), "message": types.Schema(type=types.Type.STRING)},
                    required=["datetime_str", "message"],
                ),
            ),
            types.FunctionDeclaration(
                name="type_text",
                description="Paste/type spoken text in Roman/English letters only (never Devanagari) into the focused window. Keep press_enter=false unless user explicitly says to send, run, or press Enter.",
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={
                        "text": types.Schema(type=types.Type.STRING),
                        "press_enter": types.Schema(type=types.Type.BOOLEAN, description="Set true ONLY if user explicitly says send, run, or press Enter; otherwise false."),
                    },
                    required=["text"],
                ),
            ),
            types.FunctionDeclaration(
                name="open_copied_link",
                description="Read clipboard, validate http/https URL, and open it in the browser.",
            ),
            types.FunctionDeclaration(
                name="read_clipboard",
                description="Read text currently copied in the clipboard (capped at 600 chars) when user asks to read, explain, or translate what they copied.",
            ),
            types.FunctionDeclaration(
                name="file_action",
                description="Local file/folder helper: list, open_latest, search, open, read_file, create_file, create_folder, create_shortcut (never delete files—refuse deletion for safety). location: downloads, desktop, documents, pictures, screenshots, videos, or home.",
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={
                        "action": types.Schema(type=types.Type.STRING),
                        "target": types.Schema(type=types.Type.STRING),
                        "location": types.Schema(type=types.Type.STRING),
                        "content": types.Schema(type=types.Type.STRING),
                    },
                    required=["action"],
                ),
            ),
            types.FunctionDeclaration(
                name="localsend_send",
                description="Send a file or text/clipboard to a nearby phone/PC on the same Wi-Fi using LocalSend: action='list_devices', 'send_file' (pass file_query like 'screenshot', 'latest', or filename, and optional target_device), or 'send_text' (pass text or leave empty to send clipboard).",
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={
                        "action": types.Schema(type=types.Type.STRING),
                        "target_device": types.Schema(type=types.Type.STRING),
                        "file_query": types.Schema(type=types.Type.STRING),
                        "text": types.Schema(type=types.Type.STRING),
                    },
                    required=["action"],
                ),
            ),
            types.FunctionDeclaration(
                name="notes_memory",
                description="Save, list, search, or delete/clear quick notes in local aurelius_data/notes.json.",
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={
                        "action": types.Schema(type=types.Type.STRING),
                        "content": types.Schema(type=types.Type.STRING),
                        "query": types.Schema(type=types.Type.STRING),
                    },
                    required=["action"],
                ),
            ),
        ]
    )

    client = genai.Client(api_key=api_key, http_options={"api_version": "v1alpha"})
    config = types.LiveConnectConfig(
        response_modalities=["AUDIO"],
        speech_config=types.SpeechConfig(voice_config=types.VoiceConfig(prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=VOICE_NAME))),
        system_instruction=types.Content(parts=[types.Part.from_text(text=system_prompt)]),
        thinking_config=types.ThinkingConfig(thinking_budget=0),
        tools=[tools],
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
    )

    vad.reset()

    out_buffer: collections.deque[bytes] = collections.deque()
    in_queue: asyncio.Queue[tuple[bytes, np.ndarray]] = asyncio.Queue(maxsize=120)
    stop_event = asyncio.Event()
    last_activity = [time.monotonic()]
    last_playback_ts = [0.0]
    model_speaking = [False]
    playback_primed = [False]
    loop = asyncio.get_running_loop()

    user_turn_buf: list[str] = []
    model_turn_buf: list[str] = []

    def flush_turn(role: str, buf: list[str]) -> None:
        text = " ".join("".join(buf).split()).strip()
        buf.clear()
        if text and text != "<noise>":
            if role == "assistant":
                split_at = _find_duplicate_split(text)
                if split_at:
                    text = text[:split_at].strip()
            history.append({"role": role, "text": text})
            save_history(history)

    def safe_put(item: tuple[bytes, np.ndarray]) -> None:
        if not stop_event.is_set():
            try:
                in_queue.put_nowait(item)
            except asyncio.QueueFull:
                pass

    def mic_callback(indata, frames, time_info, status):
        pcm = indata[:, 0].copy()
        try:
            loop.call_soon_threadsafe(safe_put, (pcm.tobytes(), pcm))
        except Exception:
            pass

    def spk_callback(outdata, frames, time_info, status):
        needed = frames * 2
        chunk = bytearray()
        if not playback_primed[0] and out_buffer:
            if sum(len(c) for c in out_buffer) >= 1920 or not model_speaking[0]:
                playback_primed[0] = True
        if playback_primed[0] and out_buffer:
            last_playback_ts[0] = time.monotonic()
            while len(chunk) < needed and out_buffer:
                head = out_buffer[0]
                take = min(needed - len(chunk), len(head))
                chunk.extend(head[:take])
                if take < len(head):
                    out_buffer[0] = head[take:]
                else:
                    out_buffer.popleft()
        if not out_buffer and not model_speaking[0]:
            playback_primed[0] = False
        if len(chunk) < needed:
            chunk.extend(b"\x00" * (needed - len(chunk)))
        outdata[:] = np.frombuffer(bytes(chunk), dtype=np.int16).reshape(-1, 1)

    ducked_state: dict = {}
    logging.info("Connecting to Gemini Live (%s)...", MODEL_ID)
    try:
        if not plat.is_headphone_output():
            plat.duck_other_streams(ducked_state)
        play_chime(520.0, 780.0, duration=0.20, blocking=True, volume=0.35)
        last_activity[0] = time.monotonic()
        with (
            sd.InputStream(samplerate=INPUT_RATE, channels=1, dtype="int16", blocksize=LIVE_CHUNK, callback=mic_callback),
            sd.OutputStream(samplerate=OUTPUT_RATE, channels=1, dtype="int16", blocksize=LIVE_CHUNK, callback=spk_callback),
        ):
            for attempt in range(2):
                stop_event.clear()
                reconnect = [False]
                out_buffer.clear()
                model_speaking[0] = False
                playback_primed[0] = False
                while not in_queue.empty():
                    try:
                        in_queue.get_nowait()
                    except asyncio.QueueEmpty:
                        break
                config = types.LiveConnectConfig(
                    response_modalities=["AUDIO"],
                    speech_config=types.SpeechConfig(voice_config=types.VoiceConfig(prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=VOICE_NAME))),
                    system_instruction=types.Content(parts=[types.Part.from_text(text=system_prompt)]),
                    thinking_config=types.ThinkingConfig(thinking_budget=0),
                    tools=[tools],
                    input_audio_transcription=types.AudioTranscriptionConfig(),
                    output_audio_transcription=types.AudioTranscriptionConfig(),
                )
                async with client.aio.live.connect(model=MODEL_ID, config=config) as session:
                    async def sender():
                        speaking = False
                        silent_chunks = 0
                        burst_chunks = 0
                        burst_peak = 0
                        barge_in_frames = 0
                        barge_buf: list[bytes] = []
                        pre_roll: collections.deque[bytes] = collections.deque(maxlen=8)
                        hp_out = plat.is_headphone_output()
                        last_sink_check = time.monotonic()
                        try:
                            while not stop_event.is_set():
                                try:
                                    data, pcm = await asyncio.wait_for(in_queue.get(), timeout=0.3)
                                except asyncio.TimeoutError:
                                    continue

                                now = time.monotonic()
                                if now - last_sink_check > 2.5:
                                    hp_out = plat.is_headphone_output()
                                    if hp_out and ducked_state:
                                        plat.restore_ducked_streams(ducked_state)
                                    elif not hp_out:
                                        plat.duck_other_streams(ducked_state)
                                    last_sink_check = now

                                playing_echo = model_speaking[0] or bool(out_buffer) or (now - last_playback_ts[0] < 0.70)
                                if playing_echo and not hp_out:
                                    speaking = False
                                    silent_chunks = 0
                                    burst_chunks = 0
                                    burst_peak = 0
                                    barge_in_frames = 0
                                    barge_buf.clear()
                                    pre_roll.clear()
                                    vad.reset()
                                    continue

                                speech_p = vad.prob(pcm)
                                chunk_peak = int(np.max(np.abs(pcm))) if pcm.size else 0
                                if playing_echo and not speaking:
                                    if speech_p >= 0.55:
                                        barge_in_frames += 1
                                        barge_buf.append(data)
                                        if barge_in_frames >= 2:
                                            out_buffer.clear()
                                            model_speaking[0] = False
                                            playback_primed[0] = False
                                            speaking = True
                                            silent_chunks = 0
                                            burst_chunks = len(barge_buf)
                                            burst_peak = chunk_peak
                                            last_activity[0] = time.monotonic()
                                            for bc in barge_buf:
                                                await session.send_realtime_input(audio=types.Blob(data=bc, mime_type="audio/pcm;rate=16000"))
                                            barge_buf.clear()
                                            barge_in_frames = 0
                                    else:
                                        barge_in_frames = 0
                                        barge_buf.clear()
                                    continue

                                if speech_p >= 0.22:
                                    if not speaking:
                                        speaking = True
                                        burst_chunks = 0
                                        burst_peak = 0
                                        for prev in pre_roll:
                                            await session.send_realtime_input(audio=types.Blob(data=prev, mime_type="audio/pcm;rate=16000"))
                                            burst_chunks += 1
                                        pre_roll.clear()
                                    silent_chunks = 0
                                    burst_chunks += 1
                                    if chunk_peak > burst_peak:
                                        burst_peak = chunk_peak
                                    last_activity[0] = time.monotonic()
                                    await session.send_realtime_input(audio=types.Blob(data=data, mime_type="audio/pcm;rate=16000"))
                                else:
                                    pre_roll.append(data)
                                    if speaking:
                                        silent_chunks += 1
                                        if silent_chunks <= 26:
                                            await session.send_realtime_input(audio=types.Blob(data=data, mime_type="audio/pcm;rate=16000"))
                                        else:
                                            logging.info("Sent speech burst (%d chunks, peak=%d)", burst_chunks, burst_peak)
                                            speaking = False
                                            silent_chunks = 0
                                            if burst_chunks >= 4 and burst_peak >= 300:
                                                await session.send_realtime_input(audio_stream_end=True)
                                            burst_chunks = 0
                                            burst_peak = 0
                        except asyncio.CancelledError:
                            pass
                        except Exception as exc:
                            logging.warning("Live sender ended: %s", exc)
                        finally:
                            stop_event.set()

                    async def receiver():
                        tool_called_in_turn = False
                        suppress_dup = False
                        turn_audio_bytes = 0
                        try:
                            while not stop_event.is_set():
                                async for response in session.receive():
                                    if stop_event.is_set():
                                        break
                                    tool_call = getattr(response, "tool_call", None)
                                    if tool_call and getattr(tool_call, "function_calls", None):
                                        if out_buffer or model_turn_buf:
                                            out_buffer.clear()
                                            model_turn_buf.clear()
                                            model_speaking[0] = False
                                            playback_primed[0] = False
                                        tool_called_in_turn = True
                                        suppress_dup = False
                                        turn_audio_bytes = 0
                                        end_fc = None
                                        responses = []
                                        for fc in tool_call.function_calls:
                                            fname = getattr(fc, "name", "")
                                            fargs = dict(getattr(fc, "args", None) or {})
                                            if fname == "end_call":
                                                end_fc = fc
                                                responses.append(types.FunctionResponse(id=fc.id, name="end_call", response={"status": "ended"}))
                                                continue
                                            result = await asyncio.to_thread(execute_tool, fname, fargs)
                                            logging.info("Tool %s(%s) -> %s", fname, fargs, result)
                                            last_activity[0] = time.monotonic()
                                            responses.append(types.FunctionResponse(id=fc.id, name=fname, response=result))
                                        if responses:
                                            try:
                                                await session.send_tool_response(function_responses=responses)
                                            except Exception as exc:
                                                logging.warning("Tool response error: %s", exc)
                                        if end_fc is not None:
                                            for _ in range(25):
                                                if not out_buffer:
                                                    break
                                                await asyncio.sleep(0.1)
                                            stop_event.set()
                                            break
                                    sc = getattr(response, "server_content", None)
                                    if not sc:
                                        continue
                                    if getattr(sc, "interrupted", False):
                                        out_buffer.clear()
                                        model_speaking[0] = False
                                        playback_primed[0] = False
                                        tool_called_in_turn = False
                                        suppress_dup = False
                                        turn_audio_bytes = 0
                                    in_tx = getattr(sc, "input_transcription", None)
                                    if in_tx and getattr(in_tx, "text", None):
                                        txt = in_tx.text
                                        if txt.strip() and txt.strip() != "<noise>":
                                            user_turn_buf.append(txt)
                                            last_activity[0] = time.monotonic()
                                    out_tx = getattr(sc, "output_transcription", None)
                                    if out_tx and getattr(out_tx, "text", None):
                                        model_turn_buf.append(out_tx.text)
                                        if tool_called_in_turn and not suppress_dup:
                                            cur_tx = " ".join("".join(model_turn_buf).split())
                                            dup_at = _find_duplicate_split(cur_tx, tool_turn=True)
                                            if dup_at:
                                                suppress_dup = True
                                                queued = sum(len(c) for c in out_buffer)
                                                if queued > 0 and turn_audio_bytes > 0 and len(cur_tx) > 0:
                                                    played = max(0, turn_audio_bytes - queued)
                                                    target_total = int(turn_audio_bytes * (dup_at / len(cur_tx))) + 9600
                                                    keep = max(0, target_total - played)
                                                    trimmed: list[bytes] = []
                                                    for chunk in list(out_buffer):
                                                        if keep <= 0:
                                                            break
                                                        if len(chunk) <= keep:
                                                            trimmed.append(chunk)
                                                            keep -= len(chunk)
                                                        else:
                                                            trimmed.append(chunk[:keep])
                                                            keep = 0
                                                    out_buffer.clear()
                                                    out_buffer.extend(trimmed)
                                    mt = getattr(sc, "model_turn", None)
                                    if mt and getattr(mt, "parts", None):
                                        if user_turn_buf:
                                            logging.info("You: %s", "".join(user_turn_buf).strip())
                                            flush_turn("user", user_turn_buf)
                                        if not suppress_dup:
                                            for part in mt.parts:
                                                inline = getattr(part, "inline_data", None)
                                                if inline and getattr(inline, "data", None):
                                                    model_speaking[0] = True
                                                    turn_audio_bytes += len(inline.data)
                                                    out_buffer.append(inline.data)
                                                    last_activity[0] = time.monotonic()
                                    if getattr(sc, "turn_complete", False):
                                        model_speaking[0] = False
                                        was_tool_turn = tool_called_in_turn
                                        tool_called_in_turn = False
                                        suppress_dup = False
                                        turn_audio_bytes = 0
                                        if model_turn_buf:
                                            raw_out = " ".join("".join(model_turn_buf).split()).strip()
                                            split_at = _find_duplicate_split(raw_out, tool_turn=was_tool_turn)
                                            clean_out = raw_out[:split_at].strip() if split_at else raw_out
                                            logging.info("Aurelius: %s", clean_out)
                                            flush_turn("assistant", model_turn_buf)
                        except asyncio.CancelledError:
                            pass
                        except Exception as exc:
                            logging.warning("Live receiver ended: %s", exc)
                            if attempt == 0 and ("1011" in str(exc) or "1006" in str(exc)):
                                reconnect[0] = True
                        finally:
                            flush_turn("user", user_turn_buf)
                            flush_turn("assistant", model_turn_buf)
                            stop_event.set()

                    async def watchdog():
                        while not stop_event.is_set():
                            await asyncio.sleep(0.5)
                            if stop_flag[0]:
                                stop_event.set()
                                break
                            if not out_buffer and (time.monotonic() - last_activity[0] > INACTIVITY_TIMEOUT_SEC):
                                logging.info("Inactivity timeout; returning to standby.")
                                stop_event.set()
                                break

                    tasks = [asyncio.create_task(sender()), asyncio.create_task(receiver()), asyncio.create_task(watchdog())]
                    await stop_event.wait()
                    for t in tasks:
                        t.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
                    if not reconnect[0] or stop_flag[0]:
                        break
                    logging.info("Transient 1011; reconnecting session seamlessly...")
    finally:
        plat.restore_ducked_streams(ducked_state)

    play_chime(660.0, 440.0, duration=0.18, volume=0.25)


def main() -> None:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        logging.error("GEMINI_API_KEY is missing. Copy config.example.env to .env and add your key.")
        sys.exit(1)

    vosk_dir = os.path.join(MODELS_DIR, "vosk-model-small-en-in")
    silero_path = os.path.join(MODELS_DIR, "silero_vad.onnx")
    if not os.path.isdir(vosk_dir) or not os.path.isfile(silero_path):
        logging.error("Missing models in %s. Run the installer script first.", MODELS_DIR)
        sys.exit(1)

    vosk.SetLogLevel(-1)
    vosk_model = vosk.Model(vosk_dir)
    wake_grammar = json.dumps([
        *WAKE_PHRASES,
        "aurelius", "aurelio", "aurelia", "cornelius", "delirious", "elias", "julius",
        "serious", "curious", "various", "really", "us", "alias", "or", "oh", "all", "our",
        "hey", "hi", "hello", "yes", "no", "okay", "what", "how", "why", "this", "that", "there",
        "where", "you", "are", "they", "we", "good", "bad", "nice", "please", "thanks",
        "sorry", "right", "now", "later", "open", "close", "video", "youtube", "scroll",
        "back", "play", "stop", "is", "[unk]",
    ])
    vosk_rec = vosk.KaldiRecognizer(vosk_model, INPUT_RATE, wake_grammar)
    vosk_rec.SetWords(True)
    vad = SileroVAD(silero_path)

    stop_flag = [False]

    def handle_sig(signum, frame):
        stop_flag[0] = True

    signal.signal(signal.SIGTERM, handle_sig)
    signal.signal(signal.SIGINT, handle_sig)
    plat.restore_ducked_streams({})
    load_saved_alerts()
    threading.Thread(target=_health_monitor_loop, args=(stop_flag,), daemon=True).start()

    start_active = "--active" in sys.argv
    while not stop_flag[0]:
        try:
            if start_active or wait_for_wake_word(vad, vosk_rec, stop_flag):
                start_active = False
                asyncio.run(run_live_session(api_key, vad, stop_flag))
                time.sleep(0.4)
        except KeyboardInterrupt:
            break
        except Exception as exc:
            logging.error("Live session error: %s", exc)
            time.sleep(2.0)


if __name__ == "__main__":
    main()
