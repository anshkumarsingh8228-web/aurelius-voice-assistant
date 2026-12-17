@echo off
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "Add-Type -AssemblyName System.Windows.Forms, System.Drawing; " ^
  "function Get-AureliusProcs { Get-CimInstance Win32_Process -Filter \"CommandLine LIKE '%%aurelius.py%%'\" -ErrorAction SilentlyContinue }; " ^
  "$f = New-Object System.Windows.Forms.Form; " ^
  "$f.Text = 'Aurelius'; $f.Size = New-Object System.Drawing.Size(290, 150); " ^
  "$f.StartPosition = 'CenterScreen'; $f.FormBorderStyle = 'FixedDialog'; " ^
  "$f.MaximizeBox = $false; $f.MinimizeBox = $false; $f.TopMost = $true; " ^
  "$lbl = New-Object System.Windows.Forms.Label; $lbl.SetBounds(16, 16, 245, 42); " ^
  "$lbl.TextAlign = 'MiddleCenter'; $lbl.Font = New-Object System.Drawing.Font('Segoe UI', 10, [System.Drawing.FontStyle]::Bold); " ^
  "$btn = New-Object System.Windows.Forms.Button; $btn.SetBounds(22, 68, 115, 32); " ^
  "$cls = New-Object System.Windows.Forms.Button; $cls.SetBounds(145, 68, 110, 32); $cls.Text = 'Close'; " ^
  "$cls.Add_Click({ $f.Close() }); " ^
  "function Update-UI { " ^
  "  if (Get-AureliusProcs) { " ^
  "    $lbl.Text = \"Aurelius: ON (Listening)`r`nSay 'Hey Aurelius'\"; $lbl.ForeColor = [System.Drawing.Color]::ForestGreen; $btn.Text = 'Turn OFF'; " ^
  "  } else { " ^
  "    $lbl.Text = \"Aurelius: OFF (Stopped)`r`nVoice assistant is off\"; $lbl.ForeColor = [System.Drawing.Color]::Crimson; $btn.Text = 'Turn ON'; " ^
  "  } " ^
  "}; " ^
  "$btn.Add_Click({ " ^
  "  $p = Get-AureliusProcs; " ^
  "  if ($p) { $p | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue } } " ^
  "  else { " ^
  "    $pyw = if (Test-Path '.venv\Scripts\pythonw.exe') { '.venv\Scripts\pythonw.exe' } else { 'pythonw.exe' }; " ^
  "    Start-Process -FilePath $pyw -ArgumentList 'aurelius.py' -WorkingDirectory (Get-Location).Path -WindowStyle Hidden; " ^
  "  } " ^
  "  Start-Sleep -Milliseconds 500; Update-UI " ^
  "}); " ^
  "$f.Controls.AddRange(@($lbl, $btn, $cls)); Update-UI; [void]$f.ShowDialog()"
