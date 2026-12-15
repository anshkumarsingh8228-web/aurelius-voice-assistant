$ErrorActionPreference = "Stop"
$Dir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Dir

Write-Host "==> Creating Python virtual environment (.venv)..."
python -m venv "$Dir\.venv"
& "$Dir\.venv\Scripts\python.exe" -m pip install --upgrade pip -q
& "$Dir\.venv\Scripts\pip.exe" install -r "$Dir\requirements.txt"

Write-Host "==> Downloading offline wake-word & VAD models (~38 MB)..."
New-Item -ItemType Directory -Force -Path "$Dir\models" | Out-Null
if (-not (Test-Path "$Dir\models\silero_vad.onnx")) {
    Invoke-WebRequest -Uri "https://github.com/snakers4/silero-vad/raw/master/src/silero_vad/data/silero_vad.onnx" -OutFile "$Dir\models\silero_vad.onnx"
}
if (-not (Test-Path "$Dir\models\vosk-model-small-en-in")) {
    Invoke-WebRequest -Uri "https://alphacephei.com/vosk/models/vosk-model-small-en-in-0.4.zip" -OutFile "$env:TEMP\vosk-model.zip"
    Expand-Archive -Path "$env:TEMP\vosk-model.zip" -DestinationPath "$Dir\models" -Force
    Rename-Item "$Dir\models\vosk-model-small-en-in-0.4" "$Dir\models\vosk-model-small-en-in"
    Remove-Item "$env:TEMP\vosk-model.zip" -Force
}

if (-not (Test-Path "$Dir\.env")) {
    Copy-Item "$Dir\config.example.env" "$Dir\.env"
    $key = Read-Host "Paste your free Google AI Studio API key (from aistudio.google.com)"
    if ($key) {
        (Get-Content "$Dir\.env") -replace "^GEMINI_API_KEY=.*", "GEMINI_API_KEY=$key" | Set-Content "$Dir\.env"
    }
}

Write-Host "==> Enabling automatic Windows startup..."
& "$Dir\.venv\Scripts\python.exe" -c "import sys; sys.path.insert(0, r'$Dir'); import platform_windows as pw; res = pw.startup_control('on'); assert res.get('ok'), res"

Write-Host "==> Starting Aurelius in the background (24/7 mode)..."
$pyw = "$Dir\.venv\Scripts\pythonw.exe"
if (Test-Path $pyw) {
    Start-Process -FilePath $pyw -ArgumentList "aurelius.py" -WorkingDirectory $Dir -WindowStyle Hidden
} else {
    Start-Process -FilePath "$Dir\run_aurelius.bat" -WorkingDirectory $Dir -WindowStyle Minimized
}

Write-Host ""
Write-Host "Setup complete! Aurelius is now running 24/7 in the background and will auto-start with Windows."
Write-Host "Say 'Hey Aurelius' to talk, or say 'startup band karo' anytime to disable auto-start."
