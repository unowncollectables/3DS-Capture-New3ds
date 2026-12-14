# BRANCH: static-window — RSF static VRAM window pixel reads WIN

**Status: PRE-BUILT, NOT AUDITED, NOT PACKAGED, NOT RUN ON ANY CONSOLE.**
Parked 2026-12-13 (Shift 7, Lane B). Nothing here is a test package.

## Activation — the exact log lines

This branch activates when `app-probe.log` from Test Package #5
contains:

```
3DSCAP PATH name=static-window result=WORKS reason=full-frame-nonzero
```

with `bit31-pixels` not WORKS (the static-only combination in
`lanes/s2-triage/PROBE2-TRIAGE-ADDENDUM.md` §3). If **both**
bit31-pixels and static-window are WORKS, prefer the bit31-window
branch (no exheader delta) and keep this one as the fallback —
BRANCH-MAP.md row B2 note.

Also required from the same log: `bit31-regs result=WORKS` — this
variant still discovers addresses through the bit-31 register
window (the static window maps VRAM only; probe2's V4 was gated on
V2 exactly this way). If bit31-regs failed but static-window somehow
reads WORKS, do not use this pre-build; the discovery source would
have to be gsp-info (see `../gsp-info/BRIEF.md`).

## What is pre-built here

- `tree/` — module-stream copy with `capture_synth.c` replaced by
  `tree/source/capture_static.c` + `capture_real.inc` (shared with
  the bit31 branch), and `tree/stream.rsf` carrying **one added
  line**: the read-only `MemoryMapping: - 0x1F000000 - 0x1F5FFFFF:r`
  (the mechanism probe2-mapping.cxi's audited exheader uses).
- `tree/3dscapture.cxi` — built 2026-12-13: **392,192 B, SHA-256
  `10d759083baafe8cffaab4c0a5f0561dcad2cc5eb64d069b19b9b5dfbd098480`**,
  program ID `00040130000caa02`, `verify_cxi.py` **PASS**, ctrtool
  confirms `StaticMapping: 0x1F000000-0x1F5FFFFF:r` in the exheader.
- `S0-CHECK.md` — §0 source-level treatment, including the named
  exheader delta.
- Conversion host proof: `../shared/host_test_capture.c`,
  HOSTTEST ALL PASS (the host test exercises the shared conversion;
  the console-only difference between the flavours is the
  `pix_ptr()` base, one line per flavour).

## Audit status — read before doing anything with the CXI

**Pre-built ≠ audited.** Owed before packaging:

1. Full §0 audit round (AUDIT-1/AUDIT-4 form) by a non-building
   lane, including the exheader diff against the current streamer
   stated as: signature/hash lines + the single read-only
   StaticMapping line, nothing else.
2. The boot-log fix (same as bit31 branch README item 2:
   `main.c` must report real capture_init/FB semantics, not
   SYNTHETIC).
3. Performance pass (per-pixel reads; staged conversion pending).
4. **Vehicle caveat, sharper here:** the app vehicle's census
   saying `0x1F000000` is mapped says *nothing* about the mapping
   CXI, whose exheader requests the mapping explicitly (triage
   addendum §2). The CXI-vehicle run — probe2-mapping under the
   Option B launch shape, after a re-TID build (its `…caa01` TID
   cannot be LaunchTitle'd; BRANCH-MAP.md §Vehicle) — is the gate
   for this branch. If the mapping is not granted in the sysmodule
   vehicle, this branch is dead regardless of the app verdict.

## Packaging (post-verdict, NOT done here)

As the bit31 branch: Option B shape, on-SD
`00040130000CAA02.cxi`, Package #6 gates, dev unit only, red XL
excluded by name. The package record must name the StaticMapping
exheader line explicitly.
