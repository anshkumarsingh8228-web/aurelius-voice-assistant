$ErrorActionPreference = "Stop"
$Dir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Dir

function Find-RealPython {
    foreach ($ver in @("-3.12", "-3.11", "-3.10")) {
        $pyLauncher = Get-Command py -ErrorAction SilentlyContinue
        if ($pyLauncher) {
            try {
                $p = & py $ver -c "import sys; print(sys.executable)" 2>$null
                if ($p -and (Test-Path $p) -and ($p -notlike "*\WindowsApps\*")) { return $p.Trim() }
            } catch {}
        }
    }
    foreach ($cmd in @("python", "python3")) {
        $c = Get-Command $cmd -ErrorAction SilentlyContinue
        if ($c -and $c.Source -and ($c.Source -notlike "*\WindowsApps\*")) {
            try {
                $v = & $c.Source -c "import sys; print(f'{sys.version_info[0]}.{sys.version_info[1]}')" 2>$null
                if ($v -match "^3\.(10|11|12)$") { return $c.Source }
            } catch {}
        }
    }
    foreach ($base in @("$env:LocalAppData\Programs\Python", "$env:ProgramFiles", "C:\")) {
        foreach ($sub in @("Python312", "Python311", "Python310")) {
            $cand = Join-Path $base "$sub\python.exe"
            if (Test-Path $cand) { return $cand }
        }
    }
    return $null
}

$PyExe = Find-RealPython
if (-not $PyExe) {
    Write-Host "==> Python 3.10-3.12 not found. Installing Python 3.12 via winget..."
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if (-not $winget) {
        throw "Python 3.11/3.12 and winget were not found. Please install Python 3.12 from python.org (check 'Add python.exe to PATH') and re-run."
    }
    winget install --id Python.Python.3.12 -e --source winget --silent --accept-package-agreements --accept-source-agreements
    try { $ErrorActionPreference = "Continue"; winget install --id Microsoft.VCRedist.2015+.x64 -e --source winget --silent --accept-package-agreements --accept-source-agreements *> $null } catch {} finally { $ErrorActionPreference = "Stop"; $global:LASTEXITCODE = 0 }
    $env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path", "User")
    $PyExe = Find-RealPython
    if (-not $PyExe) {
        throw "Python 3.12 was installed, please open a new PowerShell window and re-run .\install_windows.ps1."
    }
}

Write-Host "==> Creating Python virtual environment (.venv) using $PyExe..."
& $PyExe -m venv "$Dir\.venv"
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

$hasKey = [bool](Select-String -Path "$Dir\.env" -Pattern "^GEMINI_API_KEY=.+" -Quiet)
if (-not $hasKey) {
    Write-Host ""
    Write-Host "WARNING: GEMINI_API_KEY in $Dir\.env is empty! Add your free key from aistudio.google.com, then run .\run_aurelius.bat." -ForegroundColor Yellow
    exit 0
}

Write-Host "==> Starting Aurelius in the background (24/7 mode)..."
Get-CimInstance Win32_Process -Filter "CommandLine LIKE '%aurelius.py%'" -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
$pyw = "$Dir\.venv\Scripts\pythonw.exe"
if (Test-Path $pyw) {
    Start-Process -FilePath $pyw -ArgumentList "aurelius.py" -WorkingDirectory $Dir -WindowStyle Hidden
} else {
    Start-Process -FilePath "$Dir\run_aurelius.bat" -WorkingDirectory $Dir -WindowStyle Minimized
}

Write-Host ""
Write-Host "Setup complete! Aurelius is now running 24/7 in the background and will auto-start with Windows."
Write-Host "Say 'Hey Aurelius' to talk, or say 'startup band karo' anytime to disable auto-start."
