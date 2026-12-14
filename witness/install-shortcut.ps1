# THE WITNESS -- one-time shortcut setup (Windows).
#
# Right-click this file -> "Run with PowerShell" (once). It finds
# pythonw.exe, then creates "The Witness" shortcuts on the Desktop
# and in the Start Menu, with the app's icon. From then on the app
# launches like any other program: double-click, no console window,
# no terminal left hanging around.
#
# Nothing is installed and nothing is copied: the shortcuts point
# into this folder, so keep the folder where it is. Re-run this
# script if you move it.

$ErrorActionPreference = 'Stop'
$appDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$launcher = Join-Path $appDir 'witness.pyw'
$icon = Join-Path $appDir 'witness.ico'

# -- find pythonw.exe (the windowed Python: no console) -----------
$pythonw = $null
$cmd = Get-Command pythonw.exe -ErrorAction SilentlyContinue
if ($cmd) { $pythonw = $cmd.Source }
if (-not $pythonw) {
    $cmd = Get-Command pyw.exe -ErrorAction SilentlyContinue
    if ($cmd) { $pythonw = $cmd.Source }
}
if (-not $pythonw) {
    $candidates = @(
        "$env:LOCALAPPDATA\Programs\Python",
        "$env:ProgramFiles",
        "${env:ProgramFiles(x86)}"
    )
    foreach ($base in $candidates) {
        if ($base -and (Test-Path $base)) {
            $hit = Get-ChildItem -Path $base -Filter pythonw.exe `
                -Recurse -ErrorAction SilentlyContinue |
                Select-Object -First 1
            if ($hit) { $pythonw = $hit.FullName; break }
        }
    }
}
if (-not $pythonw) {
    Write-Host ""
    Write-Host "Python was not found on this PC." -ForegroundColor Red
    Write-Host "Install Python from https://www.python.org/downloads/"
    Write-Host "(tick 'Add python.exe to PATH'), then run this script again."
    Read-Host "Press Enter to close"
    exit 1
}

# -- create the shortcuts ------------------------------------------
$shell = New-Object -ComObject WScript.Shell
$places = @(
    [Environment]::GetFolderPath('Desktop'),
    (Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs')
)
foreach ($dir in $places) {
    $lnkPath = Join-Path $dir 'The Witness.lnk'
    $lnk = $shell.CreateShortcut($lnkPath)
    $lnk.TargetPath = $pythonw
    $lnk.Arguments = '"' + $launcher + '"'
    $lnk.WorkingDirectory = $appDir
    if (Test-Path $icon) { $lnk.IconLocation = $icon }
    $lnk.Description = 'THE WITNESS -- live log receiver for the New 3DS ports'
    $lnk.Save()
    Write-Host "Created: $lnkPath"
}

Write-Host ""
Write-Host "Done. 'The Witness' is on your Desktop and in the Start Menu." `
    -ForegroundColor Green
Write-Host "Double-click it to launch -- no console window."
Read-Host "Press Enter to close"
