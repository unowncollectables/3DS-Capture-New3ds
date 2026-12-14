#!/bin/sh
# One-command build for probe2: app .3dsx + both CXI variants.
# Sets the devkitPro environment and puts this tree's tools/ (vendored
# makerom/ctrtool) on PATH.
set -e
cd "$(dirname "$0")"

export DEVKITPRO="${DEVKITPRO:-/opt/devkitpro}"
export DEVKITARM="${DEVKITARM:-$DEVKITPRO/devkitARM}"
export PATH="$PWD/tools:$DEVKITARM/bin:$DEVKITPRO/tools/bin:$PATH"

if [ "$1" = "clean" ]; then
	make -f Makefile clean
	make -f Makefile.app clean
	exit 0
fi

make -f Makefile.app "$@"
make -f Makefile TARGET=probe2-baseline BUILD=build-base RSF=probe2.rsf "$@"
make -f Makefile TARGET=probe2-mapping BUILD=build-map RSF=probe2-map.rsf "$@"
