#!/bin/sh
# One-command build for the 3DS Capture build-chain lane.
# Sets the devkitPro environment and puts this lane's tools/ (makerom,
# ctrtool) on PATH, then builds hello.cxi from source.
set -e
cd "$(dirname "$0")"

export DEVKITPRO="${DEVKITPRO:-/opt/devkitpro}"
export DEVKITARM="${DEVKITARM:-$DEVKITPRO/devkitARM}"
export PATH="$PWD/tools:$DEVKITARM/bin:$DEVKITPRO/tools/bin:$PATH"

make "$@"
