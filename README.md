# Jarvis — Free Hands-Free Gemini Live Voice Assistant (Linux & Windows)

![Platform](https://img.shields.io/badge/Platform-Linux%20%7C%20Windows-blue?style=flat-square)
![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![Gemini Live](https://img.shields.io/badge/Powered%20by-Gemini%20Live%20API-4285F4?style=flat-square&logo=google&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-green?style=flat-square)

Talk to your laptop naturally like a phone call—in English, Hindi, or Hinglish—for **$0 / ₹0** using Google AI Studio's free Gemini Live Native Audio API, an offline low-CPU wake word (**"Jarvis"**), and safe local desktop controls.

---

## Features
- **Offline, Low-CPU Wake Word (~4% idle CPU):** Single-threaded `Silero VAD` + `Vosk` locally—never streams room audio to the cloud until you say **"Jarvis"**.
- **Real-Time Native Audio:** Sub-second replies with natural voices (`Puck`, `Aoede`, etc.), interruptible on headphones, and rolling conversation memory across sessions.
- **Dynamic App Open & Close:** Launches or closes any installed desktop app or Chrome PWA (*Chrome, VS Code, YouTube, WhatsApp, LocalSend, Terminal, Files, etc.*).
- **Smart YouTube & Browser Control:** Reuses a single browser tab, searches YouTube, plays result #1/#2, matches titles, or plays any creator's **true latest upload** via official YouTube channel RSS.
- **Split-Screen & System Control:** Tile two apps side-by-side, control volume, mute, brightness, Bluetooth (Linux), screen lock, and clipboard/saved screenshots.

---

## Example Voice Commands
| Say `"Jarvis"` then... | What happens |
|---|---|
| *"Open VS Code on the left and YouTube on the right"* | Auto-launches & snaps both windows side-by-side |
| *"Play the latest video by CodeWithHarry"* | Resolves official channel RSS & plays newest upload |
| *"Forward 2 minutes"* / *"Jump to 50%"* | Seeks dynamically inside YouTube |
| *"Search shoes on Flipkart"* | Opens Flipkart search inside your existing Chrome tab |
| *"Take a screenshot"* / *"Save screenshot"* | Copies to clipboard (or saves to `Pictures/Screenshots`) |
| *"Volume 60%"* / *"Brightness down"* / *"Lock screen"* | Adjusts system audio, display, or locks PC |

---

## Quick Setup

### 1. Get a Free API Key
1. Open [Google AI Studio](https://aistudio.google.com) and sign in.
2. Click **Create API key** (no credit card required on the free tier).

### 2. Install & Run

**Linux (Ubuntu / Mint / Debian / Fedora / Arch):**
```bash
git clone https://github.com/anshkumarsingh8228-web/jarvis-voice-assistant.git
cd jarvis-voice-assistant
chmod +x install_linux.sh
./install_linux.sh
```

**Windows 10 / 11 (PowerShell — Python 3.11 / 3.12 recommended):**
```powershell
git clone https://github.com/anshkumarsingh8228-web/jarvis-voice-assistant.git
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

Optional: copy [`projects.example.json`](projects.example.json) to `projects.json` to add custom project folder shortcuts for `open_terminal`.

---

## Security & Privacy
- Only whitelisted desktop actions run locally—**no** arbitrary shell execution, and **no** files, passwords, or screenshots are ever uploaded.
- Mic audio stays 100% offline on your device until you say **"Jarvis"**.

## License
[MIT](LICENSE)
