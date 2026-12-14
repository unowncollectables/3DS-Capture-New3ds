#!/bin/sh
# One-command build for the 3DS Capture Option B launcher (.3dsx).
# Same pattern as ~/workspace/3ds-capture/spike (which built a working
# .3dsx with this machine's devkitARM): set the devkitPro environment,
# then make. Builds against the INSTALLED devkitPro libctru.
set -e
cd "$(dirname "$0")"
export DEVKITPRO="${DEVKITPRO:-/opt/devkitpro}"
export DEVKITARM="${DEVKITARM:-$DEVKITPRO/devkitARM}"
export PATH="$DEVKITARM/bin:$DEVKITPRO/tools/bin:$PATH"
make "$@"
# Installable CIA of the same ELF (launcher/cia/, title 000400000CAA3000).
case " $* " in
	*" clean "*) rm -f 3dscapture-launcher.cia ;;
	*) sh cia/build_cia.sh ;;
esac
