#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

echo "==> Installing system dependencies (xdotool, wmctrl, curl, unzip)..."
if command -v apt-get >/dev/null 2>&1; then
    sudo apt-get update -qq
    sudo apt-get install -y xdotool wmctrl curl unzip python3-venv python3-pip
elif command -v dnf >/dev/null 2>&1; then
    sudo dnf install -y xdotool wmctrl curl unzip python3-pip
elif command -v pacman >/dev/null 2>&1; then
    sudo pacman -S --needed --noconfirm xdotool wmctrl curl unzip python-pip
fi

echo "==> Creating Python virtual environment (.venv)..."
python3 -m venv "$DIR/.venv"
"$DIR/.venv/bin/pip" install --upgrade pip -q
"$DIR/.venv/bin/pip" install -r "$DIR/requirements.txt"

echo "==> Downloading offline wake-word & VAD models (~38 MB)..."
mkdir -p "$DIR/models"
if [ ! -f "$DIR/models/silero_vad.onnx" ]; then
    curl -fsSL "https://github.com/snakers4/silero-vad/raw/master/src/silero_vad/data/silero_vad.onnx" -o "$DIR/models/silero_vad.onnx"
fi
if [ ! -d "$DIR/models/vosk-model-small-en-in" ]; then
    curl -fsSL "https://alphacephei.com/vosk/models/vosk-model-small-en-in-0.4.zip" -o /tmp/vosk-model.zip
    unzip -q -o /tmp/vosk-model.zip -d "$DIR/models"
    mv "$DIR/models/vosk-model-small-en-in-0.4" "$DIR/models/vosk-model-small-en-in"
    rm -f /tmp/vosk-model.zip
fi

if [ ! -f "$DIR/.env" ]; then
    cp "$DIR/config.example.env" "$DIR/.env"
    chmod 600 "$DIR/.env"
    echo ""
    read -r -p "Paste your free Google AI Studio API key (from aistudio.google.com): " API_KEY
    if [ -n "$API_KEY" ]; then
        sed -i "s|^GEMINI_API_KEY=.*|GEMINI_API_KEY=$API_KEY|" "$DIR/.env"
    fi
fi

SERVICE_DIR="$HOME/.config/systemd/user"
mkdir -p "$SERVICE_DIR"
cat <<EOF > "$SERVICE_DIR/jarvis-voice.service"
[Unit]
Description=Jarvis Hands-Free Gemini Live Voice Assistant
After=network-online.target pipewire.service pulseaudio.service
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=$DIR
ExecStart=$DIR/.venv/bin/python $DIR/jarvis.py
Restart=on-failure
RestartSec=5
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=default.target
EOF

systemctl --user daemon-reload
systemctl --user enable --now jarvis-voice.service

echo ""
echo "Done! Jarvis is running in the background. Just say 'Jarvis'!"
echo "Logs: journalctl --user -u jarvis-voice.service -f"
