@echo off
rem The Witness - one-time shortcut installer.
rem Double-click this file once. It creates "The Witness" shortcuts
rem on your Desktop and in your Start Menu, with the app's icon,
rem launching witness.pyw under pythonw.exe (no console window).
setlocal
set "APPDIR=%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$app = '%APPDIR%';" ^
  "$pyw = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source;" ^
  "if (-not $pyw) { $pyw = (Get-Command pyw.exe -ErrorAction SilentlyContinue).Source };" ^
  "if (-not $pyw) { foreach ($p in @(\"$env:LOCALAPPDATA\Programs\Python\", 'C:\Python312', 'C:\Python311', 'C:\Python310')) { $c = Get-ChildItem $p -Filter pythonw.exe -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1; if ($c) { $pyw = $c.FullName; break } } };" ^
  "if (-not $pyw) { Write-Host 'Python not found - install Python from python.org first.' -ForegroundColor Red; pause; exit 1 };" ^
  "$ws = New-Object -ComObject WScript.Shell;" ^
  "foreach ($dir in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('StartMenu'))) {" ^
  "  $lnk = $ws.CreateShortcut((Join-Path $dir 'The Witness.lnk'));" ^
  "  $lnk.TargetPath = $pyw;" ^
  "  $lnk.Arguments = '\"' + (Join-Path $app 'witness.pyw') + '\"';" ^
  "  $lnk.WorkingDirectory = $app;" ^
  "  $ico = Join-Path $app 'witness.ico'; if (Test-Path $ico) { $lnk.IconLocation = $ico };" ^
  "  $lnk.Save();" ^
  "};" ^
  "Write-Host 'Done - The Witness is on your Desktop and in your Start Menu.' -ForegroundColor Green;"
echo.
pause
