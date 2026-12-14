#!/usr/bin/env python3
"""check_thread_prios.py -- every module thread priority must be allowed
by the exheader's Priority (svcCreateThread rejects a priority
numerically lower than the process's). Reads source/prio.h and the
Priority of stream.rsf and stream-ext.rsf, and refuses literal thread
priorities in main.c. Exit 0 = PASS."""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def rsf_priority(name):
    with open(os.path.join(HERE, name)) as f:
        for raw in f:
            m = re.match(r"\s*Priority\s*:\s*(\d+)\s*(#.*)?$", raw)
            if m:
                return int(m.group(1))
    return None


def main():
    bad = 0
    prios = {}
    with open(os.path.join(HERE, "source", "prio.h")) as f:
        for raw in f:
            m = re.match(r"#define\s+(PRIO_\w+)\s+(0x[0-9A-Fa-f]+|\d+)", raw)
            if m:
                prios[m.group(1)] = int(m.group(2), 0)
    if not prios:
        print("FAIL no PRIO_ constants in source/prio.h")
        return 1
    for rsf in ("stream.rsf", "stream-ext.rsf"):
        lim = rsf_priority(rsf)
        if lim is None:
            print("FAIL %s: no Priority line" % rsf)
            bad += 1
            continue
        for name, v in sorted(prios.items()):
            if v < lim or v > 0x3F:
                print("FAIL %s Priority %d (0x%02X): %s=0x%02X not allowed"
                      % (rsf, lim, lim, name, v))
                bad += 1
    # the built CXIs' own exheader (priority byte at 0x40F = Priority + 32,
    # matches makerom's encoding as seen in the 36686fb/fed0350 CXIs)
    for rsf, cxi in (("stream.rsf", "3dscapture.cxi"), ("stream-ext.rsf", "3dscapture-ext.cxi")):
        path = os.path.join(HERE, cxi)
        if os.path.exists(path):
            with open(path, "rb") as f:
                d = f.read(0x410)
            if d[0x40F] - 32 != rsf_priority(rsf):
                print("FAIL %s exheader priority byte %d != RSF Priority %d + 32"
                      % (cxi, d[0x40F], rsf_priority(rsf)))
                bad += 1
    # main.c: no literal priorities, and every threadCreate goes through
    # create_logged() (so every result is logged)
    with open(os.path.join(HERE, "source", "main.c")) as f:
        src = f.read()
    for i, line in enumerate(src.splitlines(), 1):
        code = line.split("//", 1)[0]
        if re.search(r"\b\w*prio\w*\s*=[^=].*0x[0-9A-Fa-f]{2}\b", code):
            print("FAIL main.c:%d literal priority: %s" % (i, line.strip()))
            bad += 1
    calls = [m.start() for m in re.finditer(r"\bthreadCreate\s*\(", src)]
    if len(calls) != 1:
        print("FAIL main.c has %d threadCreate calls; expected exactly 1 (inside create_logged)" % len(calls))
        bad += 1
    if bad:
        return 1
    print("PASS %d thread priorities all allowed by the exheader Priority (%s)"
          % (len(prios), ", ".join("%s=%d" % (r, rsf_priority(r)) for r in ("stream.rsf", "stream-ext.rsf"))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
