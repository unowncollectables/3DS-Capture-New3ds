# BRANCH: gsp-info — GSP display info (no GPU right) is the discovery route

**Status: BRIEF-ONLY + compile-checked scaffold. No CXI pre-built —
deliberately (see §1).** Written cold-executable: a fresh lane with
no other context can execute this end to end.

## Activation — the exact log lines

From Test Package #5's `app-probe.log`, any of:

```
3DSCAP PATH name=gsp-info result=WORKS reason=import-ok
```
together with `3DSCAP PROBE2 gsp-info-xcheck … match=yes`

Two sub-branches:
- **B3a — gsp-info WORKS + a pixel path also WORKS:** gsp-info is a
  redundant second discovery route. **Action: none.** Record it in
  the session record; the winning pixel branch's pre-build already
  discovers via registers. This brief does not execute.
- **B3b — gsp-info WORKS + bit31-regs NOT WORKS** (combined reading,
  triage addendum §3: "discovery survives; pixel access is the
  remaining question"): execute §§2–5 below. Note pixel reads still
  need a window — pair the GSP-returned VAs with the static-window
  pixel path (the returned top VA is already a static-window VA in
  the VRAM translation case).

## 1. Why nothing is pre-built as a CXI here

The streaming module's exheader grants exactly `srv:`, `fs:USER`,
`soc:U` (DESIGN §9.5, verified from the binary). It has **no
`gsp::Gpu`**. A gsp-info streamer variant therefore requires adding
a service to the exheader — a **grant change**, which in this
project is Nate's decision, never a lane's silent edit (precedent:
the audio B2 check, `../dsp-audio/B2-CHECK.md`; DESIGN §9.5's APT/hid
control point is the same discipline). Pre-building that CXI would
pre-empt the decision. What *is* pre-built: `capture_gspinfo.c` in
this folder — the complete discovery function (raw IPC
ImportDisplayCaptureInfo cmd `0x00180000`, VA→PA translation
identical to probe2's xcheck), **compile-checked clean** with:

```
DEVKITARM/bin/arm-none-eabi-gcc -march=armv6k -mtune=mpcore \
  -mfloat-abi=hard -mtp=soft -D__3DS__ -I$DEVKITPRO/libctru/include \
  -c capture_gspinfo.c        # exit 0, no warnings, 2026-12-13
```

## 2. Inputs

- The activating `app-probe.log` (whole file).
- `capture_gspinfo.c` (this folder).
- `../static-window/tree/` (the pixel half of this variant).
- Nate's grant decision (step 3.1) — **stop and ask if not in hand.**

## 3. Steps

1. **Grant decision (Nate).** Present exactly: "add `gsp::Gpu` to
   the streamer's exheader service list — read-only use in this
   design: ImportDisplayCaptureInfo only; no right acquisition
   (that is the gx-transfer branch's separate ask)." Record the
   decision in DESIGN.md §9 as an addendum before building.
2. Copy `../static-window/tree/` to the working lane folder.
3. Add `capture_gspinfo.c` to `tree/source/`; in `capture_real.inc`,
   replace the register-based discovery in `refresh_screen()` with:
   call `gspinfo_discover()` once at `capture_init()`, cache PAs /
   formats / strides; per-slice, re-run discovery at most once per
   second (buffer flips change which VA is live — use
   framebuf0/framebuf1 + the same SEL-free heuristic: re-discover
   and take framebuf0; log a `FB re-discover` line when the PA
   changes). Keep the register code compiled in behind
   `#ifdef CAP_GSPINFO_FALLBACK_REGS` = off.
4. RSF: add `- "gsp::Gpu"` to `ServiceAccessControl` in
   `tree/stream.rsf`. **No other RSF change** (the StaticMapping
   line is already in this tree; SVC list unchanged — ImportDisplay
   CaptureInfo rides `SendSyncRequest`, already allowed).
5. Build: `cd tree && ./build.sh`. Gate: build clean, zero new
   warnings; `python3 verify_cxi.py 3dscapture.cxi` PASS.
6. Exheader proof: `tools/ctrtool -i tree/3dscapture.cxi`; diff
   against the static-window pre-build's dump. Expected delta:
   service list gains `gsp::Gpu`, plus signature/hash/code-size
   lines. **Any other delta = stop, report.**

## 4. §0 treatment required before packaging

Full audit round (AUDIT-4 form) by a non-building lane: FS sweep
(this variant opens no archive in the capture layer; module file
access stays config-read + log-write on SDMC), string scan (zero
`nand`/`ctrnand`/`twlnand`), exheader from the binary (services
exactly the four named, FS `0x8080`, StaticMapping read-only),
plus a dedicated check that **no code path calls any GSPGPU_
wrapper or AcquireRight** (grep + nm: raw IPC only, mirroring
AUDIT-4 §5).

## 5. Packaging gate

Same as the other capture branches (Option B shape, Package #6
verifier gates, dev unit only, red XL excluded) **plus** the
CXI-vehicle caveat: the app verdict does not prove the sysmodule
gets a `gsp::Gpu` session with the same behaviour; the first
hardware run of this variant is itself the vehicle test, and its
boot log (after the main.c FB-semantics fix, see bit31 README
item 2) must show the discovery result before any streaming claim.
