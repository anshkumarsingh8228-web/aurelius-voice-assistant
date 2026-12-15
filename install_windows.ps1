$ErrorActionPreference = "Stop"
$Dir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Dir
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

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

function Refresh-UserPath {
    $env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path", "User")
}

function Invoke-WithRetry {
    param([int]$Attempts = 3, [string]$Label = "Operation", [scriptblock]$Action)
    for ($i = 1; $i -le $Attempts; $i++) {
        try {
            & $Action
            return
        } catch {
            if ($i -eq $Attempts) { throw }
            Write-Host "  Retry $i/$Attempts for $Label failed: $($_.Exception.Message)" -ForegroundColor Yellow
            Start-Sleep -Seconds (2 * $i)
        }
    }
}

function Download-Safe {
    param([string]$Url, [string]$OutFile, [string]$Label = "file")
    $tmp = "$OutFile.tmp"
    Invoke-WithRetry -Attempts 3 -Label $Label -Action {
        if (Test-Path $tmp) { Remove-Item $tmp -Force -ErrorAction SilentlyContinue }
        try {
            Invoke-WebRequest -Uri $Url -OutFile $tmp -UseBasicParsing
        } catch {
            $curlExe = Get-Command curl.exe -ErrorAction SilentlyContinue
            if (-not $curlExe) { throw }
            & $curlExe.Source -fsSL $Url -o $tmp
            if ($LASTEXITCODE -ne 0) { throw "curl failed with exit code $LASTEXITCODE" }
        }
        if (-not (Test-Path $tmp) -or (Get-Item $tmp).Length -lt 1024) {
            throw "Downloaded file was empty or incomplete."
        }
        Move-Item -Path $tmp -Destination $OutFile -Force
    }
}

$PyExe = Find-RealPython
if (-not $PyExe) {
    Write-Host "==> Python 3.10-3.12 not found. Attempting automatic install..."
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if ($winget) {
        Write-Host "==> Trying winget (Python 3.12 + VC++ Redistributable)..."
        try {
            $ErrorActionPreference = "Continue"
            winget install --id Python.Python.3.12 -e --source winget --silent --accept-package-agreements --accept-source-agreements
            winget install --id Microsoft.VCRedist.2015+.x64 -e --source winget --silent --accept-package-agreements --accept-source-agreements *> $null
        } catch {} finally {
            $ErrorActionPreference = "Stop"
            $global:LASTEXITCODE = 0
        }
        Refresh-UserPath
        $PyExe = Find-RealPython
    }

    if (-not $PyExe) {
        Write-Host "==> Fallback: downloading official Python 3.12.10 installer from python.org..."
        $arch = if ([Environment]::Is64BitOperatingSystem) { "-amd64" } else { "" }
        $pyUrl = "https://www.python.org/ftp/python/3.12.10/python-3.12.10$arch.exe"
        $pySetup = Join-Path $env:TEMP "python-3.12.10$arch.exe"
        try {
            Download-Safe -Url $pyUrl -OutFile $pySetup -Label "Python 3.12.10 installer"
            $proc = Start-Process -FilePath $pySetup -ArgumentList "/quiet InstallAllUsers=0 PrependPath=1 Include_test=0" -Wait -PassThru
            Remove-Item $pySetup -Force -ErrorAction SilentlyContinue
            Refresh-UserPath
            $PyExe = Find-RealPython
        } catch {
            Write-Host "  Direct python.org download/install failed: $($_.Exception.Message)" -ForegroundColor Yellow
        }
    }

    if (-not $PyExe) {
        Write-Host ""
        Write-Host "ERROR: Automatic Python 3.12 setup could not complete." -ForegroundColor Red
        Write-Host "Manual steps to fix in 1 minute:" -ForegroundColor Cyan
        Write-Host "  1. Open https://www.python.org/downloads/windows/ and download Python 3.12 (64-bit)."
        Write-Host "  2. In the installer, CHECK 'Add python.exe to PATH' at the bottom, then click Install Now."
        Write-Host "  3. Close this window, open a new PowerShell in '$Dir', and re-run:"
        Write-Host "     powershell -ExecutionPolicy Bypass -File .\install_windows.ps1"
        exit 1
    }
}

Write-Host "==> Creating Python virtual environment (.venv) using $PyExe..."
if (-not (Test-Path "$Dir\.venv\Scripts\python.exe")) {
    & $PyExe -m venv "$Dir\.venv"
}
Invoke-WithRetry -Attempts 3 -Label "pip packages" -Action {
    & "$Dir\.venv\Scripts\python.exe" -m pip install --upgrade pip -q
    & "$Dir\.venv\Scripts\pip.exe" install -r "$Dir\requirements.txt"
    if ($LASTEXITCODE -ne 0) { throw "pip install exited with code $LASTEXITCODE" }
}

Write-Host "==> Downloading offline wake-word & VAD models (~38 MB)..."
New-Item -ItemType Directory -Force -Path "$Dir\models" | Out-Null
if (-not (Test-Path "$Dir\models\silero_vad.onnx")) {
    Download-Safe -Url "https://github.com/snakers4/silero-vad/raw/master/src/silero_vad/data/silero_vad.onnx" -OutFile "$Dir\models\silero_vad.onnx" -Label "Silero VAD model"
}
if (-not (Test-Path "$Dir\models\vosk-model-small-en-in")) {
    $voskZip = Join-Path $env:TEMP "vosk-model.zip"
    Download-Safe -Url "https://alphacephei.com/vosk/models/vosk-model-small-en-in-0.4.zip" -OutFile $voskZip -Label "Vosk speech model"
    if (Test-Path "$Dir\models\vosk-model-small-en-in-0.4") { Remove-Item "$Dir\models\vosk-model-small-en-in-0.4" -Recurse -Force }
    Expand-Archive -Path $voskZip -DestinationPath "$Dir\models" -Force
    Rename-Item "$Dir\models\vosk-model-small-en-in-0.4" "$Dir\models\vosk-model-small-en-in"
    Remove-Item $voskZip -Force -ErrorAction SilentlyContinue
}

if (-not (Test-Path "$Dir\.env")) {
    Copy-Item "$Dir\config.example.env" "$Dir\.env"
}
$hasKey = [bool](Select-String -Path "$Dir\.env" -Pattern "^GEMINI_API_KEY=.+" -Quiet)
while (-not $hasKey) {
    Write-Host ""
    $rawKey = Read-Host "Paste your free Google AI Studio API key from aistudio.google.com (or type 'skip' to add later)"
    $key = ($rawKey -replace '[\s"'''']', '')
    if ($key -eq "skip") { break }
    if ($key.Length -ge 20) {
        (Get-Content "$Dir\.env") -replace "^GEMINI_API_KEY=.*", "GEMINI_API_KEY=$key" | Set-Content "$Dir\.env"
        $hasKey = $true
    } else {
        Write-Host "  That doesn't look like a valid API key. Try again or type 'skip'." -ForegroundColor Yellow
    }
}

Write-Host "==> Enabling automatic Windows startup & Desktop toggle shortcut..."
try {
    & "$Dir\.venv\Scripts\python.exe" -c "import sys; sys.path.insert(0, r'$Dir'); import platform_windows as pw; res = pw.startup_control('on'); assert res.get('ok'), res"
} catch {
    Write-Host "  Warning: Could not enable Windows auto-startup ($($_.Exception.Message)). You can always run .\run_aurelius.bat manually." -ForegroundColor Yellow
}
try {
    $desk = [Environment]::GetFolderPath("Desktop")
    if ($desk -and (Test-Path $desk)) {
        & "$Dir\.venv\Scripts\python.exe" -c "import win32com.client; sc=win32com.client.Dispatch('WScript.Shell').CreateShortcut(r'$desk\Toggle Aurelius.lnk'); sc.TargetPath=r'$Dir\toggle_aurelius.bat'; sc.WorkingDirectory=r'$Dir'; sc.WindowStyle=7; sc.IconLocation='shell32.dll,168'; sc.Save()"
    }
} catch {}

Write-Host "==> Running preflight self-test..."
$preflight = @'
import os, sys
for mod in ("google.genai", "vosk", "onnxruntime", "sounddevice", "numpy", "httpx", "cryptography", "win32clipboard", "pycaw", "pyautogui"):
    __import__(mod)
import sounddevice as sd
devs = sd.query_devices()
mics = [d for d in devs if d.get("max_input_channels", 0) > 0]
if not mics:
    print("WARN_NO_MIC")
assert os.path.isfile("models/silero_vad.onnx"), "Missing models/silero_vad.onnx"
assert os.path.isdir("models/vosk-model-small-en-in"), "Missing models/vosk-model-small-en-in"
print("PREFLIGHT_OK")
'@
$pfOut = $preflight | & "$Dir\.venv\Scripts\python.exe" - 2>&1
if ($LASTEXITCODE -ne 0 -or ($pfOut -notcontains "PREFLIGHT_OK")) {
    Write-Host ""
    Write-Host "ERROR: Preflight check failed:" -ForegroundColor Red
    Write-Host ($pfOut | Out-String)
    Write-Host "Manual troubleshooting:" -ForegroundColor Cyan
    Write-Host "  1. If you see a missing DLL / Visual C++ error, install: https://aka.ms/vs/17/release/vc_redist.x64.exe"
    Write-Host "  2. Run .\run_aurelius.bat to see exact live errors in a visible terminal."
    exit 1
}
if ($pfOut -contains "WARN_NO_MIC") {
    Write-Host "  Warning: No active microphone detected right now. Plug in or enable a mic in Windows Sound Settings." -ForegroundColor Yellow
}

if (-not $hasKey) {
    Write-Host ""
    Write-Host "Setup complete, except GEMINI_API_KEY in $Dir\.env is still empty." -ForegroundColor Yellow
    Write-Host "Manual next steps:" -ForegroundColor Cyan
    Write-Host "  1. Open $Dir\.env in Notepad and paste your key after GEMINI_API_KEY="
    Write-Host "  2. Double-click run_aurelius.bat (or re-run this script) to start Aurelius."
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
Write-Host "Setup complete! Aurelius is running in the background and will auto-start with Windows." -ForegroundColor Green
Write-Host "Say 'Hey Aurelius' to talk."
Write-Host "Troubleshooting tip: if you don't hear the chime, run .\run_aurelius.bat to see live logs (or check $Dir\aurelius_data\aurelius.log)."
