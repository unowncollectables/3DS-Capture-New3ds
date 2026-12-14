#!/bin/sh
# One-command build for the 3DS Capture streaming sysmodule (Lane 11).
# Copied from lanes/buildchain/build.sh: sets the devkitPro environment
# and puts this tree's tools/ (makerom, ctrtool) on PATH, then builds
# 3dscapture.cxi from source.
set -e
cd "$(dirname "$0")"

export DEVKITPRO="${DEVKITPRO:-/opt/devkitpro}"
export DEVKITARM="${DEVKITARM:-$DEVKITPRO/devkitARM}"
export PATH="$PWD/tools:$DEVKITARM/bin:$DEVKITPRO/tools/bin:$PATH"

make "$@"
