# Aurelius — Free Hands-Free Gemini Live Voice Assistant (Linux & Windows)

![Platform](https://img.shields.io/badge/Platform-Linux%20%7C%20Windows-blue?style=flat-square)
![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![Gemini Live](https://img.shields.io/badge/Powered%20by-Gemini%20Live%20API-4285F4?style=flat-square&logo=google&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-green?style=flat-square)

Talk to your laptop naturally like a phone call—in English, Hindi, or Hinglish—for **$0 / ₹0** using Google AI Studio's free Gemini Live Native Audio API, an offline low-CPU wake word (**"Hey Aurelius"**), and safe local desktop controls.

---

## Features
- **Offline, Low-CPU Wake Word (~4% idle CPU):** Single-threaded `Silero VAD` + `Vosk` locally—never streams room audio to the cloud until you say **"Hey Aurelius"**.
- **Real-Time Native Audio:** Sub-second replies with natural voices (`Puck`, `Aoede`, etc.), interruptible on headphones, and rolling conversation memory across sessions.
- **Dynamic App, UI & File Control:** Launches or closes any installed desktop app, terminal, or PWA (*Chrome, VS Code, YouTube, WhatsApp, LocalSend, PowerShell/Terminal, Files, etc.*), searches inside open apps, clicks UI buttons/tabs (Windows UIA & Linux AT-SPI2), and manages local files/folders (`Downloads`, `Desktop`, `Documents`).
- **LocalSend LAN Transfer:** Discovers nearby phones/PCs on the same Wi-Fi and sends your latest file, chosen file, or clipboard text directly via LocalSend.
- **Smart YouTube, Browser & Media Control:** Reuses a single browser tab, searches YouTube, plays videos by query or a creator's **true latest upload** via official YouTube channel RSS, and supports theater/cinema mode plus cross-app media controls (YouTube, Chrome, Firefox, VLC, Celluloid, MPV).
- **Split-Screen & System Control:** Tile two apps side-by-side, control volume, mute, brightness, power profiles, Bluetooth (Linux & Windows), Wi-Fi hotspot, auto-startup on boot, screen lock, sleep, hibernate, RAM/temperature health status, and clipboard/saved screenshots.
- **Timers, Alarms, Voice Typing, Copied Links & Quick Notes:** Non-blocking timers/alarms with stop/snooze, clipboard `Ctrl+V` voice typing, clipboard URL opener, and local `./aurelius_data/notes.json` memory.

---

## Example Voice Commands
| Say `"Hey Aurelius"` then... | What happens |
|---|---|
| *"Open VS Code on the left and YouTube on the right"* | Auto-launches & snaps both windows side-by-side |
| *"Play the latest video by CodeWithHarry"* | Resolves official channel RSS & plays newest upload |
| *"Forward 2 minutes"* / *"Jump to 50%"* | Seeks dynamically inside YouTube |
| *"Search shoes on Flipkart"* | Opens Flipkart search inside your existing Chrome tab |
| *"Set a timer for 10 minutes"* / *"Kal subah 5 baje yaad dilana pizza laana hai"* | Schedules persistent timers, alarms, or spoken reminders |
| *"Type karo: kal subah 9 baje meeting hai"* | Pastes clean dictated text at your active cursor |
| *"Open copied link"* | Opens the `http/https` URL currently in your clipboard |
| *"Save note: buy SSD tomorrow"* / *"Mere notes dikhao"* | Saves/searches local notes in `./aurelius_data/notes.json` |
| *"Take a screenshot"* / *"Save screenshot"* | Copies to clipboard (or saves to `Pictures/Screenshots`) |
| *"Open my-app in VS Code"* / *"Git status of my-app"* | Opens a project from `projects.json` in VS Code or checks git status |
| *"Downloads mein latest file open karo"* / *"Send latest file via LocalSend"* | Opens/manages local files or transfers files/text to nearby Wi-Fi devices |
| *"Click Install button in Store"* / *"Search inside Files"* | Inspects/clicks UI elements (Windows UIA / Linux AT-SPI2) or searches inside open apps |
| *"Volume 60%"* / *"Bluetooth on/off"* / *"Hotspot on"* / *"Sleep"* / *"Hibernate"* | Adjusts audio, Bluetooth, hotspot, auto-startup, locks, suspends, or hibernates PC |
| *"Laptop ka temperature / RAM kitna hai?"* | Checks RAM usage, top RAM app, and CPU temperature (auto-warns if critical) |

---

## Quick Setup

### 1. Get a Free API Key
1. Open [Google AI Studio](https://aistudio.google.com) and sign in.
2. Click **Create API key** (no credit card required on the free tier).

### 2. Install & Run

**Linux (Ubuntu / Mint / Debian / Fedora / Arch — X11 session recommended, no Git or pip pre-install needed):**
```bash
curl -fsSL https://github.com/anshkumarsingh8228-web/aurelius-voice-assistant/archive/refs/heads/main.tar.gz | tar -xz
cd aurelius-voice-assistant-main
chmod +x install_linux.sh
./install_linux.sh
```
*(No `curl`? Use `wget -qO- https://github.com/anshkumarsingh8228-web/aurelius-voice-assistant/archive/refs/heads/main.tar.gz | tar -xz`. Or use `git clone https://github.com/anshkumarsingh8228-web/aurelius-voice-assistant.git && cd aurelius-voice-assistant && chmod +x install_linux.sh && ./install_linux.sh` if Git is installed.)*

**Windows 10 / 11 (PowerShell — works even without Git or Python pre-installed):**
```powershell
Set-Location $HOME
Invoke-WebRequest -Uri "https://github.com/anshkumarsingh8228-web/aurelius-voice-assistant/archive/refs/heads/main.zip" -OutFile "$env:TEMP\aurelius.zip"
Expand-Archive -Path "$env:TEMP\aurelius.zip" -DestinationPath "$PWD" -Force
Remove-Item "$env:TEMP\aurelius.zip" -Force
Set-Location .\aurelius-voice-assistant-main
powershell -ExecutionPolicy Bypass -File .\install_windows.ps1
```
*(Automatically finds or installs Python 3.12 via `winget` or `python.org`, sets up `.venv` and offline models, runs a mic/import self-test, enables Windows auto-startup, and starts Aurelius in the background.)*

### 3. Troubleshooting & Manual Fallback
If automatic installation or wake-word fails on any PC:
- **See live error logs instead of silent background mode:**
  - **Windows:** Double-click `run_aurelius.bat` (or run `.venv\Scripts\python.exe aurelius.py --active` to test immediately without saying the wake word) or check `aurelius_data\aurelius.log`.
  - **Linux:** Run `journalctl --user -u aurelius-voice.service -f` or run `./.venv/bin/python aurelius.py --active` directly in a terminal.
- **Manual Windows setup (if PowerShell download/auto-Python is blocked):**
  1. Download **Python 3.12 (64-bit)** from [python.org/downloads/windows](https://www.python.org/downloads/windows/) and check **Add python.exe to PATH**.
  2. Click **Code → Download ZIP** on this GitHub page, extract the folder, open PowerShell inside it, and run: `powershell -ExecutionPolicy Bypass -File .\install_windows.ps1`
- **API Key / Mic not working:** Ensure `.env` has `GEMINI_API_KEY=your_key` with no quotes/spaces, and verify your default microphone is unmuted in OS Sound Settings.
- **Linux Wayland note:** If window tiling/typing doesn't respond on Ubuntu/Fedora Wayland, log out, click the gear icon at login, and choose **Ubuntu on Xorg** / **X11**.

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
- Mic audio stays 100% offline on your device until you say **"Hey Aurelius"**.

## License
[MIT](LICENSE)
