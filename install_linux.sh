#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

retry_cmd() {
    local attempts="$1"
    local label="$2"
    shift 2
    local i=1
    while true; do
        if "$@"; then
            return 0
        fi
        if [ "$i" -ge "$attempts" ]; then
            return 1
        fi
        echo "  Retry $i/$attempts for $label..."
        sleep $((i * 2))
        i=$((i + 1))
    done
}

download_safe() {
    local url="$1"
    local out="$2"
    local label="$3"
    local tmp="${out}.tmp"
    local i=1
    while true; do
        rm -f "$tmp"
        if command -v curl >/dev/null 2>&1 && curl -fsSL "$url" -o "$tmp" && [ -s "$tmp" ]; then
            mv -f "$tmp" "$out"
            return 0
        fi
        if command -v wget >/dev/null 2>&1 && wget -qO "$tmp" "$url" && [ -s "$tmp" ]; then
            mv -f "$tmp" "$out"
            return 0
        fi
        if [ "$i" -ge 3 ]; then
            rm -f "$tmp"
            echo "ERROR: Failed to download $label from $url"
            echo "Manual fix: check internet connection and run './install_linux.sh' again."
            return 1
        fi
        echo "  Retry $i/3 downloading $label..."
        sleep $((i * 2))
        i=$((i + 1))
    done
}

if [ "${XDG_SESSION_TYPE:-}" = "wayland" ]; then
    echo ""
    echo "NOTE: You are currently on a Wayland desktop session."
    echo "Window tiling, clicking, and voice-typing work best on X11 (Xorg)."
    echo "If window controls fail later: log out -> click the gear icon -> choose 'Ubuntu on Xorg' / 'X11'."
    echo ""
fi

echo "==> Installing system dependencies (xdotool, wmctrl, xclip, portaudio, curl/unzip, pyatspi)..."
if command -v apt-get >/dev/null 2>&1; then
    sudo apt-get update -qq
    sudo apt-get install -y xdotool wmctrl xclip curl unzip libportaudio2 gnome-screenshot python3-venv python3-pip python3-pyatspi
elif command -v dnf >/dev/null 2>&1; then
    sudo dnf install -y xdotool wmctrl xclip curl unzip portaudio gnome-screenshot python3-pip python3-pyatspi
elif command -v pacman >/dev/null 2>&1; then
    sudo pacman -S --needed --noconfirm xdotool wmctrl xclip curl unzip portaudio gnome-screenshot python-pip python-atspi
else
    echo "WARNING: Unsupported package manager. Make sure xdotool, wmctrl, xclip, unzip, portaudio, python3-venv, and python3-pyatspi are installed."
fi

PY_BIN=""
for cand in python3.12 python3.11 python3.10 python3; do
    if command -v "$cand" >/dev/null 2>&1; then
        PY_BIN="$(command -v "$cand")"
        break
    fi
done
if [ -z "$PY_BIN" ]; then
    echo "ERROR: Python 3 not found. Install Python 3.10-3.12 and re-run ./install_linux.sh."
    exit 1
fi

echo "==> Creating Python virtual environment (.venv) using $PY_BIN..."
if [ ! -x "$DIR/.venv/bin/python" ]; then
    "$PY_BIN" -m venv "$DIR/.venv"
fi
if ! retry_cmd 3 "pip install" bash -c '"$1/.venv/bin/python" -m pip install --upgrade pip -q && "$1/.venv/bin/pip" install -r "$1/requirements.txt"' _ "$DIR"; then
    echo ""
    echo "ERROR: Python package installation failed."
    echo "Manual fix: if your distro defaults to Python 3.13+, install Python 3.12 and re-run after deleting .venv:"
    echo "  rm -rf \"$DIR/.venv\" && ./install_linux.sh"
    exit 1
fi

echo "==> Downloading offline wake-word & VAD models (~38 MB)..."
mkdir -p "$DIR/models"
if [ ! -s "$DIR/models/silero_vad.onnx" ]; then
    download_safe "https://github.com/snakers4/silero-vad/raw/master/src/silero_vad/data/silero_vad.onnx" "$DIR/models/silero_vad.onnx" "Silero VAD model"
fi
if [ ! -d "$DIR/models/vosk-model-small-en-in" ]; then
    download_safe "https://alphacephei.com/vosk/models/vosk-model-small-en-in-0.4.zip" "/tmp/vosk-model.zip" "Vosk speech model"
    rm -rf "$DIR/models/vosk-model-small-en-in-0.4"
    unzip -q -o /tmp/vosk-model.zip -d "$DIR/models"
    mv "$DIR/models/vosk-model-small-en-in-0.4" "$DIR/models/vosk-model-small-en-in"
    rm -f /tmp/vosk-model.zip
fi

if [ ! -f "$DIR/.env" ]; then
    cp "$DIR/config.example.env" "$DIR/.env"
    chmod 600 "$DIR/.env"
fi
while ! grep -qE '^GEMINI_API_KEY=.+' "$DIR/.env"; do
    echo ""
    read -r -p "Paste your free Google AI Studio API key from aistudio.google.com (or type 'skip' to add later): " RAW_KEY
    API_KEY="$(printf '%s' "$RAW_KEY" | tr -d '[:space:]"'\''')"
    if [ "$API_KEY" = "skip" ]; then
        break
    fi
    if [ "${#API_KEY}" -ge 20 ]; then
        sed -i "s|^GEMINI_API_KEY=.*|GEMINI_API_KEY=$API_KEY|" "$DIR/.env"
    else
        echo "  That does not look like a valid API key. Try again or type 'skip'."
    fi
done

echo "==> Running preflight self-test..."
PF_OUT="$("$DIR/.venv/bin/python" - <<'EOF' 2>&1 || true
import os
for mod in ("google.genai", "vosk", "onnxruntime", "sounddevice", "numpy", "httpx", "cryptography"):
    __import__(mod)
import sounddevice as sd
mics = [d for d in sd.query_devices() if d.get("max_input_channels", 0) > 0]
if not mics:
    print("WARN_NO_MIC")
assert os.path.isfile("models/silero_vad.onnx"), "Missing models/silero_vad.onnx"
assert os.path.isdir("models/vosk-model-small-en-in"), "Missing models/vosk-model-small-en-in"
print("PREFLIGHT_OK")
EOF
)"
if ! echo "$PF_OUT" | grep -q "PREFLIGHT_OK"; then
    echo ""
    echo "ERROR: Preflight self-test failed:"
    echo "$PF_OUT"
    echo "Manual check: run '$DIR/.venv/bin/python $DIR/aurelius.py' directly to inspect logs."
    exit 1
fi
if echo "$PF_OUT" | grep -q "WARN_NO_MIC"; then
    echo "  WARNING: No active microphone detected right now. Check your mic settings."
fi

SERVICE_DIR="$HOME/.config/systemd/user"
mkdir -p "$SERVICE_DIR"
cat <<EOF > "$SERVICE_DIR/aurelius-voice.service"
[Unit]
Description=Aurelius Hands-Free Gemini Live Voice Assistant
After=network-online.target pipewire.service pulseaudio.service
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=$DIR
ExecStart=$DIR/.venv/bin/python $DIR/aurelius.py
Restart=on-failure
RestartSec=5
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=default.target
EOF

if command -v systemctl >/dev/null 2>&1 && systemctl --user daemon-reload >/dev/null 2>&1; then
    APP_DIR="$HOME/.local/share/applications"
    mkdir -p "$APP_DIR"
    TOGGLE_CMD='bash -c '\''if systemctl --user is-active --quiet aurelius-voice.service; then systemctl --user stop aurelius-voice.service && command -v notify-send >/dev/null && notify-send -a Aurelius "Aurelius" "Stopped (OFF)"; else systemctl --user start aurelius-voice.service && command -v notify-send >/dev/null && notify-send -a Aurelius "Aurelius" "Started (ON) - Say Hey Aurelius"; fi'\'''
    cat <<EOF > "$APP_DIR/aurelius-toggle.desktop"
[Desktop Entry]
Type=Application
Name=Toggle Aurelius
Comment=Turn Aurelius voice assistant ON or OFF
Exec=$TOGGLE_CMD
Icon=audio-input-microphone
Terminal=false
Categories=Utility;AudioVideo;
EOF
    chmod +x "$APP_DIR/aurelius-toggle.desktop"
    if [ -d "$HOME/Desktop" ]; then
        cp "$APP_DIR/aurelius-toggle.desktop" "$HOME/Desktop/Aurelius-Toggle.desktop"
        chmod +x "$HOME/Desktop/Aurelius-Toggle.desktop"
        gio set "$HOME/Desktop/Aurelius-Toggle.desktop" metadata::trusted true 2>/dev/null || true
    fi

    systemctl --user import-environment DISPLAY XAUTHORITY DBUS_SESSION_BUS_ADDRESS || true
    systemctl --user daemon-reload
    if grep -qE '^GEMINI_API_KEY=.+' "$DIR/.env"; then
        systemctl --user enable --now aurelius-voice.service
        echo ""
        echo "Done! Aurelius is running in the background. Just say 'Hey Aurelius'!"
        echo "Logs: journalctl --user -u aurelius-voice.service -f"
        echo "Foreground debug mode: $DIR/.venv/bin/python $DIR/aurelius.py --active"
    else
        systemctl --user enable aurelius-voice.service
        echo ""
        echo "Setup complete, except GEMINI_API_KEY in $DIR/.env is empty."
        echo "Manual steps: edit '$DIR/.env' and add GEMINI_API_KEY=your_key, then run:"
        echo "  systemctl --user start aurelius-voice.service"
    fi
else
    echo ""
    echo "NOTE: systemd user session is not active (e.g., container or minimal desktop)."
    echo "You can run Aurelius directly anytime with:"
    echo "  $DIR/.venv/bin/python $DIR/aurelius.py"
fi
