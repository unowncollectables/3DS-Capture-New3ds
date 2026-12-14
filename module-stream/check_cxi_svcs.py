#!/usr/bin/env python3
"""check_cxi_svcs.py -- the built CXIs' kernel SVC grants, read from the
exheader itself (not the RSF): 3dscapture.cxi must NOT grant
FlushProcessDataCache (0x54) and 3dscapture-ext.cxi must, because the
module only calls it after detecting the -ext VRAM window (fb_cache=flush,
docs/CAPTURE.md 4b). Every other SVC must be identical between the two.
Run by build.sh. Exit 0 = PASS."""
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
FLUSH = 0x54


def svcs(path):
    with open(path, "rb") as f:
        d = f.read(0x200 + 0x400)
    if d[0x100:0x104] != b"NCCH":
        raise SystemExit("FAIL %s: not an NCCH" % path)
    caps = struct.unpack_from("<28I", d, 0x200 + 0x370)
    out = set()
    for c in caps:
        if (c & 0xF8000000) == 0xF0000000:
            idx = (c >> 24) & 7
            out |= {idx * 24 + b for b in range(24) if (c >> b) & 1}
    return out


def main():
    base = os.path.join(HERE, "3dscapture.cxi")
    ext = os.path.join(HERE, "3dscapture-ext.cxi")
    if not (os.path.exists(base) and os.path.exists(ext)):
        print("SKIP check_cxi_svcs: CXIs not built")
        return 0
    a, b = svcs(base), svcs(ext)
    ok = FLUSH not in a and FLUSH in b and (b - {FLUSH}) == a
    print("%s check_cxi_svcs: default=%d SVCs (flush=%s) ext=%d SVCs (flush=%s)"
          % ("PASS" if ok else "FAIL", len(a), FLUSH in a, len(b), FLUSH in b))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
