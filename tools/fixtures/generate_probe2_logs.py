#!/usr/bin/env python3
"""Generate the five synthetic probe-2 fixture logs used by
tools/selftest_session_triage.py.

The original fixtures (lanes/s2-triage/probe2-logs/P2-*.log) were not in
the repository or in Ghost's Drive snapshot. This script rebuilds them
from the line contract in module-probe2/PROBE2-IMPL.md section 5 (the
same formats module-probe2/source/main.c writes). They are SYNTHETIC:
every address, checksum and code below is made up, and none of it came
from a console.

    python tools/fixtures/generate_probe2_logs.py          # (re)write
    python tools/fixtures/generate_probe2_logs.py --check  # verify the
                                                           # files match

Scenarios (file -> PATH results):
  P2-all-work.log                  every path WORKS (static window too)
  P2-bit31-only.log                bit-31 window works, static denied
  P2-static-only.log               static window works, bit-31 denied
  P2-all-denied.log                every path DENIED
  P2-backdoor-fault-truncated.log  log ends at the V9 point of no return
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "probe2-logs")

PATHS = ["bit31-regs", "bit31-pixels", "static-window", "gsp-info",
         "gx-transfer", "backdoor"]

WORKS_REASON = {
    "bit31-regs": "window-read-sane",
    "bit31-pixels": "full-frame-nonzero",
    "static-window": "full-frame-nonzero",
    "gsp-info": "import-capture-ok",
    "gx-transfer": "transfer-nonzero",
    "backdoor": "kernel-copy-nonzero",
}
DENIED_REASON = {
    "bit31-regs": "census-not-mapped",
    "bit31-pixels": "census-not-mapped",
    "static-window": "full-frame-all-zero",
    "gsp-info": "session-refused",
    "gx-transfer": "right-unavailable",
    "backdoor": "done-flag-clear",
}


def header():
    return [
        "3DSCAP BOOT build=probe-2 proto=WCF2 log=on vehicle=app-3dsx",
        "3DSCAP MEM requested=217600 allocated=217600 result=OK failed_row=none",
        "3DSCAP SVC name=srv: result=GRANTED code=0x00000000",
        "3DSCAP SVC name=fs:USER result=GRANTED code=0x00000000",
        "3DSCAP PROBE2 paths=V0,V1,V2,V3,V4,V5,V6,V7,V9 source=default-all",
        "3DSCAP PROBE2 try=fingerprint step=V0",
        "3DSCAP PROBE2 fingerprint vehicle=app-3dsx build=probe-2 "
        "kernel=0x02380000 mem_app=67108864 mem_sys=46137344 "
        "mem_base=20971520 tick_ms=1234",
    ]


def battery(res):
    """Battery lines for a dict path -> WORKS|DENIED."""
    ok = {k: v == "WORKS" for k, v in res.items()}
    L = []
    L.append("3DSCAP PROBE2 try=census-all step=V1")
    L.append("3DSCAP PROBE2 try=census va=0x90400468 label=bit31-regs")
    L.append("3DSCAP PROBE2 census va=0x90400468 label=bit31-regs "
             "mapped=%s readable=%s state=6 perm=3 result=OK code=0x00000000"
             % (("yes", "yes") if ok["bit31-regs"] else ("no", "no")))
    L.append("3DSCAP PROBE2 try=census va=0x1F000000 label=static-vram")
    L.append("3DSCAP PROBE2 census va=0x1F000000 label=static-vram "
             "mapped=yes readable=yes state=6 perm=3 result=OK code=0x00000000")
    L.append("3DSCAP PROBE2 try=bit31-regs step=V2 va=0x90400468")
    if ok["bit31-regs"]:
        L.append("3DSCAP FB top phys=0x18300000 bottom phys=0x18346500 "
                 "result=ADDR_OK code=0x00000000")
        L.append("3DSCAP PROBE2 bit31-regs top_a0=0x18300000 "
                 "top_a1=0x18300000 top_sel=0x00000000 format=0x00000341 "
                 "stride=720 bot_a0=0x18346500 bot_a1=0x18346500 "
                 "bot_sel=0x00000000")
        L.append("3DSCAP PROBE fb-sanity checks=nonzero,align,range,stable,"
                 "coherent result=PASS failed=none")
        L.append("3DSCAP PROBE2 frame-geometry format=0x00000341 stride=720 "
                 "frame_bytes=288000")
        L.append("3DSCAP PROBE2 try=census va=0x98300000 label=bit31-vram")
        L.append("3DSCAP PROBE2 census va=0x98300000 label=bit31-vram "
                 "mapped=%s readable=%s state=6 perm=3 result=OK "
                 "code=0x00000000"
                 % (("yes", "yes") if ok["bit31-pixels"] else ("no", "no")))
    for method, name, va in (("bit31", "bit31-pixels", "0x98300000"),
                             ("static-window", "static-window", "0x1F000000")):
        L.append("3DSCAP PROBE2 try=pixel-read method=%s va=%s bytes=64"
                 % (method, va))
        if ok[name]:
            L.append("3DSCAP PROBE2 pixel-read method=%s bytes=64 result=OK "
                     "checksum=0x00c0ffee12345678 nonzero_bytes=64" % method)
            L.append("3DSCAP FB read method=%s result=OK "
                     "checksum=0x00C0FFEE12345678 nonzero_bytes=287000"
                     % method)
        else:
            L.append("3DSCAP PROBE2 pixel-read method=%s result=SKIPPED "
                     "reason=census-not-mapped" % method)
    L.append("3DSCAP PROBE2 try=gsp-session step=V5")
    if ok["gsp-info"]:
        L.append("3DSCAP PROBE2 gsp-session result=OK code=0x00000000")
        L.append("3DSCAP PROBE2 try=gsp-info method=import-capture step=V5")
        L.append("3DSCAP PROBE2 gsp-info result=OK code=0x00000000 "
                 "top_fb0=0x1F1E6000 top_fb1=0x1F1E6000 top_format=833 "
                 "top_stride=720 bot_fb0=0x1F48F000 bot_fb1=0x1F48F000 "
                 "bot_format=833 bot_stride=720")
        L.append("3DSCAP PROBE2 gsp-info-xcheck top_va=0x1F1E6000 "
                 "derived_pa=0x181E6000 v2_pa=0x18300000 match=no")
    else:
        L.append("3DSCAP PROBE2 gsp-session result=FAIL code=0xD8E06406")
        L.append("3DSCAP PROBE2 gsp-info result=SKIPPED reason=no-session")
    L.append("3DSCAP PROBE2 try=readhwregs-noright step=V5 offset=0x400468")
    L.append("3DSCAP PROBE2 readhwregs-noright result=FAIL code=0xD8E06406 "
             "value=0x00000000")
    L.append("3DSCAP PROBE2 try=try-acquire-right step=V6")
    if ok["gx-transfer"]:
        L.append("3DSCAP PROBE2 try-acquire-right result=OK code=0x00000000")
        L.append("3DSCAP PROBE2 gx-transfer src_kind=static-window "
                 "src_va=0x1F000000 dst_va=0x14100000")
        L.append("3DSCAP PROBE try=gx-transfer src=0x1F000000 bytes=288000 "
                 "result=OK code=0x00000000")
        L.append("3DSCAP FB read method=gx-transfer result=OK "
                 "checksum=0x00C0FFEE12345678 nonzero_bytes=287000")
        L.append("3DSCAP PROBE2 release-right result=OK code=0x00000000")
    else:
        L.append("3DSCAP PROBE2 try-acquire-right result=FAIL code=0xD8E06406")
        L.append("3DSCAP PROBE2 gx-transfer result=SKIPPED "
                 "reason=right-unavailable")
    return L


def tail(res, dsp_ok):
    ok = {k: v == "WORKS" for k, v in res.items()}
    L = ["3DSCAP PROBE2 try=backdoor step=V9",
         "3DSCAP PROBE2 POINT OF NO RETURN step=V9 method=svcCustomBackdoor "
         "svc=0x80",
         "3DSCAP PROBE2 backdoor-args src_pa=0x18300000 src_kva=0xD8300000 "
         "bytes=64 comparative=%s" % ("yes" if ok["bit31-pixels"] else "no")]
    if ok["backdoor"]:
        L.append("3DSCAP PROBE2 backdoor result=OK checksum=0x00c0ffee12345678 "
                 "nonzero_bytes=64 match_window64=%s"
                 % ("yes" if ok["bit31-pixels"] else "na"))
    else:
        L.append("3DSCAP PROBE2 backdoor result=FAIL reason=done-flag-clear")
    for name in PATHS:
        reason = WORKS_REASON[name] if ok[name] else DENIED_REASON[name]
        L.append("3DSCAP PATH name=%s result=%s reason=%s"
                 % (name, res[name], reason))
    if dsp_ok:
        L.append("3DSCAP DSP VERDICT tap=READABLE branch=C1-PASS-CANDIDATE "
                 "reason=counter-advancing+samples-live")
    else:
        L.append("3DSCAP DSP VERDICT tap=DENIED branch=C1-FAIL "
                 "reason=no-area-mapped-readable")
    any_pixels = any(ok[n] for n in ("bit31-pixels", "static-window",
                                     "gx-transfer", "backdoor"))
    if any_pixels:
        fb = ("bit31" if ok["bit31-pixels"] else
              "static-window" if ok["static-window"] else
              "gx-transfer" if ok["gx-transfer"] else "backdoor")
        L.append("3DSCAP PROBE VERDICT fb_access=%s mem_ok=yes soc_ms=35 "
                 "outcome=O3" % fb)
        L.append("3DSCAP SELFTEST result=PASS reason=O3")
    else:
        L.append("3DSCAP PROBE VERDICT fb_access=none mem_ok=yes soc_ms=35 "
                 "outcome=O1")
        L.append("3DSCAP SELFTEST result=DEGRADED reason=O1")
    return L


def scenario(**overrides):
    res = {n: "WORKS" for n in PATHS}
    res.update({k.replace("_", "-"): v for k, v in overrides.items()})
    return res


def build():
    allw = scenario()
    b31 = scenario(static_window="DENIED")
    stat = scenario(bit31_regs="DENIED", bit31_pixels="DENIED",
                    gx_transfer="DENIED", backdoor="DENIED")
    den = {n: "DENIED" for n in PATHS}
    files = {
        "P2-all-work.log": header() + battery(allw) + tail(allw, True),
        "P2-bit31-only.log": header() + battery(b31) + tail(b31, False),
        "P2-static-only.log": header() + battery(stat) + tail(stat, False),
        "P2-all-denied.log": header() + battery(den) + tail(den, False),
        "P2-backdoor-fault-truncated.log":
            header() + battery(allw) + tail(allw, True)[:2],
    }
    return {k: "\n".join(v) + "\n" for k, v in files.items()}


def main(argv):
    files = build()
    if "--check" in argv:
        bad = []
        for name, text in files.items():
            p = os.path.join(OUT, name)
            if not os.path.exists(p) or open(p).read() != text:
                bad.append(name)
        print("probe-2 fixtures %s" % ("out of date: " + ", ".join(bad)
                                       if bad else "up to date"))
        return 1 if bad else 0
    os.makedirs(OUT, exist_ok=True)
    for name, text in files.items():
        with open(os.path.join(OUT, name), "w", newline="\n") as fh:
            fh.write(text)
    print("wrote %d fixtures to %s" % (len(files), OUT))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
