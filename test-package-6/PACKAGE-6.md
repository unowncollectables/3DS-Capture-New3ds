# PACKAGE-6.md — Test Package #6 Record (Option B vehicle: module + launcher)

**Status: BUILT + §0-audited. NOT run on any console.**
Date: 2026-12-11. Package home: `~/workspace/3ds-capture/test-package-6/`
Card: `TEST-CARD-06.md` (19 numbered steps).
Audit: `lanes/s4-audit-pkg/AUDIT-5.md` — signed **CLEAN-WITH-NOTES**
(notes N1–N3 are standing/disclosed properties, non-blocking; N4 is
the verifier note in the Gates section below).

## Relationship (the line that matters)

**Package #6 is the first Option B package** — the launch vehicle Nate
chose on 2026-12-11 (DESIGN.md §11): the streaming module under its
**own** program ID `00040130000caa02`, inert on the SD card until a
zero-install launcher `.3dsx` asks PM to launch it, once per boot.
Nothing is replaced, shadowed, or patched. Packages #3/#4 remain
**DO-NOT-RUN** and are untouched (the card's pre-step deletes their
leftover CXIs if present). **Test Package #5 is unchanged by this
package** — its capture-path battery is still the open question for
real screen capture; Package #6's module streams the **synthetic**
test pattern, and the card says so plainly. This package tests the
vehicle: launch, residency, streaming, stop, reboot behaviour.

The packaged CXI is the **final S4-MOD2 build** (`b3255011…`) with the
PM termination-notification (0x100) clean-shutdown thread. The
superseded S4-MOD build (`b19290ef…`) was audited as the exheader
baseline and is **not** in this package.

## Contents and hashes (SHA-256)

| File | Size | SHA-256 |
|---|---|---|
| `test-package-6-sd.zip` (the package) | 239,690 B | `a229c63306d4b3d87da4141564a77f59020d660e827aca1d30fa72f4b3d93511` |
| `sd/luma/sysmodules/00040130000CAA02.cxi` | 388,096 B | `b32550117699e384c92669466c02a934c7416e093d257eb499f486c270c79da5` |
| `sd/3ds/3dscapture-launcher/3dscapture-launcher.3dsx` | 185,256 B | `f238731a96f0eefb164cafa03b4badf84f09599a4f85331e8f33e57f31b30d05` |
| `sd/3ds-capture/config.txt` | 70 B | `ed32cb3a682c7025e16b39b8618a895b8f8544760cff846749d552c4c73e8efa` |
| `sd/PLACEMENT.txt` | — | `a5eb58bea783887fe1b6ebd23857d1e0e65465d835daad9b23aab99b9ce8bbcd` |
| `sd/REMOVAL.txt` | — | `ad35d36d1a07e65c1497e38d07b18f0466b9ec87bf2f40817e970218f9fbd633` |
| `TEST-CARD-06.md` | 5,490 B | `4e24601d255c0da108133329505abb6e809541fa4721ac06ed1f5b439f402b89` |

Source artifacts: `module-stream/3dscapture.cxi` and
`launcher/3dscapture-launcher.3dsx` — identical hashes. The CXI and
.3dsx **inside the zip** were extracted and hash-compared against the
audited artifacts: **MATCH** (both). `config.txt` is the module's
default config, byte-identical to Test Package #4's
(`port=39733`, `fps_cap=30`, `jpeg_quality=75`, `screens=top`,
`log=on`, `discovery=on` — no probe keys).

## SD layout (complete — DESIGN.md §11.4 file list, exactly)

Placed by the zip (exactly these, per `sd/PLACEMENT.txt`):

- `/luma/sysmodules/00040130000CAA02.cxi` — §11.4 row 1: the capture
  program, our own TID, inert until launched.
- `/3ds/3dscapture-launcher/3dscapture-launcher.3dsx` — §11.4 row 2:
  the launcher (Homebrew Launcher, nothing installed).
- `/3ds-capture/config.txt` — §11.4 row 3.

Plus the bookkeeping files `/PLACEMENT.txt` and `/REMOVAL.txt` at the
card root (package metadata, not payload).

Runtime extras declared in `REMOVAL.txt` (via `# extra-allowed:`):

- `/3ds-capture/capture.log` — §11.4 row 4, created by the module.
- `/3ds/3dscapture-launcher/launcher.log` — created by the launcher
  (declared in §11.4 row 2's text).

Removal = the REMOVAL.txt delete list + reboot (card step 19).
Nothing is installed; the module runs only after the launcher tap
and ends on Stop, its own exit, or reboot.

## Gates (all run 2026-12-11, on the final files)

| Gate | Target | Result |
|---|---|---|
| §0 audit gate | module CXI + launcher pair | AUDIT-5.md signed **CLEAN-WITH-NOTES** (N1–N3 standing properties; no flagged items) |
| `verify_cxi.py` (auditor's own run) | final CXI | **PASS** (program ID `00040130000caa02`) |
| Exheader identity vs superseded build | ctrtool dump diff | Identical in every field except signature/hash lines + text size `0x539A8`→`0x53A28` |
| Zip payload hashes vs audited artifacts | CXI + .3dsx | **MATCH** (both) |
| `tools/verify_package.py` (v1) | `sd/` and the zip | **FAIL — 3 violations, all one false positive** (see below) |
| `lanes/verifier/verify_package2.py` (v2) | `sd/` and the zip | **FAIL — same 3 violations; 1 soft warning; sysmodule-shape check (f) PASS** (see below) |

**The verifier result, stated plainly:** both verifiers fail this
package with exactly three violations, and all three are the same
hit — the bare-title-ID regex (`\b0004[0-9a-f]{12}\b`, written before
§11.4 existed) matching the §11.4-mandated filename
`luma/sysmodules/00040130000CAA02.cxi` in PLACEMENT.txt, REMOVAL.txt,
and the placed path itself. Every other check passes on both tools:
the placed file set matches PLACEMENT.txt exactly, REMOVAL.txt is a
complete mirror plus the two declared runtime extras, all paths are
SD-relative under the allowed roots, no text content references any
denied location, and v2's binary scan finds no hard-term hit (its one
warning is the launcher's UI string naming **our own** TID) and its
§0.4 sysmodule-shape check passes. The filename is DESIGN §11.4's —
it cannot be changed without breaking the loader's by-TID lookup,
and per the lane brief the verifier was **not** edited. The fix
belongs in the verifier (teach the regex that a `00040130…` sysmodule
TID filename under `luma/sysmodules/` is the §11.4 shape, not a
title-install path) and is a separate lane's call. This is recorded
as AUDIT-5 note N4: a verifier limitation, not an artifact or
package-content defect.

## Addendum — 2026-12-13 (Shift 7, lane s7-sweep final package sweep)

Two record corrections from the final pre-session sweep
(`lanes/s7-sweep/RESULTS.md`). **No package content changed**: the zip
(`a229c633…`, 239,690 B) and the `sd/` tree are byte-identical to the
table above, and both verifiers PASS dir + zip with the payload-identity
check (g) matching the audited hashes.

1. **TEST-CARD-06.md hash/size in the contents table is superseded.**
   Shift 6 lane s6-cardstrings (D5 fix) edited card step 11 by one line
   so the quoted launcher success string matches
   `launcher/source/main.c:234` verbatim. Current card: 5,515 B,
   SHA-256 `8b4003b3685df005e632ac7db7c9f04716db02ef9be3bac67792152b27f56796`
   (table above still shows the pre-fix `4e24601d…` / 5,490 B). The card
   is not inside the zip; the shipped package was never touched by that
   edit (proof in `lanes/s6-cardstrings/REPORT.md`).
2. **The "Source artifacts" sentence is stale for the CXI.** It read
   "`module-stream/3dscapture.cxi` … identical hashes" — true on
   2026-12-11, but Shift 6 lane s6-log rebuilt the live-tree module
   (now `bf1b2607…`, 392,192 B, explicitly "not packaged"). The package
   still carries the **audited** S4-MOD2 CXI `b3255011…` (388,096 B) in
   both `sd/` and the zip — hash-verified again in this sweep. The
   launcher source artifact (`launcher/3dscapture-launcher.3dsx`,
   `f238731a…`) still matches the tree file exactly.

## Hardware ask (what Nate does)

Dev unit (Mario-edition) only — the red XL is excluded by name, in
bold, on the card. Prerequisites (card step 5): Luma ≥13.0 booting
from SD, **"Enable loading external FIRMs and modules" ON** — the
only required setting; "Enable game patching" stays at Nate's
existing setting (the CXI cookie path never consults it —
`lanes/s4-b-mechanism/MECHANISM.md` §7(b)). One session per the card:
no-stream-before-tap check → launcher A → synthetic pattern on the
viewer → game/HOME residency check → A-again no-op → X stop →
reboot re-check. Send back **both** logs whole:
`sdmc:/3ds/3dscapture-launcher/launcher.log` and
`sdmc:/3ds-capture/capture.log`.

## Correction — 2026-12-13 23:37 UTC (Shift 7, Lane G; append-only)

**The live-tree CXI hash cited in the Shift 7 addendum above is
superseded.** Addendum item 2 states the live-tree module
(`module-stream/3dscapture.cxi`) is "now `bf1b2607…`, 392,192 B".
That was true early in the Shift 7 window, but the file changed
during the shift: re-hashed by Lane G on 2026-12-13 23:37 UTC it
currently hashes to
`f6caf067b0ffffcbbb50d52fbde08c24e6ce2c9f527e82603ea203385f28e125`
(392,192 B — size unchanged), agreeing with Lane E's
verification-close hash in `lanes/s7-verify/VERIFICATION.md`. Do
not cite `bf1b2607…` as the current live-tree hash, and do not
re-stage this package from the live tree (the addendum's warning
stands, reinforced). Cause of the mid-shift change: a single
write event at 2026-12-13 23:23:38 UTC rewrote both
`module-stream/3dscapture.cxi` and
`module-stream/superseded/pre-s5-ladder-b3255011.cxi` in a
header-mangled form (no NCCH header; neither file is currently a
parseable NCCH) — it was not a rebuild (no `module-stream/build/`
output or `.elf` changed), and no log or script in the tree
explains it; the cause is recorded as **unexplained** in the full
Lane G correction note in `lanes/s7-decisions/REFRESH.md`.

**The packaged audited CXI is unaffected.** This package still
carries the audited S4-MOD2 CXI `b3255011…` (388,096 B) in both
`sd/` and the zip — re-verified by Lane G today: the `sd/` copy
hashes
`b32550117699e384c92669466c02a934c7416e093d257eb499f486c270c79da5`
and the zip hashes
`a229c63306d4b3d87da4141564a77f59020d660e827aca1d30fa72f4b3d93511`,
both exactly as recorded above. No package content was changed by
Lane G; nothing ran on a console.
