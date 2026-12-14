#!/usr/bin/env python3
"""
Jarvis - Free Hands-Free Gemini Live Voice Assistant (Linux & Windows)
- Low-CPU offline wake word (Silero VAD + Vosk)
- Real-time bidirectional Native Audio via Google Gemini Live API
- Cross-platform desktop, browser, YouTube, media, and system control
"""

import asyncio
import collections
import json
import logging
import os
import queue
import re
import signal
import sys
import time
import urllib.parse
import xml.etree.ElementTree as ET

import httpx
import numpy as np
import onnxruntime as ort
import sounddevice as sd
import vosk

if sys.platform == "win32":
    import platform_windows as plat
else:
    import platform_linux as plat

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MODELS_DIR = os.path.join(BASE_DIR, "models")
HISTORY_PATH = os.path.join(BASE_DIR, "history.json")
PROJECTS_PATH = os.path.join(BASE_DIR, "projects.json")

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
INACTIVITY_TIMEOUT_SEC = float(os.environ.get("INACTIVITY_TIMEOUT_SEC", "30"))
DEFAULT_SAVE_SCREENSHOT = os.environ.get("SCREENSHOT_SAVE", "false").lower() in ("1", "true", "yes")

BASE_SYSTEM_PROMPT = (
    "You are Jarvis, a fast, friendly live voice assistant on the user's computer. Speak in 1 short sentence "
    "(matching the user's language, e.g. English, Hindi, or Hinglish). "
    "HONESTY: NEVER claim an action succeeded without first calling its tool and receiving ok=true; if ok=false, explain why briefly. "
    "Always use open_app (NOT open_web) for installed apps/PWAs (Chrome, YouTube, WhatsApp, VS Code, Gemini, ChatGPT, etc.). "
    "Ignore background video narration not addressed to you. "
    "End the call via end_call after YouTube playback requests or when the user wraps up."
)

LAST_YT_RESULTS: list[tuple[str, str]] = []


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
        self.reset()

    def reset(self) -> None:
        self.h = np.zeros((2, 1, 64), dtype=np.float32)
        self.c = np.zeros((2, 1, 64), dtype=np.float32)

    def prob(self, pcm_int16: np.ndarray) -> float:
        audio = (pcm_int16.astype(np.float32) / 32768.0).reshape(1, -1)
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


def build_system_prompt(history: list[dict[str, str]]) -> str:
    if not history:
        return BASE_SYSTEM_PROMPT
    lines = [BASE_SYSTEM_PROMPT, "\nRecent conversation context:"]
    for item in history[-6:]:
        role = "User" if item.get("role") == "user" else "Jarvis"
        txt = (item.get("text") or "").strip()
        if txt:
            lines.append(f"- {role}: {txt}")
    return "\n".join(lines)


def play_chime(freq_start=520.0, freq_end=780.0, duration=0.15, blocking=True) -> None:
    try:
        t = np.linspace(0, duration, int(OUTPUT_RATE * duration), False)
        half = len(t) // 2
        tone = np.concatenate([
            np.sin(2 * np.pi * freq_start * t[:half]),
            np.sin(2 * np.pi * freq_end * t[half:]),
        ])
        envelope = np.linspace(1.0, 0.1, len(tone))
        sd.play((tone * envelope * 0.16).astype(np.float32), samplerate=OUTPUT_RATE, blocking=blocking)
    except Exception:
        pass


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
    }
    if latest:
        rss = _fetch_channel_latest_rss(query, headers)
        if rss:
            return rss
    url = f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(query)}"
    if latest:
        url += "&sp=CAI%253D"
    resp = httpx.get(url, follow_redirects=True, timeout=6.0, headers=headers)
    m = re.search(r"var ytInitialData = (\{.*?\});</script>", resp.text)
    if not m:
        return []
    data = json.loads(m.group(1))
    results: list[tuple[str, str]] = []
    seen: set[str] = set()

    def walk(obj):
        if len(results) >= 10:
            return
        if isinstance(obj, dict):
            if "videoRenderer" in obj:
                vr = obj["videoRenderer"]
                vid = vr.get("videoId")
                title = "".join(r.get("text", "") for r in vr.get("title", {}).get("runs", [])).strip()
                if vid and title and vid not in seen:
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


def pick_yt_result(results: list[tuple[str, str]], index: int = 1, title_match: str = "") -> tuple[str, str] | None:
    if not results:
        return None
    if title_match:
        words = [w for w in re.findall(r"[a-z0-9]+", title_match.lower()) if len(w) > 1]
        if words:
            scored = []
            for idx, (vid, title) in enumerate(results):
                t_low = title.lower()
                hits = sum(1 for w in words if w in t_low)
                if hits:
                    scored.append((hits, -idx, vid, title))
            if scored:
                scored.sort(reverse=True)
                return scored[0][2], scored[0][3]
    pos = max(0, min(len(results) - 1, int(index or 1) - 1))
    return results[pos]


def _load_projects() -> list[dict]:
    try:
        if os.path.exists(PROJECTS_PATH):
            with open(PROJECTS_PATH, "r", encoding="utf-8") as f:
                return json.load(f).get("projects", [])
    except Exception:
        pass
    return []


def execute_tool(name: str, args: dict) -> dict:
    try:
        if name == "open_app":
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
            if site == "youtube" and not q.startswith(("http://", "https://")):
                res = plat.search_youtube(q)
                if res.get("ok"):
                    try:
                        LAST_YT_RESULTS[:] = fetch_yt_results(q)
                    except Exception:
                        pass
                return res
            pwa_hosts = {
                "gemini": "gemini", "gemini.google.com": "gemini",
                "chatgpt": "chatgpt", "chatgpt.com": "chatgpt", "chat.openai.com": "chatgpt",
                "whatsapp": "whatsapp", "web.whatsapp.com": "whatsapp",
                "youtube": "youtube", "youtube.com": "youtube", "www.youtube.com": "youtube",
                "instagram": "instagram", "instagram.com": "instagram", "www.instagram.com": "instagram",
                "github": "github", "github.com": "github",
                "gmail": "gmail", "mail.google.com": "gmail",
                "drive": "drive", "drive.google.com": "drive",
            }
            q_clean = re.sub(r"^https?://", "", q.lower()).strip("/")
            if q_clean in pwa_hosts and site in ("google", "", pwa_hosts[q_clean]):
                res = plat.open_app(pwa_hosts[q_clean])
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
            title_match = str(args.get("title_match", "")).strip()
            latest = bool(args.get("latest", False))
            raw_idx = args.get("index", 1)
            index = int(raw_idx) if isinstance(raw_idx, (int, float)) else 1
            results = LAST_YT_RESULTS
            if query or not results:
                sq = query or title_match
                if not sq:
                    return {"ok": False, "error": "No previous YouTube search results and no query provided."}
                results = fetch_yt_results(sq, latest=latest)
                if results:
                    LAST_YT_RESULTS[:] = results
            picked = pick_yt_result(results, index=index, title_match=title_match)
            if not picked:
                return {"ok": False, "error": "No matching YouTube video found."}
            vid, vtitle = picked
            res = plat.play_youtube_video(vid)
            if res.get("ok"):
                res["playing"] = vtitle
            return res
        if name == "media_control":
            return plat.media_control(
                str(args.get("action", "")),
                seconds=args.get("seconds"),
                percent=args.get("percent"),
            )
        if name == "window_control":
            return plat.window_control(
                str(args.get("action", "")),
                app_name=str(args.get("app_name", "")),
                second_app=str(args.get("second_app", "")),
                steps=args.get("steps"),
            )
        if name == "bluetooth_control":
            return plat.bluetooth_control(str(args.get("action", "connect")), str(args.get("device", "")))
        if name == "system_control":
            save_shot = bool(args.get("save_to_disk", DEFAULT_SAVE_SCREENSHOT))
            return plat.system_control(
                str(args.get("action", "")),
                value=args.get("value"),
                mode=str(args.get("mode", "")),
                save_to_disk=save_shot,
            )
    except Exception as exc:
        logging.warning("Tool %s error: %s", name, exc)
        return {"ok": False, "error": str(exc)}
    return {"ok": False, "error": f"Unknown tool '{name}'"}


def _contains_wake_word(json_str: str, min_conf: float = 0.55) -> bool:
    try:
        data = json.loads(json_str)
        words = data.get("result")
        if isinstance(words, list) and words:
            return any(
                w.get("word", "").lower() == "jarvis" and float(w.get("conf", 1.0)) >= min_conf
                for w in words
            )
        txt = (data.get("text") or "").lower()
        return "jarvis" in txt.split()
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
    pre_roll: collections.deque[bytes] = collections.deque(maxlen=4)

    logging.info("Listening offline (low-CPU) for wake word 'Jarvis'...")
    with sd.InputStream(samplerate=INPUT_RATE, channels=1, dtype="int16", blocksize=1024, callback=callback):
        while not stop_flag[0]:
            try:
                pcm = audio_q.get(timeout=0.3)
            except queue.Empty:
                continue
            p1 = vad.prob(pcm[:LIVE_CHUNK])
            p2 = vad.prob(pcm[LIVE_CHUNK:])
            raw = pcm.tobytes()

            if max(p1, p2) >= 0.42:
                if not speech_active:
                    speech_active = True
                    for prev in pre_roll:
                        vosk_rec.AcceptWaveform(prev)
                    pre_roll.clear()
                hangover = 3
                if vosk_rec.AcceptWaveform(raw) and _contains_wake_word(vosk_rec.Result()):
                    logging.info("Wake word 'Jarvis' detected!")
                    return True
            elif speech_active:
                hangover -= 1
                if vosk_rec.AcceptWaveform(raw) and _contains_wake_word(vosk_rec.Result()):
                    logging.info("Wake word 'Jarvis' detected!")
                    return True
                if hangover <= 0:
                    if _contains_wake_word(vosk_rec.FinalResult()):
                        logging.info("Wake word 'Jarvis' detected!")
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
    system_prompt = build_system_prompt(history)

    tools = types.Tool(
        function_declarations=[
            types.FunctionDeclaration(name="end_call", description="End voice call after YouTube playback or goodbye."),
            types.FunctionDeclaration(
                name="open_app",
                description="Open any installed app or PWA.",
                parameters=types.Schema(type=types.Type.OBJECT, properties={"app_name": types.Schema(type=types.Type.STRING)}, required=["app_name"]),
            ),
            types.FunctionDeclaration(
                name="close_app",
                description="Close an open app or PWA window.",
                parameters=types.Schema(type=types.Type.OBJECT, properties={"app_name": types.Schema(type=types.Type.STRING)}, required=["app_name"]),
            ),
            types.FunctionDeclaration(
                name="open_terminal",
                description="Open terminal in home or configured project folder.",
                parameters=types.Schema(type=types.Type.OBJECT, properties={"target": types.Schema(type=types.Type.STRING)}, required=["target"]),
            ),
            types.FunctionDeclaration(
                name="open_web",
                description="Open URL or search youtube/google/flipkart/amazon/github in single tab.",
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
                name="play_youtube",
                description="Play a YouTube video by query, title_match, index (1=first), or latest=true from a creator.",
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={
                        "query": types.Schema(type=types.Type.STRING),
                        "title_match": types.Schema(type=types.Type.STRING),
                        "index": types.Schema(type=types.Type.INTEGER),
                        "latest": types.Schema(type=types.Type.BOOLEAN),
                    },
                ),
            ),
            types.FunctionDeclaration(
                name="media_control",
                description="Control active media/YouTube: play_pause, next, previous, forward (seconds), backward (seconds), jump_start, jump_end, jump_percent (percent), fullscreen, mute_tab.",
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
                description="Window/browser: split_screen (app_name, second_app), tile_left, tile_right, focus, minimize, maximize, next_workspace, prev_workspace, page_back, page_forward, refresh, close_tab, scroll_down (steps), scroll_up (steps), scroll_top, scroll_bottom.",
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
                name="bluetooth_control",
                description="Connect or disconnect a paired Bluetooth device.",
                parameters=types.Schema(
                    type=types.Type.OBJECT,
                    properties={"action": types.Schema(type=types.Type.STRING), "device": types.Schema(type=types.Type.STRING)},
                    required=["action", "device"],
                ),
            ),
            types.FunctionDeclaration(
                name="system_control",
                description="Actions: volume_up, volume_down, volume_set, mute, unmute, brightness_up, brightness_down, brightness_set, power_profile (mode), hotspot_on, hotspot_off, screenshot (save_to_disk=true to also save file), lock_screen.",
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
    play_chime(520.0, 780.0, blocking=False)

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
        with (
            sd.InputStream(samplerate=INPUT_RATE, channels=1, dtype="int16", blocksize=LIVE_CHUNK, callback=mic_callback),
            sd.OutputStream(samplerate=OUTPUT_RATE, channels=1, dtype="int16", blocksize=LIVE_CHUNK, callback=spk_callback),
        ):
            async with client.aio.live.connect(model=MODEL_ID, config=config) as session:
                async def sender():
                    speaking = False
                    silent_chunks = 0
                    barge_in_frames = 0
                    barge_buf: list[bytes] = []
                    pre_roll: collections.deque[bytes] = collections.deque(maxlen=4)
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

                            playing_echo = model_speaking[0] or bool(out_buffer) or (now - last_playback_ts[0] < 0.50)
                            if playing_echo and not hp_out:
                                if speaking:
                                    speaking = False
                                    silent_chunks = 0
                                    await session.send_realtime_input(audio_stream_end=True)
                                barge_in_frames = 0
                                barge_buf.clear()
                                pre_roll.clear()
                                vad.reset()
                                continue

                            speech_p = vad.prob(pcm)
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
                                        last_activity[0] = time.monotonic()
                                        for bc in barge_buf:
                                            await session.send_realtime_input(audio=types.Blob(data=bc, mime_type="audio/pcm;rate=16000"))
                                        barge_buf.clear()
                                        barge_in_frames = 0
                                else:
                                    barge_in_frames = 0
                                    barge_buf.clear()
                                continue

                            if speech_p >= 0.28:
                                if not speaking:
                                    speaking = True
                                    for prev in pre_roll:
                                        await session.send_realtime_input(audio=types.Blob(data=prev, mime_type="audio/pcm;rate=16000"))
                                    pre_roll.clear()
                                silent_chunks = 0
                                last_activity[0] = time.monotonic()
                                await session.send_realtime_input(audio=types.Blob(data=data, mime_type="audio/pcm;rate=16000"))
                            else:
                                pre_roll.append(data)
                                if speaking:
                                    silent_chunks += 1
                                    if silent_chunks <= 7:
                                        await session.send_realtime_input(audio=types.Blob(data=data, mime_type="audio/pcm;rate=16000"))
                                    else:
                                        speaking = False
                                        silent_chunks = 0
                                        await session.send_realtime_input(audio_stream_end=True)
                    except asyncio.CancelledError:
                        pass
                    except Exception as exc:
                        logging.warning("Live sender ended: %s", exc)
                    finally:
                        stop_event.set()

                async def receiver():
                    try:
                        while not stop_event.is_set():
                            async for response in session.receive():
                                if stop_event.is_set():
                                    break
                                tool_call = getattr(response, "tool_call", None)
                                if tool_call and getattr(tool_call, "function_calls", None):
                                    for fc in tool_call.function_calls:
                                        fname = getattr(fc, "name", "")
                                        fargs = dict(getattr(fc, "args", None) or {})
                                        if fname == "end_call":
                                            try:
                                                await session.send_tool_response(function_responses=[types.FunctionResponse(id=fc.id, name="end_call", response={"status": "ended"})])
                                            except Exception:
                                                pass
                                            for _ in range(25):
                                                if not out_buffer:
                                                    break
                                                await asyncio.sleep(0.1)
                                            stop_event.set()
                                            break
                                        result = await asyncio.to_thread(execute_tool, fname, fargs)
                                        last_activity[0] = time.monotonic()
                                        try:
                                            await session.send_tool_response(function_responses=[types.FunctionResponse(id=fc.id, name=fname, response=result)])
                                        except Exception as exc:
                                            logging.warning("Tool response error (%s): %s", fname, exc)
                                sc = getattr(response, "server_content", None)
                                if not sc:
                                    continue
                                if getattr(sc, "interrupted", False):
                                    out_buffer.clear()
                                    model_speaking[0] = False
                                    playback_primed[0] = False
                                in_tx = getattr(sc, "input_transcription", None)
                                if in_tx and getattr(in_tx, "text", None):
                                    txt = in_tx.text
                                    if txt.strip() and txt.strip() != "<noise>":
                                        user_turn_buf.append(txt)
                                        last_activity[0] = time.monotonic()
                                out_tx = getattr(sc, "output_transcription", None)
                                if out_tx and getattr(out_tx, "text", None):
                                    model_turn_buf.append(out_tx.text)
                                mt = getattr(sc, "model_turn", None)
                                if mt and getattr(mt, "parts", None):
                                    if user_turn_buf:
                                        logging.info("You: %s", "".join(user_turn_buf).strip())
                                        flush_turn("user", user_turn_buf)
                                    for part in mt.parts:
                                        inline = getattr(part, "inline_data", None)
                                        if inline and getattr(inline, "data", None):
                                            model_speaking[0] = True
                                            out_buffer.append(inline.data)
                                            last_activity[0] = time.monotonic()
                                if getattr(sc, "turn_complete", False):
                                    model_speaking[0] = False
                                    if model_turn_buf:
                                        logging.info("Jarvis: %s", "".join(model_turn_buf).strip())
                                        flush_turn("assistant", model_turn_buf)
                    except asyncio.CancelledError:
                        pass
                    except Exception as exc:
                        logging.warning("Live receiver ended: %s", exc)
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
    finally:
        plat.restore_ducked_streams(ducked_state)

    play_chime(660.0, 440.0)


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
        "jarvis", "hey jarvis", "service", "nervous", "office", "harvest",
        "justice", "device", "advice", "gemini", "just", "yes", "this", "is", "[unk]",
    ])
    vosk_rec = vosk.KaldiRecognizer(vosk_model, INPUT_RATE, wake_grammar)
    vosk_rec.SetWords(True)
    vad = SileroVAD(silero_path)

    stop_flag = [False]

    def handle_sig(signum, frame):
        stop_flag[0] = True

    signal.signal(signal.SIGTERM, handle_sig)
    signal.signal(signal.SIGINT, handle_sig)

    while not stop_flag[0]:
        try:
            if wait_for_wake_word(vad, vosk_rec, stop_flag):
                asyncio.run(run_live_session(api_key, vad, stop_flag))
                time.sleep(0.4)
        except KeyboardInterrupt:
            break
        except Exception as exc:
            logging.error("Live session error: %s", exc)
            time.sleep(2.0)


if __name__ == "__main__":
    main()
