# WITNESS (3DS Capture) -- one-time shortcut setup (Windows).
#
# Creates a "Witness (3DS Capture)" shortcut on your Desktop that opens
# The Witness (which includes the 3DS CAPTURE screen) with no console
# window. It uses this repo's own Python environment (.venv) so Pillow,
# the fast picture decoder, is always there.
#
#   Double-click INSTALL-CAPTURE.bat   (does everything, incl. -Setup)
#   or: right-click this file -> "Run with PowerShell"
#
# Switches:  -Setup      make the .venv and install requirements.txt
#                        first if it is missing (needs Python from
#                        python.org on this PC)
#            -StartMenu  also add the shortcut to the Start Menu
#            -NoPause    don't wait for Enter at the end
#
# Nothing else is touched: your existing "The Witness" shortcuts and
# any other Witness folder are left exactly as they are.

param(
    [switch]$Setup,
    [switch]$StartMenu,
    [switch]$NoPause
)

$appDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$repoDir = Split-Path -Parent $appDir
$launcher = Join-Path $appDir 'witness.pyw'
$icon = Join-Path $appDir 'witness.ico'
$venvPyw = Join-Path $repoDir '.venv\Scripts\pythonw.exe'
$venvPy = Join-Path $repoDir '.venv\Scripts\python.exe'

function Finish($code) {
    if (-not $NoPause) { Read-Host "Press Enter to close" }
    exit $code
}

if (-not (Test-Path $venvPyw)) {
    if (-not $Setup) {
        Write-Host "No .venv found at $repoDir" -ForegroundColor Red
        Write-Host "Run INSTALL-CAPTURE.bat (or this script with -Setup) first."
        Finish 1
    }
    $py = $null
    foreach ($name in @('py.exe', 'python.exe')) {
        $c = Get-Command $name -ErrorAction SilentlyContinue
        if ($c) { $py = $c.Source; break }
    }
    if (-not $py) {
        Write-Host "Python was not found on this PC." -ForegroundColor Red
        Write-Host "Install Python 3.12+ from https://www.python.org/downloads/"
        Write-Host "(tick 'Add python.exe to PATH'), then run this again."
        Finish 1
    }
    Write-Host "Making the Python environment (one time)..."
    if ($py -like '*\py.exe') { & $py -3 -m venv (Join-Path $repoDir '.venv') }
    else { & $py -m venv (Join-Path $repoDir '.venv') }
    if (-not (Test-Path $venvPyw)) {
        Write-Host "Could not create the Python environment." -ForegroundColor Red
        Finish 1
    }
}

if ($Setup) {
    Write-Host "Installing requirements (Pillow)..."
    & $venvPy -m pip install --disable-pip-version-check -q -r (Join-Path $repoDir 'requirements.txt')
}

$shell = New-Object -ComObject WScript.Shell
$places = @([Environment]::GetFolderPath('Desktop'))
if ($StartMenu) {
    $places += (Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs')
}
foreach ($dir in $places) {
    $lnkPath = Join-Path $dir 'Witness (3DS Capture).lnk'
    $lnk = $shell.CreateShortcut($lnkPath)
    $lnk.TargetPath = $venvPyw
    $lnk.Arguments = '"' + $launcher + '"'
    $lnk.WorkingDirectory = $appDir
    if (Test-Path $icon) { $lnk.IconLocation = $icon }
    $lnk.Description = 'The Witness with the built-in 3DS Capture screen'
    $lnk.Save()
    Write-Host "Created: $lnkPath"
}
Write-Host ""
Write-Host "Done. Double-click 'Witness (3DS Capture)' and open the 3DS CAPTURE tab." -ForegroundColor Green
Finish 0
