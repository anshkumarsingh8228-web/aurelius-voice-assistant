# Aurelius — Free Hands-Free Gemini Live Voice Assistant (Linux & Windows)

![Platform](https://img.shields.io/badge/Platform-Linux%20%7C%20Windows-blue?style=flat-square)
![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![Gemini Live](https://img.shields.io/badge/Powered%20by-Gemini%20Live%20API-4285F4?style=flat-square&logo=google&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-green?style=flat-square)

Talk to your PC naturally like a phone call—in **English, Hindi, or Hinglish**—for **$0 / ₹0** using Google's free Gemini Live Native Audio API, an **offline low-CPU wake word** (`"Hey Aurelius"` / `"Hi Aurelius"`), and safe local desktop controls for **Linux & Windows**.

---

## How It Works
1. **100% Offline Wake Word (~4% idle CPU):** Local `Silero VAD` + `Vosk` listens privately on your device—zero audio is sent to the cloud until you say **"Hey Aurelius"**.
2. **Real-Time Voice Conversation:** Connects to Google Gemini Live Native Audio for sub-second, interruptible voice responses in natural voices (`Puck`, `Aoede`, etc.) with rolling cross-session memory.
3. **Safe Local Actions:** Translates Hinglish/English requests into whitelisted desktop controls—never arbitrary shell execution.

---

## Features
- **Apps, Terminals & Window Management:** Open or close installed desktop apps, web apps/PWAs (*Chrome, VS Code, YouTube, WhatsApp, LocalSend, Files, cmd, PowerShell, Terminal*), list open windows (`list_open`), ask which duplicate window to close, and tile/split two apps side-by-side.
- **UI Automation & In-App Search:** Inspect and click buttons, tabs, menus, or items inside open apps (**Windows UI Automation** & **Linux AT-SPI2**), search inside open apps (*Files, VS Code, Spotify, WhatsApp*), and search **Microsoft Store** on Windows.
- **File & Folder Quick Actions:** List, search, read, create folders/text files, or open your newest download across `Downloads`, `Desktop`, `Documents`, `Pictures`, and `Videos`.
- **LocalSend Wi-Fi Sharing:** Discover nearby phones/PCs running LocalSend on the same Wi-Fi and send files or clipboard text straight by voice.
- **Smart YouTube, Browser & Media Control:** Reuse a single browser tab, search YouTube, jump to YouTube Home, play videos by name or fetch a creator's **true latest upload** via official channel RSS, toggle fullscreen / theater (cinema) mode, and seek/control YouTube, Chrome, Firefox, VLC, Celluloid, and MPV.
- **Voice Typing & Smart Clipboard:** Type dictated text in **Roman/English script** directly at your cursor (`type_text`, including `\n` to press Enter in terminals), open copied `http/https` URLs, or read/explain/translate copied clipboard text on demand.
- **Timers, Alarms, Spoken Reminders & Notes:** Set persistent countdown timers, 24-hour/Hinglish alarms (with voice *stop* / *snooze*), scheduled spoken reminders, and searchable local quick notes (`./aurelius_data/notes.json`).
- **System, Hardware & Health Control:** Control volume, mute, brightness, power profiles, Bluetooth (Linux & Windows), Wi-Fi hotspot, boot auto-startup (`startup_on`/`off`), screenshots (clipboard + disk), lock screen, sleep, hibernate, and RAM/CPU temperature alerts.

---

## Example Voice Commands
| Say `"Hey Aurelius"` then... | What happens |
|---|---|
| *"Open VS Code on the left and YouTube on the right"* | Auto-launches & snaps both apps side-by-side |
| *"Kon kon se apps khule hain?"* | Lists currently open windows (`list_open`) |
| *"Open PowerShell / terminal"* or *"Close Chrome"* | Opens terminals/apps or closes matching windows cleanly |
| *"Play the latest video by CodeWithHarry"* | Resolves official channel RSS & plays the newest upload |
| *"Cinema mode"* / *"Forward 2 minutes"* / *"Jump to 50%"* | Switches YouTube theater mode or seeks accurately |
| *"Search shoes on Flipkart"* / *"Search inside Files"* | Searches web in one tab or searches inside an open app |
| *"Click Install button in Store"* | Inspects UI elements (UIA / AT-SPI2) and clicks target button |
| *"Downloads mein latest file open karo"* / *"Create folder Projects"* | Opens newest file or manages files/folders locally |
| *"Send latest file via LocalSend"* / *"Send clipboard to phone"* | Discovers Wi-Fi devices and transfers files/text via LocalSend |
| *"Type karo: git status and press enter"* | Pastes clean Roman-script text & presses Enter |
| *"Open copied link"* / *"Clipboard mein kya copy hai?"* | Opens copied URLs or reads copied clipboard text aloud |
| *"Set a 10 minute timer"* / *"Kal subah 5 baje yaad dilana..."* | Sets persistent timers, alarms, or spoken reminders |
| *"Save note: buy SSD tomorrow"* / *"Mere notes dikhao"* | Saves/searches local notes in `./aurelius_data/notes.json` |
| *"Take a screenshot"* / *"Save screenshot"* | Copies screenshot to clipboard (or saves PNG to disk) |
| *"Open my-app in VS Code"* / *"Git status of my-app"* | Opens a project from `projects.json` in VS Code or checks git status |
| *"Volume 60%"* / *"Bluetooth on/off"* / *"Hotspot on"* / *"Sleep"* / *"Hibernate"* | Adjusts audio, Bluetooth, hotspot, auto-startup, lock, sleep, or hibernate |
| *"Laptop ka temperature / RAM kitna hai?"* | Checks RAM usage, top RAM app, and CPU temp (auto-warns if high) |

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
*(Automatically finds or installs Python 3.12 via `winget` or `python.org`, sets up `.venv` and offline models, runs a mic/import self-test, enables Windows auto-startup, creates a Desktop **Toggle Aurelius** shortcut, and starts Aurelius in the background.)*

- **Manual ON/OFF Toggle:** Both installers create a **Toggle Aurelius** shortcut on your Desktop (or run `toggle_aurelius.bat` on Windows / `systemctl --user stop|start aurelius-voice.service` on Linux) to turn the background assistant ON or OFF anytime.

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
| `INACTIVITY_TIMEOUT_SEC` | `90` | Seconds of silence before returning to standby |
| `SCREENSHOT_SAVE` | `false` | Set `true` to also save screenshots to `Pictures/Screenshots` |
| `GEMINI_LIVE_MODEL` | `gemini-2.5-flash-native-audio-preview-12-2025` | Gemini Live model ID |

Optional: copy [`projects.example.json`](projects.example.json) to `projects.json` to add custom project folder shortcuts for `open_terminal`.

---

## Security & Privacy
- Only whitelisted desktop actions run locally—**no** arbitrary shell execution, and **no** files, passwords, or screenshots are ever uploaded.
- Mic audio stays 100% offline on your device until you say **"Hey Aurelius"**.

## License
[MIT](LICENSE)
