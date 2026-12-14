# Jarvis — Free Hands-Free Gemini Live Voice Assistant (Linux & Windows)

Talk to your laptop naturally like a phone call—in English, Hindi, or Hinglish—for **$0 / ₹0** using Google AI Studio's free Gemini Live Native Audio API, an offline low-CPU wake word (**"Jarvis"**), and safe local desktop controls.

## Features
- **Offline, Low-CPU Wake Word (~4% idle CPU):** Uses single-threaded `Silero VAD` + `Vosk` locally—never streams room audio to the cloud until you say **"Jarvis"**.
- **Real-Time Native Audio:** Sub-second replies with natural voices (`Puck`, `Aoede`, etc.), interruptible on headphones, and rolling conversation memory across sessions.
- **Dynamic App Open & Close:** Launches or closes any installed desktop app or Chrome PWA (*Chrome, VS Code, YouTube, WhatsApp, LocalSend, Terminal, Files, etc.*).
- **Smart YouTube & Browser Control:**
  - Reuses a single browser tab for Google/Flipkart/Amazon/GitHub searches.
  - Searches YouTube, plays result #1/#2, matches video titles, or plays any creator's **true latest upload** via official YouTube channel RSS.
  - Dynamic seeking (*"forward 2 minutes"*, *"jump to 50%"*, *"jump to start/end"*) and scrolling (*"scroll down"*, *"scroll to bottom"*).
- **Split-Screen & System Control:**
  - *"Open VS Code on the left and YouTube on the right"* (`split_screen`).
  - Volume, mute, brightness, Bluetooth connect/disconnect (Linux), screen lock, and **screenshot** (copies to clipboard by default, with optional device save in `~/Pictures/Screenshots`).

---

## Quick Setup

### 1. Get a Free API Key
1. Open [Google AI Studio](https://aistudio.google.com) and sign in.
2. Click **Create API key** (no credit card required on the free tier).

### 2. Install & Run

**Linux (Ubuntu / Mint / Debian / Fedora / Arch):**
```bash
git clone https://github.com/anshkumarsingh8228-web/jarvis-voice-assistant.git jarvis-voice-assistant
cd jarvis-voice-assistant
chmod +x install_linux.sh
./install_linux.sh
```

**Windows 10 / 11 (PowerShell):**
```powershell
git clone https://github.com/anshkumarsingh8228-web/jarvis-voice-assistant.git jarvis-voice-assistant
cd jarvis-voice-assistant
powershell -ExecutionPolicy Bypass -File .\install_windows.ps1
.\run_jarvis.bat
```

---

## Configuration (`.env`)
| Variable | Default | Description |
|---|---|---|
| `GEMINI_API_KEY` | *(required)* | Your free Google AI Studio API key |
| `VOICE_NAME` | `Puck` | Gemini voice (`Puck`, `Aoede`, `Charon`, `Fenrir`, `Kore`) |
| `INACTIVITY_TIMEOUT_SEC` | `30` | Seconds of silence before returning to standby |
| `SCREENSHOT_SAVE` | `false` | Set `true` to also save screenshots to `Pictures/Screenshots` |

Optional: copy `projects.example.json` to `projects.json` to add custom project folder shortcuts for `open_terminal`.

---

## Security & Privacy
- Only whitelisted desktop actions run locally—**no** arbitrary shell execution, and **no** files, passwords, or screenshots are ever uploaded.
- Mic audio stays 100% offline on your device until you say **"Jarvis"**.
