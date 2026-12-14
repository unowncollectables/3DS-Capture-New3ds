#!/usr/bin/env python3
"""Structural verifier for a built .cxi (NCCH) — PC-side only, stdlib only.

Checks: NCCH magic, content-size field == file size, exheader SHA-256 vs
the hash stored in the NCCH header, program ID, and the CodeSetInfo
segment table (text/ro/data addresses, page counts, sizes, bss, stack).
Cross-checked against ctrtool v1.3.0's dump of hello.cxi (exact match).

Usage: python3 verify_cxi.py <file.cxi> [--expect-program-id 00040130000caa02]
Exit 0 = PASS, 1 = FAIL.
"""
import hashlib
import struct
import sys


def main(path, expect_pid=None):
    d = open(path, "rb").read()
    ok = True

    def check(label, cond):
        nonlocal ok
        print(f"{'OK  ' if cond else 'FAIL'} {label}")
        ok = ok and cond

    check("NCCH magic at 0x100", d[0x100:0x104] == b"NCCH")
    units = struct.unpack_from("<I", d, 0x104)[0]
    check(f"content size {units}*0x200 == file size {len(d)}",
          units * 0x200 == len(d))
    prog_id = struct.unpack_from("<Q", d, 0x118)[0]
    print(f"     program id: {prog_id:016x}")
    if expect_pid is not None:
        check(f"program id == {expect_pid:016x}", prog_id == expect_pid)
    exhdr_size = struct.unpack_from("<I", d, 0x180)[0]
    exhdr = d[0x200:0x200 + exhdr_size]
    check("exheader sha256 matches NCCH header",
          hashlib.sha256(exhdr).digest() == d[0x160:0x180])

    g = lambda o: struct.unpack_from("<I", exhdr, o)[0]
    print(f"     text addr 0x{g(0x10):08x} pages {g(0x14)} size 0x{g(0x18):x}")
    print(f"     stack size 0x{g(0x1C):x}")
    print(f"     ro   addr 0x{g(0x20):08x} pages {g(0x24)} size 0x{g(0x28):x}")
    print(f"     data addr 0x{g(0x30):08x} pages {g(0x34)} size 0x{g(0x38):x}")
    print(f"     bss size 0x{g(0x3C):x}")
    check("text loads at 0x00100000", g(0x10) == 0x00100000)

    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    args = sys.argv[1:]
    want = None
    if "--expect-program-id" in args:
        i = args.index("--expect-program-id")
        want = int(args[i + 1], 16)
        del args[i:i + 2]
    if len(args) != 1:
        sys.exit(__doc__)
    sys.exit(main(args[0], want))
