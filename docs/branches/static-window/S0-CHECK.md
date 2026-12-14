# §0 SOURCE-LEVEL CHECK — static-window pre-build (Shift 7, Lane B)

**Scope:** `tree/source/` + `tree/stream.rsf` in this folder
(module-stream @ Shift 6 state + `capture_static.c` +
`capture_real.inc`, RSF plus one line — see item 4).
**Method:** source read + greps, run 2026-12-13 by this lane.
Source-level treatment only, **not** a signed audit round.

## Findings

1. **SD only — PASS at source level.** Identical to the bit31-window
   check: the only file paths in the tree are
   `sdmc:/3ds-capture/config.txt` (read), `sdmc:/3ds-capture/capture.log`
   (write), `sdmc:/3ds-capture` (mkdir). `capture_real.inc` contains
   no file calls.
2. **No NAND anything.** String scan of the built
   `tree/3dscapture.cxi`: **0 hits** for `nand` / `ctrnand` /
   `twlnand`. Exheader FS access `0x8080` (Direct SDMC only),
   unchanged.
3. **Window is read-only in code — two windows, both read-only.**
   Pixel reads go through `pix_ptr()` → `0x1F000000 + (PA − 0x18000000)`
   as a `const volatile` load source; register reads still use the
   bit-31 window through the same `const volatile` discipline. No
   write destination at any window VA exists in the file (same sweep
   as AUDIT-4 §2).
4. **The one exheader delta is a READ-ONLY static mapping.** This
   tree's `stream.rsf` adds exactly one line vs the streamer's RSF:
   `MemoryMapping: - 0x1F000000 - 0x1F5FFFFF:r`. ctrtool on the built
   CXI confirms the exheader carries
   `StaticMapping: 0x1F000000-0x1F5FFFFF:r` — the `:r` read-only bit
   is set; the mapping cannot be written through even by accident at
   the capability level. This mirrors probe2-mapping.cxi's audited
   delta (AUDIT-4 §4: the single capability line, nothing else).
   Service list is unchanged: `srv:`, `fs:USER`, `soc:U` (no APT/hid;
   DESIGN §9.5 control point holds). **Note:** a kernel-capability
   addition is a change Nate should see named in the package record
   when this branch is packaged — it is disclosed here and in
   README.md, not buried.
5. **No replacement of stock anything.** Same Option B identity
   (`00040130000caa02`), own module, launcher-started. Option A is
   not used or proposed.

## What this check does NOT establish

Runtime behaviour; the full audit round (still owed before
packaging — see README.md); whether the static window is mapped in
the *sysmodule* vehicle at all (that is precisely what the CXI-side
probe run must answer — the app vehicle's census cannot, per the
triage addendum §2 static-window SKIPPED row).
