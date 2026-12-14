#!/usr/bin/env python3
"""
calibrate.py -- Spike #2 (spike2.log) calibration for the 3DS Capture ladder.

Drop-in usage (when Nate returns the real log from Test Package #2):
    python3 calibrate.py spike2.log [--route bgr8|rgb565] [--out report.txt]

What it does (CALIBRATION-PREP.md is the companion document):
  * Parses the spike2.log format exactly as written by
    spike2-full/source/main.c (slog prefix "[%8.2fs frame N] "):
    BOOT / FRAME / DROP / SEND ERROR / TICK / PROBE / CLIENT /
    CLEAN EXIT lines. Unknown lines are counted, never fatal.
  * Prefers enc_ticks (sub-ms, ticks @ 268111856 Hz) over enc_ms
    (integer ms) when present; reports which was used.
  * Computes per-screen encode-time distribution (median/mean/p95)
    and mean JPEG bytes from FRAME lines (+ encode DROP / SEND ERROR
    lines included in encode stats, flagged), achieved fps from TICK
    lines and from CLEAN EXIT totals, and drop totals.
  * Derives the hardware factor bracket vs the host references
    (CALIBRATION.md: top spike 1.502 ms / photo 3.298 ms, q70 4:2:0;
    bottom via A4 = 0.8x top host) and checks top/bottom overlap.
  * Derives the implied effective CPI vs the QEMU full-pipeline
    model (s3-qemu + s3-encopt, ISLOW + plain convert -- the spike's
    own configuration) and re-prices every ladder rung (pinned +
    proposed half-res amendment) at the measured CPI, route-aware.
  * Prints a calibrated ladder table: qemu-model prediction (CPI
    1.35 central) vs hardware-calibrated verdict per rung, with the
    CPI bracket {1.00 / 1.35 / 1.75} stated.
  * Tolerant by design: every absent field is reported as ABSENT in
    the "Missing / degraded inputs" section instead of crashing.

Exit code: 0 if a calibration was produced (even degraded),
2 if the file contains no usable FRAME/TICK data at all.
"""
import argparse, math, re, statistics, sys
from collections import defaultdict

TICKS_PER_SEC = 268111856.0
CLOCK_MHZ = 804.0
CPI_BRACKET = (1.00, 1.35, 1.75)
CPI_CENTRAL = 1.35

# --- Host references (CALIBRATION.md section 2, encoder-hosttest) ---
HOST_TOP_SPIKE_MS = 1.502
HOST_TOP_PHOTO_MS = 3.298
HOST_TOP_SPIKE_BYTES = 7242
HOST_SCENE_MEAN_BYTES = 11245

# --- QEMU full-pipeline model (insns, baseline-subtracted) ----------
# Encode (ISLOW q70 4:2:0, sliced, central = mean(spike, photo)):
ENC_INSNS = {"top": (11857520 + 12272791) / 2, "bottom": (9507977 + 9849479) / 2}
# Plain converters (exact per-frame constants, s3-encopt section 4):
CONV_INSNS = {"bgr8": {"top": 3170355, "bottom": 2536755},
              "rgb565": {"top": 4130387, "bottom": 3304787}}
# IFAST encode insns (s3-encopt section 1, q70 central):
ENC_IFAST_INSNS = {"top": 11108291, "bottom": 8913917}
# Fused convert+downsample insns (factor 2):
FUSED_INSNS = {"bgr8": {"top": 3106760, "bottom": 2487569},
               "rgb565": {"top": 4186687, "bottom": 3351519}}
# Half-res IFAST encode insns (route-independent to 0.05%):
ENC_HALF_INSNS = {"top": 2974130, "bottom": 2369412}
# JPEG bytes, central (s3-encopt): full q70 top/bottom, half q70, and
# A2-slope estimates for q55/q40 used by the source lanes' ladder runs.
BYTES = {  # (scale, quality) -> (top, bottom)
    ("full", 80): (15000, 12000), ("full", 70): (10584, 8339),
    ("full", 55): (8000, 6400), ("full", 40): (6000, 4800),
    ("half", 70): (3414, 2855), ("half", 55): (3414, 2855),  # q55 half priced at q70 (conservative, ENCOPT)
    ("half", 40): (2400, 2000),
}

def insns_to_ms(insns, cpi):
    return insns * cpi / (CLOCK_MHZ * 1000.0)

def pipe_ms(screen, scale, route, cpi, ifast=True):
    """Full per-frame pipeline ms (convert/fused + encode) at a CPI."""
    if scale == "half":
        conv = FUSED_INSNS[route][screen]
        enc = ENC_HALF_INSNS[screen]
    else:
        conv = CONV_INSNS[route][screen]
        enc = ENC_IFAST_INSNS[screen] if ifast else ENC_INSNS[screen]
    return insns_to_ms(conv + enc, cpi)

# Ladder: (rung, top_fps, quality, bottom_fps, scale)
LADDER = [
    ("R0", 30, 80, 10, "full"), ("R1", 30, 70, 5, "full"),
    ("R2", 20, 70, 5, "full"), ("R3", 20, 55, 2, "full"),
    ("R4", 15, 55, 0, "full"), ("R5-full", 10, 40, 0, "full"),
    ("R5'", 20, 70, 5, "half"), ("R6'", 20, 55, 0, "half"),
    ("R7'", 10, 40, 0, "half"),
]

def rung_cpu(rung, cpi, route):
    _, tf, q, bf, scale = rung
    cpu = tf * pipe_ms("top", scale, route, cpi) + bf * pipe_ms("bottom", scale, route, cpi)
    tb, bb = BYTES[(scale, q)]
    mbs = (tf * tb + bf * bb) / 1e6
    return cpu / 10.0, mbs  # ms per second -> % of one core

def verdict(cpu_pct, mbs):
    if cpu_pct <= 25.0 and mbs <= 1.0:
        return "SUSTAINABLE"
    if cpu_pct <= 50.0 and mbs <= 2.5:
        return "MARGINAL" + (" (CPU)" if cpu_pct > 25.0 else " (BW)")
    return "IMPOSSIBLE" + (" (CPU)" if cpu_pct > 50.0 else " (BW)")

# --- Log parsing ------------------------------------------------------
PREFIX = re.compile(r"^\[\s*([0-9.]+)s frame (\d+)\]\s*(.*)$")
KV = re.compile(r"(\w+)=([^\s]+)")

def parse_log(path):
    d = {
        "boot": None, "frames": defaultdict(list),  # screen -> [(enc_ms_float, bytes, source)]
        "ticks": [], "clean_exit": None, "probes": 0, "connects": 0,
        "unknown": 0, "total_lines": 0, "has_ticks_field": False,
        "ip": None,
    }
    with open(path, "r", errors="replace") as f:
        for raw in f:
            line = raw.strip()
            if not line:
                continue
            d["total_lines"] += 1
            m = PREFIX.match(line)
            body = m.group(3) if m else line
            kv = {k: v for k, v in KV.findall(body)}
            if body.startswith("BOOT"):
                d["boot"] = kv
            elif body.startswith("FRAME"):
                scr = kv.get("screen")
                if scr in ("top", "bottom") and "enc_ms" in kv:
                    enc_ms = float(kv["enc_ms"])
                    if "enc_ticks" in kv:
                        d["has_ticks_field"] = True
                        enc_ms = int(kv["enc_ticks"]) / TICKS_PER_SEC * 1000.0
                    d["frames"][scr].append((enc_ms, int(kv.get("enc_bytes", 0)), "FRAME"))
            elif body.startswith("DROP"):
                # Shift 7 re-check (2026-12-13, additive): the staged
                # spike2 binary also emits `DROP ... reason=no-encoder`
                # with NO enc_ms/enc_ticks. It carries no encode-time
                # evidence, so it is accounted as known, never added
                # to the encode stats and never counted unknown.
                scr = kv.get("screen")
                if scr in ("top", "bottom") and "enc_ms" in kv:
                    enc_ms = float(kv["enc_ms"])
                    if "enc_ticks" in kv:
                        enc_ms = int(kv["enc_ticks"]) / TICKS_PER_SEC * 1000.0
                    d["frames"][scr].append((enc_ms, 0, "DROP"))
            elif body.startswith("SEND ERROR"):
                scr = kv.get("screen")
                if scr in ("top", "bottom") and "enc_ms" in kv:
                    d["frames"][scr].append((float(kv["enc_ms"]), int(kv.get("enc_bytes", 0)), "SENDERR"))
            elif body.startswith("TICK"):
                d["ticks"].append(kv)
            elif body.startswith("CLEAN EXIT"):
                d["clean_exit"] = kv
            elif body.startswith("PROBE answered"):
                d["probes"] += 1
            elif body.startswith("CLIENT CONNECT"):
                d["connects"] += 1
            elif body.startswith("IP "):
                d["ip"] = body[3:].strip()
            elif body.startswith(("socInit", "TCP server", "PROBE discovery", "CLIENT DISCONNECT")):
                pass
            else:
                d["unknown"] += 1
    return d

def stats(vals):
    if not vals:
        return None
    s = sorted(vals)
    p95 = s[min(len(s) - 1, int(math.ceil(0.95 * len(s))) - 1)]
    return {"n": len(s), "median": statistics.median(s), "mean": statistics.mean(s),
            "p95": p95, "min": s[0], "max": s[-1]}

def main():
    ap = argparse.ArgumentParser(description="Spike #2 spike2.log calibration")
    ap.add_argument("log")
    ap.add_argument("--route", choices=["bgr8", "rgb565"], default="bgr8",
                    help="capture route for the calibrated ladder (spike itself is BGR8; "
                         "rgb565 re-prices the ladder for the 565 route using its measured deltas)")
    ap.add_argument("--out", help="also write the report to this file")
    a = ap.parse_args()

    d = parse_log(a.log)
    out = []
    P = out.append
    P(f"SPIKE #2 CALIBRATION REPORT -- {a.log}")
    P(f"route={a.route}  clock={CLOCK_MHZ:.0f} MHz  CPI bracket={CPI_BRACKET} (central {CPI_CENTRAL})")
    P("")

    missing = []
    if d["boot"] is None:
        missing.append("BOOT line absent -- rung/quality not confirmed from the log itself "
                       "(assumed R2-fixed q70 per Test Package #2 / spike2-full main.c)")
    else:
        P(f"BOOT: rung={d['boot'].get('rung','?')} quality={d['boot'].get('quality','?')} "
          f"top_fps={d['boot'].get('top_fps','?')} bottom_fps={d['boot'].get('bottom_fps','?')} "
          f"crc32_test={d['boot'].get('crc32_test','?')}")
        if d["boot"].get("crc32_test", "").lower() not in ("cbf43926", "0xcbf43926"):
            missing.append(f"BOOT crc32_test={d['boot'].get('crc32_test')} != expected CBF43926 -- check log integrity")
    if not d["has_ticks_field"]:
        missing.append("enc_ticks ABSENT on FRAME lines -- using integer enc_ms "
                       "(+-1 ms quantisation, +-4-12% at expected times; CALIBRATION.md section 4 finding)")
    P(f"lines={d['total_lines']} unknown={d['unknown']} probes_answered={d['probes']} connects={d['connects']} ip={d['ip']}")
    P("")

    enc = {}
    for scr in ("top", "bottom"):
        rows = d["frames"].get(scr, [])
        st = stats([r[0] for r in rows])
        enc[scr] = st
        bvals = [r[1] for r in rows if r[1] > 0]
        n_drop = sum(1 for r in rows if r[2] != "FRAME")
        if st:
            P(f"{scr}: n={st['n']} (incl. {n_drop} DROP/SENDERR) enc_ms median={st['median']:.2f} "
              f"mean={st['mean']:.2f} p95={st['p95']:.2f} min={st['min']:.2f} max={st['max']:.2f} "
              f"enc_bytes mean={statistics.mean(bvals):.0f}" if bvals else
              f"{scr}: n={st['n']} enc_ms median={st['median']:.2f} (no enc_bytes)")
        else:
            missing.append(f"no FRAME lines for screen={scr} -- per-screen calibration impossible for it")
    P("")

    if enc.get("top") is None and not d["ticks"]:
        P("FATAL: no usable FRAME or TICK data -- cannot calibrate.")
        report = "\n".join(out)
        print(report)
        if a.out:
            with open(a.out, "w", encoding="utf-8") as fh:
                fh.write(report + "\n")
        return 2

    # Achieved fps
    if d["ticks"]:
        ft = [int(t["fps_sent_top"]) for t in d["ticks"] if "fps_sent_top" in t]
        fb = [int(t["fps_sent_bottom"]) for t in d["ticks"] if "fps_sent_bottom" in t]
        if ft:
            P(f"achieved fps (TICK): top median={statistics.median(ft)} mean={statistics.mean(ft):.1f} | "
              f"bottom median={statistics.median(fb) if fb else '?'} mean={statistics.mean(fb):.1f}" if fb else
              f"achieved fps (TICK): top median={statistics.median(ft)}")
        last = d["ticks"][-1]
        P(f"drops (last TICK): top={last.get('drops_top','?')} bottom={last.get('drops_bottom','?')}")
    else:
        missing.append("no TICK lines -- achieved-fps check unavailable")
    if d["clean_exit"]:
        ce = d["clean_exit"]
        P(f"CLEAN EXIT: top_sent_total={ce.get('top_sent_total','?')} bottom_sent_total={ce.get('bottom_sent_total','?')} "
          f"drops_top={ce.get('drops_top','?')} drops_bottom={ce.get('drops_bottom','?')}")
    else:
        missing.append("no CLEAN EXIT line -- session may not have exited via START; totals cross-check unavailable")
    P("")

    # Factor bracket + implied CPI
    implied_cpi = {}
    if enc.get("top"):
        med = enc["top"]["median"]
        lo, hi = med / HOST_TOP_PHOTO_MS, med / HOST_TOP_SPIKE_MS
        P(f"TOP factor bracket vs host (spike {HOST_TOP_SPIKE_MS} ms / photo {HOST_TOP_PHOTO_MS} ms): [{lo:.2f}, {hi:.2f}]")
        pred_insns = ENC_INSNS["top"] + CONV_INSNS["bgr8"]["top"]
        implied_cpi["top"] = med / insns_to_ms(pred_insns, 1.00)
        P(f"TOP implied CPI: {implied_cpi['top']:.2f}  (qemu full-pipeline prediction: "
          f"{insns_to_ms(pred_insns, CPI_CENTRAL):.2f} ms @CPI1.35, bracket "
          f"{insns_to_ms(pred_insns, 1.00):.2f}-{insns_to_ms(pred_insns, 1.75):.2f} ms)")
        mb = statistics.mean([r[1] for r in d['frames']['top'] if r[1] > 0]) if any(r[1] > 0 for r in d['frames']['top']) else None
        if mb is not None:
            ok = HOST_TOP_SPIKE_BYTES <= mb <= HOST_SCENE_MEAN_BYTES * 1.5
            P(f"TOP size check: mean enc_bytes={mb:.0f} vs model world [{HOST_TOP_SPIKE_BYTES}, {HOST_SCENE_MEAN_BYTES}] -> "
              f"{'OK' if ok else 'OUTSIDE -- size axis needs re-anchoring'}")
    if enc.get("bottom"):
        med = enc["bottom"]["median"]
        lo, hi = med / (0.8 * HOST_TOP_PHOTO_MS), med / (0.8 * HOST_TOP_SPIKE_MS)
        P(f"BOTTOM factor bracket (A4 host = 0.8x top): [{lo:.2f}, {hi:.2f}]")
        pred_insns = ENC_INSNS["bottom"] + CONV_INSNS["bgr8"]["bottom"]
        implied_cpi["bottom"] = med / insns_to_ms(pred_insns, 1.00)
        P(f"BOTTOM implied CPI: {implied_cpi['bottom']:.2f}  (prediction {insns_to_ms(pred_insns, CPI_CENTRAL):.2f} ms @CPI1.35)")
    if len(implied_cpi) == 2:
        overlap = abs(implied_cpi["top"] - implied_cpi["bottom"]) / max(implied_cpi.values()) <= 0.25
        P(f"A4 / single-factor check: top vs bottom implied CPI within 25% -> "
          f"{'CONSISTENT (single shared factor stands)' if overlap else 'INCONSISTENT -- carry per-screen factors; A4 falsified on hardware'}")
    cpi_hw = statistics.mean(implied_cpi.values()) if implied_cpi else CPI_CENTRAL
    if not implied_cpi:
        missing.append("no encode data -- ladder shown at qemu CPI-central only, NOT calibrated")
    P(f"CALIBRATED CPI (mean of available screens): {cpi_hw:.2f}   [bracket was 1.00 / 1.35 / 1.75]")
    P("")

    # R2 direct empirical check
    if enc.get("top") and enc.get("bottom"):
        load = 20 * enc["top"]["median"] + 5 * enc["bottom"]["median"]
        P(f"R2 empirical load: 20x{enc['top']['median']:.2f} + 5x{enc['bottom']['median']:.2f} = {load:.0f} ms/s "
          f"= {load/10:.1f}% of one core (spike has no governor; >100% would mean it cannot hold 20/5)")
        P("")

    # Calibrated ladder
    P(f"CALIBRATED LADDER (route={a.route}, IFAST streaming encoder, fused half-res; "
      f"qemu column @CPI1.35, calibrated column @CPI{cpi_hw:.2f})")
    P(f"{'rung':<8} {'shape':<16} {'qemu CPU%':>9} {'qemu verdict':<13} {'cal CPU%':>9} {'cal verdict':<13} {'MB/s':>6}  change")
    for rung in LADDER:
        name, tf, q, bf, scale = rung
        cpu_q, mbs = rung_cpu(rung, CPI_CENTRAL, a.route)
        cpu_c, _ = rung_cpu(rung, cpi_hw, a.route)
        vq, vc = verdict(cpu_q, mbs), verdict(cpu_c, mbs)
        change = "same" if vq == vc else f"{vq} -> {vc}"
        P(f"{name:<8} {f'{tf}/{bf} @{q} {scale}':<16} {cpu_q:>9.1f} {vq:<13} {cpu_c:>9.1f} {vc:<13} {mbs:>6.3f}  {change}")
    P("")
    sust = [r[0] for r in LADDER if verdict(rung_cpu(r, cpi_hw, a.route)[0], rung_cpu(r, cpi_hw, a.route)[1]) == "SUSTAINABLE"]
    P(f"Highest sustainable rungs (calibrated): {', '.join(sust) if sust else 'NONE'}")
    P("Transfer assumptions (stated, not hidden): half-res rungs are calibrated by the same "
      "CPI ratio as the full-res spike pipeline (no half-res hardware data exists yet); "
      "q55/q40 encode cost = q70 (A3); 4:4:4 is not calibrated (spike is 4:2:0-only).")
    P("")
    if missing:
        P("Missing / degraded inputs:")
        for mitem in missing:
            P(f"  - {mitem}")
    else:
        P("Missing / degraded inputs: none -- all documented fields present.")
    report = "\n".join(out)
    print(report)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            fh.write(report + "\n")
    return 0

if __name__ == "__main__":
    sys.exit(main())
