#!/usr/bin/env python3
"""parse_capture_log.py -- PC-side parser for the 3DS Capture module self-log.

Reads a `capture.log` written by the streaming module
(`sdmc:/3ds-capture/capture.log`, format: ARCHITECTURE.md SS6.2/SS6.3 as
implemented in module-stream/source/main.c + net.c) and prints a summary
table for CARD-G6-GAMECOST.md (and the log half of CARD-G5-STABILITY.md):

  - boot block: build, effective config, MEM result, service grants,
    framebuffer lines, final SELFTEST verdict;
  - per-STATS-window cpu_frac (derived, see below), encode-ms, frames;
  - rung history: every LADDER transition plus the rung reported by each
    STATS line, as a timeline;
  - verdicts against DESIGN.md SS10.3(8): cpu_frac <= 0.25 in every
    1-second-equivalent window (checked here per 5 s STATS window --
    coarser, and labelled as such), and time spent at each rung.

cpu_frac derivation (honest): the shipped module does NOT log a literal
`cpu_frac=` field. Its STATS line logs, per 5 s window while a client is
connected:

    3DSCAP STATS window_s=5 busy_ms=<n> util_pct=<n> enc_ms_avg=<n> \
        frames_ok=<n> frames_dropped=<n> rung=<top_fps>/<quality>/<screens>

`util_pct` is busy time as a percentage of the window, so
cpu_frac = util_pct / 100 = busy_ms / (window_s * 1000). This parser
computes it both ways and warns if they disagree by more than 0.01.
If a future build logs an explicit `cpu_frac=<f>` on any line, that
value is used verbatim for that window and marked as explicit.

`frames_ok` / `frames_dropped` are cumulative totals in the shipped
module, so per-window values are reported as deltas between consecutive
STATS lines (the first STATS line's delta is against zero).

Rung names: STATS reports rung as <fps>/<quality>/<screens>, not as an
R-index. The parser maps (top_fps, quality) back to the PROTOCOL SS5.2
ladder -- R0 30/80, R1 30/70, R2 20/70, R3 20/55, R4 15/55, R5 10/40 --
when the pair matches exactly; otherwise it reports the raw pair.

Usage:
    python3 parse_capture_log.py <capture.log> [--csv out.csv] [--json]
    python3 parse_capture_log.py --selftest

Python 3, standard library only. Exit code: 0 = parsed (verdicts are
data, not exit codes); 1 = file unreadable / no recognisable 3DSCAP
lines / selftest failure.
"""

import argparse
import json
import re
import statistics
import sys

CPU_FRAC_TARGET = 0.25  # DESIGN SS4.1 / SS10.3(8)

# PROTOCOL SS5.2 ladder: (top_fps, quality) -> (rung, bottom_fps)
LADDER = {
    (30, 80): ("R0", 10),
    (30, 70): ("R1", 5),
    (20, 70): ("R2", 5),
    (20, 55): ("R3", 2),
    (15, 55): ("R4", 0),
    (10, 40): ("R5", 0),
}

RE_BOOT = re.compile(r"3DSCAP BOOT build=(\S+) proto=(\S+) log=(\S+)")
RE_CONFIG = re.compile(
    r"3DSCAP CONFIG source=(\S+) port=(\d+) fps_cap=(\d+) quality=(\d+)"
    r" screens=(\S+) discovery=(\S+)")
# Hardware rounds 1-2 (2026-12-14): extra config line, heartbeat,
# srv notifications. CAPTURE change lines are CAPTURE kv events.
RE_CONFIG2 = re.compile(r"3DSCAP CONFIG2 (.*)$")
RE_HB = re.compile(r"3DSCAP HB (.*)$")
RE_SRV = re.compile(r"3DSCAP SRV notification id=(0x[0-9A-Fa-f]+)")
RE_WARN = re.compile(r"3DSCAP CONFIG warn line=(\d+) key=(\S+) reason=(\S+)")
RE_MEM = re.compile(
    r"3DSCAP MEM requested=(\d+) allocated=(\d+) result=(\S+) failed_row=(\S+)")
RE_SVC = re.compile(r"3DSCAP SVC name=(\S+) result=(\S+) code=(0x[0-9A-Fa-f]+)")
RE_FB = re.compile(r"3DSCAP FB top phys=(\S+) bottom phys=(\S+) result=(\S+)(?: reason=(\S+))? code=(\S+)")
RE_FBREAD = re.compile(
    r"3DSCAP FB read method=(\S+)(?: screen=(\S+))? result=(\S+)"
    r" checksum=(0x[0-9A-Fa-f]+) nonzero_bytes=(\d+)")
RE_SELFTEST = re.compile(r"3DSCAP SELFTEST result=(\S+)(?: reason=(\S+))?")
RE_NET = re.compile(r"3DSCAP NET state=(\S+)(?:\s+(.*))?$")
# Discovery responder answer (module-stream net.c disc_log, also in the
# staged Package #6 binary). Not a state change: kept apart so the
# connect/gone counts stay exact.
RE_NET_DISC = re.compile(r"3DSCAP NET discovery probe answered src=(\S+)")
RE_LADDER = re.compile(
    r"3DSCAP LADDER from=([RM]\d+(?:'|-full)?) to=([RM]\d+(?:'|-full)?)"
    r" reason=(\S+) class=(\S+)")
# (Labels: R0..R5 on the pinned ladder; the half-res variants add R5',
# R6', R7' and halfres_b's R5-full -- main.c gov_label().)
RE_STATS = re.compile(
    r"3DSCAP STATS window_s=(\d+) busy_ms=(\d+) util_pct=(\d+)"
    r" enc_ms_avg=(\d+) frames_ok=(\d+) frames_dropped=(\d+)"
    r" rung=(\d+)/(\d+)/(\S+)")
RE_HEALTH = re.compile(r"3DSCAP HEALTH worker=(\S+) state=(\S+) action=(\S+)")
RE_CPUFRAC_EXPLICIT = re.compile(r"cpu_frac=([0-9]*\.?[0-9]+)")
# Review-pass module builds add the highest trailing-1 s utilisation the
# governor saw in the window (the DESIGN budget is per 1 s). Older
# builds' STATS lines simply lack it.
RE_PEAK1S = re.compile(r"\bpeak1s_pct=(\d+)")
# Review pass 2 (module-stream capture_source=fb, sleep_pause,
# encode_core): key=value event lines, kept as dicts. STATS gains
# trailing fb_frames= / pattern_frames= / paused= (optional).
RE_KV_EVENT = re.compile(r"3DSCAP (CAPTURE|SLEEP|CORE)\b\s*(.*)$")
RE_STATS_FB = re.compile(r"\bfb_frames=(\d+) pattern_frames=(\d+)(?: paused=(\d))?")
# Review pass 3: frames whose displayed buffer changed while being read
# (a likely tear; compare fb_snapshot=on/off). Optional.
RE_STATS_FLIPS = re.compile(r"\bfb_flips_mid=(\d+)")

# --- Phase 1 probe lines (module-probe/source/main.c; formats verbatim).
# Added by the s2-triage dry run: the probe's capture.log is a different
# dialect from the streaming module's -- without these, every PROBE/DSP
# line fell into unparsed_3dscap and no O1-O9 branch could be named.
RE_PROBE_VERDICT = re.compile(
    r"3DSCAP PROBE VERDICT fb_access=(\S+) mem_ok=(\S+) soc_ms=(-?\d+)"
    r" outcome=O(\d+)")
RE_FB_SANITY = re.compile(
    r"3DSCAP PROBE fb-sanity checks=(\S+) result=(\S+) failed=(\S+)")
RE_QUERYMEM = re.compile(
    r"3DSCAP PROBE try=querymem phys=(\S+) screen=(\S+) mapped=(\S+)"
    r" readable=(\S+) result=(\S+)")
RE_GX = re.compile(
    r"3DSCAP PROBE try=gx-transfer src=(\S+) bytes=(\d+)"
    r"(?: result=(\S+) code=(\S+))?")
RE_LIVENESS = re.compile(
    r"3DSCAP PROBE liveness result=(\S+) checksum1=(\S+) checksum2=(\S+)"
    r"(?: source=(\S+))?")
RE_DIRECT = re.compile(
    r"3DSCAP PROBE try=direct-read result=(\S+)"
    r"(?: reason=(\S+))? checksum=(\S+)(?: match_gx64=(\S+))?")
RE_MEMPOOL = re.compile(
    r"3DSCAP PROBE mempool max_contiguous=(\d+) total_held=(\d+)"
    r" ceiling_reached=(\S+)")
RE_FB_RECHECK = re.compile(
    r"3DSCAP PROBE fb-recheck t=(\d+) top phys=(\S+) changed=(\S+)")
RE_TRY = re.compile(
    r"3DSCAP (?:PROBE|DSP) try=(\S+?)(?:\s|$)")
# --- DSP-tap variant lines (lanes/s2-audioprobe module-probe-audio).
RE_DSP_VERDICT = re.compile(
    r"3DSCAP DSP VERDICT tap=(\S+) branch=(\S+) reason=(\S+)")
RE_DSP_QUERY = re.compile(
    r"3DSCAP DSP query area=(\d+) phys=(\S+) mapped=(\S+) readable=(\S+)"
    r" result=(\S+) code=(\S+)")
RE_DSP_READ = re.compile(
    r"3DSCAP DSP read area=(\d+) set=(\d+) phys=(\S+)"
    r" frame_counter=(\d+) output_checksum=(\S+)"
    r" output_nonzero_bytes=(\d+) tick_ms=(\d+)")
RE_DSP_SUMMARY = re.compile(
    r"3DSCAP DSP area=(\d+) summary counter_delta_50ms=(\d+)"
    r" counter_delta_60s=(\d+) counter_rate_milli_per_sec=(\d+)"
    r" parity_ok=(\S+) samples_changed=(\S+) samples_nonzero=(\S+)")


# --- probe-2 path-battery lines (lanes/s3-probe2; formats per
# PROBE2-IMPL.md S5). The PATH lines are the per-path verdict contract;
# dsp is the seventh path, carried by the DSP VERDICT line above.
RE_PATH = re.compile(
    r"3DSCAP PATH name=(\S+) result=(\S+) reason=(\S+)")
RE_PROBE2_TRY = re.compile(r"3DSCAP PROBE2 try=(\S+?)(?:\s|$)")
RE_PROBE2_FINGERPRINT = re.compile(
    r"3DSCAP PROBE2 fingerprint vehicle=(\S+) build=(\S+) kernel=(\S+)")
RE_PROBE2_BACKDOOR = re.compile(
    r"3DSCAP PROBE2 backdoor result=(\S+)"
    r"(?: checksum=(\S+) nonzero_bytes=(\d+) match_window64=(\S+)"
    r"| reason=(\S+))?")

PATH_ORDER = ["bit31-regs", "bit31-pixels", "static-window", "gsp-info",
              "gx-transfer", "backdoor", "dsp"]

# (proves, next) per path per result. Wording is the addendum table in
# lanes/s2-triage/PROBE2-TRIAGE-ADDENDUM.md, kept in one place here.
PATH_MEANING = {
    "bit31-regs": {
        "WORKS": ("The bit-31 physmem window is readable in this vehicle "
                  "and the framebuffer addresses come from the display "
                  "registers themselves.",
                  "Address discovery is solved for this vehicle. The CXI "
                  "vehicle still needs its own run -- grants differ."),
        "DENIED": ("The register window read, but the sanity checks "
                   "failed (zero/unaligned/out-of-range/unstable/"
                   "incoherent): no trustworthy address was obtained.",
                   "Desk-check the register offsets/sanity rules; do not "
                   "scan memory. Pixel steps gated on this will be SKIPPED."),
        "FAULTED": ("The register read itself faulted the probe (log "
                    "ends at the V2 try line).",
                    "Treat as denied-by-behaviour: a revised probe "
                    "skipping V2 may be proposed -- never re-run unchanged."),
        "SKIPPED": ("Not attempted (probe_paths gate). No evidence.",
                    "Re-run with probe_paths=all if this path matters."),
    },
    "bit31-pixels": {
        "WORKS": ("Live pixels were read directly through the bit-31 "
                  "window (full-frame checksum, nonzero, liveness). "
                  "S5.1 is retired via direct read in this vehicle.",
                  "Direct-read capture is the design path, subject to "
                  "the same result in the CXI vehicle before the "
                  "sysmodule design relies on it."),
        "DENIED": ("The window is readable for registers but the pixel "
                   "read produced an all-zero frame.",
                   "Check the census/SEL choice; the path is not proven "
                   "and must not be designed on."),
        "FAULTED": ("The pixel read faulted the probe (log ends at the "
                    "V3 try line).",
                    "Denied-by-behaviour; revised probe skipping V3 "
                    "only, with Nate's go-ahead."),
        "SKIPPED": ("Gated out: census said the bit-31 VRAM VA is not "
                    "mapped, or no valid address, or probe_paths.",
                    "Read the reason token: census-not-mapped is itself "
                    "evidence the VA is unmapped in this vehicle."),
    },
    "static-window": {
        "WORKS": ("Live pixels were read through the static VRAM "
                  "window at 0x1F000000.",
                  "The static-mapping route works in this vehicle. For "
                  "the CXI vehicle the read-only StaticMapping RSF "
                  "line is the mechanism -- its own run decides it."),
        "DENIED": ("The static window read produced an all-zero frame.",
                   "Not a usable path as mapped; do not design on it."),
        "FAULTED": ("The static-window read faulted the probe.",
                    "Denied-by-behaviour; revised probe skipping V4 "
                    "only, with Nate's go-ahead."),
        "SKIPPED": ("Gated out: census said 0x1F000000 is not mapped, "
                    "the framebuffer is not in VRAM, or no valid address.",
                    "census-not-mapped in the APP vehicle says nothing "
                    "about the mapping CXI, whose exheader requests the "
                    "mapping explicitly -- the RSF question stays open "
                    "for the CXI session."),
    },
    "gsp-info": {
        "WORKS": ("GSP returned the capture addresses via "
                  "ImportDisplayCaptureInfo with no GPU right held, and "
                  "the cross-check matched the register read.",
                  "Address discovery has a second, service-based route; "
                  "useful if the register window ever closes."),
        "DENIED": ("The no-right GSP query was refused or failed.",
                   "Expected if GSP gates the call behind the right; "
                   "the register route is the discovery path."),
        "FAULTED": ("The GSP query faulted/hung the probe.",
                    "Denied-by-behaviour; do not retry the raw call "
                    "unchanged."),
        "SKIPPED": ("No GSP session was available, or probe_paths.",
                    "A session failure is grant-layer evidence -- read "
                    "it with the SVC census lines."),
    },
    "gx-transfer": {
        "WORKS": ("A GX display transfer into the probe's own buffer "
                  "completed with live pixels (the O3 mechanism).",
                  "GX is a proven capture mechanism in this vehicle; "
                  "Phase 1's transfer design can rely on it, subject "
                  "to the CXI vehicle's own run."),
        "DENIED": ("The transfer completed but produced an all-zero "
                   "frame, or the submit failed.",
                   "Interrogate source-VA kind in the gx-transfer "
                   "evidence line before concluding the mechanism fails."),
        "FAULTED": ("The transfer was submitted but the relay queue "
                    "never drained inside the budget (queue-timeout).",
                    "GX is unproven, not disproven: check src_kind and "
                    "the right acquire/release lines; a source-VA fix "
                    "is a desk task."),
        "SKIPPED": ("Gated out: no session, no valid address, or the "
                    "non-blocking right was unavailable.",
                    "right-unavailable is a timing result, not a denial "
                    "-- a re-run may acquire it."),
    },
    "backdoor": {
        "WORKS": ("svcCustomBackdoor was serviced (the Luma k11 "
                  "extension is active) and the kernel-side copy "
                  "returned framebuffer bytes; match_window64 says "
                  "whether they agree with the window read.",
                  "A last-resort path exists in the app vehicle. It is "
                  "app-only by design and never becomes the CXI plan."),
        "DENIED": ("The backdoor returned with an all-zero copy.",
                   "Serviced but useless at this address; do not "
                   "design on it."),
        "FAULTED": ("done-flag-clear (the SVC was not serviced or the "
                    "copy never ran), or the log ends at the POINT OF "
                    "NO RETURN line -- the V9 fault/reboot point.",
                    "done-flag-clear in the app vehicle means the k11 "
                    "extension did not service SVC 0x80 on this console "
                    "setup. A truncated log is read the same way, with "
                    "everything before V9 standing as evidence."),
        "SKIPPED": ("No valid address, or probe_paths. In the CXI "
                    "vehicle this is always SKIPPED by design "
                    "(cxi-vehicle-not-attempted).",
                    "No evidence; nothing to act on."),
    },
    "dsp": {
        "WORKS": ("DSP areas were readable with the counter advancing "
                  "and samples live (C1-PASS-CANDIDATE).",
                  "OPPORTUNISTIC in the app vehicle only: it is not "
                  "the Package #4 audio verdict and does not retire "
                  "C1 for the sysmodule. Phase 4 still needs its own "
                  "gates."),
        "DENIED": ("The DSP tap was denied (C1-FAIL) or readable but "
                   "counter-only/static (C1-COUNTER-ONLY / "
                   "C1-UNPROVEN-STATIC).",
                   "In this vehicle only. The sysmodule audio question "
                   "stays with the CXI session; no escalation from "
                   "this line alone."),
        "FAULTED": ("The log ends inside the DSP step (a DSP try/read "
                    "line with no DSP VERDICT).",
                    "Denied-by-behaviour for this step; the rest of "
                    "the battery's verdicts still stand."),
        "SKIPPED": ("V7 excluded by probe_paths (DSP VERDICT "
                    "tap=SKIPPED branch=not-run).",
                    "No evidence; re-run with probe_paths=all."),
    },
}


def path_triage(p):
    """Per-path verdicts for a probe-2 log (PROBE2-IMPL.md S3/S5).

    Sources, in order of authority: the six PATH lines; the DSP
    VERDICT for the dsp path; and, for a truncated log (no PATH lines,
    no PROBE VERDICT), the last PROBE2 try line -- a log ending at the
    V9 POINT OF NO RETURN marks backdoor FAULTED and every other path
    NOT-REPORTED, because the PATH lines are only emitted at the end.
    """
    pv = {e["name"]: e for e in p["paths"]}
    truncated = not p["paths"] and p["probe_verdict"] is None \
        and bool(p["boot"]) and p["boot"]["build"] == "probe-2"
    last_try = p["probe2_tries"][-1] if p["probe2_tries"] else None
    out = {"truncated": truncated, "last_try": None, "paths": {},
           "combined": []}
    if last_try:
        out["last_try"] = {"line": last_try["line"],
                           "try": last_try["try"],
                           "text": last_try["text"]}
    for name in PATH_ORDER:
        if name == "dsp":
            continue
        e = pv.get(name)
        if e:
            result, reason = e["result"], e["reason"]
        elif truncated and name == "backdoor" and last_try and \
                last_try["try"] in ("backdoor", "backdoor-ponr"):
            result, reason = "FAULTED", "log-ends-at-point-of-no-return"
        elif truncated:
            result, reason = "NOT-REPORTED", "log-truncated-before-path-lines"
        else:
            result, reason = "NOT-REPORTED", "no-path-line"
        meaning = PATH_MEANING[name].get(result)
        out["paths"][name] = {
            "result": result, "reason": reason,
            "proves": meaning[0] if meaning else "",
            "next": meaning[1] if meaning else ""}
    # dsp path, from the DSP VERDICT (or its absence).
    dv = p["dsp_verdict"]
    if dv:
        if dv["tap"] == "READABLE" and dv["branch"] == "C1-PASS-CANDIDATE":
            dres = "WORKS"
        elif dv["tap"] == "SKIPPED":
            dres = "SKIPPED"
        else:
            dres = "DENIED"
        dreason = "%s/%s" % (dv["tap"], dv["branch"])
    elif any("DSP" in e["text"] for e in p["probe_events"]) and \
            p["probe_verdict"] is None and not p["paths"]:
        dres, dreason = "FAULTED", "log-truncated-inside-dsp-step"
    elif truncated:
        dres, dreason = "NOT-REPORTED", "log-truncated-before-path-lines"
    else:
        dres, dreason = "NOT-REPORTED", "no-dsp-verdict"
    meaning = PATH_MEANING["dsp"].get(dres)
    out["paths"]["dsp"] = {
        "result": dres, "reason": dreason,
        "proves": meaning[0] if meaning else "",
        "next": meaning[1] if meaning else ""}
    # Combined-outcome readings.
    r = {k: v["result"] for k, v in out["paths"].items()}
    works = [k for k, v in r.items() if v == "WORKS"]
    if r.get("bit31-pixels") == "WORKS" and \
            r.get("static-window") in ("DENIED", "SKIPPED"):
        out["combined"].append(
            "bit31 works + static denied/skipped = the bit-31 window "
            "is the path; the static-mapping/RSF question stays open "
            "for the CXI session.")
    if r.get("static-window") == "WORKS" and \
            r.get("bit31-pixels") != "WORKS":
        out["combined"].append(
            "static-only = the static VRAM window is the working "
            "pixel path; the bit-31 pixel VA is not mapped in this "
            "vehicle, which strengthens (not settles) the case for "
            "the mapping CXI's RSF line.")
    if r.get("gx-transfer") == "WORKS" and not any(
            r.get(k) == "WORKS" for k in
            ("bit31-pixels", "static-window", "backdoor")):
        out["combined"].append(
            "GX-only = capture works via transfer into our own "
            "buffer and no direct-read path works: the O3 design "
            "(transfer-based capture) is the only proven shape.")
    if r.get("backdoor") == "WORKS" and \
            r.get("bit31-pixels") == "WORKS":
        bd = p["probe2_backdoor"]
        out["combined"].append(
            "backdoor works + window works = the kernel copy "
            "corroborates the window read (match_window64=%s); the "
            "window stays the primary path, the backdoor is a "
            "cross-check, never the plan."
            % ((bd or {}).get("match_window64") or "na"))
    if r.get("gsp-info") == "WORKS" and r.get("bit31-regs") != "WORKS":
        out["combined"].append(
            "gsp-info works + regs denied = addresses are obtainable "
            "from GSP even with the register window closed: discovery "
            "survives, pixel access is the remaining question.")
    if not works and not truncated:
        out["combined"].append(
            "no path works in the app vehicle -- the vehicle with "
            "the widest grants. A sysmodule result can only be "
            "narrower: Phase 1 stops on this evidence unless desk "
            "work finds a new path.")
    if truncated:
        out["combined"].append(
            "truncated log: per-path PATH lines were never emitted, "
            "so only the faulting step is verdicted; every completed "
            "step's evidence lines above the truncation still stand.")
    return out

PROBE_CAP_BYTES = 262144  # PROBE-PLAN S1: 256 KiB probe footprint floor

NEXT_ACTIONS = {
    "O1": ("Phase 1 STOPS at the grant layer unless desk work finds "
           "another declarable, grantable service surface exposing "
           "framebuffer data; any candidate gets its own probe revision "
           "and Nate's go-ahead. If none: report denial codes to Nate."),
    "O2": ("Desk-check alternate in-module address discovery from data "
           "a granted service legitimately returns (no memory scanning). "
           "If none: Phase 1 STOPS, as O1."),
    "O3": ("S5.1 RETIRED. Proceed to Phase 1 proper: top screen only, "
           "5-10 fps, GX display transfer as the capture mechanism."),
    "O4": ("S5.1 RETIRED via direct read. Proceed with the mandatory "
           "amendment: sliced direct reads; measure tearing/coherency "
           "in Phase 1; if unstable, fall back to O5's stop."),
    "O5": ("Phase 1 STOPS at the probe. Report to Nate: the sysmodule "
           "shape as designed cannot capture; any future shape is a new "
           "design under S0, approved by Nate before prototyping."),
    "O6": ("Apply ARCHITECTURE S3 cut order; revise the S4.1 budget to "
           "the measured figure. If the pool cannot grant the 256 KiB "
           "probe floor, Phase 1 STOPS on S5.3 grounds regardless of "
           "the S5.1 result."),
    "O7": ("Phase 1 STOPS. Report capture and network findings "
           "separately (capture result vs network NO) to Nate."),
    "O8": ("Remove the module (DESIGN S0.5), verify stock boot. The "
           "last try= line names the offending attempt, reclassified "
           "denied-by-behaviour; a revised probe SKIPPING that attempt "
           "may be proposed to Nate -- never re-run it unchanged."),
    "O9": ("Not a stop: proceed on the O3/O4 branch matched, with the "
           "amendment that the module re-discovers framebuffer "
           "addresses on detected transitions and logs each change."),
}
DSP_NEXT_ACTIONS = {
    "C1-FAIL": ("C1 fails: audio is not feasible for this sysmodule "
                "shape under S0. Phase 4 closes with that verdict. "
                "No escalation."),
    "C1-PASS-CANDIDATE": ("C1 passes: Phase 4 becomes a normal design "
                          "task, still gated by C2-C5 (budget funding, "
                          "audio-sheds-first ladder, protocol revision "
                          "is Nate's decision)."),
    "C1-COUNTER-ONLY": ("Inconclusive leaning negative: re-examine "
                        "against the run's sound setup first. If sound "
                        "was verifiably playing, C1 fails in its simple "
                        "form; a dsp::DSP-grant variant probe needs "
                        "Nate's explicit C2 decision."),
    "C1-UNPROVEN-STATIC": ("C1 fails in its simple form (mapped area is "
                           "not being written by a running DSP). No "
                           "further step without Nate's C2 decision."),
}


def rung_name(top_fps, quality):
    hit = LADDER.get((top_fps, quality))
    return hit[0] if hit else "R?(fps=%d,q=%d)" % (top_fps, quality)


def pct(values, p):
    """Nearest-rank percentile; values must be non-empty."""
    s = sorted(values)
    k = max(1, int(round(p / 100.0 * len(s))))
    return s[min(k, len(s)) - 1]


def parse(text):
    out = {
        "boot": None, "config": None, "config_warns": [], "mem": None,
        "services": [], "fb": [], "fb_reads": [], "selftests": [],
        "net_events": [], "discovery_answers": [], "ladder": [], "stats": [], "health": [],
        "unparsed_3dscap": [], "total_lines": 0,
        "probe_verdict": None, "fb_sanity": None, "querymem": [],
        "gx_transfers": [], "liveness": [], "direct_read": None,
        "mempool": None, "fb_rechecks": [], "probe_tries": [],
        "probe_events": [], "dsp_verdict": None, "dsp_queries": [],
        "dsp_reads": [], "dsp_summaries": [],
        "paths": [], "probe2_tries": [], "probe2_fingerprint": None,
        "probe2_backdoor": None,
        "capture_events": [], "sleep_events": [], "core_events": [],
        "launch_samples": [], "launch_limits": [], "config2": None, "hb_count": 0, "hb_last": [], "srv_notifications": [],
        "last_line": None,
    }
    prev_ok = prev_drop = 0
    for lineno, raw in enumerate(text.splitlines(), 1):
        out["total_lines"] += 1
        line = raw.strip()
        if "3DSCAP" not in line:             continue
        out["last_line"] = {"line": lineno, "text": line}
        m = RE_HB.search(line)
        if m:
            kv = dict(re.findall(r"(\w+)=(\S+)", m.group(1)))
            out["hb_count"] += 1
            out["hb_last"] = (out["hb_last"] + [{"line": lineno, "kv": kv}])[-2:]
            continue
        if "3DSCAP QUIET " in line:
            limit = re.search(r"QUIET begin .*?app_limit=(\d+)", line)
            if limit:
                out["launch_limits"].append(int(limit.group(1)))
            sample = re.search(r"QUIET end .*?app_used=(\d+)", line)
            if sample:
                out["launch_samples"].append(int(sample.group(1)))
            continue
        m = RE_CONFIG2.search(line)
        if m:
            out["config2"] = dict(re.findall(r"(\w+)=(\S+)", m.group(1)))
            continue
        m = RE_SRV.search(line)
        if m:
            out["srv_notifications"].append({"id": m.group(1), "line": lineno})
            continue
        m = RE_BOOT.search(line)
        if m:
            out["boot"] = {"build": m.group(1), "proto": m.group(2),
                            "log": m.group(3), "line": lineno}
            continue
        m = RE_CONFIG.search(line)
        if m:
            out["config"] = {"source": m.group(1), "port": int(m.group(2)),
                              "fps_cap": int(m.group(3)),
                              "quality": int(m.group(4)),
                              "screens": m.group(5),
                              "discovery": m.group(6), "line": lineno}
            continue
        m = RE_WARN.search(line)
        if m:
            out["config_warns"].append(
                {"line_no": int(m.group(1)), "key": m.group(2),
                 "reason": m.group(3), "at_line": lineno})
            continue
        m = RE_MEM.search(line)
        if m:
            out["mem"] = {"requested": int(m.group(1)),
                          "allocated": int(m.group(2)),
                          "result": m.group(3), "failed_row": m.group(4)}
            continue
        m = RE_SVC.search(line)
        if m:
            out["services"].append({"name": m.group(1),
                                     "result": m.group(2),
                                     "code": m.group(3)})
            continue
        m = RE_FBREAD.search(line)
        if m:
            out["fb_reads"].append({"method": m.group(1),
                                     "screen": m.group(2) or "top",
                                     "result": m.group(3),
                                     "checksum": m.group(4),
                                     "nonzero_bytes": int(m.group(5))})
            continue
        m = RE_FB.search(line)
        if m:
            out["fb"].append({"top": m.group(1), "bottom": m.group(2),
                               "result": m.group(3),
                               "reason": m.group(4) or "",
                               "code": m.group(5)})
            continue
        m = RE_PROBE_VERDICT.search(line)
        if m:
            out["probe_verdict"] = {"fb_access": m.group(1),
                                     "mem_ok": m.group(2),
                                     "soc_ms": int(m.group(3)),
                                     "outcome": "O" + m.group(4),
                                     "line": lineno}
            continue
        m = RE_FB_SANITY.search(line)
        if m:
            out["fb_sanity"] = {"checks": m.group(1),
                                 "result": m.group(2),
                                 "failed": m.group(3), "line": lineno}
            continue
        m = RE_QUERYMEM.search(line)
        if m:
            out["querymem"].append({"phys": m.group(1),
                                     "screen": m.group(2),
                                     "mapped": m.group(3),
                                     "readable": m.group(4),
                                     "result": m.group(5),
                                     "line": lineno})
            continue
        m = RE_GX.search(line)
        if m:
            if m.group(3):
                out["gx_transfers"].append(
                    {"src": m.group(1), "bytes": int(m.group(2)),
                     "result": m.group(3), "code": m.group(4),
                     "line": lineno})
            else:
                out["probe_tries"].append(
                    {"line": lineno, "try": "gx-transfer", "text": line})
            continue
        m = RE_LIVENESS.search(line)
        if m:
            out["liveness"].append({"result": m.group(1),
                                     "checksum1": m.group(2),
                                     "checksum2": m.group(3),
                                     "source": m.group(4) or "initial",
                                     "line": lineno})
            continue
        m = RE_DIRECT.search(line)
        if m:
            out["direct_read"] = {"result": m.group(1),
                                   "reason": m.group(2) or "",
                                   "checksum": m.group(3),
                                   "match_gx64": m.group(4) or "",
                                   "line": lineno}
            continue
        m = RE_MEMPOOL.search(line)
        if m:
            out["mempool"] = {"max_contiguous": int(m.group(1)),
                              "total_held": int(m.group(2)),
                              "ceiling_reached": m.group(3),
                              "line": lineno}
            continue
        m = RE_FB_RECHECK.search(line)
        if m:
            out["fb_rechecks"].append({"t": int(m.group(1)),
                                        "top": m.group(2),
                                        "changed": m.group(3),
                                        "line": lineno})
            continue
        m = RE_DSP_VERDICT.search(line)
        if m:
            out["dsp_verdict"] = {"tap": m.group(1),
                                   "branch": m.group(2),
                                   "reason": m.group(3), "line": lineno}
            continue
        m = RE_DSP_QUERY.search(line)
        if m:
            out["dsp_queries"].append(
                {"area": int(m.group(1)), "phys": m.group(2),
                 "mapped": m.group(3), "readable": m.group(4),
                 "result": m.group(5), "code": m.group(6),
                 "line": lineno})
            continue
        m = RE_DSP_READ.search(line)
        if m:
            out["dsp_reads"].append(
                {"area": int(m.group(1)), "set": int(m.group(2)),
                 "phys": m.group(3), "frame_counter": int(m.group(4)),
                 "checksum": m.group(5),
                 "nonzero_bytes": int(m.group(6)),
                 "tick_ms": int(m.group(7)), "line": lineno})
            continue
        m = RE_DSP_SUMMARY.search(line)
        if m:
            out["dsp_summaries"].append(
                {"area": int(m.group(1)),
                 "counter_delta_50ms": int(m.group(2)),
                 "counter_delta_60s": int(m.group(3)),
                 "counter_rate_milli_per_sec": int(m.group(4)),
                 "parity_ok": m.group(5),
                 "samples_changed": m.group(6),
                 "samples_nonzero": m.group(7), "line": lineno})
            continue
        m = RE_SELFTEST.search(line)
        if m:
            out["selftests"].append({"result": m.group(1),
                                      "reason": m.group(2) or "",
                                      "line": lineno})
            continue
        m = RE_LADDER.search(line)
        if m:
            out["ladder"].append({"from": m.group(1),
                                   "to": m.group(2),
                                   "reason": m.group(3),
                                   "class": m.group(4), "line": lineno})
            continue
        m = RE_STATS.search(line)
        if m:
            window_s = int(m.group(1)); busy_ms = int(m.group(2))
            util_pct = int(m.group(3)); enc = int(m.group(4))
            ok = int(m.group(5)); drop = int(m.group(6))
            fps = int(m.group(7)); q = int(m.group(8)); scr = m.group(9)
            derived = busy_ms / (window_s * 1000.0)
            explicit_m = RE_CPUFRAC_EXPLICIT.search(line)
            if explicit_m:
                cpu_frac, cpu_src = float(explicit_m.group(1)), "explicit"
            else:
                cpu_frac, cpu_src = derived, "derived:busy_ms/window"
            label = re.search(r"\brung_label=([RM]\d+(?:-full|')?)", line)
            read = re.search(r"\bread_us_avg=(\d+)", line)
            out["stats"].append({
                "index": len(out["stats"]) + 1, "line": lineno,
                "window_s": window_s, "busy_ms": busy_ms,
                "util_pct": util_pct, "cpu_frac": cpu_frac,
                "cpu_frac_source": cpu_src,
                "util_mismatch": abs(util_pct / 100.0 - derived) > 0.01,
                "enc_ms_avg": enc,
                "frames_ok_total": ok, "frames_dropped_total": drop,
                "frames_ok_delta": ok - prev_ok,
                "frames_dropped_delta": drop - prev_drop,
                "rung": label.group(1) if label else rung_name(fps, q),
                "read_us_avg": int(read.group(1)) if read else None,
                "top_fps": fps, "quality": q,
                "screens": scr,
                "peak1s": (int(RE_PEAK1S.search(line).group(1)) / 100.0
                           if RE_PEAK1S.search(line) else None),
                "fb_frames": (int(RE_STATS_FB.search(line).group(1))
                              if RE_STATS_FB.search(line) else None),
                "pattern_frames": (int(RE_STATS_FB.search(line).group(2))
                                   if RE_STATS_FB.search(line) else None),
                "fb_flips_mid": (int(RE_STATS_FLIPS.search(line).group(1))
                                 if RE_STATS_FLIPS.search(line) else None),
            })
            prev_ok, prev_drop = ok, drop
            continue
        m = RE_HEALTH.search(line)
        if m:
            out["health"].append({"worker": m.group(1),
                                  "state": m.group(2),
                                  "action": m.group(3), "line": lineno})
            continue
        m = RE_NET_DISC.search(line)
        if m:
            out["discovery_answers"].append({"src": m.group(1),
                                             "line": lineno})
            continue
        m = RE_NET.search(line)
        if m:
            rest = m.group(2) or ""
            kv = dict(re.findall(r"(\w+)=(\S+)", rest))
            out["net_events"].append({"state": m.group(1), "kv": kv,
                                       "line": lineno})
            continue
        m = RE_PATH.search(line)
        if m:
            out["paths"].append({"name": m.group(1),
                                  "result": m.group(2),
                                  "reason": m.group(3), "line": lineno})
            continue
        m = RE_PROBE2_FINGERPRINT.search(line)
        if m:
            out["probe2_fingerprint"] = {"vehicle": m.group(1),
                                           "build": m.group(2),
                                           "kernel": m.group(3),
                                           "line": lineno}
            continue
        m = RE_PROBE2_BACKDOOR.search(line)
        if m:
            out["probe2_backdoor"] = {
                "result": m.group(1), "checksum": m.group(2) or "",
                "nonzero_bytes": int(m.group(3)) if m.group(3) else 0,
                "match_window64": m.group(4) or "",
                "reason": m.group(5) or "", "line": lineno}
            continue
        m = RE_KV_EVENT.search(line)
        if m:
            kv = dict(re.findall(r"([\w:]+)=(\S+)", m.group(2)))
            key = {"CAPTURE": "capture_events", "SLEEP": "sleep_events",
                   "CORE": "core_events"}[m.group(1)]
            out[key].append({"line": lineno, "kv": kv, "text": line})
            continue
        if "3DSCAP PROBE2" in line:
            out["probe_events"].append({"line": lineno, "text": line})
            tm = RE_PROBE2_TRY.search(line)
            if tm:
                out["probe2_tries"].append(
                    {"line": lineno, "try": tm.group(1), "text": line})
            elif "POINT OF NO RETURN" in line:
                out["probe2_tries"].append(
                    {"line": lineno, "try": "backdoor-ponr",
                     "text": line})
            continue
        if "3DSCAP PROBE" in line or "3DSCAP DSP" in line:
            # Remaining probe/DSP lines (try=svc, gpu-right, fb-regs,
            # svc-init, soc-poll, DSP try/pool-check/drift, ...) are
            # evidence, not parse failures: keep them verbatim, and
            # record bare try= lines for O8 hang localisation.
            out["probe_events"].append({"line": lineno, "text": line})
            tm = RE_TRY.search(line)
            if tm:
                out["probe_tries"].append(
                    {"line": lineno, "try": tm.group(1), "text": line})
            continue
        out["unparsed_3dscap"].append({"line": lineno, "text": line})
    return out


def triage(p):
    """Map a parsed probe log onto the PROBE-PLAN S4 decision tree.

    The probe source encodes the outcome in three places, and all three
    must be read together: VERDICT outcome=O<n> is only the S5.1 base
    branch (O1-O5); O6 lives in VERDICT mem_ok=no / SELFTEST
    reason=O6-mempool-floor; O7 in VERDICT soc_ms=-1 / SELFTEST
    reason=O7-soc-never-granted; O9 only in post-verdict fb-recheck
    lines. No VERDICT and no SELFTEST at all = the log ended
    mid-sequence = O8 by definition (PROBE-PLAN S4 evidence rule).
    """
    t = {"branch": None, "base_branch": None, "overlays": [],
         "next_actions": [], "dsp_branch": None, "dsp_next_action": None,
         "last_try": None, "evidence": []}
    if p["dsp_verdict"]:
        t["dsp_branch"] = p["dsp_verdict"]["branch"]
        t["dsp_next_action"] = DSP_NEXT_ACTIONS.get(t["dsp_branch"])
    elif p["boot"] and p["boot"]["build"].endswith("+dsp1"):
        # DSP variant booted but no DSP VERDICT: the audio step died
        # mid-sequence; per AUDIO-PROBE.md S3 read as C1-FAIL evidenced
        # by where the log stops.
        t["dsp_branch"] = "C1-FAIL (inferred: DSP step truncated)"
        t["dsp_next_action"] = DSP_NEXT_ACTIONS["C1-FAIL"]
    v = p["probe_verdict"]
    final_selftest = p["selftests"][-1] if p["selftests"] else None
    reason = final_selftest["reason"] if final_selftest else ""
    if v is None and final_selftest is None:
        if not p["boot"]:
            return t
        t["branch"] = "O8"
        t["base_branch"] = "O8"
        if p["probe_tries"]:
            last = p["probe_tries"][-1]
            t["last_try"] = {"line": last["line"], "text": last["text"],
                             "try": last.get("try", "")}
            t["evidence"].append(
                "log ends mid-sequence; last try= line %d: %s"
                % (last["line"], last["text"]))
        else:
            t["evidence"].append("log ends before any verdict/selftest")
        t["next_actions"] = [NEXT_ACTIONS["O8"]]
        return t
    if v is not None:
        t["base_branch"] = v["outcome"]
        t["evidence"].append(
            "VERDICT fb_access=%s mem_ok=%s soc_ms=%d outcome=%s"
            % (v["fb_access"], v["mem_ok"], v["soc_ms"], v["outcome"]))
    # O6 overlay: mempool floor. Pool evidence = initial MEM grant plus
    # what the Step 5 measurement could still hold (probe source's own
    # floor test: requested + total_held >= 256 KiB, initial grant OK).
    mem_fail = p["mem"] and p["mem"]["result"] != "OK"
    pool_short = False
    if p["mempool"] is not None:
        base_alloc = p["mem"]["requested"] if p["mem"] else 217600
        pool_short = base_alloc + p["mempool"]["total_held"] < PROBE_CAP_BYTES
    if (v and v["mem_ok"] == "no") or reason.startswith("O6") \
            or mem_fail or pool_short:
        t["overlays"].append("O6")
        t["evidence"].append(
            "mempool floor failed (mem=%s, mempool total_held=%s)"
            % (p["mem"]["result"] if p["mem"] else "?",
               p["mempool"]["total_held"] if p["mempool"] else "?"))
    # O7 overlay: soc never granted.
    soc_pending = any(e["state"] == "WAIT_SOC"
                      and e["kv"].get("t_soc_ready") == "pending"
                      for e in p["net_events"])
    if (v and v["soc_ms"] < 0) or reason.startswith("O7") or soc_pending:
        t["overlays"].append("O7")
        t["evidence"].append("soc:U never granted (soc_ms=-1 / pending)")
    # O9 overlay: addresses moved across a transition.
    if any(r["changed"] == "yes" for r in p["fb_rechecks"]):
        t["overlays"].append("O9")
        t["evidence"].append(
            "fb-recheck changed=yes x%d" % len(p["fb_rechecks"]))
    t["branch"] = "+".join(([t["base_branch"]] if t["base_branch"] else [])
                           + [o for o in t["overlays"]
                              if o != t["base_branch"]]) or None
    for b in ([t["base_branch"]] if t["base_branch"] else []) + t["overlays"]:
        if b in NEXT_ACTIONS and NEXT_ACTIONS[b] not in t["next_actions"]:
            t["next_actions"].append(NEXT_ACTIONS[b])
    return t


def summarise(p):
    s = {"windows": len(p["stats"])}
    if p["stats"]:
        cfs = [w["cpu_frac"] for w in p["stats"]]
        encs = [w["enc_ms_avg"] for w in p["stats"]]
        peaks = [w["peak1s"] for w in p["stats"] if w["peak1s"] is not None]
        s["cpu_frac"] = {
            "mean": round(statistics.fmean(cfs), 4),
            "median": round(statistics.median(cfs), 4),
            "p95": round(pct(cfs, 95), 4), "max": round(max(cfs), 4),
            "target": CPU_FRAC_TARGET,
            "windows_over_target": sum(1 for c in cfs if c > CPU_FRAC_TARGET),
            "verdict": ("PASS" if max(cfs) <= CPU_FRAC_TARGET
                        and (not peaks or max(peaks) <= CPU_FRAC_TARGET)
                        else "FAIL"),
            "peak1s_max": round(max(peaks), 4) if peaks else None,
            "note": ("per-1-second peaks logged (peak1s_pct): the verdict "
                     "covers every governor 1 s window" if peaks else
                     "per-STATS-window (window_s as logged, 5 s in the "
                     "shipped module) -- coarser than DESIGN SS4.1's "
                     "any-1-second window; a PASS here does not prove no "
                     "single second exceeded the ceiling"),
        }
        s["enc_ms_avg"] = {
            "mean": round(statistics.fmean(encs), 2),
            "median": round(statistics.median(encs), 2),
            "p95": round(pct(encs, 95), 2), "max": max(encs),
        }
        s["frames_ok_total"] = p["stats"][-1]["frames_ok_total"]
        s["frames_dropped_total"] = p["stats"][-1]["frames_dropped_total"]
        tot = s["frames_ok_total"] + s["frames_dropped_total"]
        s["drop_pct"] = round(100.0 * s["frames_dropped_total"] / tot, 2) if tot else 0.0
        by_rung = {}
        for w in p["stats"]:
            r = by_rung.setdefault(w["rung"], {"windows": 0, "seconds": 0,
                                               "cpu_fracs": [], "encs": []})
            r["windows"] += 1
            r["seconds"] += w["window_s"]
            r["cpu_fracs"].append(w["cpu_frac"])
            r["encs"].append(w["enc_ms_avg"])
        s["by_rung"] = {
            k: {"windows": v["windows"], "seconds": v["seconds"],
                "cpu_frac_mean": round(statistics.fmean(v["cpu_fracs"]), 4),
                "cpu_frac_max": round(max(v["cpu_fracs"]), 4),
                "enc_ms_avg_mean": round(statistics.fmean(v["encs"]), 2)}
            for k, v in sorted(by_rung.items())}
    s["triage"] = triage(p)
    s["path_triage"] = path_triage(p)
    s["ladder_transitions"] = len(p["ladder"])
    s["selftest_final"] = (p["selftests"][-1] if p["selftests"] else None)
    s["health_events"] = len(p["health"])
    s["client_connects"] = sum(1 for e in p["net_events"]
                                if e["state"] == "CLIENT_CONNECTED")
    s["client_gones"] = sum(1 for e in p["net_events"]
                             if e["state"] == "CLIENT_GONE")
    return s


HB_WORDS = {
    "cap": ("capture timer", {"pace": "pacing frames", "dispatch": "handing a frame to the encoder",
                              "noclient": "idle (no viewer connected)", "paused": "paused (lid shut)",
                              "quiet": "idle on purpose (an app is starting: launch hold-off)",
                              "idle": "stopped"}),
    "enc": ("encoder", {"wait": "waiting for the next frame", "open": "starting a frame",
                        "read": "READING THE SCREEN", "jpeg": "compressing", "finish": "finishing a frame",
                        "queue": "queueing a frame to send", "exit": "stopped"}),
    "net": ("network", {"socinit": "waiting for Wi-Fi", "probe": "answering discovery",
                        "accept": "waiting for a viewer", "recv": "checking the viewer",
                        "send": "SENDING a frame", "idle": "idle between frames",
                        "shutdown": "shutting down", "exit": "stopped"}),
    "srv": ("stop-watcher", {"wait": "waiting for a stop request", "got": "handling a notification"}),
}


def heartbeat_summary(p):
    """Plain read of the last HB lines: where each thread was."""
    last = p.get("hb_last") or []
    if not last:
        return []
    kv = last[-1]["kv"]
    out = ["Heartbeat: %d line(s); the last one was %.1f s after start-up%s."
           % (p["hb_count"], int(kv.get("t", "0")) / 1000.0,
              " and is the last line in the log" if p.get("last_line")
              and p["last_line"]["line"] == last[-1]["line"] else "")]
    prev = last[0]["kv"] if len(last) > 1 else None
    for key, (name, words) in HB_WORDS.items():
        v = kv.get(key)
        if not v or "/" not in v:
            continue
        stage, count = v.split("/", 1)
        moving = ""
        if prev and prev.get(key, "").split("/")[-1] == count:
            moving = " (not moving since the line before)"
        out.append("  %s: %s%s." % (name.capitalize(), words.get(stage, stage), moving))
    out.append("  Viewer connected: %s. If the 3DS froze, it froze within "
               "about a quarter of a second after this." %
               ("yes" if kv.get("client") == "1" else "no"))
    return out


def plain_summary(p, s):
    """A short plain-English read of a parsed capture.log, for the
    Witness 3DS Capture screen (one sentence per line, no jargon).
    Same data as print_report; nothing here is new measurement."""
    out = []
    b = p["boot"]
    if b:
        out.append("The capture module started (build %s)." % b["build"])
    else:
        out.append("No start-up line was found, so this may be a partial "
                   "log (the 3DS may have been switched off mid-run).")
    c = p["config"]
    if c:
        out.append("It was set to send %s screen(s) from the '%s' source, "
                   "up to %d frames a second, on port %d."
                   % (c["screens"], c["source"], c["fps_cap"], c["port"]))
    for w in p["config_warns"]:
        out.append("Config problem on line %d: the setting '%s' was "
                   "ignored (%s)." % (w["line_no"], w["key"], w["reason"]))
    if p["mem"]:
        out.append("Memory for the module: %s."
                   % ("fine" if p["mem"]["result"] == "OK"
                      else "PROBLEM (%s)" % p["mem"]["result"]))
    bad = [v for v in p["services"] if v["result"] != "GRANTED"]
    if bad:
        out.append("The 3DS refused these services: %s."
                   % ", ".join(v["name"] for v in bad))
    st = s["selftest_final"]
    if st:
        word = {"PASS": "passed", "DEGRADED": "passed with warnings",
                "INERT": "could not run"}.get(st["result"],
                                             st["result"].lower())
        out.append("The module's own start-up check %s%s."
                   % (word, " (%s)" % st["reason"] if st["reason"] else ""))
    if any(e["state"] == "DEGRADED" and e["kv"].get("reason") == "listener-lost"
           and e["kv"].get("errno") == "12" for e in p["net_events"]):
        out.append("The 3DS ran out of memory accepting a viewer connection. "
                   "Discovery can still work. Use a module and config with "
                   "a 256 KiB socket buffer.")
    limits = p.get("launch_limits", [])
    if limits:
        out.append("Application memory limits at launch, oldest first (MiB): "
                   + ", ".join("%.1f" % (n / 1048576) for n in limits[-8:]))
    samples = p.get("launch_samples", [])
    if samples:
        out.append("Application memory in use after each launch pause, oldest first "
                   "(MiB): " + ", ".join("%.1f" % (n / 1048576) for n in samples[-8:]))
    c2 = p.get("config2")
    if c2:
        defaults = {"fb_gpu_guard": "off", "encode_prio": "normal",
                    "jpeg_fast": "off", "fb_burst": "off",
                    "cpu_budget_pct": "25", "heartbeat": "on",
                    "poll_relax": "off", "worker_core": "-2",
                    "bottom_floor_fps": "0"}
        changed = ["%s=%s" % (k, v) for k, v in c2.items()
                   if k in defaults and defaults[k] != v]
        out.append("Extra test settings: %s." % (", ".join(changed)
                   if changed else "none (all at their defaults)"))
    changes = [ev["kv"] for ev in p["capture_events"]
               if ev["text"].startswith("3DSCAP CAPTURE change")]
    if changes:
        last = changes[-1]
        out.append("The screen layout changed %d time(s) while capturing "
                   "(last: %s screen, %s, format %s, stride %s)."
                   % (len(changes), last.get("screen", "?"),
                      last.get("kind", "?"), last.get("fmt", "?"),
                      last.get("stride", "?")))
    for ev in p["capture_events"]:
        kv = ev["kv"]
        if kv.get("state") == "LIVE":
            out.append("Real %s screen capture went live." % kv.get("screen", ""))
        elif kv.get("state") == "FALLBACK":
            out.append("The %s screen fell back to the test pattern (%s)."
                       % (kv.get("screen", ""), kv.get("reason", "unknown")))
    sl = len(p["sleep_events"])
    if sl:
        out.append("Sleep/lid events seen: %d." % sl)
    out.append("The 3DS was connected to %d time(s) and dropped %d time(s)."
               % (s["client_connects"], s["client_gones"]))
    if p["stats"]:
        cf = s["cpu_frac"]
        budget = (c2 or {}).get("cpu_budget_pct", "25")
        if not re.fullmatch(r"[1-8]\d", budget):
            budget = "25"
        peak = cf["max"] * 100
        out.append("Capture and JPEG work averaged %.1f%% of one CPU core "
                   "across %d windows. The busiest window was %.1f%%, %s "
                   "the %s%% budget setting."
                   % (cf["mean"] * 100, len(p["stats"]), peak,
                      "over" if peak > int(budget) else "within", budget))
        last = p["stats"][-1]
        if last["read_us_avg"] is not None:
            out.append("Last window averaged %.1f ms reading and converting "
                       "each screen, included in %d ms total per frame."
                       % (last["read_us_avg"] / 1000, last["enc_ms_avg"]))
        out.append("Frames sent: %d. Frames dropped on the 3DS: %d (%.1f%%)."
                   % (s["frames_ok_total"], s["frames_dropped_total"],
                      s["drop_pct"]))
    else:
        out.append("There were no streaming statistics: no viewer stayed "
                   "connected long enough for a measurement.")
    n = s["ladder_transitions"]
    if n:
        out.append("The quality governor changed quality %d time(s) to "
                   "keep the game smooth." % n)
    if s["health_events"]:
        out.append("WARNING: %d worker(s) got stuck and had to be "
                   "restarted." % s["health_events"])
    for n in p.get("srv_notifications", []):
        out.append("The system sent the module notification %s%s."
                   % (n["id"], " (a request to stop)" if n["id"].lower()
                      in ("0x100",) else ""))
    out.extend(heartbeat_summary(p))
    tr = s.get("triage") or {}
    if tr.get("branch"):
        out.append("This is a probe log; its diagnosis code is %s."
                   % tr["branch"])
        for a in tr.get("next_actions", []):
            out.append("Next step: %s" % a)
    return out


def print_report(p, s):
    print("=== 3DSCAP capture.log summary ===")
    print("lines: %d total, %d STATS windows, %d unparsed 3DSCAP lines"
          % (p["total_lines"], len(p["stats"]), len(p["unparsed_3dscap"])))
    if p["boot"]:
        print("boot: build=%s proto=%s log=%s"
              % (p["boot"]["build"], p["boot"]["proto"], p["boot"]["log"]))
    if p["config"]:
        c = p["config"]
        print("config: source=%s port=%d fps_cap=%d quality=%d screens=%s "
              "discovery=%s" % (c["source"], c["port"], c["fps_cap"],
                                c["quality"], c["screens"], c["discovery"]))
    for w in p["config_warns"]:
        print("  config warn: line=%d key=%s reason=%s"
              % (w["line_no"], w["key"], w["reason"]))
    if p["mem"]:
        print("mem: requested=%d allocated=%d result=%s failed_row=%s"
              % (p["mem"]["requested"], p["mem"]["allocated"],
                 p["mem"]["result"], p["mem"]["failed_row"]))
    for svc in p["services"]:
        print("svc: %s %s %s" % (svc["name"], svc["result"], svc["code"]))
    for f in p["fb"]:
        print("fb: top=%s bottom=%s result=%s%s code=%s"
              % (f["top"], f["bottom"], f["result"],
                 " reason=" + f["reason"] if f.get("reason") else "",
                 f["code"]))
    for f in p["fb_reads"]:
        print("fb read: method=%s screen=%s result=%s checksum=%s nonzero=%d"
              % (f["method"], f["screen"], f["result"], f["checksum"],
                 f["nonzero_bytes"]))
    if s["selftest_final"]:
        print("selftest (final): %s%s" % (
            s["selftest_final"]["result"],
            " reason=" + s["selftest_final"]["reason"]
            if s["selftest_final"]["reason"] else ""))
    if p["fb_sanity"]:
        print("fb-sanity: %s failed=%s" % (p["fb_sanity"]["result"],
                                           p["fb_sanity"]["failed"]))
    for q in p["querymem"]:
        print("querymem: %s phys=%s mapped=%s readable=%s result=%s"
              % (q["screen"], q["phys"], q["mapped"], q["readable"],
                 q["result"]))
    for g in p["gx_transfers"]:
        print("gx-transfer: src=%s result=%s code=%s"
              % (g["src"], g["result"], g["code"]))
    for lv in p["liveness"]:
        print("liveness: %s (%s) checksum1=%s checksum2=%s"
              % (lv["result"], lv["source"], lv["checksum1"],
                 lv["checksum2"]))
    if p["direct_read"]:
        d = p["direct_read"]
        print("direct-read: %s%s checksum=%s"
              % (d["result"],
                 " reason=" + d["reason"] if d["reason"] else "",
                 d["checksum"]))
    if p["mempool"]:
        print("mempool: max_contiguous=%d total_held=%d ceiling=%s"
              % (p["mempool"]["max_contiguous"], p["mempool"]["total_held"],
                 p["mempool"]["ceiling_reached"]))
    if p["probe_verdict"]:
        v = p["probe_verdict"]
        print("probe verdict: fb_access=%s mem_ok=%s soc_ms=%d outcome=%s"
              % (v["fb_access"], v["mem_ok"], v["soc_ms"], v["outcome"]))
    for r in p["fb_rechecks"]:
        print("fb-recheck: t=%d top=%s changed=%s"
              % (r["t"], r["top"], r["changed"]))
    if p["dsp_verdict"]:
        dv = p["dsp_verdict"]
        print("dsp verdict: tap=%s branch=%s reason=%s"
              % (dv["tap"], dv["branch"], dv["reason"]))
    tr = s.get("triage") or {}
    if tr.get("branch") or tr.get("dsp_branch"):
        print()
        print("--- probe triage (PROBE-PLAN S4 decision tree) ---")
        if tr.get("branch"):
            print("branch: %s" % tr["branch"])
        for ev in tr.get("evidence", []):
            print("  evidence: %s" % ev)
        if tr.get("last_try"):
            print("  last try (line %d): %s"
                  % (tr["last_try"]["line"], tr["last_try"]["text"]))
        for a in tr.get("next_actions", []):
            print("  next: %s" % a)
        if tr.get("dsp_branch"):
            print("dsp branch: %s" % tr["dsp_branch"])
            if tr.get("dsp_next_action"):
                print("  dsp next: %s" % tr["dsp_next_action"])
    pt = s.get("path_triage") or {}
    if p["paths"] or pt.get("truncated"):
        print()
        print("--- probe-2 per-path triage ---")
        if pt.get("truncated"):
            print("TRUNCATED LOG -- no PATH lines, no PROBE VERDICT")
            if pt.get("last_try"):
                print("  last try (line %d): %s"
                      % (pt["last_try"]["line"], pt["last_try"]["text"]))
        for name in PATH_ORDER:
            e = pt.get("paths", {}).get(name)
            if e:
                print("path %-14s %-12s reason=%s"
                      % (name, e["result"], e["reason"]))
                if e.get("proves"):
                    print("  proves: %s" % e["proves"])
                if e.get("next"):
                    print("  next: %s" % e["next"])
        for c in pt.get("combined", []):
            print("combined: %s" % c)
    print("net: %d client connects, %d client-gones, %d net events total"
          % (s["client_connects"], s["client_gones"], len(p["net_events"])))
    for key, label in (("capture_events", "CAPTURE"), ("sleep_events", "SLEEP"),
                       ("core_events", "CORE")):
        if p[key]:
            print("%s events: %d" % (label, len(p[key])))
            for e in p[key][:12]:
                print("  line %d: %s" % (e["line"], e["text"].split("3DSCAP ", 1)[-1]))
    if p["health"]:
        print("HEALTH EVENTS (wedged workers): %d" % len(p["health"]))
        for h in p["health"]:
            print("  line %d: worker=%s state=%s action=%s"
                  % (h["line"], h["worker"], h["state"], h["action"]))
    print()
    print("--- rung history (LADDER transitions, in order) ---")
    if p["ladder"]:
        for ev in p["ladder"]:
            print("  line %-5d %s -> %s reason=%s class=%s"
                  % (ev["line"], ev["from"], ev["to"], ev["reason"],
                     ev["class"]))
    else:
        print("  (none logged -- rung never changed after session start)")
    print()
    print("--- per-window telemetry (from STATS lines) ---")
    print("  %-3s %-6s %-9s %-9s %-6s %-8s %-8s %s"
          % ("#", "rung", "cpu_frac", "src", "enc_ms", "ok(+)", "drop(+)",
             "over?"))
    for w in p["stats"]:
        print("  %-3d %-6s %-9.4f %-9s %-6d %-8d %-8d %s%s"
              % (w["index"], w["rung"], w["cpu_frac"],
                 "explicit" if w["cpu_frac_source"] == "explicit" else "derived",
                 w["enc_ms_avg"], w["frames_ok_delta"],
                 w["frames_dropped_delta"],
                 "OVER 0.25" if w["cpu_frac"] > CPU_FRAC_TARGET else "",
                 " UTIL-MISMATCH" if w["util_mismatch"] else ""))
    if p["stats"]:
        cf = s["cpu_frac"]
        print()
        print("--- summary ---")
        print("cpu_frac: mean=%.4f median=%.4f p95=%.4f max=%.4f "
              "target<=%.2f windows_over=%d -> %s"
              % (cf["mean"], cf["median"], cf["p95"], cf["max"],
                 cf["target"], cf["windows_over_target"], cf["verdict"]))
        if cf["peak1s_max"] is not None:
            print("  peak trailing-1s cpu_frac: %.4f" % cf["peak1s_max"])
        print("  note: %s" % cf["note"])
        e = s["enc_ms_avg"]
        print("enc_ms_avg: mean=%.2f median=%.2f p95=%.2f max=%d"
              % (e["mean"], e["median"], e["p95"], e["max"]))
        print("frames: ok_total=%d dropped_total=%d drop_pct=%.2f"
              % (s["frames_ok_total"], s["frames_dropped_total"],
                 s["drop_pct"]))
        print("time by rung (from STATS windows):")
        for rung, v in s["by_rung"].items():
            print("  %s: %d windows, %d s, cpu_frac mean=%.4f max=%.4f, "
                  "enc_ms_avg mean=%.2f"
                  % (rung, v["windows"], v["seconds"], v["cpu_frac_mean"],
                     v["cpu_frac_max"], v["enc_ms_avg_mean"]))
    for u in p["unparsed_3dscap"]:
        print("unparsed (line %d): %s" % (u["line"], u["text"]))


SELFTEST_LOG = """\
3DSCAP BOOT build=stream-1 proto=WCF2 log=on
3DSCAP CONFIG source=sd port=39733 fps_cap=30 quality=75 screens=both discovery=on
3DSCAP MEM requested=1380896 allocated=1380896 result=OK failed_row=none
3DSCAP SVC name=srv: result=GRANTED code=0x00000000
3DSCAP SVC name=fs:USER result=GRANTED code=0x00000000
3DSCAP FB top phys=0x00000000 bottom phys=0x00000000 result=SYNTHETIC code=0x00000000
3DSCAP FB read method=synthetic result=OK checksum=0x00000000000000AB nonzero_bytes=1
3DSCAP SVC name=soc:U result=GRANTED code=0x00000000
3DSCAP NET state=WAIT_SOC t_soc_ready=1200
3DSCAP NET state=LISTENING port=39733 discovery_port=39734 discovery=on
3DSCAP SELFTEST result=DEGRADED reason=synthetic-capture
3DSCAP NET discovery probe answered src=192.168.1.50
3DSCAP NET state=CLIENT_CONNECTED client=192.168.1.50
3DSCAP STATS window_s=5 busy_ms=500 util_pct=10 enc_ms_avg=12 frames_ok=100 frames_dropped=2 rung=20/70/both
3DSCAP LADDER from=R2 to=R1 reason=recovery class=soft
3DSCAP STATS window_s=5 busy_ms=1000 util_pct=20 enc_ms_avg=15 frames_ok=250 frames_dropped=3 rung=30/70/both
3DSCAP STATS window_s=5 busy_ms=1500 util_pct=30 enc_ms_avg=18 frames_ok=400 frames_dropped=9 rung=30/80/both
3DSCAP NET state=CLIENT_GONE reason=closed
"""


PROBE_O1_LOG = """\
3DSCAP BOOT build=probe-1 proto=WCF2 log=on
3DSCAP CONFIG source=defaults port=39733 fps_cap=30 quality=75 screens=top discovery=on
3DSCAP MEM requested=217600 allocated=217600 result=OK failed_row=none
3DSCAP PROBE try=svc name=gsp::Gpu
3DSCAP SVC name=gsp::Gpu result=DENIED code=0xd8e007f4
3DSCAP PROBE try=fb-addr method=readhwregs
3DSCAP FB top phys=0x00000000 bottom phys=0x00000000 result=SKIPPED reason=no-session code=0xd8e007f4
3DSCAP PROBE mempool max_contiguous=65536 total_held=1572864 ceiling_reached=yes
3DSCAP NET state=WAIT_SOC t_soc_ready=35 t_iface_up=pending
3DSCAP PROBE VERDICT fb_access=none mem_ok=yes soc_ms=35 outcome=O1
3DSCAP SELFTEST result=INERT reason=O1
"""

PROBE_O3_O9_LOG = """\
3DSCAP BOOT build=probe-1 proto=WCF2 log=on
3DSCAP MEM requested=217600 allocated=217600 result=OK failed_row=none
3DSCAP SVC name=gsp::Gpu result=GRANTED code=0x00000000
3DSCAP FB top phys=0x18200000 bottom phys=0x18400000 result=ADDR_OK code=0x00000000
3DSCAP PROBE fb-sanity checks=nonzero,align,range,stable,coherent result=PASS failed=none
3DSCAP PROBE try=querymem phys=0x18200000 screen=top mapped=no readable=no result=OK
3DSCAP PROBE try=gx-transfer src=0x18200000 bytes=192000
3DSCAP PROBE try=gx-transfer src=0x18200000 bytes=192000 result=OK code=0x00000000
3DSCAP FB read method=gx-transfer result=OK checksum=0x1a2b3c4d5e6f7788 nonzero_bytes=185432
3DSCAP PROBE liveness result=CHANGED checksum1=0x1a2b3c4d5e6f7788 checksum2=0x9c8d7e6f5a4b3322
3DSCAP PROBE try=direct-read result=SKIPPED reason=querymem-negative checksum=0x0000000000000000
3DSCAP PROBE mempool max_contiguous=65536 total_held=1572864 ceiling_reached=yes
3DSCAP NET state=WAIT_SOC t_soc_ready=35 t_iface_up=pending
3DSCAP PROBE VERDICT fb_access=gx-transfer mem_ok=yes soc_ms=35 outcome=O3
3DSCAP SELFTEST result=PASS reason=O3
3DSCAP PROBE fb-recheck t=42310 top phys=0x18300000 changed=yes
"""

PROBE_O8_LOG = """\
3DSCAP BOOT build=probe-1 proto=WCF2 log=on
3DSCAP MEM requested=217600 allocated=217600 result=OK failed_row=none
3DSCAP SVC name=gsp::Gpu result=GRANTED code=0x00000000
3DSCAP PROBE try=gx-transfer src=0x18200000 bytes=192000
"""

PROBE_DSP_LOG = """\
3DSCAP BOOT build=probe-1+dsp1 proto=WCF2 log=on
3DSCAP PROBE VERDICT fb_access=gx-transfer mem_ok=yes soc_ms=35 outcome=O3
3DSCAP SELFTEST result=PASS reason=O3
3DSCAP DSP VERDICT tap=READABLE branch=C1-PASS-CANDIDATE reason=counter-advancing+samples-live
"""


PROBE2_ALLWORK_LOG = """\
3DSCAP BOOT build=probe-2 proto=WCF2 log=on vehicle=app-3dsx
3DSCAP PROBE2 try=backdoor step=V9
3DSCAP PROBE2 backdoor result=OK checksum=0x1a2b3c4d5e6f7788 nonzero_bytes=61 match_window64=yes
3DSCAP PATH name=bit31-regs result=WORKS reason=window-read-sane
3DSCAP PATH name=bit31-pixels result=WORKS reason=full-frame-nonzero
3DSCAP PATH name=static-window result=DENIED reason=full-frame-all-zero
3DSCAP PATH name=gsp-info result=WORKS reason=import-capture-ok
3DSCAP PATH name=gx-transfer result=WORKS reason=transfer-nonzero
3DSCAP PATH name=backdoor result=WORKS reason=kernel-copy-nonzero
3DSCAP DSP VERDICT tap=READABLE branch=C1-PASS-CANDIDATE reason=counter-advancing+samples-live
3DSCAP PROBE VERDICT fb_access=gx-transfer mem_ok=yes soc_ms=35 outcome=O3
3DSCAP SELFTEST result=PASS reason=O3
"""

PROBE2_TRUNC_LOG = """\
3DSCAP BOOT build=probe-2 proto=WCF2 log=on vehicle=app-3dsx
3DSCAP MEM requested=217600 allocated=217600 result=OK failed_row=none
3DSCAP DSP VERDICT tap=DENIED branch=C1-FAIL reason=no-area-mapped-readable
3DSCAP PROBE2 try=backdoor step=V9
3DSCAP PROBE2 POINT OF NO RETURN step=V9 method=svcCustomBackdoor svc=0x80
"""


def selftest():
    p = parse(SELFTEST_LOG)
    s = summarise(p)
    p_o1 = parse(PROBE_O1_LOG)
    t_o1 = triage(p_o1)
    p_o3 = parse(PROBE_O3_O9_LOG)
    t_o3 = triage(p_o3)
    o3_only = PROBE_O3_O9_LOG.split("3DSCAP PROBE fb-recheck")[0]
    p_o6 = parse(o3_only.replace(
        "total_held=1572864", "total_held=0").replace(
        "mem_ok=yes", "mem_ok=no").replace(
        "result=PASS reason=O3", "result=INERT reason=O6-mempool-floor"))
    t_o6 = triage(p_o6)
    p_o7 = parse(o3_only.replace(
        "t_soc_ready=35", "t_soc_ready=pending").replace(
        "soc_ms=35", "soc_ms=-1").replace(
        "result=PASS reason=O3", "result=DEGRADED reason=O7-soc-never-granted"))
    t_o7 = triage(p_o7)
    t_o8 = triage(parse(PROBE_O8_LOG))
    t_dsp = triage(parse(PROBE_DSP_LOG))
    p_p2 = parse(PROBE2_ALLWORK_LOG)
    pt_p2 = path_triage(p_p2)
    pt_tr = path_triage(parse(PROBE2_TRUNC_LOG))
    checks = [
        ("boot build", p["boot"] and p["boot"]["build"] == "stream-1"),
        ("config screens", p["config"] and p["config"]["screens"] == "both"),
        ("mem ok", p["mem"] and p["mem"]["result"] == "OK"),
        ("3 svc lines", len(p["services"]) == 3),
        ("selftest final DEGRADED",
         s["selftest_final"] and s["selftest_final"]["result"] == "DEGRADED"),
        ("3 stats windows", len(p["stats"]) == 3),
        ("cpu_frac w1 = 0.10", abs(p["stats"][0]["cpu_frac"] - 0.10) < 1e-9),
        ("cpu_frac w3 = 0.30", abs(p["stats"][2]["cpu_frac"] - 0.30) < 1e-9),
        ("listener ENOMEM explained", (lambda q: any(
            "256 KiB socket buffer" in line for line in plain_summary(q, summarise(q))
        ))(parse("3DSCAP NET state=DEGRADED reason=listener-lost errno=12"))),
        ("motion timing and launch memory", (lambda q:
            q["launch_limits"] == [130023424] and q["launch_samples"] == [67108864]
            and q["ladder"][0]["to"] == "M1" and
            q["stats"][0]["read_us_avg"] == 4567 and q["stats"][0]["rung"] == "M1"
        )(parse("3DSCAP QUIET begin t=0 why=app-start app_used=6553600 ms=12000 app_limit=130023424\n"
                "3DSCAP QUIET end t=12000 app_used=67108864\n"
                "3DSCAP LADDER from=M0 to=M1 reason=cpu-soft class=soft\n"
                "3DSCAP STATS window_s=5 busy_ms=1500 util_pct=30 enc_ms_avg=12 "
                "frames_ok=100 frames_dropped=0 rung=25/62/both rung_label=M1 read_us_avg=4567"))),
        ("rung map w1 R2", p["stats"][0]["rung"] == "R2"),
        ("rung map w2 R1", p["stats"][1]["rung"] == "R1"),
        ("rung map w3 R0", p["stats"][2]["rung"] == "R0"),
        ("frames delta w2 ok=150", p["stats"][1]["frames_ok_delta"] == 150),
        ("1 ladder transition", len(p["ladder"]) == 1
         and p["ladder"][0]["to"] == "R1"),
        ("verdict FAIL (max 0.30 > 0.25)", s["cpu_frac"]["verdict"] == "FAIL"),
        ("windows_over = 1", s["cpu_frac"]["windows_over_target"] == 1),
        ("capture/sleep/core events parsed, STATS fb counters read",
         (lambda q: len(q["capture_events"]) == 3
          and q["capture_events"][1]["kv"].get("state") == "LIVE"
          and q["capture_events"][2]["kv"].get("reason") == "addr-range"
          and q["sleep_events"][1]["kv"].get("paused_ms") == "1500"
          and q["core_events"][0]["kv"].get("result") == "OK"
          and q["stats"][0]["fb_frames"] == 140
          and q["stats"][0]["pattern_frames"] == 3
          and q["stats"][0]["fb_flips_mid"] == 7
          and not q["unparsed_3dscap"])(parse(
             "3DSCAP CAPTURE init source=fb requested=auto method=bit31 luma=yes result=ok eye=left\n"
             "3DSCAP CAPTURE screen=top state=LIVE pa=0x18000000 fmt=0x042 stride=720 rows=400 eye=left\n"
             "3DSCAP CAPTURE screen=top state=FALLBACK reason=addr-range fb_frames=9\n"
             "3DSCAP SLEEP state=paused reason=lid-closed\n"
             "3DSCAP SLEEP state=resumed paused_ms=1500\n"
             "3DSCAP CORE thread=encode requested=1 prio=0x3F result=OK\n"
             "3DSCAP STATS window_s=5 busy_ms=500 util_pct=10 enc_ms_avg=12"
             " frames_ok=1 frames_dropped=0 rung=20/70/top log_dropped=0"
             " log_lost_bytes=0 log_write_failed=0 peak1s_pct=12"
             " fb_frames=140 pattern_frames=3 paused=0 fb_flips_mid=7\n"))),
        ("peak1s_pct parsed and gates the verdict",
         summarise(parse(
             "3DSCAP STATS window_s=5 busy_ms=500 util_pct=10 enc_ms_avg=12"
             " frames_ok=1 frames_dropped=0 rung=20/70/top log_dropped=0"
             " log_lost_bytes=0 log_write_failed=0 peak1s_pct=31\n"))
         ["cpu_frac"]["verdict"] == "FAIL"),
        ("1 discovery answer kept apart from net events",
         len(p["discovery_answers"]) == 1),
        ("half-res ladder labels parse",
         parse("3DSCAP LADDER from=R5-full to=R6' reason=cpu-hard "
               "class=hard\n")["ladder"][0]["to"] == "R6'"),
        ("1 connect / 1 gone", s["client_connects"] == 1
         and s["client_gones"] == 1),
        ("no unparsed", len(p["unparsed_3dscap"]) == 0),
        ("plain summary: started, CPU over budget, frames dropped",
         (lambda t: "started (build stream-1)" in t
          and "over the 25% budget" in t and "dropped on the 3DS: 9" in t
          and "refused" not in t)("\n".join(plain_summary(p, s)))),
        ("plain summary: an empty parse still reads sensibly",
         (lambda t: "No start-up line" in t and "no streaming statistics" in t)
         ("\n".join(plain_summary(parse(""), summarise(parse("")))))),
        ("round 2: CONFIG2, CAPTURE change, SRV and HB lines read",
         (lambda q: q["config2"]["heartbeat"] == "on"
          and q["hb_count"] == 2 and q["srv_notifications"][0]["id"] == "0x100"
          and not q["unparsed_3dscap"]
          and (lambda t: "fb_gpu_guard=on" in t and "layout changed 1 time" in t
               and "READING THE SCREEN (not moving since the line before)" in t
               and "is the last line in the log" in t
               and "a request to stop" in t)
          ("\n".join(plain_summary(q, summarise(q)))))(parse(
             "3DSCAP BOOT build=stream-1 proto=WCF2 log=on\n"
             "3DSCAP CONFIG2 fb_gpu_guard=on encode_prio=low jpeg_fast=off fb_burst=off"
             " cpu_budget_pct=25 ladder_mode=adaptive heartbeat=on poll_relax=off"
             " worker_core=-2 bottom_floor_fps=2\n"
             "3DSCAP CAPTURE change screen=top kind=geometry pa=0x18000000 fmt=0x80121 stride=720 suppressed=0\n"
             "3DSCAP SRV notification id=0x100\n"
             "3DSCAP HB t=1000 main=9 cap=pace/400 enc=read/77 net=send/900 srv=wait/1 client=1 fb=9 pat=0 rung=R5\n"
             "3DSCAP HB t=1250 main=11 cap=pace/520 enc=read/77 net=send/960 srv=wait/1 client=1 fb=9 pat=0 rung=R5\n"))),
        ("probe O1 branch", t_o1["branch"] == "O1"),
        ("probe FB SKIPPED reason parsed",
         p_o1["fb"] and p_o1["fb"][0]["reason"] == "no-session"),
        ("probe O3+O9 branch", t_o3["branch"] == "O3+O9"),
        ("probe O3 sanity PASS",
         p_o3["fb_sanity"] and p_o3["fb_sanity"]["result"] == "PASS"),
        ("probe O3 liveness CHANGED",
         p_o3["liveness"] and p_o3["liveness"][0]["result"] == "CHANGED"),
        ("probe O6 overlay on O3", t_o6["branch"] == "O3+O6"
         and "O6" in t_o6["overlays"]),
        ("probe O7 overlay on O3", t_o7["branch"] == "O3+O7"
         and "O7" in t_o7["overlays"]),
        ("probe O8 truncated -> gx try",
         t_o8["branch"] == "O8" and t_o8["last_try"]
         and t_o8["last_try"]["try"] == "gx-transfer"),
        ("probe logs: no unparsed",
         len(p_o1["unparsed_3dscap"]) == 0
         and len(p_o3["unparsed_3dscap"]) == 0),
        ("dsp C1-PASS-CANDIDATE branch",
         t_dsp["dsp_branch"] == "C1-PASS-CANDIDATE"),
        ("probe2: 6 PATH lines parsed", len(p_p2["paths"]) == 6),
        ("probe2 all-work: bit31-pixels WORKS",
         pt_p2["paths"]["bit31-pixels"]["result"] == "WORKS"),
        ("probe2 all-work: dsp WORKS (opportunistic)",
         pt_p2["paths"]["dsp"]["result"] == "WORKS"),
        ("probe2 combined: bit31+static-denied reading",
         any("RSF question stays open" in c for c in pt_p2["combined"])),
        ("probe2 truncated: backdoor FAULTED",
         pt_tr["truncated"]
         and pt_tr["paths"]["backdoor"]["result"] == "FAULTED"),
        ("probe2 truncated: other paths NOT-REPORTED",
         pt_tr["paths"]["gx-transfer"]["result"] == "NOT-REPORTED"),
        ("probe2 logs: no unparsed",
         len(p_p2["unparsed_3dscap"]) == 0),
    ]
    failed = [name for name, ok in checks if not ok]
    for name, ok in checks:
        print("%s %s" % ("PASS" if ok else "FAIL", name))
    if failed:
        print("SELFTEST FAIL: %s" % ", ".join(failed))
        return 1
    print("SELFTEST PASS (%d checks)" % len(checks))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("log", nargs="?", help="path to capture.log")
    ap.add_argument("--csv", metavar="PATH",
                    help="also write per-window telemetry as CSV")
    ap.add_argument("--json", action="store_true",
                    help="print the full parse + summary as JSON")
    ap.add_argument("--plain", action="store_true",
                    help="print a short plain-English summary instead")
    ap.add_argument("--selftest", action="store_true",
                    help="run the built-in fixture test and exit")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.log:
        ap.error("a capture.log path is required (or use --selftest)")
    try:
        with open(args.log, "r", errors="replace") as f:
            text = f.read()
    except OSError as e:
        print("error: cannot read %s: %s" % (args.log, e), file=sys.stderr)
        return 1
    p = parse(text)
    if not (p["boot"] or p["stats"] or p["selftests"]):
        print("error: no recognisable 3DSCAP lines in %s" % args.log,
              file=sys.stderr)
        return 1
    s = summarise(p)
    if args.json:
        print(json.dumps({"parse": p, "summary": s}, indent=2))
    elif args.plain:
        print("\n".join(plain_summary(p, s)))
    else:
        print_report(p, s)
    if args.csv:
        import csv
        with open(args.csv, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["window", "log_line", "rung", "top_fps", "quality",
                        "screens", "window_s", "busy_ms", "cpu_frac",
                        "cpu_frac_source", "enc_ms_avg", "frames_ok_delta",
                        "frames_dropped_delta", "over_target"])
            for win in p["stats"]:
                w.writerow([win["index"], win["line"], win["rung"],
                            win["top_fps"], win["quality"], win["screens"],
                            win["window_s"], win["busy_ms"], win["cpu_frac"],
                            win["cpu_frac_source"], win["enc_ms_avg"],
                            win["frames_ok_delta"],
                            win["frames_dropped_delta"],
                            1 if win["cpu_frac"] > CPU_FRAC_TARGET else 0])
        print("csv written: %s" % args.csv)
    return 0


if __name__ == "__main__":
    sys.exit(main())
