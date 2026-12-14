#!/usr/bin/env python3
"""check_no_gsp_events.py -- the module must never hook GSP vblank or
any other GSP interrupt event: a sysmodule that registers an interrupt
relay queue (or runs libctru's gfx/gsp event thread) takes vblank events
the game's own present loop is waiting for. The only GSP use allowed is
the optional one-shot IPC in fbsrc_3ds.c (fb_method=gsp, command 0x18
ImportDisplayCaptureInfo), which registers nothing. Scans module-stream/
source/*.c and *.h for the libctru entry points that do. Exit 0 = PASS."""
import glob
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
FORBIDDEN = [
    r"\bgspInit\b", r"\bgspExit\b", r"\bgspWaitForEvent\b", r"\bgspWaitForAnyEvent\b",
    r"\bgspWaitForVBlank", r"\bgspSetEventCallback\b", r"\bgspPresentBuffer\b",
    r"\bGSPGPU_RegisterInterruptRelayQueue\b", r"\bGSPGPU_UnregisterInterruptRelayQueue\b",
    r"\bGSPGPU_AcquireRight\b", r"\bgfxInit\b", r"\bgfxSwapBuffers\b", r"\bgfxFlushBuffers\b",
    r"\baptInit\b.*\n(?!.*legacy)",   # aptInit is only allowed in sysinit.c's legacy path
]


def strip_comments(text):
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return re.sub(r"//[^\n]*", "", text)


def main():
    bad = []
    files = sorted(glob.glob(os.path.join(HERE, "source", "*.c")) +
                   glob.glob(os.path.join(HERE, "source", "*.h")))
    for path in files:
        base = os.path.basename(path)
        with open(path) as f:
            text = strip_comments(f.read())
        for pat in FORBIDDEN:
            for m in re.finditer(pat, text):
                line = text.count("\n", 0, m.start()) + 1
                bad.append("%s:%d: %s" % (base, line, m.group(0)))
    if bad:
        print("FAIL GSP event use in module-stream/source:", *bad, sep="\n  ")
        return 1
    print("PASS no GSP vblank/interrupt hooks in %d source files" % len(files))
    return 0


if __name__ == "__main__":
    sys.exit(main())
