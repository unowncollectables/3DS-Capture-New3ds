@echo off
rem Witness (3DS Capture) - one-time setup. Double-click this file once.
rem Makes the Python environment, installs Pillow, and puts a
rem "Witness (3DS Capture)" shortcut on your Desktop.
setlocal
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install-capture-shortcut.ps1" -Setup
