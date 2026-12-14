#!/usr/bin/env python3
"""selftest_session_triage.py -- dry-run proof for session_triage.py.

Fabricates synthetic logs for every designed branch of the one-session
plan (#5 capture paths, #6 vehicle, #2 calibration, plus truncated /
corrupt / missing variants of each log and combined sessions), runs
the real runner on them, and checks the sheet's verdicts.

Usage: python3 selftest_session_triage.py
Exit: 0 = all cases pass; 1 = a case failed (details printed).
Python 3, standard library only. All fixtures are written to a temp
directory and removed afterwards; the five probe-2 fixtures are read
(read-only) from ../s2-triage/probe2-logs/.
"""

import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import session_triage as ST  # noqa: E402

def _first_existing(*paths):
    """First path that exists, else the first (the repo location the
    copy hint points at)."""
    for p in paths:
        if os.path.exists(p):
            return p
    return paths[0]


# Repository layout first (tools/fixtures/), then the original lane layout.
PROBE2_FIXTURES = _first_existing(
    os.path.join(HERE, "fixtures", "probe2-logs"),
    os.path.join(HERE, "..", "s2-triage", "probe2-logs"))
SPIKE2_CENTRAL = _first_existing(
    os.path.join(HERE, "fixtures", "synthetic-spike2.log"),
    os.path.join(HERE, "..", "s4-polish", "synthetic-spike2.log"))
RUNNER = os.path.join(HERE, "session_triage.py")

RESULTS = []


def check(case, cond, detail=""):
    RESULTS.append((case, bool(cond), detail))
    print("%s %-46s %s" % ("PASS" if cond else "FAIL", case, detail))


def fixture(name):
    with open(os.path.join(PROBE2_FIXTURES, name)) as fh:
        return fh.read()


def variant(text, **path_results):
    """Rewrite PATH result tokens in a probe-2 fixture."""
    out = []
    for line in text.splitlines():
        for name, res in path_results.items():
            marker = "PATH name=%s result=" % name
            if marker in line:
                head, _, tail = line.partition(" result=")
                _, _, reason = tail.partition(" ")
                line = head + " result=" + res + " " + reason
        out.append(line)
    return "\n".join(out) + "\n"


# --- synthetic vehicle logs -------------------------------------------

CAP_STREAM_OK = """\
3DSCAP BOOT build=stream-1 proto=WCF2 log=on
3DSCAP CONFIG source=sd port=39733 fps_cap=30 quality=75 screens=both discovery=on
3DSCAP MEM requested=1380896 allocated=1380896 result=OK failed_row=none
3DSCAP SVC name=srv: result=GRANTED code=0x00000000
3DSCAP SVC name=fs:USER result=GRANTED code=0x00000000
3DSCAP SVC name=soc:U result=GRANTED code=0x00000000
3DSCAP NET state=LISTENING port=39733 discovery_port=39734 discovery=on
3DSCAP SELFTEST result=DEGRADED reason=synthetic-capture
3DSCAP NET state=CLIENT_CONNECTED client=192.168.1.50
3DSCAP STATS window_s=5 busy_ms=500 util_pct=10 enc_ms_avg=12 frames_ok=100 frames_dropped=2 rung=20/70/both
3DSCAP STATS window_s=5 busy_ms=600 util_pct=12 enc_ms_avg=13 frames_ok=250 frames_dropped=3 rung=20/70/both
3DSCAP NET state=CLIENT_GONE reason=closed
"""

CAP_LISTEN_ONLY = """\
3DSCAP BOOT build=stream-1 proto=WCF2 log=on
3DSCAP CONFIG source=sd port=39733 fps_cap=30 quality=75 screens=both discovery=on
3DSCAP MEM requested=1380896 allocated=1380896 result=OK failed_row=none
3DSCAP NET state=LISTENING port=39733 discovery_port=39734 discovery=on
3DSCAP SELFTEST result=DEGRADED reason=synthetic-capture
"""

CAP_INERT = """\
3DSCAP BOOT build=stream-1 proto=WCF2 log=on
3DSCAP CONFIG source=sd port=39733 fps_cap=30 quality=75 screens=both discovery=on
3DSCAP MEM requested=1380896 allocated=1380896 result=OK failed_row=none
3DSCAP SELFTEST result=INERT reason=socket
"""

CAP_BOOT_ONLY = """\
3DSCAP BOOT build=stream-1 proto=WCF2 log=on
3DSCAP CONFIG source=sd port=39733 fps_cap=30 quality=75 screens=both discovery=on
"""

LAUNCHER_OK = """\
LAUNCHER BOOT 3dscapture-launcher (append)
PMAPP_INIT result=0x00000000 OK
START PMAPP_LaunchTitle result=0x00000000 OK
REFRESH status re-probed
STOP PMAPP_TerminateTitle result=0x00000000 OK
LAUNCHER EXIT via START (clean)
"""

LAUNCHER_START_OK_ONLY = """\
LAUNCHER BOOT 3dscapture-launcher (append)
PMAPP_INIT result=0x00000000 OK
START PMAPP_LaunchTitle result=0x00000000 OK
LAUNCHER EXIT via START (clean)
"""

LAUNCHER_START_FAILED = """\
LAUNCHER BOOT 3dscapture-launcher (append)
PMAPP_INIT result=0x00000000 OK
START PMAPP_LaunchTitle result=0xD8E007F4 FAILED
LAUNCHER EXIT via START (clean)
"""

LAUNCHER_PM_FAILED = """\
LAUNCHER BOOT 3dscapture-launcher (append)
PMAPP_INIT result=0xD8E007F4 FAILED
START_SKIPPED_PM_NOT_CONNECTED result=0xD8E007F4 FAILED
LAUNCHER EXIT via START (clean)
"""

LAUNCHER_STOP_FAILED = LAUNCHER_OK.replace(
    "STOP PMAPP_TerminateTitle result=0x00000000 OK",
    "STOP PMAPP_TerminateTitle result=0xD8E007F4 FAILED")

LAUNCHER_CORRUPT = "garbage line one\n??? not a launcher log ???\n"


# --- synthetic spike2 logs ---------------------------------------------

def make_spike2(cpi, clean_exit=True):
    """spike2.log whose median encode times imply the given CPI."""
    cal = ST.CAL
    lines = []
    lines.append("[    0.01s frame 0] BOOT witnesscast-spike2-full "
                 "SPIKE#2-FULL protocol=WCF2 version=2 tcp=39733 "
                 "discovery_udp=39734 rung=R2-fixed top_fps=20 "
                 "bottom_fps=5 quality=70 top=400x240 bottom=320x240 "
                 "max_payload=163840 crc32_test=CBF43926")
    lines.append("[    0.02s frame 0] socInit result=0x00000000 buffer=ok")
    lines.append("[    0.03s frame 0] IP 192.168.1.42")
    lines.append("[    0.04s frame 0] TCP server listening on 39733")
    lines.append("[    0.05s frame 0] PROBE discovery responder listening")
    lines.append("[    1.50s frame 90] CLIENT CONNECT from 192.168.1.10")
    frame = 100
    for scr in ("top", "bottom"):
        pred_ms = cal.insns_to_ms(
            cal.ENC_INSNS[scr] + cal.CONV_INSNS["bgr8"][scr], cpi)
        ticks = int(pred_ms / 1000.0 * cal.TICKS_PER_SEC)
        n = 24 if scr == "top" else 12
        for i in range(n):
            frame += 1
            lines.append(
                "[%8.2fs frame %d] FRAME screen=%s counter=%d "
                "enc_bytes=10000 enc_ms=%d quality=70 enc_ticks=%d"
                % (1.5 + frame * 0.05, frame, scr, i,
                   round(pred_ms), ticks))
    lines.append("[    4.00s frame 300] TICK frames_total=300 "
                 "top_sent_total=48 bottom_sent_total=12 fps_loop=60 "
                 "fps_sent_top=20 fps_sent_bottom=5 drops_top=0 "
                 "drops_bottom=0 probes_answered_total=1 "
                 "client=connected")
    if clean_exit:
        lines.append("[    4.50s frame 330] CLEAN EXIT "
                     "top_sent_total=48 bottom_sent_total=12 "
                     "drops_top=0 drops_bottom=0")
    return "\n".join(lines) + "\n"


# --- harness ------------------------------------------------------------

class Session:
    def __init__(self, tmp):
        self.tmp = tmp
        self.n = 0

    def write(self, name, text):
        self.n += 1
        path = os.path.join(self.tmp, "%02d-%s" % (self.n, name))
        if text is not None:
            with open(path, "w") as fh:
                fh.write(text)
        return path  # text=None -> path intentionally absent

    def run(self, app=None, cap=None, lau=None, spike=None):
        return ST.build_sheet({"app_probe": app, "capture": cap,
                               "launcher": lau, "spike2": spike})


def main():
    if not os.path.isdir(PROBE2_FIXTURES):
        # The five synthetic probe-2 logs are generated by
        # tools/fixtures/generate_probe2_logs.py (committed output in
        # tools/fixtures/probe2-logs/). Say so plainly instead of dying
        # in open() if they are missing.
        print("SKIP: probe-2 fixture logs not found (looked in %s)."
              % PROBE2_FIXTURES)
        print("Regenerate them with: python tools/fixtures/"
              "generate_probe2_logs.py")
        return 2
    tmp = tempfile.mkdtemp(prefix="s5-triage-selftest-")
    S = Session(tmp)
    missing = os.path.join(tmp, "does-not-exist.log")

    all_work = fixture("P2-all-work.log")
    bit31 = fixture("P2-bit31-only.log")
    static = fixture("P2-static-only.log")
    denied = fixture("P2-all-denied.log")
    trunc = fixture("P2-backdoor-fault-truncated.log")
    with open(SPIKE2_CENTRAL) as fh:
        central_spike = fh.read()

    GOOD_CAP = S.write("capture.log", CAP_STREAM_OK)
    GOOD_LAU = S.write("launcher.log", LAUNCHER_OK)
    GOOD_SPIKE = S.write("spike2.log", central_spike)

    def sheet(app_text, cap_path=GOOD_CAP, lau_path=GOOD_LAU,
              spike_path=GOOD_SPIKE):
        app_path = S.write("app-probe.log", app_text) \
            if app_text is not None else missing
        return S.run(app=app_path, cap=cap_path, lau=lau_path,
                     spike=spike_path)

    # ---- Stage 1: capture paths ----
    sh = sheet(all_work)
    check("S1 all-work -> capture works, direct-read route",
          sh["stage1"]["verdict"] == "CAPTURE-PATH-WORKS"
          and sh["stage1"]["route"].startswith("DIRECT-READ"),
          sh["stage1"]["route"])
    check("S1 all-work -> zero unparsed/junk",
          not sh["stage1"]["unparsed"]
          and sh["stage1"]["junk_lines"] == 0)
    sh = sheet(bit31)
    check("S1 bit31-only -> direct-read, RSF combined reading kept",
          sh["stage1"]["route"].startswith("DIRECT-READ")
          and any("bit-31 window is the path" in c
                  for c in sh["stage1"]["combined"]))
    sh = sheet(static)
    check("S1 static-only -> static-window route",
          sh["stage1"]["route"].startswith("STATIC-WINDOW"),
          sh["stage1"]["route"])
    gx_only = variant(all_work, **{"bit31-pixels": "DENIED",
                                   "static-window": "DENIED",
                                   "backdoor": "DENIED"})
    sh = sheet(gx_only)
    check("S1 gx-only -> GX-transfer route",
          sh["stage1"]["route"].startswith("GX-TRANSFER"),
          sh["stage1"]["route"])
    bd_only = variant(all_work, **{"bit31-pixels": "DENIED",
                                   "static-window": "DENIED",
                                   "gx-transfer": "DENIED"})
    sh = sheet(bd_only)
    check("S1 backdoor-only -> last-resort route",
          sh["stage1"]["route"].startswith("BACKDOOR-ONLY"),
          sh["stage1"]["route"])
    gsp_only = variant(all_work, **{"bit31-pixels": "DENIED",
                                    "static-window": "DENIED",
                                    "gx-transfer": "DENIED",
                                    "backdoor": "DENIED"})
    sh = sheet(gsp_only)
    check("S1 gsp-only -> discovery-only, no pixel route",
          sh["stage1"]["verdict"] == "DISCOVERY-ONLY",
          sh["stage1"]["verdict"])
    sh = sheet(denied)
    check("S1 all-denied -> PHASE 1 STOPS",
          sh["stage1"]["verdict"].startswith("ALL-DENIED")
          and sh["next_head"].startswith("PHASE 1 STOPS"),
          sh["stage1"]["verdict"])
    sh = sheet(trunc)
    check("S1 truncated at PONR -> TRUNCATED (O8), backdoor FAULTED",
          sh["stage1"]["verdict"] == "TRUNCATED (O8)"
          and sh["stage1"]["paths"]["backdoor"]["result"] == "FAULTED"
          and sh["stage1"]["paths"]["bit31-pixels"]["result"]
          == "NOT-REPORTED", sh["stage1"]["verdict"])
    sh = sheet(None)
    check("S1 no log at all -> NO-LOG (O8-class reading)",
          sh["stage1"]["verdict"] == "NO-LOG")
    sh = sheet("total garbage\nno markers here\n")
    check("S1 corrupt log -> UNRECOGNISABLE",
          sh["stage1"]["verdict"] == "UNRECOGNISABLE")
    sh = sheet("\n".join(all_work.splitlines()[:5]) + "\n")
    check("S1 log cut mid-header -> TRUNCATED (O8)",
          sh["stage1"]["verdict"] == "TRUNCATED (O8)",
          sh["stage1"]["verdict"])

    # ---- Stage 2: vehicle ----
    good_app = S.write("app-probe.log", bit31)
    sh = S.run(app=good_app, cap=GOOD_CAP, lau=GOOD_LAU,
               spike=GOOD_SPIKE)
    v = sh["stage2"]
    check("S2 full success -> VEHICLE-WORKS, all four YES",
          v["verdict"] == "VEHICLE-WORKS"
          and v["launched"].startswith("YES")
          and v["resident"].startswith("YES")
          and v["streamed"].startswith("YES")
          and v["stopped_cleanly"].startswith("YES"), v["verdict"])
    sh = S.run(app=good_app, cap=missing, lau=missing, spike=GOOD_SPIKE)
    check("S2 both logs missing -> NO-LOG (O8-class)",
          sh["stage2"]["verdict"] == "NO-LOG (O8-class)")
    lau_start_ok = S.write("launcher.log", LAUNCHER_START_OK_ONLY)
    sh = S.run(app=good_app, cap=missing, lau=lau_start_ok,
               spike=GOOD_SPIKE)
    check("S2 START OK but no capture.log -> LOADER-STEP-FAILURE",
          sh["stage2"]["verdict"] == "LOADER-STEP-FAILURE",
          sh["stage2"]["verdict"])
    lau_fail = S.write("launcher.log", LAUNCHER_START_FAILED)
    sh = S.run(app=good_app, cap=missing, lau=lau_fail, spike=GOOD_SPIKE)
    check("S2 START FAILED + no capture.log -> LAUNCH-FAILED",
          sh["stage2"]["verdict"] == "LAUNCH-FAILED")
    lau_pm = S.write("launcher.log", LAUNCHER_PM_FAILED)
    sh = S.run(app=good_app, cap=missing, lau=lau_pm, spike=GOOD_SPIKE)
    check("S2 pm:app init failed -> LAUNCH-FAILED",
          sh["stage2"]["verdict"] == "LAUNCH-FAILED")
    cap_listen = S.write("capture.log", CAP_LISTEN_ONLY)
    sh = S.run(app=good_app, cap=cap_listen, lau=lau_start_ok,
               spike=GOOD_SPIKE)
    check("S2 listening but no client -> LAUNCHED-NOT-STREAMED",
          sh["stage2"]["verdict"] == "LAUNCHED-NOT-STREAMED"
          and sh["stage2"]["resident"].startswith("YES"),
          sh["stage2"]["verdict"])
    cap_inert = S.write("capture.log", CAP_INERT)
    sh = S.run(app=good_app, cap=cap_inert, lau=lau_start_ok,
               spike=GOOD_SPIKE)
    check("S2 SELFTEST INERT -> MODULE-INERT",
          sh["stage2"]["verdict"] == "MODULE-INERT")
    cap_boot = S.write("capture.log", CAP_BOOT_ONLY)
    sh = S.run(app=good_app, cap=cap_boot, lau=lau_start_ok,
               spike=GOOD_SPIKE)
    check("S2 BOOT-only capture.log -> BOOT-INCOMPLETE (O8-class)",
          sh["stage2"]["verdict"]
          == "MODULE-BOOT-INCOMPLETE (O8-class)", sh["stage2"]["verdict"])
    lau_stop_fail = S.write("launcher.log", LAUNCHER_STOP_FAILED)
    sh = S.run(app=good_app, cap=GOOD_CAP, lau=lau_stop_fail,
               spike=GOOD_SPIKE)
    check("S2 streamed but STOP FAILED -> STREAMED-BUT-STOP-FAILED",
          sh["stage2"]["verdict"] == "STREAMED-BUT-STOP-FAILED")
    sh = S.run(app=good_app, cap=GOOD_CAP, lau=lau_start_ok,
               spike=GOOD_SPIKE)
    check("S2 no STOP attempted -> VEHICLE-WORKS-STOP-UNTESTED",
          sh["stage2"]["verdict"] == "VEHICLE-WORKS-STOP-UNTESTED")
    lau_bad = S.write("launcher.log", LAUNCHER_CORRUPT)
    sh = S.run(app=good_app, cap=GOOD_CAP, lau=lau_bad, spike=GOOD_SPIKE)
    check("S2 corrupt launcher.log -> module evidence stands, "
          "unknown lines accounted",
          sh["stage2"]["verdict"] == "VEHICLE-WORKS-STOP-UNTESTED"
          and len(sh["stage2"]["launcher_unknown"]) == 2,
          sh["stage2"]["verdict"])
    sh = S.run(app=good_app, cap=GOOD_CAP, lau=missing, spike=GOOD_SPIKE)
    check("S2 launcher.log missing, module fine -> streamed verdict "
          "stands with caveat",
          sh["stage2"]["verdict"] == "VEHICLE-WORKS-STOP-UNTESTED"
          and any("launcher.log absent" in e
                  for e in sh["stage2"]["evidence"]))

    # ---- Stage 3: calibration ----
    def spike_sheet(text):
        p = S.write("spike2.log", text) if text is not None else missing
        return S.run(app=good_app, cap=GOOD_CAP, lau=GOOD_LAU, spike=p)

    sh = spike_sheet(central_spike)
    c = sh["stage3"]
    check("S3 central fixture -> CALIBRATED, CPI ~1.43 CENTRAL, "
          "honest R6'/R7'",
          c["verdict"] == "CALIBRATED" and abs(c["cpi"] - 1.43) < 0.05
          and c["bracket"].startswith("CENTRAL")
          and c["honest_rungs"] == ["R6'", "R7'"],
          "cpi=%s honest=%s" % (c["cpi"], c["honest_rungs"]))
    check("S3 central fixture -> zero unknown lines",
          c["unknown"] == 0, "unknown=%d" % c["unknown"])
    sh = spike_sheet(make_spike2(1.00))
    c = sh["stage3"]
    check("S3 low CPI -> LOW bracket, honest R5-full/R5'/R6'/R7'",
          c["bracket"].startswith("LOW")
          and c["honest_rungs"] == ["R5-full", "R5'", "R6'", "R7'"],
          "cpi=%.2f honest=%s" % (c["cpi"] or -1, c["honest_rungs"]))
    sh = spike_sheet(make_spike2(1.75))
    c = sh["stage3"]
    check("S3 high CPI -> HIGH bracket, honest R7' only",
          c["bracket"].startswith("HIGH")
          and c["honest_rungs"] == ["R7'"],
          "cpi=%.2f honest=%s" % (c["cpi"] or -1, c["honest_rungs"]))
    sh = spike_sheet(None)
    check("S3 no log -> NO-LOG, uncalibrated",
          sh["stage3"]["verdict"] == "NO-LOG"
          and sh["stage3"]["cpi"] is None)
    sh = spike_sheet("garbage\nnothing usable\n")
    check("S3 corrupt log -> UNCALIBRATABLE",
          sh["stage3"]["verdict"] == "UNCALIBRATABLE")
    sh = spike_sheet(make_spike2(1.35, clean_exit=False))
    c = sh["stage3"]
    check("S3 truncated (no CLEAN EXIT) -> CALIBRATED-DEGRADED, "
          "CPI still read",
          c["verdict"] == "CALIBRATED-DEGRADED"
          and c["bracket"].startswith("CENTRAL"),
          "%s %s" % (c["verdict"], c["bracket"]))

    # ---- Combined sessions / NEXT STEPS ----
    sh = S.run(app=good_app, cap=GOOD_CAP, lau=GOOD_LAU,
               spike=GOOD_SPIKE)
    check("COMBINED all-good -> PROCEED on direct-read, honest rungs",
          sh["next_head"].startswith("PROCEED:")
          and "DIRECT-READ" in sh["next_head"]
          and "R6'" in sh["next_head"], sh["next_head"][:60])
    text = ST.render_text(sh)
    check("COMBINED all-good -> sheet has all sections, 0 surprises",
          all(h in text for h in
              ("STAGE 1", "STAGE 2", "STAGE 3", "COMBINED VERDICT",
               "NEXT STEPS", "UNPARSED LINES"))
          and "total unaccounted-format lines: 0" in text)
    sh = S.run(app=missing, cap=missing, lau=missing, spike=missing)
    check("COMBINED no logs at all -> SAFETY FIRST (O8-class)",
          sh["next_head"].startswith("SAFETY FIRST (O8-class)"))
    app_denied = S.write("app-probe.log", denied)
    sh = S.run(app=app_denied, cap=missing, lau=lau_start_ok,
               spike=GOOD_SPIKE)
    check("COMBINED capture works is false + loader failure order: "
          "all-denied still names Phase 1 stop after safety checks",
          sh["stage1"]["verdict"].startswith("ALL-DENIED"))
    sh = S.run(app=good_app, cap=missing, lau=lau_start_ok,
               spike=GOOD_SPIKE)
    check("COMBINED good capture + loader failure -> FIX THE VEHICLE",
          sh["next_head"].startswith("FIX THE VEHICLE"),
          sh["next_head"][:60])
    bad_spike = S.write("spike2.log", "garbage\n")
    sh = S.run(app=good_app, cap=GOOD_CAP, lau=GOOD_LAU, spike=bad_spike)
    check("COMBINED good rest + corrupt spike -> RE-SEND THE LOGS",
          sh["next_head"].startswith("RE-SEND THE LOGS"))
    sh = S.run(app=good_app, cap=GOOD_CAP, lau=GOOD_LAU, spike=missing)
    check("COMBINED good rest + no spike log -> PROCEED ON CAPTURE, "
          "HOLD THE LADDER",
          sh["next_head"].startswith("PROCEED ON CAPTURE, HOLD THE "
                                     "LADDER"), sh["next_head"][:60])

    # ---- Staged-dialect regression cases (Shift 7, 2026-12-13) ----
    # Line formats copied from the binaries actually staged in
    # test-package-6/test-package-6-sd.zip and
    # test-package-2/test-package-2-sd.zip (strings-verified), NOT
    # from the current module-stream/spike2 source trees.
    CAP_STAGED = """\
3DSCAP BOOT build=stream-1 proto=WCF2 log=on
3DSCAP CONFIG source=sd port=39733 fps_cap=30 quality=75 screens=both discovery=on
3DSCAP CONFIG warn line=0 key=* reason=suppressed count=2
3DSCAP MEM requested=1409336 allocated=1409336 result=OK failed_row=none
3DSCAP SVC name=srv: result=GRANTED code=0x00000000
3DSCAP SVC name=fs:USER result=GRANTED code=0x00000000
3DSCAP FB top phys=0x00000000 bottom phys=0x00000000 result=SYNTHETIC code=0x00000000
3DSCAP FB read method=synthetic result=OK checksum=0x00000000000000AB nonzero_bytes=10
3DSCAP FB read method=synthetic screen=bottom result=OK checksum=0x00000000000000CD nonzero_bytes=10
3DSCAP SVC name=soc:U result=GRANTED code=0x00000000
3DSCAP NET state=LISTENING port=39733 discovery_port=39734 discovery=on
3DSCAP SELFTEST result=DEGRADED reason=synthetic-capture
3DSCAP NET discovery probe answered src=192.168.1.50
3DSCAP NET state=CLIENT_CONNECTED client=192.168.1.50
3DSCAP LADDER from=R2 to=R1 reason=recovery class=soft
3DSCAP STATS window_s=5 busy_ms=500 util_pct=10 enc_ms_avg=12 frames_ok=100 frames_dropped=2 rung=20/70/both
3DSCAP NET state=CLIENT_GONE reason=send-timeout-or-error
"""
    cap_staged = S.write("capture.log", CAP_STAGED)
    sh = S.run(app=good_app, cap=cap_staged, lau=GOOD_LAU,
               spike=GOOD_SPIKE)
    check("S2 staged-#6 dialect -> VEHICLE-WORKS, zero unparsed",
          sh["stage2"]["verdict"] == "VEHICLE-WORKS"
          and not sh["stage2"]["unparsed"],
          sh["stage2"]["verdict"])
    staged_spike = make_spike2(1.35).replace(
        "[    4.50s frame 330] CLEAN EXIT top_sent_total=48 "
        "bottom_sent_total=12 drops_top=0 drops_bottom=0",
        "[    4.50s frame 330] CLEAN EXIT via START frames_total=300 "
        "top_sent_total=48 bottom_sent_total=12 drops_top=0 "
        "drops_bottom=0 probes_answered_total=1").replace(
        "drops_bottom=0 probes_answered_total=1 client=connected",
        "drops_bottom=0 probes_answered_total=1 client=connected") \
        + "[    2.00s frame 150] DROP screen=top counter=7 " \
          "reason=no-encoder\n"
    sh = spike_sheet(staged_spike)
    c = sh["stage3"]
    check("S3 staged-#2 dialect (CLEAN EXIT via START + DROP "
          "no-encoder) -> CALIBRATED, zero unknown",
          c["verdict"] == "CALIBRATED" and c["unknown"] == 0,
          "%s unknown=%d" % (c["verdict"], c["unknown"]))

    # ---- CLI end-to-end ----
    out_txt = os.path.join(tmp, "sheet.txt")
    out_md = os.path.join(tmp, "sheet.md")
    r = subprocess.run(
        [sys.executable, RUNNER, "--app-probe", good_app,
         "--capture", GOOD_CAP, "--launcher", GOOD_LAU,
         "--spike2", GOOD_SPIKE, "--out", out_txt,
         "--markdown", out_md], capture_output=True, text=True)
    ok = r.returncode == 0 and "SESSION VERDICT SHEET" in r.stdout \
        and os.path.isfile(out_txt) and os.path.isfile(out_md)
    check("CLI full run -> exit 0, text+markdown sheets written", ok,
          "rc=%d" % r.returncode)
    r = subprocess.run([sys.executable, RUNNER], capture_output=True,
                       text=True)
    check("CLI no args -> sheet still produced (all NO-LOG), exit 0",
          r.returncode == 0 and "NO-LOG" in r.stdout)

    fails = [x for x in RESULTS if not x[1]]
    print()
    print("SELFTEST %s (%d/%d cases pass)"
          % ("PASS" if not fails else "FAIL",
             len(RESULTS) - len(fails), len(RESULTS)))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
