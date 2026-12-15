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

Write-Host ""
Write-Host "Setup complete! Double-click run_aurelius.bat (or run '.\run_aurelius.bat') and say 'Aurelius'!"
