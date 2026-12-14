#!/usr/bin/env python3
"""session_triage.py -- ONE combined triage runner for the one-session
3DS Capture hardware plan (Shift 5, lane S5-TRIAGE-SESSION).

Nate runs Packages #5 -> #6 -> #2 in one sitting and sends back four
logs. This runner takes all four and emits ONE SESSION VERDICT SHEET
(plain text; markdown with --markdown):

    Stage 1  CAPTURE      (#5)  app-probe.log   -- probe-2 per-path battery
    Stage 2  VEHICLE      (#6)  capture.log + launcher.log, read jointly
    Stage 3  CALIBRATION  (#2)  spike2.log      -- calibrate.py, integrated
    NEXT STEPS                  -- the single next action per combined outcome

Invocation (stable -- the umbrella session card references exactly this):

    python3 session_triage.py \
        --app-probe  /path/to/app-probe.log \
        --capture    /path/to/capture.log \
        --launcher   /path/to/launcher.log \
        --spike2     /path/to/spike2.log \
        [--route bgr8|rgb565] [--out sheet.txt] [--markdown sheet.md]

Every input is optional on the command line: an omitted or nonexistent
path is triaged as the NO-LOG case for that stage (that is a designed
verdict, not an error). Exit code: 0 = sheet produced (verdicts are
data); 2 = a supplied log file exists but could not be read at all.

Reuse, not rewrite:
  * capture/app-probe parsing + per-path + O-branch triage:
    lanes/s2-hwcards/parse_capture_log.py, imported as a library
    (parse(), path_triage(), triage()).
  * spike2 calibration maths: lanes/s4-polish/calibrate.py, imported
    as a library (parse_log(), rung_cpu(), verdict(), LADDER, CPI
    constants); its numbers are integrated into Stage 3, not pasted
    from a subprocess.
  * launcher.log had NO parser anywhere in the project (gap G-L1,
    see SYNTHETIC-RUNS.md): the minimal parser for the exact line
    formats in launcher/source/main.c lives in this file
    (parse_launcher()).

Python 3, standard library only.
"""

import argparse
import importlib.util
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.abspath(os.path.join(HERE, "..", ".."))


def _load_module(name, *candidates):
    """Load `name` from the first existing candidate path.

    Candidates are tried in order: beside this script (the layout of
    this repository), then the original lane layout under the project
    root. A missing module is a clear one-line error, not a traceback
    from deep inside importlib."""
    for rel in candidates:
        path = rel if os.path.isabs(rel) else os.path.join(PROJECT, rel)
        if os.path.isfile(path):
            spec = importlib.util.spec_from_file_location(name, path)
            mod = importlib.util.module_from_spec(spec)
            sys.modules.setdefault(name, mod)
            spec.loader.exec_module(mod)
            return mod
    sys.exit("session_triage: cannot find %s.py (looked in: %s).\n"
             "This tool needs it as a library; it is not part of this "
             "repository snapshot yet." % (name, ", ".join(candidates)))


PCL = _load_module("parse_capture_log",
                   os.path.join(HERE, "parse_capture_log.py"),
                   os.path.join("lanes", "s2-hwcards", "parse_capture_log.py"))
CAL = _load_module("calibrate",
                   os.path.join(HERE, "calibrate.py"),
                   os.path.join("lanes", "s4-polish", "calibrate.py"))


# ----------------------------------------------------------------------
# Input loading. A log is one of: ok / missing (absent or not supplied)
# / unreadable. Missing is a verdict input, never an exception.
# ----------------------------------------------------------------------

def load_input(path):
    """Return dict(path, status, text, lines). status: ok|missing."""
    if not path:
        return {"path": "(not supplied)", "status": "missing",
                "text": "", "lines": 0, "note": "argument not supplied"}
    if not os.path.isfile(path):
        return {"path": path, "status": "missing", "text": "", "lines": 0,
                "note": "file does not exist"}
    with open(path, "r", errors="replace") as fh:
        text = fh.read()
    return {"path": path, "status": "ok", "text": text,
            "lines": len(text.splitlines()), "note": ""}


# ----------------------------------------------------------------------
# Minimal launcher.log parser (NEW -- no parser existed).
# Exact formats from launcher/source/main.c:
#   note lines:  "LAUNCHER BOOT 3dscapture-launcher (append)"
#                "REFRESH status re-probed"
#                "LAUNCHER EXIT via START (clean)"
#   action lines (llog): "<ACTION> result=0x%08X OK|FAILED" with ACTION in
#                PMAPP_INIT | START PMAPP_LaunchTitle |
#                STOP PMAPP_TerminateTitle |
#                START_SKIPPED_PM_NOT_CONNECTED |
#                STOP_SKIPPED_PM_NOT_CONNECTED
# Anything else is counted as unknown, never fatal.
# ----------------------------------------------------------------------

LAUNCHER_ACTIONS = ("PMAPP_INIT", "START PMAPP_LaunchTitle",
                    "STOP PMAPP_TerminateTitle",
                    "START_SKIPPED_PM_NOT_CONNECTED",
                    "STOP_SKIPPED_PM_NOT_CONNECTED")
LAUNCHER_NOTES = ("LAUNCHER BOOT", "REFRESH", "LAUNCHER EXIT")


def parse_launcher(text):
    out = {"boot": False, "exit_clean": False, "refreshes": 0,
           "pmapp_init": None, "starts": [], "stops": [],
           "starts_skipped": [], "stops_skipped": [],
           "unknown_lines": [], "total_lines": 0}
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        out["total_lines"] += 1
        if line.startswith("LAUNCHER BOOT"):
            out["boot"] = True
            continue
        if line.startswith("LAUNCHER EXIT"):
            # The source's only exit note is the clean START exit.
            out["exit_clean"] = "clean" in line
            continue
        if line.startswith("REFRESH"):
            out["refreshes"] += 1
            continue
        matched = False
        for action in LAUNCHER_ACTIONS:
            if line.startswith(action + " result="):
                rest = line[len(action):]
                kv = dict(p.split("=", 1) for p in rest.split()
                          if "=" in p)
                rec = {"line": lineno, "code": kv.get("result", "?"),
                       "ok": line.rstrip().endswith(" OK"),
                       "text": line}
                if action == "PMAPP_INIT":
                    out["pmapp_init"] = rec
                elif action == "START PMAPP_LaunchTitle":
                    out["starts"].append(rec)
                elif action == "STOP PMAPP_TerminateTitle":
                    out["stops"].append(rec)
                elif action == "START_SKIPPED_PM_NOT_CONNECTED":
                    out["starts_skipped"].append(rec)
                else:
                    out["stops_skipped"].append(rec)
                matched = True
                break
        if not matched:
            out["unknown_lines"].append({"line": lineno, "text": line})
    return out


# ----------------------------------------------------------------------
# Stage 1 -- CAPTURE (Package #5, app-probe.log, probe-2 dialect).
# Branch tables: lanes/s2-triage/PROBE2-TRIAGE-ADDENDUM.md (per-path +
# combined) and lanes/s2-triage/DRY-RUN.md (O1-O9, no-log = O8-class).
# ----------------------------------------------------------------------

# Pixel-path priority for naming THE capture route. gsp-info is
# discovery only (no pixels); backdoor is a cross-check / last resort,
# app-only, never the CXI plan (addendum SS2).
ROUTE_PRIORITY = [
    ("bit31-pixels", "DIRECT-READ (bit-31 window)"),
    ("static-window", "STATIC-WINDOW (0x1F000000)"),
    ("gx-transfer", "GX-TRANSFER (into own buffer)"),
    ("backdoor", "BACKDOOR-ONLY (last resort, app vehicle only)"),
]


def stage1_capture(inp):
    s = {"stage": 1, "title": "CAPTURE -- Package #5 app-probe.log",
         "input": inp, "verdict": None, "route": None, "paths": {},
         "combined": [], "base_branch": None, "overlays": [],
         "unparsed": [], "junk_lines": 0, "evidence": []}
    if inp["status"] == "missing":
        s["verdict"] = "NO-LOG"
        s["route"] = "NONE -- no evidence"
        s["evidence"].append(
            "No app-probe.log at all: per DRY-RUN.md gap G1 / addendum "
            "L1 this is an O8-class event localised to 'at or before SD "
            "bring-up' -- the app died (or never ran) before its log "
            "could be flushed. No parser can improve this reading.")
        return s
    p = PCL.parse(inp["text"])
    s["unparsed"] = p["unparsed_3dscap"]
    s["junk_lines"] = sum(1 for ln in inp["text"].splitlines()
                          if ln.strip() and "3DSCAP" not in ln)
    if not p["boot"]:
        s["verdict"] = "UNRECOGNISABLE"
        s["route"] = "NONE -- log carries no probe BOOT line"
        s["evidence"].append(
            "File exists (%d lines) but contains no 3DSCAP BOOT line: "
            "truncated to nothing, corrupt, or the wrong file. No "
            "per-path verdict can be read from it." % inp["lines"])
        return s
    if p["boot"]["build"] != "probe-2":
        s["evidence"].append(
            "WARNING: build=%s, not probe-2 -- this is not the Package "
            "#5 dialect; per-path reading may not apply."
            % p["boot"]["build"])
    pt = PCL.path_triage(p)
    tr = PCL.triage(p)
    s["paths"] = pt["paths"]
    s["combined"] = pt["combined"]
    s["base_branch"] = tr.get("branch")
    s["path_triage"] = pt
    s["triage"] = tr
    if pt["truncated"]:
        s["verdict"] = "TRUNCATED (O8)"
        s["route"] = "NONE -- battery never finished"
        lt = pt.get("last_try") or {}
        s["evidence"].append(
            "Log ends mid-battery (no PATH lines, no PROBE VERDICT): "
            "base branch O8. Last try: line %s: %s"
            % (lt.get("line", "?"), lt.get("text", "?")))
        return s
    works = [name for name, _ in ROUTE_PRIORITY
             if pt["paths"].get(name, {}).get("result") == "WORKS"]
    if works:
        s["verdict"] = "CAPTURE-PATH-WORKS"
        s["route"] = dict(ROUTE_PRIORITY)[works[0]]
        if len(works) > 1:
            s["evidence"].append(
                "Also working (corroboration / fallback): %s"
                % ", ".join(works[1:]))
    elif pt["paths"].get("gsp-info", {}).get("result") == "WORKS":
        s["verdict"] = "DISCOVERY-ONLY"
        s["route"] = "NONE for pixels -- GSP address discovery only"
        s["evidence"].append(
            "gsp-info WORKS but no pixel path works: discovery "
            "survives, pixel access is the remaining question "
            "(addendum SS3).")
    else:
        s["verdict"] = "ALL-DENIED -- PHASE 1 STOPS"
        s["route"] = "NONE -- no capture path works in the app vehicle"
        s["evidence"].append(
            "Complete log, no path WORKS: the app vehicle has the "
            "widest grants, a sysmodule result can only be narrower -- "
            "Phase 1 stops on this evidence unless desk work finds a "
            "new path (addendum SS3).")
    if tr.get("dsp_branch"):
        s["evidence"].append(
            "DSP (opportunistic, app vehicle only): %s"
            % tr["dsp_branch"])
    return s


# ----------------------------------------------------------------------
# Stage 2 -- VEHICLE (Package #6): capture.log + launcher.log jointly.
# Questions: launched? resident? streamed? stopped cleanly?
# Rules carried in: capture.log-absent (launcher present) = loader-step
# failure; no log at all = O8-class (DRY-RUN.md G1). Residency/stream
# evidence is the module's own log, labelled inference exactly as
# LAUNCHER.md SS3 labels it (no heartbeat exists).
# ----------------------------------------------------------------------

def stage2_vehicle(cap_inp, lau_inp):
    s = {"stage": 2, "title": "VEHICLE -- Package #6 capture.log + launcher.log",
         "capture_input": cap_inp, "launcher_input": lau_inp,
         "verdict": None, "launched": "unknown", "resident": "unknown",
         "streamed": "unknown", "stopped_cleanly": "unknown",
         "unparsed": [], "launcher_unknown": [], "evidence": []}
    cap_missing = cap_inp["status"] == "missing"
    lau_missing = lau_inp["status"] == "missing"
    lau = parse_launcher(lau_inp["text"]) if not lau_missing else None
    s["launcher"] = lau
    if lau is not None:
        s["launcher_unknown"] = lau["unknown_lines"]
    if cap_missing and lau_missing:
        s["verdict"] = "NO-LOG (O8-class)"
        s["launched"] = s["resident"] = s["streamed"] = \
            s["stopped_cleanly"] = "no evidence"
        s["evidence"].append(
            "Neither log exists: O8-class, localised to 'at or before "
            "SD bring-up' (DRY-RUN.md G1). Nothing ran far enough to "
            "leave a record -- or the logs were not sent.")
        return s
    p = PCL.parse(cap_inp["text"]) if not cap_missing else None
    if p is not None:
        s["unparsed"] = p["unparsed_3dscap"]
        s["parsed"] = p
    start_ok = bool(lau and lau["starts"] and lau["starts"][-1]["ok"])
    start_failed = bool(lau and lau["starts"]
                        and not lau["starts"][-1]["ok"])
    start_skipped = bool(lau and lau["starts_skipped"])
    pm_failed = bool(lau and lau["pmapp_init"]
                     and not lau["pmapp_init"]["ok"])
    if cap_missing:
        # Launcher ran; the module never wrote its log.
        if start_failed or pm_failed or start_skipped:
            s["verdict"] = "LAUNCH-FAILED"
            s["launched"] = "NO -- pm:app call failed/was skipped"
            which = ("PMAPP_INIT %s" % lau["pmapp_init"]["text"]
                     if pm_failed else
                     (lau["starts"][-1]["text"] if start_failed
                      else lau["starts_skipped"][-1]["text"]))
            s["evidence"].append(
                "launcher.log present, capture.log absent, and the "
                "launcher's own record shows the launch step failing: "
                + which)
        else:
            s["verdict"] = "LOADER-STEP-FAILURE"
            s["launched"] = ("launcher says START OK, module never "
                              "booted (no capture.log)")
            s["evidence"].append(
                "launcher.log present with START PMAPP_LaunchTitle OK, "
                "but no capture.log exists: the loader step failed -- "
                "PM reported success yet the module never ran far "
                "enough to open its log (or the module's config has "
                "logging off; LAUNCHER.md SS3 states that caveat).")
        s["resident"] = s["streamed"] = s["stopped_cleanly"] = \
            "no -- module never booted"
        return s
    # capture.log exists.
    if not p["boot"]:
        s["verdict"] = "CAPTURE-LOG-UNRECOGNISABLE"
        s["evidence"].append(
            "capture.log exists (%d lines) but has no 3DSCAP BOOT "
            "line: corrupt, truncated to nothing, or the wrong file."
            % cap_inp["lines"])
        return s
    boot = p["boot"]
    selftest = p["selftests"][-1] if p["selftests"] else None
    listening = any(e["state"] == "LISTENING" for e in p["net_events"])
    connected = sum(1 for e in p["net_events"]
                    if e["state"] == "CLIENT_CONNECTED")
    stats = p["stats"]
    frames_ok = stats[-1]["frames_ok_total"] if stats else 0
    inert = bool(selftest and selftest["result"] == "INERT")
    s["evidence"].append(
        "module build=%s; SELFTEST=%s%s; LISTENING=%s; "
        "CLIENT_CONNECTED x%d; STATS windows=%d; frames_ok total=%d"
        % (boot["build"],
           selftest["result"] if selftest else "(none)",
           " reason=" + selftest["reason"] if selftest and
           selftest["reason"] else "",
           "yes" if listening else "no", connected, len(stats),
           frames_ok))
    if lau_missing:
        s["evidence"].append(
            "launcher.log absent but capture.log present: the module "
            "evidently ran; the launcher step itself is unproven (its "
            "log is append-mode and flushed per action, so its absence "
            "means the launcher never ran on this card or its log was "
            "not sent). Module evidence below stands on its own.")
    elif start_ok:
        s["launched"] = "YES -- START PMAPP_LaunchTitle OK (%s)" \
            % lau["starts"][-1]["code"]
    elif start_failed:
        s["launched"] = "launcher START FAILED (%s) -- yet a module " \
            "log exists; read the module log as the authority" \
            % lau["starts"][-1]["code"]
    elif pm_failed or start_skipped:
        s["launched"] = "launcher could not start (pm:app) -- yet a " \
            "module log exists; read it as the authority"
    else:
        s["launched"] = "no START line in launcher.log; module log " \
            "is the only launch evidence"
    if inert:
        s["verdict"] = "MODULE-INERT"
        s["resident"] = "NO -- module booted and went INERT (%s)" \
            % (selftest["reason"] or "no reason logged")
        s["streamed"] = "NO"
        s["stopped_cleanly"] = "n/a -- module inert"
        return s
    if not listening:
        s["verdict"] = "MODULE-BOOT-INCOMPLETE (O8-class)"
        s["resident"] = "UNPROVEN -- BOOT present, no LISTENING"
        s["streamed"] = "NO"
        s["stopped_cleanly"] = "unknown"
        s["evidence"].append(
            "Log has a BOOT block but never reaches NET "
            "state=LISTENING and has no final SELFTEST verdict: the "
            "module died mid-boot -- read as O8-class for the vehicle "
            "stage (hang/crash localised to boot, before listening).")
        return s
    s["resident"] = "YES (inference) -- BOOT + LISTENING in the " \
        "module's own log; no heartbeat exists, so this proves it " \
        "reached listening and, with the stream evidence below, " \
        "stayed up while connected (LAUNCHER.md SS3)"
    streamed = connected > 0 and (frames_ok > 0 or len(stats) > 0)
    if not streamed:
        s["verdict"] = "LAUNCHED-NOT-STREAMED"
        s["streamed"] = "NO -- LISTENING but no client connection / " \
            "no STATS frames"
        s["stopped_cleanly"] = "unknown"
        return s
    s["streamed"] = "YES -- CLIENT_CONNECTED x%d, %d STATS windows, " \
        "frames_ok total=%d" % (connected, len(stats), frames_ok)
    # Stopped cleanly: the launcher's STOP result is the only stop
    # evidence that exists (the module logs no exit line of its own).
    if lau and lau["stops"]:
        last_stop = lau["stops"][-1]
        if last_stop["ok"]:
            s["stopped_cleanly"] = "YES -- STOP PMAPP_TerminateTitle " \
                "OK (%s)%s" % (last_stop["code"],
                               "; launcher then exited cleanly"
                               if lau["exit_clean"] else "")
            s["verdict"] = "VEHICLE-WORKS"
        else:
            s["stopped_cleanly"] = "NO -- STOP FAILED (%s)" \
                % last_stop["code"]
            s["verdict"] = "STREAMED-BUT-STOP-FAILED"
    elif lau and lau["stops_skipped"]:
        s["stopped_cleanly"] = "NO -- stop was skipped (pm:app not " \
            "connected)"
        s["verdict"] = "STREAMED-BUT-STOP-FAILED"
    else:
        s["stopped_cleanly"] = "NOT TESTED -- no STOP line in " \
            "launcher.log (stop step not attempted, or launcher.log " \
            "not sent)"
        s["verdict"] = "VEHICLE-WORKS-STOP-UNTESTED"
    return s


# ----------------------------------------------------------------------
# Stage 3 -- CALIBRATION (Package #2, spike2.log). calibrate.py's
# parse + maths, integrated: implied CPI per screen, bracket call,
# per-rung honest/marginal/impossible at the MEASURED CPI.
# ----------------------------------------------------------------------

def cpi_bracket(cpi):
    """Name the bracket a measured CPI falls in, vs {1.00,1.35,1.75}."""
    if cpi is None:
        return "UNCALIBRATED"
    if cpi < 0.85:
        return "BELOW-BRACKET (<0.85 -- faster than the 1.00 anchor)"
    if cpi < 1.175:
        return "LOW (~1.00 anchor)"
    if cpi <= 1.55:
        return "CENTRAL (~1.35 anchor)"
    if cpi <= 2.05:
        return "HIGH (~1.75 anchor)"
    return "ABOVE-BRACKET (>2.05 -- slower than the 1.75 anchor)"


def stage3_calibration(inp, route="bgr8"):
    s = {"stage": 3, "title": "CALIBRATION -- Package #2 spike2.log",
         "input": inp, "verdict": None, "route": route, "cpi": None,
         "bracket": None, "per_screen": {}, "rungs": [],
         "honest_rungs": [], "marginal_rungs": [], "unknown": 0,
         "evidence": [], "missing": []}
    if inp["status"] == "missing":
        s["verdict"] = "NO-LOG"
        s["bracket"] = "UNCALIBRATED"
        s["evidence"].append(
            "No spike2.log: Package #2 was not run (or its log was not "
            "sent). The ladder stays at the QEMU model (CPI 1.35 "
            "central) -- explicitly NOT calibrated.")
        return s
    d = CAL.parse_log(inp["path"])
    s["unknown"] = d["unknown"]
    s["parsed"] = d
    if d["boot"] is None:
        s["missing"].append("BOOT line absent -- rung/quality not "
                            "confirmed from the log itself")
    enc = {}
    for scr in ("top", "bottom"):
        rows = d["frames"].get(scr, [])
        st = CAL.stats([r[0] for r in rows])
        enc[scr] = st
        if st:
            s["per_screen"][scr] = st
        else:
            s["missing"].append("no FRAME lines for screen=%s" % scr)
    if enc.get("top") is None and not d["ticks"]:
        s["verdict"] = "UNCALIBRATABLE"
        s["bracket"] = "UNCALIBRATED"
        s["evidence"].append(
            "File exists (%d lines, %d unknown) but contains no "
            "usable FRAME or TICK data: corrupt, truncated to "
            "nothing, or the wrong file (calibrate.py's exit-2 case)."
            % (inp["lines"], d["unknown"]))
        return s
    implied = {}
    for scr in ("top", "bottom"):
        if enc.get(scr):
            pred = CAL.ENC_INSNS[scr] + CAL.CONV_INSNS["bgr8"][scr]
            implied[scr] = enc[scr]["median"] / CAL.insns_to_ms(pred, 1.00)
            s["evidence"].append(
                "%s: n=%d enc_ms median=%.2f -> implied CPI %.2f"
                % (scr, enc[scr]["n"], enc[scr]["median"], implied[scr]))
    if len(implied) == 2:
        agree = abs(implied["top"] - implied["bottom"]) \
            / max(implied.values()) <= 0.25
        s["evidence"].append(
            "A4 single-factor check: top/bottom implied CPI within "
            "25%% -> %s" % ("CONSISTENT" if agree else
                             "INCONSISTENT -- carry per-screen factors"))
    cpi = statistics.mean(implied.values()) if implied else CAL.CPI_CENTRAL
    s["cpi"] = cpi if implied else None
    s["bracket"] = cpi_bracket(cpi if implied else None)
    degraded = []
    if not d["has_ticks_field"]:
        degraded.append("enc_ticks absent -- integer enc_ms used "
                        "(+-1 ms quantisation)")
    if not d["ticks"]:
        degraded.append("no TICK lines -- achieved-fps check "
                        "unavailable")
    if not d["clean_exit"]:
        degraded.append("no CLEAN EXIT line -- log truncated or the "
                        "run did not exit via START; totals "
                        "cross-check unavailable")
    if not implied:
        degraded.append("no encode data -- ladder shown at QEMU "
                        "CPI-central only, NOT calibrated")
    s["missing"].extend(degraded)
    for rung in CAL.LADDER:
        name, tf, q, bf, scale = rung
        cpu_q, mbs = CAL.rung_cpu(rung, CAL.CPI_CENTRAL, route)
        cpu_c, _ = CAL.rung_cpu(rung, cpi, route)
        vq = CAL.verdict(cpu_q, mbs)
        vc = CAL.verdict(cpu_c, mbs)
        s["rungs"].append({"rung": name, "shape": "%d/%d @%d %s"
                            % (tf, bf, q, scale), "qemu_cpu": cpu_q,
                            "qemu_verdict": vq, "cal_cpu": cpu_c,
                            "cal_verdict": vc, "mbs": mbs})
        if vc == "SUSTAINABLE":
            s["honest_rungs"].append(name)
        elif vc.startswith("MARGINAL"):
            s["marginal_rungs"].append(name)
    s["verdict"] = "CALIBRATED-DEGRADED" if degraded else "CALIBRATED"
    s["evidence"].append(
        "Calibrated CPI = %.2f -> bracket %s. Honest (SUSTAINABLE at "
        "the measured CPI): %s. Marginal (not honest as sustainable): "
        "%s." % (cpi, s["bracket"],
                 ", ".join(s["honest_rungs"]) or "NONE",
                 ", ".join(s["marginal_rungs"]) or "none"))
    return s


# ----------------------------------------------------------------------
# NEXT STEPS -- one headline action per combined outcome, chosen by a
# fixed priority order (safety > stops > loader > calibration > go).
# ----------------------------------------------------------------------

def next_steps(s1, s2, s3):
    bullets = []
    # 1. Safety / O8-class first: anything that hung or vanished.
    if s1["verdict"] in ("NO-LOG", "TRUNCATED (O8)") or \
            s2["verdict"] in ("NO-LOG (O8-class)",
                              "MODULE-BOOT-INCOMPLETE (O8-class)"):
        head = ("SAFETY FIRST (O8-class): remove the test files per "
                "the package removal lists, verify a stock boot, and "
                "report exactly where it stopped -- never re-run the "
                "faulting step unchanged; a revised run skipping that "
                "step needs Nate's go-ahead.")
        bullets.append("Stage detail: capture=%s; vehicle=%s."
                       % (s1["verdict"], s2["verdict"]))
        return head, bullets
    if s1["verdict"] == "UNRECOGNISABLE" or \
            s2["verdict"] in ("CAPTURE-LOG-UNRECOGNISABLE",) or \
            s3["verdict"] == "UNCALIBRATABLE":
        head = ("RE-SEND THE LOGS: at least one returned file is "
                "unrecognisable (corrupt / wrong file / truncated to "
                "nothing), so that stage cannot be verdicted. Ask Nate "
                "to re-copy it whole and unedited from the SD card, "
                "then re-run this runner -- no new hardware run is "
                "needed for the stages whose logs are intact.")
        bullets.append("capture=%s; vehicle=%s; calibration=%s."
                       % (s1["verdict"], s2["verdict"], s3["verdict"]))
        return head, bullets
    # 2. Phase-1 stop outcomes.
    if s1["verdict"].startswith("ALL-DENIED"):
        head = ("PHASE 1 STOPS: report the all-denied per-path table "
                "to Nate. Desk work only -- look for a new capture "
                "path; no sysmodule design proceeds on this evidence.")
        bullets.append("DSP reading (opportunistic) does not change "
                       "this: it is app-vehicle evidence only.")
        return head, bullets
    if s1["verdict"] == "DISCOVERY-ONLY":
        head = ("DESK TASK: GSP discovery works but no pixel path "
                "does. Interrogate the denied/faulted pixel-path "
                "evidence (gx src_kind, census lines) at the desk "
                "before any new hardware run is proposed to Nate.")
        return head, bullets
    # 3. Vehicle failures while capture route exists.
    if s2["verdict"] in ("LAUNCH-FAILED", "LOADER-STEP-FAILURE",
                         "MODULE-INERT"):
        head = ("FIX THE VEHICLE, NOT THE CAPTURE DESIGN: the "
                "capture route (%s) is proven in the app vehicle, but "
                "Package #6's launch step failed (%s). Desk-check the "
                "pm:app Result code and the module boot block, fix the "
                "loader step, and re-run Package #6 only."
                % (s1["route"], s2["verdict"]))
        return head, bullets
    if s2["verdict"] == "LAUNCHED-NOT-STREAMED":
        head = ("VEHICLE PARTIAL: module launched and reached "
                "LISTENING but nothing streamed. Check discovery / "
                "viewer connection on the PC side and the module's "
                "NET lines; the capture route (%s) is unaffected."
                % s1["route"])
        return head, bullets
    if s2["verdict"] == "STREAMED-BUT-STOP-FAILED":
        head = ("VEHICLE MOSTLY WORKS: it launched, stayed resident "
                "and streamed, but STOP failed. Desk-check the "
                "TerminateTitle Result code before the capture design "
                "rides this vehicle; a module that cannot be stopped "
                "cleanly is not yet a shippable vehicle.")
        return head, bullets
    # 4. Calibration missing/degraded while the rest works.
    if s3["verdict"] in ("NO-LOG", "UNCALIBRATABLE"):
        head = ("PROCEED ON CAPTURE, HOLD THE LADDER: design capture "
                "on %s inside the proven vehicle, but do NOT quote any "
                "ladder rung as hardware-honest -- Package #2 produced "
                "no calibration, so the ladder is still the QEMU model "
                "until spike2 is re-run." % s1["route"])
        return head, bullets
    # 5. Everything worked.
    head = ("PROCEED: build the real capture on %s inside the proven "
            "Option B vehicle, with the ladder capped at the honest "
            "rungs from Stage 3 (%s) at calibrated CPI %.2f (%s)."
            % (s1["route"],
               ", ".join(s3["honest_rungs"]) or "none",
               s3["cpi"] if s3["cpi"] is not None else CAL.CPI_CENTRAL,
               s3["bracket"]))
    if s2["verdict"] == "VEHICLE-WORKS-STOP-UNTESTED":
        bullets.append("One loose end: the stop step was not "
                         "exercised in this session -- fold a stop "
                         "check into the next run (do not re-run this "
                         "one just for that).")
    if s3["verdict"] == "CALIBRATED-DEGRADED":
        bullets.append("Calibration is degraded (%s) -- the CPI "
                         "stands, but fold the missing pieces into "
                         "the next spike2 run."
                         % "; ".join(s3["missing"]))
    if s1["route"].startswith("BACKDOOR"):
        bullets.append("CAUTION: the only working path is the "
                         "app-only backdoor, which never becomes the "
                         "CXI plan -- treat 'proceed' as 'proceed to "
                         "a desk design for a CXI-viable path', not "
                         "as building on the backdoor.")
    return head, bullets


# ----------------------------------------------------------------------
# Rendering. One data structure -> plain text and markdown sheets with
# identical sections, in identical order:
#   SESSION VERDICT SHEET / INPUTS / STAGE 1 / STAGE 2 / STAGE 3 /
#   COMBINED VERDICT / NEXT STEPS / UNPARSED LINES & SURPRISES
# ----------------------------------------------------------------------

def build_sheet(paths, route="bgr8"):
    inputs = {k: load_input(v) for k, v in paths.items()}
    s1 = stage1_capture(inputs["app_probe"])
    s2 = stage2_vehicle(inputs["capture"], inputs["launcher"])
    s3 = stage3_calibration(inputs["spike2"], route=route)
    head, bullets = next_steps(s1, s2, s3)
    return {"inputs": inputs, "stage1": s1, "stage2": s2,
            "stage3": s3, "next_head": head, "next_bullets": bullets}


def _combined_line(sheet):
    s1, s2, s3 = sheet["stage1"], sheet["stage2"], sheet["stage3"]
    return "capture=%s | vehicle=%s | calibration=%s" % (
        s1["verdict"], s2["verdict"], s3["verdict"])


def render_text(sheet):
    L = []
    A = L.append
    A("=" * 72)
    A("SESSION VERDICT SHEET -- 3DS Capture one-session triage (#5 -> #6 -> #2)")
    A("=" * 72)
    A("")
    A("INPUTS")
    for key, label in (("app_probe", "#5 app-probe.log"),
                       ("capture", "#6 capture.log"),
                       ("launcher", "#6 launcher.log"),
                       ("spike2", "#2 spike2.log")):
        inp = sheet["inputs"][key]
        A("  %-18s %-8s %s (%d lines)" % (label, inp["status"],
                                          inp["path"], inp["lines"]))
    A("")
    s1 = sheet["stage1"]
    A("-" * 72)
    A("STAGE 1 -- CAPTURE (Package #5, app-probe.log)")
    A("-" * 72)
    A("verdict: %s" % s1["verdict"])
    A("capture route the project takes: %s" % s1["route"])
    if s1["base_branch"]:
        A("base O-branch (probe-1 decoding): %s" % s1["base_branch"])
    if s1["paths"]:
        A("per-path verdicts:")
        for name in PCL.PATH_ORDER:
            e = s1["paths"].get(name)
            if e:
                A("  %-14s %-12s reason=%s" % (name, e["result"],
                                               e["reason"]))
    for c in s1["combined"]:
        A("combined reading: %s" % c)
    for e in s1["evidence"]:
        A("evidence: %s" % e)
    A("")
    s2 = sheet["stage2"]
    A("-" * 72)
    A("STAGE 2 -- VEHICLE (Package #6, capture.log + launcher.log)")
    A("-" * 72)
    A("verdict: %s" % s2["verdict"])
    A("  launched:        %s" % s2["launched"])
    A("  resident:        %s" % s2["resident"])
    A("  streamed:        %s" % s2["streamed"])
    A("  stopped cleanly: %s" % s2["stopped_cleanly"])
    for e in s2["evidence"]:
        A("evidence: %s" % e)
    A("")
    s3 = sheet["stage3"]
    A("-" * 72)
    A("STAGE 3 -- CALIBRATION (Package #2, spike2.log)")
    A("-" * 72)
    A("verdict: %s" % s3["verdict"])
    if s3["cpi"] is not None:
        A("calibrated CPI: %.2f  bracket: %s" % (s3["cpi"],
                                                 s3["bracket"]))
    else:
        A("calibrated CPI: none  bracket: %s" % s3["bracket"])
    if s3["rungs"]:
        A("ladder at the measured CPI (route=%s):" % s3["route"])
        A("  %-8s %-16s %9s %-16s %9s %s" % ("rung", "shape",
                                             "qemu%", "qemu verdict",
                                             "cal%", "cal verdict"))
        for r in s3["rungs"]:
            A("  %-8s %-16s %9.1f %-16s %9.1f %s"
              % (r["rung"], r["shape"], r["qemu_cpu"], r["qemu_verdict"],
                 r["cal_cpu"], r["cal_verdict"]))
        A("honest rungs (SUSTAINABLE at measured CPI): %s"
          % (", ".join(s3["honest_rungs"]) or "NONE"))
    for e in s3["evidence"]:
        A("evidence: %s" % e)
    for m in s3["missing"]:
        A("missing/degraded: %s" % m)
    A("")
    A("-" * 72)
    A("COMBINED VERDICT")
    A("-" * 72)
    A(_combined_line(sheet))
    A("")
    A("-" * 72)
    A("NEXT STEPS")
    A("-" * 72)
    A("NEXT ACTION: %s" % sheet["next_head"])
    for b in sheet["next_bullets"]:
        A("  - %s" % b)
    A("")
    A("-" * 72)
    A("UNPARSED LINES & SURPRISES (accounted, never silent)")
    A("-" * 72)
    s1u = sheet["stage1"]["unparsed"]
    s2u = sheet["stage2"]["unparsed"]
    A("app-probe.log: %d unparsed 3DSCAP lines, %d non-3DSCAP junk lines"
      % (len(s1u), sheet["stage1"]["junk_lines"]))
    for u in s1u[:10]:
        A("  unparsed app-probe line %d: %s" % (u["line"], u["text"]))
    A("capture.log: %d unparsed 3DSCAP lines" % len(s2u))
    for u in s2u[:10]:
        A("  unparsed capture line %d: %s" % (u["line"], u["text"]))
    lu = sheet["stage2"]["launcher_unknown"]
    A("launcher.log: %d unknown lines" % len(lu))
    for u in lu[:10]:
        A("  unknown launcher line %d: %s" % (u["line"], u["text"]))
    A("spike2.log: %d unknown lines (calibrate.py accounting)"
      % sheet["stage3"]["unknown"])
    total = len(s1u) + len(s2u) + len(lu) + sheet["stage3"]["unknown"] \
        + sheet["stage1"]["junk_lines"]
    A("total unaccounted-format lines: %d%s" % (
        total, " -- all listed above" if total else " -- clean"))
    return "\n".join(L) + "\n"


def render_markdown(sheet):
    t = render_text(sheet)
    out = ["# SESSION VERDICT SHEET -- 3DS Capture one-session triage "
           "(#5 -> #6 -> #2)", "", "```text", t.rstrip("\n"), "```", ""]
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Combined one-session triage for 3DS Capture "
                    "Packages #5 + #6 + #2.")
    ap.add_argument("--app-probe", help="Package #5 app-probe.log")
    ap.add_argument("--capture", help="Package #6 capture.log")
    ap.add_argument("--launcher", help="Package #6 launcher.log")
    ap.add_argument("--spike2", help="Package #2 spike2.log")
    ap.add_argument("--route", choices=["bgr8", "rgb565"],
                    default="bgr8")
    ap.add_argument("--out", help="also write the plain-text sheet here")
    ap.add_argument("--markdown", help="also write the markdown sheet "
                                       "here")
    a = ap.parse_args(argv)
    sheet = build_sheet({"app_probe": a.app_probe,
                         "capture": a.capture,
                         "launcher": a.launcher,
                         "spike2": a.spike2}, route=a.route)
    text = render_text(sheet)
    sys.stdout.write(text)
    if a.out:
        with open(a.out, "w") as fh:
            fh.write(text)
    if a.markdown:
        with open(a.markdown, "w") as fh:
            fh.write(render_markdown(sheet))
    return 0


if __name__ == "__main__":
    sys.exit(main())
