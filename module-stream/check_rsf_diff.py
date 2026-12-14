#!/usr/bin/env python3
"""check_rsf_diff.py -- stream-ext.rsf must equal stream.rsf plus exactly
the documented opt-in grants (see stream-ext.rsf's header). Run by
build.sh and tools/run_all_selftests.py. Exit 0 = PASS."""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

EXPECTED_REMOVED = set()   # round 5: both run on core 1 (AffinityMask 3)
EXPECTED_ADDED = {
    "CanAccessCore2 : true",
    "MemoryMapping :",
    "- 0x1F000000 - 0x1F5FFFFF:r",
    '- "gsp::Gpu"',
    '- "ptm:u"',
    "FlushProcessDataCache : 84",
}


def lines(path):
    """Non-comment lines, whitespace-normalised ("Key : value")."""
    out = []
    with open(path) as f:
        for raw in f:
            s = raw.split("#", 1)[0].strip()
            if not s:
                continue
            if not s.startswith("-"):
                s = re.sub(r"\s*:\s*", " : ", s, count=1).strip()
            out.append(s)
    return out


def main():
    base = lines(os.path.join(HERE, "stream.rsf"))
    ext = lines(os.path.join(HERE, "stream-ext.rsf"))
    removed = set(base) - set(ext)
    added = set(ext) - set(base)
    if removed != EXPECTED_REMOVED or added != EXPECTED_ADDED:
        print("FAIL stream-ext.rsf drifted from stream.rsf")
        print("  removed:", sorted(removed), "expected:", sorted(EXPECTED_REMOVED))
        print("  added:  ", sorted(added), "expected:", sorted(EXPECTED_ADDED))
        return 1
    print("PASS stream-ext.rsf = stream.rsf + %d documented opt-in lines"
          % len(added))
    return 0


if __name__ == "__main__":
    sys.exit(main())
