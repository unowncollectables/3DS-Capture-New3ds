#!/bin/sh
# Builds launcher/3dscapture-launcher.cia (install with FBI) from the
# same ELF as the .3dsx. Needs makerom (devkitPro tools) and bannertool
# (https://github.com/carstene1ns/3ds-bannertool, built from source;
# looked for on PATH, then /workspace/tools-bin). Run after build.sh.
set -e
cd "$(dirname "$0")/.."
export DEVKITPRO="${DEVKITPRO:-/opt/devkitpro}"
export PATH="$DEVKITPRO/tools/bin:$PATH:/workspace/tools-bin"
[ -f 3dscapture-launcher.elf ] || { echo "FAIL cia: run launcher/build.sh first"; exit 1; }
command -v bannertool >/dev/null || { echo "SKIP cia: bannertool not found"; exit 0; }
bannertool makebanner -i cia/banner.png -a cia/banner.wav -o cia/banner.bnr >/dev/null
makerom -f cia -o 3dscapture-launcher.cia -elf 3dscapture-launcher.elf \
        -rsf cia/launcher.rsf -icon 3dscapture-launcher.smdh \
        -banner cia/banner.bnr -target t -exefslogo
rm -f cia/banner.bnr
echo "built ... 3dscapture-launcher.cia"
