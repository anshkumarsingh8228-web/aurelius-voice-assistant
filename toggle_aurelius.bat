@echo off
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$procs = Get-CimInstance Win32_Process -Filter \"CommandLine LIKE '%%aurelius.py%%'\" -ErrorAction SilentlyContinue; " ^
  "Add-Type -AssemblyName System.Windows.Forms; " ^
  "$n = New-Object System.Windows.Forms.NotifyIcon; " ^
  "$n.Icon = [System.Drawing.SystemIcons]::Information; " ^
  "$n.Visible = $true; " ^
  "if ($procs) { " ^
  "  $procs | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }; " ^
  "  $n.ShowBalloonTip(3000, 'Aurelius', 'Stopped (OFF).', [System.Windows.Forms.ToolTipIcon]::Info); " ^
  "} else { " ^
  "  $pyw = if (Test-Path '.venv\Scripts\pythonw.exe') { '.venv\Scripts\pythonw.exe' } else { 'pythonw.exe' }; " ^
  "  Start-Process -FilePath $pyw -ArgumentList 'aurelius.py' -WorkingDirectory (Get-Location).Path -WindowStyle Hidden; " ^
  "  $n.ShowBalloonTip(3000, 'Aurelius', 'Started (ON). Say Hey Aurelius!', [System.Windows.Forms.ToolTipIcon]::Info); " ^
  "} " ^
  "Start-Sleep -Seconds 3; $n.Dispose()"
