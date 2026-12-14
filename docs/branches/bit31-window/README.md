# BRANCH: bit31-window — bit-31 register + pixel reads WIN

**Status: PRE-BUILT, NOT AUDITED, NOT PACKAGED, NOT RUN ON ANY CONSOLE.**
Parked 2026-12-13 (Shift 7, Lane B). Nothing here is a test package.

## Activation — the exact log lines

This branch activates when `app-probe.log` from Test Package #5
contains **both**:

```
3DSCAP PATH name=bit31-regs result=WORKS reason=window-read-sane
3DSCAP PATH name=bit31-pixels result=WORKS reason=full-frame-nonzero
```

(equivalently `PROBE VERDICT … outcome=O4` with those two PATH lines;
triage: `lanes/s2-triage/PROBE2-TRIAGE-ADDENDUM.md` §2/§3 — "The
bit-31 window is the path".)

If `bit31-regs` is WORKS but `bit31-pixels` is DENIED, this branch
does **not** activate — see BRANCH-MAP.md row B1b.

## What is pre-built here

- `tree/` — a full copy of `module-stream/` with the synthetic
  capture stub replaced by real capture:
  `tree/source/capture_bit31.c` (5 lines: defines `WINDOW_BIT31`,
  includes `capture_real.inc`) + `tree/source/capture_real.inc`
  (shared with the static-window branch; provenance and limits are
  in its header comment). Everything else in the tree is the
  streamer's current source, unmodified.
- `tree/3dscapture.cxi` — built 2026-12-13 with the tree's own
  `build.sh`: **392,192 B, SHA-256
  `16765c51d9eba7ac5a842fb7b73b92f36dcec09fb44c2372c17aa1fcfcb83afe`**,
  program ID `00040130000caa02`. `verify_cxi.py` **PASS**. (CXI
  hashes are not rebuild-stable — the NCCH RSA signature varies;
  size + ctrtool dump are the stable fingerprint, per STREAM-IMPL.)
- `S0-CHECK.md` — the §0 source-level treatment for this artifact.
- Host proof of the conversion half: `../shared/host_test_capture.c`
  — **HOSTTEST ALL PASS** (RGB565 + RGB8, top + bottom, de-rotation
  cross-checked against an independent stored-layout encoder).

## What the capture code does

Register discovery and pixel reads exactly as probe2's V2/V3:
PDC registers at `PA|0x80000000`, SEL picks the live buffer per
slice, sanity = nonzero / 8-aligned / VRAM-or-FCRAM range /
coherent; pixels read through the same window and de-rotated +
format-converted (RGBA8/RGB8/RGB565/RGB5A1/RGBA4) into upright
RGB888 slices behind the unchanged `capture.h`. No service is
opened (the streamer has no `gsp::Gpu` grant and needs none here).

## Audit status — read before doing anything with the CXI

**Pre-built ≠ audited.** This artifact has had the §0 *source-level*
check (`S0-CHECK.md`) only. Before it may be packaged it still needs:

1. A full §0 audit round in the AUDIT-1/AUDIT-4 form (binary string
   + symbol + disassembly sweeps, libctru CRT disposition, exheader
   from the binary) signed by an audit lane that did not build it.
2. The boot-log fix: `module-stream/source/main.c` ignores
   `capture_init()`'s return and logs `result=SYNTHETIC` /
   `SELFTEST … reason=synthetic-capture` unconditionally. The
   integration step must restore ADDR_OK/FAIL semantics (probe
   dialect) so a hardware run testifies about capture, per
   DESIGN §8.3. Until then this CXI's boot log must not be quoted
   as capture evidence.
3. A performance pass: capture is per-pixel through the window
   (unoptimised). If it cannot hold the §4.1 CPU ceiling, the
   governor sheds rate — but a staged slice-copy conversion is the
   expected post-verdict optimisation, not yet done.
4. **Vehicle caveat (load-bearing):** Package #5's verdict is the
   *app* vehicle's. Triage addendum §2: "Direct-read capture is the
   design path, subject to the same result in the CXI vehicle
   before the sysmodule design relies on it." The CXI-vehicle
   confirmation run (probe2 CXI under the Option B launch shape —
   note probe2's CXIs carry the retired `…caa01` TID, which
   `pm:app` LaunchTitle would panic on; a re-TID build is part of
   that run's prep, see BRANCH-MAP.md §Vehicle) gates packaging.

## Packaging (post-verdict, NOT done here)

Package as the Option B streamer: on-SD name
`00040130000CAA02.cxi` in `/luma/sysmodules/`, launcher + config per
the current Package #6 shape, verifier gates per `PACKAGE-6.md`,
dev unit only, red XL excluded by name.
