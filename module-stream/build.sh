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

# Gate: the streaming module must carry its own program ID. A ...caa01
# sysmodule ID panics Luma's PM on the direct-LaunchTitle path
# (BUILDING.md section 4), and the probe family uses ...caa01.
case " $* " in
	*" clean "*) ;;
	*) python3 check_rsf_diff.py
	   python3 check_thread_prios.py
	   python3 verify_cxi.py 3dscapture.cxi --expect-program-id 00040130000caa02
	   python3 verify_cxi.py 3dscapture-ext.cxi --expect-program-id 00040130000caa02
	   python3 check_cxi_svcs.py ;;
esac
