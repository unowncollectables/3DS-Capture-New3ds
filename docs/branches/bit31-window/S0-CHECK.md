# §0 SOURCE-LEVEL CHECK — bit31-window pre-build (Shift 7, Lane B)

**Scope:** `tree/source/` in this folder (module-stream @ Shift 6 state
+ `capture_bit31.c` + `capture_real.inc` replacing `capture_synth.c`).
**Method:** source read + greps, run 2026-12-13 by this lane. This is
a §0 *treatment* (source-level SD-only check), **not** a signed audit
round — see "Audit status" in README.md.

## Findings

1. **SD only — PASS at source level.** Every file path in the tree is
   one of exactly three SDMC paths (grep `sdmc:` over `tree/source/`):
   - `sdmc:/3ds-capture/config.txt` — opened read-only (`fopen(…, "r")`)
   - `sdmc:/3ds-capture/capture.log` — the only write target
   - `sdmc:/3ds-capture` — `mkdir` of the module's own folder
   No other `fopen`/`FSUSER_` call exists in the capture layer at all:
   `capture_real.inc` contains **no file calls** (grep-verified).
2. **No NAND anything.** Case-insensitive string scan of the built
   `tree/3dscapture.cxi`: **0 hits** for `nand` / `ctrnand` /
   `twlnand`. Exheader FS access (ctrtool, this lane): `0x8080` —
   Direct SDMC + Direct SDMC (Write Only), unchanged from the audited
   streamer. No CIA, no title install, no FIRM reference in source.
3. **Window is read-only in code.** Every window pointer in
   `capture_real.inc` is `const volatile` (`reg_ptr`, `pix_ptr`,
   `win_reg`, `read_pixel`); the only dereference is a load. Write
   destinations in the file are the caller's own output buffer and
   `g_fb` (own BSS). There is no assignment, `memset`, or `memcpy`
   destination at any window VA — the same sweep AUDIT-4 §2 ran on
   probe2, re-run here by grep + read.
4. **No new grants.** Exheader service list (ctrtool, this lane):
   exactly `srv:`, `fs:USER`, `soc:U` — byte-for-byte the current
   streamer's list. No `gsp::Gpu`, no APT, no hid (the DESIGN §9.5
   standing control point holds). RSF is the streamer's `stream.rsf`
   unmodified.
5. **No replacement of stock anything.** The artifact is the Option B
   module itself (program ID `00040130000caa02`, its own identity),
   launched by the Option B launcher; nothing stock is shadowed,
   patched, or replaced. Option A is not used or proposed.

## What this check does NOT establish

- Runtime behaviour on hardware (nothing ran on a console).
- The full AUDIT-1-style round (binary disassembly cross-refs,
  libctru CRT disposition, link-map GC checks). That round is still
  owed before this artifact may be packaged — README.md lists it.
